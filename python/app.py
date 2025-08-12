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
app.url_map.strict_slashes = False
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

# Configuração global de sessão HTTP com retry e pooling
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
    """Garante a ordem exata do payload de praia e também reordena as chaves
    internas de `google_weather` conforme o shape desejado."""
    ordered = OrderedDict()

    # Top-level na ordem solicitada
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

    # Campos extras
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
                    (
                        "sea_surface_temperature_c",
                        as_float((hm.get("sea_surface_temperature") or [None])[i]),
                    ),
                    ("air_temperature_c", as_float((hw.get("temperature_2m") or [None])[i])),
                    ("wind_speed_kmh", as_float((hw.get("wind_speed_10m") or [None])[i])),
                    ("wind_direction_deg", as_float((hw.get("wind_direction_10m") or [None])[i])),
                ])
            )

        marine_summary = OrderedDict([
            ("wave_height_m", as_float((hm.get("wave_height") or [None])[0])),
            ("wave_direction_deg", as_float((hm.get("wave_direction") or [None])[0])),
            ("wave_period_s", as_float((hm.get("wave_period") or [None])[0])),
            ("swell_period_s", as_float((hm.get("swell_wave_period") or [None])[0])),
            (
                "sea_surface_temperature_c",
                as_float((hm.get("sea_surface_temperature") or [None])[0]),
            ),
        ])
        return out, marine_summary
    except Exception:
        return [], base_marine


def get_forecast_summary(lat, lon):
    base = OrderedDict([
        ("air_temperature_c", None),
        ("wind_speed_kmh", None),
        ("wind_direction_deg", None),
        ("humidity_percent", None),
        ("surface_pressure", None),
    ])
    if lat is None or lon is None:
        return base
    try:
        r = session.get(
            "https://api.open-meteo.com/v1/forecast",
            params=dict(
                latitude=lat,
                longitude=lon,
                timezone=TIMEZONE,
                current="temperature_2m,wind_speed_10m,wind_direction_10m,relative_humidity_2m,surface_pressure",
            ),
            timeout=DEFAULT_TIMEOUT,
        )
        current = (r.json().get("current") or {})
        base.update(
            {
                "air_temperature_c": as_float(current.get("temperature_2m")),
                "wind_speed_kmh": as_float(current.get("wind_speed_10m")),
                "wind_direction_deg": as_float(current.get("wind_direction_10m")),
                "humidity_percent": as_float(current.get("relative_humidity_2m")),
                "surface_pressure": as_float(current.get("surface_pressure")),
            }
        )
        return base
    except Exception:
        return base


def get_marine_summary(lat, lon):
    base = OrderedDict([
        ("wave_height_m", None),
        ("wave_direction_deg", None),
        ("wave_period_s", None),
        ("swell_period_s", None),
        ("sea_surface_temperature_c", None),
    ])
    if lat is None or lon is None:
        return base
    try:
        r = session.get(
            "https://marine-api.open-meteo.com/v1/marine",
            params=dict(
                latitude=lat,
                longitude=lon,
                timezone=TIMEZONE,
                hourly="wave_height,wave_direction,wave_period,swell_wave_period,sea_surface_temperature",
            ),
            timeout=DEFAULT_TIMEOUT,
        )
        hourly = (r.json().get("hourly") or {})
        base.update(
            {
                "wave_height_m": as_float((hourly.get("wave_height") or [None])[0]),
                "wave_direction_deg": as_float((hourly.get("wave_direction") or [None])[0]),
                "wave_period_s": as_float((hourly.get("wave_period") or [None])[0]),
                "swell_period_s": as_float((hourly.get("swell_wave_period") or [None])[0]),
                "sea_surface_temperature_c": as_float((hourly.get("sea_surface_temperature") or [None])[0]),
            }
        )
        return base
    except Exception:
        return base


