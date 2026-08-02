#!/usr/bin/env python3
"""Build Praxis brand variants from the canonical raster wordmark."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
BRAND_DIR = ROOT / "assets" / "brand"
STATIC_DIR = ROOT / "src" / "praxis" / "static"
SOURCE = BRAND_DIR / "praxis-logo-source.png"
WORDMARK_SIZE = (2048, 512)
LANCZOS = getattr(getattr(Image, "Resampling", Image), "LANCZOS")


def _solid_art(image: Image.Image, color: tuple[int, int, int]) -> Image.Image:
    """Turn source luminance into alpha while preserving its exact silhouette."""
    luminance = ImageOps.grayscale(image)
    alpha = luminance.point(lambda value: max(0, min(255, round((value - 8) * 255 / 247))))
    art = Image.new("RGBA", image.size, (*color, 0))
    art.putalpha(alpha)
    return art


def _content_crop(image: Image.Image, threshold: int = 16) -> Image.Image:
    alpha = image.getchannel("A")
    bounds = alpha.point(lambda value: 255 if value > threshold else 0).getbbox()
    if bounds is None:
        raise RuntimeError("ロゴの輪郭を検出できませんでした。")
    return image.crop(bounds)


def _first_glyph(wordmark: Image.Image) -> Image.Image:
    alpha = wordmark.getchannel("A")
    bounds = alpha.point(lambda value: 255 if value > 16 else 0).getbbox()
    if bounds is None:
        raise RuntimeError("ロゴの先頭文字を検出できませんでした。")
    left, top, right, bottom = bounds
    active_columns = []
    for x in range(left, right):
        column = alpha.crop((x, top, x + 1, bottom))
        active_columns.append(column.getbbox() is not None)

    run_start = None
    for offset, active in enumerate([*active_columns, False]):
        if active and run_start is None:
            run_start = offset
        elif not active and run_start is not None:
            return wordmark.crop((left + run_start, top, left + offset, bottom))
    raise RuntimeError("ロゴの先頭文字を分離できませんでした。")


def _fit(image: Image.Image, maximum: tuple[int, int]) -> Image.Image:
    scale = min(maximum[0] / image.width, maximum[1] / image.height)
    size = (round(image.width * scale), round(image.height * scale))
    return image.resize(size, LANCZOS)


def _compose(
    art: Image.Image,
    *,
    size: tuple[int, int],
    maximum: tuple[int, int],
    background: tuple[int, int, int] | None,
) -> Image.Image:
    fitted = _fit(art, maximum)
    if background is None:
        canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    else:
        canvas = Image.new("RGBA", size, (*background, 255))
    position = ((size[0] - fitted.width) // 2, (size[1] - fitted.height) // 2)
    canvas.alpha_composite(fitted, position)
    return canvas


def _save_png_webp(image: Image.Image, stem: str) -> None:
    image.save(BRAND_DIR / f"{stem}.png", optimize=True)
    image.save(BRAND_DIR / f"{stem}.webp", format="WEBP", lossless=True, method=6)


def build() -> None:
    BRAND_DIR.mkdir(parents=True, exist_ok=True)
    STATIC_DIR.mkdir(parents=True, exist_ok=True)

    source = Image.open(SOURCE).convert("RGB")
    white_art = _content_crop(_solid_art(source, (255, 255, 255)))
    black_art = _content_crop(_solid_art(source, (0, 0, 0)))

    transparent_white = _compose(
        white_art,
        size=WORDMARK_SIZE,
        maximum=(1560, 272),
        background=None,
    )
    transparent_black = _compose(
        black_art,
        size=WORDMARK_SIZE,
        maximum=(1560, 272),
        background=None,
    )
    white_on_black = _compose(
        white_art,
        size=WORDMARK_SIZE,
        maximum=(1560, 272),
        background=(0, 0, 0),
    )
    black_on_white = _compose(
        black_art,
        size=WORDMARK_SIZE,
        maximum=(1560, 272),
        background=(255, 255, 255),
    )

    _save_png_webp(transparent_white, "praxis-wordmark-white")
    _save_png_webp(transparent_black, "praxis-wordmark-black")
    _save_png_webp(white_on_black, "praxis-wordmark-white-on-black")
    _save_png_webp(black_on_white, "praxis-wordmark-black-on-white")
    white_on_black.convert("RGB").save(
        BRAND_DIR / "praxis-wordmark-white-on-black.jpg", quality=96, optimize=True
    )
    black_on_white.convert("RGB").save(
        BRAND_DIR / "praxis-wordmark-black-on-white.jpg", quality=96, optimize=True
    )

    p_white = _first_glyph(white_art)
    app_icon = _compose(
        p_white,
        size=(512, 512),
        maximum=(286, 270),
        background=(0, 0, 0),
    )
    app_icon.save(BRAND_DIR / "praxis-icon-512.png", optimize=True)
    app_icon.save(BRAND_DIR / "praxis-icon-512.webp", format="WEBP", lossless=True, method=6)
    app_icon.convert("RGB").save(
        BRAND_DIR / "praxis-icon.ico",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )

    icon_192 = app_icon.resize((192, 192), LANCZOS)
    icon_192.save(STATIC_DIR / "icon-192.png", optimize=True)
    app_icon.save(STATIC_DIR / "icon-512.png", optimize=True)
    app_icon.convert("RGB").save(
        STATIC_DIR / "favicon.ico",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48)],
    )

    static_wordmark_white = transparent_white.resize((1024, 256), LANCZOS)
    static_wordmark_black = transparent_black.resize((1024, 256), LANCZOS)
    static_wordmark_white.save(STATIC_DIR / "praxis-wordmark-white.png", optimize=True)
    static_wordmark_black.save(STATIC_DIR / "praxis-wordmark-black.png", optimize=True)

    trackpad_mark = _compose(
        _first_glyph(black_art),
        size=(512, 512),
        maximum=(330, 312),
        background=None,
    )
    trackpad_mark.save(STATIC_DIR / "praxis-trackpad-mark.png", optimize=True)


if __name__ == "__main__":
    build()
