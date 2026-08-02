<h1 align="center">
  <img src="assets/brand/praxis-wordmark-white-on-black.png" width="720" alt="Praxis">
</h1>

<p align="center">
  <strong>スマートフォンを、PCのためのコントロールサーフェスへ。</strong>
</p>

<p align="center">
  QRコードでつないで、ボタン、トラックパッド、ダイヤル、センサーを<br>
  手元のブラウザから自在に操作できるローカルファースト・ツールです。
</p>

<p align="center">
  <code>v0.1.0 MVP</code>&nbsp;&nbsp;·&nbsp;&nbsp;
  <code>Local first</code>&nbsp;&nbsp;·&nbsp;&nbsp;
  <code>Browser only</code>&nbsp;&nbsp;·&nbsp;&nbsp;
  <code>MIT</code>
</p>

<p align="center">
  <a href="#クイックスタート">クイックスタート</a>&nbsp;&nbsp;·&nbsp;&nbsp;
  <a href="#機能">機能</a>&nbsp;&nbsp;·&nbsp;&nbsp;
  <a href="#対応環境">対応環境</a>&nbsp;&nbsp;·&nbsp;&nbsp;
  <a href="#ドキュメント">ドキュメント</a>
</p>

---

<table>
  <tr>
    <td align="center" width="33%">
      <strong>🔒 ローカル完結</strong><br>
      <sub>クラウド中継、外部API、外部CDNを使わず、手元のネットワーク内で動作します。</sub>
    </td>
    <td align="center" width="33%">
      <strong>📱 ブラウザだけ</strong><br>
      <sub>スマートフォンへのアプリ導入は不要。iOS SafariとAndroid Chromeに対応します。</sub>
    </td>
    <td align="center" width="33%">
      <strong>🧩 自由に組み立て</strong><br>
      <sub>用途ごとにワークスペースと操作部品を配置し、自分専用の操作面を作れます。</sub>
    </td>
  </tr>
</table>

> [!NOTE]
> Praxisは画面ミラーや仮想拡張ディスプレイではありません。スマートフォンを、PC操作に特化した1対1のコントロールサーフェスとして使う **0.1.0 MVP** です。

## クイックスタート

### 1. プロジェクトを開く

```bash
cd Praxis_at_hand
```

### 2. デスクトップアイコンを作る

```bash
python setup_desktop.py
```

必要な環境の準備も同時に行います。Linuxで `python` がない場合は `python3`、Windowsの
Python Launcherを使う場合は `py -3` へ読み替えてください。

### 3. 接続する

デスクトップの **Praxis** アイコンを開き、PC編集画面に表示されたQRコードをスマートフォンで
読み取ります。スマートフォン側はSafariまたはChromeだけで利用できます。

