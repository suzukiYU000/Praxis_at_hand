# Praxis 0.1.0 試験報告書

- 試験日: 2026-07-31
- 試験対象: ZIP作成時点のソース
- 試験環境: Debian GNU/Linux 13 (trixie), x86_64
- Kernel: Linux 6.12.13
- Python: 3.13.5
- Node.js: 22.16.0
- uv: 0.10.0
- OpenSSL: 3.5.5

## 1. 結論

自動試験、構文検査、サーバー起動スモーク試験は成功した。

- Python自動テスト: **38件成功**
- Python compileall: 成功
- JavaScript構文検査: 成功
- FastAPI/Uvicorn起動: 成功
- `/api/info` HTTP応答: 成功
- 主要セキュリティヘッダー: 成功

この作成環境では、物理iPhone／Android、Windows 11、macOS、実LinuxデスクトップのGUI入力注入を確認できない。そのため、OS依存アクションは実装・能力判定・モック試験までであり、実機受け入れ試験は未実施である。

## 2. 自動試験

実行コマンド:

```bash
PYTHONPATH=src python -m pytest -q
```

結果:

```text
......................................                                   [100%]
38 passed
```

### 2.1 テスト対象

#### 設定モデルと永続化

- 初期設定に全8部品種別が含まれる
- 2つ以上の初期プロファイル
- 安定 `.local` ホスト名の生成
- 端末別設定のJSON保存／再読込
- active profileがallowed profile外の場合の拒否
- 端末ID重複の拒否
- ホスト名文字制約
- `.local` 接尾辞の正規化

#### セキュリティ

- 端末秘密情報のハッシュ／検証
- ペアリングトークンの一回使用
- 期限切れトークン
- 昇格コマンド検出
- パスが転送ルート内かの検査

#### ペアリングAPI

- 初回ペアリング
- 端末秘密情報の返却
- PC側はハッシュだけ保存
- 同じ秘密情報での再開
- 誤った秘密情報の拒否
- 手動プロファイル選択の保存
- ワンタイムQRの再利用拒否

#### 管理APIとカタログ

- 管理APIのlocalhost限定
- アクションカタログに要求アクションが含まれる
- QRコード発行
- PC能力情報返却
- CSP、Permissions-Policy、クリックジャッキング防止等のレスポンスヘッダー

#### アクション

- 必須設定不足で `question`
- PC登録済みスクリプト実行
- 管理者相当コマンドの拒否
- 安全な平坦プレースホルダー
- 属性／添字プレースホルダーの拒否
- アクション種別カタログとハンドラーの整合

#### WebSocket

- 許可済みポインター入力
- pointer down後の切断で `release_all`
- 権限なし入力の拒否
- 登録済みアクション実行と結果返送
- 同時接続1台の排他

#### ファイル転送

- アップロード
- ファイル一覧
- ダウンロード
- 権限検査
- ファイル名サニタイズ
- パストラバーサル拒否

#### ネットワーク／mDNS

- IPv4経路の選択
- mDNSパッケージがない場合の安全なフォールバック

#### 静的資産

- 管理画面とモバイル画面の配信
- JavaScriptに外部CDN／外部URL依存がない
- manifestとアイコンの配信
- 画面ミラーコードを含まない

## 3. Python構文検査

実行:

```bash
python -m compileall -q src tests
```

結果: 成功。構文エラーなし。

## 4. JavaScript構文検査

実行:

```bash
node --check src/praxis/static/mobile.js
node --check src/praxis/static/admin.js
node --check src/praxis/static/sw.js
```

結果: 3ファイルとも成功。

## 5. サーバースモーク試験

安全のため、実PCへ入力しない `--mock-input` を使用した。

起動条件:

```bash
PYTHONPATH=src python -m praxis.cli \
  --data-dir /tmp/praxis-smoke \
  --mock-input \
  --allow-elevated \
  --no-browser \
  --no-terminal-qr \
  --no-mdns \
  --port 18765
```

作成環境はroot相当で動作しているため、試験時だけ `--allow-elevated` を使用した。実利用では通常ユーザーを推奨する。

確認:

```bash
curl http://127.0.0.1:18765/api/info
```

確認項目:

- Uvicornが起動する
- FastAPIのlifespanが開始する
- `/api/info` がJSONを返す
- `/` がCSP、`X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy`、`Permissions-Policy`、`Cache-Control: no-store`を返す
- 終了時に入力解放処理を通る
- Uvicornが正常終了する

結果: 成功。

## 6. ブラウザUI試験

### 6.1 実施を試みた内容

作成環境にChromiumとPlaywrightが存在したため、ローカルサーバーへアクセスして管理画面とモバイル画面の表示確認を試みた。

### 6.2 実施できなかった理由

作成環境の管理ポリシーにChromium `URLBlocklist: ["*"]` が設定されており、ローカルURLを含むナビゲーションが `ERR_BLOCKED_BY_ADMINISTRATOR` で拒否された。

