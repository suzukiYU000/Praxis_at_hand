# Praxis brand assets

`praxis-logo-source.png` を正本として、`scripts/build_brand_assets.py` から各用途の画像を生成します。
字形は再描画せず、正本の輪郭を白／黒へ着色しているため、すべてのバリエーションで同じ形状です。

| ファイル | 背景 | 用途 |
|---|---|---|
| `praxis-wordmark-white.png` / `.webp` | 透過 | 暗い背景 |
| `praxis-wordmark-black.png` / `.webp` | 透過 | 明るい背景 |
| `praxis-wordmark-white-on-black.png` / `.webp` / `.jpg` | 黒 | バナー、README |
| `praxis-wordmark-black-on-white.png` / `.webp` / `.jpg` | 白 | 印刷、文書 |
| `praxis-icon-512.png` / `.webp` | 黒 | アプリアイコン |
| `praxis-icon.ico` | 黒 | Windowsショートカット |

再生成:

```bash
python scripts/build_brand_assets.py
```
