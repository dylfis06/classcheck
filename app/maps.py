"""Small, explicit Photon searches; no autocomplete or background lookups."""
import json
import os
import threading
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from .browser import validate_location


class PlaceSearch:
    def __init__(self):
        self.endpoint = os.environ.get("PHOTON_URL", "https://photon.komoot.io/api/")
        parts = urlsplit(self.endpoint)
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("PHOTON_URL must be a valid HTTPS endpoint.")
        self.lock = threading.Lock()
        self.cache = {}
        self.last_request = 0

    def search(self, query):
        if not isinstance(query, str) or not 3 <= len(query.strip()) <= 200:
            raise ValueError("Enter a building or address containing 3–200 characters.")
        query = query.strip()
        key = query.casefold()
        with self.lock:
            if key in self.cache:
                return self.cache[key]
            if time.monotonic() - self.last_request < 1:
                raise ValueError("Wait a second before searching again.")
            self.last_request = time.monotonic()
            request = Request(self.endpoint + "?" + urlencode({"q": query, "limit": 5}),
                              headers={"User-Agent": "ClassCheckIn/0.3 (private Raspberry Pi class dashboard)", "Accept": "application/json"})
            try:
                with urlopen(request, timeout=8) as response:
                    raw = response.read(262145)
                if len(raw) > 262144:
                    raise ValueError()
                features = json.loads(raw)["features"]
                results = []
                for feature in features[:5]:
                    lon, lat = feature["geometry"]["coordinates"][:2]
                    point = validate_location({"enabled": True, "latitude": lat, "longitude": lon})
                    props = feature["properties"]
                    label = ", ".join(dict.fromkeys(str(props[k]) for k in ("name", "housenumber", "street", "city", "state", "country") if props.get(k)))
                    results.append({"latitude": point["latitude"], "longitude": point["longitude"], "label": label[:200] or "Map result"})
            except Exception:
                # Neither query contents nor provider response bodies belong in logs.
                raise ValueError("Address search is unavailable. Try again later, or place a pin / enter coordinates directly.") from None
            if len(self.cache) >= 128:
                self.cache.pop(next(iter(self.cache)))
            self.cache[key] = results
            return results