> [!TIP]
> アイコンを作らず起動する場合は、Linux／macOSで `./scripts/run.sh`、Windows PowerShellで
> `./scripts/run.ps1` を実行します。ファイアウォール設定を含む詳しい手順は
> [詳しいセットアップ](#詳しいセットアップ)を参照してください。

## ガイド

| やりたいこと | 読む場所 |
|---|---|
| 使える操作を確認する | [機能](#機能) |
| OS・ブラウザごとの制約を確認する | [対応環境](#対応環境) / [`docs/COMPATIBILITY.md`](docs/COMPATIBILITY.md) |
| Wi-Fi・Ethernet・USBで接続する | [ネットワーク接続](#ネットワーク接続) |
| 再ペアリングを減らす | [安定ホスト名と再接続](#安定ホスト名と再接続) |
| HTTPSと権限の条件を確認する | [HTTPSとブラウザの制約](#httpsとブラウザの制約) |
| 安全性を確認する | [セキュリティ](#セキュリティ) / [`docs/SECURITY.md`](docs/SECURITY.md) |
| 開発・テストを始める | [開発](#開発) |

---

## 仕組み

Praxisは「モード」ではなく、次の階層で構成します。

```text
端末
└── 許可されたプロファイル
    └── ワークスペース
        └── 部品
            └── 登録済みアクションプリセット
```

- **プロファイル**: 用途ごとのまとまり。例: デスクトップ、ユーティリティ、プレゼン、研究実験。
- **ワークスペース**: スマートフォン下部のタブで手動切り替えする画面。
- **部品**: ボタン、トラックパッド、スライダー、ダイヤル、受け渡し、ジョイスティック、センサー、フィードバック。
- **アクションプリセット**: PC側で一度登録し、複数のボタン／スライダー／ダイヤルから再利用する処理。
- **端末設定**: 端末名、権限、利用可能プロファイル、最後に選択したプロファイルをPC側に保存。

プロファイルの自動切り替えは行いません。スマートフォンから明示的に手動選択します。

## 機能

### 接続とペアリング

- PC編集画面からワンタイム接続パスワード入りQRコードを発行
- 有効なQRコードを読み取った端末だけをPC側に登録・再認証
- 端末秘密情報をブラウザ内に保存し、最終QR認証から1時間以内のリロードでは端末確認を省略
- 同時接続は1台のみ
- 登録端末は複数保持可能
- PC側／スマートフォン側のどちらからでも切断可能
- ブラウザを閉じる、ロックする、スリープする場合は一時切断
- 同じページの一時切断は期限付きセッション、1時間以内のリロードは記憶済み端末情報で再接続
- 通信切断時に、押下中のマウスボタンとキーをPC側で必ず解放
- Wi-Fi、Ethernet、USBテザリングで作られたネットワーク経路を列挙
- 安定した `<端末名>.local` ホスト名をmDNSで広告し、IPアドレス変更の影響を低減

### PC編集画面

PCの `http://127.0.0.1:8765/admin` から次を編集できます。

- 接続用QRコードの発行
- QRコードへ載せる `.local` 名／Wi-Fi／USB／Ethernetアドレスの選択
- ペアリング済み端末の名前、有効／無効、権限、許可プロファイル、既定プロファイル
- プロファイル、ワークスペース、部品の追加・削除・並べ替え・編集
- スマホ比率の模擬画面で、部品をドラッグ＆ドロップして並べ替え／別画面へ移動
- `local_assets/icons/` の検証済み画像を、固定サイズの角丸アイコンとして選択
- アクションプリセットの登録、編集、無効化、テスト実行
- ボタン編集からローカル `.sh` を直接選び、アクションプリセットを自動作成
- 保存前のプロファイル／アクション等の変更を、直前の保存状態へ一括で戻す
- サーバー名、安定ホスト名、転送先、アップロード上限、セッション期間
- PC能力判定結果と未対応理由
- 現在接続中の端末の切断

PC編集画面はlocalhostからだけ利用できます。スマートフォンやLAN上の別PCからは開けません。

ユーザー固有の画像とスクリプトは `local_assets/icons/` と `local_assets/scripts/` に置きます。
両フォルダの中身はGit対象外です。画像はPNG、JPEG、WebPの2MB以下かつ32〜2048pxだけを
候補に表示し、スマートフォンでは48pxの角丸マスクへ収めます。Linuxの `.sh` は
ボタン編集の「ローカルスクリプトから追加」または「登録済みスクリプトを実行」で選択できます。
「端末を開いて対話実行」を有効にするとDocker等のTTYを必要とする処理にも利用できます。
表示名と端末設定を `.sh` 内へ記述する方法は [`local_assets/README.md`](local_assets/README.md) を参照してください。

### ボタン部品

登録可能な初期アクションは次のとおりです。

| アクション | 実装 |
|---|---|
| アプリを起動 | PC内のアプリ候補、または実行コマンド＋引数 |
| 起動済みアプリを変更 | 次／前へローテーション |
| URLを開く | `http://` / `https://` |
| ファイル／フォルダを開く | OS既定アプリで開く |
| 定型文を入力 | PC側に登録済みの固定テキストのみ |
| スクリーンショット | 既定でPraxisの `share/` へ保存。プリセットごとに変更可能 |
| 画面録画 | 開始／停止トグル、標準手段またはカスタムコマンド |
| 音量変更 | 増減値 |
| 音量設定 | スライダー／ダイヤルから0–100% |
| ミュート | トグル |
| メディア | 再生／一時停止 |
| ウィンドウ | 最大化、最小化、左配置、右配置 |
| 仮想デスクトップ | 前／次（末尾と先頭を循環） |
| PCロック | 長押し向け |
| 登録済みスクリプト | Linux `.sh` 選択、端末での対話実行、コマンド、引数、作業ディレクトリ、待機有無 |

ボタンの操作形式は部品ごとに保存できます。

- タップ
- トグル
- 長押し

長押し時間もPC側で設定できます。

### PC状態と問い合わせ

アクション実行結果はスマートフォンへ返送されます。

- 成功
- エラー
- このPC／ブラウザでは未対応
- PC側の設定不足に対する問い合わせ

状態には確度を付けます。

- `observed`: OSやコマンドから観測した状態
- `assumed`: 指示値から推定した状態
- `best_effort`: 操作は送ったが、実際のOS状態を完全には確認できない
- `unknown`: 状態を判定できない

例:

- Linuxで `wpctl` がある場合、音量とミュート状態を再取得
- 録画ボタンの開始／停止状態を返送
- URL未設定の場合、スマートフォンに「PC側で設定してください」と返す
- 未対応のWaylandウィンドウ操作はスマートフォンに表示しない、または理由付きで無効表示

### トラックパッド部品

- 相対カーソル移動
- 1本指タップ: 左クリック
- 1本指長押し: 左ボタンを押したドラッグ
- 2本指移動: スクロール
- 2本指タップ: 右クリック
- 最大2本指まで
- 感度、加速、スクロール感度、長押し時間、移動の補間時間をPC側で設定
- 補間は先頭の移動を即時送信し、残りを短い2段階に分割（初期値8ms、0で無効）
- 移動イベントが24ms以上途切れた場合は直前速度を使い、最大96msの減衰付き慣性で補完
- 操作方向を0°、90°、180°、270°から設定し、端末側でも90°ずつ切り替え
- 最大化すると画面の全幅・全高を使う長方形の操作面
- 通信切断時の押下解除
- 物理マウスと同じOSカーソルを共用

スマートフォンからPCへ任意文字を入力するキーボードモードは実装していません。固定テキストだけをアクションプリセットとしてPC側で登録できます。

### スライダー／ダイヤル部品

- 最小値、最大値、刻み、初期値
- ドラッグ中の送信を間引くスロットリング
- アクションプリセットへ `{value}` を渡す
- 初期プリセットではPC音量を0–100%で操作
- 実行後に観測値が取得できた場合は表示値へ反映
- 連続操作では古い応答を破棄し、正の音量へ変更した場合はミュートを解除
- 触覚フィードバックの値間隔と周波数上限を部品ごとに設定（0–20 Hz、初期値8 Hz。iOS Safariのネイティブswitch方式では操作単位）

### クリップボード／ファイル受け渡し部品

- スマートフォンの入力欄からPCクリップボードへ送信
- PCクリップボードをスマートフォンへ取得
- 取得した文字列を、対応ブラウザではスマートフォンのシステムクリップボードへコピー
- 対応しない場合は画面上の入力欄から手動コピー
- スマートフォンで選択したファイルをPCへアップロード
- 送信完了時に、PC上の絶対保存先をスマートフォンへ表示
- Praxisの `share/` にあるファイルをスマートフォンへダウンロード
- ファイル名サニタイズ、`share/` 外へのパストラバーサル防止、アップロードサイズ制限

ブラウザの自動クリップボードAPIはHTTPSが必要です。HTTP接続時も、画面内の入力欄と送受信ボタンは使えます。
LinuxのPCクリップボード連携には、Waylandでは `wl-clipboard`、X11では
`xclip` / `xsel` など、`pyperclip` が利用できるバックエンドが必要です。見つからない場合は
クリップボード操作だけを理由付きで無効化し、ファイル送受信は引き続き利用できます。

### センサー／ジョイスティック部品

**ジョイスティック**

- 2軸相対値 `x`, `y` を `[-1, 1]` で送信
- デッドゾーン
- 最大30 Hz
- 指を離すとゼロへ戻す
- マウスポインターへ直接割り当て可能（最大速度と加速カーブを設定）
- PC側で設定した登録済みスクリプトへ値を渡せる

**端末センサー**

- 端末姿勢 `alpha`, `beta`, `gamma`
- 最大30 Hz
- PC側のセンサー権限が必要
- HTTPSかつブラウザAPI対応時だけ利用可能
- iOS系ブラウザでは、開始ボタンを押したユーザー操作からセンサー権限を要求
- 条件を満たさない場合は部品を非表示、または理由付きで無効化

### フィードバック部品

- 最近の実行結果
- 成功／失敗／問い合わせ
- 実行時刻
- 状態確度
- 録画、ミュート、音量などの状態反映
- 対応ブラウザでは短い触覚フィードバック（標準Vibration APIを優先）
- `prefers-reduced-motion` を尊重

iOS Safariでは、ネイティブのHTML switchを実際のタップ対象にするフォールバックを
利用します。ボタン、スライダー、ダイヤルには透明なswitchを重ね、指からの直接操作を
保ったまま各ジェスチャーを処理します。トラックパッドは移動イベントの頻度を優先し、
このオーバーレイを使用しません。Safariの公開Web APIでは
ドラッグ中の任意パターンによる連続振動はできないため、この方式では操作単位の振動です。
ブラウザのバージョン文字列では制限せず、Apple製タッチ端末で有効化します。
触覚処理は独立アダプターに分離しているため、将来Safariへ正式APIが追加された場合は
画面ロジックを変更せず差し替えられます。

## 対応環境

### PC

- Windows 11
- Ubuntu 20.04 / 22.04 / 24.04
- その他のLinuxディストリビューション
- macOS

### スマートフォン

- iPhone / iOS Safari
- Android / Chrome系ブラウザ

全機能が全OS・全ディスプレイサーバーで同一に動くわけではありません。Praxisは起動時にPC能力を検査し、スマートフォン側でもブラウザ能力を検査します。対応しない機能は実行できない状態にします。詳細は [`docs/COMPATIBILITY.md`](docs/COMPATIBILITY.md) を参照してください。

## 必要条件

### 共通

- Python 3.10以上
- `uv`
- PCとスマートフォンが相互通信できる同一ネットワーク
- PCのファイアウォールで選択ポートへのプライベートネットワーク通信を許可

### LinuxでPC操作を行う場合

- X11セッションを推奨
- `pynput` が接続できる `DISPLAY`
- 機能に応じた任意コマンド
  - 音量: `wpctl`、`pactl`、または `amixer`
  - クリップボード: Waylandは `wl-copy` / `wl-paste`、X11は `xclip` / `xsel`
  - メディア: `playerctl`
  - ウィンドウ: `wmctrl`、`xdotool`
  - スクリーンショット: `gnome-screenshot`、`scrot`、ImageMagick `import`
  - 録画: `simplescreenrecorder`、または独自の開始／停止コマンド

Waylandでは一般プロセスによるグローバル入力注入や汎用ウィンドウ操作が制限されるため、該当機能を無効化します。ボタンによるURL／パス／スクリプト実行、ファイル転送など、入力注入を必要としない機能は利用できます。

### macOS

初回利用時に、実行したPython／ターミナルへ次のOS権限が必要になる場合があります。

- アクセシビリティ: マウス、キー、ウィンドウ操作
- 画面収録: スクリーンショット
- オートメーション: AppleScriptによる音量・ウィンドウ操作

### Windows 11

- Windows Defender Firewallのプライベートネットワーク許可
- USBテザリングをiPhoneから利用する場合は、OS側にApple DevicesまたはiTunes由来のドライバーが必要
- Game Barが無効な環境では標準の録画トグルが動かないため、カスタム録画コマンドを設定

## 詳しいセットアップ

### ZIPを展開

```bash
cd Praxis_at_hand
```

### 初回セットアップ

Python 3.10以上を用意し、次を実行します。

```bash
python setup.py
```

`uv` がPATHにない場合は、システム領域を変更せず、プロジェクト内の
`.praxis-bootstrap/` へ自動導入してから実行用依存関係を同期します。初回の自動導入時だけ
インターネット接続が必要です。Linuxで `python` コマンドがない場合は `python3 setup.py`、
WindowsでPython Launcherを使う場合は `py -3 setup.py` を実行してください。

テスト・Lint用の開発依存関係も同期する場合:

```bash
python setup.py --dev
```

WindowsまたはLinuxのファイアウォールへ永続的な受信許可を追加する場合は、次を実行します。
Praxisが起動中でも既存環境を再同期せず設定できます。通常のセットアップではOS設定を変更せず、
`--firewall` を指定した場合だけ設定します。

```bash
python setup.py --firewall
```

WindowsではUAC確認後、PraxisのPython実行ファイルに限り、全ネットワークプロファイルで
`LocalSubnet` からTCP 8765番への通信を許可します。Linuxでは `ufw` または稼働中の
`firewalld` を検出し、現在検出できるローカルIPv4サブネットだけを永続許可します。
別ポートで起動する場合は、たとえば `python setup.py --firewall --port 9000` と指定してください。
macOSおよびその他のファイアウォールは自動設定対象外です。

### 起動

Linux / macOS:

```bash
./scripts/run.sh
```

Windows PowerShell:

```powershell
./scripts/run.ps1
```

または直接:

```bash
uv run --no-dev praxis
```

### デスクトップショートカット

WindowsとLinuxで共通のセットアップを使用できます。OSを自動判定し、Linuxでは
`Praxis.desktop`、Windowsでは `Praxis.lnk` を現在ユーザーのデスクトップへ作成します。
このコマンドだけを実行した場合も、先に `setup.py` を呼び出して必要な環境を自動準備します。

```bash
python setup_desktop.py
```

作成先だけを確認する場合と削除する場合:

```bash
python setup_desktop.py --dry-run
python setup_desktop.py --remove
```

すでに `setup.py` を実行済みで再同期を省略したい場合は、
`python setup_desktop.py --skip-setup` を使用できます。

ショートカットは既存の `scripts/run.sh` または `scripts/run.ps1` を使うため、起動後にPC編集画面が
既定ブラウザで開きます。準備済みの `.venv` からPraxisを直接起動し、依存定義が更新された場合や
実行環境がない場合だけ自動セットアップします。普段のアイコン起動でUVの同期処理は走りません。
再実行すると同じショートカットを更新します。

既定では次が起動します。

- PC編集画面: `http://127.0.0.1:8765/admin`
- スマートフォン待受: PCのLANアドレスのポート `8765`
- 端末に初回QRコードを表示
- PC既定ブラウザで編集画面を開く

### QR認証とペアリング

1. PC編集画面の「接続」セクションを開く。
2. QRコードへ載せる接続経路を選ぶ。
3. 自動表示されたワンタイム接続パスワード入りQRコードをiPhoneまたはAndroidで読み取る。
4. 端末名を確認して登録する。
5. PC編集画面で端末権限と利用可能プロファイルを調整する。

QRコードは10分ごとに自動更新されます。更新直前にカメラで認識した場合に備え、直前のQRリンクも更新後10分間だけ接続に使用できます。

初回接続にはQRコードが必要です。登録済みブラウザは、最後のQR認証または復帰から1時間以内なら
リロード後も記憶済み端末情報で復帰できます。1時間を超えた場合は新しいQRコードが必要です。
IPアドレスや通常URLを未登録端末の検索バーへ入力しただけでは接続できません。

## ネットワーク接続

PraxisはUSB機器を直接制御する独自プロトコルを実装していません。USBテザリングによって作られるIPネットワークを、Wi-Fiと同様のローカルネットワーク経路として使用します。

PC編集画面は、稼働中のIPv4インターフェースをWi-Fi、Ethernet、USB、VPN、仮想ネットワーク等に分類して表示します。スマートフォンから到達できる経路を選ぶとQRコードが自動更新されます。接続後は、候補として選んだ経路とは別に、WebSocketが実際に使用している接続元とPC側経路を表示します。

Wi-FiとEthernetが同じサブネットへ同時接続されている場合、PraxisはOSの経路metricを確認し、
返信に使われる優先経路を既定候補にします。競合する経路を手動選択した場合はPC編集画面に
警告を表示します。経路の混在を完全に避けるには、使用しない側の接続を切断してください。

### Wi-Fi

- PCとスマートフォンを同じ家庭用Wi-Fiへ接続
- ゲストWi-FiやAPアイソレーションが有効なSSIDは避ける
- PC編集画面で `wifi` と判定されたアドレスを選択

### Ethernet／VPN

- スマートフォンから到達できる同一LANのEthernetアドレスも選択可能
- Tailscale、WireGuard、一般的なTUN/TAPインターフェースは `vpn` と表示
- VPN経由では、スマートフォン側にも同じVPN構成とPCへの到達許可が必要
- Docker、VMware等の仮想ネットワークは候補に表示されるが、通常はスマートフォンから直接到達できない

### iPhoneのUSBテザリング

1. iPhoneのインターネット共有を有効にする。
2. USBケーブルでPCへ接続する。
3. iPhoneに「このコンピュータを信頼しますか」が出たら信頼する。
4. PC編集画面で `usb` と判定されたアドレスを選択する。
5. 自動更新されたQRコードを読み取る。

### AndroidのUSBテザリング

1. AndroidのUSBテザリングを有効にする。
2. PC編集画面で `usb` と判定されたRNDIS/NCM系アドレスを選択する。
3. 自動更新されたQRコードを読み取る。

USB接続であっても、通信方式はHTTP/WebSocket over IPです。

## 安定ホスト名と再接続

ブラウザに保存される端末資格情報は、Webのオリジン単位で管理されます。QRコードへ毎回異なるIPアドレスを載せると、ブラウザからは別サイトとみなされ、記憶済み端末を再利用できない場合があります。

Praxisは初回起動時に次のような安定名を生成します。

```text
praxis-a1b2c3d4.local
```

PC編集画面からこの名前をQRコードへ使用すると、IP変更後も同じオリジンを維持しやすくなります。mDNSが名前解決できない端末・ネットワークでは、検出済みIPアドレスへ切り替えてください。この場合、IP変更後は再ペアリングが必要になることがあります。

ホスト名の変更はサーバー再起動後に有効になります。

## HTTPSとブラウザの制約

HTTPでも次の中核機能は利用できます。

- QRペアリング
- ボタン
- トラックパッド
- スライダー／ダイヤル
- ジョイスティック
- 手動のクリップボード受け渡し
- ファイル送受信
- フィードバック

次はHTTPSが必要です。

- `navigator.clipboard` によるスマートフォン側システムクリップボードの自動読み書き
- DeviceOrientation / DeviceMotionによる端末センサー
- Service WorkerによるPWAキャッシュ

既存の証明書と秘密鍵がある場合:

```bash
uv run --no-dev praxis \
  --https-cert /path/to/cert.pem \
  --https-key /path/to/key.pem
```

証明書は、スマートフォンからアクセスする `.local` 名またはIPアドレスをSubject Alternative Nameに含み、スマートフォン側で信頼されている必要があります。自己署名証明書の警告を無視しただけでは、一部APIがSecure Contextとして許可されない場合があります。

## 起動オプション

```text
--host ADDRESS             待受アドレス。既定 0.0.0.0
--port PORT                待受ポート。既定 8765
--advertise-host HOST      QRコードへ載せる既定アドレス
--data-dir PATH            設定データ保存先
--https-cert PATH          HTTPS証明書
--https-key PATH           HTTPS秘密鍵
--mock-input               実PC入力を行わない安全なテストモード
--allow-elevated           管理者/root起動を明示許可
--no-browser               PC編集画面を自動で開かない
--no-terminal-qr           端末にQRコードを表示しない
--no-mdns                  .local名の広告を無効にする
```

通常は管理者/rootで起動しないでください。Praxisは安全のため、既定で管理者/root起動を拒否します。

## 設定とデータ

設定の既定保存先は `platformdirs` が決定するユーザーデータディレクトリです。

例:

- Windows: ユーザーのLocal AppData配下
- macOS: `~/Library/Application Support/Praxis`
- Linux: `~/.local/share/Praxis`

主な内容:

```text
config.json       端末、権限、プロファイル、部品、アクションプリセット
```

スマートフォンから受信したファイルとスクリーンショットは、既定でPraxisプロジェクト直下の
`share/` に保存します。スクリーンショットはアクションプリセットの「スクリーンショット保存先」で
別の相対パスまたは絶対パスへ変更できます。旧既定値 `transfers` は起動時に `share` へ自動移行します。

設定ファイルは一時ファイルへ書き込み後、原子的に置換します。

独立した試験環境で起動する例:

```bash
uv run --no-dev praxis --data-dir ./.praxis-test --mock-input
```

## セキュリティ

Praxisは、信頼できる家庭内LAN、個人用テザリング、または閉じた実験用ネットワークを対象にしています。

- PC編集APIはlocalhost限定
- QRトークンは1回使用、期限付き
- ペアリング後は高エントロピー端末秘密情報を発行
- PCには秘密情報のSHA-256ハッシュだけを保存
- セッションは期限付きメモリトークン
- 端末ごとに権限とプロファイルを制限
- スマートフォンから任意コマンド文字列を送れない
- PC側で登録済みのアクションIDだけ実行
- 管理者/root起動を既定拒否
- `sudo`、`doas`、`pkexec`、`runas`等を含む昇格コマンドを既定拒否
- 管理者相当コマンドはサーバー設定とプリセット設定の両方で明示許可した場合だけ通す
- ファイル転送先を固定し、パストラバーサルを拒否
- WebSocket切断時に入力を解放

ただし、**HTTP接続は通信を暗号化しません**。同一LAN上の攻撃者による盗聴・改ざんを防ぐ必要がある環境では、信頼済みHTTPS証明書を使用してください。詳細は [`docs/SECURITY.md`](docs/SECURITY.md) を参照してください。

## 動作確認

このZIP作成時に、次を実行しています。

```bash
PYTHONPATH=src python -m pytest -q
python -m compileall -q src tests
node --check src/praxis/static/mobile.js
node --check src/praxis/static/admin.js
node --check src/praxis/static/sw.js
```

結果:

- Python自動テスト: **51件成功、1件スキップ**（Node.js未導入環境のJavaScript構文試験）
- Python構文コンパイル: 成功
- JavaScript構文検査: 成功
- FastAPI/Uvicornの起動・終了と `/api/info` 応答: 成功
- CSP、Permissions-Policy等の主要セキュリティヘッダー: 成功

物理iPhone／Android、Windows、macOS、実Linuxデスクトップでの入力注入は、この作成環境では実機確認していません。GitHub ActionsにはUbuntu／Windows／macOS、Python 3.10／3.12のテストマトリクスを含めていますが、そのCI実行結果は本ZIPには含まれません。詳細は [`docs/TEST_REPORT.md`](docs/TEST_REPORT.md) を参照してください。

## 開発

### テスト

```bash
uv run pytest
```

### 擬似スマホ信号試験

実PCを操作せず、ループバック上でペアリング、WebSocket接続、ポインター、クリック、スクロール、登録済みアクションを一括検証します。

```bash
uv run --no-dev python scripts/simulate_mobile.py
```

### 静的検査

```bash
uv run ruff check src tests
```

### 安全な起動確認

```bash
uv run --no-dev praxis \
  --data-dir ./.praxis-test \
  --mock-input \
  --no-browser \
  --no-mdns
```

### ディレクトリ構成

```text
src/praxis/
  app.py              FastAPI、API、WebSocket、接続排他
  actions.py          OSアクション実行と状態返却
  capabilities.py     OS／セッション能力判定
  catalog.py          アクション種別カタログ
  config_store.py     JSON永続化
  input_backend.py    実入力／モック入力
  mdns.py             .localホスト名広告
  models.py           設定モデルと参照整合性
  network.py          Wi-Fi／USB等のIPv4列挙
  security.py         トークン、セッション、昇格判定
  seed.py             初期プロファイル
  static/             外部依存なしのCSS／JavaScript
  templates/          PC／スマートフォン画面

tests/                自動テスト
```

## ドキュメント

- [`SPECIFICATION.md`](SPECIFICATION.md): 機能・データ・通信仕様
- [`DESIGN.md`](DESIGN.md): UI設計原則とデザイントークン
- [`docs/COMPATIBILITY.md`](docs/COMPATIBILITY.md): OS／ブラウザ対応と制約
- [`docs/SECURITY.md`](docs/SECURITY.md): 脅威モデルと安全境界
- [`docs/TEST_REPORT.md`](docs/TEST_REPORT.md): 実施した試験と未検証範囲
- [`docs/MANUAL_TEST_CHECKLIST.md`](docs/MANUAL_TEST_CHECKLIST.md): 実機試験手順

## ライセンス

MIT License。詳細は [`LICENSE`](LICENSE) を参照してください。
