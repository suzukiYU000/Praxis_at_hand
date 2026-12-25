"""PraxisMail end-to-end routes, using a temporary PC and simulated devices."""

import hashlib
import ipaddress
import plistlib
import re
import time
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from praxis import mail
from scripts import phone_setup
from scripts.phone_setup import PhoneSetup

PC = "http://127.0.0.1:8875"
PHONE = "https://192.168.1.10:8880"
LOCAL = {"Origin": PC}
LAN = {"Origin": PHONE}
API = "/api/mail/"
SETUP = "/setup/mail/"


@pytest.fixture
def room(tmp_path, monkeypatch):
    monkeypatch.setattr("praxis.capabilities._tkinter_clipboard_available", lambda: False)
    monkeypatch.setattr(mail, "user_downloads_path", lambda: tmp_path / "downloads")
    opened = []
    monkeypatch.setattr(mail, "open_path", opened.append)
    setup = PhoneSetup(
        ipaddress.IPv4Interface("192.168.1.10/24"),
        8875,
        https_port=8880,
        pwa_only=True,
        directory=tmp_path,
        mock_input=True,
        certificate=b"mock",
    )
    with TestClient(setup, base_url=PC, client=("127.0.0.1", 42000)) as pc:
        phone = TestClient(setup, base_url=PHONE, client=("192.168.1.11", 42001))
        pc.post("/setup/start", headers=LOCAL)
        try:
            yield setup, pc, phone, opened
        finally:
            phone.close()


def join(pc, phone, name="Guest"):
    invite = pc.post(SETUP + "invite", headers=LOCAL).json()
    assert invite["url"] == PHONE + "/static/mail.html"
    headers = {**LAN, "X-Praxis-Code": invite["code"], "X-Praxis-Name": quote(name)}
    response = phone.post(API + "join", headers=headers)
    assert response.status_code == 200
    assert phone.post(API + "join", headers=headers).status_code == 410
    return {**LAN, "Authorization": "Bearer " + response.json()["token"]}


def send(phone, sender, recipient="pc", content=b"Hello", name=None):
    headers = {**sender, "X-Praxis-To": recipient, "Content-Type": "text/plain"}
    if name:
        headers.update({"X-Praxis-Name": quote(name), "Content-Type": "application/octet-stream"})
    return phone.post(API + "send", headers=headers, content=content)


def test_install_manifests_register_the_same_photo_target(room):
    _, _, phone, _ = room
    for path in ("/static/direct.webmanifest?v=2", "/manifest.webmanifest"):
        response = phone.get(path)
        assert response.status_code == 200
        target = response.json()["share_target"]
        assert target["method"] == "POST" and target["action"] == "/share"
        assert target["enctype"] == "multipart/form-data"
        files = target["params"]["files"][0]
        assert files["name"] == "files" and "image/*" in files["accept"]
    assert phone.get("/sw.js").status_code == 200


def test_iphone_download_has_no_identity_and_only_works_over_https(room, monkeypatch):
    setup, pc, phone, _ = room
    for path in ("/iphone", "/iphone.js", "/PraxisMail.shortcut"):
        assert pc.get(path).status_code == 404
        assert phone.get(path).status_code == 200
        assert phone.get(path).headers["cache-control"] == "private, no-store"
        assert phone.get("http://192.168.1.10:8875" + path).status_code == 404
    file = phone.get("/PraxisMail.shortcut")
    assert file.headers["content-disposition"] == 'attachment; filename="PraxisMail.shortcut"'
    assert file.content.startswith(b"AEA1")
    assert hashlib.sha256(file.content).hexdigest() == phone_setup.SHORTCUT_SHA256
    assert not setup.mail.iphone_ticket and not setup.mail.runtime.store.config.mail_iphone_hash
    monkeypatch.setattr(phone_setup, "SHORTCUT_SHA256", "0" * 64)
    assert phone.get("/PraxisMail.shortcut").status_code == 503
    pc.post("/setup/stop", headers=LOCAL)
    assert phone.get("/PraxisMail.shortcut").status_code == 404


