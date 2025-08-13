from urllib.parse import unquote
from flask import Flask, jsonify, request
from flask\_cors import CORS
import os, json, base64, requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

def as\_float(v):
try:
return float(v)
except Exception:
return None

def deg\_to\_cardinal(deg):
if deg is None:
return None
dirs = \[
"NORTH", "NORTH\_NORTHEAST", "NORTHEAST", "EAST\_NORTHEAST",
"EAST", "EAST\_SOUTHEAST", "SOUTHEAST", "SOUTH\_SOUTHEAST",
"SOUTH", "SOUTH\_SOUTHWEST", "SOUTHWEST", "WEST\_SOUTHWEST",
"WEST", "WEST\_NORTHWEST", "NORTHWEST", "NORTH\_NORTHWEST"
]
i = int((deg % 360) / 22.5 + 0.5) % 16
return dirs\[i]

import firebase\_admin
from firebase\_admin import credentials, firestore

app = Flask(**name**)
app.url\_map.strict\_slashes = False
app.config\["JSON\_SORT\_KEYS"] = False
app.config\["JSONIFY\_PRETTYPRINT\_REGULAR"] = False
CORS(app)

# Definindo a chave da API diretamente no código para garantir funcionamento

GOOGLE\_API\_KEY = "AIzaSyByiDrtIP05T3fIhFWejFgFvhWmjVk5Ju4"
BEACHES\_COLLECTION = os.getenv("BEACHES\_COLLECTION", "beaches")
TIMEZONE = os.getenv("TIMEZONE", "America/Sao\_Paulo")
FIREBASE\_PROJECT\_ID = os.getenv("FIREBASE\_PROJECT\_ID")

if not firebase\_admin.\_apps:
cred\_json = os.getenv("FIREBASE\_CREDENTIALS\_JSON")
cred\_b64 = os.getenv("FIREBASE\_CREDENTIALS\_B64")
if cred\_json:
cred = credentials.Certificate(json.loads(cred\_json))
firebase\_admin.initialize\_app(cred, {"projectId": FIREBASE\_PROJECT\_ID} if FIREBASE\_PROJECT\_ID else {})
elif cred\_b64:
data = json.loads(base64.b64decode(cred\_b64).decode("utf-8"))
cred = credentials.Certificate(data)
firebase\_admin.initialize\_app(cred, {"projectId": FIREBASE\_PROJECT\_ID} if FIREBASE\_PROJECT\_ID else {})
else:
firebase\_admin.initialize\_app()

db = firestore.client()

session = requests.Session()
retries = Retry(total=3, backoff\_factor=0.5, status\_forcelist=\[500, 502, 503, 504])
adapter = HTTPAdapter(pool\_connections=20, pool\_maxsize=20, max\_retries=retries)
session.mount('http\://', adapter)
session.mount('https\://', adapter)
DEFAULT\_TIMEOUT = (2, 5)

def \_doc\_to\_beach(doc):
d = doc.to\_dict()
lat = as\_float(d.get("latitude"))
lon = as\_float(d.get("longitude"))
return OrderedDict(\[
("name", d.get("name")),
("neighborhood", d.get("neighborhood")),
("city", d.get("city")),
("state", (d.get("state") or "").upper()),
("latitude", lat),
("longitude", lon),
("google\_maps", f"[https://maps.google.com/?q={lat},{lon](https://maps.google.com/?q={lat},{lon)}" if lat is not None and lon is not None else None),
])

