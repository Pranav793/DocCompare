"""Configuration loaded from doccompare.yaml, .env, and environment variables.

Priority (highest wins): CLI flags > env vars > doccompare.yaml > defaults.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

_SEARCH_NAMES = ("doccompare.yaml", "doccompare.yml")


# ─── Sub-models ─────────────────────────────────────────────────────

class GitConfig(BaseModel):
    old_ref: str = "main"
    new_ref: str = "HEAD"


class LLMConfig(BaseModel):
    model: str = "gpt-4o-mini"
    temperature: float = 0.2
    max_concurrency: int = 5
    timeout: int = 180
    batch_size: int = 8
    max_doc_symbols: int = 40
    enabled: bool = True


class OutputConfig(BaseModel):
    directory: str = "doccompare_output"
    formats: list[str] = Field(default_factory=lambda: ["markdown", "html", "terminal"])


# ─── Top-level project config (from YAML) ──────────────────────────

class DocRepoConfig(BaseModel):
    url: str = ""
    branch: str = ""


class ProjectConfig(BaseModel):
    """Everything that can be set in doccompare.yaml."""

    repo: str = "."
    source_paths: list[str] = Field(default_factory=list)
    doc_paths: list[str] = Field(default_factory=list)
    doc_repo: DocRepoConfig = Field(default_factory=DocRepoConfig)
    git: GitConfig = Field(default_factory=GitConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    output: OutputConfig = Field(default_factory=OutputConfig)

    # Resolved at load time — not from YAML
    config_dir: str = Field(default=".", exclude=True)


# ─── Env-var settings (override YAML) ──────────────────────────────

class EnvSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DOCCOMPARE_", env_file=".env", extra="ignore")

    model: str | None = None
    max_concurrency: int | None = None
    temperature: float | None = None


# ─── Loader ─────────────────────────────────────────────────────────

def _find_config_file(start: Path | None = None) -> Path | None:
    """Walk up from *start* looking for doccompare.yaml."""
    start = (start or Path.cwd()).resolve()
    for directory in [start, *start.parents]:
        for name in _SEARCH_NAMES:
            candidate = directory / name
            if candidate.is_file():
                return candidate
    return None


def load_config(config_path: str | Path | None = None) -> ProjectConfig:
    """Load project configuration from YAML + env vars.

    If *config_path* is None, searches upward from cwd for doccompare.yaml.
    """
    if config_path is not None:
        yaml_path = Path(config_path).resolve()
    else:
        yaml_path = _find_config_file()

    raw: dict[str, Any] = {}
    config_dir = Path.cwd()

    if yaml_path and yaml_path.is_file():
        logger.info("Loading config from %s", yaml_path)
        with open(yaml_path) as f:
            raw = yaml.safe_load(f) or {}
        config_dir = yaml_path.parent
    else:
        logger.debug("No doccompare.yaml found, using defaults")

    cfg = ProjectConfig(**raw, config_dir=str(config_dir))

    # Apply env-var overrides
    env = EnvSettings()
    if env.model is not None:
        cfg.llm.model = env.model
    if env.max_concurrency is not None:
        cfg.llm.max_concurrency = env.max_concurrency
    if env.temperature is not None:
        cfg.llm.temperature = env.temperature

    return cfg


# Singleton — importable from anywhere
_config: ProjectConfig | None = None


def get_config() -> ProjectConfig:
    global _config
    if _config is None:
        _config = load_config()
    return _config


def set_config(cfg: ProjectConfig) -> None:
    global _config
    _config = cfg


# Convenience accessors for the LLM settings (used by analyzers)
class Settings:
    """Thin wrapper so existing code using `settings.model` keeps working."""

    @property
    def model(self) -> str:
        return get_config().llm.model

    @property
    def max_concurrency(self) -> int:
        return get_config().llm.max_concurrency

    @property
    def temperature(self) -> float:
        return get_config().llm.temperature

    @property
    def timeout(self) -> int:
        return get_config().llm.timeout

    @property
    def batch_size(self) -> int:
        return get_config().llm.batch_size

    @property
    def max_doc_symbols(self) -> int:
        return get_config().llm.max_doc_symbols


settings = Settings()