def get_google_weather_data(lat, lon):
    """Chama Google Weather e sempre devolve um objeto com TODAS as chaves do shape.
    Envia a API key via header e query, faz parsing tolerante e, em falha, retorna
    o shape com valores None (em vez de {}).
    """
    # Shape base com todas as chaves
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

    if not GOOGLE_API_KEY:
        return base
    if lat is None or lon is None:
        return base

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
            "X-Goog-FieldMask": "currentConditions",
            "X-Goog-Api-Key": GOOGLE_API_KEY,
        }
        params = {
            "location.latitude": float(lat),
            "location.longitude": float(lon),
            "key": GOOGLE_API_KEY,  # compatibilidade com restrição de key
        }

        # 1ª tentativa: com FieldMask + key em header+query
        r = requests.get(url, headers=headers, params=params, timeout=6)
        if r.status_code == 400:
            # Mostra a mensagem completa do erro (não só os 200 chars)
            try:
                j = r.json()
                print(f"[GW] 1st 400 message: {j}")
            except Exception:
                print(f"[GW] 1st 400 raw: {r.text[:500]}")

            # 2ª tentativa: sem FieldMask
            headers2 = {"Accept": "application/json", "X-Goog-Api-Key": GOOGLE_API_KEY}
            r2 = requests.get(url, headers=headers2, params=params, timeout=6)
            if r2.status_code == 400:
                # 3ª tentativa: só query param (sem header X-Goog-Api-Key)
                try:
                    j2 = r2.json()
                    print(f"[GW] 2nd 400 message: {j2}")
                except Exception:
                    print(f"[GW] 2nd 400 raw: {r2.text[:500]}")
                headers3 = {"Accept": "application/json"}
                r3 = requests.get(url, headers=headers3, params=params, timeout=6)
                if r3.status_code >= 400:
                    try:
                        j3 = r3.json()
                        print(f"[GW] 3rd {r3.status_code} message: {j3}")
                    except Exception:
                        print(f"[GW] 3rd {r3.status_code} raw: {r3.text[:500]}")
                    return base
                r = r3  # sucesso na 3ª tentativa
            else:
                r = r2  # sucesso na 2ª tentativa

        elif r.status_code >= 400:
            # Outros erros (403, etc.)
            try:
                print(f"[GW] {r.status_code} message: {r.json()}")
            except Exception:
                print(f"[GW] {r.status_code} raw: {r.text[:500]}")
            return base

        # Parse do JSON (para qualquer uma das tentativas que deram <400)
        try:
            data = r.json()
        except Exception:
            print(f"[GW] Non-JSON ctype={r.headers.get('content-type')} body={r.text[:500]}")
            return base

        # Fallback adicional: se não achar currentConditions, tenta sem FieldMask (de novo)
        def _extract_cc(payload):
            if isinstance(payload, dict):
                v = payload.get("currentConditions")
                if isinstance(v, list) and v:
                    return v[0]
                if isinstance(v, dict):
                    return v
            return payload if isinstance(payload, dict) else {}

        cc = _extract_cc(data)
        if not cc:
            r2 = requests.get(
                url,
                headers={"Accept": "application/json", "X-Goog-Api-Key": GOOGLE_API_KEY},
                params={
                    "location.latitude": float(lat),
                    "location.longitude": float(lon),
                    "key": GOOGLE_API_KEY,
                },
                timeout=6,
            )
            if r2.status_code < 400:
                try:
                    cc = _extract_cc(r2.json())
                except Exception:
                    print(
                        f"[GW] fallback Non-JSON ctype={r2.headers.get('content-type')} body={r2.text[:500]}"
                    )
            else:
                try:
                    print(f"[GW] fallback {r2.status_code} message: {r2.json()}")
                except Exception:
                    print(f"[GW] fallback {r2.status_code} raw: {r2.text[:500]}")
                return base

        if not cc:
            return base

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

        base.update({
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
            "wind_cardinal": deg_to_cardinal(wind_deg) if wind_deg is not None else None,
            "wind_speed_kmh": wind_speed,
            "wind_gust_kmh": wind_gust,
            "visibility_km": vis,
            "cloud_cover": clouds,
            "thunder_probability": thunder,
            "precipitation_mm": precip_mm,
            "rain_probability": rain_prob,
            "condition": condition_up,
        })
        return base
    except Exception as e:
        print(f"[GW] Exception: {e}")
        return base


def build_beach_entry(doc):
    base = _doc_to_beach(doc)
    lat, lon = base.get("latitude"), base.get("longitude")
    if lat is None or lon is None:
        base["forecast"] = get_forecast_summary(lat, lon)
        base["google_weather"] = OrderedDict(get_google_weather_data(lat, lon))
        base["marine"] = get_marine_summary(lat, lon)
        return base
    with ThreadPoolExecutor(max_workers=3) as executor:
        f_forecast = executor.submit(get_forecast_summary, lat, lon)
        f_marine = executor.submit(get_marine_summary, lat, lon)
        f_google = executor.submit(get_google_weather_data, lat, lon)
        base["forecast"] = f_forecast.result()
        base["google_weather"] = OrderedDict(f_google.result())
        base["marine"] = f_marine.result()
    return base


