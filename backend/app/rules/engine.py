"""The rules engine (plan §6.7): which steps apply to her business.

The rules live in `requirements.yaml` (the ONLY place for legal facts, hard rule 4). This
module decides which rules apply to a profile; the LLM only explains them (hard rule 5).

A rule applies when:
  - every condition in `when` matches, and
  - if `any_of` is given, at least one of its blocks fully matches, and
  - no condition in `unless` matches.
A condition is `field: {operator: value, ...}`; several operators on one field must all
match. A missing profile field never matches (so it never triggers `unless` either).

The YAML is checked when it is loaded (at startup): unknown operators, unknown profile
fields, wrong operand types, duplicate ids and bad `depends_on` ids all raise RulesError.
"""

from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Optional, TypeVar

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.i18n.strings import STRINGS
from app.profile import service as profile_service

RULES_PATH = Path(__file__).parent / "requirements.yaml"

STAGES = ("establish", "comply", "sell", "grow")
Stage = Literal["establish", "comply", "sell", "grow"]

TITLE_MAX = 24  # WhatsApp list row titles


class RulesError(ValueError):
    """The rules YAML is invalid."""


# ---------------------------------------------------------------- operators

def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _op_in(value: Any, options: list) -> bool:
    # For list fields (sells_where, goals, ...): true if ANY item is one of the options.
    if isinstance(value, list):
        return any(item in options for item in value)
    return value in options


def _op_contains(value: Any, item: Any) -> bool:
    return isinstance(value, (list, str)) and item in value


def _compare(check):
    return lambda value, limit: _is_number(value) and check(value, limit)


OPERATORS = {
    "eq": lambda value, x: value == x,
    "in": _op_in,
    "lt": _compare(lambda v, x: v < x),
    "lte": _compare(lambda v, x: v <= x),
    "gt": _compare(lambda v, x: v > x),
    "gte": _compare(lambda v, x: v >= x),
    "contains": _op_contains,
    "is_true": lambda value, x: (value is True) == x,
    "is_false": lambda value, x: (value is False) == x,
}

# What each operator's operand must look like (checked at load time).
_OPERAND_OK = {
    "in": lambda x: isinstance(x, list) and len(x) > 0,
    "lt": _is_number, "lte": _is_number, "gt": _is_number, "gte": _is_number,
    "is_true": lambda x: isinstance(x, bool), "is_false": lambda x: isinstance(x, bool),
    "eq": lambda x: x is not None, "contains": lambda x: x is not None,
}

# Profile fields a rule may test, plus the derived ones.
KNOWN_FIELDS = set(profile_service.ALL_FIELDS) | set(profile_service.derived(
    {"monthly_sales_rs": 0}))

Conditions = dict[str, dict[str, Any]]


def _check_conditions(conds: Conditions) -> Conditions:
    for field, ops in conds.items():
        if field not in KNOWN_FIELDS:
            raise ValueError(f"unknown profile field '{field}'")
        if not isinstance(ops, dict) or not ops:
            raise ValueError(f"'{field}' needs operators, like {{eq: value}}")
        for op, operand in ops.items():
            if op not in OPERATORS:
                raise ValueError(f"unknown operator '{op}' on '{field}' "
                                 f"(allowed: {', '.join(OPERATORS)})")
            if not _OPERAND_OK[op](operand):
                raise ValueError(f"bad value for '{field}: {op}': {operand!r}")
    return conds


def _matches(conds: Conditions, facts: dict) -> bool:
    """All conditions match. A missing field never matches."""
    for field, ops in conds.items():
        value = facts.get(field)
        if value is None:
            return False
        if not all(OPERATORS[op](value, operand) for op, operand in ops.items()):
            return False
    return True


# ---------------------------------------------------------------- the rule model

class Text(BaseModel):
    model_config = ConfigDict(extra="forbid")
    en: str = Field(min_length=1)
    hi: str = Field(min_length=1)
    kn: str = Field(min_length=1)

    def get(self, language: Optional[str]) -> str:
        return getattr(self, language or "en", None) or self.en


