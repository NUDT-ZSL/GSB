from __future__ import annotations

from kitchen.validation import validate_dataset


DISHES = {"dishes": [{"dish_id": "D1", "name": "Dish 1", "work_units": 2}]}
STATIONS = {
    "stations": [
        {
            "station_id": "S1",
            "type": "wok",
            "dishes": ["D1"],
            "capacity": 4,
            "status": "available",
        }
    ]
}
ORDERS = {
    "orders": [
        {
            "order_id": "O1",
            "placed_at": 0,
            "priority": 3,
            "promised_at": 20,
            "items": [{"dish_id": "D1", "quantity": 2}],
        }
    ]
}


def test_valid_dataset_summary():
    dataset, summary = validate_dataset(DISHES, STATIONS, ORDERS)
    assert dataset is not None
    assert summary["valid"] is True
    assert summary["counts"] == {
        "dishes": 1,
        "stations": 1,
        "orders": 1,
        "order_items": 1,
    }


def test_unknown_order_dish_rejects_entire_batch():
    orders = {
        "orders": [
            {
                **ORDERS["orders"][0],
                "items": [{"dish_id": "MISSING", "quantity": 1}],
            }
        ]
    }
    dataset, summary = validate_dataset(DISHES, STATIONS, orders)
    assert dataset is None
    assert summary["valid"] is False
    assert any(error["code"] == "unknown_dish" for error in summary["errors"])
    assert any("MISSING" in error["message"] for error in summary["errors"])


def test_unknown_station_dish_rejects_entire_batch():
    stations = {
        "stations": [
            {
                **STATIONS["stations"][0],
                "dishes": ["D1", "NOT-ON-MENU"],
            }
        ]
    }
    dataset, summary = validate_dataset(DISHES, stations, ORDERS)
    assert dataset is None
    assert any(error["code"] == "unknown_dish" for error in summary["errors"])


def test_field_format_errors_are_specific():
    orders = {
        "orders": [
            {
                **ORDERS["orders"][0],
                "priority": "urgent",
                "items": [{"dish_id": "D1", "quantity": 0}],
            }
        ]
    }
    dataset, summary = validate_dataset(DISHES, STATIONS, orders)
    assert dataset is None
    scopes = {error["scope"] for error in summary["errors"]}
    assert "orders[0].priority" in scopes
    assert "orders[0].items[0].quantity" in scopes


def test_duplicate_order_id_is_rejected():
    orders = {"orders": [ORDERS["orders"][0], ORDERS["orders"][0]]}
    dataset, summary = validate_dataset(DISHES, STATIONS, orders)
    assert dataset is None
    assert any(error["code"] == "duplicate_id" for error in summary["errors"])
