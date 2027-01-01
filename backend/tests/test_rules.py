"""Phase 4: the rules engine (requirements.yaml → which steps apply to a profile)."""

from pathlib import Path

import pytest
import yaml

from app.rules import engine

# A complete profile for a small home business; each case changes a few fields.
BASE = {
    "product": "mango pickle", "category": "food", "state": "Karnataka",
    "district": "Dharwad", "area_type": "rural", "sells_where": ["neighbourhood"],
    "monthly_sales_rs": 15000, "goals": [], "sells_outside_state": False,
    "has_aadhaar": True, "has_pan": True, "has_bank_account": True,
}

CASES = {
    "small pickle seller": (
        {},
        ["udyam", "fssai_basic", "food_label_rules", "legal_metrology_label",
         "product_photos", "create_label", "bookkeeping_basics"],
    ),
    "food seller above the basic-registration turnover, wants a loan": (
        {"monthly_sales_rs": 150000, "sells_where": ["shops"], "goals": ["get_loan"]},
        ["udyam", "fssai_state", "food_label_rules", "legal_metrology_label",
         "product_photos", "create_label", "bookkeeping_basics", "scheme_finance"],
    ),
    "soap maker on WhatsApp": (
        {"product": "herbal soap", "category": "cosmetics_soap", "monthly_sales_rs": 8000,
         "sells_where": ["neighbourhood", "instagram_whatsapp"]},
        ["udyam", "legal_metrology_label", "cosmetics_note", "product_photos",
         "create_label", "marketplace_listing", "bookkeeping_basics"],
    ),
    "handicraft seller going online and inter-state, no PAN": (
        {"product": "bamboo baskets", "category": "handicraft", "monthly_sales_rs": 30000,
         "sells_where": ["instagram_whatsapp"], "goals": ["sell_online"],
         "sells_outside_state": True, "has_pan": False},
        ["pan", "udyam", "legal_metrology_label", "gst_check", "product_photos",
         "create_label", "seller_account", "marketplace_listing", "bookkeeping_basics"],
    ),
    "tailor who already has Udyam, no Aadhaar or bank account": (
        {"product": "blouses", "category": "textile", "existing_registrations": ["udyam"],
         "has_aadhaar": False, "has_bank_account": False},
        ["aadhaar", "bank_account", "product_photos", "bookkeeping_basics"],
    ),
    "food seller who already has FSSAI and sells on Amazon": (
        {"existing_registrations": ["fssai"], "sells_where": ["marketplace"]},
        ["udyam", "food_label_rules", "legal_metrology_label", "gst_check",
         "product_photos", "create_label", "marketplace_listing", "bookkeeping_basics"],
    ),
    "big food business: central licence and GST by turnover": (
        {"monthly_sales_rs": 20_000_000, "goals": ["grow_production"]},
        ["udyam", "fssai_central", "food_label_rules", "legal_metrology_label",
         "gst_check", "product_photos", "create_label", "bookkeeping_basics",
         "scheme_finance"],
    ),
    "incomplete profile gets no roadmap": (
        {"monthly_sales_rs": None, "goals": None},
        [],
    ),
}


@pytest.mark.parametrize("changes,expected", list(CASES.values()), ids=list(CASES))
def test_profiles_get_the_expected_steps(changes, expected):
    profile = {k: v for k, v in {**BASE, **changes}.items() if v is not None}
    assert [r.id for r in engine.evaluate(profile)] == expected