これはPraxisのHTTP応答エラーではなく、試験環境のブラウザポリシーによる制限である。

### 6.3 代替確認

- HTMLテンプレート配信の自動テスト
- CSS／JavaScriptの静的検査
- JavaScript構文検査
- 外部資産なしの検査
- HTTP APIのTestClient試験
- WebSocketのTestClient試験

### 6.4 未確認

- 実ブラウザによる視覚崩れ
- iOS Safariのsafe-area
- Android ChromeのPointer Events実挙動
- ダークモードの実画面
- PWAホーム画面追加
- 実センサー権限ダイアログ
- 実ファイルピッカー
- 実バイブレーション

## 7. OS実機試験の未実施範囲

### Windows 11

未実施:

- pynputによるマウス／キー
- Windows Firewall初回ダイアログ
- Game Bar録画
- LockWorkStation
- Win+方向キー
- iPhone USBテザリング

### macOS

未実施:

- Accessibility許可
- Screen Recording許可
- Automation許可
- AppleScript音量／ウィンドウ
- macOS USBテザリング

### Linux X11

未実施:

- 実X11カーソル移動
- 物理マウスとの共存
- `wpctl` / `pactl` / `amixer`
- `playerctl`
- `wmctrl` / `xdotool`
- SimpleScreenRecorder実録画

### Linux Wayland

未実施:

- GNOME/KDE各環境で未対応部品が意図どおり隠れること
- コマンド系機能だけが残ること

能力判定コードではWayland入力注入と汎用ウィンドウ操作を無効化する。

## 8. 端末実機試験の未実施範囲

### iPhone

- QR読取
- Safari localStorage再開
- `.local` 名前解決
- 1本指／2本指ジェスチャー
- ブラウザロック／スリープ復帰
- HTTPSセンサー権限
- ファイル送受信
- USBテザリング

### Android

- QR読取
- Chrome localStorage再開
- `.local` 名前解決可否
- 1本指／2本指ジェスチャー
- バックグラウンド復帰
- HTTPSセンサー
- RNDIS/NCM USBテザリング

実機試験は [`MANUAL_TEST_CHECKLIST.md`](MANUAL_TEST_CHECKLIST.md) に従って実施する。

## 9. CI定義

`.github/workflows/test.yml` に次のマトリクスを定義している。

| OS | Python |
|---|---|
| ubuntu-latest | 3.10 / 3.12 |
| windows-latest | 3.10 / 3.12 |
| macos-latest | 3.10 / 3.12 |

各ジョブ:

```text
uv sync
uv run pytest
uv run ruff check src tests
```

ZIP作成環境からGitHub Actionsを実行していないため、CI成功を本報告書では主張しない。

## 10. パッケージ同期に関する制約

作成環境は外部パッケージレジストリへアクセスできず、新規 `uv sync` による依存解決を完了できなかった。既に環境に存在するPython依存関係を使い、`PYTHONPATH=src` で自動試験とサーバー起動を確認した。

`pyproject.toml` には実行依存関係と開発依存関係を定義している。通常のインターネット接続環境で、次を実行する必要がある。

```bash
uv sync
```

ロックファイルは、未検証の解決結果を捏造しないため本ZIPには含めていない。初回の正常な `uv sync` 後に、利用環境で生成された `uv.lock` をバージョン管理することを推奨する。

## 11. 既知のリスク

| リスク | 対策 |
|---|---|
| HTTPが平文 | 信頼LANまたはHTTPS |
| OSショートカットが環境依存 | best-effort表示、カスタムコマンド |
| Wayland入力制限 | 機能を無効化 |
| macOS権限不足 | 能力理由と手順を文書化 |
| 録画状態を観測できない | 状態確度best_effort |
| IP変更でlocalStorageが別オリジン | `.local` 名、再ペアリング |
| `.local` が解決しないAndroid／LAN | IPフォールバック |
| 2本指終了時の左クリック誤発火 | ジェスチャー最大指数をセッション保持 |
| 通信断でドラッグが残る | 全切断経路でrelease_all |
| コマンド設定不足 | question結果でPC設定を促す |

## 12. MVP受け入れ判定

| 項目 | 判定 |
|---|---|
| 要求した構造と部品の実装 | 合格 |
| 端末別権限と設定保存 | 合格 |
| QRと記憶済み再認証 | 自動試験合格、実機未確認 |
| 1対1排他 | 自動試験合格 |
| 切断時入力解放 | 自動試験合格 |
| アクションプリセット | 自動試験合格、OS実機未確認 |
| トラックパッド2本指制限 | 実装・静的確認、実機未確認 |
| ファイル転送 | 自動試験合格、実機ピッカー未確認 |
| センサー | 能力制限実装、実機未確認 |
| UI外観 | 実装・静的確認、実ブラウザ未確認 |
| Windows/macOS/Linux実動作 | CI定義済み、実機未確認 |

本ZIPは、**実装済みMVPおよび実機検証前の開発ベースライン**として提供する。
