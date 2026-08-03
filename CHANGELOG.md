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
- iPhone／Androidの標準キーボード、予測変換、スライド入力を利用するキーボード部品
- 入力セッション中のスマホ側文字表示と、フォーカス解除・画面移動時の自動リセット
- ソフトウェアキーボード表示時のVisual Viewport対応レイアウト
- PCの選択中テキストボックスからスマホへの既存内容同期、再同期、双方向編集
- PC側のクリックまたはTab／Escによるキーボード同期セッションの自動終了
- 日本語などのUnicode文字列をキー配列に依存せずPCへ貼り付ける入力経路
- PC物理キーボード入力のスマートフォンへの継続同期と同期タイムアウト
- キーボード同期の状態版番号、編集差分検証、PC適用ACK、競合時の安全なリセット
- 32ms入力バッチと、入力先変更時の進行中コピー／貼り付け中断
- PC・スマートフォンの更新時期がずれた場合のキーボード同期プロトコル自動フォールバック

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
- Automatic profile switching
