from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from praxis.app import create_app


@pytest.fixture
def app(tmp_path: Path):
    return create_app(
        data_dir=tmp_path / "data",
        project_dir=tmp_path / "project",
        advertise_host="127.0.0.1",
        port=8765,
        mock_input=True,
        testing=True,
        enable_mdns=False,
    )


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        test_client.headers.update(
            {"X-Praxis-Admin-Token": app.state.runtime.admin_token}
        )
        yield test_client


def pair_device(client: TestClient, app, *, name: str = "Test phone") -> dict[str, Any]:
    runtime = app.state.runtime
    token = runtime.pair_tokens.issue(300)
    response = client.post(
        "/api/pair",
        json={
            "pair_token": token.value,
            "device_name": name,
            "platform": "test",
            "user_agent": "pytest",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def paired(client: TestClient, app):
    return pair_device(client, app)
