"""Exercise both runner paths against a controlled Drive API, without live credentials."""
from io import BytesIO
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from prima_act.benchmarks import input_steward, input_store as store, prepare_inputs as prep
from prima_act.wire import digest, encode

FOLDER = "private_release_123"
LOCATION = "drive://" + FOLDER
OBJECT = "object_123456"
DATA = b"controlled"
KEY = digest(DATA)


def listing(name=KEY, **changes):
    return dict(id=OBJECT, name=name, parents=[FOLDER], mimeType="application/octet-stream") | changes


@pytest.mark.parametrize("side", ["A", "B"])
def test_drive_release(tmp_path, monkeypatch, side):
    revision = "approved"
    pool = store.save(tmp_path / "pool", dict(passages=["one", "two"], question="Which?"))
    selected = input_steward.select(store.read_json(pool.read_bytes()))
    sample = encode(selected)
    recipe = dict(scope="qualification", expires="2099-01-02T00:00:00Z",
                  sample=dict(path=str(pool), sha256=store.sha(pool), version="1", license="test"))
    settings = dict(session=dict(study="vm-qualification-demo", skew_ms=50, start_utc="2099-01-01T00:00:00Z"),
                    provider_stop_utc=recipe["expires"], minimum_free_bytes=5 << 20, sample_sha256=digest(sample))
    home = tmp_path / "vm" / side
    spec = dict(home=str(home), store=LOCATION, settings=settings)
    ref = input_steward.package(recipe, tmp_path, side, spec, revision, True)
    key = ref["manifest_sha256"]
    export = tmp_path / "drive-export" / side / key
    assert {p.name for p in export.iterdir()} == {key, digest(sample)}
    assert ref["store"] == LOCATION
    calls = []

    def api(url):
        assert url.startswith(store.DRIVE_API)
        parsed = urlsplit(url)
        query = parse_qs(parsed.query)
        if "q" in query:
            clause, = query["q"]
            name = clause.split("'")[3]
            assert clause == f"'{FOLDER}' in parents and name = '{name}' and trashed = false"
            return BytesIO(encode(dict(files=[listing(name, id=name)])))
        assert query["alt"] == ["media"]
        calls.append(parsed.path.split("/")[-1])
        return (export / calls[-1]).open("rb")

    monkeypatch.setattr(store, "authorized", api)
    monkeypatch.setattr(prep, "release", lambda: revision)
    monkeypatch.setattr(prep, "host_issues", lambda cfg: [])
    monkeypatch.setattr(prep, "capacity", lambda *args: None)
    monkeypatch.setattr(prep, "setup", lambda *args: dict(controller={}, worker={}, native_library="fixture",
                                                        inputs={"model": "fixture"}))
    monkeypatch.setattr(prep, "qualify", lambda *args: "controlled")
    args = SimpleNamespace(side=side, scope="qualification", check_only=True, start=False, offline=False,
                           reference=tmp_path / f"{side}-{key}.json")
    assert prep.process(args, {}) == "INVENTORY ONLY"
    assert calls == [key] and not home.exists()
    args.check_only = False
    assert prep.process(args, {}) == "controlled"
    path = home / "packages" / key / "exposed.json"
    assert path.read_bytes() == sample
    assert prep.process(args, {}) == "controlled"
    assert calls == [key, key, digest(sample)]
    path.unlink()
    assert prep.process(args, {}) == "controlled"
    assert calls[-1] == digest(sample) and len(calls) == 4
    (export / "extra").touch()
    with pytest.raises(ValueError, match="unexpected files"):
        input_steward.package(recipe, tmp_path, side, spec, revision, True)


@pytest.mark.parametrize("page", [
    dict(files=[]), dict(files=[listing(), listing()]), dict(files=[listing()], nextPageToken="more"),
    dict(files=[listing()], incompleteSearch=True), dict(files=[listing(parents=["other"])]),
    dict(files=[listing(mimeType="application/vnd.google-apps.shortcut")]),
    dict(files=[listing(id="../outside")]), dict(files=[listing("wrong")])])
def test_reject_unsafe_listing(monkeypatch, page):
    monkeypatch.setattr(store, "authorized", lambda url: BytesIO(encode(page)))
    with pytest.raises((ValueError, FileNotFoundError)):
        store.Store(LOCATION).open(KEY)


def test_drive_fail_closed(tmp_path, monkeypatch):
    for suffix in ("/child", "?more", "' or true", "#fragment"):
        with pytest.raises(ValueError):
            store.Store(LOCATION + suffix)
    backend = store.Store(LOCATION)
    with pytest.raises(ValueError, match="read-only"):
        backend.put(KEY, tmp_path)
    with pytest.raises(ValueError, match="offline"):
        store.Store(LOCATION, offline=True).open(KEY)
    target = tmp_path / "verified"
    monkeypatch.setattr(store, "authorized", lambda url: BytesIO(
        b"wrong" if "alt=media" in url else encode(dict(files=[listing()]))))
    with pytest.raises(ValueError):
        backend.get(KEY, target, KEY, len(DATA))
    assert not target.exists()
    monkeypatch.setattr(store, "authorized", lambda url: (_ for _ in ()).throw(PermissionError()))
    with pytest.raises(PermissionError):
        backend.get(KEY, target, KEY)


def test_drive_token_is_scoped(tmp_path, monkeypatch):
    token = tmp_path / "short-lived"
    token.write_text("fixture-access\n")
    monkeypatch.setenv("PRIMA_DRIVE_TOKEN_FILE", str(token))
    calls = []

    def request(req, timeout):
        calls.append(req)
        if req.get_header("Metadata-flavor"):
            response = BytesIO(encode({"access_token": "fixture-gce"}))
            response.headers = {"Metadata-Flavor": "Google"}
            return response
        return BytesIO()

    monkeypatch.setattr(store, "build_opener", lambda *args: SimpleNamespace(open=request))
    store.authorized(store.DRIVE_API)
    assert calls[-1].get_header("Authorization") == "Bearer fixture-access"
    store.authorized("https://storage.googleapis.com/storage/v1/b/example/o")
    assert calls[-1].get_header("Authorization") == "Bearer fixture-gce"
    token.write_text("bad\nheader")
    with pytest.raises(ValueError):
        store.authorized(store.DRIVE_API)
    monkeypatch.delenv("PRIMA_DRIVE_TOKEN_FILE")
    store.authorized(store.DRIVE_API)
    assert calls[-1].get_header("Authorization") == "Bearer fixture-gce"
