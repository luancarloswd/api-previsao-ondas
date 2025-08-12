from urllib.parse import unquote
from flask import Flask, jsonify, request
from flask_cors import CORS
import os, json, base64, requests, datetime


# ------------------------
# Utilitários numéricos
# ------------------------
def as_float(v):
    try:
        return float(v)
    except Exception:
        return None


def _num(d, *path):
    cur = d or {}
    for k in path:
        if isinstance(cur, dict):
            cur = cur.get(k)
        else:
            cur = None
        if cur is None:
            break
    return as_float(cur)


def deg_to_cardinal(deg):
    if deg is None:
        return None
    dirs = [
        "NORTH", "NORTH_NORTHEAST", "NORTHEAST", "EAST_NORTHEAST",
        "EAST", "EAST_SOUTHEAST", "SOUTHEAST", "SOUTH_SOUTHEAST",
        "SOUTH", "SOUTH_SOUTHWEST", "SOUTHWEST", "WEST_SOUTHWEST",
        "WEST", "WEST_NORTHWEST", "NORTHWEST", "NORTH_NORTHWEST"
    ]
    i = int((deg % 360) / 22.5 + 0.5) % 16
    return dirs[i]


# ------------------------
# Firebase / Firestore
# ------------------------
import firebase_admin
from firebase_admin import credentials, firestore

app = Flask(__name__)
app.url_map.strict_slashes = False  # aceita /beaches e /beaches/
CORS(app)

# >>> MANTER A CHAVE QUE JÁ EXISTE NO PROJETO <<<
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY", "AIzaSyByiDrtIP05T3fIhFWejFgFvhWmjVk5Ju4")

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


# ------------------------
# Normalização de documento
# ------------------------

def _doc_to_beach(doc):
    d = doc.to_dict() or {}
    lat = as_float(d.get("latitude"))
    lon = as_float(d.get("longitude"))
    return {
        "name": d.get("name"),
        "neighborhood": d.get("neighborhood"),
        "city": d.get("city"),
        "state": (d.get("state") or "").upper(),
        "latitude": lat,
        "longitude": lon,
        "google_maps": f"https://maps.google.com/?q={lat},{lon}" if lat is not None and lon is not None else None,
    }


# ------------------------
# Open‑Meteo: SUMÁRIOS (para /beaches e /beaches/<state>)
# ------------------------

def _pick_first(series):
    # devolve o primeiro valor ou None
    if isinstance(series, list) and series:
        return as_float(series[0])
    return None


def get_forecast_summary(lat: float, lon: float) -> dict:
    """Retorna um OBJETO com 5 chaves (não lista):
    air_temperature_c, wind_speed_kmh, wind_direction_deg, humidity_percent, surface_pressure
    """
    try:
        r = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params=dict(
                latitude=lat,
                longitude=lon,
                timezone=TIMEZONE,
                forecast_days=1,
                hourly="temperature_2m,wind_speed_10m,wind_direction_10m,relative_humidity_2m,surface_pressure",
                wind_speed_unit="kmh",
            ),
            timeout=20,
        )
        data = r.json() if r.ok else {}
        h = (data.get("hourly") or {})
        return {
            "air_temperature_c": _pick_first(h.get("temperature_2m")),
            "wind_speed_kmh": _pick_first(h.get("wind_speed_10m")),
            "wind_direction_deg": _pick_first(h.get("wind_direction_10m")),
            "humidity_percent": _pick_first(h.get("relative_humidity_2m")),
            "surface_pressure": _pick_first(h.get("surface_pressure")),
        }
    except Exception:
        return {
            "air_temperature_c": None,
            "wind_speed_kmh": None,
            "wind_direction_deg": None,
            "humidity_percent": None,
            "surface_pressure": None,
        }


def get_marine_summary(lat: float, lon: float) -> dict:
    """Retorna um OBJETO com 5 chaves para ondas/temperatura do mar."""
    try:
        r = requests.get(
            "https://marine-api.open-meteo.com/v1/marine",
            params=dict(
                latitude=lat,
                longitude=lon,
                timezone=TIMEZONE,
                forecast_days=1,
                hourly="wave_height,wave_direction,wave_period,swell_wave_period,sea_surface_temperature",
            ),
            timeout=20,
        )
        data = r.json() if r.ok else {}
        h = (data.get("hourly") or {})
        return {
            "wave_height_m": _pick_first(h.get("wave_height")),
            "wave_direction_deg": _pick_first(h.get("wave_direction")),
            "wave_period_s": _pick_first(h.get("wave_period")),
            "swell_period_s": _pick_first(h.get("swell_wave_period")),
            "sea_surface_temperature_c": _pick_first(h.get("sea_surface_temperature")),
        }
    except Exception:
        return {
            "wave_height_m": None,
            "wave_direction_deg": None,
            "wave_period_s": None,
            "swell_period_s": None,
            "sea_surface_temperature_c": None,
        }