def test_iphone_workflow_has_one_empty_question_and_typed_photo():
    source = phone_setup.ROOT / "docs" / "PraxisMail.plist"
    workflow = plistlib.loads(source.read_bytes())
    assert workflow["WFWorkflowTypes"] == ["ActionExtension"]
    assert "WFImageContentItem" in workflow["WFWorkflowInputContentItemClasses"]
    question, = workflow["WFWorkflowImportQuestions"]
    actions = workflow["WFWorkflowActions"]
    setup = actions[question["ActionIndex"]]["WFWorkflowActionParameters"]
    assert setup[question["ParameterKey"]] == question["DefaultValue"] == ""
    outputs = {
        p["CustomOutputName"]: p
        for step in actions if (p := step["WFWorkflowActionParameters"]).get("CustomOutputName")
    }
    remove = outputs["normalized"]["WFReplaceTextFind"]
    address = outputs["localAddress"]["WFMatchTextPattern"]
    secret = outputs["credential"]["WFMatchTextPattern"]
    expected = PHONE + "|" + "x" * 43
    assert re.sub(remove, "", "\ufeff " + PHONE + " \n|\u200b" + "x" * 43 + "\n") == expected
    assert re.fullmatch(address, PHONE) and re.fullmatch(secret, "x" * 43)
    assert not re.fullmatch(address, "https://example.com:443")
    assert not re.fullmatch(secret, "x" * 42)
    assert outputs["entered"]["WFAskActionPrompt"].startswith("Paste")
    assert not workflow.get("WFWorkflowNoInputBehavior")
    assert outputs["people"]["WFDictionaryKey"] == "recipients"
    requests = [
        action["WFWorkflowActionParameters"] for action in actions
        if action["WFWorkflowActionIdentifier"] == "is.workflow.actions.downloadurl"
    ]
    assert [req["WFHTTPMethod"] for req in requests] == ["GET", "POST"]
    for req, route in zip(requests, ("contacts", "send"), strict=True):
        assert req["WFURL"]["Value"]["string"] == "\ufffc/api/mail/ios/" + route
        header, = req["WFHTTPHeaders"]["Value"]["WFDictionaryFieldValueItems"]
        assert header["WFKey"]["Value"]["string"] == "X-Praxis-Key"
    fields = requests[1]["WFFormValues"]["Value"]["WFDictionaryFieldValueItems"]
    assert {f["WFKey"]["Value"]["string"]: f["WFItemType"] for f in fields} == {"to": 0, "file": 5}
    photo = next(f for f in fields if f["WFItemType"] == 5)
    assert photo["WFValue"]["Value"]["Value"]["Type"] == "ExtensionInput"


def test_shortcut_branches_and_outputs_do_not_share_identifiers():
    source = phone_setup.ROOT / "docs" / "PraxisMail.plist"
    actions = plistlib.loads(source.read_bytes())["WFWorkflowActions"]
    outputs = set()
    groups = set()
    stack = []
    for action in actions:
        p = action["WFWorkflowActionParameters"]
        if "UUID" in p:
            assert p["UUID"] not in outputs
            outputs.add(p["UUID"])
        if "GroupingIdentifier" in p:
            group = p["GroupingIdentifier"]
            if p["WFControlFlowMode"] == 0:
                assert group not in groups
                groups.add(group)
                stack.append(group)
            else:
                assert group == stack.pop()
    assert not stack and len(groups) >= 3


