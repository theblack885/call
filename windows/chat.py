import base64
import datetime
import io
import os
import re
import threading
import time
import uuid

import sounds
import store
from fs import Firestore

MAX_BYTES = 8 * 1024 * 1024
CHUNK = 700_000
CACHE_DIR = store.APP_DIR / "cache"
UTC = datetime.timezone.utc


def parse_ts(s):
    if not s:
        return None
    try:
        s = re.sub(r"(\.\d{6})\d+", r"\1", str(s))
        return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def fmt_ts(dt):
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def preview(m):
    if m.get("deleted"):
        return "🚫 मैसेज हटाया गया"
    t = m["type"]
    if t == "image":
        return "📷 फ़ोटो"
    if t == "video":
        return "🎥 वीडियो"
    if t == "voice":
        return "🎤 वॉइस मैसेज"
    if t == "file":
        return "📎 " + (m["name"] or "फ़ाइल")
    return m["text"]


def fmt_size(n):
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} MB"
    if n >= 1024:
        return f"{n // 1024} KB"
    return f"{n} B"


def fmt_dur(ms):
    s = int(ms / 1000)
    return f"{s // 60}:{s % 60:02d}"


def _to_wav(src):
    """Android ke m4a voice ko WAV mein badalta hai (Windows ke player ke liye)."""
    if str(src).lower().endswith(".wav"):
        return str(src)
    dst = str(src) + ".wav"
    if os.path.exists(dst):
        return dst
    import wave

    import av
    import numpy as np

    c = av.open(str(src))
    res = av.AudioResampler(format="s16", layout="mono", rate=16000)
    chunks = []
    for fr in c.decode(audio=0):
        for f in res.resample(fr):
            chunks.append(f.to_ndarray().reshape(-1))
    try:
        for f in res.resample(None):
            chunks.append(f.to_ndarray().reshape(-1))
    except Exception:
        pass
    c.close()
    data = np.concatenate(chunks).astype(np.int16) if chunks else np.zeros(1600, np.int16)
    with wave.open(dst, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(data.tobytes())
    return dst


class Chat:
    """Android ऐप वाली चैट से जुड़ी चैट (Firebase Firestore, REST से)."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.RLock()
        self.msgs = {}
        self.groups = {}
        self.thumbs = {}
        self._thumb_loading = set()
        self.uploads = {}
        self.events = []
        self.active_peer = ""
        self.version = 0
        self.read_ver = 0
        self.error = ""
        self.running = False
        self.wake = threading.Event()
        self.fs = None
        self._conf = None
        self._first = True
        self.cursor = None
        self.notified = time.time()
        self.playing_id = ""
        d = store.load_data()
        self.read = dict(d.get("read", {}))
        self.extra = list(d.get("peers", []))

    # ---------- setup ----------
    def configure(self):
        pid = self.cfg["project_id"].strip()
        key = self.cfg["api_key"].strip()
        if not pid:
            self.fs = None
            return
        if (pid, key) != self._conf:
            self._conf = (pid, key)
            with self.lock:
                self.msgs.clear()
                self.thumbs.clear()
                self.groups = {}
            self.fs = Firestore(pid, key)
            self._first = True
        if not self.running:
            self.running = True
            threading.Thread(target=self._loop, daemon=True).start()
        self.wake.set()

    def _mk(self):
        return Firestore(*self._conf)

    def poll_now(self):
        self.wake.set()

    # ---------- polling ----------
    def _loop(self):
        n = 0
        while self.running:
            try:
                if self.fs is None:
                    time.sleep(1)
                    continue
                if self._first:
                    self._load_all()
                    self._first = False
                else:
                    self._poll_once()
                    n += 1
                    if n % 6 == 0:
                        self._refresh_window()
                    if n % 10 == 0:
                        self._load_groups()
                self.error = ""
            except Exception as e:
                self.error = str(e)
            self.wake.wait(2.0 if self.active_peer else 4.0)
            self.wake.clear()

    def _relevant(self, d):
        me = self.cfg["my_id"]
        to = d.get("to", "")
        return d.get("from") == me or to == me or (to.startswith("g:") and to[2:] in self.groups)

    def _add(self, d, update=False, force=False):
        mid = d["_id"]
        if not force and not self._relevant(d):
            return None
        with self.lock:
            dt = parse_ts(d.get("createdAt"))
            m = {
                "id": mid,
                "from": d.get("from", ""),
                "to": d.get("to", ""),
                "type": d.get("type", "text"),
                "text": d.get("text", ""),
                "name": d.get("name", ""),
                "mime": d.get("mime", ""),
                "size": int(d.get("size") or 0),
                "chunks": int(d.get("chunks") or 0),
                "blobId": d.get("blobId", ""),
                "fromName": d.get("fromName", ""),
                "edited": bool(d.get("edited", False)),
                "deleted": bool(d.get("deleted", False)),
                "reply": d.get("reply", ""),
                "dur": int(d.get("dur") or 0),
                "ts": dt.timestamp() if dt else time.time(),
                "dt": dt,
            }
            old = self.msgs.get(mid)
            if old is not None:
                if update and (old["text"] != m["text"] or old["edited"] != m["edited"]
                               or old["deleted"] != m["deleted"]):
                    old.update(text=m["text"], edited=m["edited"], deleted=m["deleted"])
                    self.version += 1
                return None
            if m["from"] != self.cfg["my_id"] and m["from"] in store.blocked():
                return None
            self.msgs[mid] = m
            self.version += 1
            return m

    def _load_groups(self):
        me = self.cfg["my_id"]
        docs = self.fs.groups_for(me)
        new = {}
        for g in docs:
            new[g["_id"]] = {"id": g["_id"], "name": g.get("name") or "ग्रुप",
                             "members": g.get("members") or []}
        for gid in new:
            if gid not in self.groups:
                self.groups[gid] = new[gid]
                for d in self.fs.messages_for("g:" + gid, "to"):
                    self._add(d, force=True)
        self.groups = new
        self.version += 1

    def _load_all(self):
        me = self.cfg["my_id"]
        for field in ("to", "from"):
            for d in self.fs.messages_for(me, field):
                self._add(d, force=True)
        self._load_groups()
        with self.lock:
            dts = [m["dt"] for m in self.msgs.values() if m["dt"]]
            incoming = [m["ts"] for m in self.msgs.values() if m["from"] != me]
        self.notified = max(incoming) if incoming else time.time()
        if dts:
            self.cursor = max(dts) - datetime.timedelta(seconds=5)
        else:
            self.cursor = datetime.datetime.now(UTC) - datetime.timedelta(hours=1)

    def _poll_once(self):
        for _ in range(10):
            docs = self.fs.messages_since(fmt_ts(self.cursor))
            last = None
            for d in docs:
                dt = parse_ts(d.get("createdAt"))
                if dt:
                    last = dt
                m = self._add(d)
                if m is not None:
                    self._on_new(m)
            if last:
                if len(docs) >= 200:
                    self.cursor = max(self.cursor, last)
                else:
                    self.cursor = max(self.cursor, last - datetime.timedelta(seconds=5))
            if len(docs) < 200:
                break

    def _refresh_window(self):
        """Pichle kuch ghanton ke messages dobara padhta hai taaki edit/delete dikh jaaye."""
        since = datetime.datetime.now(UTC) - datetime.timedelta(hours=6)
        for d in self.fs.messages_since(fmt_ts(since)):
            self._add(d, update=True)

    def _on_new(self, m):
        me = self.cfg["my_id"]
        if m["from"] == me or m["ts"] <= self.notified or m["deleted"]:
            return
        self.notified = m["ts"]
        sounds.play("receive" if m["type"] == "text" else "attach_received")
        group = m["to"].startswith("g:")
        peer = m["to"] if group else m["from"]
        if self.active_peer == peer:
            self.mark_read(peer)
            return
        sender = store.contacts().get(m["from"]) or m["fromName"] or m["from"]
        title = f"{self.title(peer)} • {sender}" if group else sender
        with self.lock:
            self.events.append({"peer": peer, "title": title, "text": preview(m)})

    def pop_events(self):
        with self.lock:
            ev = self.events
            self.events = []
        return ev

    # ---------- queries (UI) ----------
    def conversation(self, peer):
        me = self.cfg["my_id"]
        hid = store.hidden()
        with self.lock:
            if peer.startswith("g:"):
                res = [m for m in self.msgs.values() if m["to"] == peer and m["id"] not in hid]
            else:
                res = [m for m in self.msgs.values()
                       if m["id"] not in hid and not m["to"].startswith("g:")
                       and ((m["from"] == peer and m["to"] == me) or (m["from"] == me and m["to"] == peer))]
        res.sort(key=lambda m: m["ts"])
        return res

    def peers(self):
        me = self.cfg["my_id"]
        last = {}
        with self.lock:
            for m in self.msgs.values():
                if m["to"].startswith("g:"):
                    p = m["to"]
                else:
                    p = m["to"] if m["from"] == me else m["from"]
                if p:
                    last[p] = max(last.get(p, 0), m["ts"])
            for gid in self.groups:
                last.setdefault("g:" + gid, 0)
        for p in self.extra:
            last.setdefault(p, 0)
        hid = store.hidden()
        pin = store.pinned()
        res = [p for p in last if ("peer:" + p) not in hid]
        res.sort(key=lambda p: (p in pin, last[p]), reverse=True)
        return res

    def title(self, peer):
        if peer.startswith("g:"):
            g = self.groups.get(peer[2:])
            return g["name"] if g else "ग्रुप"
        n = store.contacts().get(peer)
        return n or self.peer_name(peer) or peer

    def peer_name(self, peer):
        with self.lock:
            c = [m for m in self.msgs.values() if m["from"] == peer and m["fromName"]]
        return max(c, key=lambda m: m["ts"])["fromName"] if c else ""

    def members(self, peer):
        g = self.groups.get(peer[2:]) if peer.startswith("g:") else None
        return list(g["members"]) if g else []

    def _theirs(self, peer):
        me = self.cfg["my_id"]
        with self.lock:
            if peer.startswith("g:"):
                return [m for m in self.msgs.values() if m["to"] == peer and m["from"] != me]
            return [m for m in self.msgs.values() if m["from"] == peer and m["to"] == me]

    def unread(self, peer):
        r = float(self.read.get(peer, 0))
        return sum(1 for m in self._theirs(peer) if m["ts"] > r and not m["deleted"])

    def mark_read(self, peer):
        ts = [m["ts"] for m in self._theirs(peer)]
        if ts and max(ts) > float(self.read.get(peer, 0)):
            self.read[peer] = max(ts)
            store.set_read(peer, max(ts))
            self.read_ver += 1

    def add_peer(self, peer):
        if not peer.startswith("g:") and peer not in self.extra:
            self.extra.append(peer)
            store.add_peer(peer)
            self.read_ver += 1

    def uploads_for(self, peer):
        return [u for u in list(self.uploads.values()) if u["peer"] == peer]

    # ---------- send ----------
    def _base(self, peer, typ):
        return {"from": self.cfg["my_id"], "to": peer, "type": typ, "fromName": self.cfg["name"]}

    def _bg(self, fn):
        def run():
            try:
                fn()
            except Exception as e:
                self.error = str(e)
                sounds.play("error")

        threading.Thread(target=run, daemon=True).start()

    def send_text(self, peer, text, reply=""):
        t = text.strip()
        if not t or self._conf is None:
            return
        sounds.play("send")

        def go():
            f = {**self._base(peer, "text"), "text": t}
            if reply:
                f["reply"] = reply
            self._mk().create_call("messages", f)
            self.wake.set()

        self._bg(go)

    def edit(self, m, new_text):
        t = new_text.strip()
        if not t or m["from"] != self.cfg["my_id"] or m["type"] != "text" or self._conf is None:
            return
        m["text"] = t
        m["edited"] = True
        self.version += 1
        self._bg(lambda: self._mk().patch(f"messages/{m['id']}", {"text": t, "edited": True}))

    def delete_all(self, m):
        if m["from"] != self.cfg["my_id"] or self._conf is None:
            return
        m["deleted"] = True
        m["text"] = ""
        self.version += 1

        def go():
            fs = self._mk()
            fs.patch(f"messages/{m['id']}", {"deleted": True, "text": "", "thumb": ""})
            if m["blobId"]:
                for i in range(m["chunks"]):
                    try:
                        fs.delete(f"blobs/{m['blobId']}_{i}")
                    except Exception:
                        pass

        self._bg(go)

    def delete_me(self, m):
        store.hide(m["id"])
        self.version += 1

    # ---------- groups ----------
    def create_group(self, name, members, done):
        ids = []
        for x in members + [self.cfg["my_id"]]:
            x = x.strip()
            if x and x not in ids:
                ids.append(x)

        def go():
            gid = self._mk().create_call("groups", {
                "name": name.strip(), "members": ids, "createdBy": self.cfg["my_id"]})
            self.groups[gid] = {"id": gid, "name": name.strip(), "members": ids}
            self.version += 1
            done("g:" + gid)

        def run():
            try:
                go()
            except Exception as e:
                self.error = str(e)
                sounds.play("error")
                done(None)

        threading.Thread(target=run, daemon=True).start()

    def add_member(self, peer, pid):
        gid = peer[2:]
        g = self.groups.get(gid)
        if g and pid not in g["members"]:
            g["members"].append(pid)
            self.version += 1
        self._bg(lambda: self._mk().array_change(f"groups/{gid}", "members", pid, True))

    def leave_group(self, peer):
        gid = peer[2:]
        self._bg(lambda: self._mk().array_change(f"groups/{gid}", "members", self.cfg["my_id"], False))
        store.hide("peer:" + peer)
        self.groups.pop(gid, None)
        self.version += 1

    # ---------- attachments ----------
    def send_path(self, peer, path, kind):
        if self._conf is None:
            return
        self._bg(lambda: self._send_path(peer, path, kind))

    def send_voice(self, peer, path, dur):
        if self._conf is None:
            return

        def go():
            with open(path, "rb") as f:
                data = f.read()
            if len(data) > MAX_BYTES:
                raise RuntimeError("वॉइस मैसेज बहुत बड़ा है")
            self._upload(peer, "voice", os.path.basename(path), "audio/wav", data, "", dur)

        self._bg(go)

    def _send_path(self, peer, path, kind):
        name = os.path.basename(path)
        thumb = ""
        mime = "application/octet-stream"
        if kind == "image":
            from PIL import Image, ImageOps

            im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
            im.thumbnail((1280, 1280))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=75)
            data = buf.getvalue()
            t = im.copy()
            t.thumbnail((220, 220))
            tb = io.BytesIO()
            t.save(tb, "JPEG", quality=60)
            thumb = base64.b64encode(tb.getvalue()).decode()
            name = os.path.splitext(name)[0] + ".jpg"
            mime = "image/jpeg"
        else:
            if os.path.getsize(path) > MAX_BYTES:
                raise RuntimeError("फ़ाइल 8 MB से बड़ी है, नहीं भेज सकते")
            with open(path, "rb") as f:
                data = f.read()
            if kind == "video":
                thumb = self._video_thumb(path)
                mime = "video/mp4"
        if len(data) > MAX_BYTES:
            raise RuntimeError("फ़ाइल 8 MB से बड़ी है, नहीं भेज सकते")
        self._upload(peer, kind, name, mime, data, thumb, 0)

    def _upload(self, peer, typ, name, mime, data, thumb, dur):
        fs = self._mk()
        blob = uuid.uuid4().hex[:20]
        b64 = base64.b64encode(data).decode()
        parts = [b64[i:i + CHUNK] for i in range(0, len(b64), CHUNK)]
        self.uploads[blob] = {"peer": peer, "name": name, "percent": 0}
        try:
            for i, p in enumerate(parts):
                fs.patch(f"blobs/{blob}_{i}", {"d": p})
                self.uploads[blob]["percent"] = (i + 1) * 100 // len(parts)
            f = {**self._base(peer, typ), "name": name, "mime": mime, "size": len(data),
                 "chunks": len(parts), "blobId": blob, "thumb": thumb}
            if dur:
                f["dur"] = int(dur)
            fs.create_call("messages", f)
            sounds.play("attach_sent")
            self.wake.set()
        finally:
            self.uploads.pop(blob, None)

    @staticmethod
    def _video_thumb(path):
        try:
            import av

            c = av.open(path)
            for frame in c.decode(video=0):
                im = frame.to_image().convert("RGB")
                im.thumbnail((220, 220))
                b = io.BytesIO()
                im.save(b, "JPEG", quality=60)
                c.close()
                return base64.b64encode(b.getvalue()).decode()
            c.close()
        except Exception:
            pass
        return ""

    # ---------- download / play ----------
    def thumb(self, m):
        mid = m["id"]
        if mid in self.thumbs:
            return self.thumbs[mid]
        if mid not in self._thumb_loading:
            self._thumb_loading.add(mid)
            threading.Thread(target=self._load_thumb, args=(mid,), daemon=True).start()
        return None

    def _load_thumb(self, mid):
        try:
            d = self._mk().get(f"messages/{mid}")
            self.thumbs[mid] = (d or {}).get("thumb", "") or ""
        except Exception:
            self.thumbs[mid] = ""
        self.version += 1

    def fetch_file(self, m):
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", m["name"] or "file")
        f = CACHE_DIR / f"chat_{m['blobId']}_{safe}"
        if f.exists() and f.stat().st_size > 0:
            return f
        fs = self._mk()
        try:
            with open(f, "wb") as out:
                for i in range(m["chunks"]):
                    d = fs.get(f"blobs/{m['blobId']}_{i}")
                    if not d or "d" not in d:
                        raise RuntimeError(f"फ़ाइल का हिस्सा {i} नहीं मिला")
                    out.write(base64.b64decode(d["d"]))
        except Exception:
            try:
                f.unlink()
            except Exception:
                pass
            raise
        return f

    def play_voice(self, m):
        """वॉइस मैसेज चलाओ / रोको (दोबारा दबाने पर रुकता है)."""
        try:
            import winsound
        except ImportError:
            return
        if self.playing_id == m["id"]:
            winsound.PlaySound(None, winsound.SND_PURGE)
            self.playing_id = ""
            self.version += 1
            return

        def run():
            try:
                path = _to_wav(self.fetch_file(m))
                self.playing_id = m["id"]
                self.version += 1
                winsound.PlaySound(path, winsound.SND_FILENAME)  # khatam hone tak ruka rahega
            except Exception as e:
                self.error = str(e)
                sounds.play("error")
            finally:
                if self.playing_id == m["id"]:
                    self.playing_id = ""
                self.version += 1

        threading.Thread(target=run, daemon=True).start()
