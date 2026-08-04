# Praxis 機能仕様書

- 文書版: 1.0
- 対象ソフトウェア: Praxis 0.1.0 MVP
- 作成日: 2026-07-31
- 対象クライアント: iPhone / Androidのモバイルブラウザ
- 対象ホスト: Windows 11、macOS、Linux

## 1. 目的

Praxisは、同一ローカルネットワーク上のスマートフォンとPCをQRコードで1対1接続し、スマートフォンを用途に応じて構成可能なPC操作インタフェースとして利用する。

本MVPの中心価値は次の4点である。

1. PC側にインストーラーや常駐サービスを導入せず、`uv` 管理のPythonスクリプトとして実行できる。
2. スマートフォン側に専用ネイティブアプリを入れず、ブラウザで利用できる。
3. 固定された「モード」ではなく、プロファイル／ワークスペース／部品をPC側で組み合わせられる。
4. OS・ブラウザ能力を検出し、実現できない操作を誤って実行可能に見せない。

## 2. 対象範囲

### 2.1 本MVPに含む

- 完全ローカルなHTTPまたは任意設定のHTTPSサーバー
- ワンタイム接続パスワード入りQRコードによるペアリングと再認証
- ペアリング端末の記憶
- 1対1の同時接続
- PC側の設定編集画面
- 端末別権限
- 手動プロファイル切り替え
- ワークスペース切り替え
- ボタン、トラックパッド、キーボード、スライダー、ダイヤル、受け渡し、ジョイスティック、センサー、フィードバック部品
- 登録済みアクション実行
- PC状態／結果／問い合わせの返送
- ファイル送受信
- Wi-Fi、Ethernet、USBテザリング経路
- mDNSによる安定した `.local` ホスト名
- OS能力・ブラウザ能力に基づく機能制限
- 自動テスト

### 2.2 本MVPに含まない

- 画面ミラー
- 真の仮想拡張ディスプレイ
- PC音声のストリーミング
- インターネット経由の遠隔接続
- クラウドアカウント
- 複数スマートフォンの同時操作
- 自動プロファイル切り替え
- プラグインマーケットプレイス
- OSサービスとしての自動起動
- 管理者権限を前提とした操作

## 3. 用語

| 用語 | 定義 |
|---|---|
| ホスト | 操作対象PCと、そのPC上で実行するPraxisサーバー |
| モバイル端末 | iPhoneまたはAndroid端末 |
| ペアリング | ワンタイムQRを用いて端末秘密情報を発行・登録する処理 |
| セッション | ペアリング済み端末に発行する期限付き接続資格情報 |
| プロファイル | 用途単位のワークスペース集合 |
| ワークスペース | モバイル画面に同時表示する部品集合 |
| 部品 | ボタン、トラックパッド等のUI単位 |
| アクションプリセット | PC側に保存された実行処理と設定 |
| 能力 | OS、デスクトップセッション、コマンド、ブラウザAPI等から判断する実現可能性 |
| 状態確度 | PC状態の観測・推定の確からしさ |

## 4. システム構成

```text
┌──────────────────────── PC ────────────────────────┐
│                                                    │
│  uv / Python                                       │
│  ┌──────────────────────────────────────────────┐  │
│  │ FastAPI + Uvicorn                            │  │
│  │                                              │  │
│  │  localhost管理UI ── 設定JSON                 │  │
│  │  モバイルUI      ── ペアリング／API          │  │
│  │  WebSocket       ── 入力／状態／イベント     │  │
│  │  ActionRunner    ── OSコマンド／入力注入      │  │
│  │  Capability      ── OS差分／未対応判定        │  │
│  └──────────────────────────────────────────────┘  │
│               ▲ HTTP(S) / WebSocket                │
└───────────────┼────────────────────────────────────┘
                │ LAN / USB tethering network
                ▼
┌──────────── iPhone / Android ─────────────┐
│ Safari / Chrome                           │
│ HTML + CSS + JavaScript                   │
│ localStorage: device_id / device_secret   │
│ ブラウザ能力判定                          │
└───────────────────────────────────────────┘
```

