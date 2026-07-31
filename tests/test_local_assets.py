from __future__ import annotations

from pathlib import Path

from PIL import Image

from praxis.local_assets import asset_payload, resolve_icon, resolve_script


def test_local_assets_only_expose_valid_bounded_files(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("PRAXIS_ASSETS_DIR", str(tmp_path))
    icon_dir = tmp_path / "icons"
    script_dir = tmp_path / "scripts"
    icon_dir.mkdir()
    script_dir.mkdir()
    Image.new("RGB", (128, 96), "blue").save(icon_dir / "valid.png")
    (icon_dir / "not-an-image.png").write_text("bad", encoding="utf-8")
    (script_dir / "launch.sh").write_text("#!/bin/bash\ntrue\n", encoding="utf-8")
    (script_dir / "not-shell.txt").write_text("true\n", encoding="utf-8")

    payload = asset_payload()

    assert payload["icons"] == [
        {
            "id": "asset:valid.png",
            "name": "valid.png",
            "url": "/user-icons/valid.png",
            "width": 128,
            "height": 96,
        }
    ]
    assert payload["scripts"] == [
        {"id": "local-script:launch.sh", "name": "launch.sh"}
    ]
    assert resolve_icon("../valid.png") is None
    assert resolve_script("local-script:../launch.sh") is None


def test_script_metadata_provides_a_button_friendly_preset(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PRAXIS_ASSETS_DIR", str(tmp_path))
    script_dir = tmp_path / "scripts"
    script_dir.mkdir(parents=True)
    (script_dir / "feeling.sh").write_text(
        "#!/bin/bash\n"
        "# praxis-name: Feeling Docker + cm\n"
        "# praxis-run-in-terminal: true\n"
        "# praxis-keep-terminal-open: true\n",
        encoding="utf-8",
    )

    assert asset_payload()["scripts"] == [
        {
            "id": "local-script:feeling.sh",
            "name": "Feeling Docker + cm",
            "run_in_terminal": True,
            "keep_terminal_open": True,
        }
    ]
