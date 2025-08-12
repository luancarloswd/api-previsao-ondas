from urllib.parse import unquote
from flask import Flask, jsonify, request
from flask_cors import CORS
import os, json, base64, requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

# =========================
# Config Flask
# =========================
app = Flask(__name__)
app.url_map.strict_slashes = False
app.config["JSON_SORT_KEYS"] = False
app.config["JSONIFY_PRETTYPRINT_REGULAR"] = False
CORS(app)

# =========================
# Variáveis de ambiente
# =========================
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
BEACHES_COLLECTION = os.getenv("BEACHES_COLLECTION", "beaches")
TIMEZONE = os.getenv("TIMEZONE", "America/Sao_Paulo")
FIREBASE_PROJECT_ID = os.getenv("FIREBASE_PROJECT_ID")

# =========================
# Firebase Admin (substitui Mongo/Render)
# =========================
import firebase_admin
from firebase_admin import credentials, firestore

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
        firebase_admin.initialize_app()

db = firestore.client()

# =========================
# HTTP session (retry/pool)
# =========================
session = requests.Session()
retries = Retry(total=3, backoff_factor=0.5, status_forcelist=[500, 502, 503, 504])
adapter = HTTPAdapter(pool_connections=20, pool_maxsize=20, max_retries=retries)
session.mount('http://', adapter)
session.mount('https://', adapter)
DEFAULT_TIMEOUT = (3, 10)

# =========================
# Utils
# =========================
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


def _reorder_beach_payload(d: dict) -> OrderedDict:
    """Garante ordem EXATA:
    name, neighborhood, city, state, latitude, longitude, google_maps,
    forecast, google_weather. Também reordena os itens do forecast
    e as chaves internas de google_weather.
    """
    ordered = OrderedDict()

    # Top-level
    top_order = [
        "name", "neighborhood", "city", "state", "latitude", "longitude",
        "google_maps", "forecast", "google_weather"
    ]

    # forecast item order
    fc_order = [
        "time", "wave_height_m", "wave_period_s", "wave_direction_deg",
        "sea_surface_temperature_c", "swell_period_s", "air_temperature_c",
        "wind_speed_kmh", "wind_direction_deg"
    ]

    # google_weather order
    gw_order = [
        "condition_text", "icon_url", "temperature_c", "apparent_temperature_c",
        "dew_point_c", "heat_index_c", "wind_chill_c", "humidity_percent",
        "uv_index", "pressure_mbar", "wind_direction", "wind_cardinal",
        "wind_speed_kmh", "wind_gust_kmh", "visibility_km", "cloud_cover",
        "thunder_probability", "precipitation_mm", "rain_probability", "condition"
    ]

    for k in top_order:
        if k == "forecast" and isinstance(d.get("forecast"), list):
            new_list = []
            for it in d.get("forecast"):
                if isinstance(it, dict):
                    o = OrderedDict()
                    for kk in fc_order:
                        if kk in it:
                            o[kk] = it[kk]
                    # campos extras
                    for kk, vv in it.items():
                        if kk not in o:
                            o[kk] = vv
                    new_list.append(o)
                else:
                    new_list.append(it)
            ordered["forecast"] = new_list
        elif k == "google_weather" and isinstance(d.get("google_weather"), dict):
            gw = d.get("google_weather") or {}
            go = OrderedDict()
            for kk in gw_order:
                if kk in gw:
                    go[kk] = gw[kk]
            for kk, vv in gw.items():
                if kk not in go:
                    go[kk] = vv
            ordered["google_weather"] = go
        elif k in d:
            ordered[k] = d[k]

    # quaisquer extras vão ao final
    for k, v in d.items():
        if k not in ordered:
            ordered[k] = v
    return ordered

