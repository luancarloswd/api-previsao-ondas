from urllib.parse import unquote
from flask import Flask, jsonify
from flask_cors import CORS
import os, json, base64, requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import firebase_admin
from firebase_admin import credentials, firestore

def as_float(v):
    try:
        return float(v)
    except Exception:
        return None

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

app = Flask(__name__)
app.url_map.strict_slashes = False
# Garante que a serialização NÃO ordene chaves automaticamente (Flask >= 2.2)
try:
    app.json.sort_keys = False
except Exception:
    pass
# Compatibilidade com versões anteriores do Flask
app.config["JSON_SORT_KEYS"] = False
app.config["JSONIFY_PRETTYPRINT_REGULAR"] = False
CORS(app)

GOOGLE_API_KEY = "AIzaSyByiDrtIP05T3fIhFWejFgFvhWmjVk5Ju4"
BEACHES_COLLECTION = os.getenv("BEACHES_COLLECTION", "beaches")
TIMEZONE = os.getenv("TIMEZONE", "America/Sao_Paulo")
FIREBASE_PROJECT_ID = os.getenv("FIREBASE_PROJECT_ID")

if not firebase_admin._apps:
    cred_json = os.getenv("FIREBASE_CREDENTIALS_JSON")
    cred_b64 = os.getenv("FIREBASE_CREDENTIALS_B64")
    if cred_json:
        cred = credentials.Certificate(json.loads(cred_json))
        firebase_admin.initialize_app(cred, {"projectId": FIREBASE_PROJECT_ID} if FIREBASE_PROJECT_ID else {})
    elif cred_b64:
        data = json.loads(base64.b64decode(cred_b64).decode("utf-8"))
        cred = credentials.Certificate(data)
        firebase_admin.initialize_app(cred, {"projectId": FIREBASE_PROJECT_ID} if FIREBASE_PROJECT_ID else {})
    else:
        firebase_admin.initialize_app()

db = firestore.client()

session = requests.Session()
retries = Retry(total=3, backoff_factor=0.5, status_forcelist=[500, 502, 503, 504])
adapter = HTTPAdapter(pool_connections=20, pool_maxsize=20, max_retries=retries)
session.mount('http://', adapter)
session.mount('https://', adapter)
DEFAULT_TIMEOUT = (2, 5)

def _doc_to_beach(doc):
    d = doc.to_dict()
    lat = as_float(d.get("latitude"))
    lon = as_float(d.get("longitude"))
    return OrderedDict([
        ("name", d.get("name")),
        ("neighborhood", d.get("neighborhood")),
        ("city", d.get("city")),
        ("state", (d.get("state") or "").upper()),
        ("latitude", lat),
        ("longitude", lon),
        ("google_maps", f"https://maps.google.com/?q={lat},{lon}" if lat is not None and lon is not None else None),
    ])

def _reorder_beach_payload(d: dict) -> OrderedDict:
    ordered = OrderedDict()
    # Ordem fixa
    order_keys = [
        "name", "neighborhood", "city", "state",
        "latitude", "longitude", "google_maps",
        "forecast", "google_weather"
    ]
    for key in order_keys:
        if key in d:
            ordered[key] = d[key]
    # Adiciona demais campos que não estão na ordem fixa
    for key, value in d.items():
        if key not in ordered:
            ordered[key] = value
    return ordered

def get_forecast_data(lat, lon):
    if lat is None or lon is None:
        return []
    with ThreadPoolExecutor(max_workers=2) as executor:
        future_m = executor.submit(
            session.get,
            "https://marine-api.open-meteo.com/v1/marine",
            params=dict(
                latitude=lat,
                longitude=lon,
                timezone=TIMEZONE,
                forecast_days=1,
                hourly="wave_height,wave_direction,wave_period,swell_wave_period,sea_surface_temperature",
            ),
            timeout=DEFAULT_TIMEOUT,
        )
        future_w = executor.submit(
            session.get,
            "https://api.open-meteo.com/v1/forecast",
            params=dict(
                latitude=lat,
                longitude=lon,
                timezone=TIMEZONE,
                forecast_days=1,
                hourly="temperature_2m,wind_speed_10m,wind_direction_10m",
            ),
            timeout=DEFAULT_TIMEOUT,
        )
        m = future_m.result().json()
        w = future_w.result().json()
    times = (m.get("hourly", {}) or {}).get("time") or []
    hm = m.get("hourly", {}) or {}
    hw = w.get("hourly", {}) or {}
    out = []
    for i in range(len(times)):
        out.append(
            OrderedDict([
                ("time", times[i]),
                ("wave_height_m", as_float((hm.get("wave_height") or [None])[i])),
                ("wave_period_s", as_float((hm.get("wave_period") or [None])[i])),
                ("wave_direction_deg", as_float((hm.get("wave_direction") or [None])[i])),
                ("sea_surface_temperature_c", as_float((hm.get("sea_surface_temperature") or [None])[i])),
                ("air_temperature_c", as_float((hw.get("temperature_2m") or [None])[i])),
                ("wind_speed_kmh", as_float((hw.get("wind_speed_10m") or [None])[i])),
                ("wind_direction_deg", as_float((hw.get("wind_direction_10m") or [None])[i]))
            ])
        )
    return out

