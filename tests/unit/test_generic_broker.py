"""GenericBrokerAdapter: configuration honesty + parsing + field mapping."""
from __future__ import annotations

import pytest

from app.broker.base import BrokerError
from app.broker.generic import (
    GenericBrokerAdapter, parse_generic_config_from_env,
)

VALID_ENDPOINTS = {
    "auth": "/auth/token", "balance": "/account/balance",
    "portfolio": "/account/positions", "submit_order": "/orders",
    "cancel_order": "/orders/{order_id}/cancel",
    "modify_order": "/orders/{order_id}/modify",
    "order_status": "/orders/{order_id}",
}
VALID_FIELDS = {
    "symbol": "isin", "side": "side", "price": "price", "quantity": "qty",
    "order_id": "orderId", "filled_quantity": "executedQty",
    "avg_price": "avgPrice", "state": "status",
}


def test_missing_configuration_lists_everything():
    adapter = GenericBrokerAdapter(base_url="")
    missing = adapter.missing_configuration()
    assert "base_url (GENERIC_BASE_URL)" in missing
    assert "endpoints.auth" in missing
    assert "field_map.symbol" in missing


def test_fully_configured_adapter_reports_nothing_missing():
    adapter = GenericBrokerAdapter(base_url="https://api.example.com",
                                   endpoints=VALID_ENDPOINTS,
                                   field_map=VALID_FIELDS)
    assert adapter.missing_configuration() == []


def test_connect_refuses_without_configuration():
    adapter = GenericBrokerAdapter(base_url="")
    import asyncio
    with pytest.raises(BrokerError) as excinfo:
        asyncio.run(adapter.connect())
    assert "official" in str(excinfo.value)
    with pytest.raises(BrokerError):
        asyncio.run(adapter.get_balance())


def test_parse_generic_config_from_env():
    import json
    env = {
        "GENERIC_BASE_URL": "https://api.b.example",
        "GENERIC_API_KEY": "k",
        "GENERIC_ENDPOINTS_JSON": json.dumps(VALID_ENDPOINTS),
        "GENERIC_FIELD_MAP_JSON": json.dumps(VALID_FIELDS),
        "GENERIC_STATE_MAP_JSON": "not-json",  # ignored gracefully
    }
    config = parse_generic_config_from_env(env)
    assert config["base_url"] == "https://api.b.example"
    assert config["endpoints"]["auth"] == "/auth/token"
    assert config["field_map"]["symbol"] == "isin"
    assert config["state_map"] == {}


def test_state_mapping_covers_common_vocabularies():
    adapter = GenericBrokerAdapter(base_url="https://x", endpoints=VALID_ENDPOINTS,
                                   field_map=VALID_FIELDS)
    assert adapter.state_map["filled"].value == "filled"
    assert adapter.state_map["canceled"].value == "cancelled"
    assert adapter.state_map["open"].value == "submitted"


def test_field_lookup_uses_field_map():
    adapter = GenericBrokerAdapter(base_url="https://x", endpoints=VALID_ENDPOINTS,
                                   field_map=VALID_FIELDS)
    payload = {"isin": "فولاد", "qty": 100, "unknown_field": 1}
    assert adapter._f(payload, "symbol") == "فولاد"
    assert adapter._f(payload, "quantity") == 100
    assert adapter._f(payload, "missing", default=42) == 42