def test_iphone_connection_check_distinguishes_issued_rejected_verified_and_sent(room):
    setup, pc, phone, opened = room
    assert pc.post(SETUP + "iphone-qr", headers=LOCAL).is_success
    headers = {**LAN, "X-Praxis-Install": setup.mail.iphone_ticket}
    key = phone.post(API + "iphone-install", headers=headers).json()["key"]

    def state():
        result = pc.get(SETUP + "state")
        assert key not in result.text
        return result.json()["iphoneStatus"]

    contacts = API + "ios/contacts"
    assert state() == "waiting"
    assert phone.get(contacts).status_code == 401 and state() == "missing"
    assert phone.get(contacts, headers={"X-Praxis-Key": "z" * 43}).json()["recipients"] == []
    assert state() == "rejected"
    guest = join(pc, phone, "Phone · 日本語")
    auth = {"X-Praxis-Key": key}
    targets = phone.get(contacts, headers=auth).json()["recipients"]
    assert state() == "verified" and len(targets) == 2
    assert not setup.mail.inbox and not opened
    assert "iphoneStatus" not in phone.get(API + "state", headers=guest).json()
    assert phone.post(API + "ios/send", headers=auth, content=b"bad").is_error
    assert state() == "failed"
    assert phone.post(
        API + "ios/send", headers=auth, data={"to": targets[0]},
        files={"file": ("test.jpg", b"picture", "image/jpeg")},
    ).is_success
    assert state() == "sent" and not opened
    assert pc.post(SETUP + "iphone-revoke", headers=LOCAL).is_success
    assert state() == "waiting"


def test_iphone_qr_one_use_origin_expiry_cancel_and_replacement(room, monkeypatch):
    setup, pc, phone, _ = room
    install = API + "iphone-install"
    assert pc.post(SETUP + "iphone-qr").status_code == 403
    assert phone.post(SETUP + "iphone-qr", headers=LAN).status_code == 404
    assert phone.post(API + "iphone-qr", headers=join(pc, phone)).status_code == 404
    urls = []
    monkeypatch.setattr(phone_setup, "_qr_data_url", lambda url: urls.append(url) or "qr")

    def qr():
        assert pc.post(SETUP + "iphone-qr", headers=LOCAL).json() == {"qr": "qr"}
        address, ticket = urls.pop().split("#")
        assert address == PHONE + "/iphone" and len(ticket) == 32
        assert ticket not in pc.get(SETUP + "state").text
        return {"X-Praxis-Install": ticket}

    first = qr()
    second = qr()
    assert phone.post(install, headers={**LAN, **first}).status_code == 410
    assert phone.post(install, headers=second).status_code == 403
    assert phone.post(install, headers={**LOCAL, **second}).status_code == 403
    assert phone.post(install, headers=LAN).status_code == 410
    setup.mail.iphone_until = time.monotonic() - 1
    assert phone.post(install, headers={**LAN, **second}).status_code == 410
    third = qr()
    assert pc.post(SETUP + "iphone-cancel", headers=LOCAL).is_success
    assert phone.post(install, headers={**LAN, **third}).status_code == 410
    ticket = qr()
    assert phone.get("/iphone").is_success
    assert pc.get(SETUP + "state").json()["iphonePending"]
    key = phone.post(install, headers={**LAN, **ticket}).json()["key"]
    assert len(key) == 43 and key not in setup.mail.runtime.store.config.model_dump_json()
    assert phone.post(install, headers={**LAN, **ticket}).status_code == 410
    assert not pc.get(SETUP + "state").json()["iphonePending"]
    next_ticket = qr()
    native = {"X-Praxis-Key": key}
    assert phone.get(API + "ios/recipients", headers=native).is_success
    assert phone.post(install, headers={**LAN, **next_ticket}).is_success
    assert phone.get(API + "ios/recipients", headers=native).status_code == 401


