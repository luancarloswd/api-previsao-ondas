from urllib.parse import unquote
from flask import Flask, jsonify
from flask_cors import CORS
import os, json, base64, requests

import firebase_admin
from firebase_admin import credentials, firestore

app = Flask(__name__)
app.url_map.strict_slashes = False  # aceita /beaches e /beaches/
CORS(app)

# >>> MANTER A CHAVE QUE JÁ EXISTE NO PROJETO <<<
# Ex.: GOOGLE_API_KEY = "...."
GOOGLE_API_KEY = "AIzaSyByiDrtIP05T3fIhFWejFgFvhWmjVk5Ju4"

BEACHES_COLLECTION = os.getenv("BEACHES_COLLECTION", "beaches")
TIMEZONE = os.getenv("TIMEZONE", "America/Sao_Paulo")
FIREBASE_PROJECT_ID = os.getenv("FIREBASE_PROJECT_ID")

# ---- Firebase init (3 modos: ADC / JSON / B64) ----
if not firebase_admin._apps:
    cred_json = os.getenv("FIREBASE_CREDENTIALS_JSON")
    cred_b64  = os.getenv("FIREBASE_CREDENTIALS_B64")
    if cred_json:
        cred = credentials.Certificate(json.loads(cred_json))
        firebase_admin.initialize_app(cred, {"projectId": FIREBASE_PROJECT_ID} if FIREBASE_PROJECT_ID else {})
    elif cred_b64:
        data = json.loads(base64.b64decode(cred_b64).decode("utf-8"))
        cred = credentials.Certificate(data)
        firebase_admin.initialize_app(cred, {"projectId": FIREBASE_PROJECT_ID} if FIREBASE_PROJECT_ID else {})
    else:
        # Cloud Run: usa a service account atribuída no deploy
        firebase_admin.initialize_app()

db = firestore.client()

# ---- Helpers ----
def _doc_to_beach(doc):
    d = doc.to_dict() if hasattr(doc, "to_dict") else (doc or {})
    lat, lon = d.get("latitude"), d.get("longitude")
    return {
        "name": d.get("name"),
        "neighborhood": d.get("neighborhood"),
        "city": d.get("city"),
        "state": d.get("state"),
        "latitude": lat,
        "longitude": lon,
        "google_maps": f"https://maps.google.com/?q={lat},{lon}" if lat is not None and lon is not None else None,
    }


def get_forecast_data(lat, lon):
    """Open-Meteo Marine + Weather (1 dia)."""
    try:
        marine = requests.get(
            "https://marine-api.open-meteo.com/v1/marine",
            params=dict(
                latitude=lat, longitude=lon, timezone=TIMEZONE, forecast_days=1,
                hourly="wave_height,wave_direction,wave_period,sea_surface_temperature",
            ),
            timeout=20
        ).json()
        weather = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params=dict(
                latitude=lat, longitude=lon, timezone=TIMEZONE, forecast_days=1,
                hourly="temperature_2m,wind_speed_10m,wind_direction_10m",
            ),
            timeout=20
        ).json()
        times = marine.get("hourly", {}).get("time", []) or []
        out = []
        for i in range(len(times)):
            out.append(dict(
                time=times[i],
                wave_height_m=(marine["hourly"].get("wave_height") or [None])[i],
                wave_period_s=(marine["hourly"].get("wave_period") or [None])[i],
                sea_surface_temperature_c=(marine["hourly"].get("sea_surface_temperature") or [None])[i],
                air_temperature_c=(weather.get("hourly", {}).get("temperature_2m") or [None])[i],
                wind_speed_kmh=(weather.get("hourly", {}).get("wind_speed_10m") or [None])[i],
                wind_direction_deg=(weather.get("hourly", {}).get("wind_direction_10m") or [None])[i],
                wave_direction_deg=(marine["hourly"].get("wave_direction") or [None])[i],
            ))
        return out
    except Exception:
        return []


