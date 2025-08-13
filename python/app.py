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

def _doc_to_beach_basic(doc):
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

@app.get("/beaches")
def get_all_beaches():
    docs = list(db.collection(BEACHES_COLLECTION).stream())
    beaches = [build_beach_entry(doc) for doc in docs]
    return app.response_class(
        json.dumps(beaches, ensure_ascii=False),
        mimetype="application/json"
    )

@app.get("/beaches/<state>")
def get_beaches_by_state(state):
    state = (state or "").upper()
    docs = list(db.collection(BEACHES_COLLECTION).where("state", "==", state).stream())
    beaches = [build_beach_entry(doc) for doc in docs]
    return app.response_class(
        json.dumps(beaches, ensure_ascii=False),
        mimetype="application/json"
    )

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)))
