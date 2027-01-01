from app.profile.service import REQUIRED_FIELDS, apply_patch, derived, is_complete, missing_fields

FULL = {
    "product": "mango pickle", "category": "food", "state": "Karnataka",
    "district": "Dharwad", "area_type": "rural", "sells_where": ["neighbourhood"],
    "monthly_sales_rs": 8000, "goals": ["sell_online"], "sells_outside_state": False,
    "has_aadhaar": True, "has_pan": False, "has_bank_account": True,
}


def test_merge_keeps_old_fields():
    data, report = apply_patch({"product": "mango pickle"}, {"state": "Karnataka"})
    assert data == {"product": "mango pickle", "state": "Karnataka"}
    assert report["updated"] == ["state"] and report["errors"] == {}


def test_bad_field_rejected_good_field_saved():
    data, report = apply_patch({}, {"category": "jewellery", "state": "Karnataka",
                                    "monthly_sales_rs": -5, "favourite_colour": "red"})
    assert data == {"state": "Karnataka"}
    assert set(report["errors"]) == {"category", "monthly_sales_rs", "favourite_colour"}
    assert report["errors"]["favourite_colour"] == "unknown field"


def test_patch_must_be_an_object():
    data, report = apply_patch({"product": "soap"}, ["not", "a", "dict"])
    assert data == {"product": "soap"} and "patch" in report["errors"]


def test_values_are_normalised():
    data, _ = apply_patch({}, {"category": "Food", "sells_where": ["Instagram WhatsApp", "shops",
                                                                 "shops"],
                               "monthly_sales_rs": "Rs 15,000", "has_pan": "yes"})
    assert data["category"] == "food"
    assert data["sells_where"] == ["instagram_whatsapp", "shops"]
    assert data["monthly_sales_rs"] == 15000
    assert data["has_pan"] is True


def test_none_and_empty_values_do_not_wipe_fields():
    data, report = apply_patch({"product": "soap", "goals": ["get_loan"]},
                               {"product": None, "district": ""})
    assert data == {"product": "soap", "goals": ["get_loan"]} and report["updated"] == []


def test_empty_list_counts_as_answered():
    data, _ = apply_patch({}, {"goals": []})
    assert "goals" not in missing_fields(data)


def test_lists_replace_old_list():
    data, _ = apply_patch({"sells_where": ["shops"]}, {"sells_where": ["shops", "exhibitions"]})
    assert data["sells_where"] == ["shops", "exhibitions"]


def test_missing_fields_in_priority_order_and_complete():
    assert missing_fields({}) == list(REQUIRED_FIELDS)
    assert missing_fields({"product": "x", "category": "food"})[0] == "state"
    assert is_complete(FULL) and missing_fields(FULL) == []
    assert not is_complete({**FULL, "has_pan": None})


def test_false_is_an_answer():
    assert "sells_outside_state" not in missing_fields({**FULL, "sells_outside_state": False})


def test_derived_turnover():
    assert derived({"monthly_sales_rs": 8000}) == {"yearly_turnover_rs": 96000}
    assert derived({}) == {}
