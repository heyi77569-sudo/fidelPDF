"""Server-side diagonal watermark stamper preventing free screenshot abuse on locked previews."""

from __future__ import annotations

import io
from PIL import Image, ImageDraw, ImageFont


def stamp_preview_watermark(
    png_bytes: bytes,
    *,
    text: str = "FidelPDF Preview  •  Unlock to Export",
    opacity: int = 58,
) -> bytes:
    """Tile a semi-transparent diagonal watermark across a PNG preview image."""
    with Image.open(io.BytesIO(png_bytes)) as src:
        base = src.convert("RGBA")

    w, h = base.size
    diag = int((w * w + h * h) ** 0.5) + 64
    overlay = Image.new("RGBA", (diag, diag), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    font_size = max(18, min(42, int(w / 28)))
    try:
        font = ImageFont.load_default(size=font_size)
    except TypeError:
        font = ImageFont.load_default()

    bbox = draw.textbbox((0, 0), text, font=font)
    tw = max(120, bbox[2] - bbox[0])
    th = max(24, bbox[3] - bbox[1])
    step_x = int(tw * 1.45)
    step_y = int(th * 4.2)

    alpha = max(20, min(140, int(opacity)))
    fill = (100, 116, 139, alpha)
    for row_idx, y in enumerate(range(0, diag, step_y)):
        x_offset = (step_x // 2) if (row_idx % 2 == 1) else 0
        for x in range(-step_x, diag, step_x):
            draw.text((x + x_offset, y), text, fill=fill, font=font)

    rotated = overlay.rotate(30, resample=Image.Resampling.BICUBIC, expand=False)
    cx = (rotated.width - w) // 2
    cy = (rotated.height - h) // 2
    cropped = rotated.crop((cx, cy, cx + w, cy + h))

    merged = Image.alpha_composite(base, cropped).convert("RGB")
    out = io.BytesIO()
    merged.save(out, format="PNG", optimize=True)
    return out.getvalue()
