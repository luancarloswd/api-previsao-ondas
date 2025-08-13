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
from flask import send_file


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
try:
    app.json.sort_keys = False
except Exception:
    pass
app.config["JSON_SORT_KEYS"] = False
app.config["JSONIFY_PRETTYPRINT_REGULAR"] = False
CORS(app)

GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY") or "AIzaSyByiDrtIP05T3fIhFWejFgFvhWmjVk5Ju4"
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

def build_full_entry(doc):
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
        ("forecast", d.get("forecast")),
        ("google_weather", d.get("google_weather"))
    ])

@app.get("/beaches")
def get_all_beaches():
    docs = list(db.collection(BEACHES_COLLECTION).stream())
    beaches = [build_full_entry(doc) for doc in docs]
    return app.response_class(
        json.dumps(beaches, ensure_ascii=False),
        mimetype="application/json"
    )

@app.get("/beaches/<state>")
def get_beaches_by_state(state):
    state = (state or "").upper()
    docs = list(db.collection(BEACHES_COLLECTION).where("state", "==", state).stream())
    beaches = [build_full_entry(doc) for doc in docs]
    return app.response_class(
        json.dumps(beaches, ensure_ascii=False),
        mimetype="application/json"
    )

def _reorder_beach_payload(d: dict) -> OrderedDict:
    ordered = OrderedDict()
    order_keys = [
        "name", "neighborhood", "city", "state",
        "latitude", "longitude", "google_maps",
        "forecast", "google_weather"
    ]
    for key in order_keys:
        if key in d:
            ordered[key] = d[key]
    for key, value in d.items():
        if key not in ordered:
            ordered[key] = value
    return ordered

# --- Coleta de dados ---

def get_forecast_data(lat, lon):
    """Retorna lista horária (24h) com os campos exigidos: time, wave_*, air_temperature_c, wind_*"""
    if lat is None or lon is None:
        return []
    # Open-Meteo: mar + tempo
    marine = session.get(
        "https://marine-api.open-meteo.com/v1/marine",
        params=dict(
            latitude=lat,
            longitude=lon,
            timezone=TIMEZONE,
            forecast_days=1,
            hourly="wave_height,wave_direction,wave_period,swell_wave_period,sea_surface_temperature",
        ),
        timeout=DEFAULT_TIMEOUT,
    ).json()
    weather = session.get(
        "https://api.open-meteo.com/v1/forecast",
        params=dict(
            latitude=lat,
            longitude=lon,
            timezone=TIMEZONE,
            forecast_days=1,
            hourly="temperature_2m,wind_speed_10m,wind_direction_10m",
        ),
        timeout=DEFAULT_TIMEOUT,
    ).json()

    times = (marine.get("hourly", {}) or {}).get("time") or []
    hm = marine.get("hourly", {}) or {}
    hw = weather.get("hourly", {}) or {}
    out = []
    for i in range(len(times)):
        out.append(OrderedDict([
            ("time", times[i]),
            ("wave_height_m", as_float((hm.get("wave_height") or [None])[i])),
            ("wave_period_s", as_float((hm.get("wave_period") or [None])[i])),
            ("wave_direction_deg", as_float((hm.get("wave_direction") or [None])[i])),
            ("sea_surface_temperature_c", as_float((hm.get("sea_surface_temperature") or [None])[i])),
            ("air_temperature_c", as_float((hw.get("temperature_2m") or [None])[i])),
            ("wind_speed_kmh", as_float((hw.get("wind_speed_10m") or [None])[i])),
            ("wind_direction_deg", as_float((hw.get("wind_direction_10m") or [None])[i])),
        ]))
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
            "unitsSystem": "METRIC",
        },
        timeout=DEFAULT_TIMEOUT,
    )
    if resp.status_code != 200:
        return base
    data = resp.json()
    if isinstance(data, list):
        data = data[0] if data else {}
    wc = data.get("weatherCondition")
    if isinstance(wc, list):
        wc = wc[0] if wc else {}
    elif not isinstance(wc, dict):
        wc = {}

    base.update({
        "condition_text": (wc.get("description") or {}).get("text"),
        "icon_url": f"{data.get('iconBaseUri')}.png" if data.get("iconBaseUri") else None,
        "temperature_c": (data.get("temperature") or {}).get("degrees"),
        "apparent_temperature_c": (data.get("feelsLikeTemperature") or {}).get("degrees"),
        "dew_point_c": (data.get("dewPoint") or {}).get("degrees"),
        "heat_index_c": (data.get("heatIndex") or {}).get("degrees"),
        "wind_chill_c": (data.get("windChill") or {}).get("degrees"),
        "humidity_percent": data.get("relativeHumidity"),
        "uv_index": data.get("uvIndex"),
        "pressure_mbar": (data.get("airPressure") or {}).get("meanSeaLevelMillibars"),
        "wind_direction": ((data.get("wind") or {}).get("direction") or {}).get("degrees"),
        "wind_cardinal": ((data.get("wind") or {}).get("direction") or {}).get("cardinal"),
        "wind_speed_kmh": ((data.get("wind") or {}).get("speed") or {}).get("value"),
        "wind_gust_kmh": ((data.get("wind") or {}).get("gust") or {}).get("value"),
        "visibility_km": (data.get("visibility") or {}).get("distance"),
        "cloud_cover": data.get("cloudCover"),
        "thunder_probability": data.get("thunderstormProbability"),
        "precipitation_mm": (((data.get("precipitation") or {}).get("qpf") or {}).get("quantity")),
        "rain_probability": (((data.get("precipitation") or {}).get("probability") or {}).get("percent")),
        "condition": wc.get("type"),
    })
    return base