### 4.1 技術構成

- Python 3.10以上
- FastAPI
- Uvicorn
- Pydantic
- WebSocket
- `pynput`
- `pyperclip`
- `psutil`
- `qrcode` / Pillow
- `zeroconf`
- Vanilla JavaScript / HTML / CSS
- JSON設定

### 4.2 外部通信

本体は外部通信を行わない。

- 外部CDNなし
- 外部フォントなし
- テレメトリなし
- クラウドシグナリングなし
- 更新確認なし

Tailscaleを使う場合、Praxis自身はTailscale APIや外部中継へ接続せず、OSに作成されたTailscaleインターフェース上で通常のHTTP/WebSocketサーバーとして待ち受ける。

依存パッケージの初回取得は `uv sync` 実行時にパッケージレジストリへ接続する。

## 5. 実行方式

### 5.1 起動

標準起動:

```bash
uv run --no-dev praxis
```

ラッパースクリプト:

- POSIX: `scripts/run.sh`
- PowerShell: `scripts/run.ps1`

### 5.2 待受

- 既定ホスト: `0.0.0.0`
- 既定ポート: `8765`
- PC管理UI: `127.0.0.1`からのみ許可
- モバイルUI: 選択したLANアドレスまたは `.local` 名

### 5.3 管理者権限

- 管理者/rootでの起動を既定拒否する。
- 明示的な `--allow-elevated` がある場合のみ起動を許可する。
- 推奨運用は通常ユーザーである。

## 6. 設定モデル

### 6.1 ルート

```json
{
  "schema_version": 2,
  "server": {},
  "devices": [],
  "action_presets": [],
  "profiles": []
}
```

### 6.2 サーバー設定

| 項目 | 型 | 既定 | 制約 |
|---|---|---:|---|
| `display_name` | string | `Praxis` | モバイル表示名 |
| `local_hostname` | string | ランダム | ASCII英数字とハイフン、1–63文字 |
| `transfer_directory` | string | `share` | 相対時はPraxisプロジェクト基準 |
| `max_upload_mb` | integer | 100 | 1–2048 MB |
| `session_ttl_hours` | integer | 168 | 1時間–365日 |
| `allow_privileged_scripts` | boolean | false | 昇格コマンドのサーバー側スイッチ |
| `hide_unsupported_mobile_components` | boolean | true | 未対応部品を隠すか無効表示するか |

### 6.3 端末

| 項目 | 内容 |
|---|---|
| `id` | PCが発行する端末ID |
| `name` | PC側で編集可能な端末名 |
| `platform` | ブラウザが申告するプラットフォーム |
| `user_agent` | ペアリング時のUser-Agent |
| `secret_hash` | 端末秘密情報のSHA-256ハッシュ |
| `enabled` | 接続許可 |
| `permissions` | 端末別権限 |
| `allowed_profile_ids` | 表示可能プロファイル |
| `active_profile_id` | 最後に選択したプロファイル |
| `paired_at` | ペアリング日時 |
| `last_seen_at` | 最終認証日時 |

### 6.4 アクションプリセット

| 項目 | 内容 |
|---|---|
| `id` | 全体で一意なID |
| `name` | PC編集画面とモバイルUIで用いる名称 |
| `action_type` | 実行種別 |
| `config` | 種別固有設定 |
| `privileged` | 昇格を明示許可するプリセット側スイッチ |
| `enabled` | 実行可否 |

### 6.5 プロファイル

```text
Profile
  id
  name
  workspaces[]
```

- IDは全体で一意。
- 自動切り替え規則は持たない。
- 端末ごとに許可リストを設定する。

### 6.6 ワークスペース

```text
Workspace
  id
  name
  icon
  components[]
```

- IDは全プロファイルを通して一意。
- モバイル画面下部タブで手動切り替えする。

### 6.7 部品

```text
Component
  id
  type
  label
  icon
  size
  config
```

サイズ:

- `small`
- `medium`
- `large`
- `wide`
- `full`

部品IDは設定全体で一意とする。

## 7. ペアリング仕様

### 7.1 QR認証と初回ペアリング

