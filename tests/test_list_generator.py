"""Unit tests for list merge + normalization."""

from src.list_generator import merge_list_candidates
from src.normalize import normalize_name


def test_normalize_strips_size():
    assert normalize_name("Milk 1 Gallon") == "milk"
    assert normalize_name("Eggs (12 ct)") == "eggs"


def test_merge_adds_carryover_and_history_qty():
    history = [
        {
            "name": "Milk",
            "normalized_name": "milk",
            "quantity": 1,
            "unit": "gal",
            "reason": "due",
        }
    ]
    carryover = [
        {
            "name": "Milk",
            "normalized_name": "milk",
            "quantity": 1,
            "unit": "gal",
            "reason": "not checked",
        }
    ]
    merged = merge_list_candidates(history, carryover)
    assert len(merged) == 1
    assert merged[0]["quantity"] == 2
    assert "history" in merged[0]["source"]
    assert "carryover" in merged[0]["source"]


def test_merge_keeps_distinct_items():
    history = [{"name": "Bread", "normalized_name": "bread", "quantity": 1}]
    carryover = [{"name": "Eggs", "normalized_name": "eggs", "quantity": 12}]
    merged = merge_list_candidates(history, carryover)
    names = sorted(m["name"].lower() for m in merged)
    assert names == ["bread", "eggs"]