def get_google_weather_data(lat, lon):
    base = {k: None for k in [
        "condition_text", "icon_url", "temperature_c", "apparent_temperature_c",
        "dew_point_c", "heat_index_c", "wind_chill_c", "humidity_percent",
        "uv_index", "pressure_mbar", "wind_direction", "wind_cardinal",
        "wind_speed_kmh", "wind_gust_kmh", "visibility_km", "cloud_cover",
        "thunder_probability", "precipitation_mm", "rain_probability", "condition"
    ]}
    if not GOOGLE_API_KEY or lat is None or lon is None:
        return base
    resp = session.get(
        "https://weather.googleapis.com/v1/currentConditions:lookup",
        params={
            "key": GOOGLE_API_KEY,
            "location.latitude": lat,
            "location.longitude": lon,
            "languageCode": "pt-BR",
            "unitsSystem": "METRIC"
        },
        timeout=DEFAULT_TIMEOUT,
    )
    if resp.status_code != 200:
        return base
    data = resp.json()
    if isinstance(data, list):
        data = data[0] if data else {}
    condition = data.get("weatherCondition")
    if isinstance(condition, list):
        condition = condition[0] if condition else {}
    elif not isinstance(condition, dict):
        condition = {}
    description = condition.get("description") or {}
    condition_type = condition.get("type")
    icon_base = data.get("iconBaseUri")
    base.update({
        "condition_text": description.get("text"),
        "icon_url": f"{icon_base}.png" if icon_base else (
            f"https://maps.gstatic.com/weather/v1/{condition_type.lower()}" if condition_type else None
        ),
        "temperature_c": (data.get("temperature") or {}).get("degrees"),
        "apparent_temperature_c": (data.get("feelsLikeTemperature") or {}).get("degrees"),
        "dew_point_c": (data.get("dewPoint") or {}).get("degrees"),
        "heat_index_c": (data.get("heatIndex") or {}).get("degrees"),
        "wind_chill_c": (data.get("windChill") or {}).get("degrees"),
        "humidity_percent": data.get("relativeHumidity"),
        "uv_index": data.get("uvIndex"),
        "pressure_mbar": (data.get("airPressure") or {}).get("meanSeaLevelMillibars"),
        "wind_direction": (data.get("wind") or {}).get("direction", {}).get("degrees"),
        "wind_cardinal": (data.get("wind") or {}).get("direction", {}).get("cardinal"),
        "wind_speed_kmh": (data.get("wind") or {}).get("speed", {}).get("value"),
        "wind_gust_kmh": (data.get("wind") or {}).get("gust", {}).get("value"),
        "visibility_km": (data.get("visibility") or {}).get("distance"),
        "cloud_cover": data.get("cloudCover"),
        "thunder_probability": data.get("thunderstormProbability"),
        "precipitation_mm": (data.get("precipitation") or {}).get("qpf", {}).get("quantity"),
        "rain_probability": (data.get("precipitation") or {}).get("probability", {}).get("percent"),
        "condition": condition_type,
    })
    return base

def build_beach_entry(doc):
    base = _doc_to_beach(doc)
    lat, lon = base.get("latitude"), base.get("longitude")
    base["forecast"] = get_forecast_data(lat, lon)
    base["google_weather"] = OrderedDict(get_google_weather_data(lat, lon))
    return _reorder_beach_payload(base)
    
    @app.route("/beaches", methods=["GET"])
def list_beaches():
    result = []
    for beach in db.beaches.find():
        lat = beach["latitude"]
        lon = beach["longitude"]
        result.append({
            "name": beach["name"],
            "neighborhood": beach.get("neighborhood", ""),
            "city": beach.get("city", ""),
            "state": beach.get("state", ""),
            "latitude": lat,
            "longitude": lon,
            "google_maps": f"https://maps.google.com/?q={lat},{lon}",
            "forecast": get_forecast_data(lat, lon),
            "google_weather": get_google_weather_data(lat, lon)
        })
    return jsonify(result)

@app.route("/beaches/<state>", methods=["GET"])
def list_by_state(state):
    result = []
    for beach in db.beaches.find({"state": state.upper()}):
        lat = beach["latitude"]
        lon = beach["longitude"]
        result.append({
            "name": beach["name"],
            "neighborhood": beach.get("neighborhood", ""),
            "city": beach.get("city", ""),
            "state": beach.get("state", ""),
            "latitude": lat,
            "longitude": lon,
            "google_maps": f"https://maps.google.com/?q={lat},{lon}",
            "forecast": get_forecast_data(lat, lon),
            "google_weather": get_google_weather_data(lat, lon)
        })
    return jsonify(result)


@app.get("/beaches/<state>/<name>")
def beach_by_state_and_name(state, name):
    state = (state or "").upper()
    name = unquote(name or "")
    docs = list(db.collection(BEACHES_COLLECTION).where("state", "==", state).where("name", "==", name).stream())
    if not docs:
        return jsonify({"error": "Beach not found"}), 404
    return app.response_class(
        json.dumps(build_beach_entry(docs[0]), ensure_ascii=False),
        mimetype="application/json"
    )

@app.get("/beach/<name>/forecast")
def forecast_by_name_only(name):
    name = unquote(name or "")
    docs = list(db.collection(BEACHES_COLLECTION).where("name", "==", name).stream())
    if not docs:
        return jsonify({"error": "Beach not found"}), 404
    return app.response_class(
        json.dumps(build_beach_entry(docs[0]), ensure_ascii=False),
        mimetype="application/json"
    )

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)))
