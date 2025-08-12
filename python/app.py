from urllib.parse import unquote
from flask import Flask, jsonify, request
from flask_cors import CORS
import os, json, base64, requests


def as_float(v):
    try:
        return float(v)
    except Exception:
        return None


def _num(d, *path):
    cur = d or {}
    for k in path:
        cur = (cur or {}).get(k)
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


def get_google_weather_data(lat, lon):
    """Chama Google Weather. Envia a API key **também** como query param (além de header),
    aceita resposta JSON mesmo sem content-type perfeito e mapeia campos com
    fallback para diferentes formatos (degrees/value). Em erro, retorna {}.
    """
    if not GOOGLE_API_KEY:
        return {}

    def _path_any(d, paths):
        for p in paths:
            try:
                cur = d
                for k in p:
                    cur = (cur or {}).get(k)
                v = as_float(cur)
                if v is not None:
                    return v
            except Exception:
                pass
        return None

    try:
        url = "https://weather.googleapis.com/v1/currentConditions:lookup"
        headers = {
            "Accept": "application/json",
            "X-Goog-FieldMask": "currentConditions"
        }
        params = {
            "location.latitude": float(lat),
            "location.longitude": float(lon),
            # Envia a key na URL para compatibilidade com restrições da API key
            "key": GOOGLE_API_KEY,
        }
        r = requests.get(url, headers=headers, params=params, timeout=15)

        # Se vier erro/HTML, retorna {}
        ctype = r.headers.get("content-type", "")
        if r.status_code >= 400:
            return {}
        try:
            data = r.json()
        except Exception:
            # Mesmo que o content-type não esteja correto, tente parsear; se falhar, {}
            return {}

        cc = {}
        if isinstance(data, dict):
            v = data.get("currentConditions")
            if isinstance(v, list) and v:
                cc = v[0]
            elif isinstance(v, dict):
                cc = v
            else:
                cc = data

        # Campos principais
        cond_type = ((cc.get("weatherCondition") or {}).get("type") or "").strip()
        cond_desc = (((cc.get("weatherCondition") or {}).get("description") or {}).get("text") or None)
        condition_up = cond_type.upper() if cond_type else None
        icon_url = f"https://maps.gstatic.com/weather/v1/{cond_type.lower()}" if cond_type else None

        wind_deg = _path_any(cc, [["wind", "direction", "degrees"], ["wind", "direction", "value"], ["wind", "direction"]])
        wind_speed = _path_any(cc, [["wind", "speed", "value"], ["wind", "speed"], ["windSpeed", "value"]])
        wind_gust = _path_any(cc, [["wind", "gust", "value"], ["windGust", "value"]])
        temp = _path_any(cc, [["temperature", "degrees"], ["temperature", "value"], ["temperature"]])
        app_temp = _path_any(cc, [["feelsLikeTemperature", "degrees"], ["feelsLikeTemperature", "value"]])
        dew = _path_any(cc, [["dewPoint", "degrees"], ["dewPoint", "value"]])
        heat = _path_any(cc, [["heatIndex", "degrees"], ["heatIndex", "value"]])
        chill = _path_any(cc, [["windChill", "degrees"], ["windChill", "value"]])
        humidity = _path_any(cc, [["relativeHumidity", "percent"], ["relativeHumidity"]])
        uv = _path_any(cc, [["uvIndex", "value"], ["uvIndex"]])
        pressure = _path_any(cc, [["airPressure", "meanSeaLevelMillibars"], ["airPressure", "value"], ["pressure", "value"]])
        vis = _path_any(cc, [["visibility", "value"], ["visibility"]])
        clouds = _path_any(cc, [["cloudCover", "percent"], ["cloudCover"]])
        thunder = _path_any(cc, [["thunderstormProbability", "percent"], ["thunderstormProbability"]])
        precip_mm = _path_any(cc, [["precipitation", "intensity", "value"], ["precipitation", "value"]])
        rain_prob = _path_any(cc, [["precipitation", "probability", "percent"], ["precipitationProbability", "percent"], ["precipitationProbability"]])

        return {
            "condition_text": cond_desc,
            "icon_url": icon_url,
            "temperature_c": temp,
            "apparent_temperature_c": app_temp,
            "dew_point_c": dew,
            "heat_index_c": heat,
            "wind_chill_c": chill,
            "humidity_percent": humidity,
            "uv_index": uv,
            "pressure_mbar": pressure,
            "wind_direction": wind_deg,
            "wind_cardinal": deg_to_cardinal(wind_deg),
            "wind_speed_kmh": wind_speed,
            "wind_gust_kmh": wind_gust,
            "visibility_km": vis,
            "cloud_cover": clouds,
            "thunder_probability": thunder,
            "precipitation_mm": precip_mm,
            "rain_probability": rain_prob,
            "condition": condition_up,
        }
    except Exception:
        return {}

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


# ---- Rotas ----
@app.get("/healthz")
def healthz():
    try:
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": f"/healthz -> {e}"}), 500


@app.get("/beaches")
def list_all_beaches():
    try:
        want_details = request.args.get("details") in ("1", "true", "True", "yes")
        limit = int(request.args.get("limit", "200"))  # impede puxar 500+ com detalhes
        items = []
        for i, doc in enumerate(db.collection(BEACHES_COLLECTION).stream()):
            if i >= limit:
                break
            base = _doc_to_beach(doc)
            lat, lon = base.get("latitude"), base.get("longitude")
            if want_details and lat is not None and lon is not None:
                base["forecast"] = get_forecast_data(lat, lon)
                base["google_weather"] = get_google_weather_data(lat, lon)
            else:
                base["forecast"] = []
                base["google_weather"] = {}
            items.append(base)
        return jsonify(items)
    except Exception as e:
        return jsonify({"error": f"/beaches -> {e}"}), 500


@app.get("/beaches/<state>")
def list_by_state(state):
    try:
        state = (state or "").upper()
        want_details = request.args.get("details") in ("1", "true", "True", "yes")
        limit = int(request.args.get("limit", "200"))
        items = []
        for i, doc in enumerate(db.collection(BEACHES_COLLECTION).where("state", "==", state).stream()):
            if i >= limit:
                break
            base = _doc_to_beach(doc)
            lat, lon = base.get("latitude"), base.get("longitude")
            if want_details and lat is not None and lon is not None:
                base["forecast"] = get_forecast_data(lat, lon)
                base["google_weather"] = get_google_weather_data(lat, lon)
            else:
                base["forecast"] = []
                base["google_weather"] = {}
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