1. PC管理UIまたはCLIがワンタイム接続パスワードを発行する。
2. URLをQRコードにする。
3. モバイル端末がURLを開く。
4. モバイル端末が端末名、プラットフォーム、User-Agent、トークンを送信する。
5. サーバーはトークンを定数時間比較し、成功時に即時消費する。
6. サーバーは端末IDと高エントロピー端末秘密情報を生成する。
7. PC設定には端末秘密情報のハッシュだけを保存する。
8. モバイルブラウザは端末IDと秘密情報をlocalStorageに保存する。
9. サーバーは期限付きメモリセッションを発行する。

### 7.2 トークン条件

- 表示中のQRトークンは10分ごとに自動更新する。
- 直前のQRトークンは、QR更新後10分間だけ旧QR用の猶予トークンとして保持する。
- 使用成功後は即時無効。
- 誤った値による試行でトークンを消費しない。
- 新規発行すると表示中トークンを置換する。直前の旧トークンは更新後10分の猶予終了まで保持する。

### 7.3 再接続

1. 初回接続では新しいQRコードを読み取る。
2. 登録済み端末は最終認証から1時間以内に限り、`/mobile`のリロードから復帰できる。
3. モバイル端末はlocalStorageの端末ID／秘密情報を送信し、サーバーは端末の有効状態、秘密情報ハッシュ、最終認証時刻を検証する。
4. 1時間を超えた場合はQRのワンタイム接続パスワードも要求し、成功時に消費する。
5. 成功時に最終認証時刻を更新し、新しい期限付きセッションを発行する。
6. 開いているページの一時切断は、有効なセッションを使って再接続する。

### 7.4 オリジン

localStorageはオリジンごとに分離されるため、次は別の保存領域となる。

- `http://192.168.1.10:8765`
- `http://192.168.1.11:8765`
- `http://praxis-xxxx.local:8765`
- `https://praxis-xxxx.local:8765`

端末記憶を安定させるため、可能な環境では固定 `.local` 名を使う。

### 7.5 ブラウザ閉鎖／スリープ

- `visibilitychange` でhiddenになったとき、モバイルは `suspend` を送る。
- `pagehide` でWebSocketを閉じる。
- サーバーは接続を一時切断し、入力を解放する。
- 端末登録とブラウザの記憶情報は削除しない。
- visibleへ戻ったとき、同じページの有効なセッションを使って再接続する。

## 8. 1対1接続仕様

- サーバーが保持するアクティブ端末は1台。
- 異なる端末が接続中の場合、別端末のWebSocket接続を `busy` として拒否する。
- 同じ端末の別タブが接続した場合、新しいタブを優先し、旧タブを切断する。
- PC管理UIの切断操作は現在接続を閉じる。
- 端末を無効化または削除した場合、その端末の現在接続を即時閉じる。
- PC側の明示切断後、モバイルは無限自動再接続しない。

## 9. 権限仕様

| 権限 | 用途 |
|---|---|
| `action.execute` | 登録済みアクションプリセットの実行 |
| `input.pointer` | マウス移動、クリック、スクロール |
| `input.keyboard` | 端末標準キーボードからPCへの文字入力 |
| `clipboard.read` | PCクリップボードの取得 |
| `clipboard.write` | PCクリップボードへの設定 |
| `file.upload` | スマートフォンからPCへのファイル転送 |
| `file.download` | PCからスマートフォンへのファイル取得 |
| `sensor.stream` | 端末センサー値送信 |
| `joystick.stream` | ジョイスティック値送信 |

権限はPC管理UIでのみ編集する。モバイル端末自身は権限を追加できない。

モバイルのbootstrapレスポンスには、許可されたプロファイルと権限だけを返す。

## 10. アクション実行仕様

### 10.1 共通

- モバイルは任意コマンドを送信できない。
- モバイルはアクションプリセットIDと、許可された連続値だけを送信する。
- サーバーは端末に許可されたプロファイル内で参照されるプリセットだけを実行する。
- プリセットが無効なら実行しない。
- 権限がなければ実行しない。
- PC能力がなければ `unsupported` を返す。
- 必須設定が未入力なら `question` を返す。
- 例外は `error` として返す。
- 実行はアクションロックで直列化する。

