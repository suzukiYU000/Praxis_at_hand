# Praxis 対応環境と機能制約

- 対象: Praxis 0.1.0 MVP
- 更新日: 2026-07-31

## 1. 対応方針

Praxisは、すべてのOSで同じ命令を無条件に実行する設計ではない。起動時にホストPCのOS、デスクトップセッション、入力バックエンド、外部コマンドを確認し、モバイル側でもブラウザAPIとSecure Contextを確認する。

実現できない機能は次のいずれかになる。

1. モバイル画面に表示しない。
2. 理由付きの未対応カードとして表示する。
3. PC管理画面で未対応理由を表示する。
4. カスタムコマンドを設定すると利用可能にする。

`server.hide_unsupported_mobile_components` が既定の `true` の場合、未対応部品はモバイル画面から隠す。

## 2. PC OS対応概要

凡例:

- **対応**: 標準経路あり
- **条件付き**: OS権限、デスクトップ環境、外部コマンド、設定に依存
- **Best effort**: 操作送信はできるが、結果状態を完全には確認できない
- **無効**: MVPの汎用実装では利用不可

| 機能 | Windows 11 | macOS | Linux X11 | Linux Wayland |
|---|---|---|---|---|
| QRペアリング | 対応 | 対応 | 対応 | 対応 |
| 端末記憶 | 対応 | 対応 | 対応 | 対応 |
| PC管理画面 | 対応 | 対応 | 対応 | 対応 |
| アプリ起動 | 対応 | 条件付き | 対応 | 対応 |
| アプリ切り替え | Best effort | Best effort、Accessibility | Best effort | 無効 |
| URLを開く | 対応 | 対応 | 対応 | 対応 |
| ファイル／フォルダ | 対応 | 対応 | `xdg-open`/`gio` | `xdg-open`/`gio` |
| 固定テキスト入力 | Best effort | Accessibility | 条件付き | 無効 |
| トラックパッド | 対応 | Accessibility | 条件付き | 無効 |
| スクリーンショット | 対応 | Screen Recording許可 | 条件付き | 条件付き、環境依存 |
| 標準録画トグル | Game Bar | 無効、カスタム推奨 | SimpleScreenRecorder | 無効、カスタム可 |
| 音量 | Best effort | 対応 | `wpctl`/`pactl`/`amixer` | 同左 |
| メディア再生 | Best effort | Best effort | `playerctl`推奨 | `playerctl`推奨 |
| ウィンドウ最大化等 | Best effort | Accessibility | `wmctrl`/`xdotool`等 | 無効 |
| 仮想デスクトップ | Best effort | Best effort | Best effort | 無効になる場合あり |
| PCロック | 対応 | 対応 | 条件付き | 条件付き |
| 登録済みスクリプト | 対応 | 対応 | 対応 | 対応 |
| クリップボード | 条件付き | 条件付き | 条件付き | 条件付き |
| ファイル転送 | 対応 | 対応 | 対応 | 対応 |
| ジョイスティック送信 | 対応 | 対応 | 対応 | 対応 |
| 端末センサー受信 | ブラウザ依存 | ブラウザ依存 | ブラウザ依存 | ブラウザ依存 |
| 画面ミラー | 未実装 | 未実装 | 未実装 | 未実装 |

## 3. Windows 11

### 3.1 事前条件

- Python 3.10以上
- `uv`
- Windows Defender Firewallで、選択ポートのプライベートネットワーク受信を許可
- トラックパッド等に `pynput` が利用可能

### 3.2 操作

- アプリ切り替え: Alt+Tab
- ウィンドウ配置: Win+方向キー
- 仮想デスクトップ: Ctrl+Win+方向キー
- PCロック: Win32 `LockWorkStation`
- 録画: Win+Alt+R

Game Barが無効、対象アプリが録画非対応、またはショートカットが変更されている場合、Praxisからは録画状態を確定できない。必要ならOBS等のCLI／WebSocketを呼ぶカスタム開始／停止コマンドを登録する。

### 3.3 USBテザリング

iPhoneをWindowsへUSB接続してPersonal Hotspotを利用する場合、Apple DevicesまたはiTunes由来のドライバーが必要になる。Praxis自体は追加ドライバーを提供しない。

Android USBテザリングは、WindowsがRNDIS/NCMネットワークアダプターとして認識した後に利用できる。

## 4. macOS

### 4.1 権限

Praxisを起動したターミナル、Python、または `uv` 実行元に対し、機能ごとに次のOS権限が必要になる場合がある。

| OS権限 | 主な機能 |
|---|---|
| Accessibility | キー、マウス、アプリ切り替え、ウィンドウ操作 |
| Screen Recording | スクリーンショット |
| Automation | AppleScriptによるSystem Events、音量、ウィンドウ |

許可後にターミナルやPraxisを再起動しないと反映されない場合がある。

