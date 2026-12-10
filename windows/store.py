import hashlib
import json
import os
import random
import threading
import time
import uuid
from pathlib import Path

APP_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "AICallGuard"
APP_DIR.mkdir(parents=True, exist_ok=True)
REC_DIR = APP_DIR / "recordings"
MODEL_DIR = APP_DIR / "vosk-model-small-hi-0.22"
MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-hi-0.22.zip"
CFG_PATH = APP_DIR / "config.json"
DATA_PATH = APP_DIR / "data.json"

_lock = threading.RLock()
_data = None

DEFAULT_CFG = {
    "project_id": "",
    "api_key": "",
    "my_id": "",
    "name": "",
    "code": "3050",
    "ai_mode": True,
    "trusted": "",
    "voice": "hi-IN-SwaraNeural",
    "sounds": True,
    "listen": False,
    "lock_salt": "",
    "lock_hash": "",
}

DEFAULT_DATA = {
    "history": [], "notes": [], "read": {}, "peers": [],
    "contacts": {}, "blocked": [], "pinned": [], "hidden": [],
}


def _read(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


# ---------------- config ----------------
def load_cfg():
    cfg = dict(DEFAULT_CFG)
    cfg.update(_read(CFG_PATH, {}))
    if not cfg["my_id"]:
        cfg["my_id"] = str(random.randint(10000000, 99999999))
        _write(CFG_PATH, cfg)
    return cfg


def save_cfg(cfg):
    with _lock:
        _write(CFG_PATH, cfg)


def _hash(salt, pin):
    return hashlib.sha256((salt + pin).encode()).hexdigest()


def set_pin(cfg, pin):
    salt = uuid.uuid4().hex
    cfg["lock_salt"] = salt
    cfg["lock_hash"] = _hash(salt, pin)
    save_cfg(cfg)


def clear_pin(cfg):
    cfg["lock_salt"] = ""
    cfg["lock_hash"] = ""
    save_cfg(cfg)


def has_pin(cfg):
    return bool(cfg.get("lock_hash"))


def check_pin(cfg, pin):
    return has_pin(cfg) and _hash(cfg.get("lock_salt", ""), pin) == cfg["lock_hash"]


# ---------------- data ----------------
def _ensure():
    global _data
    if _data is None:
        d = _read(DATA_PATH, {})
        for k, v in DEFAULT_DATA.items():
            d.setdefault(k, json.loads(json.dumps(v)))
        _data = d
    return _data


def _save():
    _write(DATA_PATH, _data)


def load_data():
    with _lock:
        return _ensure()


def add_history(line):
    with _lock:
        d = _ensure()
        d["history"].insert(0, line.replace("\n", " "))
        d["history"] = d["history"][:50]
        _save()


def add_note(text):
    with _lock:
        d = _ensure()
        d["notes"].insert(0, text)
        d["notes"] = d["notes"][:100]
        _save()


def delete_first_note():
    with _lock:
        d = _ensure()
        if d["notes"]:
            d["notes"].pop(0)
            _save()


def set_read(peer, ts):
    with _lock:
        _ensure()["read"][peer] = ts
        _save()


def add_peer(peer):
    with _lock:
        d = _ensure()
        if peer not in d["peers"]:
            d["peers"].append(peer)
            _save()


def contacts():
    with _lock:
        return dict(_ensure()["contacts"])


def set_contact(pid, name):
    with _lock:
        d = _ensure()
        if name.strip():
            d["contacts"][pid] = name.strip()
        else:
            d["contacts"].pop(pid, None)
        _save()


def blocked():
    with _lock:
        return set(_ensure()["blocked"])


def set_blocked(pid, on):
    with _lock:
        d = _ensure()
        s = set(d["blocked"])
        if on:
            s.add(pid)
        else:
            s.discard(pid)
        d["blocked"] = sorted(s)
        _save()


def pinned():
    with _lock:
        return set(_ensure()["pinned"])


def toggle_pin(peer):
    with _lock:
        d = _ensure()
        s = set(d["pinned"])
        if peer in s:
            s.discard(peer)
        else:
            s.add(peer)
        d["pinned"] = sorted(s)
        _save()


def hidden():
    with _lock:
        return set(_ensure()["hidden"])


def hide(key):
    with _lock:
        d = _ensure()
        if key not in d["hidden"]:
            d["hidden"].append(key)
            _save()


def model_ready():
    return (MODEL_DIR / "conf").is_dir() and (MODEL_DIR / "am").is_dir()


def now_str():
    return time.strftime("%d %b %H:%M")
