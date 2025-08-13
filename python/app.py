from urllib.parse import unquote
from flask import Flask, jsonify, request
from flask_cors import CORS
import os, json, base64, requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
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

def get_forecast_data(lat, lon):
    url = (
        "https://marine-api.open-meteo.com/v1/marine"
        f"?latitude={lat}&longitude={lon}"
        "&hourly=wave_height,wave_direction,wave_period,sea_surface_temperature,swell_wave_period"
        f"&timezone={TIMEZONE}"
        "&forecast_days=1"
    )
    weather_url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lon}"
        "&hourly=temperature_2m,wind_speed_10m,wind_direction_10m"
        f"&timezone={TIMEZONE}"
        "&forecast_days=1"
    )
    try:
        marine_res = requests.get(url).json()
        weather_res = requests.get(weather_url).json()

        forecast = []
        for i in range(len(marine_res["hourly"]["time"])):
            forecast.append(OrderedDict([
                ("time", marine_res["hourly"]["time"][i]),
                ("wave_height_m", marine_res["hourly"].get("wave_height", [None])[i]),
                ("wave_period_s", marine_res["hourly"].get("wave_period", [None])[i]),
                ("wave_direction_deg", marine_res["hourly"].get("wave_direction", [None])[i]),
                ("sea_surface_temperature_c", marine_res["hourly"].get("sea_surface_temperature", [None])[i]),
                ("swell_period_s", marine_res["hourly"].get("swell_wave_period", [None])[i]),
                ("air_temperature_c", weather_res["hourly"].get("temperature_2m", [None])[i]),
                ("wind_speed_kmh", weather_res["hourly"].get("wind_speed_10m", [None])[i]),
                ("wind_direction_deg", weather_res["hourly"].get("wind_direction_10m", [None])[i])
            ]))
        return forecast
    except Exception as e:
        print(f"[FORECAST ERROR] {e}")
        return []

def get_google_weather_data(lat, lon):
    try:
        url = (
            f"https://weather.googleapis.com/v1/currentConditions:lookup"
            f"?key={GOOGLE_API_KEY}&location.latitude={lat}&location.longitude={lon}"
        )
        headers = {"Content-Type": "application/json"}
        response = requests.get(url, headers=headers, timeout=20)
        response.raise_for_status()
        data = response.json()
        current = data if isinstance(data, dict) else data[0] if isinstance(data, list) and data else {}
        condition = current.get("weatherCondition", {})
        description = condition.get("description", {})
        condition_type = condition.get("type", "clear").upper()
        return {
            "condition_text": description.get("text"),
            "icon_url": f"https://maps.gstatic.com/weather/v1/{condition_type.lower()}",
            "temperature_c": current.get("temperature", {}).get("degrees"),
            "apparent_temperature_c": current.get("feelsLikeTemperature", {}).get("degrees"),
            "dew_point_c": current.get("dewPoint", {}).get("degrees"),
            "heat_index_c": current.get("heatIndex", {}).get("degrees"),
            "wind_chill_c": current.get("windChill", {}).get("degrees"),
            "humidity_percent": current.get("relativeHumidity"),
            "uv_index": current.get("uvIndex"),
            "pressure_mbar": current.get("airPressure", {}).get("meanSeaLevelMillibars"),
            "wind_direction": current.get("wind", {}).get("direction", {}).get("degrees"),
            "wind_cardinal": current.get("wind", {}).get("direction", {}).get("cardinal"),
            "wind_speed_kmh": current.get("wind", {}).get("speed", {}).get("value"),
            "wind_gust_kmh": current.get("wind", {}).get("gust", {}).get("value"),
            "visibility_km": current.get("visibility", {}).get("distance"),
            "cloud_cover": current.get("cloudCover"),
            "thunder_probability": current.get("thunderstormProbability"),
            "precipitation_mm": current.get("precipitation", {}).get("qpf", {}).get("quantity"),
            "rain_probability": current.get("precipitation", {}).get("probability", {}).get("percent"),
            "condition": condition_type
        }
    except Exception as e:
        print(f"[GOOGLE WEATHER ERROR] {lat},{lon} - {e}")
        return {}

@app.route("/beaches", methods=["GET"])
def list_beaches():
    result = []
    for doc in db.collection(BEACHES_COLLECTION).stream():
        beach = doc.to_dict()
        lat, lon = beach.get("latitude"), beach.get("longitude")
        result.append({
            "name": beach.get("name"),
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
    for doc in db.collection(BEACHES_COLLECTION).where("state", "==", state.upper()).stream():
        beach = doc.to_dict()
        lat, lon = beach.get("latitude"), beach.get("longitude")
        result.append({
            "name": beach.get("name"),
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

@app.route("/beaches/<state>/<name>", methods=["GET"])
def find_by_state_and_name(state, name):
    docs = db.collection(BEACHES_COLLECTION).where("state", "==", state.upper()).where("name", "==", name).stream()
    beach = None
    for d in docs:
        beach = d.to_dict()
        break
    if not beach:
        return jsonify({"error": "Beach not found."}), 404
    lat, lon = beach.get("latitude"), beach.get("longitude")
    return jsonify({
        "name": beach.get("name"),
        "neighborhood": beach.get("neighborhood", ""),
        "city": beach.get("city", ""),
        "state": beach.get("state", ""),
        "latitude": lat,
        "longitude": lon,
        "google_maps": f"https://maps.google.com/?q={lat},{lon}",
        "forecast": get_forecast_data(lat, lon),
        "google_weather": get_google_weather_data(lat, lon)
    })

@app.route("/beach/<name>/forecast", methods=["GET"])
def forecast_by_name(name):
    docs = db.collection(BEACHES_COLLECTION).where("name", "==", name).stream()
    beach = None
    for d in docs:
        beach = d.to_dict()
        break
    if not beach:
        return jsonify({"error": "Beach not found."}), 404
    lat, lon = beach.get("latitude"), beach.get("longitude")
    return jsonify({
        "forecast": get_forecast_data(lat, lon),
        "google_weather": get_google_weather_data(lat, lon)
    })

if __name__ == "__main__":
    app.run(debug=True)
