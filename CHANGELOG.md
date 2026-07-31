# Changelog

## Unreleased

### Fixed

- Linuxの `wlp*` Wi-Fiインターフェースを正しく分類
- 停止中インターフェースを接続候補から除外
- 不正なポインター数値でモバイルWebSocketが切断される問題
- 管理画面で選択候補と実際のスマートフォン接続経路を区別して表示

### Added

- Wi-Fi、Ethernet、USB、VPN、仮想ネットワークの明示分類と再検出UI
- 実ネットワークスタックを通る安全な擬似スマホ信号試験

## 0.1.0 — 2026-07-31

Initial MVP.

### Added

- Local-only FastAPI/Uvicorn host launched through `uv`
- QR one-time pairing and remembered devices
- One active mobile connection
- PC-only administration UI
- Per-device permissions and allowed profiles
- Profiles, workspaces, components, reusable action presets
- Button, relative two-finger touchpad, slider, dial, transfer, joystick, sensor, and feedback components
- Cross-platform action catalog for Windows, macOS, and Linux
- Linux X11/Wayland capability separation
- Optional mDNS stable `.local` hostname
- Wi-Fi/Ethernet/USB-tethering address discovery
- Optional HTTPS mode
- Input release on disconnect
- File-transfer path and size protections
- Automated tests and cross-platform CI definition

### Not included

- Screen mirroring
- Virtual extended display
- Cloud relay
- Mobile general-purpose keyboard
- Automatic profile switching
