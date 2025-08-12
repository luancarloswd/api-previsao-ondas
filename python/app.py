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

# Garantir que jsonify preserve a ordem
from flask.json.provider import DefaultJSONProvider

class OrderedJSONProvider(DefaultJSONProvider):
    def dumps(self, obj, **kwargs):
        kwargs.setdefault('sort_keys', False)
        return super().dumps(obj, **kwargs)

    def loads(self, s, **kwargs):
        return super().loads(s, **kwargs)

app.json = OrderedJSONProvider(app)

# Resto do código permanece inalterado...
