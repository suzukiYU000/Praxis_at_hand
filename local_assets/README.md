# Local assets

`icons/` にはボタン用の PNG、JPEG、WebP 画像を、`scripts/` にはLinuxで実行する
`.sh` ファイルを置きます。両フォルダのユーザーファイルは `.gitignore` の対象です。

画像は2MB以下、32〜2048pxで用意してください。Praxisは正方形の角丸マスク内へ
表示するため、元画像の縦横比や余白が違っても画面レイアウトは崩れません。

`.sh` の先頭30行には、ボタン候補の表示名と端末設定を任意で指定できます。

```bash
# praxis-name: Feeling Docker + cm
# praxis-run-in-terminal: true
# praxis-keep-terminal-open: true
```

PC編集画面でボタンを追加・編集すると、「ローカルスクリプトから追加」に表示されます。
選択すると再利用可能なアクションプリセットが自動作成されます。
