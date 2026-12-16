"""Prepare an independent sample review or materialize an approved Drive rehearsal recipe."""
import argparse
from pathlib import Path
import time

from ..wire import digest, encode, read_json, require
from .input_steward import select
from .input_store import Store, pin, private, save, sha
from .prepare_inputs import release, utc
from .vm_checks import sample
from .vm_qualification import plan

ROLES = ("A", "B", "verifier")


def review(folder):
    pool, candidate = folder / "pool.json", folder / "candidate.json"
    provenance = read_json((folder / "provenance.json").read_bytes())
    require(sha(pool) == pin(provenance["pool"]) and sha(candidate) == pin(provenance["candidate"])
            and encode(select(read_json(pool.read_bytes()))) == candidate.read_bytes(), "sample or selection changed")
    sample(dict(sample=str(candidate), sample_sha256=provenance["candidate"]))
    return dict(schema=1, purpose="exposed-development-only", pool_sha256=sha(pool), sample_sha256=sha(candidate),
                provenance_sha256=digest(encode(provenance)), dataset=provenance["dataset"],
                version=provenance["revision"], license=provenance["license"])


def request(folder):
    return review(folder) | dict(reviewer=None, permission_reference=None, reviewed_utc=None,
                                 previously_exposed=None, authorized_for_both_runners=None)


def deployment():
    return dict(revision=release(), study=None, start_utc=None, skew_ms=None, limit_seconds=3600,
                expires=None, owner=None, budget_reference=None, shutdown_reference=None,
                exchange_prefix=None, folders={r: None for r in ROLES},
                homes={r: "D:/Prima/" + ("Verifier" if r == "verifier" else r) for r in ROLES},
                custody={s: "E:/Custody" for s in "AB"}, provider_stops={s: None for s in "AB"},
                minimum_free_bytes=None, storage_bytes=None)


def approved(folder, record, config, work, revision):
    expected = review(folder)
    require(all(record[k] == v for k, v in expected.items()) and record["previously_exposed"] is True
            and record["authorized_for_both_runners"] is True, "independent sample review required")
    for text in (record["reviewer"], record["permission_reference"], config["owner"],
                 config["budget_reference"], config["shutdown_reference"]):
        require(isinstance(text, str) and text.strip(), "missing reviewer, permission, budget or shutdown evidence")
    require(record["reviewer"].strip().casefold() != config["owner"].strip().casefold(),
            "independent sample reviewer required")
    now = time.time()
    require(utc(record["reviewed_utc"]) <= now and revision == config["revision"], "review time or release differs")
    session = {key: config[key] for key in ("study", "start_utc", "skew_ms", "limit_seconds")} | {"schema": 1}
    plan(session, "A")
    end = utc(session["start_utc"]) + session["limit_seconds"]
    require(session["limit_seconds"] in (3600, 7200) and now < utc(session["start_utc"])
            and utc(config["expires"]) >= end, "invalid rehearsal window")
    require(all(type(config[k]) is int and config[k] > 0 for k in ("minimum_free_bytes", "storage_bytes"))
            and config["minimum_free_bytes"] >= 4 << 20, "supply approved disk and archive limits")
    require(set(config["folders"]) == set(ROLES) and len(set(config["folders"].values())) == 3,
            "distinct release folders required")
    prefix = config["exchange_prefix"]
    require(isinstance(prefix, str) and "/" not in prefix, "use the provisioned bucket name prefix")
    returns = {s: f"gs://{prefix}-return-{s.lower()}" for s in "AB"}
    ready = {s: f"gs://{prefix}-ready-{s.lower()}" for s in "AB"}
    for location in (*returns.values(), *ready.values()):
        Store(location)
    roles = {}
    for role in ROLES:
        location = "drive://" + config["folders"][role]
        Store(location)
        settings = dict(session=session, minimum_free_bytes=config["minimum_free_bytes"],
                        storage_bytes=config["storage_bytes"])
        home = private(config["homes"][role])
        if role == "verifier":
            settings["returns"] = returns
        else:
            stop = config["provider_stops"][role]
            require(utc(stop) >= end, "provider cutoff does not cover the approved window")
            custody = private(config["custody"][role])
            require(not custody.is_relative_to(home) and not home.is_relative_to(custody), "separate custody required")
            settings.update(sample_sha256=expected["sample_sha256"], provider_stop_utc=stop, custody=str(custody),
                            publish=ready[role], peer=ready["B" if role == "A" else "A"], returns=returns[role])
        roles[role] = dict(home=str(home), store=location, settings=settings)
    source = dict(path=str(folder / "pool.json"), sha256=expected["pool_sha256"],
                  license=expected["license"], version=expected["version"])
    return dict(work=str(work), revision=revision, scope="qualification", sample=source,
                roles=roles, expires=config["expires"], review_sha256=digest(encode(record)),
                deployment_sha256=digest(encode(config)))


def retained(path, expected):
    raw = private(path).read_bytes()
    require(digest(raw) == pin(expected), "record differs from independent digest")
    return read_json(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sample", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("--review", nargs=2, metavar=("FILE", "SHA256"))
    parser.add_argument("--deployment", nargs=2, metavar=("FILE", "SHA256"))
    args = parser.parse_args()
    folder, work = private(args.sample), private(args.work)
    if not args.review and not args.deployment:
        save(work / "review-request.json", request(folder))
        save(work / "deployment-request.json", deployment())
        print("Pending independent review and owner approval. No role references issued.")
        return
    require(args.review and args.deployment, "need both independently pinned records")
    result = approved(folder, retained(*args.review), retained(*args.deployment), work, release())
    save(work / "approved.json", result)
    print("Recipe assembled. Review the inventory before publishing.")


if __name__ == "__main__":
    main()