# ------------------------
# Open‑Meteo: DETALHADO (para /beaches/<state>/<name> e /beach/<name>/forecast)
# ------------------------

def get_forecast_data(lat, lon):
    try:
        m = requests.get(
            "https://marine-api.open-meteo.com/v1/marine",
            params=dict(
                latitude=lat, longitude=lon, timezone=TIMEZONE, forecast_days=1,
                hourly="wave_height,wave_direction,wave_period,sea_surface_temperature",
            ),
            timeout=20,
        ).json()
        w = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params=dict(
                latitude=lat, longitude=lon, timezone=TIMEZONE, forecast_days=1,
                hourly="temperature_2m,wind_speed_10m,wind_direction_10m",
                wind_speed_unit="kmh",
            ),
            timeout=20,
        ).json()
        times = (m.get("hourly", {}) or {}).get("time") or []
        hm = m.get("hourly", {}) or {}
        hw = w.get("hourly", {}) or {}
        out = []
        for i in range(len(times)):
            out.append({
                "time": times[i],
                "wave_height_m": as_float((hm.get("wave_height") or [None])[i]),
                "wave_period_s": as_float((hm.get("wave_period") or [None])[i]),
                "wave_direction_deg": as_float((hm.get("wave_direction") or [None])[i]),
                "sea_surface_temperature_c": as_float((hm.get("sea_surface_temperature") or [None])[i]),
                "air_temperature_c": as_float((hw.get("temperature_2m") or [None])[i]),
                "wind_speed_kmh": as_float((hw.get("wind_speed_10m") or [None])[i]),
                "wind_direction_deg": as_float((hw.get("wind_direction_10m") or [None])[i]),
            })
        return out
    except Exception:
        return []


# ------------------------
# Google Weather
# ------------------------

def get_google_weather_data(lat, lon):
    if not GOOGLE_API_KEY:
        return {}
    try:
        url = "https://weather.googleapis.com/v1/currentConditions:lookup"
        hdr = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": GOOGLE_API_KEY,
            "X-Goog-FieldMask": "currentConditions",
        }
        r = requests.get(
            url,
            params={"location.latitude": float(lat), "location.longitude": float(lon)},
            headers=hdr,
            timeout=12,
        )
        if r.status_code >= 400 or "application/json" not in r.headers.get("content-type", ""):
            return {}
        data = r.json() if r.content else {}
        cc = {}
        if isinstance(data, dict):
            v = data.get("currentConditions")
            if isinstance(v, list) and v:
                cc = v[0]
            elif isinstance(v, dict):
                cc = v
            else:
                cc = data

        condition = (cc.get("weatherCondition", {}) or {}).get("type") or ""
        condition_up = condition.upper()
        icon_url = f"https://maps.gstatic.com/weather/v1/{condition.lower()}" if condition else None

        wind_deg = _num(cc, "wind", "direction", "degrees")
        return {
            "condition_text": (cc.get("weatherCondition", {}) or {}).get("description", {}).get("text"),
            "icon_url": icon_url,
            "temperature_c": _num(cc, "temperature", "degrees"),
            "apparent_temperature_c": _num(cc, "feelsLikeTemperature", "degrees"),
            "dew_point_c": _num(cc, "dewPoint", "degrees"),
            "heat_index_c": _num(cc, "heatIndex", "degrees"),
            "wind_chill_c": _num(cc, "windChill", "degrees"),
            "humidity_percent": _num(cc, "relativeHumidity"),
            "uv_index": _num(cc, "uvIndex"),
            "pressure_mbar": _num(cc, "airPressure", "meanSeaLevelMillibars"),
            "wind_direction": wind_deg,
            "wind_cardinal": deg_to_cardinal(wind_deg),
            "wind_speed_kmh": _num(cc, "wind", "speed", "value"),
            "wind_gust_kmh": _num(cc, "wind", "gust", "value"),
            "visibility_km": _num(cc, "visibility", "value"),
            "cloud_cover": _num(cc, "cloudCover", "percent"),
            "thunder_probability": _num(cc, "thunderstormProbability", "percent"),
            "precipitation_mm": _num(cc, "precipitation", "intensity", "value"),
            "rain_probability": _num(cc, "precipitation", "probability", "percent"),
            "condition": condition_up or None,
        }
    except Exception:
        return {}