def test_iphone_shortcut_only_lists_and_sends_until_revoked(room):
    setup, pc, phone, opened = room

    def link():
        assert pc.post(SETUP + "iphone-qr", headers=LOCAL).is_success
        headers = {**LAN, "X-Praxis-Install": setup.mail.iphone_ticket}
        return phone.post(API + "iphone-install", headers=headers).json()["key"]

    key = link()
    auth = {"X-Praxis-Key": key}
    assert not setup.mail.runtime.store.config.devices
    for path in (API + "state", "/api/mobile/bootstrap"):
        denied = phone.get(path, headers={"Authorization": "Bearer " + key})
        assert denied.status_code == 401
    pc.post("/setup/stop", headers=LOCAL)
    pc.post("/setup/start", headers=LOCAL)
    guest = join(pc, phone, "Guest")
    target = API + "ios/recipients"
    labels = phone.get(target, headers=auth).text.splitlines()
    assert len(labels) == 2 and labels[0].endswith(" · PC") and labels[1].startswith("Guest · ")
    assert len(phone.get(API + "state", headers=guest).json()["recipients"]) == 1
    for label in labels:
        result = phone.post(
            API + "ios/send", headers=auth, data={"to": label},
            files={"file": ("旅.heic", b"photo", "image/heic")},
        )
        assert result.is_success
    assert pc.get(SETUP + "state").json()["items"][0]["name"] == "旅.heic"
    assert phone.get(API + "state", headers=guest).json()["items"][0]["name"] == "旅.heic"
    assert not opened
    assert pc.post(SETUP + "iphone-revoke", headers=LOCAL).is_success
    assert phone.get(target, headers=auth).status_code == 401
    auth = {"X-Praxis-Key": link()}
    pc.post("/setup/forget", headers=LOCAL)
    pc.post("/setup/start", headers=LOCAL)
    assert phone.get(target, headers=auth).status_code == 401


def test_inbox_is_local_and_never_saves_until_confirmed(room, tmp_path):
    setup, pc, phone, opened = room
    guest = join(pc, phone, "友人")
    note = "こんにちは\n<no markup>"
    response = send(phone, guest, content=note.encode())
    assert response.status_code == 200
    key = response.json()["id"]
    folder = tmp_path / "downloads/PraxisMail"
    assert not opened and not folder.exists()
    assert phone.get(SETUP + "state", headers=guest).status_code == 404
    assert pc.get(SETUP + "state", headers=LAN).status_code == 403
    assert phone.post(API + "save/" + key, headers=guest).status_code == 404
    assert pc.post(SETUP + "save/" + key).status_code == 403
    inbox = pc.get(SETUP + "state").json()["items"]
    assert inbox[0]["from"].startswith("友人") and inbox[0]["preview"] == note
    assert not folder.exists()
    result = pc.post(SETUP + "save/" + key, headers=LOCAL).json()
    assert opened == [folder] and result["opened"]
    assert next(folder.glob("*.txt")).read_bytes() == note.encode()
    assert pc.post(SETUP + "save/" + key, headers=LOCAL).status_code == 404
    answer = phone.get(API + "state", headers=guest).json()
    assert answer["receipt"]["status"] == "saved" and str(tmp_path) not in str(answer)
    assert not setup.mail.inbox


