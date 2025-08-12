from urllib.parse import unquote
from flask import Flask, jsonify, request
from flask_cors import CORS
import os, json, base64, requests, time
from datetime import datetime
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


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


SESSION = requests.Session()
_adapter = HTTPAdapter(
    pool_connections=100,
    pool_maxsize=100,
    max_retries=Retry(total=2, backoff_factor=0.3, status_forcelist=[429, 500, 502, 503, 504]),
)
SESSION.mount("http://", _adapter)
SESSION.mount("https://", _adapter)
SESSION.headers.update({"Accept": "application/json", "Accept-Encoding": "gzip"})


def get_json(url, params=None, headers=None, timeout=(3.05, 8)):
    try:
        r = SESSION.get(url, params=params, headers=headers, timeout=timeout)
        if r.status_code >= 400:
            return {}
        if "json" not in r.headers.get("content-type", ""):
            return {}
        return r.json()
    except Exception:
        return {}


CACHE_TTL = 300
CACHE_FORECAST_SUM = {}
CACHE_MARINE_SUM = {}
CACHE_GOOGLE_WEATHER = {}
CACHE_FORECAST_DETAILED = {}


def _cache_get(cache, key):
    item = cache.get(key)
    if not item:
        return None
    exp, data = item
    if exp < time.time():
        cache.pop(key, None)
        return None
    return data


def _cache_set(cache, key, data):
    cache[key] = (time.time() + CACHE_TTL, data)


def _empty_forecast_summary():
    return {
        "air_temperature_c": None,
        "wind_speed_kmh": None,
        "wind_direction_deg": None,
        "humidity_percent": None,
        "surface_pressure": None,
    }


def _empty_marine_summary():
    return {
        "wave_height_m": None,
        "wave_direction_deg": None,
        "wave_period_s": None,
        "swell_period_s": None,
        "sea_surface_temperature_c": None,
    }


