"""The list of official sources (knowledge/sources.yaml), checked when it is loaded."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

SOURCES_PATH = Path(__file__).resolve().parents[2] / "knowledge" / "sources.yaml"

# Official sites that aren't on a .gov.in / .nic.in domain.
OFFICIAL_SITES = {"mudra.org.in", "standupmitra.in", "ondc.org"}


class SourcesError(ValueError):
    """sources.yaml is invalid."""


def is_official(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    if host.endswith((".gov.in", ".nic.in")):
        return True
    return any(host == site or host.endswith("." + site) for site in OFFICIAL_SITES)


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    title: str = Field(min_length=3)
    url: str
    type: Literal["pdf", "html"]
    language: Literal["en", "hi", "kn"] = "en"
    kind: Literal["document", "watch_page"] = "document"
    # How often the freshness watcher checks it (python -m app.freshness.watch, Phase 5b).
    check: Literal["daily", "weekly"] = "weekly"
    note: Optional[str] = None

    @field_validator("url")
    @classmethod
    def _official_https(cls, v: str) -> str:
        if not v.startswith("https://"):
            raise ValueError("url must start with https://")
        if not is_official(v):
            raise ValueError(f"not an official site: {v} (allowed: .gov.in, .nic.in, "
                             f"{', '.join(sorted(OFFICIAL_SITES))})")
        return v


def load_sources(path: Optional[Path] = None) -> list[Source]:
    path = path or SOURCES_PATH
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise SourcesError(f"{path}: can't read sources: {e}") from e
    if not isinstance(raw, list):
        raise SourcesError(f"{path}: expected a list of sources")
    out: list[Source] = []
    for i, item in enumerate(raw):
        sid = item.get("id", f"#{i + 1}") if isinstance(item, dict) else f"#{i + 1}"
        try:
            out.append(Source.model_validate(item))
        except ValidationError as e:
            problems = "; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}"
                                 for err in e.errors())
            raise SourcesError(f"{path}: source '{sid}' is invalid: {problems}") from None
    ids = [s.id for s in out]
    if dupes := sorted({x for x in ids if ids.count(x) > 1}):
        raise SourcesError(f"{path}: duplicate source ids: {dupes}")
    return out


@lru_cache
def get_sources() -> tuple[Source, ...]:
    return tuple(load_sources())