def test_turnover_boundary_uses_yearly_sales():
    # The FSSAI turnover limits are in the YAML; read them from there, not from here.
    basic = engine.get_rule("fssai_basic")
    limit = basic.when["yearly_turnover_rs"]["lte"]
    at_limit = {**BASE, "monthly_sales_rs": limit // 12}
    above = {**BASE, "monthly_sales_rs": limit // 12 + 1}
    assert "fssai_basic" in [r.id for r in engine.evaluate(at_limit)]
    assert "fssai_state" in [r.id for r in engine.evaluate(above)]


def test_results_sorted_by_stage_then_order():
    profile = {**BASE, **CASES["handicraft seller going online and inter-state, no PAN"][0]}
    keys = [(engine.STAGES.index(r.stage), r.order) for r in engine.evaluate(profile)]
    assert keys == sorted(keys)


# ---------------------------------------------------------------- operators

def rule(**overrides) -> dict:
    r = {"id": "test_rule", "stage": "establish", "order": 1, "type": "advice",
         "title": {"en": "T", "hi": "T", "kn": "T"},
         "summary": {"en": "S", "hi": "S", "kn": "S"}, "verified": False}
    r.update(overrides)
    return r


def applies(conds: dict, facts: dict, key="when") -> bool:
    return engine.Rule.model_validate(rule(**{key: conds})).applies_to(facts)


@pytest.mark.parametrize("conds,facts,expected", [
    ({"category": {"eq": "food"}}, {"category": "food"}, True),
    ({"category": {"eq": "food"}}, {"category": "other"}, False),
    ({"category": {"in": ["food", "other"]}}, {"category": "other"}, True),
    ({"sells_where": {"in": ["shops", "marketplace"]}}, {"sells_where": ["neighbourhood"]}, False),
    ({"sells_where": {"in": ["shops", "marketplace"]}}, {"sells_where": ["x", "shops"]}, True),
    ({"monthly_sales_rs": {"lt": 10}}, {"monthly_sales_rs": 9}, True),
    ({"monthly_sales_rs": {"lt": 10}}, {"monthly_sales_rs": 10}, False),
    ({"monthly_sales_rs": {"lte": 10}}, {"monthly_sales_rs": 10}, True),
    ({"monthly_sales_rs": {"gt": 10}}, {"monthly_sales_rs": 10}, False),
    ({"monthly_sales_rs": {"gte": 10}}, {"monthly_sales_rs": 10}, True),
    ({"monthly_sales_rs": {"gt": 5, "lte": 10}}, {"monthly_sales_rs": 11}, False),
    ({"goals": {"contains": "sell_online"}}, {"goals": ["sell_online"]}, True),
    ({"goals": {"contains": "sell_online"}}, {"goals": []}, False),
    ({"has_pan": {"is_true": True}}, {"has_pan": True}, True),
    ({"has_pan": {"is_false": True}}, {"has_pan": False}, True),
    ({"has_pan": {"is_false": True}}, {"has_pan": True}, False),
    ({"monthly_sales_rs": {"lt": 10}}, {"monthly_sales_rs": True}, False),  # bool isn't a number
])
def test_operators(conds, facts, expected):
    assert applies(conds, facts) is expected


@pytest.mark.parametrize("conds", [
    {"has_pan": {"is_false": True}},
    {"has_pan": {"is_true": False}},
    {"monthly_sales_rs": {"lt": 10}},
    {"category": {"eq": "food"}},
])
def test_missing_field_never_matches(conds):
    assert applies(conds, {}) is False
    # ...so it doesn't trigger `unless` either.
    assert applies(conds, {}, key="unless") is True


def test_any_of_needs_one_block():
    r = engine.Rule.model_validate(rule(any_of=[{"category": {"eq": "food"}},
                                                {"goals": {"contains": "sell_online"}}]))
    assert r.applies_to({"category": "food", "goals": []})
    assert r.applies_to({"category": "other", "goals": ["sell_online"]})
    assert not r.applies_to({"category": "other", "goals": []})


# ---------------------------------------------------------------- loading / validation

def write_rules(tmp_path: Path, rules: list[dict]) -> Path:
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(rules, allow_unicode=True))
    return path


@pytest.mark.parametrize("bad,message", [
    (rule(when={"category": {"equals": "food"}}), "unknown operator 'equals'"),
    (rule(unless={"categroy": {"eq": "food"}}), "unknown profile field 'categroy'"),
    (rule(when={"monthly_sales_rs": {"lt": "lots"}}), "bad value"),
    (rule(when={"category": {"in": "food"}}), "bad value"),
    (rule(any_of=[{"goals": {"has": "x"}}]), "unknown operator 'has'"),
    (rule(stage="launch"), "stage"),
    (rule(title={"en": "A title that is far too long for WhatsApp", "hi": "T", "kn": "T"}),
     "longer than 24"),
    (rule(docs_needed=["passport"]), "doc_<key>"),
    (rule(type="legal"), "needs a source_url"),
    ({k: v for k, v in rule().items() if k != "verified"}, "verified"),
    (rule(depends_on=["nope"]), "unknown rules ['nope']"),
])
def test_bad_yaml_fails_with_clear_error(tmp_path, bad, message):
    with pytest.raises(engine.RulesError, match=r"rule|depends") as e:
        engine.load_rules(write_rules(tmp_path, [bad]))
    assert message in str(e.value)


def test_duplicate_ids_fail(tmp_path):
    with pytest.raises(engine.RulesError, match="duplicate rule ids: \\['test_rule'\\]"):
        engine.load_rules(write_rules(tmp_path, [rule(), rule()]))


def test_unknown_operator_stops_app_startup(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    path = write_rules(tmp_path, [rule(when={"category": {"like": "food"}})])
    monkeypatch.setattr(engine, "RULES_PATH", path)
    engine.get_rules.cache_clear()
    try:
        with pytest.raises(engine.RulesError, match="unknown operator 'like'"):
            with TestClient(app):
                pass
    finally:
        engine.get_rules.cache_clear()


# ---------------------------------------------------------------- the seed rules

def test_seed_rules_follow_the_hard_rules():
    rules = engine.get_rules()
    ids = {r.id for r in rules}
    for needed in ("bank_account", "pan", "udyam", "fssai_basic", "fssai_state",
                   "food_label_rules", "legal_metrology_label", "gst_check",
                   "cosmetics_note", "product_photos", "create_label",
                   "marketplace_listing", "seller_account", "bookkeeping_basics",
                   "scheme_finance"):
        assert needed in ids
    for r in rules:
        if r.type == "legal":
            assert r.source_url.startswith("https://") and r.source_ids, r.id
        for url in (r.source_url, r.portal_url):
            assert url is None or url.startswith("https://"), r.id


def test_every_seed_rule_is_unverified_until_a_human_checks_it():
    # When the team verifies a rule, update this test on purpose.
    assert [r.id for r in engine.get_rules() if r.verified] == []
