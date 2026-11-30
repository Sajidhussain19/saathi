import os
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    """Offline, isolated settings: no Gemini, no Odoo, a temp copy of the corpus."""
    corpus = tmp_path / "corpus"
    shutil.copytree(ROOT / "data/corpus", corpus)
    monkeypatch.chdir(ROOT)
    for k in ("GCP_PROJECT", "ODOO_URL", "ODOO_API_KEY"):
        monkeypatch.setenv(k, "")
    monkeypatch.setenv("CORPUS_DIR", str(corpus))
    monkeypatch.setenv("INDEX_PATH", str(tmp_path / "none.npz"))
    from app.core import config
    from app.integrations import cmms
    config.get_settings.cache_clear()
    cmms._cmms = None
    yield corpus
    config.get_settings.cache_clear()
    cmms._cmms = None
