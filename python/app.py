from urllib.parse import unquote
from flask import Flask, jsonify, request
from flask_cors import CORS
import os
import json
import base64
from concurrent.futures import ThreadPoolExecutor

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


def as_float(v):
    try:
        return float(v)
    except Exception:
        return None


def deg_to_cardinal(deg):
    if deg is None:
        return None
    dirs = [
        "NORTH",
        "NORTH_NORTHEAST",
        "NORTHEAST",
        "EAST_NORTHEAST",
        "EAST",
        "EAST_SOUTHEAST",
        "SOUTHEAST",
        "SOUTH_SOUTHEAST",
        "SOUTH",
        "SOUTH_SOUTHWEST",
        "SOUTHWEST",
        "WEST_SOUTHWEST",
        "WEST",
        "WEST_NORTHWEST",
        "NORTHWEST",
        "NORTH_NORTHWEST",
    ]
    i = int((deg % 360) / 22.5 + 0.5) % 16
    return dirs[i]


import firebase_admin
from firebase_admin import credentials, firestore


app = Flask(__name__)
app.url_map.strict_slashes = False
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


# requests session with retries
SESSION = requests.Session()
retries = Retry(total=2, backoff_factor=0.3, status_forcelist=[429, 500, 502, 503, 504])
adapter = HTTPAdapter(pool_connections=100, pool_maxsize=100, max_retries=retries)
SESSION.mount("http://", adapter)
SESSION.mount("https://", adapter)
SESSION.headers.update({"Accept": "application/json", "Accept-Encoding": "gzip"})
TIMEOUT = (2, 5)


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


def _forecast_summary_base():
    return {
        "air_temperature_c": None,
        "wind_speed_kmh": None,
        "wind_direction_deg": None,
        "humidity_percent": None,
        "surface_pressure": None,
    }


def _marine_summary_base():
    return {
        "wave_height_m": None,
        "wave_direction_deg": None,
        "wave_period_s": None,
        "swell_period_s": None,
        "sea_surface_temperature_c": None,
    }


def get_forecast_summary(lat, lon):
    base = _forecast_summary_base()
    if lat is None or lon is None:
        return base
    try:
        params = {
            "latitude": lat,
            "longitude": lon,
            "hourly": "temperature_2m,wind_speed_10m,wind_direction_10m,relative_humidity_2m,surface_pressure",
            "wind_speed_unit": "kmh",
        }
        r = SESSION.get("https://api.open-meteo.com/v1/forecast", params=params, timeout=TIMEOUT)
        if r.status_code >= 400:
            return base
        data = r.json()
        hourly = data.get("hourly") or {}

        def last_valid(arr):
            if isinstance(arr, list):
                for v in reversed(arr):
                    val = as_float(v)
                    if val is not None:
                        return val
            return None

        base.update({
            "air_temperature_c": last_valid(hourly.get("temperature_2m")),
            "wind_speed_kmh": last_valid(hourly.get("wind_speed_10m")),
            "wind_direction_deg": last_valid(hourly.get("wind_direction_10m")),
            "humidity_percent": last_valid(hourly.get("relative_humidity_2m")),
            "surface_pressure": last_valid(hourly.get("surface_pressure")),
        })
        return base
    except Exception:
        return base


def get_marine_summary(lat, lon):
    base = _marine_summary_base()
    if lat is None or lon is None:
        return base
    try:
        params = {
            "latitude": lat,
            "longitude": lon,
            "hourly": "wave_height,wave_direction,wave_period,swell_wave_period,sea_surface_temperature",
        }
        r = SESSION.get("https://marine-api.open-meteo.com/v1/marine", params=params, timeout=TIMEOUT)
        if r.status_code >= 400:
            return base
        data = r.json()
        hourly = data.get("hourly") or {}

        def last_valid(arr):
            if isinstance(arr, list):
                for v in reversed(arr):
                    val = as_float(v)
                    if val is not None:
                        return val
            return None

        base.update({
            "wave_height_m": last_valid(hourly.get("wave_height")),
            "wave_direction_deg": last_valid(hourly.get("wave_direction")),
            "wave_period_s": last_valid(hourly.get("wave_period")),
            "swell_period_s": last_valid(hourly.get("swell_wave_period")),
            "sea_surface_temperature_c": last_valid(hourly.get("sea_surface_temperature")),
        })
        return base
    except Exception:
        return base


