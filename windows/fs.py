import datetime
import random
import string

import requests

MSG_FIELDS = ["from", "to", "type", "text", "name", "mime", "size", "chunks", "blobId",
              "fromName", "createdAt", "edited", "deleted", "reply", "dur"]


def enc(v):
    if isinstance(v, bool):
        return {"booleanValue": v}
    if isinstance(v, int):
        return {"integerValue": str(v)}
    if isinstance(v, str):
        return {"stringValue": v}
    if isinstance(v, (list, tuple)):
        return {"arrayValue": {"values": [enc(x) for x in v]}}
    if isinstance(v, dict):
        return {"mapValue": {"fields": {k: enc(x) for k, x in v.items()}}}
    if isinstance(v, datetime.datetime):
        u = v.astimezone(datetime.timezone.utc)
        return {"timestampValue": u.strftime("%Y-%m-%dT%H:%M:%S.%fZ")}
    raise TypeError(f"unsupported: {type(v)}")


def dec(v):
    if "stringValue" in v:
        return v["stringValue"]
    if "integerValue" in v:
        return int(v["integerValue"])
    if "booleanValue" in v:
        return v["booleanValue"]
    if "timestampValue" in v:
        return v["timestampValue"]
    if "arrayValue" in v:
        return [dec(x) for x in v["arrayValue"].get("values", [])]
    if "mapValue" in v:
        return {k: dec(x) for k, x in v["mapValue"].get("fields", {}).items()}
    return None


class Firestore:
    """Firebase Firestore se REST ke zariye baat (login ke bina, khule rules ke saath)."""

    def __init__(self, project, key=""):
        self.project = project
        self.base = f"https://firestore.googleapis.com/v1/projects/{project}/databases/(default)/documents"
        self.key = key
        self.s = requests.Session()

    def _params(self, extra=None):
        p = list(extra or [])
        if self.key:
            p.append(("key", self.key))
        return p

    @staticmethod
    def _check(r):
        if r.status_code >= 300:
            try:
                msg = r.json()["error"]["message"]
            except Exception:
                msg = r.text[:200]
            raise RuntimeError(f"Firebase {r.status_code}: {msg}")
        return r

    @staticmethod
    def _doc(d):
        f = {k: dec(v) for k, v in d.get("fields", {}).items()}
        f["_id"] = d["name"].split("/")[-1]
        return f

    def _docname(self, path):
        return f"projects/{self.project}/databases/(default)/documents/{path}"

    def create_call(self, collection, fields):
        """Naya document; 'createdAt' mein Firebase SERVER ka samay (PC ki ghadi galat ho tab bhi theek)."""
        doc_id = "".join(random.choice(string.ascii_letters + string.digits) for _ in range(20))
        body = {
            "writes": [
                {
                    "update": {"name": self._docname(f"{collection}/{doc_id}"),
                               "fields": {k: enc(v) for k, v in fields.items()}},
                    "updateTransforms": [{"fieldPath": "createdAt", "setToServerValue": "REQUEST_TIME"}],
                }
            ]
        }
        self._check(self.s.post(f"{self.base}:commit", params=self._params(), json=body, timeout=30))
        return doc_id

    def array_change(self, path, field, value, add=True):
        tr = {"fieldPath": field}
        vals = {"values": [{"stringValue": value}]}
        if add:
            tr["appendMissingElements"] = vals
        else:
            tr["removeAllFromArray"] = vals
        body = {"writes": [{
            "update": {"name": self._docname(path)},
            "updateMask": {"fieldPaths": []},
            "updateTransforms": [tr],
            "currentDocument": {"exists": True},
        }]}
        self._check(self.s.post(f"{self.base}:commit", params=self._params(), json=body, timeout=30))

    def get(self, path):
        r = self.s.get(f"{self.base}/{path}", params=self._params(), timeout=30)
        if r.status_code == 404:
            return None
        self._check(r)
        return self._doc(r.json())

    def patch(self, path, fields):
        params = self._params([("updateMask.fieldPaths", k) for k in fields])
        body = {"fields": {k: enc(v) for k, v in fields.items()}}
        self._check(self.s.patch(f"{self.base}/{path}", params=params, json=body, timeout=60))

    def delete(self, path):
        r = self.s.delete(f"{self.base}/{path}", params=self._params(), timeout=30)
        if r.status_code not in (200, 404):
            self._check(r)

    def list(self, path):
        r = self.s.get(f"{self.base}/{path}", params=self._params([("pageSize", "100")]), timeout=15)
        if r.status_code == 404:
            return []
        self._check(r)
        return [self._doc(d) for d in r.json().get("documents", [])]

    def _run_query(self, structured):
        r = self._check(self.s.post(f"{self.base}:runQuery", params=self._params(),
                                    json={"structuredQuery": structured}, timeout=20))
        out = []
        for item in r.json():
            d = item.get("document")
            if d:
                out.append(self._doc(d))
        return out

    def incoming(self, my_id):
        return self._run_query({
            "from": [{"collectionId": "calls"}],
            "where": {
                "compositeFilter": {
                    "op": "AND",
                    "filters": [
                        {"fieldFilter": {"field": {"fieldPath": "to"}, "op": "EQUAL",
                                         "value": {"stringValue": my_id}}},
                        {"fieldFilter": {"field": {"fieldPath": "status"}, "op": "EQUAL",
                                         "value": {"stringValue": "ringing"}}},
                    ],
                }
            },
            "limit": 5,
        })

    def messages_for(self, value, field):
        """field = 'to' ya 'from'. Thumbnail ke bina (halka)."""
        return self._run_query({
            "from": [{"collectionId": "messages"}],
            "where": {"fieldFilter": {"field": {"fieldPath": field}, "op": "EQUAL",
                                      "value": {"stringValue": value}}},
            "select": {"fields": [{"fieldPath": f} for f in MSG_FIELDS]},
        })

    def messages_since(self, ts):
        return self._run_query({
            "from": [{"collectionId": "messages"}],
            "where": {"fieldFilter": {"field": {"fieldPath": "createdAt"},
                                      "op": "GREATER_THAN_OR_EQUAL",
                                      "value": {"timestampValue": ts}}},
            "orderBy": [{"field": {"fieldPath": "createdAt"}, "direction": "ASCENDING"}],
            "select": {"fields": [{"fieldPath": f} for f in MSG_FIELDS]},
            "limit": 200,
        })

    def groups_for(self, my_id):
        return self._run_query({
            "from": [{"collectionId": "groups"}],
            "where": {"fieldFilter": {"field": {"fieldPath": "members"}, "op": "ARRAY_CONTAINS",
                                      "value": {"stringValue": my_id}}},
        })