### 10.2 変数展開

登録済みスクリプト、録画コマンド等では、平坦な変数だけを利用できる。

例:

```text
{value}
{x}
{y}
{alpha}
{beta}
{gamma}
```

次は拒否する。

```text
{object.attribute}
{array[0]}
{__class__}
```

未提供の平坦な変数は文字列のまま残す。

### 10.3 アプリ起動

- `command`: 実行ファイルまたはOSコマンド
- `arguments`: 文字列配列
- シェルを介さず実行する。
- 管理者権限要求を検出した場合は安全規則を適用する。

### 10.4 アプリローテーション

- Windows/Linux: Alt+TabまたはAlt+Shift+Tab
- macOS: Command+TabまたはCommand+Shift+Tab
- 状態確認はできないため `best_effort`

### 10.5 URL

- `http://` または `https://` のみ
- PC既定ブラウザの新規タブで開く

### 10.6 パス

- パスの存在を確認
- Windows: `os.startfile`
- macOS: `open`
- Linux: `xdg-open` または `gio open`

### 10.7 定型文

- PC側に保存した固定テキストだけ
- 文字間隔0–1秒
- モバイルからテキスト本文を変更できない

### 10.8 スクリーンショット

- 既定ではPraxisプロジェクト直下の `share/` へPNG保存
- アクションプリセットごとに保存先を変更可能。相対パスはPraxisプロジェクト基準
- ファイル名: `<prefix>_YYYYMMDD_HHMMSS.png`
- 優先順:
  1. Pillow ImageGrab
  2. macOS `screencapture`
  3. Linux `gnome-screenshot`
  4. Linux `scrot`
  5. ImageMagick `import`

### 10.9 録画

- 1つのグローバル録画状態をトグルする。
- カスタム `start_command` / `stop_command` を優先する。
- Linux X11でSimpleScreenRecorderがある場合、`--start-hidden --start-recording` を用いる。
- WindowsではGame BarのWin+Alt+Rをbest-effortで送る。
- macOSの標準録画は対象選択が対話的なため、カスタムコマンド未設定時は未対応。
- サーバー終了時、Praxisが開始した録画プロセスの停止を試みる。
- 外部状態を観測できない方式では `best_effort`。

### 10.10 音量

Linux優先順:

1. `wpctl`
2. `pactl`
3. `amixer`
4. メディアキー

macOS:

- AppleScript

Windows:

- メディアキーによるbest-effort

値を取得できる場合は `volume` と `muted` を返す。

### 10.11 メディア

- Linux: `playerctl play-pause` を優先
- その他: メディアキー

### 10.12 ウィンドウ

操作:

- `maximize`
- `minimize`
- `left`
- `right`

Windows:

- Win+方向キー

macOS:

- AppleScript / Accessibility

Linux X11:

- `wmctrl`、`xdotool`、またはデスクトップショートカット

Linux Wayland:

- 汎用操作を無効化

### 10.13 仮想デスクトップ

- Windows: Ctrl+Win+Left/Right
- macOS: Ctrl+Left/Right
- Linux: Ctrl+Alt+Left/Right

デスクトップ環境のショートカット設定に依存するため `best_effort`。

### 10.14 PCロック

- Windows: `LockWorkStation`
- macOS: Ctrl+Command+Q
- Linux: `loginctl lock-session`、`xdg-screensaver lock`、`gnome-screensaver-command -l`

### 10.15 登録済みスクリプト

設定:

- `command`
- `arguments`
- `working_directory`
- `shell`
- `wait`
- `timeout_seconds`

実行方式:

- `shell=false`: コマンドと引数を配列で直接実行
- `shell=true`: OSごとに安全にクォートしてシェルへ渡す
- `wait=false`: PIDを返す
- `wait=true`: 終了コードを確認する

## 11. 管理者権限コマンド

### 11.1 既定

- サーバーは通常ユーザーで実行する。
- 管理者/root起動を拒否する。
- 昇格要求のプリセット実行を拒否する。