def get_google_weather_data(lat, lon):
    if not GOOGLE_API_KEY:
        return {}
    try:
        url = (
            "https://weather.googleapis.com/v1/currentConditions:lookup"
            f"?key={GOOGLE_API_KEY}"
            f"&location.latitude={float(lat)}&location.longitude={float(lon)}"
        )
        r = requests.get(url, headers={"Content-Type": "application/json"}, timeout=12)
        if r.status_code >= 400:
            return {}
        if not r.headers.get("content-type", "").startswith("application/json"):
            return {}
        data = r.json() if r.content else {}
        current = data if isinstance(data, dict) else {}
        cond = (current.get("weatherCondition") or {})
        desc = (cond.get("description") or {})
        return {
            "condition": (cond.get("type") or "").upper(),
            "condition_text": desc.get("text"),
            "temperature_c": (current.get("temperature") or {}).get("degrees"),
            "apparent_temperature_c": (current.get("feelsLikeTemperature") or {}).get("degrees"),
            "humidity_percent": current.get("relativeHumidity"),
            "wind_speed_kmh": (current.get("wind") or {}).get("speed", {}).get("value"),
            "wind_direction_deg": (current.get("wind") or {}).get("direction", {}).get("degrees"),
            "uv_index": current.get("uvIndex"),
            "pressure_mbar": (current.get("airPressure") or {}).get("meanSeaLevelMillibars"),
            "rain_probability": (current.get("precipitation") or {}).get("probability", {}).get("percent"),
        }
    except Exception:
        return {}


# ---- Rotas ----
@app.get("/healthz")
def healthz():
    try:
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": f"/healthz -> {e}"}), 500


@app.get("/beaches")
def list_beaches():
    try:
        docs = db.collection(BEACHES_COLLECTION).stream()
        items = []
        for doc in docs:
            base = _doc_to_beach(doc)
            lat, lon = base.get("latitude"), base.get("longitude")
            if lat is not None and lon is not None:
                base["forecast"] = get_forecast_data(lat, lon)
                base["google_weather"] = get_google_weather_data(lat, lon)
            items.append(base)
        return jsonify(items)
    except Exception as e:
        return jsonify({"error": f"/beaches -> {e}"}), 500


@app.get("/beaches/<state>")
def list_by_state(state):
    try:
        state = (state or "").upper()
        docs = db.collection(BEACHES_COLLECTION).where("state", "==", state).stream()
        items = []
        for doc in docs:
            base = _doc_to_beach(doc)
            lat, lon = base.get("latitude"), base.get("longitude")
            if lat is not None and lon is not None:
                base["forecast"] = get_forecast_data(lat, lon)
                base["google_weather"] = get_google_weather_data(lat, lon)
            items.append(base)
        return jsonify(items)
    except Exception as e:
        return jsonify({"error": f"/beaches/{state} -> {e}"}), 500


@app.get("/beaches/<state>/<name>")
def beach_by_state_and_name(state, name):
    try:
        state = (state or "").upper()
        name = unquote(name or "")
        docs = list(
            db.collection(BEACHES_COLLECTION)
              .where("state", "==", state)
              .where("name", "==", name)
              .stream()
        )
        if not docs:
            return jsonify({"error": "Beach not found"}), 404
        base = _doc_to_beach(docs[0])
        lat, lon = base.get("latitude"), base.get("longitude")
        if lat is not None and lon is not None:
            base["forecast"] = get_forecast_data(lat, lon)
            base["google_weather"] = get_google_weather_data(lat, lon)
        return jsonify(base)
    except Exception as e:
        return jsonify({"error": f"/beaches/{state}/{name} -> {e}"}), 500


@app.get("/beach/<name>/forecast")
def forecast_by_name_only(name):
    try:
        name = unquote(name or "")
        docs = list(
            db.collection(BEACHES_COLLECTION)
              .where("name", "==", name)
              .stream()
        )
        if not docs:
            return jsonify({"error": "Beach not found"}), 404
        base = _doc_to_beach(docs[0])
        lat, lon = base.get("latitude"), base.get("longitude")
        base["forecast"] = get_forecast_data(lat, lon) if (lat is not None and lon is not None) else []
        base["google_weather"] = get_google_weather_data(lat, lon) if (lat is not None and lon is not None) else {}
        return jsonify(base)
    except Exception as e:
        return jsonify({"error": f"/beach/{name}/forecast -> {e}"}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)))

