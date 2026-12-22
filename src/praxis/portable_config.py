from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .local_assets import (
    ICON_EXTENSIONS,
    MAX_ICON_BYTES,
    MAX_SCRIPT_BYTES,
    asset_root,
    resolve_icon,
    resolve_script,
)
from .models import ActionPreset, AppConfig, Profile, WorkspaceLayout

PORTABLE_FORMAT = "praxis-portable-settings"
PORTABLE_VERSION = 1
MANIFEST_NAME = "manifest.json"
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 260
MAX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024


class PortableConfigError(ValueError):
    pass


class PortableAsset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["icon", "script"]
    filename: str = Field(min_length=1, max_length=180)
    path: str = Field(min_length=1, max_length=240)
    size: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("filename")
    @classmethod
    def validate_filename(cls, value: str) -> str:
        if (
            Path(value).name != value
            or "/" in value
            or "\\" in value
            or "\x00" in value
            or value in {".", ".."}
        ):
            raise ValueError("asset filename must be a plain filename")
        return value


class PortableManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal[PORTABLE_FORMAT] = PORTABLE_FORMAT
    version: Literal[PORTABLE_VERSION] = PORTABLE_VERSION
    exported_at: str
    application_version: str
    action_presets: list[ActionPreset]
    profiles: list[Profile]
    workspace_layouts: dict[str, WorkspaceLayout] = Field(default_factory=dict)
    assets: list[PortableAsset] = Field(default_factory=list)


@dataclass(frozen=True)
class AssetContent:
    kind: Literal["icon", "script"]
    filename: str
    data: bytes


@dataclass(frozen=True)
class PreparedPortableImport:
    config: AppConfig
    assets: tuple[AssetContent, ...]
    disabled_action_count: int


def _referenced_assets(
    profiles: list[Profile],
    action_presets: list[ActionPreset],
) -> set[tuple[Literal["icon", "script"], str]]:
    references: set[tuple[Literal["icon", "script"], str]] = set()
    for profile in profiles:
        for workspace in profile.workspaces:
            icons = [workspace.icon]
            icons.extend(component.icon for component in workspace.components)
            for icon in icons:
                if icon.startswith("asset:"):
                    references.add(("icon", icon.removeprefix("asset:")))
    for preset in action_presets:
        script = preset.config.get("script_file")
        if isinstance(script, str) and script.startswith("local-script:"):
            references.add(("script", script.removeprefix("local-script:")))
    return references


def _validate_icon(data: bytes, filename: str) -> None:
    if Path(filename).suffix.lower() not in ICON_EXTENSIONS:
        raise PortableConfigError(f"未対応のアイコン形式です: {filename}")
    if len(data) > MAX_ICON_BYTES:
        raise PortableConfigError(f"アイコンが2 MBを超えています: {filename}")
    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            image.verify()
    except (OSError, UnidentifiedImageError) as exc:
        raise PortableConfigError(f"画像として確認できないアイコンです: {filename}") from exc
    if not (32 <= width <= 2048 and 32 <= height <= 2048):
        raise PortableConfigError(f"アイコン寸法は32〜2048 pxにしてください: {filename}")


def _validate_script(data: bytes, filename: str) -> None:
    if Path(filename).suffix.lower() != ".sh":
        raise PortableConfigError(f"ローカルスクリプトは.shのみ移行できます: {filename}")
    if len(data) > MAX_SCRIPT_BYTES:
        raise PortableConfigError(f"スクリプトが512 KBを超えています: {filename}")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PortableConfigError(f"UTF-8ではないスクリプトです: {filename}") from exc
    if "\x00" in text:
        raise PortableConfigError(f"スクリプトにNUL文字があります: {filename}")


def _validate_asset(kind: str, filename: str, data: bytes) -> None:
    if kind == "icon":
        _validate_icon(data, filename)
    elif kind == "script":
        _validate_script(data, filename)
    else:  # Defensive: callers normally pass a Literal validated by Pydantic.
        raise PortableConfigError("未知の素材種別です。")


def _asset_member(kind: str, filename: str) -> str:
    directory = "icons" if kind == "icon" else "scripts"
    return f"assets/{directory}/{filename}"