### 11.2 二重明示

昇格コマンドを許可するには、次の両方が必要である。

1. `server.allow_privileged_scripts = true`
2. 対象プリセットの `privileged = true`

### 11.3 検出対象

- `sudo`
- `doas`
- `pkexec`
- `runas`
- PowerShell `Start-Process ... -Verb RunAs`
- AppleScript `with administrator privileges`

文字列検出は完全なサンドボックスではない。実質的な安全境界は、Praxis自身を通常ユーザーで実行し、スマートフォンから任意コマンドを登録できないことである。

## 12. 部品仕様

### 12.1 ボタン

設定:

| 項目 | 内容 |
|---|---|
| `action_preset_id` | 実行する登録済みプリセット |
| `interaction` | `tap` / `toggle` / `long_press` |
| `hold_ms` | 長押し時間 |

挙動:

- タップ: 1回実行
- トグル: 結果状態に応じてactive表示
- 長押し: 所定時間継続で1回実行
- pointer cancel / leave時は長押しをキャンセル

### 12.2 トラックパッド

設定:

| 項目 | 既定 |
|---|---:|
| `sensitivity` | 1.0 |
| `acceleration` | 0.15 |
| `scroll_sensitivity` | 1.0 |
| `tap_to_click` | true |
| `two_finger_tap_right_click` | true |
| `hold_to_drag_ms` | 320 ms |
| `rotation_degrees` | 0° |

制約:

- Pointer Eventsを使用
- 同時ポインター数は最大2
- 主操作は相対座標
- 1本指セッションと2本指セッションを分離
- 2本指操作後に1本指クリックを発火しない
- 移動量が閾値未満の場合だけタップとして判定

サーバー処理:

```text
magnitude = hypot(dx, dy)
gain = sensitivity * (1 + acceleration * min(magnitude, upper_bound))
output = clamp(input * gain)
```

異常な大値はサーバーでもクランプする。

### 12.3 キーボード

- ブラウザ標準の `textarea` を使い、iOS／Androidの標準キーボード、予測変換、英語のスライド入力を利用する
- スマートフォン側には、現在フォーカス中のセッションで入力した文字列を表示する
- 通常入力は入力イベントごとに送信し、予測変換やIMEの未確定文字はスマートフォン側だけで更新して候補確定時に一度だけ送信する
- 確定済みの連続入力は32msの末尾デバウンスで一つの編集へまとめる
- 入力途中の修正は、同じセッションで送信済みの末尾をBackspaceして差し替える
- 各編集には単調増加する状態版番号、保持する接頭辞、削除する接尾辞を付与し、サーバーの保持値と一致する場合だけ適用する
- PCへ適用した編集は `keyboard_edit_applied` で確認し、スマートフォンは4秒間確認できなければ同期セッションを終了する
- 版番号または差分が一致しない場合は、PC・スマートフォンの同時変更または古い編集として安全にリセットし、推測による上書きを行わない
- サーバーはモバイルpayloadで同期プロトコル版を通知する。更新時期がずれた場合、新クライアントは版番号のないPC応答を互換モードとして受理し、新サーバーはプロトコル宣言のない旧クライアント編集を受理する
- 確定したUnicode文字列は一時クリップボードから貼り付け、PCのキーボード配列による再解釈を避ける。改行とTabは実キーとして送る
- 入力欄のフォーカス解除、ワークスペース切り替え、画面非表示、切断時にスマートフォン側の表示内容をリセットする
- キーボード開始時はPCの選択中テキストボックスを全選択・コピーし、既存内容をスマートフォンへ同期する
- 同期取得ではPCクリップボードを一時利用して元の内容を復元し、PC側のカーソルをテキスト末尾へ置く
- 同期セッション中のPC物理キー入力を検知した場合は180msのデバウンス後に全文を再取得し、スマートフォンへ反映する
- 全文取得中または文字貼り付け中に入力先変更を検知した場合は、残りのキー操作を中断する
- PC側のマウスクリック、Tab／Esc、修飾キー付きショートカットを検知した場合は、入力先が変わったものとして同期セッションをリセットする
- 初期取得はサーバー側4秒、スマートフォン側5秒でタイムアウトし、「同期中…」を残さない
- 「再同期」で現在のPC入力欄から全文を再取得できる
- ソフトウェアキーボード表示中はVisual Viewportに合わせて表示領域を縮め、入力欄を見える位置に保つ
- `input.keyboard`、`clipboard.read`、`clipboard.write` 権限と、許可プロファイル内のキーボード部品をサーバーで検証する

