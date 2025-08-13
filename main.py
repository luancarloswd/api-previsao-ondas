import os
import json
import base64
import requests
from concurrent.futures import ThreadPoolExecutor

import firebase_admin
from firebase_admin import credentials, firestore
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv

# Carregar .env
load_dotenv()

# Configurações Firebase/Firestore
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
ACCESS_KEY = os.getenv("ACCESS_KEY")
BEACHES_COLLECTION = os.getenv("BEACHES_COLLECTION", "beaches")
print(f"[DEBUG] ACCESS_KEY carregada: {ACCESS_KEY}")

if not firebase_admin._apps:
    cred_json = os.getenv("FIREBASE_CREDENTIALS_JSON")
    cred_b64 = os.getenv("FIREBASE_CREDENTIALS_B64")
    if cred_json:
        cred = credentials.Certificate(json.loads(cred_json))
    elif cred_b64:
        data = json.loads(base64.b64decode(cred_b64).decode("utf-8"))
        cred = credentials.Certificate(data)
    else:
        raise RuntimeError("Credenciais do Firebase não encontradas")
    firebase_admin.initialize_app(cred, {"projectId": os.getenv("FIREBASE_PROJECT_ID")})

db = firestore.client()
DEFAULT_TIMEOUT = 10

# Iniciar FastAPI
app = FastAPI(title="Hie Wave API 🌊 - Praias e Previsão")

# CORS liberado
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Middleware de verificação de access_key
@app.middleware("http")
async def verificar_chave(request: Request, call_next):
    key = request.headers.get("x-access-key")
    print(f"[DEBUG] x-access-key recebida: {key}")
    if key != ACCESS_KEY:
        raise HTTPException(status_code=401, detail="Chave de acesso inválida ou ausente")
    
    # Bloquear todos os métodos GET, POST, PUT e DELETE sem chave válida
    if request.method in ["GET", "POST", "PUT", "DELETE"]:
        if key != ACCESS_KEY:
            raise HTTPException(status_code=401, detail="Chave de acesso inválida ou ausente")

    return await call_next(request)


# Função serializar MongoDB
def serialize_praia(praia):
    return {
        "name": praia["nome"],
        "neighborhood": praia["bairro"],
        "city": praia["municipio"],
        "state": praia["estado"],
        "latitude": praia["latitude"],
        "longitude": praia["longitude"]
    }

@app.get("/beaches")
def listar_todas():
    docs = db.collection(BEACHES_COLLECTION).stream()
    return [serialize_praia(doc.to_dict()) for doc in docs]

@app.get("/beaches/{estado}")
def listar_por_estado(estado: str):
    docs = db.collection(BEACHES_COLLECTION).where("estado", "==", estado.upper()).stream()
    return [serialize_praia(doc.to_dict()) for doc in docs]

@app.get("/beaches/{estado}/{nome}")
def praia_estado_nome(estado: str, nome: str):
    docs = list(
        db.collection(BEACHES_COLLECTION)
        .where("estado", "==", estado.upper())
        .where("nome", "==", nome)
        .stream()
    )
    if not docs:
        raise HTTPException(status_code=404, detail="Praia não encontrada")
    return serialize_praia(docs[0].to_dict())

@app.get("/beach/{nome}/forecast")
def previsao_simples(nome: str):
    docs = list(db.collection(BEACHES_COLLECTION).where("nome", "==", nome).stream())
    if not docs:
        raise HTTPException(status_code=404, detail="Praia não encontrada")

    praia = docs[0].to_dict()
    lat = praia["latitude"]
    lon = praia["longitude"]

    url_marine = (
        f"https://marine-api.open-meteo.com/v1/marine?"
        f"latitude={lat}&longitude={lon}"
        f"&hourly=wave_height,wave_direction,wave_period,sea_surface_temperature"
    )

    url_forecast = (
        f"https://api.open-meteo.com/v1/forecast?"
        f"latitude={lat}&longitude={lon}"
        f"&hourly=temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m,surface_pressure"
    )

    url_google = (
        f"https://weather.googleapis.com/v1/currentConditions:lookup"
        f"?key={GOOGLE_API_KEY}&location.latitude={lat}&location.longitude={lon}"
    )

    try:
        with ThreadPoolExecutor(max_workers=3) as executor:
            future_marine = executor.submit(requests.get, url_marine, timeout=DEFAULT_TIMEOUT)
            future_forecast = executor.submit(requests.get, url_forecast, timeout=DEFAULT_TIMEOUT)
            future_google = executor.submit(
                requests.get,
                url_google,
                headers={"Content-Type": "application/json"},
                timeout=DEFAULT_TIMEOUT,
            )
            r1 = future_marine.result()
            r2 = future_forecast.result()
            r3 = future_google.result()

        if r3.status_code != 200:
            raise Exception(f"Erro Google API: {r3.text}")

        d1 = r1.json().get("hourly", {})
        d2 = r2.json().get("hourly", {})
        d3 = r3.json() if isinstance(r3.json(), dict) else r3.json()[0] if isinstance(r3.json(), list) and r3.json() else {}

        return {
            "ondas": {
                "altura_onda_m": d1.get("wave_height", [None])[0],
                "direcao_onda": d1.get("wave_direction", [None])[0],
                "periodo_onda_s": d1.get("wave_period", [None])[0],
                "temperatura_agua_c": d1.get("sea_surface_temperature", [None])[0],
            },
            "clima": {
                "temperatura_ar_c": d2.get("temperature_2m", [None])[0],
                "umidade_relativa": d2.get("relative_humidity_2m", [None])[0],
                "vento_kmh": round(d2.get("wind_speed_10m", [0])[0] * 3.6, 1),
                "direcao_vento": d2.get("wind_direction_10m", [None])[0],
                "pressao_superficie": d2.get("surface_pressure", [None])[0]
            },
            "google_weather": d3
        }

    except Exception as e:
        print("Erro:", e)
        raise HTTPException(status_code=500, detail="Erro na API externa")

@app.post("/beaches/register")
def cadastrar_praia(data: dict):
    obrigatorios = ["nome", "bairro", "municipio", "estado", "latitude", "longitude"]
    if not all(k in data for k in obrigatorios):
        raise HTTPException(status_code=400, detail="Campos obrigatórios ausentes")

    db.collection(BEACHES_COLLECTION).add(data)
    return {"mensagem": "Praia cadastrada com sucesso"}

@app.post("/beaches/register-all")
def cadastrar_lote(lista: list):
    batch = db.batch()
    col = db.collection(BEACHES_COLLECTION)
    for item in lista:
        doc_ref = col.document()
        batch.set(doc_ref, item)
    batch.commit()
    return {"mensagem": f"{len(lista)} praias inseridas com sucesso"}

@app.delete("/beaches/{nome}")
def deletar_praia(nome: str):
    docs = list(db.collection(BEACHES_COLLECTION).where("nome", "==", nome).stream())
    if not docs:
        raise HTTPException(status_code=404, detail="Praia não encontrada para exclusão")
    for doc in docs:
        doc.reference.delete()
    return {"mensagem": "Praia removida com sucesso"}
