# Praxis PC

スマホをPCのトラックパッドやキーボードとして使えるPWAです。利用する人が自分のPCで起動し、スマホのホーム画面に追加します。APKやUSB接続は不要です。

**プレビュー版 v0.5.2**　[変更履歴](https://github.com/suzukiYU000/Praxis_at_hand/blob/codex/praxis-pwa/docs/PWA_CHANGELOG.md)　Ubuntu 24.04（X11）で操作を確認しています。Windows、iPhoneのSafari、AndroidのChromeは[対応OSと検証範囲](https://github.com/suzukiYU000/Praxis_at_hand/blob/codex/praxis-pwa/docs/PWA_SUPPORT.md)をご確認ください。文章やファイルはPraxisMailで送れます。画面配信と従来の共有フォルダ機能は無効です。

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
4. 最初にカーソルが動くかを確認してください。ペアリングしたスマホにはマウス・キーボード操作、ショートカット実行、クリップボードの読み書きが許可されます。自分の端末だけを登録してください。送受信だけのスマホは下の **Invite phone** で招待できます。

## スマホで操作する

右上のPC名をタップすると **Settings** が開きます。設定画面やショートカット編集画面では、右端の余白を上下になぞると、値を変えずにスクロールできます。PCの更新後に **Update** が表示されたら、**Update → Update and restart** でスマホ側も更新します。

**Left click** と **Right click** は指を置くと押され、離すと解除されます。文章を選ぶときは先頭にカーソルを置き、**Left click** を押したまま別の指でパッドをなぞります。長い文章でも、ボタンを押している間は何度でもなぞり直せます。選び終えたら指を離し、右上の **PC名 → Copy selection** でPCのクリップボードにコピーします。

**Trackpad → Rotate 90°** で移動方向とボタンが一緒に回ります。全画面を閉じるには **Hold to exit** を1秒間長押しします。

## PraxisMailで送る

1. PCとスマホを同じ信頼できるLANにつなぎます。自分のPC宛てなら、接続済みスマホの右上の封筒を押して手順3へ進みます。
2. 別のスマホを追加する場合は、その端末でも上の手順でPCの証明書を確認・登録してください。PCのセットアップ画面で **PraxisMail → Invite phone** を押します。招待するスマホで表示されたQRを開き、名前とメール用の8桁を入力して **Join** を押します。接続画面の **Join PraxisMail only** からも参加できます。コードは1回限り、3分間有効で5回間違えると失効します。PCの操作権限は付きません。
3. 送信側の **To** からPCまたは参加中のスマホを選択します。同名のスマホは受信側の **You** に表示される末尾4文字と照合します。文章を入力するか **Choose file** で1ファイルを選んで **Send** を押します。文章はUTF-8で64 KiB、ファイルは25 MiBまでです。
4. PCの受信通知を押すと、確認画面とダウンロード先の **PraxisMail** フォルダが開きます。Windowsの確認ダイアログでは「はい」を押します。通知が消えた場合や反応しない場合は、PCのセットアップ画面で **PraxisMail → Open folder** を選べます。
   **この時点では届いたファイルはまだフォルダにありません。** 差出人と内容を確認し、**Save & show** で保存するとフォルダがもう一度開きます。文章はテキストファイルになります。同名ファイルは上書きしません。不要なら **Decline** を選びます。
5. スマホはPraxisを前面に開いたまま受け取ります。アプリ内の通知から **Save** を押し、ブラウザまたは「ファイル」のダウンロード先を確認します。自動でフォルダは開きません。保存画面が出ない場合は1分以内に **Download again** を押してください。対応端末では **Share…** で保存先を選ぶこともできます。

スマホ間の転送もこのPCを経由し、内容はPCで読み取れます。参加者には表示名と識別子が見えます。知っている相手だけを招待してください。未承認のデータはPCのメモリで最長10分間保持し、拒否・退出・サービス停止でも破棄します。ゲストは最大8台で、10分間通信がない場合か参加から1時間後に退出します。PCの **End guests** で全ゲストを切断できます。送信者・受信者ともに保存が終わるまで画面を開いてください。

## 写真アプリから共有する

PCでPraxisを起動し、スマホと同じ信頼できるLANにつないでおきます。写真やファイルは**一度に1点、25 MiBまで**です。宛先で保存を承認するまではファイルに書き込みません。

### Android

1. ChromeでPCの **Open Praxis** を開き、メニューの「ホーム画面に追加」からアプリをインストールします。すでに使っている場合は、上の手順で **Praxis PC** を更新し、一度起動します。
2. 写真アプリで1枚を開き、**共有 → Praxis PC**（または **Praxis**）を選びます。ブラウザから文章やリンクも共有できます。
3. 下書きと **To** の宛先を確認し、**Send** を押します。開くだけでは送信されません。

共有先に出ない場合は、[Chromeの共有先登録](https://developer.chrome.com/docs/capabilities/web-apis/web-share-target)に対応したアプリとしてインストールできているか確認してください。ホーム画面にショートカットを置いただけの場合は表示されません。端末に反映されるまでは **封筒 → Choose file** からも送れます。

### iPhone

**初回だけQRを1回読み取り、設定を1回ペーストします。** PCを操作するためのペアリングは不要です。先に上の手順でこのPCの証明書を確認・登録し、PCとiPhoneを同じ信頼できるLANにつないでください。

1. PCのセットアップ画面で **PraxisMail → Add iPhone shortcut** を押します。表示されたQRは3分間、1回だけ使えます。画面を他人に見せないでください。
2. iPhoneの標準カメラで読み取り、SafariでPCのアドレスを確認します。**Copy setup & download** を押し、ダウンロードを許可します。コピーに失敗した場合は **Copy setup → Download shortcut** の順に押します。
3. Safariのダウンロード一覧か「ファイル」の「ダウンロード」で、今ダウンロードした **PraxisMail.shortcut** を開きます。「ショートカットを設定」で **Paste your setup here** の入力欄を長押しし、「ペースト」で1行すべてを貼り付けて追加します。更新時は同名の旧版を置き換えます。コピーし直す場合は元のページで **Copy setup again** を押します。5分を過ぎたらPCで新しいQRを発行してください。
4. 「ショートカット」アプリで追加した **PraxisMail** をタップします。初回の通信許可は自分のPCのアドレスを確認してから許可してください。**Connected** と出れば接続成功です。この確認ではファイルは送信されません。
5. 写真を1枚開き、**共有 → PraxisMail → 宛先** を選びます。**宛先を選ぶと送信**します。受信側が保存を承認するまではファイルに書き込みません。PCでの保存は **Save & show** です。

#### 「Paste the setup copied in Safari」と表示されたら

1. Safariの元の画面で **Copy setup again** を押します。ページを閉じた場合や期限が切れた場合は、PCの **PraxisMail → Repair setup** でQRを表示し、iPhoneで読み取って **Copy setup only** を押します。新しい設定を取得すると、前のキーが失効します。
2. 元の入力画面に戻り、空欄を長押しして **ペースト → 完了** を押します。ショートカットを単独で開いた場合は接続テストです。写真の共有から開いた場合は宛先を選びます。
3. ここでのペーストは今回だけ有効です。毎回の入力を省くには、ダウンロードした **PraxisMail.shortcut** を開き、手順3の「ショートカットを設定」で同じ1行を貼り付けて旧版を置き換えます。**Copy setup only** の後でも **Save setup for future sends → Download shortcut** から入手できます。

#### 「Paste the setup from your PC」と表示されたら

旧版のiPhone内で設定の確認に失敗したときの表示です。PCを操作するための8桁の登録は不要です。PCの **PraxisMail → Repair setup** で新しいQRを表示し、手順2から修正版を追加してください。旧版と新版の両方がある場合は、新しく追加した方を開きます。

PCの **Awaiting shortcut** は起動後にまだ接続を確認できていない状態です。**Connection verified** は宛先一覧の取得が成功したこと、**Key rejected** は送信専用キーが一致しなかったことを示します。設定内容は人に送らないでください。

共有先に出ない場合は「ショートカット」でPraxisMailの詳細を開き、[「共有シートに表示」](https://support.apple.com/ja-jp/guide/shortcuts/apd163eb9f95/ios)を確認します。証明書や署名の警告が出たら続けないでください。

**権限の管理**　設定には宛先一覧の取得と送信だけを許可するキーが含まれます。コピーした内容や設定後のショートカットは共有しないでください。共通ファイルには接続先もキーも入っていません。署名時はこの共通ファイルだけを[Shortcuty](https://sign.shortcuty.app/)経由で[Appleの検証](https://support.apple.com/ja-jp/guide/shortcuts/apdf01f8c054/ios)に送りました。利用時の設定や写真はこのPCに直接送られます。

QR方式はPCごとに1つの設定を使います。未使用のQRは **Cancel QR**、発行済みのアクセスは **Revoke access** で取り消します。PCのアドレス変更や機種変更時は **Repair setup** で新しいQRを発行してください。新しい設定を取得すると以前のキーが失効します。iPhone上で古いショートカットを削除してもPC上のキーは失効しません。

<details>
<summary>従来の手動設定を使う場合</summary>

PCを操作できるペアリング済みのiPhoneで設定します。**Share from Photos → Manual shortcut setup** を開きます。ここで発行するキーはQR方式とは別です。

1. **Praxis PC → 封筒 → Share from Photos** で **Create key** を押します。以下のURLとキーはこの画面でコピーできます。キーは画面を閉じるか5分経つと再表示できません。
2. 「ショートカット」で新規作成し、名前を **PraxisMail** にします。詳細で[「共有シートに表示」](https://support.apple.com/ja-jp/guide/shortcuts/apd163eb9f95/ios)をオンにし、受け取る種類に「イメージ」「ファイル」を選びます。
3. 下の順でアクションを追加します。2つの[「URLの内容を取得」](https://support.apple.com/ja-jp/guide/shortcuts/apd58d46713f/ios)では、どちらも「ヘッダ」に名前 `X-Praxis-Key`、値に **Copy key** でコピーした文字列を入れます。

| 順番 | アクション | 入力・設定 |
| --- | --- | --- |
| 1 | URLの内容を取得 | **Copy GET URL** のURL。方法は **GET** |
| 2 | テキストを分割 | 手順1の結果を「改行」で分割 |
| 3 | リストから選択 | 手順2のリストから1件だけ選択 |
| 4 | URLの内容を取得 | **Copy POST URL** のURL。方法は **POST**、本文は「フォーム」。下記の2項目を追加 |
| 5 | 結果を表示 | 手順4の送信結果を表示 |

フォームの `to` は「テキスト」で変数 **選択した項目**、`file` は「ファイル」で変数 **ショートカットの入力** を指定します。変数名は文字として入力せず、変数の一覧から選んでください。

設定後は **写真 → 共有 → PraxisMail** を選びます。**リストで宛先を選んだ時点で送信**します。取り消したい場合は選ぶ前に閉じてください。PCで受け取る場合は **Save & show** を押します。

キーには宛先一覧の取得と送信だけが許可されます。キーを入れたショートカットを他人に共有しないでください。紛失時は **Revoke key** で無効にします。再発行すると旧キーは無効になるため、両方のヘッダを更新します。PCのIPアドレスが変わった場合は、証明書と接続先を確認し、両方のURLも更新してください。

</details>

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