### 12.4 スライダー

- 数値範囲と刻み
- `input` 中は間引いて送信
- `change` 時に最終値送信
- PCから観測値が返れば表示を更新

### 12.5 ダイヤル

- 円周上のポインター位置から角度を計算
- 値域へ線形変換
- 視覚的な円弧と数値を表示
- 操作終了時に最終値送信

### 12.6 受け渡し

表示要素は許可権限に応じて減らす。

- `clipboard.write`: PCへ送る
- `clipboard.read`: PCから取得
- `file.upload`: ファイル選択とアップロード
- `file.download`: PCファイル一覧とダウンロード

### 12.7 ジョイスティック

設定:

| 項目 | 既定 |
|---|---:|
| `deadzone` | 0.08 |
| `rate_hz` | 30 |
| `spring_return` | true |

- 円形操作領域
- 中心からの相対値を正規化
- デッドゾーン内は0
- 値をサーバーで再クランプ
- 指を離したときゼロ送信
- 最大30Hz

### 12.8 センサー

設定:

| 項目 | 既定 |
|---|---:|
| `source` | orientation |
| `rate_hz` | 30 |

利用条件:

- 端末権限 `sensor.stream`
- Secure Context
- DeviceOrientationEventまたはDeviceMotionEvent
- ブラウザ権限承認

開始は必ずユーザーが押すボタンから行う。

### 12.9 フィードバック

- 最大表示件数 `max_items`
- 実行名、結果、時刻、状態確度
- 成功、エラー、問い合わせを区別
- 接続インジケーター
- 取得状態を関連ボタン／連続値部品へ反映
- バイブレーションは能力がある場合だけ

## 13. PC能力判定

能力オブジェクト:

```json
{
  "supported": true,
  "reason": "",
  "quality": "observed"
}
```

主な能力:

- `app_launch`
- `app_rotation`
- `url_open`
- `path_open`
- `keyboard_input`
- `pointer_input`
- `screenshot`
- `screen_recording`
- `audio_control`
- `media_control`
- `window_management`
- `virtual_desktop`
- `pc_lock`
- `script_execution`
- `clipboard`
- `file_transfer`
- `joystick`
- `sensor`

判定要素:

- OS名
- `XDG_SESSION_TYPE`
- `WAYLAND_DISPLAY`
- `DISPLAY`
- `pynput` 初期化
- 外部コマンドの存在
- カスタムアクション設定

## 14. モバイル能力判定

- `window.isSecureContext`
- `navigator.clipboard`
- `DeviceOrientationEvent`
- `DeviceMotionEvent`
- `requestPermission`
- `navigator.vibrate`
- Service Worker対応
- Pointer Events
- File input

未対応時:

- `hide_unsupported_mobile_components=true`: 部品を描画しない
- false: 理由付きの無効カードを描画

## 15. 状態返却仕様

### 15.1 ActionResult

```json
{
  "request_id": "...",
  "status": "ok",
  "message": "音量を50%に設定しました。",
  "state": {
    "volume": 50,
    "muted": false
  },
  "state_quality": "observed",
  "question": null
}
```

### 15.2 status

- `ok`
- `error`
- `unsupported`
- `question`

### 15.3 question

MVPではPC側設定不足に限定する。

```json
{
  "kind": "pc_configuration",
  "field": "command",
  "action": "open_admin"
}
```

モバイルには設定フォームを出さず、「PC側で設定してください」と表示する。

## 16. WebSocket仕様

### 16.1 接続

- エンドポイント: `/ws/mobile`
- セッショントークン必須
- Origin検査
- 端末有効性確認
- 1台排他

### 16.2 モバイル→PCメッセージ

主な型:

