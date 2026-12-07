"""Inspect the pinned external service prerequisites without starting containers or inference."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess

from prima_act.benchmarks.transfer import VERSIONRAG_REVISION


def probe(command, *, cwd, timeout=20):
    try:
        result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return False, "command unavailable or timed out"
    return result.returncode == 0, result.stdout.strip() if result.returncode == 0 else "command did not succeed"


def preflight(upstream, python):
    pin_ok, pin = probe(["git", "rev-parse", "HEAD"], cwd=upstream)
    clean_ok, changes = probe(["git", "status", "--porcelain=v1", "--untracked-files=no"], cwd=upstream)
    listed, extras = probe(["git", "ls-files", "--others", "--exclude-standard", "--", "src"], cwd=upstream)
    source = pin_ok and pin == VERSIONRAG_REVISION and clean_ok and not changes and listed and not extras
    check = ("import sys; from pathlib import Path; assert sys.version_info[:2] == (3, 12); "
             "sys.path.insert(0, sys.argv[1]); from versionrag import main; from fastapi.testclient import TestClient; "
             "assert {'/health', '/indexing/run', '/query'} <= main.app.openapi()['paths'].keys(); "
             "print(Path(main.__file__).resolve())")
    imported, module = probe([str(python.resolve()), "-IB", "-c", check, str(upstream / "src")],
                             cwd=upstream, timeout=45) if source else (False, "")
    imported = imported and Path(module).resolve() == upstream / "src/versionrag/main.py"
    docker = shutil.which("docker")
    engine, version = probe([docker, "version", "--format", "{{.Server.Version}}"], cwd=upstream) if docker else (False, "")
    compose, _ = probe([docker, "compose", "version"], cwd=upstream) if docker else (False, "")
    environment = {key: bool(os.environ.get(key)) for key in ("OPENAI_API_KEY", "NEO4J_USER", "NEO4J_PASSWORD")}
    return dict(schema=1, source_revision=pin if pin_ok else None, pinned_clean_source=source,
                isolated_import=imported, docker_engine=engine, docker_version=version if engine else None,
                compose=compose, credential_environment_presence=environment,
                provider_authorization="requires separately approved spending authority",
                prerequisites_ready=source and imported and engine and compose and all(environment.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    args = parser.parse_args()
    result = preflight(args.upstream.resolve(), args.python)
    print(json.dumps(result, indent=2))
    return 0 if result["prerequisites_ready"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