def get_forecast_data(lat, lon):
    if lat is None or lon is None:
        return []
    try:
        marine_params = {
            "latitude": lat,
            "longitude": lon,
            "timezone": TIMEZONE,
            "hourly": "wave_height,wave_direction,wave_period,swell_wave_period,sea_surface_temperature",
        }
        forecast_params = {
            "latitude": lat,
            "longitude": lon,
            "timezone": TIMEZONE,
            "hourly": "temperature_2m,wind_speed_10m,wind_direction_10m",
            "wind_speed_unit": "kmh",
        }
        m = SESSION.get("https://marine-api.open-meteo.com/v1/marine", params=marine_params, timeout=TIMEOUT).json()
        f = SESSION.get("https://api.open-meteo.com/v1/forecast", params=forecast_params, timeout=TIMEOUT).json()
        mh = m.get("hourly") or {}
        fh = f.get("hourly") or {}
        times = mh.get("time") or []
        out = []
        for i, t in enumerate(times):
            out.append({
                "time": t,
                "wave_height_m": as_float((mh.get("wave_height") or [None])[i] if i < len(mh.get("wave_height") or []) else None),
                "wave_period_s": as_float((mh.get("wave_period") or [None])[i] if i < len(mh.get("wave_period") or []) else None),
                "wave_direction_deg": as_float((mh.get("wave_direction") or [None])[i] if i < len(mh.get("wave_direction") or []) else None),
                "sea_surface_temperature_c": as_float((mh.get("sea_surface_temperature") or [None])[i] if i < len(mh.get("sea_surface_temperature") or []) else None),
                "air_temperature_c": as_float((fh.get("temperature_2m") or [None])[i] if i < len(fh.get("temperature_2m") or []) else None),
                "wind_speed_kmh": as_float((fh.get("wind_speed_10m") or [None])[i] if i < len(fh.get("wind_speed_10m") or []) else None),
                "wind_direction_deg": as_float((fh.get("wind_direction_10m") or [None])[i] if i < len(fh.get("wind_direction_10m") or []) else None),
            })
        return out
    except Exception:
        return []


def get_google_weather_data(lat, lon):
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
    if lat is None or lon is None or not GOOGLE_API_KEY:
        return base
    try:
        url = "https://weather.googleapis.com/v1/currentConditions:lookup"
        headers = {
            "X-Goog-Api-Key": GOOGLE_API_KEY,
            "X-Goog-FieldMask": "currentConditions",
        }
        params = {
            "location.latitude": float(lat),
            "location.longitude": float(lon),
            "key": GOOGLE_API_KEY,
        }
        r = SESSION.get(url, headers=headers, params=params, timeout=TIMEOUT)
        if r.status_code >= 400:
            return base
        if "application/json" not in (r.headers.get("content-type") or ""):
            return base
        data = r.json()
        cc = data.get("currentConditions")
        if isinstance(cc, list):
            cc = cc[0] if cc else {}
        elif not isinstance(cc, dict):
            cc = {}

        def pick(paths):
            for p in paths:
                cur = cc
                for k in p:
                    cur = (cur or {}).get(k)
                val = as_float(cur)
                if val is not None:
                    return val
            return None

        cond_type = ((cc.get("weatherCondition") or {}).get("type") or "").strip()
        cond_desc = (((cc.get("weatherCondition") or {}).get("description") or {}).get("text") or None)
        condition_lower = cond_type.lower() if cond_type else None

        base["condition_text"] = cond_desc
        base["icon_url"] = f"https://maps.gstatic.com/weather/v1/{condition_lower}" if condition_lower else None
        base["temperature_c"] = pick([["temperature", "degrees"], ["temperature", "value"], ["temperature"]])
        base["apparent_temperature_c"] = pick([["feelsLikeTemperature", "degrees"], ["feelsLikeTemperature", "value"]])
        base["dew_point_c"] = pick([["dewPoint", "degrees"], ["dewPoint", "value"]])
        base["heat_index_c"] = pick([["heatIndex", "degrees"], ["heatIndex", "value"]])
        base["wind_chill_c"] = pick([["windChill", "degrees"], ["windChill", "value"]])
        base["humidity_percent"] = pick([["relativeHumidity", "percent"], ["relativeHumidity"]])
        base["uv_index"] = pick([["uvIndex", "value"], ["uvIndex"]])
        base["pressure_mbar"] = pick([["airPressure", "meanSeaLevelMillibars"], ["airPressure", "value"], ["pressure", "value"]])
        wind_deg = pick([["wind", "direction", "degrees"], ["wind", "direction", "value"], ["wind", "direction"]])
        base["wind_direction"] = wind_deg
        base["wind_cardinal"] = deg_to_cardinal(wind_deg) if wind_deg is not None else None
        base["wind_speed_kmh"] = pick([["wind", "speed", "value"], ["wind", "speed"], ["windSpeed", "value"]])
        base["wind_gust_kmh"] = pick([["wind", "gust", "value"], ["windGust", "value"]])
        base["visibility_km"] = pick([["visibility", "value"], ["visibility"]])
        base["cloud_cover"] = pick([["cloudCover", "percent"], ["cloudCover"]])
        base["thunder_probability"] = pick([["thunderstormProbability", "percent"], ["thunderstormProbability"]])
        base["precipitation_mm"] = pick([["precipitation", "intensity", "value"], ["precipitation", "value"]])
        base["rain_probability"] = pick([["precipitation", "probability", "percent"], ["precipitationProbability", "percent"], ["precipitationProbability"]])
        base["condition"] = cond_type.upper() if cond_type else None
        return base
    except Exception:
        return base


