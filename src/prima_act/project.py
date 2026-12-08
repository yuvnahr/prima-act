"""Resolve the source tree used for worker scripts and Git provenance."""
import os
from pathlib import Path

from .wire import digest, require


def project_root():
    package = Path(__file__).resolve().parent
    source = package.parent.parent if package.parent.name == "src" else None
    if source is not None and not (source / "pyproject.toml").is_file():
        source = None
    declared = os.environ.get("PRIMA_PROJECT_ROOT")
    root = Path(declared).resolve() if declared else source
    require(root is not None, "installed PRIMA-ACT requires PRIMA_PROJECT_ROOT for source-backed operations")
    require(source is None or root == source, "PRIMA_PROJECT_ROOT conflicts with the imported source checkout")
    require((root / "pyproject.toml").is_file() and (root / "tools/model_worker.py").is_file(),
            "PRIMA_PROJECT_ROOT must identify a PRIMA-ACT checkout or Git export with its worker script")
    if source is None:
        def inventory(folder):
            files = [*folder.rglob("*.py"), *(folder / "assets").glob("*.json")]
            return {path.relative_to(folder): digest(path.read_bytes()) for path in files if path.is_file()}

        require(inventory(package) == inventory(root / "src/prima_act"),
                "installed PRIMA-ACT code or assets differ from PRIMA_PROJECT_ROOT")
    return root