class LabelFormat(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    pattern: str   # a regular expression the whole value must match
    hint: str      # what to tell her, e.g. "14 digits"


class LabelSymbol(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    shape: Literal["circle", "triangle"]


class LabelSpec(BaseModel):
    """What a product label must show (used by app/content/label.py, Phase 6).

    `required` maps "all" or a profile category to field names of content.label.LabelData.
    """
    model_config = ConfigDict(extra="forbid", frozen=True)
    required: dict[str, list[str]]
    formats: dict[str, LabelFormat] = Field(default_factory=dict)
    symbols: dict[str, LabelSymbol] = Field(default_factory=dict)  # veg / nonveg mark

    @field_validator("formats")
    @classmethod
    def _valid_patterns(cls, v: dict[str, LabelFormat]) -> dict[str, LabelFormat]:
        for name, fmt in v.items():
            try:
                re.compile(fmt.pattern)
            except re.error as e:
                raise ValueError(f"bad pattern for {name}: {e}") from None
        return v


class Conditional(BaseModel):
    """`when` / `any_of` / `unless` conditions on her profile. Shared by the roadmap rules
    and the schemes (schemes.py)."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    when: Conditions = Field(default_factory=dict)
    any_of: list[Conditions] = Field(default_factory=list)
    unless: Conditions = Field(default_factory=dict)

    @field_validator("when", "unless")
    @classmethod
    def _valid_conditions(cls, v: Conditions) -> Conditions:
        return _check_conditions(v)

    @field_validator("any_of")
    @classmethod
    def _valid_any_of(cls, v: list[Conditions]) -> list[Conditions]:
        for block in v:
            if not block:
                raise ValueError("any_of blocks can't be empty")
            _check_conditions(block)
        return v

    def applies_to(self, facts: dict) -> bool:
        if not _matches(self.when, facts):
            return False
        if self.any_of and not any(_matches(block, facts) for block in self.any_of):
            return False
        return not any(_matches({f: ops}, facts) for f, ops in self.unless.items())


def check_docs(v: list[str]) -> list[str]:
    if unknown := [d for d in v if f"doc_{d}" not in STRINGS]:
        raise ValueError(f"no label in i18n/strings.py for docs {unknown} "
                         "(add doc_<key>)")
    return v


def check_title(v: Text) -> Text:
    for lang in ("en", "hi", "kn"):
        if len(v.get(lang)) > TITLE_MAX:
            raise ValueError(f"{lang} title longer than {TITLE_MAX} characters: "
                             f"{v.get(lang)!r}")
    return v


class Rule(Conditional):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    stage: Stage
    order: int
    type: Literal["legal", "advice"] = "legal"
    title: Text
    summary: Text
    docs_needed: list[str] = Field(default_factory=list)
    portal_url: Optional[str] = None
    source_url: Optional[str] = None
    source_title: Optional[str] = None
    source_ids: list[str] = Field(default_factory=list)
    verified: bool
    checked_on: Optional[date] = None  # when a human last checked it against the source
    depends_on: list[str] = Field(default_factory=list)
    due_in_days: Optional[int] = Field(None, ge=1)
    label: Optional[LabelSpec] = None  # only on the label step (create_label)

    @field_validator("title")
    @classmethod
    def _short_titles(cls, v: Text) -> Text:
        return check_title(v)

    @field_validator("docs_needed")
    @classmethod
    def _known_docs(cls, v: list[str]) -> list[str]:
        return check_docs(v)

    @property
    def sort_key(self) -> tuple[int, int, str]:
        return (STAGES.index(self.stage), self.order, self.id)


# ---------------------------------------------------------------- loading

M = TypeVar("M", bound=BaseModel)


def load_yaml_list(path: Path, model: type[M], what: str = "rule",
                   key: str = "id") -> list[M]:
    """Read a YAML list and validate each item with `model`. Raises RulesError with the
    file, the item id and every problem. Duplicate `key`s are an error too."""
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise RulesError(f"{path}: can't read {what}s: {e}") from e
    if not isinstance(raw, list):
        raise RulesError(f"{path}: expected a list of {what}s")
    items: list[M] = []
    for i, item in enumerate(raw):
        item_id = item.get(key, f"#{i + 1}") if isinstance(item, dict) else f"#{i + 1}"
        try:
            items.append(model.model_validate(item))
        except ValidationError as e:
            problems = "; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}"
                                 for err in e.errors())
            raise RulesError(f"{path}: {what} '{item_id}' is invalid: {problems}") from None
    ids = [getattr(x, key) for x in items]
    if dupes := sorted({x for x in ids if ids.count(x) > 1}):
        raise RulesError(f"{path}: duplicate {what} ids: {dupes}")
    return items


def load_rules(path: Optional[Path] = None) -> list[Rule]:
    """Read and check the YAML (default: requirements.yaml). Raises RulesError."""
    path = path or RULES_PATH
    rules = load_yaml_list(path, Rule)
    ids = [r.id for r in rules]
    for r in rules:
        if r.type == "legal" and not r.source_url:
            raise RulesError(f"{path}: legal rule '{r.id}' needs a source_url")
        if missing := [d for d in r.depends_on if d not in ids]:
            raise RulesError(f"{path}: rule '{r.id}' depends on unknown rules {missing}")
    return sorted(rules, key=lambda r: r.sort_key)


@lru_cache
def get_rules() -> tuple[Rule, ...]:
    """The rules from requirements.yaml, loaded once."""
    return tuple(load_rules())


def get_rule(rule_id: str) -> Optional[Rule]:
    return next((r for r in get_rules() if r.id == rule_id), None)


def facts_for(profile: dict) -> dict:
    """The profile plus derived values (yearly_turnover_rs)."""
    return {**profile, **profile_service.derived(profile)}


def evaluate(profile: dict, rules: Optional[list[Rule]] = None) -> list[Rule]:
    """Rules that apply to this profile, sorted by stage then order.

    An incomplete profile gets no roadmap: we'd be guessing about the missing answers.
    """
    if not profile_service.is_complete(profile):
        return []
    facts = facts_for(profile)
    rules = get_rules() if rules is None else rules
    return sorted((r for r in rules if r.applies_to(facts)), key=lambda r: r.sort_key)
