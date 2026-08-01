from __future__ import annotations

from conftest import pair_device
from fastapi.testclient import TestClient

from praxis.models import Permission


def test_file_upload_list_and_download(client: TestClient, app) -> None:
    paired = pair_device(client, app)
    headers = {"Authorization": f"Bearer {paired['session_token']}"}
    upload = client.post(
        "/api/mobile/upload",
        headers=headers,
        files={"file": ("memo.txt", b"hello-praxis", "text/plain")},
    )
    assert upload.status_code == 200
    name = upload.json()["name"]
    assert upload.json()["saved_to"] == "share"

    listing = client.get("/api/mobile/files", headers=headers)
    assert listing.status_code == 200
    assert name in {item["name"] for item in listing.json()["files"]}

    download = client.get(f"/api/mobile/files/{name}", headers=headers)
    assert download.status_code == 200
    assert download.content == b"hello-praxis"


def test_upload_permission_is_enforced(client: TestClient, app) -> None:
    paired = pair_device(client, app)

    def remove_permission(config) -> None:
        device = config.find_device(paired["device_id"])
        device.permissions = [permission for permission in device.permissions if permission != Permission.FILE_UPLOAD]

    app.state.runtime.store.mutate(remove_permission)
    headers = {"Authorization": f"Bearer {paired['session_token']}"}
    response = client.post(
        "/api/mobile/upload",
        headers=headers,
        files={"file": ("memo.txt", b"no", "text/plain")},
    )
    assert response.status_code == 403


def test_filename_is_sanitized(client: TestClient, app) -> None:
    paired = pair_device(client, app)
    headers = {"Authorization": f"Bearer {paired['session_token']}"}
    upload = client.post(
        "/api/mobile/upload",
        headers=headers,
        files={"file": ("../../unsafe?.txt", b"safe", "text/plain")},
    )
    assert upload.status_code == 200
    assert "/" not in upload.json()["name"]
    assert ".." not in upload.json()["name"]


def test_upload_never_overwrites_an_existing_file(client: TestClient, app) -> None:
    paired = pair_device(client, app)
    headers = {"Authorization": f"Bearer {paired['session_token']}"}
    share = app.state.runtime.project_dir / "share"
    share.mkdir(parents=True, exist_ok=True)
    existing = share / "memo.txt"
    existing.write_bytes(b"keep-me")

    response = client.post(
        "/api/mobile/upload",
        headers=headers,
        files={"file": ("memo.txt", b"new-data", "text/plain")},
    )

    assert response.status_code == 200
    assert response.json()["name"] != "memo.txt"
    assert existing.read_bytes() == b"keep-me"
