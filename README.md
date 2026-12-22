# Praxis PC

スマホをPCのトラックパッドやキーボードとして使えるPWAです。利用する人が自分のPCで起動し、スマホのホーム画面に追加します。APKやUSB接続は不要です。

**プレビュー版 v0.2.1**　[変更履歴](https://github.com/suzukiYU000/Praxis_at_hand/blob/codex/praxis-pwa/docs/PWA_CHANGELOG.md)　Ubuntu 24.04（X11）で操作を確認しています。Windows、iPhoneのSafari、AndroidのChromeは[対応OSと検証範囲](https://github.com/suzukiYU000/Praxis_at_hand/blob/codex/praxis-pwa/docs/PWA_SUPPORT.md)をご確認ください。画面配信とファイル転送は無効です。

**配布用GitHub URL**

<https://github.com/suzukiYU000/Praxis_at_hand/tree/codex/praxis-pwa>

Praxis PCを紹介するときは、このURLをそのまま送ってください。PWA版の起動ファイルと手順は `codex/praxis-pwa` ブランチにあります。

## AIエージェント用セットアッププロンプト

操作したいPCでターミナルを使えるAIエージェントに、下の枠を丸ごとコピーして渡してください。URLやフォルダ名を書き換える必要はありません。事前のダウンロードも不要です。

```text
スマホからこのPCを操作できるように、Praxis PCのPWA版をセットアップしてください。
今回は環境構築と確認までです。サーバーの起動、証明書の登録、スマホの接続は私が行います。

配布元 https://github.com/suzukiYU000/Praxis_at_hand/tree/codex/praxis-pwa

1. 一般ユーザー権限でOSを確認してください。Gitと、Python 3.10以上またはuvが必要です。
   不足があれば、システムを変更せずに必要なものを教えてください。
2. 新しい作業場所で次のコマンドを実行してください。既存のフォルダは上書きしないでください。
   git clone --single-branch --branch codex/praxis-pwa https://github.com/suzukiYU000/Praxis_at_hand.git Praxis-PWA
   cd Praxis-PWA
3. 取得元とブランチを確認し、AGENTS.md、docs/AI_SETUP.md、docs/PWA_SUPPORT.mdを読んでください。
   git rev-parse HEAD と git status --porcelain=v1 --untracked-files=all で初期状態を確認し、
   差分があれば何も直さずに停止してください。
4. Windowsは py -3 -B、Ubuntuは python3 -B を使い、次の順でスクリプトを実行してください。
   uvのみの場合は docs/AI_SETUP.md の実行方法に従ってください。
   start_pwa.py --verify-only
   start_pwa.py --check
   start_pwa.py --verify-only
   どの手順でも、コマンドが失敗したらその時点で停止して原因を報告してください。
5. 導入後に手順3のGit確認を繰り返し、HEADが同じで差分がないことを確認してください。
   OS、準備結果、警告、Gitの差分の有無、次に私が使う起動コマンドを日本語で教えてください。
   スマホの接続と実際のPC操作は未確認と明記してください。

作成してよいのは新規クローンと正規スクリプトの専用環境、キャッシュ、一時ファイルだけです。
ソース、依存関係の定義、検証値、Git設定、既存環境、端末登録、OS設定を変更しないでください。
管理者権限の使用、ポート開放、PCの入力操作、コミット、プッシュは禁止です。
秘密鍵や認証情報を読み取らず、QR画像、登録コード、端末のIPをチャットに載せないでください。
```

**AIの準備が終わったら**　下の「PCで起動」へ進んでください。もう一度クローンする必要はありません。スマホでの証明書の確認と8桁のコード入力はご本人が行います。

[AI向けの詳細手順](https://github.com/suzukiYU000/Praxis_at_hand/blob/codex/praxis-pwa/docs/AI_SETUP.md) · [対応OSと安定性](https://github.com/suzukiYU000/Praxis_at_hand/blob/codex/praxis-pwa/docs/PWA_SUPPORT.md) · [変更禁止事項](https://github.com/suzukiYU000/Praxis_at_hand/blob/codex/praxis-pwa/AGENTS.md)

## 自分で環境を準備する場合

WindowsまたはUbuntuのデスクトップで、Python 3.10以上（venvを含む）かuvを用意します。クローンする場合はGitも必要です。UbuntuではX11セッションを使ってください。最初の起動にはインターネット接続が必要です。

GitHubのPWA専用ブランチを新しいフォルダに取得します。通常の `main` は別の構成です。[ZIPでダウンロード](https://github.com/suzukiYU000/Praxis_at_hand/archive/refs/heads/codex/praxis-pwa.zip) した場合は展開し、中の `start_pwa.py` があるフォルダを開いてください。

```sh
git clone --single-branch --branch codex/praxis-pwa https://github.com/suzukiYU000/Praxis_at_hand.git Praxis-PWA
cd Praxis-PWA
```

Windowsで `py -3 start_pwa.py --check`、Ubuntuで `python3 start_pwa.py --check` を実行できます。配布ファイルの照合と依存関係の準備を行い、デスクトップとLANの状態を表示します。証明書の作成や接続の受け付けは、次の通常起動からです。

## 1　PCで起動

PCとスマホを同じ信頼できるLANか自分のテザリングにつなぎます。PCは有線でも構いません。AIに準備を任せた場合も、ここからはご本人が `Praxis-PWA` フォルダで操作してください。

| PC | 起動方法 |
| --- | --- |
| Windows | `Start-Praxis.cmd` をダブルクリック。ターミナルなら `py -3 start_pwa.py` |
| Ubuntu | `python3 start_pwa.py`。venvの作成に失敗した場合は `sudo apt install python3-venv` を実行して再試行 |
| uv導入済み | `uv run --no-project --python ">=3.10" python start_pwa.py` でも起動可能 |

起動スクリプトは必要に応じてuvを `.praxis-bootstrap` に導入し、パッケージを `.praxis-pwa-env` に用意します。Pythonにpipが同梱されていない場合は、一時フォルダでSHA-256を照合したpipを使います。管理者権限やPCの自動起動設定は不要です。セットアップ画面が自動で開かなければ、PCで [Phone setup](http://127.0.0.1:8875/setup) を開いてください。

## 2　初回だけ、スマホで証明書を確認

1. PCの **Trust this PC** のQRをスマホの標準カメラで読み、`Praxis-CA.crt` を取得します。両方のQRはPCでクリックすると拡大できます。証明書のリンクは15分間有効です。期限切れなら **New certificate QR** を選びます。
2. **このダウンロードにはHTTPを使います。** スマホの証明書詳細または信頼できるファイル検証ツールで、取得した証明書のSHA-256がPCに表示された64桁すべてと一致することを確認します。確認できない場合はインストールを中止してください。GitHubや他人から届いた証明書は使わないでください。
3. 一致したら、自分のPCの証明書だけを登録します。ルート証明書の信頼はPraxis以外の通信にも影響します。このPCの秘密鍵を厳重に保護し、使わなくなったらスマホから該当する証明書だけを削除してください。

- **iPhone** は設定で確認済みのプロファイルをインストールし、「一般 → 情報 → 証明書信頼設定」で該当するPraxis Local CAを有効にします。[Appleの案内](https://support.apple.com/ja-jp/102390)
- **Android** は設定で「証明書をインストール」を検索し、CA証明書を選んでファイルを指定します。機種や管理ポリシーによっては登録できません。[Androidの証明書管理](https://support.google.com/android/answer/2844832?hl=ja)

## 3　ホーム画面に追加して接続

1. PCの **Open Praxis** のQRを標準カメラで読み取ります。読み取れない場合は、その下の `https://…/static/add.html` を直接入力します。証明書の警告が出たら先に進まないでください。
2. [iPhoneのSafari](https://support.apple.com/ja-jp/guide/iphone/iphea86e5236/ios) は「共有 → ホーム画面に追加」、[AndroidのChrome](https://support.google.com/chrome/answer/9658361?co=GENIE.Platform%3DAndroid&hl=ja) は「メニュー → ホーム画面に追加」を選びます。
3. ブラウザのタブを閉じ、ホーム画面の **Praxis PC** を開きます。PCで **Show code** を押して、スマホに8桁を入力します。インストール用QRに操作権限は含まれません。コードは3分で期限切れになり、1回の成功または5回の失敗で無効になります。
4. 最初にカーソルが動くかを確認してください。長い文章は **Select** で範囲を選び、**Copy** でPCのクリップボードにコピーできます。ペアリングしたスマホにはマウス・キーボード操作、ショートカット実行、クリップボードの読み書きが許可されます。自分の端末だけを登録してください。

## スマホで操作する

右上のPC名をタップすると **Settings** が開きます。設定画面やショートカット編集画面では、右端の余白を上下になぞると、値を変えずにスクロールできます。PCの更新後に **Update** が表示されたら、**Update → Update and restart** でスマホ側も更新します。

**Trackpad → Rotate 90°** を押すと、カーソルの移動方向と **Click / Select / Copy** などのボタンが一緒に回ります。全画面を閉じるには **Hold to exit** を1秒間長押しします。

## ショートカットを編集する

**スマホ**では **Shortcuts → Edit**、**PC**ではセットアップ画面上部の **Edit shortcuts** を開きます。以前のスマホの選択を引き継ぐには、最初にそのスマホで **Save** を押してください。

1. 変更したいボタンを選びます。空きがあれば **＋ Add** で追加できます。6個ある場合は変えたいボタンをそのまま選んでください。
2. **Apps** からPCのアプリを検索して選びます。音量やウィンドウ操作などは **Controls** で選びます。
3. 名前欄で表示名を変更し、**← / →** で並べ替えます。**Remove** でボタンだけを外せます。
4. **Save** でこのPCに保存します。同じPCに接続したスマホで設定を共有します。スマホでボタンをタップすると、PCでアプリが開きます。

編集画面を開くたびに、Windowsのスタートメニューのショートカット（.lnk）とUbuntuのアプリメニュー（.desktop）を各OSで検索します。メニューに登録されていないアプリは候補に出ません。新しくインストールした場合は編集画面を開き直してください。候補の一覧はPCと接続中の操作権限を持つ端末で確認できます。

## 次回の起動と停止

- 同じPCで再び起動し、スマホでPraxis PCを開きます。端末の登録が残っていれば再接続できます。ブラウザのデータを消した場合は新しいコードを発行します。
- **Stop Web** で接続を切り、**Start Web** で再開します。PCのセットアップタブを閉じてもサーバーは動きます。完全に終了するには起動したターミナルで Ctrl+C を押します。
- 紛失・譲渡時は起動中のPCで **Forget phones** を選びます。すべてのスマホの登録が消え、接続が止まります。再開後は新しいコードが必要です。スマホ側の証明書は別途削除します。
- 証明書と端末情報はユーザーごとのPraxisPWAデータフォルダ（Ubuntuの既定は `~/.local/share/PraxisPWA`、Windowsは `%LOCALAPPDATA%\PraxisPWA\PraxisPWA`）に保存されます。このフォルダや秘密鍵は共有・コミットしないでください。更新する場合は停止し、作業ツリーに変更がなく、取得元とブランチが正しいことを確認してから、本人が `git pull --ff-only` 後に再起動します。ZIP版は新しいフォルダに展開します。

## 接続できない場合

- **Source check failed**　配布ファイルの欠損や変更を検出しました。元のフォルダは保存し、上のコマンドで別の空のフォルダに取得してください。セットアップ中に検証ファイルを作り直さないでください。照合は意図しない変更を検出するためのもので、発行者の電子署名は付いていません。
- **タイムアウト**　PCで `python3 start_pwa.py --list` を実行し、スマホから届くLANのIPv4を確認します。複数ある場合は停止後に `python3 start_pwa.py --address 192.168.1.20` の例を自分のアドレスに置き換えます。Windowsでは `python3` を `py -3` に読み替えてください。Wi-Fiと有線で同じネットワークを使う場合、自動選択したアドレスがスマホから届かないことがあります。
- **Cannot reach PC**　PCの起動と、スマホに登録したアドレスが現在の **Open Praxis** の表示と一致するか確認します。IPやポートが変わったら新しいQRから追加し直してください。
- **ポート使用中**　別のPraxisを停止するか、`python3 start_pwa.py --port 8975 --https-port 8980` で別ポートを指定します。PCの案内ページは `http://127.0.0.1:8975/setup` になります。
- **公共Wi-Fiやゲスト回線**　端末間の通信が遮断されることがあります。自分のテザリングに切り替えて再起動してください。ファイアウォールを調整する場合は信頼できるLANからのTCP 8875（証明書取得）と8880（HTTPS操作）に限定し、ルーターのポート転送やインターネットへの直接公開は行わないでください。