def build_portable_archive(config: AppConfig, *, application_version: str) -> bytes:
    contents: list[AssetContent] = []
    seen_casefolded: set[tuple[str, str]] = set()
    for kind, filename in sorted(_referenced_assets(config.profiles, config.action_presets)):
        collision_key = (kind, filename.casefold())
        if collision_key in seen_casefolded:
            raise PortableConfigError(f"大文字・小文字だけが異なる素材名があります: {filename}")
        seen_casefolded.add(collision_key)
        if kind == "icon":
            path = resolve_icon(filename)
        else:
            path = resolve_script(f"local-script:{filename}")
        if path is None:
            raise PortableConfigError(f"参照中のローカル素材が見つかりません: {filename}")
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise PortableConfigError(f"ローカル素材を読み取れません: {filename}") from exc
        _validate_asset(kind, filename, data)
        contents.append(AssetContent(kind=kind, filename=filename, data=data))

    assets = [
        PortableAsset(
            kind=item.kind,
            filename=item.filename,
            path=_asset_member(item.kind, item.filename),
            size=len(item.data),
            sha256=hashlib.sha256(item.data).hexdigest(),
        )
        for item in contents
    ]
    if len(assets) + 1 > MAX_ARCHIVE_MEMBERS:
        raise PortableConfigError("移行できるローカル素材は259個までです。")
    manifest = PortableManifest(
        exported_at=datetime.now(timezone.utc).isoformat(),
        application_version=application_version,
        action_presets=config.action_presets,
        profiles=config.profiles,
        workspace_layouts=config.workspace_layouts,
        assets=assets,
    )
    manifest_bytes = json.dumps(
        manifest.model_dump(mode="json"),
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ).encode("utf-8")
    if len(manifest_bytes) > MAX_MANIFEST_BYTES:
        raise PortableConfigError("設定データが大きすぎて書き出せません。")
    if len(manifest_bytes) + sum(len(item.data) for item in contents) > MAX_UNCOMPRESSED_BYTES:
        raise PortableConfigError("展開後の移行データが64 MBを超えます。")

    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        archive.writestr(MANIFEST_NAME, manifest_bytes)
        for item in contents:
            archive.writestr(_asset_member(item.kind, item.filename), item.data)
    payload = output.getvalue()
    if len(payload) > MAX_ARCHIVE_BYTES:
        raise PortableConfigError("移行ファイルが32 MBを超えています。")
    return payload


