"""Food / perishable keep-list vs clothes and one-off merchandise."""

from src.product_filter import is_restock_item, split_restock_items
from src.receipt_parser import _normalize_parsed


def test_keeps_food_and_perishables():
    for name in (
        "Milk",
        "2% Milk",
        "Eggs",
        "Bananas",
        "Chicken thighs",
        "Olive oil",
        "Pasta",
        "Greek yogurt",
        "Sourdough bread",
        "Baby formula",
        "Dog food",
        "Jacket potato",
        "Apple juice",
        "Frozen peas",
    ):
        assert is_restock_item(name), name


def test_drops_clothes_and_one_offs():
    for name in (
        "T-shirt",
        "Men's jeans",
        "Nike sneakers",
        "Hanes 3pk socks",
        "Women's hoodie",
        "HDMI cable",
        "Apple Watch",
        "Gift card",
        "iPhone charger",
        "LEGO set",
        "Reusable bag",
        "Bag fee",
    ):
        assert not is_restock_item(name), name


def test_split_keeps_groceries_only():
    kept, skipped = split_restock_items(
        [
            {"name": "Milk", "quantity": 1},
            {"name": "T-shirt", "quantity": 1},
            {"name": "Eggs", "quantity": 12},
            {"name": "Men's jeans", "quantity": 1},
        ]
    )
    assert [i["name"] for i in kept] == ["Milk", "Eggs"]
    assert skipped == ["T-shirt", "Men's jeans"]


def test_normalize_parsed_strips_non_food():
    parsed = _normalize_parsed(
        {
            "store_name": "Walmart",
            "purchase_date": "2026-08-01",
            "items": [
                {"name": "Milk", "quantity": 1},
                {"name": "Boys hoodie", "quantity": 1},
                {"name": "Bananas", "quantity": 2},
            ],
            "notes": "",
        }
    )
    assert [i["name"] for i in parsed["items"]] == ["Milk", "Bananas"]
    assert parsed["skipped_items"] == ["Boys hoodie"]
    assert "Boys hoodie" in (parsed["notes"] or "")