@app.get("/beaches")
def list_all_beaches():
    try:
        limit = int(request.args.get("limit", "200"))
        items = []
        for i, doc in enumerate(db.collection(BEACHES_COLLECTION).stream()):
            if i >= limit:
                break
            items.append(build_beach_entry(doc))
        return jsonify(items)
    except Exception as e:
        return jsonify({"error": f"/beaches -> {e}"}), 500


@app.get("/beaches/<state>")
def list_by_state(state):
    try:
        state = (state or "").upper()
        limit = int(request.args.get("limit", "200"))
        items = []
        for i, doc in enumerate(
            db.collection(BEACHES_COLLECTION).where("state", "==", state).stream()
        ):
            if i >= limit:
                break
            items.append(build_beach_entry(doc))
        return jsonify(items)
    except Exception as e:
        return jsonify({"error": f"/beaches/{state} -> {e}"}), 500


@app.get("/beaches/<state>/<name>")
def beach_by_state_and_name(state, name):
    try:
        state = (state or "").upper()
        name = unquote(name or "")
        docs = list(db.collection(BEACHES_COLLECTION).where("state", "==", state).where("name", "==", name).stream())
        if not docs:
            return jsonify({"error": "Beach not found"}), 404
        base = _doc_to_beach(docs[0])
        lat, lon = base["latitude"], base["longitude"]
        if lat is not None and lon is not None:
            with ThreadPoolExecutor(max_workers=2) as executor:
                f_forecast = executor.submit(get_forecast_data, lat, lon)
                f_google = executor.submit(get_google_weather_data, lat, lon)
                forecast_arr, marine_summary = f_forecast.result()
                google_data = f_google.result()
            base["forecast"] = forecast_arr
            base["google_weather"] = OrderedDict(google_data)
            base["marine"] = marine_summary
        else:
            base["forecast"] = []
            base["google_weather"] = OrderedDict(get_google_weather_data(lat, lon))
            base["marine"] = OrderedDict([
                ("wave_height_m", None),
                ("wave_direction_deg", None),
                ("wave_period_s", None),
                ("swell_period_s", None),
                ("sea_surface_temperature_c", None),
            ])
        # Ordena top-level e google_weather internamente
        base = _reorder_beach_payload(base)
        return jsonify(base)
    except Exception as e:
        return jsonify({"error": f"/beaches/{state}/{name} -> {e}"}), 500


@app.get("/beach/<name>/forecast")
def forecast_by_name_only(name):
    try:
        name = unquote(name or "")
        docs = list(db.collection(BEACHES_COLLECTION).where("name", "==", name).stream())
        if not docs:
            return jsonify({"error": "Beach not found"}), 404
        base = _doc_to_beach(docs[0])
        lat, lon = base["latitude"], base["longitude"]
        if lat is not None and lon is not None:
            with ThreadPoolExecutor(max_workers=2) as executor:
                f_forecast = executor.submit(get_forecast_data, lat, lon)
                f_google = executor.submit(get_google_weather_data, lat, lon)
                forecast_arr, marine_summary = f_forecast.result()
                google_data = f_google.result()
            base["forecast"] = forecast_arr
            base["google_weather"] = OrderedDict(google_data)
            base["marine"] = marine_summary
        else:
            base["forecast"] = []
            base["google_weather"] = OrderedDict(get_google_weather_data(lat, lon))
            base["marine"] = OrderedDict([
                ("wave_height_m", None),
                ("wave_direction_deg", None),
                ("wave_period_s", None),
                ("swell_period_s", None),
                ("sea_surface_temperature_c", None),
            ])
        # Ordena top-level e google_weather internamente
        base = _reorder_beach_payload(base)
        return jsonify(base)
    except Exception as e:
        return jsonify({"error": f"/beach/{name}/forecast -> {e}"}), 500


@app.after_request
def _enforce_beach_key_order(resp):
    """Força a ordem das chaves nas respostas JSON de /beach/... e /beaches/..."""
    try:
        ctype = (resp.content_type or "").split(";")[0].strip().lower()
        if ctype == "application/json" and request.path.startswith(("/beach/", "/beaches/")):
            raw = resp.get_data(as_text=True)
            payload = json.loads(raw)

            def _normalize(obj):
                if isinstance(obj, dict):
                    return _reorder_beach_payload(obj)
                return obj

            if isinstance(payload, list):
                payload = [_normalize(x) for x in payload]
            else:
                payload = _normalize(payload)

            resp.set_data(json.dumps(payload, ensure_ascii=False))
    except Exception:
        # Nunca quebra a resposta caso algo inesperado ocorra
        pass
    return resp


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)))
