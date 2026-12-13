"""Typed configuration loaders for vault.yaml and topics.yaml.

All runtime data paths (SQLite DB, PDF cache, embeddings index) resolve into the
user's configured vault `.data` directory or explicit external paths — never inside
the codebase directory.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal, Optional

import yaml
from pydantic import BaseModel, Field


def project_root() -> Path:
    """Resolve the `research-radar/` codebase root directory."""
    return Path(__file__).resolve().parents[2]


class StorageConfig(BaseModel):
    """Runtime data paths — strictly decoupled from the codebase."""

    data_dir: str = ".data/research-radar"
    db_path: Optional[str] = None
    pdf_cache_dir: Optional[str] = None
    index_path: Optional[str] = None


class VaultFolders(BaseModel):
    radar: str = "Research/Radar"
    skim: str = "Research/Skim"
    library: str = "Research/Library"
    pdfs: str = "Research/PDFs"
    archive: str = "Research/Archive"


class FrontmatterStatuses(BaseModel):
    skim: str = "skim"
    deep: str = "deep"
    build: str = "build"
    dropped: str = "dropped"


class FrontmatterConfig(BaseModel):
    status_field: str = "research_status"
    statuses: FrontmatterStatuses = Field(default_factory=FrontmatterStatuses)
    stage_field: str = "research_stage"
    paper_id_field: str = "paper_id"
    topics_field: str = "topics"


class RetentionConfig(BaseModel):
    radar_expire_days: int = 7
    skim_stale_days: int = 28


class VaultConfig(BaseModel):
    vault_path: Path
    storage: StorageConfig = Field(default_factory=StorageConfig)
    folders: VaultFolders = Field(default_factory=VaultFolders)
    interest_source_folders: list[str] = Field(default_factory=list)
    frontmatter: FrontmatterConfig = Field(default_factory=FrontmatterConfig)
    retention: RetentionConfig = Field(default_factory=RetentionConfig)

    def _resolve_path(self, raw: str) -> Path:
        p = Path(raw).expanduser()
        return p if p.is_absolute() else (self.vault_path.expanduser() / p)

    def resolve_folder(self, key: Literal["radar", "skim", "library", "pdfs", "archive"]) -> Path:
        return self.vault_path.expanduser() / getattr(self.folders, key)

    def resolve_data_dir(self) -> Path:
        """Hidden runtime data directory inside the Obsidian vault (or custom absolute path)."""
        return self._resolve_path(self.storage.data_dir)

    def resolve_db_path(self) -> Path:
        if self.storage.db_path:
            return self._resolve_path(self.storage.db_path)
        return self.resolve_data_dir() / "radar.db"

    def resolve_pdf_cache_dir(self) -> Path:
        if self.storage.pdf_cache_dir:
            return self._resolve_path(self.storage.pdf_cache_dir)
        return self.resolve_folder("pdfs")

    def resolve_index_path(self) -> Path:
        """Embeddings/recommender index path — stored separately if `storage.index_path` is set."""
        if self.storage.index_path:
            return self._resolve_path(self.storage.index_path)
        return self.resolve_data_dir() / "index.db"


class RadarSettings(BaseModel):
    max_daily_picks: int = 5
    lookback_days: int = 7
    curator_provider: Literal["agy", "gemini", "none"] = "agy"
    gemini_model: str = "gemini-2.5-flash"


class RecommenderSettings(BaseModel):
    embedding_provider: Literal["local", "gemini"] = "local"
    gemini_embedding_model: str = "text-embedding-004"
    recency_half_life_days: float = 21.0
    drop_penalty_weight: float = 0.35


class TopicConfig(BaseModel):
    name: str
    enabled: bool = True
    queries: list[str] = Field(default_factory=list)
    arxiv_categories: list[str] = Field(default_factory=list)
    preferred_venues: list[str] = Field(default_factory=list)


class TopicsFileConfig(BaseModel):
    radar: RadarSettings = Field(default_factory=RadarSettings)
    recommender: RecommenderSettings = Field(default_factory=RecommenderSettings)
    global_exclude: list[str] = Field(default_factory=list)
    cross_disciplinary_interests: list[str] = Field(default_factory=list)
    topics: dict[str, TopicConfig] = Field(default_factory=dict)


def default_vault_config_path() -> Path:
    env_override = os.environ.get("RESEARCH_RADAR_VAULT_CONFIG")
    if env_override:
        return Path(env_override).expanduser()
    return project_root() / "config" / "vault.yaml"


def default_topics_config_path() -> Path:
    env_override = os.environ.get("RESEARCH_RADAR_TOPICS_CONFIG")
    if env_override:
        return Path(env_override).expanduser()
    return project_root() / "config" / "topics.yaml"


def load_vault_config(path: Path | None = None) -> VaultConfig:
    cfg_path = path or default_vault_config_path()
    if not cfg_path.exists():
        raise FileNotFoundError(
            f"Vault config not found at {cfg_path}. "
            "Run `radar init --vault /path/to/vault` or copy `config/vault.example.yaml` to `config/vault.yaml`."
        )
    data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    return VaultConfig.model_validate(data)


def try_load_vault_config(path: Path | None = None) -> VaultConfig | None:
    """Return VaultConfig if configured, else None (never writes inside codebase)."""
    try:
        return load_vault_config(path)
    except FileNotFoundError:
        return None


def load_topics_config(path: Path | None = None) -> TopicsFileConfig:
    cfg_path = path or default_topics_config_path()
    if not cfg_path.exists():
        raise FileNotFoundError(f"Topics config not found at {cfg_path}.")
    data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    return TopicsFileConfig.model_validate(data)


def save_topics_config(config: TopicsFileConfig, path: Path | None = None) -> None:
    cfg_path = path or default_topics_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    dumped = yaml.safe_dump(
        config.model_dump(mode="json"),
        sort_keys=False,
        allow_unicode=True,
        width=100,
    )
    cfg_path.write_text(dumped, encoding="utf-8")
