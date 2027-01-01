"""Government schemes she may be eligible for (plan §6.7, Phase 7).

The schemes live in `schemes.yaml` (facts only there, hard rule 4). They use the same
`when` / `any_of` / `unless` conditions as the roadmap rules, so this code (not the LLM)
decides which schemes fit her profile (hard rule 5). The bank or agency always makes the
final decision: we only say "you may be eligible".
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field, field_validator

from app.profile import service as profile_service
from app.rules import engine
from app.rules.engine import Conditional, Text, check_docs, check_title, load_yaml_list

SCHEMES_PATH = Path(__file__).parent / "schemes.yaml"


class Scheme(Conditional):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    order: int
    title: Text
    summary: Text
    benefit: Text
    who_can_apply: Text
    docs_needed: list[str] = Field(default_factory=list)
    portal_url: str = Field(pattern=r"^https://")
    source_url: str = Field(pattern=r"^https://")
    source_title: str
    source_ids: list[str] = Field(default_factory=list)
    verified: bool
    checked_on: Optional[date] = None

    @field_validator("title")
    @classmethod
    def _short_titles(cls, v: Text) -> Text:
        return check_title(v)

    @field_validator("docs_needed")
    @classmethod
    def _known_docs(cls, v: list[str]) -> list[str]:
        return check_docs(v)


def load_schemes(path: Optional[Path] = None) -> list[Scheme]:
    """Read and check schemes.yaml. Raises engine.RulesError."""
    schemes = load_yaml_list(path or SCHEMES_PATH, Scheme, what="scheme")
    return sorted(schemes, key=lambda s: (s.order, s.id))


@lru_cache
def get_schemes() -> tuple[Scheme, ...]:
    return tuple(load_schemes())


def match(profile: dict, schemes: Optional[list[Scheme]] = None) -> list[Scheme]:
    """Schemes whose conditions fit her profile, in order. None while the profile is
    incomplete (we'd be guessing)."""
    if not profile_service.is_complete(profile):
        return []
    facts = engine.facts_for(profile)
    schemes = get_schemes() if schemes is None else schemes
    return [s for s in schemes if s.applies_to(facts)]