- `action`
- `pointer_move`
- `pointer_click`
- `pointer_down`
- `pointer_up`
- `pointer_scroll`
- `profile_select`
- `clipboard_get`
- `clipboard_set`
- `sensor`
- `joystick`
- `suspend`
- `ping`

### 16.3 PC→モバイルメッセージ

- `ready`
- `action_result`
- `state`
- `clipboard_value`
- `profile_changed`
- `error`
- `pong`

### 16.4 入力安全

WebSocket終了時、理由を問わず `release_all()` を実行する。

対象:

- 左／右／中央マウスボタン
- Praxisが保持している修飾キー等

## 17. HTTP API概要

### モバイル

- `POST /api/pair`
- `POST /api/resume`
- `GET /api/bootstrap`
- `POST /api/profile`
- `POST /api/files/upload`
- `GET /api/files`
- `GET /api/files/{name}`

### PC管理

- `GET /api/admin/state`
- `PUT /api/admin/config`
- `POST /api/admin/pairing`
- `POST /api/admin/disconnect`
- `POST /api/admin/actions/{preset_id}/test`

管理APIはlocalhost以外を403とする。

## 18. ファイル転送仕様

- ファイル選択はユーザー操作による `<input type=file>`
- 最大サイズはサーバー設定
- ファイル名からディレクトリ成分とNUL文字を除去
- 許可文字外を `_` へ置換
- 同名時の上書き規則は実装側で安全な保存名へ調整
- ダウンロード対象は転送ディレクトリ直下の通常ファイル
- 解決後パスが転送ルート内であることを検証

## 19. ネットワーク経路

### 19.1 列挙

`psutil.net_if_addrs()` からIPv4を取得し、次を除外する。

- loopback
- unspecified
- multicast
- 重複アドレス

### 19.2 分類

インタフェース名のヒューリスティクス:

- `usb`, `rndis`, `iphone`, `android`, `enx`: USB
- `wi-fi`, `wifi`, `wlan`, `airport`, `en0`: Wi-Fi
- `eth`, `enp`, `eno`: Ethernet
- その他: network

分類は表示上の補助であり、通信可否の保証ではない。

### 19.3 USB

- 独自USBプロトコルではない。
- USBテザリングが作るIPインタフェースを利用する。
- OSドライバーやテザリング設定はPraxisの外部要件。

## 20. mDNS

- `zeroconf` でIPv4のHTTP/HTTPSサービスを広告
- ホスト名: `<local_hostname>.local`
- サービス型: `_http._tcp.local.` または `_https._tcp.local.`
- mDNSが利用できなくてもサーバーは起動する。
- IPアドレスをフォールバックとして提供する。

## 21. UI仕様

### 21.1 モバイルUI

- 最上部: 接続状態、ワークスペース名、必要な場合のみプロファイルボタン
- 中央: 部品グリッド
- 最下部: ワークスペースタブ
- 常設の設定ボタン、権限ボタン、切断ボタンを増やさない
- 接続トラブル時だけ再接続画面を表示
- プロファイルが1つなら切り替えボタンを無効化
- ワークスペースが1つならタブを隠す
- セーフエリア対応
- ダークモード対応
- Reduced Motion対応

### 21.2 PC管理UI

- PCでの編集を前提とする
- 接続、端末、プロファイル、アクション、設定、能力を区分
- JSONを直接編集させず、フォームで操作
- アクション種別に応じて設定フィールドを動的生成
- 保存前にクライアント側・サーバー側の両方で整合性確認
- 保存後は端末の許可範囲へ即時反映

### 21.3 操作面

- モバイルの主要操作面は44px以上
- 高頻度操作は親指で届きやすい下部へ置く
- 色だけで状態を伝えない
- タッチ操作にhoverを要求しない
- 危険操作は長押しを選択可能

## 22. 永続化

- `config.json` をUTF-8、インデント付きで保存
- 書き込みは同一ディレクトリの一時ファイルへ行う
- `fsync` 後に `os.replace` で原子的置換
- 設定更新はロック下でコピー→検証→保存
- 参照整合性が壊れた設定は保存しない

