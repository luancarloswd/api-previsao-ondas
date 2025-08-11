from urllib.parse import unquote
from flask import Flask, jsonify
from flask_cors import CORS
import os, json, base64, requests


def as_float(v):
    try:
        return float(v)
    except Exception:
        return None


def deg_to_cardinal(deg):
    # 16 rumos com UPPER_UNDERSCORE
    dirs = [
        "NORTH", "NORTH_NORTHEAST", "NORTHEAST", "EAST_NORTHEAST",
        "EAST", "EAST_SOUTHEAST", "SOUTHEAST", "SOUTH_SOUTHEAST",
        "SOUTH", "SOUTH_SOUTHWEST", "SOUTHWEST", "WEST_SOUTHWEST",
        "WEST", "WEST_NORTHWEST", "NORTHWEST", "NORTH_NORTHWEST"
    ]
    if deg is None:
        return None
    i = int((deg % 360) / 22.5 + 0.5) % 16
    return dirs[i]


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
    d = doc.to_dict()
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


def get_forecast_data(lat, lon):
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
        times = marine.get("hourly", {}).get("time") or []
        h = marine.get("hourly", {})
        w = weather.get("hourly", {})
        out = []
        for i in range(len(times)):
            out.append({
                "time": times[i],
                "wave_height_m": as_float((h.get("wave_height") or [None])[i]),
                "wave_period_s": as_float((h.get("wave_period") or [None])[i]),
                "wave_direction_deg": as_float((h.get("wave_direction") or [None])[i]),
                "sea_surface_temperature_c": as_float((h.get("sea_surface_temperature") or [None])[i]),
                "air_temperature_c": as_float((w.get("temperature_2m") or [None])[i]),
                "wind_speed_kmh": as_float((w.get("wind_speed_10m") or [None])[i]),
                "wind_direction_deg": as_float((w.get("wind_direction_10m") or [None])[i]),
            })
        return out
    except Exception:
        return []


def _val(d, *keys):
    cur = d or {}
    for k in keys:
        cur = (cur or {}).get(k)
    return cur


def get_google_weather_data(lat, lon):
    if not GOOGLE_API_KEY:
        return {}
    try:
        url = "https://weather.googleapis.com/v1/currentConditions:lookup"
        params = {"location.latitude": float(lat), "location.longitude": float(lon)}
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": GOOGLE_API_KEY,
            "X-Goog-FieldMask": "currentConditions",  # evita 400
        }
        r = requests.get(url, params=params, headers=headers, timeout=12)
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

        # helpers numéricos
        def num(*k):
            return as_float(_val(cc, *k))

        def txt(*k):
            v = _val(cc, *k)
            return v if isinstance(v, str) else None

        cond_type = txt("weatherCondition", "type")
        cond_desc = txt("weatherCondition", "description", "text")
        # alguns responses trazem icon/uri; se não vier, mantenha None
        icon_url = txt("weatherCondition", "iconUrl") or txt("weatherIcon", "url") or None

        wind_deg = num("wind", "direction", "degrees")
        wind_cardinal = deg_to_cardinal(wind_deg)

        # tentar units padrões; km/h, km, mm
        wind_speed = num("wind", "speed", "value")
        wind_gust = num("wind", "gust", "value")
        visibility_km = num("visibility", "value")
        precip_mm = num("precipitation", "intensity", "value")
        rain_prob = num("precipitation", "probability", "percent")

        return {
            "condition_text": cond_desc,
            "icon_url": icon_url,
            "temperature_c": num("temperature", "degrees"),
            "apparent_temperature_c": num("feelsLikeTemperature", "degrees"),
            "dew_point_c": num("dewPoint", "degrees"),
            "heat_index_c": num("heatIndex", "degrees"),
            "wind_chill_c": num("windChill", "degrees"),
            "humidity_percent": num("relativeHumidity"),
            "uv_index": num("uvIndex"),
            "pressure_mbar": num("airPressure", "meanSeaLevelMillibars"),
            "wind_direction": wind_deg,
            "wind_cardinal": wind_cardinal,
            "wind_speed_kmh": wind_speed,
            "wind_gust_kmh": wind_gust,
            "visibility_km": visibility_km,
            "cloud_cover": num("cloudCover", "percent"),
            "thunder_probability": num("thunderstormProbability", "percent"),
            "precipitation_mm": precip_mm,
            "rain_probability": rain_prob,
            "condition": (cond_type or "").upper() if cond_type else None,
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
            lat, lon = base["latitude"], base["longitude"]
            base["forecast"] = get_forecast_data(lat, lon) if lat is not None and lon is not None else []
            base["google_weather"] = get_google_weather_data(lat, lon) if lat is not None and lon is not None else {}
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
            lat, lon = base["latitude"], base["longitude"]
            base["forecast"] = get_forecast_data(lat, lon) if lat is not None and lon is not None else []
            base["google_weather"] = get_google_weather_data(lat, lon) if lat is not None and lon is not None else {}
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
        lat, lon = base["latitude"], base["longitude"]
        base["forecast"] = get_forecast_data(lat, lon) if lat is not None and lon is not None else []
        base["google_weather"] = get_google_weather_data(lat, lon) if lat is not None and lon is not None else {}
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
        lat, lon = base["latitude"], base["longitude"]
        base["forecast"] = get_forecast_data(lat, lon) if lat is not None and lon is not None else []
        base["google_weather"] = get_google_weather_data(lat, lon) if lat is not None and lon is not None else {}
        return jsonify(base)
    except Exception as e:
        return jsonify({"error": f"/beach/{name}/forecast -> {e}"}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)))