@app.get("/beaches")
def list_beaches():
    try:
        limit = int(request.args.get("limit", "50"))
        items = []
        futures = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            for i, doc in enumerate(db.collection(BEACHES_COLLECTION).stream()):
                if i >= limit:
                    break
                base = _doc_to_beach(doc)
                lat, lon = base["latitude"], base["longitude"]
                if lat is None or lon is None:
                    base["forecast"] = get_forecast_summary(None, None)
                    base["marine"] = get_marine_summary(None, None)
                    base["google_weather"] = get_google_weather_data(None, None)
                else:
                    f_fore = pool.submit(get_forecast_summary, lat, lon)
                    f_marine = pool.submit(get_marine_summary, lat, lon)
                    f_weather = pool.submit(get_google_weather_data, lat, lon)
                    futures.append((base, f_fore, f_marine, f_weather))
                items.append(base)
            for base, f_fore, f_marine, f_weather in futures:
                base["forecast"] = f_fore.result()
                base["marine"] = f_marine.result()
                base["google_weather"] = f_weather.result()
        return jsonify(items)
    except Exception as e:
        return jsonify({"error": f"/beaches -> {e}"}), 500


@app.get("/beaches/<state>")
def list_by_state(state):
    try:
        state = (state or "").upper()
        limit = int(request.args.get("limit", "50"))
        items = []
        futures = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            q = db.collection(BEACHES_COLLECTION).where("state", "==", state)
            for i, doc in enumerate(q.stream()):
                if i >= limit:
                    break
                base = _doc_to_beach(doc)
                lat, lon = base["latitude"], base["longitude"]
                if lat is None or lon is None:
                    base["forecast"] = get_forecast_summary(None, None)
                    base["marine"] = get_marine_summary(None, None)
                    base["google_weather"] = get_google_weather_data(None, None)
                else:
                    f_fore = pool.submit(get_forecast_summary, lat, lon)
                    f_marine = pool.submit(get_marine_summary, lat, lon)
                    f_weather = pool.submit(get_google_weather_data, lat, lon)
                    futures.append((base, f_fore, f_marine, f_weather))
                items.append(base)
            for base, f_fore, f_marine, f_weather in futures:
                base["forecast"] = f_fore.result()
                base["marine"] = f_marine.result()
                base["google_weather"] = f_weather.result()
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
        base["google_weather"] = get_google_weather_data(lat, lon) if lat is not None and lon is not None else get_google_weather_data(None, None)
        return jsonify(base)
    except Exception as e:
        return jsonify({"error": f"/beaches/{state}/{name} -> {e}"}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)))