def test_two_phones_while_control_active_and_guests_have_no_pc_access(room):
    setup, pc, phone, opened = room
    code = pc.post("/setup/code", headers=LOCAL).json()["webCode"]
    token = phone.post("/api/pair-code", content=code, headers=LAN).json()
    registration = phone.post("/api/pair", json=token).json()
    session = registration["session_token"]
    controller = {**LAN, "Authorization": "Bearer " + session}
    assert phone.get(API + "state", headers=controller).status_code == 403
    with phone.websocket_connect(f"wss://192.168.1.10:8880/ws/mobile?session={session}") as ws:
        assert ws.receive_json()["type"] == "bootstrap"
        guest, other = join(pc, phone), join(pc, phone)
        assert phone.get("/api/mobile/bootstrap", headers=guest).status_code == 401
        assert phone.get("/api/mobile/files", headers=guest).status_code == 404
        assert phone.post(API + "invite", headers=guest).status_code == 404
        state = phone.get(API + "state", headers=controller).json()
        assert len(state["recipients"]) == 3
        first, second = state["recipients"][1:]
        assert first["label"] != second["label"]
        assert send(phone, guest, first["id"]).status_code == 409
        blob = b"\xff\0\nabc"
        sent = send(phone, controller, first["id"], blob, "写真.png")
        key = sent.json()["id"]
        assert pc.get(SETUP + "state").json()["items"] == []
        assert pc.post(SETUP + "save/" + key, headers=LOCAL).status_code == 404
        assert phone.get(API + "state", headers=other).json()["items"] == []
        assert phone.post(API + "save/" + key, headers=other).status_code == 404
        assert phone.post(API + "decline/" + key, headers=controller).status_code == 404
        inbox = phone.get(API + "state", headers=guest).json()
        assert inbox["items"][0]["name"] == "写真.png"
        download = phone.post(API + "save/" + key, headers=guest)
        assert download.content == blob and "no-store" in download.headers["cache-control"]
        assert download.headers["content-disposition"] == "attachment"
        assert phone.post(API + "save/" + key, headers=guest).status_code == 404
        selected = next(r for r in inbox["recipients"] if r["label"] == state["me"])
        back = send(phone, guest, selected["id"]).json()["id"]
        assert phone.post(API + "decline/" + back, headers=controller).status_code == 200
        assert phone.get(API + "state", headers=guest).json()["receipt"]["status"] == "declined"
        assert not opened
        assert pc.post(SETUP + "end", headers=LOCAL).status_code == 200
        assert phone.get(API + "state", headers=guest).status_code == 401
        assert len(phone.get(API + "state", headers=controller).json()["recipients"]) == 1
        ws.send_json({"type": "heartbeat"})
        assert ws.receive_json()["type"] == "heartbeat"


def test_mail_limits_origin_invites_expiry_and_disconnect(room, tmp_path, monkeypatch):
    setup, pc, phone, opened = room
    assert phone.get(API + "state").status_code == 401
    assert pc.post(SETUP + "invite", headers=LAN).status_code == 403
    invite = pc.post(SETUP + "invite", headers=LOCAL).json()
    wrong = f"{(int(invite['code']) + 1) % 100000000:08}"
    for _ in range(5):
        assert (
            phone.post(
                API + "join", headers={**LAN, "X-Praxis-Code": wrong, "X-Praxis-Name": "x"}
            ).status_code
            == 401
        )
    assert (
        phone.post(
            API + "join", headers={**LAN, "X-Praxis-Code": invite["code"], "X-Praxis-Name": "x"}
        ).status_code
        == 410
    )
    a, b = join(pc, phone), join(pc, phone)
    assert send(phone, {**a, **LOCAL}).status_code == 403
    assert send(phone, a, content=b"").status_code == 400
    assert send(phone, a, content=b"a" * (mail.MAX_TEXT + 1)).status_code == 413
    monkeypatch.setattr(mail, "MAX_FILE", 3)
    assert send(phone, a, name="x.zip").status_code == 413
    monkeypatch.setattr(mail, "MAX_PENDING", 5)
    key = send(phone, a).json()["id"]
    assert send(phone, b).status_code == 429
    setup.mail.inbox[key].expires = time.monotonic() - 1
    assert pc.post(SETUP + "save/" + key, headers=LOCAL).status_code == 404
    assert phone.get(API + "state", headers=a).json()["receipt"]["status"] == "expired"
    target = phone.get(API + "state", headers=b).json()["recipients"][-1]["id"]
    setup.mail.members[target].seen -= mail.PRESENCE + 1
    assert send(phone, b, target).status_code == 409
    assert phone.post(API + "leave", headers=a).status_code == 200
    assert phone.get(API + "state", headers=a).status_code == 401
    assert send(phone, b).is_success
    box = setup.mail
    pc.post("/setup/stop", headers=LOCAL)
    assert box.closed and not box.inbox and not box.guests
    assert not opened and not (tmp_path / "downloads").exists()


