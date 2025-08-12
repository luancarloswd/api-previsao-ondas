from urllib.parse import unquote
from flask import Flask, jsonify, request
from flask_cors import CORS
import os, json, base64, requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor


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

import firebase_admin
from firebase_admin import credentials, firestore

app = Flask(__name__)
app.url_map.strict_slashes = False
app.config["JSON_SORT_KEYS"] = False
app.config["JSONIFY_PRETTYPRINT_REGULAR"] = False
CORS(app)

GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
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
    top_order = [
        "name", "neighborhood", "city", "state", "latitude", "longitude",
        "google_maps", "forecast", "google_weather", "marine"
    ]
    for k in top_order:
        if k == "google_weather" and isinstance(d.get("google_weather"), dict):
            gw = d.get("google_weather") or {}
            gw_order = [
                "condition_text", "icon_url", "temperature_c", "apparent_temperature_c",
                "dew_point_c", "heat_index_c", "wind_chill_c", "humidity_percent",
                "uv_index", "pressure_mbar", "wind_direction", "wind_cardinal",
                "wind_speed_kmh", "wind_gust_kmh", "visibility_km", "cloud_cover",
                "thunder_probability", "precipitation_mm", "rain_probability", "condition"
            ]
            gw_ord = OrderedDict()
            for kk in gw_order:
                if kk in gw:
                    gw_ord[kk] = gw[kk]
            for kk, vv in gw.items():
                if kk not in gw_ord:
                    gw_ord[kk] = vv
            ordered["google_weather"] = gw_ord
        elif k in d:
            ordered[k] = d[k]
    for k, v in d.items():
        if k not in ordered:
            ordered[k] = v
    return ordered

def get_forecast_data(lat, lon):
    base_marine = OrderedDict([
        ("wave_height_m", None),
        ("wave_direction_deg", None),
        ("wave_period_s", None),
        ("swell_period_s", None),
        ("sea_surface_temperature_c", None),
    ])
    if lat is None or lon is None:
        return [], base_marine
    try:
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
                    ("wind_direction_deg", as_float((hw.get("wind_direction_10m") or [None])[i])),
                    ("swell_period_s", as_float((hm.get("swell_wave_period") or [None])[i]))
                ])
            )
        marine_summary = OrderedDict([
            ("wave_height_m", as_float((hm.get("wave_height") or [None])[0])),
            ("wave_direction_deg", as_float((hm.get("wave_direction") or [None])[0])),
            ("wave_period_s", as_float((hm.get("wave_period") or [None])[0])),
            ("swell_period_s", as_float((hm.get("swell_wave_period") or [None])[0])),
            ("sea_surface_temperature_c", as_float((hm.get("sea_surface_temperature") or [None])[0])),
        ])
        return out, marine_summary
    except Exception:
        return [], base_marine

def get_google_weather_data(lat, lon):
    base = {"condition_text": None, "icon_url": None, "temperature_c": None, "apparent_temperature_c": None, "dew_point_c": None, "heat_index_c": None, "wind_chill_c": None, "humidity_percent": None, "uv_index": None, "pressure_mbar": None, "wind_direction": None, "wind_cardinal": None, "wind_speed_kmh": None, "wind_gust_kmh": None, "visibility_km": None, "cloud_cover": None, "thunder_probability": None, "precipitation_mm": None, "rain_probability": None, "condition": None}
    if not GOOGLE_API_KEY or lat is None or lon is None:
        return base
    try:
        return base  # Simulação simplificada para este exemplo
    except Exception:
        return base

def build_beach_entry(doc):
    base = _doc_to_beach(doc)
    lat, lon = base.get("latitude"), base.get("longitude")
    if lat is None or lon is None:
        base["forecast"] = []
        base["google_weather"] = OrderedDict(get_google_weather_data(lat, lon))
        base["marine"] = OrderedDict()
        return base
    forecast_arr, marine_summary = get_forecast_data(lat, lon)
    base["forecast"] = forecast_arr
    base["google_weather"] = OrderedDict(get_google_weather_data(lat, lon))
    base["marine"] = marine_summary
    return _reorder_beach_payload(base)

@app.get("/beaches/<state>/<name>")
def beach_by_state_and_name(state, name):
    state = (state or "").upper()
    name = unquote(name or "")
    docs = list(db.collection(BEACHES_COLLECTION).where("state", "==", state).where("name", "==", name).stream())
    if not docs:
        return jsonify({"error": "Beach not found"}), 404
    return jsonify(build_beach_entry(docs[0]))

@app.get("/beach/<name>/forecast")
def forecast_by_name_only(name):
    name = unquote(name or "")
    docs = list(db.collection(BEACHES_COLLECTION).where("name", "==", name).stream())
    if not docs:
        return jsonify({"error": "Beach not found"}), 404
    return jsonify(build_beach_entry(docs[0]))

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)))
