"""Immutable private objects. Trust comes from a separately retained SHA-256."""
from contextlib import contextmanager
from hashlib import file_digest
from http.client import HTTPException
import os
from pathlib import Path
import re
import shutil
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from ..wire import encode, read_json, require

ROOT = Path(__file__).resolve().parents[3]


def private(path):
    path = Path(path)
    require(path.is_absolute() and not path.resolve().is_relative_to(ROOT), "use an absolute private path outside Git")
    for item in (path, *path.parents):
        require(not item.is_symlink() and not item.is_junction(), "linked private path")
    return path.resolve()


def pin(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value), "need independent lowercase SHA-256")
    return value


def sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def valid(path, expected, size=None):
    pin(expected)
    if not path.exists():
        return False
    require(path.is_file() and (size is None or path.stat().st_size == size) and sha(path) == expected,
            "existing input differs, preserve it and restore a verified copy")
    return True


@contextmanager
def publish(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("." + uuid4().hex + ".partial")
    try:
        yield temp
        if os.name == "nt":
            temp.rename(path)
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def save(path, value):
    data = encode(value)
    if path.exists():
        require(path.read_bytes() == data, "immutable record changed, use a new authorized version")
    else:
        with publish(path) as temp:
            temp.write_bytes(data)
    return path


def capacity(path, needed):
    while not path.exists():
        path = path.parent
    require(0 <= needed <= shutil.disk_usage(path).free, f"insufficient disk, reserve {needed} bytes")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def authorized(url, data=None, headers=None):
    metadata = "http://169.254.169.254/computeMetadata/v1/instance/service-accounts/default/token"
    opener = build_opener(ProxyHandler({}), NoRedirect())
    credential = os.getenv("PRIMA_DRIVE_TOKEN_FILE") if url.startswith(DRIVE_API) else None
    if credential:
        with private(credential).open("rb") as stream:
            raw = stream.read(16385)
        require(len(raw) <= 16384 and re.fullmatch(rb"[!-~]{1,16384}", raw.strip()),
                "invalid Drive access token file")
        token = raw.strip().decode("ascii")
    else:
        with opener.open(Request(metadata, headers={"Metadata-Flavor": "Google"}), timeout=5) as response:
            require(response.headers.get("Metadata-Flavor") == "Google", "VM identity unavailable")
            token = read_json(response.read(16384))["access_token"]
    return opener.open(Request(url, data=data, headers={"Authorization": "Bearer " + token, **(headers or {})}),
                       timeout=60)


def retry(operation):
    for i in range(3):
        try:
            return operation()
        except (OSError, HTTPException) as exc:
            if isinstance(exc, (FileNotFoundError, PermissionError)):
                raise
            if isinstance(exc, HTTPError):
                if exc.code == 404:
                    raise FileNotFoundError("object unavailable") from None
                if exc.code not in (408, 429, 500, 502, 503, 504):
                    raise PermissionError(f"private store HTTP {exc.code}") from None
            if i == 2:
                raise
            sleep(2 ** i)


DRIVE_API = "https://www.googleapis.com/drive/v3/files"
DRIVE_ID = re.compile(r"[a-zA-Z0-9_-]{10,256}")


def drive_open(folder, key):
    """Read one exact digest from the authenticated release folder. Never follow shortcuts."""
    pin(key)
    query = urlencode(dict(q=f"'{folder}' in parents and name = '{key}' and trashed = false",
                           pageSize=2, spaces="drive", supportsAllDrives="true", includeItemsFromAllDrives="true",
                           fields="nextPageToken,incompleteSearch,files(id,name,parents,mimeType)"))
    with authorized(DRIVE_API + "?" + query) as response:
        raw = response.read(65537)
    require(len(raw) <= 65536, "oversized Drive listing")
    page = read_json(raw)
    require(isinstance(page, dict) and isinstance(page.get("files"), list), "invalid Drive listing")
    rows = page["files"]
    require(not page.get("nextPageToken") and not page.get("incompleteSearch") and len(rows) <= 1,
            "ambiguous or incomplete Drive release")
    if not rows:
        raise FileNotFoundError("missing Drive object or folder access")
    row = rows[0]
    require(isinstance(row, dict) and row.get("name") == key and row.get("parents") == [folder]
            and isinstance(row.get("id"), str) and DRIVE_ID.fullmatch(row["id"])
            and isinstance(row.get("mimeType"), str) and not row["mimeType"].startswith("application/vnd.google-apps."),
            "unexpected Drive object, parent or shortcut")
    return authorized(DRIVE_API + "/" + row["id"] + "?alt=media&supportsAllDrives=true")


class Store:
    def __init__(self, location, offline=False):
        self.drive = location.startswith("drive://")
        self.cloud = self.drive or location.startswith("gs://")
        self.offline = offline
        if self.drive:
            self.folder = location.removeprefix("drive://")
            require(DRIVE_ID.fullmatch(self.folder), "use drive:// followed by the release folder ID")
            self.prefix = ""
        elif self.cloud:
            bucket, _, prefix = location[5:].partition("/")
            require(re.fullmatch("[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket)
                    and re.fullmatch("[a-zA-Z0-9/_-]*", prefix), "invalid private GCS location")
            self.base = "/storage/v1/b/" + bucket + "/o"
            self.prefix = prefix.strip("/")
        else:
            self.root = private(location)

    def object(self, key):
        require(re.fullmatch("[a-zA-Z0-9_-]+", key), "invalid object key")
        if self.cloud:
            require(not self.offline, "offline mode needs local objects")
            return quote("/".join(filter(None, (self.prefix, key))), safe="")
        return private(self.root / key)

    def open(self, key):
        obj = self.object(key)
        if self.drive:
            return drive_open(self.folder, obj)
        if self.cloud:
            return authorized("https://storage.googleapis.com" + self.base + "/" + obj + "?alt=media")
        return obj.open("rb")

    def message(self, key):
        def read():
            with self.open(key) as stream:
                data = stream.read(16385)
                require(len(data) <= 16384, "oversized peer message")
                return read_json(data)
        return retry(read)

    def put(self, key, path):
        require(not self.drive, "Drive is read-only. Use a local export for staging and GCS or local exchange for writes")
        obj = self.object(key)
        if not self.cloud:
            if not valid(obj, sha(path)):
                with publish(obj) as temp:
                    shutil.copyfile(path, temp)
                    require(valid(temp, sha(path)), "copy failed")
            return

        def send():
            url = "https://storage.googleapis.com/upload" + self.base + "?uploadType=media&ifGenerationMatch=0&name=" + obj
            headers = {"Content-Type": "application/octet-stream", "Content-Length": str(path.stat().st_size)}
            with path.open("rb") as data:
                try:
                    with authorized(url, data, headers) as response:
                        require(int(read_json(response.read())["size"]) == path.stat().st_size, "upload size mismatch")
                except HTTPError as exc:
                    if exc.code != 412:
                        raise
                    with self.open(key) as old:
                        require(file_digest(old, "sha256").hexdigest() == sha(path), "existing object differs")
        retry(send)

    def get(self, key, path, expected, size=None, limit=8 << 20):
        if valid(path, expected, size):
            return 0
        maximum = limit if size is None else size
        capacity(path, maximum)

        def receive():
            start = last = monotonic()
            total = 0
            with self.open(key) as source, publish(path) as temp:
                with temp.open("xb") as target:
                    while chunk := source.read(1 << 20):
                        total += len(chunk)
                        require(total <= maximum, "object exceeds approved bytes")
                        target.write(chunk)
                        now = monotonic()
                        if now - last > 10:
                            eta = f", ETA {(maximum-total)*(now-start)/total:.0f}s" if size else ""
                            print(f"{total} bytes in {now-start:.1f}s{eta}", flush=True)
                            last = now
                require(valid(temp, expected, size), "download failed")
            return total
        return retry(receive)