def test_pc_safe_names_no_overwrite_and_retry(room, tmp_path, monkeypatch):
    setup, pc, phone, opened = room
    guest = join(pc, phone)
    assert mail.filename("CON.txt") == "_CON.txt"
    key = send(phone, guest, name="../folder\\report.pdf").json()["id"]
    name = setup.mail.inbox[key].name
    assert "/" not in name and "\\" not in name
    directory = tmp_path / "downloads/PraxisMail"
    directory.mkdir(parents=True)
    (directory / name).write_bytes(b"keep")
    with monkeypatch.context() as scoped:

        def failed(*args):
            raise OSError("Disk full")

        scoped.setattr(mail, "save_to_downloads", failed)
        assert pc.post(SETUP + "save/" + key, headers=LOCAL).status_code == 500
        assert key in setup.mail.inbox and not opened
    assert pc.post(SETUP + "save/" + key, headers=LOCAL).is_success
    assert (directory / name).read_bytes() == b"keep"
    assert next(directory.glob("* (1).pdf")).read_bytes() == b"Hello"
    assert opened == [directory]


def test_short_burst_keeps_latest_receipt_and_limits_spam(room):
    setup, pc, phone, opened = room
    guest = join(pc, phone)
    ids = [send(phone, guest).json()["id"] for _ in range(6)]
    assert send(phone, guest).status_code == 429
    assert pc.post(SETUP + "decline/" + ids[0], headers=LOCAL).is_success
    latest = phone.get(API + "state", headers=guest).json()["receipt"]
    assert latest == {"id": ids[-1], "status": "waiting"}


def test_open_folder_is_local_and_does_not_accept(room, tmp_path):
    setup, pc, phone, opened = room
    sender = join(pc, phone)
    key = send(phone, sender, name="photo.jpg").json()["id"]
    route = SETUP + "open-folder"
    assert phone.post(API + "open-folder", headers=sender).status_code == 404
    assert pc.post(route, headers=LAN).status_code == 403
    assert pc.get(route).status_code == 405
    assert not opened
    directory = tmp_path / "downloads/PraxisMail"
    response = pc.post(route, headers=LOCAL, json={"path": str(tmp_path)})
    assert response.json() == {"opened": True, "path": str(directory)}
    assert opened == [directory] and not list(directory.iterdir())
    assert key in setup.mail.inbox
    assert pc.post(SETUP + "save/" + key, headers=LOCAL).is_success
    assert opened == [directory, directory]
    assert (directory / "photo.jpg").read_bytes() == b"Hello"


def test_open_folder_rejects_invalid_destination(room, tmp_path):
    _, pc, _, opened = room
    directory = tmp_path / "downloads/PraxisMail"
    directory.parent.mkdir()
    directory.touch()
    assert pc.post(SETUP + "open-folder", headers=LOCAL).status_code == 409
    assert not opened


@pytest.mark.parametrize("action", [b"default", b"folder", b""])
def test_desktop_notification_opens_folder_and_review_only_on_click(
    room, tmp_path, monkeypatch, action
):
    from types import SimpleNamespace

    _, _, _, folders = room
    if mail.os.name != "nt":

        def notify(command, **kwargs):
            assert command[0] == "notify-send"
            assert "default=Open folder" in command and "folder=Open folder" in command
            return SimpleNamespace(returncode=0, stdout=action + b"\n")

        monkeypatch.setattr(mail.subprocess, "run", notify)
    else:
        import ctypes

        monkeypatch.setattr(ctypes.windll.user32, "MessageBoxW", lambda *args: 6 if action else 7)
    opened = []
    monkeypatch.setattr(mail.webbrowser, "open", opened.append)
    mail.notify_pc(PC + "/setup#mail")
    directory = tmp_path / "downloads/PraxisMail"
    if action:
        assert opened == [PC + "/setup#mail"]
        assert folders == [directory] and not list(directory.iterdir())
    else:
        assert not opened and not folders and not directory.exists()