# --- Helpers completos ---

def _doc_to_beach_full(doc):
    d = doc.to_dict()
    lat = as_float(d.get("latitude"))
    lon = as_float(d.get("longitude"))
    base = OrderedDict([
        ("name", d.get("name")),
        ("neighborhood", d.get("neighborhood")),
        ("city", d.get("city")),
        ("state", (d.get("state") or "").upper()),
        ("latitude", lat),
        ("longitude", lon),
        ("google_maps", f"https://maps.google.com/?q={lat},{lon}" if lat is not None and lon is not None else None),
    ])
    base["forecast"] = get_forecast_data(lat, lon)
    base["google_weather"] = OrderedDict(get_google_weather_data(lat, lon))
    return _reorder_beach_payload(base)

# --- Endpoints completos (NÃO altera /beaches e /beaches/<state>) ---

@app.get("/beaches/<state>/<name>")
def beach_by_state_and_name(state, name):
    state = (state or "").upper()
    name = unquote(name or "")
    docs = list(db.collection(BEACHES_COLLECTION)
                .where("state", "==", state)
                .where("name", "==", name)
                .stream())
    if not docs:
        return jsonify({"error": "Beach not found"}), 404
    payload = _doc_to_beach_full(docs[0])
    return app.response_class(
        json.dumps(payload, ensure_ascii=False),
        mimetype="application/json"
    )

@app.get("/beach/<name>/forecast")
def beach_forecast_by_name(name):
    name = unquote(name or "")
    docs = list(db.collection(BEACHES_COLLECTION)
                .where("name", "==", name)
                .stream())
    if not docs:
        return jsonify({"error": "Beach not found"}), 404
    payload = _doc_to_beach_full(docs[0])
    return app.response_class(
        json.dumps(payload, ensure_ascii=False),
        mimetype="application/json"
    )
    
@app.get("/ondas.gif")
def serve_ondas_gif():
    gif_path = os.path.join(os.path.dirname(__file__), "python", "ondas.gif")
    if not os.path.exists(gif_path):
        return jsonify({"error": "Arquivo não encontrado"}), 404
    return send_file(gif_path, mimetype="image/gif")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)))
