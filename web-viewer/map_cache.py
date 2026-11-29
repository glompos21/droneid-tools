"""On-disk cache for the map files the viewer page needs.

The page asks csv_viewer.py for OpenStreetMap tiles and the Leaflet library
instead of going to the internet itself. The first request for a file is
fetched upstream and saved under the cache directory; later requests (also
after a restart, also with no internet) are served from disk. So an area
looked at once online stays available offline.

Only fixed upstream URLs are ever fetched (tile coordinates are validated
integers, Leaflet files are checked against pinned SHA-256 hashes), so the
server cannot be used to fetch arbitrary URLs.

Tiles are fetched on demand only, one per request from the browser. There is
no bulk pre-download: that is not allowed by the OSM tile usage policy.
"""
import base64
import hashlib
import os
import tempfile
import urllib.request

TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
MAX_ZOOM = 19
# OSM requires an identifying User-Agent for tile requests.
USER_AGENT = "droneid-tools-csv-viewer (local tile cache)"
FETCH_TIMEOUT_S = 10
MAX_BYTES = 1 << 20

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

# name -> (upstream URL, content type, SRI sha256 as used in the page's <script>/<link>)
VENDOR = {
    "leaflet.css": ("https://unpkg.com/leaflet@1.9.4/dist/leaflet.css", "text/css; charset=utf-8",
                    "p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY="),
    "leaflet.js": ("https://unpkg.com/leaflet@1.9.4/dist/leaflet.js", "application/javascript; charset=utf-8",
                   "20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo="),
}


def http_fetch(url):
    """Body of url, or None on any network/HTTP error."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT_S) as r:
            body = r.read(MAX_BYTES + 1)
    except (OSError, ValueError):  # URLError, HTTPError, timeouts are all OSError
        return None
    return body if len(body) <= MAX_BYTES else None


def sri_ok(body, sri):
    return base64.b64encode(hashlib.sha256(body).digest()).decode() == sri


class MapCache:
    def __init__(self, root, fetch=http_fetch):
        self.root = root
        self.fetch = fetch

    def tile(self, z, x, y):
        """PNG bytes of an OSM tile, from disk or fetched and saved; None if unavailable."""
        n = 1 << z if 0 <= z <= MAX_ZOOM else 0
        if not (0 <= x < n and 0 <= y < n):
            return None
        path = os.path.join(self.root, "tiles", str(z), str(x), f"{y}.png")
        body = self._read(path)
        if body is None:
            body = self.fetch(TILE_URL.format(z=z, x=x, y=y))
            if body is None or not body.startswith(PNG_MAGIC):
                return None
            self._write(path, body)
        return body

    def vendor(self, name):
        """(body, content type) of a pinned Leaflet file; None if unknown/unavailable."""
        if name not in VENDOR:
            return None
        url, ctype, sri = VENDOR[name]
        path = os.path.join(self.root, "vendor", name)
        body = self._read(path)
        if body is None:
            body = self.fetch(url)
            if body is None or not sri_ok(body, sri):
                return None
            self._write(path, body)
        return body, ctype

    @staticmethod
    def _read(path):
        try:
            with open(path, "rb") as f:
                return f.read()
        except OSError:
            return None

    @staticmethod
    def _write(path, body):
        """Atomic, so a half-written file is never served. Cache write errors are not fatal."""
        d = os.path.dirname(path)
        try:
            os.makedirs(d, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=d, suffix=".part")
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(body)
                os.replace(tmp, path)
            except BaseException:
                os.unlink(tmp)
                raise
        except OSError:
            pass
