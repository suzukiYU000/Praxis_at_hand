# AIエージェントにPraxis PCの導入を依頼する

以下の枠内を、PCのターミナルを使えるエージェントに渡してください。通常のユーザー権限で、空の作業場所を指定します。GitHubの書き込み権限やアカウントのパスワードは不要です。

## コピー用プロンプト

```text
このPCにPraxis PCのPWA版をセットアップしてください。目的は環境構築と確認までです。
サーバーの起動とスマホの登録は私が行います。

1. Git、Python 3.10以上またはuv、OSを確認してください。管理者権限を使わず、
   ツールが足りない場合は不足項目を報告してください。
2. 次の公式ブランチを新しいフォルダに取得してください。既存のフォルダを上書きしないでください。
   git clone --single-branch --branch codex/praxis-pwa https://github.com/suzukiYU000/Praxis_at_hand.git Praxis-PWA
3. Praxis-PWAでAGENTS.mdとdocs/AI_SETUP.md、docs/PWA_SUPPORT.mdを読み、
   Gitのブランチ、HEAD、未追跡ファイルを含む差分を確認してください。
   変更があれば保存したまま停止してください。
4. OSに応じて start_pwa.py --verify-only、start_pwa.py --check、再度 --verify-only を
   順に実行してください。1つでも失敗したら停止してください。
   最後にGitのHEADが同じで、差分がないことを確認してください。
5. 管理ファイル、ロック、検証値、セキュリティ設定、Git、既存の環境と端末登録は変更禁止です。
   正規スクリプトによる専用環境とキャッシュ・一時ファイルの作成だけを許可します。
   証明書や秘密鍵の操作、OS設定の変更、ポート開放、入力操作、コミット、プッシュは禁止です。
   認証情報やQR、コード、端末のIPを出力・送信しないでください。
6. OS、準備結果、警告、Gitの差分の有無、次に私が使う起動コマンドを日本語で伝えてください。
   スマホの接続とPC操作は未確認と明記してください。
```

## 確認コマンド

上のクローン先で実行します。既存のクローンを明示された場合は、最初に取得元とブランチを確認し、作業ファイルがある場合はそのまま停止します。コマンドは1行ずつ終了コードを確認してください。

```sh
cd Praxis-PWA
git branch --show-current
git rev-parse HEAD
git status --porcelain=v1 --untracked-files=all
```

| 段階 | Windows | Ubuntu |
| --- | --- | --- |
| 配布ファイルを照合 | `py -3 -B start_pwa.py --verify-only` | `python3 -B start_pwa.py --verify-only` |
| 専用環境を準備 | `py -3 -B start_pwa.py --check` | `python3 -B start_pwa.py --check` |
| 再照合 | `py -3 -B start_pwa.py --verify-only` | `python3 -B start_pwa.py --verify-only` |

Windowsで `py` がなく `python` が3.10以上の場合は `py -3` を `python` に置き換えます。uvだけがある場合は `uv run --no-project --python ">=3.10" python -B start_pwa.py --verify-only` の形式で同じ3回を実行します。uvは必要に応じてPythonを取得します。

```sh
git rev-parse HEAD
git status --porcelain=v1 --untracked-files=all
```

HEADが同一で、前後のstatus出力が空であることを確認します。表示された警告は省略せず、個人情報を除いて報告します。複数のLANアドレス、Wayland、入力ライブラリの問題は本人が起動前に確認します。

## 完了の判断

- `--verify-only` は標準ライブラリで配布時のファイルとSHA-256を比較します。依存パッケージの導入やサーバーの起動はしません。検証値自体も差し替えられ得るため、取得元とコミットも確認します。追加ファイルやGit管理外の設定は照合対象外です。
- `--check` は環境を準備し、Python、入力ライブラリ、LAN候補を確認します。終了コード0は環境準備の完了です。デスクトップやLANに警告があれば接続テストに進まず、本人に知らせます。証明書の発行、待ち受け、ペアリング、マウス操作はしません。
- ユーザーは [READMEの初回起動手順](../README.md) から続けます。PCに表示されるQRやコードはエージェントに共有する必要がありません。

## エージェントの権限

プロンプトと [AGENTS.md](../AGENTS.md) は行動指針です。利用できる場合はエージェントの権限設定でも、GitHubへの書き込み・管理者操作・既存ファイルの変更を禁止し、作業先を新しいクローンに限定してください。コードの変更が必要な場合は、導入タスクを終えてから開発作業として別に扱います。