def \_reorder\_beach\_payload(d: dict) -> OrderedDict:
ordered = OrderedDict()
top\_order = \[
"name", "neighborhood", "city", "state", "latitude", "longitude",
"google\_maps", "forecast", "google\_weather"
]
for k in top\_order:
if k == "forecast" and isinstance(d.get("forecast"), list):
new\_forecast = \[]
for item in d.get("forecast"):
if isinstance(item, dict):
fc\_order = \[
"time", "wave\_height\_m", "wave\_period\_s", "wave\_direction\_deg",
"sea\_surface\_temperature\_c", "swell\_period\_s", "air\_temperature\_c",
"wind\_speed\_kmh", "wind\_direction\_deg"
]
fc\_ord = OrderedDict()
for fk in fc\_order:
if fk in item:
fc\_ord\[fk] = item\[fk]
for fk, fv in item.items():
if fk not in fc\_ord:
fc\_ord\[fk] = fv
new\_forecast.append(fc\_ord)
else:
new\_forecast.append(item)
ordered\["forecast"] = new\_forecast
elif k == "google\_weather" and isinstance(d.get("google\_weather"), dict):
gw = d.get("google\_weather") or {}
gw\_order = \[
"condition\_text", "icon\_url", "temperature\_c", "apparent\_temperature\_c",
"dew\_point\_c", "heat\_index\_c", "wind\_chill\_c", "humidity\_percent",
"uv\_index", "pressure\_mbar", "wind\_direction", "wind\_cardinal",
"wind\_speed\_kmh", "wind\_gust\_kmh", "visibility\_km", "cloud\_cover",
"thunder\_probability", "precipitation\_mm", "rain\_probability", "condition"
]
gw\_ord = OrderedDict()
for kk in gw\_order:
if kk in gw:
gw\_ord\[kk] = gw\[kk]
for kk, vv in gw\.items():
if kk not in gw\_ord:
gw\_ord\[kk] = vv
ordered\["google\_weather"] = gw\_ord
elif k in d:
ordered\[k] = d\[k]
for k, v in d.items():
if k not in ordered:
ordered\[k] = v
return ordered

def get\_forecast\_data(lat, lon):
if lat is None or lon is None:
return \[]
try:
with ThreadPoolExecutor(max\_workers=2) as executor:
future\_m = executor.submit(
session.get,
"[https://marine-api.open-meteo.com/v1/marine](https://marine-api.open-meteo.com/v1/marine)",
params=dict(
latitude=lat,
longitude=lon,
timezone=TIMEZONE,
forecast\_days=1,
hourly="wave\_height,wave\_direction,wave\_period,swell\_wave\_period,sea\_surface\_temperature",
),
timeout=DEFAULT\_TIMEOUT,
)
future\_w = executor.submit(
session.get,
"[https://api.open-meteo.com/v1/forecast](https://api.open-meteo.com/v1/forecast)",
params=dict(
latitude=lat,
longitude=lon,
timezone=TIMEZONE,
forecast\_days=1,
hourly="temperature\_2m,wind\_speed\_10m,wind\_direction\_10m",
),
timeout=DEFAULT\_TIMEOUT,
)
m = future\_m.result().json()
w = future\_w\.result().json()
times = (m.get("hourly", {}) or {}).get("time") or \[]
hm = m.get("hourly", {}) or {}
hw = w\.get("hourly", {}) or {}
out = \[]
for i in range(len(times)):
out.append(
OrderedDict(\[
("time", times\[i]),
("wave\_height\_m", as\_float((hm.get("wave\_height") or \[None])\[i])),
("wave\_period\_s", as\_float((hm.get("wave\_period") or \[None])\[i])),
("wave\_direction\_deg", as\_float((hm.get("wave\_direction") or \[None])\[i])),
("sea\_surface\_temperature\_c", as\_float((hm.get("sea\_surface\_temperature") or \[None])\[i])),
("swell\_period\_s", as\_float((hm.get("swell\_wave\_period") or \[None])\[i])),
("air\_temperature\_c", as\_float((hw\.get("temperature\_2m") or \[None])\[i])),
("wind\_speed\_kmh", as\_float((hw\.get("wind\_speed\_10m") or \[None])\[i])),
("wind\_direction\_deg", as\_float((hw\.get("wind\_direction\_10m") or \[None])\[i]))
])
)
return out
except Exception:
return \[]