### 4.2 録画

macOS標準の画面録画は、対象選択やユーザー確認を含むため、本MVPでは無人の標準トグルとして実装しない。次のいずれかをPC側で登録する。

- OBSの起動／制御コマンド
- `ffmpeg` + AVFoundation等の環境固有コマンド
- 既存録画ツールのCLI

### 4.3 アプリ起動

`.app` バンドルを直接実行するより、次のように `/usr/bin/open` をプリセットとして登録する方が安定する。

```text
command: /usr/bin/open
arguments:
  -a
  Safari
```

## 5. Linux

### 5.1 ディストリビューション

対象:

- Ubuntu 20.04
- Ubuntu 22.04
- Ubuntu 24.04
- Debian系、Fedora系、Arch系等のその他Linux

Pythonパッケージ部分はディストリビューション非依存を目指すが、デスクトップ入力、ウィンドウ管理、音量、録画はデスクトップ環境とパッケージに依存する。

### 5.2 X11

X11はMVPの主要なLinuxデスクトップ操作対象である。

確認:

```bash
echo "$XDG_SESSION_TYPE"
echo "$DISPLAY"
```

期待例:

```text
x11
:0
```

### 5.3 Wayland

Waylandは、通常プロセスからの汎用グローバル入力注入、他アプリのウィンドウ制御、画面取得を意図的に制限する。

Praxis 0.1.0では以下を無効化する。

- トラックパッド
- 固定テキスト入力
- アプリローテーション
- 汎用ウィンドウ操作
- 標準SimpleScreenRecorder自動録画

次は利用可能である。

- URLを開く
- パスを開く
- 登録済みスクリプト
- 音量制御コマンド
- `playerctl`
- ファイル転送
- クリップボード（環境により外部ツールが必要）
- ジョイスティック／センサー値の受信

将来はXDG Desktop Portal RemoteDesktop／ScreenCastの明示ユーザー許可フローを別バックエンドとして追加できる。

### 5.4 推奨外部コマンド

Ubuntu/Debian系の例。必要な機能だけ導入する。

```bash
sudo apt install playerctl wmctrl xdotool scrot simplescreenrecorder
```

音量は環境に応じて、PipeWireの `wpctl`、PulseAudioの `pactl`、ALSAの `amixer` を利用する。

Praxis自体はパッケージ導入を自動実行しない。

### 5.5 SimpleScreenRecorder

自動開始は次の標準CLIを使用する。

```bash
simplescreenrecorder --start-hidden --start-recording
```

- X11向け
- 初回にSimpleScreenRecorder側で保存先やエンコード設定を済ませておく
- 停止時は標準入力の `record-save` と `quit` を使い、動画コンテナの確定完了を待つ
- 確定がタイムアウトしても、ファイル破損を避けるためプロセスを強制終了しない
- 環境により標準入力コマンドまたはカスタム停止コマンドの方が確実

## 6. モバイルブラウザ対応

### 6.1 iPhone

推奨:

- iOSの最新安定版
- Safari
- ホーム画面追加は任意

ChromeやEdgeなどiOS上の他ブラウザもWebKitを利用するため、OSバージョンとブラウザ権限に依存する。

### 6.2 Android

推奨:

- Androidのサポート対象バージョン
- Chromeの最新安定版

メーカー独自ブラウザは、Pointer Events、WebSocket、センサー権限、ファイル選択の挙動が異なる場合がある。

### 6.3 ブラウザ機能表

| 機能 | HTTP | HTTPS | 備考 |
|---|---|---|---|
| QRペアリング | 可 | 可 | LAN到達性が必要 |
| WebSocket操作 | 可 (`ws`) | 可 (`wss`) | HTTPS時はwss |
| ボタン | 可 | 可 | OS能力による |
| トラックパッド | 可 | 可 | Pointer Events |
| スライダー／ダイヤル | 可 | 可 | Pointer Events |
| ジョイスティック | 可 | 可 | Praxis内のUI入力 |
| ファイル選択／アップロード | 可 | 可 | ユーザーが明示選択 |
| ファイルダウンロード | 可 | 可 | ブラウザ保存UI |
| PCクリップボード送受信 | 可 | 可 | 画面内テキスト欄経由 |
| スマホの自動Clipboard API | 不可 | 条件付き | 権限・ユーザー操作に依存 |
| Device Orientation/Motion | 不可 | 条件付き | 権限要求が必要な場合あり |
| Service Worker/PWAキャッシュ | 原則不可 | 可 | localhostは例外だがスマホではない |
| バイブレーション | ブラウザ依存 | ブラウザ依存 | iOSでは利用できないことがある |

## 7. クリップボード

### 7.1 PC側

`pyperclip` を利用する。

Linuxではデスクトップ環境によって `xclip`、`xsel`、Wayland用ツール等が別途必要になる場合がある。利用できない場合はアクション結果をエラーとして返す。

