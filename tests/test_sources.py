import pytest

from tools.check_sources import git, remote_refs, sha256, verify_destination, verify_upstream


@pytest.fixture
def source_pin(tmp_path):
    repo = tmp_path / "upstream"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "core.autocrlf", "false")
    path = "source.txt"
    raw = "Café\nexit\n".encode()
    (repo / path).write_bytes(raw)
    git(repo, "add", path)
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "-c", "core.hooksPath=disabled-hooks", "commit", "-qm", "fixture")
    rev = git(repo, "rev-parse", "HEAD").decode().strip()
    git(repo, "update-ref", "refs/remotes/origin/main", rev)
    oid = git(repo, "rev-parse", f"{rev}:{path}").decode().strip()
    item = dict(upstream_path=path, git_blob=oid, upstream_sha256=sha256(raw),
                destination="copy.txt", local_sha256=sha256(raw), kind="copied",
                historical_checkout=dict(representation="lf_to_crlf", sha256=sha256(raw.replace(b"\n", b"\r\n"))))
    (tmp_path / item["destination"]).write_bytes(raw)
    return tmp_path, repo, rev, item, raw


def test_git_pin_is_identical_under_lf_and_crlf(source_pin):
    root, repo, rev, item, raw = source_pin
    checkout = repo / item["upstream_path"]
    for data in (raw, raw.replace(b"\n", b"\r\n")):
        checkout.write_bytes(data)
        assert verify_upstream(item, repo, rev, remote_refs) == "fetched"
        verify_destination(item, root)
    checkout.write_bytes(b"substantive\r\nedit\r\n")
    with pytest.raises(ValueError, match="checkout differs"):
        verify_upstream(item, repo, rev, remote_refs)
    checkout.write_bytes(raw.replace(b"\n", b"\r\n"))
    asset = item | {"destination": "src/prima_act/assets/tokenizer.json"}
    with pytest.raises(ValueError, match="checkout differs"):
        verify_upstream(asset, repo, rev, remote_refs)


def test_destination_pin_is_exact_and_missing_revisions_are_reported(source_pin):
    root, repo, rev, item, raw = source_pin
    (root / item["destination"]).write_bytes(raw.replace(b"\n", b"\r\n"))
    with pytest.raises(ValueError, match="destination bytes changed"):
        verify_destination(item, root)
    missing = "0" * 40
    with pytest.raises(ValueError, match="missing revision"):
        verify_upstream(item, repo, missing, remote_refs)
    fallback = item | {"reachable_reference": dict(revision=rev, git_blob=item["git_blob"],
                                                   upstream_sha256=item["upstream_sha256"])}
    fallback.pop("historical_checkout")
    assert verify_upstream(fallback, repo, missing, remote_refs) == "historical-unavailable"
    git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    assert verify_upstream(item, repo, rev, remote_refs) == "local-only"