def get\_google\_weather\_data(lat, lon):
base = {
"condition\_text": None,
"icon\_url": None,
"temperature\_c": None,
"apparent\_temperature\_c": None,
"dew\_point\_c": None,
"heat\_index\_c": None,
"wind\_chill\_c": None,
"humidity\_percent": None,
"uv\_index": None,
"pressure\_mbar": None,
"wind\_direction": None,
"wind\_cardinal": None,
"wind\_speed\_kmh": None,
"wind\_gust\_kmh": None,
"visibility\_km": None,
"cloud\_cover": None,
"thunder\_probability": None,
"precipitation\_mm": None,
"rain\_probability": None,
"condition": None,
}
if not GOOGLE\_API\_KEY or lat is None or lon is None:
return base
try:
resp = session.get(
"[https://weather.googleapis.com/v1/currentConditions\:lookup](https://weather.googleapis.com/v1/currentConditions:lookup)",
params={
"key": GOOGLE\_API\_KEY,
"location.latitude": lat,
"location.longitude": lon,
"languageCode": "pt-BR",
"unitsSystem": "METRIC"
},
timeout=DEFAULT\_TIMEOUT,
)
if resp.status\_code != 200:
print(f"\[GoogleWeather] Erro {resp.status\_code}: {resp.text}")
return base
data = resp.json()
if isinstance(data, list):
data = data\[0] if data else {}
condition = data.get("weatherCondition")
if isinstance(condition, list):
condition = condition\[0] if condition else {}
elif not isinstance(condition, dict):
condition = {}
description = condition.get("description") or {}
condition\_type = condition.get("type")
icon\_base = data.get("iconBaseUri")
base.update(
{
"condition\_text": description.get("text"),
"icon\_url": f"{icon\_base}.png" if icon\_base else (
f"[https://maps.gstatic.com/weather/v1/{condition\_type.lower()}](https://maps.gstatic.com/weather/v1/{condition_type.lower%28%29})" if condition\_type else None
),
"temperature\_c": (data.get("temperature") or {}).get("degrees"),
"apparent\_temperature\_c": (data.get("feelsLikeTemperature") or {}).get("degrees"),
"dew\_point\_c": (data.get("dewPoint") or {}).get("degrees"),
"heat\_index\_c": (data.get("heatIndex") or {}).get("degrees"),
"wind\_chill\_c": (data.get("windChill") or {}).get("degrees"),
"humidity\_percent": data.get("relativeHumidity"),
"uv\_index": data.get("uvIndex"),
"pressure\_mbar": (data.get("airPressure") or {}).get("meanSeaLevelMillibars"),
"wind\_direction": (data.get("wind") or {}).get("direction", {}).get("degrees"),
"wind\_cardinal": (data.get("wind") or {}).get("direction", {}).get("cardinal"),
"wind\_speed\_kmh": (data.get("wind") or {}).get("speed", {}).get("value"),
"wind\_gust\_kmh": (data.get("wind") or {}).get("gust", {}).get("value"),
"visibility\_km": (data.get("visibility") or {}).get("distance"),
"cloud\_cover": data.get("cloudCover"),
"thunder\_probability": data.get("thunderstormProbability"),
"precipitation\_mm": (data.get("precipitation") or {}).get("qpf", {}).get("quantity"),
"rain\_probability": (data.get("precipitation") or {}).get("probability", {}).get("percent"),
"condition": condition\_type,
}
)
return base
except Exception as e:
print(f"\[GoogleWeather] Exception: {e}")
return base

def build\_beach\_entry(doc):
base = \_doc\_to\_beach(doc)
lat, lon = base.get("latitude"), base.get("longitude")
base\["forecast"] = get\_forecast\_data(lat, lon)
base\["google\_weather"] = OrderedDict(get\_google\_weather\_data(lat, lon))
return \_reorder\_beach\_payload(base)

@app.get("/beaches/<state>/<name>")
def beach\_by\_state\_and\_name(state, name):
state = (state or "").upper()
name = unquote(name or "")
docs = list(db.collection(BEACHES\_COLLECTION).where("state", "==", state).where("name", "==", name).stream())
if not docs:
return jsonify({"error": "Beach not found"}), 404
return jsonify(build\_beach\_entry(docs\[0]))

@app.get("/beach/<name>/forecast")
def forecast\_by\_name\_only(name):
name = unquote(name or "")
docs = list(db.collection(BEACHES\_COLLECTION).where("name", "==", name).stream())
if not docs:
return jsonify({"error": "Beach not found"}), 404
return jsonify(build\_beach\_entry(docs\[0]))

if **name** == "**main**":
app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)))
