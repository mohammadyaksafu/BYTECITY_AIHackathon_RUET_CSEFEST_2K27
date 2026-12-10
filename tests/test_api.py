"""The HTTP surface: GET /health and POST /decide."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from nightwatch.app import app
from tests.builders import session_start, transfer


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def test_health_returns_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_decide_returns_the_plain_ack_for_a_session_start(
    client: TestClient,
) -> None:
    response = client.post("/decide", json=session_start())
    assert response.status_code == 200
    assert response.json() == {
        "decision": "ACK",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
    }


def test_decide_returns_the_money_decision(client: TestClient) -> None:
    client.post("/decide", json=session_start())
    response = client.post("/decide", json=transfer(2, amount=1000))
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "APPROVE"
    assert body["balance_after"] == 79000


def test_malformed_json_is_a_400(client: TestClient) -> None:
    response = client.post(
        "/decide", content=b"{not json", headers={"content-type": "application/json"}
    )
    assert response.status_code == 400
    assert response.json() == {"error": "MALFORMED_JSON"}


def test_a_json_array_is_a_400(client: TestClient) -> None:
    response = client.post("/decide", json=[1, 2, 3])
    assert response.status_code == 400
    assert response.json() == {"error": "MALFORMED_JSON"}


def test_an_unknown_type_is_a_400(client: TestClient) -> None:
    event = session_start()
    event["type"] = "NOT_A_TYPE"
    response = client.post("/decide", json=event)
    assert response.status_code == 400
    assert response.json() == {"error": "UNKNOWN_TYPE"}


def test_the_response_is_json(client: TestClient) -> None:
    response = client.post("/decide", json=session_start())
    assert response.headers["content-type"].startswith("application/json")
    json.loads(response.content)