参照整合性:

- アクションID重複禁止
- プロファイルID重複禁止
- ワークスペースIDは全体で一意
- 部品IDは全体で一意
- 部品が未知のアクションを参照しない
- 端末が未知のプロファイルを参照しない
- active profileはallowed profilesに含まれる

## 23. エラー処理

### 接続

- 無効トークン: ペアリング拒否
- 無効端末秘密情報: 再認証拒否
- 無効化端末: 403
- 別端末接続中: busy
- セッション期限切れ: 再認証
- PC明示切断: 自動再接続抑制

### アクション

- 設定不足: question
- OS未対応: unsupported
- 実行失敗: error
- 成功: ok

### 入力

- 数値でない値を拒否
- 値域外をクランプ
- 未知ボタンを拒否
- 権限がなければ拒否
- 接続終了時に解放

### ファイル

- サイズ超過: 413
- 不正名: サニタイズ
- ルート外アクセス: 403/404
- 存在しないファイル: 404

## 24. 性能要件

本MVPの目標値であり、ネットワーク・PC負荷・ブラウザに依存する。

| 項目 | 目標 |
|---|---:|
| ボタン結果表示 | LAN内で通常500ms以内 |
| トラックパッドイベント | 最大60Hz相当を受信、サーバーで最新入力を処理 |
| ジョイスティック | 最大30Hz |
| センサー | 最大30Hz |
| フィードバック履歴 | 既定5件 |
| ファイル上限 | 既定100MB |
| 同時モバイル接続 | 1 |

映像ストリーミングを含まないため、帯域負荷はファイル転送時を除き小さい。

## 25. 対応方針

### Windows 11

- 主要入力とボタン機能を対象
- Game Bar、標準ショートカットに依存する機能はbest-effort
- ファイアウォール許可が必要

### macOS

- OS権限を明示的に取得した機能だけ利用
- AppleScriptとpynputを併用
- 標準画面録画の完全自動化は初期対象外

### Linux X11

- 主要対応環境
- デスクトップ環境差を能力判定と外部コマンドで吸収

### Linux Wayland

- 汎用入力注入と汎用ウィンドウ操作を無効化
- ポータルやデスクトップ固有APIは将来拡張
- コマンド実行、ファイル転送等は利用可能

## 26. 受け入れ条件

### 接続

- [x] ワンタイムQRで端末を登録できる
- [x] 同じ端末を資格情報で再開できる
- [x] 1対1排他が働く
- [x] PC側から切断できる
- [x] 切断時に押下状態を解放する

### 設定

- [x] 端末別権限を保存できる
- [x] 許可プロファイルを保存できる
- [x] active profileを保存できる
- [x] プロファイル／ワークスペース／部品を編集できる
- [x] アクションプリセットを再利用できる

### 部品

- [x] ボタン
- [x] 相対トラックパッド、最大2本指
- [x] 端末標準キーボードによる文字入力
- [x] スライダー
- [x] ダイヤル
- [x] クリップボード／ファイル受け渡し
- [x] ジョイスティック
- [x] HTTPS時センサー
- [x] フィードバック

### 安全

- [x] 管理UIはlocalhost限定
- [x] モバイルから任意コマンドを登録できない
- [x] 管理者/root起動を既定拒否
- [x] 昇格コマンドを二重明示にする
- [x] ファイルパスを制限する
- [x] 未対応機能を無効化する

### 非対象

- [x] 画面ミラーを実装しない
- [x] プロファイル自動切り替えを実装しない

## 27. 今後の候補

- Linux Wayland Remote Desktop Portalバックエンド
- macOS ScreenCaptureKitと権限診断
- Windows Core Audioによる正確な状態取得
- OSネイティブのウィンドウ列挙／状態取得
- アクションの複合マクロ
- スライダー／ダイヤルの複数出力
- ジョイスティック／センサーのUDPまたはROS 2ブリッジ
- 信頼済みローカルCAのセットアップ支援
- 設定のエクスポート／インポート
- 画面ミラーを別モジュールとして追加
- 仮想拡張ディスプレイをOS別プロジェクトとして追加
