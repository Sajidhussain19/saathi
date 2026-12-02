"""Central configuration. Every setting comes from environment variables (or .env).

Secrets (ODOO_API_KEY) must come from Secret Manager in production, never the repo.
"""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- Google Cloud / Gemini -------------------------------------------
    gcp_project: str = ""
    gcp_location: str = "us-central1"          # Live API region recommended for India
    live_model: str = "gemini-3.8-live"         # native audio-to-audio
    grounding_model: str = "gemini-3.5-flash-lite"   # compose + verify cited answers
    grounding_location: str = "global"          # Flash text models are served from `global`
    embedding_model: str = "gemini-embedding-001"
    voice_name: str = "Sulafat"
    default_language: str = "hi-IN"             # hi-IN, te-IN, ta-IN, en-IN

    # --- Retrieval ---------------------------------------------------------
    corpus_dir: str = "data/corpus"
    index_path: str = "data/index.npz"          # built by scripts/build_index.py
    top_k: int = 5
    grounding_timeout_s: float = 3.0
    embed_timeout_s: float = 2.0                # query embedding; on timeout search is BM25-only

    # --- Odoo (real CMMS + inventory) -------------------------------------
    odoo_url: str = ""                          # e.g. https://odoo.example.com
    odoo_db: str = "saathi"
    odoo_user: str = "admin"
    odoo_api_key: str = ""                      # Secret Manager in prod
    odoo_timeout_s: float = 6.0
    odoo_health_timeout_s: float = 2.0         # header pill: real reachability check
    odoo_health_cache_s: float = 10.0

    # --- Safety / limits ---------------------------------------------------
    confirm_ttl_s: int = 120                    # spoken "yes" must come within this window
    max_sessions_per_ip: int = 3
    max_session_minutes: int = 15
    allow_demo_cmms: bool = True                # only used if Odoo is not configured

    # --- Cost estimates (USD per 1M tokens; labelled as estimates in the UI) -
    price_audio_in: float = 0.75
    price_audio_out: float = 4.50
    price_text_in: float = 0.75
    price_text_out: float = 4.50
    usd_to_inr: float = 84.0

    @property
    def odoo_enabled(self) -> bool:
        return bool(self.odoo_url and self.odoo_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
