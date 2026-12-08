"""
Tests for restocking API endpoints.
"""
from datetime import datetime, timedelta

import pytest

from mock_data import restock_orders


@pytest.fixture(autouse=True)
def clear_restock_orders():
    """Submitted orders live in a module-level list, so reset it around each test."""
    restock_orders.clear()
    yield
    restock_orders.clear()


def recommend(client, budget):
    response = client.get(f"/api/restocking/recommendations?budget={budget}")
    assert response.status_code == 200
    return response.json()


def funded_quantities(data):
    return {i["sku"]: i["recommended_quantity"] for i in data["items"] if i["recommended_quantity"] > 0}


class TestRestockingRecommendations:
    """Test suite for restocking recommendations."""

    def test_zero_budget_funds_nothing(self, client):
        """Test that a zero budget lists candidates without funding them."""
        data = recommend(client, 0)
        assert funded_quantities(data) == {}
        assert data["total_cost"] == 0
        assert data["max_lead_time_days"] == 0
        assert len(data["items"]) == 8

    def test_partial_quantity_when_budget_runs_out(self, client):
        """Test that the last affordable line is partially funded."""
        data = recommend(client, 5000)
        assert funded_quantities(data) == {"WDG-001": 150, "GSK-203": 100, "FLT-405": 36}
        assert data["total_cost"] == 4996.40
        assert data["remaining_budget"] == 3.60
        assert data["max_lead_time_days"] == 14

    def test_exact_budget_funds_every_gap(self, client):
        """Test that the required cost funds all lines with no float shortfall."""
        data = recommend(client, 6718.98)
        assert data["total_required_cost"] == 6718.98
        assert data["total_cost"] == 6718.98
        assert data["remaining_budget"] == 0
        assert all(i["recommended_quantity"] == i["gap_quantity"] for i in data["items"])
        assert data["max_lead_time_days"] == 21

    def test_ordered_by_growth_and_skips_falling_demand(self, client):
        """Test ranking by percentage growth and exclusion of falling demand."""
        data = recommend(client, 7000)
        skus = [i["sku"] for i in data["items"]]
        assert skus == ["WDG-001", "GSK-203", "FLT-405", "BRG-102",
                        "SNR-420", "CTL-330", "VLV-506", "PSU-501"]
        assert "MTR-304" not in skus

    def test_leftover_budget_goes_to_cheaper_later_items(self, client):
        """Test that an unaffordable line does not stop later lines being funded."""
        # After the three big lines, $70 cannot buy CTL-330 ($89) but can buy later items
        data = recommend(client, 6410 + 84 + 30.50 + 70)
        quantities = funded_quantities(data)
        assert "CTL-330" not in quantities
        assert quantities["VLV-506"] == 1

    @pytest.mark.parametrize("budget", [0, 10, 100, 1234.56, 5000, 6700, 100000])
    def test_never_exceeds_budget_or_gap(self, client, budget):
        """Test budget and quantity limits, and that line totals add up."""
        data = recommend(client, budget)
        assert data["total_cost"] <= budget
        assert abs(sum(i["line_total"] for i in data["items"]) - data["total_cost"]) < 0.01
        for item in data["items"]:
            assert 0 <= item["recommended_quantity"] <= item["gap_quantity"]

    @pytest.mark.parametrize("query", ["", "?budget=-1", "?budget=abc", "?budget=inf", "?budget=nan"])
    def test_invalid_budget(self, client, query):
        """Test that invalid budgets are rejected."""
        assert client.get(f"/api/restocking/recommendations{query}").status_code == 422


class TestRestockingOrders:
    """Test suite for submitting and listing restocking orders."""

    def test_submit_order_then_list_it(self, client):
        """Test that a submitted order is returned by the list endpoint."""
        response = client.post("/api/restocking/orders", json={"budget": 5000})
        assert response.status_code == 201

        order = response.json()
        assert order["status"] == "Submitted"
        assert order["order_number"].startswith("RST-")
        assert order["total_cost"] == 4996.40
        assert [i["sku"] for i in order["items"]] == ["WDG-001", "GSK-203", "FLT-405"]
        assert [i["lead_time_days"] for i in order["items"]] == [14, 7, 5]
        assert client.get("/api/restocking/orders").json() == [order]

    def test_expected_delivery_matches_longest_lead_time(self, client):
        """Test that delivery date is order date plus the longest lead time."""
        order = client.post("/api/restocking/orders", json={"budget": 7000}).json()
        assert order["lead_time_days"] == 21
        elapsed = (datetime.fromisoformat(order["expected_delivery"])
                   - datetime.fromisoformat(order["order_date"]))
        assert elapsed == timedelta(days=21)

    def test_order_numbers_are_unique(self, client):
        """Test that each order gets its own number."""
        first = client.post("/api/restocking/orders", json={"budget": 100}).json()
        second = client.post("/api/restocking/orders", json={"budget": 100}).json()
        assert first["order_number"] != second["order_number"]
        assert first["id"] != second["id"]

    def test_budget_too_small(self, client):
        """Test that an order with nothing affordable is refused and not stored."""
        response = client.post("/api/restocking/orders", json={"budget": 1})
        assert response.status_code == 400
        assert "detail" in response.json()
        assert client.get("/api/restocking/orders").json() == []

    @pytest.mark.parametrize("body", [
        {}, {"budget": 0}, {"budget": -5}, {"budget": "abc"},
        {"budget": 5000, "total_cost": 1}, {"budget": 5000, "items": []},
    ])
    def test_invalid_request(self, client, body):
        """Test that bad budgets and client-supplied order fields are rejected."""
        assert client.post("/api/restocking/orders", json=body).status_code == 422
        assert client.get("/api/restocking/orders").json() == []

    def test_regular_orders_unchanged(self, client):
        """Test that restocking orders stay out of the customer orders."""
        before = client.get("/api/orders").json()
        client.post("/api/restocking/orders", json={"budget": 5000})
        assert client.get("/api/orders").json() == before