### 7.2 スマートフォン側

HTTPでも次は可能:

1. Praxisのテキスト欄へ手動貼り付け。
2. 「PCへ送る」でPCクリップボードへ設定。
3. 「PCから取得」でテキスト欄へ表示。
4. テキスト欄を選択して手動コピー。

HTTPSかつClipboard API対応時は、取得文字列をシステムクリップボードへコピーする補助を利用できる。

## 8. センサー

利用条件:

1. HTTPS
2. `sensor.stream` 権限
3. DeviceOrientationEventまたはDeviceMotionEvent
4. ブラウザのセンサー許可
5. ユーザーが「センサーを開始」を押す

満たさない場合は開始できない。

センサー値は端末、向き、ブラウザ実装で座標系・精度・更新頻度が異なる。研究・ロボット制御へ使う場合、PC側で次を追加する必要がある。

- キャリブレーション
- タイムスタンプ
- 欠損検出
- 座標変換
- ローパス処理
- タイムアウト
- 安全制限

Praxis MVPは生のブラウザ値を操作入力候補として送るだけである。

## 9. USB接続

### 9.1 共通

PraxisがUSB HIDや独自USBプロトコルを実装するわけではない。スマートフォンのUSBテザリングが作成するIPネットワークを利用する。

利点:

- Wi-Fi APアイソレーションを回避しやすい
- 接続経路を専有しやすい
- 電源供給と通信を同時に行える

注意:

- テザリング機能・契約・OSドライバーに依存
- USBでもHTTPならアプリケーション層は暗号化されない
- iPhoneとLinuxのUSBテザリングは、ディストリビューションの `ipheth`、`usbmuxd`、`libimobiledevice` 等に依存する場合がある

### 9.2 アドレス判定

Praxisは稼働中でIPv4アドレスがあるインタフェースを列挙し、名前から表示上の経路を分類する。

- USB: `usb`, `rndis`, `iphone`, `android`, `ipheth`, `enx` 等
- Wi-Fi: `Wi-Fi`, `wifi`, `wireless`, `wlan`, `wlp`, `wlx`, `en0` 等
- Ethernet: `Ethernet`, `eth`, `enp`, `eno`, `ens` 等
- Tailscale: 名前に `tailscale` を含むインターフェース、または100.64.0.0/10内のTailscale用 `utun`
- 一般VPN: `wireguard`, `wg`, `vpn`, `utun`, `tun`, `tap`, `ppp` 等（QR候補には使用しない）
- 仮想ネットワーク: `docker`, `veth`, `virbr`, `vmnet`, `vboxnet`, `br-` 等

OSによって名前が異なるため、分類が `network` でも接続自体は可能である。管理画面の候補一覧はPC側アドレスの存在を示すものであり、スマートフォンからの到達性を保証しない。WebSocket接続後は、候補とは別に実際の接続元IPとPC側経路を表示する。

## 10. ネットワーク制約

接続できない代表例:

- ゲストWi-Fi
- AP/client isolation
- 企業・大学ネットワークの端末間遮断
- PCファイアウォール
- VPNがLAN通信を遮断
- IPv6のみで、MVPが列挙するIPv4がない
- `.local` マルチキャストが遮断
- PCがスリープ

対処順:

1. PC管理画面でIPアドレスを選び直す。
2. PCからスマートフォンへではなく、スマートフォンからPCのURLを直接開く。
3. ファイアウォールをプライベートネットワークだけ許可する。
4. ゲストSSIDを避ける。
5. USBテザリングを使う。
6. `--no-mdns` とIPアドレスを使う。

## 11. HTTPS

### 11.1 CLI

```bash
uv run --no-dev praxis \
  --https-cert /path/to/cert.pem \
  --https-key /path/to/key.pem
```

### 11.2 証明書要件

- スマートフォンが信頼するCAで署名されている
- 接続に使うホスト名またはIPがSANに含まれる
- 秘密鍵と証明書が一致する
- `.local` 名を使う場合、その名前をSANに含める

自己署名証明書の警告画面を一時的に通過しただけでは、センサーやClipboard APIがSecure Contextとして動かない場合がある。

## 12. Pythonバージョン

プロジェクト定義:

```text
Python >= 3.10
```

自動CI定義:

- Python 3.10
- Python 3.12
- Ubuntu
- Windows
- macOS

ZIP作成環境ではPython 3.13.5でも自動テストを実行している。

## 13. 画面ミラー

本MVPでは未実装である。そのため、次のブラウザ／OS差分は対象外である。

- WebRTC映像エンコード
- OS画面取得API
- ハードウェアエンコーダ
- 仮想ディスプレイドライバー
- ピンチズーム領域の高解像度再送
- 音声

将来実装する場合も「画面ミラー」と「仮想拡張ディスプレイ」を別機能として扱う。