def _empty_google_weather():
    return {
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


def _now_iso():
    return datetime.now(ZoneInfo(os.getenv("TIMEZONE", "America/Sao_Paulo"))).strftime("%Y-%m-%dT%H:00")


def get_forecast_summary(lat, lon):
    key = f"{lat:.3f},{lon:.3f}"
    cached = _cache_get(CACHE_FORECAST_SUM, key)
    if cached is not None:
        return cached
    out = _empty_forecast_summary()
    try:
        data = get_json(
            "https://api.open-meteo.com/v1/forecast",
            params=dict(
                latitude=lat,
                longitude=lon,
                timezone=os.getenv("TIMEZONE", "America/Sao_Paulo"),
                hourly="temperature_2m,wind_speed_10m,wind_direction_10m,relative_humidity_2m,surface_pressure",
                wind_speed_unit="kmh",
            ),
        )
        hourly = data.get("hourly", {}) or {}
        times = hourly.get("time") or []
        if times:
            now = _now_iso()
            idx = 0
            for i, t in enumerate(times):
                if t <= now:
                    idx = i
                else:
                    break
            out = {
                "air_temperature_c": as_float((hourly.get("temperature_2m") or [None])[idx]),
                "wind_speed_kmh": as_float((hourly.get("wind_speed_10m") or [None])[idx]),
                "wind_direction_deg": as_float((hourly.get("wind_direction_10m") or [None])[idx]),
                "humidity_percent": as_float((hourly.get("relative_humidity_2m") or [None])[idx]),
                "surface_pressure": as_float((hourly.get("surface_pressure") or [None])[idx]),
            }
        _cache_set(CACHE_FORECAST_SUM, key, out)
    except Exception:
        pass
    return out


def get_marine_summary(lat, lon):
    key = f"{lat:.3f},{lon:.3f}"
    cached = _cache_get(CACHE_MARINE_SUM, key)
    if cached is not None:
        return cached
    out = _empty_marine_summary()
    try:
        data = get_json(
            "https://marine-api.open-meteo.com/v1/marine",
            params=dict(
                latitude=lat,
                longitude=lon,
                timezone=os.getenv("TIMEZONE", "America/Sao_Paulo"),
                hourly="wave_height,wave_direction,wave_period,swell_wave_period,sea_surface_temperature",
            ),
        )
        hourly = data.get("hourly", {}) or {}
        times = hourly.get("time") or []
        if times:
            now = _now_iso()
            idx = 0
            for i, t in enumerate(times):
                if t <= now:
                    idx = i
                else:
                    break
            out = {
                "wave_height_m": as_float((hourly.get("wave_height") or [None])[idx]),
                "wave_direction_deg": as_float((hourly.get("wave_direction") or [None])[idx]),
                "wave_period_s": as_float((hourly.get("wave_period") or [None])[idx]),
                "swell_period_s": as_float((hourly.get("swell_wave_period") or [None])[idx]),
                "sea_surface_temperature_c": as_float((hourly.get("sea_surface_temperature") or [None])[idx]),
            }
        _cache_set(CACHE_MARINE_SUM, key, out)
    except Exception:
        pass
    return out


def get_forecast_data(lat, lon):
    key = f"{lat:.3f},{lon:.3f}"
    cached = _cache_get(CACHE_FORECAST_DETAILED, key)
    if cached is not None:
        return cached
    out = []
    try:
        m = get_json(
            "https://marine-api.open-meteo.com/v1/marine",
            params=dict(
                latitude=lat,
                longitude=lon,
                timezone=os.getenv("TIMEZONE", "America/Sao_Paulo"),
                hourly="wave_height,wave_direction,wave_period,swell_wave_period,sea_surface_temperature",
            ),
        )
        w = get_json(
            "https://api.open-meteo.com/v1/forecast",
            params=dict(
                latitude=lat,
                longitude=lon,
                timezone=os.getenv("TIMEZONE", "America/Sao_Paulo"),
                hourly="temperature_2m,wind_speed_10m,wind_direction_10m",
                wind_speed_unit="kmh",
            ),
        )
        times = (m.get("hourly", {}) or {}).get("time") or []
        hm = m.get("hourly", {}) or {}
        hw = w.get("hourly", {}) or {}
        for i, t in enumerate(times):
            out.append({
                "time": t,
                "wave_height_m": as_float((hm.get("wave_height") or [None])[i]),
                "wave_period_s": as_float((hm.get("wave_period") or [None])[i]),
                "wave_direction_deg": as_float((hm.get("wave_direction") or [None])[i]),
                "sea_surface_temperature_c": as_float((hm.get("sea_surface_temperature") or [None])[i]),
                "air_temperature_c": as_float((hw.get("temperature_2m") or [None])[i]),
                "wind_speed_kmh": as_float((hw.get("wind_speed_10m") or [None])[i]),
                "wind_direction_deg": as_float((hw.get("wind_direction_10m") or [None])[i]),
            })
        _cache_set(CACHE_FORECAST_DETAILED, key, out)
    except Exception:
        pass
    return out


def get_google_weather_data(lat, lon):
    if not GOOGLE_API_KEY:
        return {}
    key = f"{lat:.3f},{lon:.3f}"
    cached = _cache_get(CACHE_GOOGLE_WEATHER, key)
    if cached is not None:
        return cached
    url = "https://weather.googleapis.com/v1/currentConditions:lookup"
    hdr = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": GOOGLE_API_KEY,
        "X-Goog-FieldMask": "currentConditions",
    }
    try:
        r = SESSION.get(
            url,
            params={"location.latitude": float(lat), "location.longitude": float(lon)},
            headers=hdr,
            timeout=(3.05, 8),
        )
        ct = r.headers.get("content-type", "")
        if r.status_code >= 400 or "json" not in ct:
            try:
                body = r.text[:200]
            except Exception:
                body = ""
            print("google weather error", r.status_code, ct, body)
            return {}
        data = r.json() if r.content else {}
    except Exception as e:
        print("google weather exception", e)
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

    condition = (cc.get("weatherCondition") or {}).get("type") or ""
    wind_deg = _num(cc, "wind", "direction", "degrees")
    out = {
        "condition_text": (cc.get("weatherCondition") or {}).get("description", {}).get("text"),
        "icon_url": f"https://maps.gstatic.com/weather/v1/{condition.lower()}" if condition else None,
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
        "condition": condition.upper() or None,
    }
    _cache_set(CACHE_GOOGLE_WEATHER, key, out)
    return out


import firebase_admin
from firebase_admin import credentials, firestore

app = Flask(__name__)
app.url_map.strict_slashes = False
CORS(app)

# >>> MANTER A CHAVE QUE JÁ EXISTE NO PROJETO <<<
# Ex.: GOOGLE_API_KEY = "...."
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


def _doc_to_beach(doc):
    d = doc.to_dict()
    lat = as_float(d.get("latitude"))
    lon = as_float(d.get("longitude"))
    gm = d.get("google_maps")
    if not gm and lat is not None and lon is not None:
        gm = f"https://maps.google.com/?q={lat},{lon}"
    return {
        "name": d.get("name"),
        "neighborhood": d.get("neighborhood"),
        "city": d.get("city"),
        "state": (d.get("state") or "").upper(),
        "latitude": lat,
        "longitude": lon,
        "google_maps": gm,
    }


