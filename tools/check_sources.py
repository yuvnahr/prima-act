"""Verify shipped file bytes and, with --upstream, local Git objects and checkouts."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def source_root():
    env = ROOT / ".env"
    local = {}
    if env.is_file():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            if separator and not key.lstrip().startswith("#"):
                local[key.strip()] = value.strip()
    return Path(os.environ.get("PRIMA_SOURCE_ROOT") or local.get("PRIMA_SOURCE_ROOT") or ROOT.parent)


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def git(repo, *args):
    return subprocess.run(
        ["git", "-c", f"safe.directory={repo.as_posix()}", "-C", repo, *args],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ).stdout


def revision_exists(repo, revision):
    try:
        git(repo, "cat-file", "-e", f"{revision}^{{commit}}")
    except subprocess.CalledProcessError:
        return False
    return True


def remote_refs(repo, revision):
    return git(repo, "for-each-ref", f"--contains={revision}", "--format=%(refname)",
               "refs/remotes/origin").decode().splitlines()


def verify_blob(repo, revision, path, pin):
    object_id = git(repo, "rev-parse", "--verify", f"{revision}:{path}").decode().strip()
    raw = git(repo, "cat-file", "blob", object_id)
    if object_id != pin["git_blob"] or sha256(raw) != pin["upstream_sha256"]:
        raise ValueError(f"pinned Git blob changed: {revision}:{path}")
    return raw


def crlf(raw):
    # Only a uniform LF-to-CRLF conversion can match the canonical blob.
    return raw.replace(b"\n", b"\r\n") if b"\r" not in raw else raw


def verify_destination(item, root):
    path = root / item["destination"]
    raw = path.read_bytes()
    if sha256(raw) != item["local_sha256"]:
        raise ValueError(f"pinned destination bytes changed: {path}")
    if item["kind"] == "copied":
        conversion = item.get("destination_representation")
        canonical = raw.replace(b"\r\n", b"\n") if conversion == "lf_to_crlf" else raw
        if (conversion is not None and (conversion != "lf_to_crlf" or "assets/" in item["destination"]
                                        or crlf(canonical) != raw)
                or sha256(canonical) != item["upstream_sha256"]):
            raise ValueError(f"copy differs from pinned Git blob: {path}")


def verify_upstream(item, repo, revision, reachable):
    path = item["upstream_path"]
    historical = item.get("reachable_reference")
    fallback = None
    if historical is not None:
        reference = historical["revision"]
        if not reachable(repo, reference):
            raise ValueError(f"fallback revision has no fetched origin ref: {reference}:{path}")
        fallback = verify_blob(repo, reference, path, historical)
    if revision_exists(repo, revision):
        raw = verify_blob(repo, revision, path, item)
        basis = "fetched" if reachable(repo, revision) else "local-only"
    elif fallback is not None:
        raw, basis = fallback, "historical-unavailable"
    else:
        raise ValueError(f"missing revision {revision}: {path}")

    receipt = item.get("historical_checkout")
    if receipt is not None and (basis == "historical-unavailable"
                                or receipt["representation"] != "lf_to_crlf"
                                or sha256(crlf(raw)) != receipt["sha256"]):
        raise ValueError(f"historical checkout digest differs: {path}")
    checkout = (repo / path).read_bytes()
    variants = [raw] if fallback is None else [raw, fallback]
    if item.get("destination", "") and item["destination"].startswith("src/prima_act/assets/"):
        allowed = variants
    else:
        allowed = variants + [crlf(variant) for variant in variants]
    if checkout not in allowed:
        raise ValueError(f"checkout differs from pinned Git bytes: {repo / path}")
    if key := item.get("upstream_json_key"):
        projection = json.dumps(json.loads(raw)[key], separators=(",", ":")) + "\n"
        if sha256(projection.encode("utf-8")) != item["local_sha256"]:
            raise ValueError(f"shipped projection differs from pinned JSON key {key!r}: {path}")
    return basis


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", action="store_true")
    args = parser.parse_args()
    pins = json.loads((ROOT / "sources.json").read_bytes())
    if pins["schema"] != 2:
        parser.exit(1, "unknown source manifest schema\n")
    root = source_root() if args.upstream else None
    destination_count = 0
    upstream_counts = dict.fromkeys(("fetched", "local-only", "historical-unavailable"), 0)
    refs = {}
    errors = []

    def reachable(repo, revision):
        key = (repo, revision)
        if key not in refs:
            refs[key] = remote_refs(repo, revision)
        return bool(refs[key])

    for item in pins["files"]:
        if item["destination"] is not None:
            try:
                verify_destination(item, ROOT)
                destination_count += 1
            except (OSError, ValueError) as exc:
                errors.append(str(exc))
        if root is not None:
            repository = pins["repositories"][item["repository"]]
            repo = (root / repository["directory"]).resolve()
            path = item["upstream_path"]
            revision = item.get("revision", repository["revision"])
            try:
                basis = verify_upstream(item, repo, revision, reachable)
                upstream_counts[basis] += 1
                if basis == "local-only":
                    print(f"Local-only Git blob verified: {revision}:{path}")
                elif basis == "historical-unavailable":
                    print(f"Historical Git blob unavailable: {revision}:{path}; verified reachable reference "
                          f"{item['reachable_reference']['revision']}")
            except subprocess.CalledProcessError as exc:
                errors.append(f"{item['repository']}/{path}: {exc.stderr.decode(errors='replace').strip()}")
            except (OSError, ValueError) as exc:
                errors.append(str(exc))
    print(f"Verified {destination_count} shipped files.")
    if root is not None:
        print(f"Upstream Git blobs: {upstream_counts['fetched']} reachable from fetched origin refs, "
              f"{upstream_counts['local-only']} local-only, "
              f"{upstream_counts['historical-unavailable']} unavailable historical pins with verified references.")
    if errors:
        parser.exit(1, "\n".join(errors) + "\n")


if __name__ == "__main__":
    main()