def _checked_members(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    infos = archive.infolist()
    if not infos or len(infos) > MAX_ARCHIVE_MEMBERS:
        raise PortableConfigError("移行ファイルの内容数が不正です。")
    members: dict[str, zipfile.ZipInfo] = {}
    total = 0
    for info in infos:
        name = info.filename
        if (
            not name
            or name.endswith("/")
            or name.startswith("/")
            or "\\" in name
            or "\x00" in name
            or any(part in {"", ".", ".."} for part in name.split("/"))
        ):
            raise PortableConfigError("移行ファイルに安全でないパスがあります。")
        if name in members:
            raise PortableConfigError("移行ファイルに重複した項目があります。")
        unix_mode = info.external_attr >> 16
        if stat.S_IFMT(unix_mode) == stat.S_IFLNK:
            raise PortableConfigError("移行ファイルにシンボリックリンクは含められません。")
        if info.flag_bits & 0x1:
            raise PortableConfigError("暗号化された移行ファイルには対応していません。")
        total += info.file_size
        if total > MAX_UNCOMPRESSED_BYTES:
            raise PortableConfigError("展開後の移行データが64 MBを超えています。")
        members[name] = info
    return members


def prepare_portable_import(payload: bytes, current: AppConfig) -> PreparedPortableImport:
    if not payload or len(payload) > MAX_ARCHIVE_BYTES:
        raise PortableConfigError("移行ファイルは32 MB以内にしてください。")
    try:
        with zipfile.ZipFile(io.BytesIO(payload), "r") as archive:
            members = _checked_members(archive)
            manifest_info = members.get(MANIFEST_NAME)
            if manifest_info is None or manifest_info.file_size > MAX_MANIFEST_BYTES:
                raise PortableConfigError("manifest.jsonがないか、大きすぎます。")
            try:
                raw_manifest = json.loads(archive.read(manifest_info).decode("utf-8"))
                manifest = PortableManifest.model_validate(raw_manifest)
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                raise PortableConfigError("移行設定の形式または内容が不正です。") from exc

            expected_references = _referenced_assets(
                manifest.profiles,
                manifest.action_presets,
            )
            declared_references = {(item.kind, item.filename) for item in manifest.assets}
            if len(declared_references) != len(manifest.assets):
                raise PortableConfigError("素材一覧に重複があります。")
            if expected_references != declared_references:
                raise PortableConfigError("設定が参照する素材と素材一覧が一致しません。")

            expected_members = {MANIFEST_NAME}
            expected_members.update(item.path for item in manifest.assets)
            if set(members) != expected_members:
                raise PortableConfigError("移行ファイルに未宣言の内容があります。")

            casefolded: set[tuple[str, str]] = set()
            contents: list[AssetContent] = []
            for asset in manifest.assets:
                if asset.path != _asset_member(asset.kind, asset.filename):
                    raise PortableConfigError("素材の保存先が不正です。")
                key = (asset.kind, asset.filename.casefold())
                if key in casefolded:
                    raise PortableConfigError("大文字・小文字だけが異なる素材名があります。")
                casefolded.add(key)
                info = members[asset.path]
                limit = MAX_ICON_BYTES if asset.kind == "icon" else MAX_SCRIPT_BYTES
                if info.file_size != asset.size or info.file_size > limit:
                    raise PortableConfigError(f"素材サイズが不正です: {asset.filename}")
                data = archive.read(info)
                if hashlib.sha256(data).hexdigest() != asset.sha256:
                    raise PortableConfigError(f"素材のハッシュが一致しません: {asset.filename}")
                _validate_asset(asset.kind, asset.filename, data)
                contents.append(
                    AssetContent(kind=asset.kind, filename=asset.filename, data=data)
                )
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError) as exc:
        raise PortableConfigError("ZIP形式の移行ファイルではありません。") from exc

    disabled_presets = [item.model_copy(update={"enabled": False}) for item in manifest.action_presets]
    imported_profile_ids = {item.id for item in manifest.profiles}
    candidate = current.model_copy(deep=True)
    candidate.action_presets = disabled_presets
    candidate.profiles = manifest.profiles
    candidate.workspace_layouts = manifest.workspace_layouts
    for device in candidate.devices:
        device.allowed_profile_ids = [
            profile_id
            for profile_id in device.allowed_profile_ids
            if profile_id in imported_profile_ids
        ]
        if device.active_profile_id not in device.allowed_profile_ids:
            device.active_profile_id = None
        # The user explicitly chose to replace portable layouts. Device
        # registration and secrets remain local, while old per-device layout
        # overrides must not mask the imported shared layout.
        device.workspace_layouts = {}
    try:
        candidate = AppConfig.model_validate(candidate.model_dump(mode="json"))
    except ValueError as exc:
        raise PortableConfigError("移行設定内の参照関係が不正です。") from exc
    return PreparedPortableImport(
        config=candidate,
        assets=tuple(contents),
        disabled_action_count=len(disabled_presets),
    )


def install_portable_assets(
    prepared: PreparedPortableImport,
    *,
    root: Path | None = None,
) -> list[Path]:
    root = Path(root or asset_root())
    planned: list[tuple[AssetContent, Path]] = []
    for asset in prepared.assets:
        directory = root / ("icons" if asset.kind == "icon" else "scripts")
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / asset.filename
        if target.is_symlink():
            raise PortableConfigError(f"同名のシンボリックリンクがあります: {asset.filename}")
        try:
            target.resolve().relative_to(directory.resolve())
        except ValueError as exc:
            raise PortableConfigError("素材の保存先が安全ではありません。") from exc
        if target.exists():
            if not target.is_file():
                raise PortableConfigError(f"同名のファイル以外の項目があります: {asset.filename}")
            try:
                existing = target.read_bytes()
            except OSError as exc:
                raise PortableConfigError(f"既存素材を確認できません: {asset.filename}") from exc
            if existing != asset.data:
                raise PortableConfigError(
                    f"同名で内容の異なる素材があります。名前を変更してください: {asset.filename}"
                )
            continue
        planned.append((asset, target))

    created: list[Path] = []
    try:
        for asset, target in planned:
            temporary_path: Path | None = None
            try:
                with NamedTemporaryFile(
                    "wb",
                    dir=target.parent,
                    delete=False,
                    prefix=".praxis-import-",
                    suffix=".tmp",
                ) as temporary:
                    temporary_path = Path(temporary.name)
                    temporary.write(asset.data)
                    temporary.flush()
                    os.fsync(temporary.fileno())
                os.replace(temporary_path, target)
            finally:
                if temporary_path is not None:
                    temporary_path.unlink(missing_ok=True)
            created.append(target)
            if asset.kind == "script":
                target.chmod(0o600)
    except OSError as exc:
        for path in created:
            path.unlink(missing_ok=True)
        raise PortableConfigError("ローカル素材を保存できませんでした。") from exc
    return created