# =========================
# Dados externos
# =========================
def get_forecast_data(lat, lon):
    """Retorna lista horária com dados MARINHOS + ATMOSFÉRICOS na ordem exigida."""
    if lat is None or lon is None:
        return []
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            future_m = executor.submit(
                session.get,
                "https://marine-api.open-meteo.com/v1/marine",
                params=dict(
                    latitude=lat, longitude=lon, timezone=TIMEZONE, forecast_days=1,
                    hourly="wave_height,wave_direction,wave_period,swell_wave_period,sea_surface_temperature",
                ),
                timeout=DEFAULT_TIMEOUT,
            )
            future_w = executor.submit(
                session.get,
                "https://api.open-meteo.com/v1/forecast",
                params=dict(
                    latitude=lat, longitude=lon, timezone=TIMEZONE, forecast_days=1,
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
            item = OrderedDict([
                ("time", times[i]),
                ("wave_height_m", as_float((hm.get("wave_height") or [None])[i])),
                ("wave_period_s", as_float((hm.get("wave_period") or [None])[i])),
                ("wave_direction_deg", as_float((hm.get("wave_direction") or [None])[i])),
                ("sea_surface_temperature_c", as_float((hm.get("sea_surface_temperature") or [None])[i])),
                ("swell_period_s", as_float((hm.get("swell_wave_period") or [None])[i])),
                ("air_temperature_c", as_float((hw.get("temperature_2m") or [None])[i])),
                ("wind_speed_kmh", as_float((hw.get("wind_speed_10m") or [None])[i])),
                ("wind_direction_deg", as_float((hw.get("wind_direction_10m") or [None])[i])),
            ])
            out.append(item)
        return out
    except Exception as e:
        print(f"[FORECAST ERROR] {e}")
        return []


def get_google_weather_data(lat, lon):
    """Shape completo mesmo em falha (valores None)."""
    base = {
        "condition_text": None,
        "icon_url": None,
        "temperature_c": None,
        "apparent_temperature_c": None,
        "dew_point_c": None,
        "heat_index_c": None,
        "wind_chill_c": None,
        "humidity_percent": None,
        "uv_index": None,
        "pressure_mbar": None,
        "wind_direction": None,
        "wind_cardinal": None,
        "wind_speed_kmh": None,
        "wind_gust_kmh": None,
        "visibility_km": None,
        "cloud_cover": None,
        "thunder_probability": None,
        "precipitation_mm": None,
        "rain_probability": None,
        "condition": None,
    }

    if not GOOGLE_API_KEY or lat is None or lon is None:
        return base

    try:
        url = "https://weather.googleapis.com/v1/currentConditions:lookup"
        headers = {"Accept": "application/json", "X-Goog-Api-Key": GOOGLE_API_KEY}
        params = {
            "location.latitude": float(lat),
            "location.longitude": float(lon),
            "key": GOOGLE_API_KEY,
        }
        r = session.get(url, headers=headers, params=params, timeout=DEFAULT_TIMEOUT)
        if r.status_code >= 400:
            try:
                print(f"[GW] {r.status_code}", r.json())
            except Exception:
                print(f"[GW] {r.status_code} raw", r.text[:300])
            return base
        data = r.json()
        cc = data.get("currentConditions")
        if isinstance(cc, list) and cc:
            cc = cc[0]
        if not isinstance(cc, dict):
            cc = data if isinstance(data, dict) else {}

        # Extrações tolerantes
        def _gf(path, coerce_float=False):
            cur = cc
            try:
                for k in path:
                    cur = (cur or {}).get(k)
                return as_float(cur) if coerce_float else cur
            except Exception:
                return None

        cond_type = ((_gf(["weatherCondition", "type"]) or "").strip() or None)
        base.update({
            "condition_text": _gf(["weatherCondition", "description", "text"]) ,
            "icon_url": f"https://maps.gstatic.com/weather/v1/{(cond_type or '').lower()}" if cond_type else None,
            "temperature_c": _gf(["temperature", "degrees"], True),
            "apparent_temperature_c": _gf(["feelsLikeTemperature", "degrees"], True),
            "dew_point_c": _gf(["dewPoint", "degrees"], True),
            "heat_index_c": _gf(["heatIndex", "degrees"], True),
            "wind_chill_c": _gf(["windChill", "degrees"], True),
            "humidity_percent": _gf(["relativeHumidity"], True),
            "uv_index": _gf(["uvIndex", "value"], True) or _gf(["uvIndex"], True),
            "pressure_mbar": _gf(["airPressure", "meanSeaLevelMillibars"], True) or _gf(["airPressure", "value"], True),
            "wind_direction": _gf(["wind", "direction", "degrees"], True),
            "wind_cardinal": deg_to_cardinal(_gf(["wind", "direction", "degrees"], True)),
            "wind_speed_kmh": _gf(["wind", "speed", "value"], True),
            "wind_gust_kmh": _gf(["wind", "gust", "value"], True),
            "visibility_km": _gf(["visibility", "distance"], True) or _gf(["visibility"], True),
            "cloud_cover": _gf(["cloudCover"], True),
            "thunder_probability": _gf(["thunderstormProbability"], True),
            "precipitation_mm": _gf(["precipitation", "qpf", "quantity"], True) or _gf(["precipitation", "intensity", "value"], True),
            "rain_probability": _gf(["precipitation", "probability", "percent"], True),
            "condition": (cond_type or '').upper() if cond_type else None,
        })
        return base
    except Exception as e:
        print(f"[GW] Exception: {e}")
        return base

# =========================
# Builders
# =========================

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


def build_beach_entry(doc):
    base = _doc_to_beach(doc)
    lat, lon = base.get("latitude"), base.get("longitude")
    base["forecast"] = get_forecast_data(lat, lon)
    base["google_weather"] = _reorder_beach_payload({"google_weather": get_google_weather_data(lat, lon)}).get("google_weather", {})
    return _reorder_beach_payload(base)

# =========================
# Endpoints (mesmos paths do Mongo/Render)
# =========================
@app.get("/beaches")
def list_beaches():
    items = []
    for doc in db.collection(BEACHES_COLLECTION).stream():
        items.append(build_beach_entry(doc))
    return jsonify(items)


@app.get("/beaches/<state>")
def list_by_state(state):
    state = (state or "").upper()
    items = []
    for doc in db.collection(BEACHES_COLLECTION).where("state", "==", state).stream():
        items.append(build_beach_entry(doc))
    return jsonify(items)


@app.get("/beaches/<state>/<name>")
def find_by_state_and_name(state, name):
    state = (state or "").upper()
    name = unquote(name or "")
    docs = list(
        db.collection(BEACHES_COLLECTION)
          .where("state", "==", state)
          .where("name", "==", name)
          .stream()
    )
    if not docs:
        return jsonify({"error": "Beach not found."}), 404
    return jsonify(build_beach_entry(docs[0]))


@app.get("/beach/<name>/forecast")
def forecast_by_name(name):
    name = unquote(name or "")
    docs = list(db.collection(BEACHES_COLLECTION).where("name", "==", name).stream())
    if not docs:
        return jsonify({"error": "Beach not found."}), 404
    return jsonify(build_beach_entry(docs[0]))


# =========================
# Main
# =========================
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)))