def _build_item(base):
    return {
        "name": base["name"],
        "neighborhood": base["neighborhood"],
        "city": base["city"],
        "state": base["state"],
        "latitude": base["latitude"],
        "longitude": base["longitude"],
        "google_maps": base["google_maps"],
        "forecast": _empty_forecast_summary(),
        "marine": _empty_marine_summary(),
        "google_weather": _empty_google_weather(),
    }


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
        limit = int(request.args.get("limit", "200"))
        items = []
        futures = []
        with ThreadPoolExecutor(max_workers=int(os.getenv("WORKERS", "16"))) as ex:
            for i, doc in enumerate(db.collection(BEACHES_COLLECTION).stream()):
                if i >= limit:
                    break
                base = _doc_to_beach(doc)
                item = _build_item(base)
                items.append(item)
                lat, lon = base["latitude"], base["longitude"]
                if lat is not None and lon is not None:
                    idx = len(items) - 1
                    futures.append((idx, "forecast", ex.submit(get_forecast_summary, lat, lon)))
                    futures.append((idx, "marine", ex.submit(get_marine_summary, lat, lon)))
                    futures.append((idx, "google_weather", ex.submit(get_google_weather_data, lat, lon)))
        for idx, key, fut in futures:
            try:
                items[idx][key] = fut.result()
            except Exception:
                if key == "forecast":
                    items[idx][key] = _empty_forecast_summary()
                elif key == "marine":
                    items[idx][key] = _empty_marine_summary()
                else:
                    items[idx][key] = {}
        return jsonify(items)
    except Exception as e:
        return jsonify({"error": f"/beaches -> {e}"}), 500


@app.get("/beaches/<state>")
def list_by_state(state):
    try:
        state = (state or "").upper()
        limit = int(request.args.get("limit", "200"))
        items = []
        futures = []
        query = db.collection(BEACHES_COLLECTION).where("state", "==", state)
        with ThreadPoolExecutor(max_workers=int(os.getenv("WORKERS", "16"))) as ex:
            for i, doc in enumerate(query.stream()):
                if i >= limit:
                    break
                base = _doc_to_beach(doc)
                item = _build_item(base)
                items.append(item)
                lat, lon = base["latitude"], base["longitude"]
                if lat is not None and lon is not None:
                    idx = len(items) - 1
                    futures.append((idx, "forecast", ex.submit(get_forecast_summary, lat, lon)))
                    futures.append((idx, "marine", ex.submit(get_marine_summary, lat, lon)))
                    futures.append((idx, "google_weather", ex.submit(get_google_weather_data, lat, lon)))
        for idx, key, fut in futures:
            try:
                items[idx][key] = fut.result()
            except Exception:
                if key == "forecast":
                    items[idx][key] = _empty_forecast_summary()
                elif key == "marine":
                    items[idx][key] = _empty_marine_summary()
                else:
                    items[idx][key] = {}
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
        item = {
            "name": base["name"],
            "neighborhood": base["neighborhood"],
            "city": base["city"],
            "state": base["state"],
            "latitude": base["latitude"],
            "longitude": base["longitude"],
            "google_maps": base["google_maps"],
            "forecast": [],
            "google_weather": _empty_google_weather(),
        }
        lat, lon = base["latitude"], base["longitude"]
        if lat is not None and lon is not None:
            item["forecast"] = get_forecast_data(lat, lon)
            gw = get_google_weather_data(lat, lon)
            item["google_weather"] = gw if gw else {}
        else:
            item["forecast"] = []
            item["google_weather"] = {}
        return jsonify(item)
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
        item = {
            "name": base["name"],
            "neighborhood": base["neighborhood"],
            "city": base["city"],
            "state": base["state"],
            "latitude": base["latitude"],
            "longitude": base["longitude"],
            "google_maps": base["google_maps"],
            "forecast": [],
            "google_weather": _empty_google_weather(),
        }
        lat, lon = base["latitude"], base["longitude"]
        if lat is not None and lon is not None:
            item["forecast"] = get_forecast_data(lat, lon)
            gw = get_google_weather_data(lat, lon)
            item["google_weather"] = gw if gw else {}
        else:
            item["forecast"] = []
            item["google_weather"] = {}
        return jsonify(item)
    except Exception as e:
        return jsonify({"error": f"/beach/{name}/forecast -> {e}"}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)))