# ------------------------
# Rotas
# ------------------------
@app.get("/healthz")
def healthz():
    return jsonify({"ok": True})


@app.get("/beaches")
def list_all_beaches():
    """Lista todas as praias com dados COMPLETOS (forecast resumo + marine + google_weather).
    Atenção: sem parâmetro details — sempre completo aqui.
    """
    try:
        limit = int(request.args.get("limit", "200"))
        items = []
        for i, doc in enumerate(db.collection(BEACHES_COLLECTION).stream()):
            if i >= limit:
                break
            base = _doc_to_beach(doc)
            lat, lon = base.get("latitude"), base.get("longitude")
            if lat is not None and lon is not None:
                base["forecast"] = get_forecast_summary(lat, lon)
                base["marine"] = get_marine_summary(lat, lon)
                base["google_weather"] = get_google_weather_data(lat, lon)
            else:
                base["forecast"] = {
                    "air_temperature_c": None,
                    "wind_speed_kmh": None,
                    "wind_direction_deg": None,
                    "humidity_percent": None,
                    "surface_pressure": None,
                }
                base["marine"] = {
                    "wave_height_m": None,
                    "wave_direction_deg": None,
                    "wave_period_s": None,
                    "swell_period_s": None,
                    "sea_surface_temperature_c": None,
                }
                base["google_weather"] = {}
            items.append(base)
        return jsonify(items)
    except Exception as e:
        return jsonify({"error": f"/beaches -> {e}"}), 500


@app.get("/beaches/<state>")
def list_by_state(state):
    """Lista praias por estado com dados COMPLETOS (forecast resumo + marine + google_weather)."""
    try:
        state = (state or "").upper()
        limit = int(request.args.get("limit", "200"))
        items = []
        for i, doc in enumerate(db.collection(BEACHES_COLLECTION).where("state", "==", state).stream()):
            if i >= limit:
                break
            base = _doc_to_beach(doc)
            lat, lon = base.get("latitude"), base.get("longitude")
            if lat is not None and lon is not None:
                base["forecast"] = get_forecast_summary(lat, lon)
                base["marine"] = get_marine_summary(lat, lon)
                base["google_weather"] = get_google_weather_data(lat, lon)
            else:
                base["forecast"] = {
                    "air_temperature_c": None,
                    "wind_speed_kmh": None,
                    "wind_direction_deg": None,
                    "humidity_percent": None,
                    "surface_pressure": None,
                }
                base["marine"] = {
                    "wave_height_m": None,
                    "wave_direction_deg": None,
                    "wave_period_s": None,
                    "swell_period_s": None,
                    "sea_surface_temperature_c": None,
                }
                base["google_weather"] = {}
            items.append(base)
        return jsonify(items)
    except Exception as e:
        return jsonify({"error": f"/beaches/{state} -> {e}"}), 500


@app.get("/beaches/<state>/<name>")
def beach_by_state_and_name(state, name):
    """Retorna dados COMPLETOS de uma praia específica, com forecast DETALHADO (lista)."""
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
        lat, lon = base["latitude"], base["longitude"]
        if lat is not None and lon is not None:
            base["forecast"] = get_forecast_data(lat, lon)
            base["google_weather"] = get_google_weather_data(lat, lon)
        else:
            base["forecast"] = []
            base["google_weather"] = {}
        return jsonify(base)
    except Exception as e:
        return jsonify({"error": f"/beaches/{state}/{name} -> {e}"}), 500


@app.get("/beach/<name>/forecast")
def forecast_by_name_only(name):
    """Atalho por nome para forecast detalhado (lista) + google_weather."""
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
        lat, lon = base["latitude"], base["longitude"]
        if lat is not None and lon is not None:
            base["forecast"] = get_forecast_data(lat, lon)
            base["google_weather"] = get_google_weather_data(lat, lon)
        else:
            base["forecast"] = []
            base["google_weather"] = {}
        return jsonify(base)
    except Exception as e:
        return jsonify({"error": f"/beach/{name}/forecast -> {e}"}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)))
