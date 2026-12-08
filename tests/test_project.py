from pathlib import Path
import shutil

import pytest

from prima_act import project


def test_project_root_matches_import_outside_checkout(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("PRIMA_PROJECT_ROOT", str(root))
    monkeypatch.chdir(tmp_path)
    assert project.project_root() == root


def test_project_root_rejects_conflicts_and_installed_code_drift(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    isolated = tmp_path / "site-packages" / "prima_act"
    shutil.copytree(root / "src/prima_act", isolated, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(project, "__file__", str(isolated / "project.py"))
    monkeypatch.delenv("PRIMA_PROJECT_ROOT", raising=False)
    with pytest.raises(ValueError, match="requires PRIMA_PROJECT_ROOT"):
        project.project_root()
    monkeypatch.setenv("PRIMA_PROJECT_ROOT", str(root))
    assert project.project_root() == root
    (isolated / "project.py").write_text("# changed wheel code\n", encoding="utf-8")
    with pytest.raises(ValueError, match="code or assets differ"):
        project.project_root()
    monkeypatch.setattr(project, "__file__", str(root / "src/prima_act/project.py"))
    monkeypatch.setenv("PRIMA_PROJECT_ROOT", str(tmp_path))
    with pytest.raises(ValueError, match="conflicts with the imported source checkout"):
        project.project_root()