def test_save_succeeds_when_file_manager_unavailable(room, monkeypatch, tmp_path):
    def unavailable(directory):
        raise mail.PathOpenUnavailableError("offline")

    monkeypatch.setattr(mail, "open_path", unavailable)
    assert not mail.open_mail_folder()["opened"]
    answer = mail.save_to_downloads("メモ.txt", b"ok")
    assert not answer["opened"]
    assert (tmp_path / "downloads/PraxisMail/メモ.txt").read_bytes() == b"ok"


def test_ios_shortcut_key_sends_only_and_can_be_revoked(room):
    setup, pc, phone, opened = room
    code = pc.post("/setup/code", headers=LOCAL).json()["webCode"]
    token = phone.post("/api/pair-code", content=code, headers=LAN).json()
    session = phone.post("/api/pair", json=token).json()["session_token"]
    controller = {**LAN, "Authorization": "Bearer " + session}
    route = API + "ios/"
    assert phone.post(API + "share-key", headers=controller).status_code == 403
    with phone.websocket_connect(f"wss://192.168.1.10:8880/ws/mobile?session={session}") as ws:
        assert ws.receive_json()["type"] == "bootstrap"
        guest = join(pc, phone, "テスト")
        assert phone.post(API + "share-key", headers=guest).status_code == 404
        assert (
            phone.post(
                API + "share-key", headers={"Authorization": "Bearer " + session}
            ).status_code
            == 403
        )
        old = phone.post(API + "share-key", headers=controller).json()["key"]
        key = phone.post(API + "share-key", headers=controller).json()["key"]
        assert phone.get(route + "recipients", headers={"X-Praxis-Key": old}).status_code == 401
        assert key not in setup.web.state.runtime.store.config.model_dump_json()
        assert (
            phone.get(API + "state", headers={"Authorization": "Bearer " + key}).status_code == 401
        )
        assert (
            phone.get(
                "/api/mobile/bootstrap", headers={"Authorization": "Bearer " + key}
            ).status_code
            == 401
        )
        native = {"X-Praxis-Key": key}
        assert phone.get(route + "recipients", headers={**native, **LOCAL}).status_code == 403
        targets = phone.get(route + "recipients", headers=native).text.splitlines()
        assert len(targets) == 2 and targets[1].startswith("テスト")
        photo = {"file": ("風景.jpg", b"photo-data", "image/jpeg")}

        def share(name, auth=native):
            return phone.post(route + "send", headers=auth, data={"to": name}, files=photo)

        assert share(targets[0], {}).status_code == 401
        assert share("missing").status_code == 409
        assert share(targets[1]).is_success
        received = phone.get(API + "state", headers=guest).json()["items"][0]
        assert received["name"] == "風景.jpg"
        assert phone.post(API + "save/" + received["id"], headers=guest).content == b"photo-data"
        assert not opened and not setup.mail.inbox
        assert share(targets[0]).is_success
        assert not opened
        key_id = pc.get(SETUP + "state").json()["items"][0]["id"]
        assert pc.post(SETUP + "decline/" + key_id, headers=LOCAL).is_success
        assert phone.post(API + "revoke-key", headers=controller).is_success
        assert share(targets[0]).status_code == 401
        key = phone.post(API + "share-key", headers=controller).json()["key"]
    pc.post("/setup/stop", headers=LOCAL)
    pc.post("/setup/start", headers=LOCAL)
    assert share(targets[0], {"X-Praxis-Key": key}).is_success
    pc.post("/setup/forget", headers=LOCAL)
    pc.post("/setup/start", headers=LOCAL)
    assert share(targets[0], {"X-Praxis-Key": key}).status_code == 401
