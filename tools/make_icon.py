"""生成应用图标（多尺寸 .ico，小尺寸单独简化渲染以保证清晰度）。

用法：python tools/make_icon.py
"""

from __future__ import annotations

import io
import struct
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
DOCS = ROOT / "docs"

TOP_COLOR = (78, 134, 250)
BOTTOM_COLOR = (24, 78, 200)
ACCENT = (39, 98, 233)

SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]


def _lerp(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int, int]:
    return (
        int(a[0] + (b[0] - a[0]) * t),
        int(a[1] + (b[1] - a[1]) * t),
        int(a[2] + (b[2] - a[2]) * t),
        255,
    )


def render(size: int, detailed: bool) -> Image.Image:
    """按目标尺寸直接绘制，避免大图缩小造成的模糊。"""
    sup = 4  # 超采样倍数，先画大再缩，边缘更干净
    canvas = size * sup
    s = canvas / 256.0

    img = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 渐变背景
    for y in range(canvas):
        draw.line([(0, y), (canvas, y)], fill=_lerp(TOP_COLOR, BOTTOM_COLOR, y / max(1, canvas - 1)))

    # 圆角裁切
    radius = int(58 * s)
    mask = Image.new("L", (canvas, canvas), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, canvas - 1, canvas - 1], radius=radius, fill=255)
    rounded = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    rounded.paste(img, (0, 0), mask)
    img = rounded
    draw = ImageDraw.Draw(img)

    # 所有尺寸共用同一套信封坐标，只调整线宽与投影，避免跨 DPI 视觉跳变
    front = [int(34 * s), int(68 * s), int(222 * s), int(188 * s)]
    flap = (int(128 * s), int(132 * s))
    if detailed:
        flap_w = max(1, int(10 * s))
    else:
        flap_w = max(1, int(20 * s))

    # 信封主体
    draw.rounded_rectangle(front, radius=int(16 * s), fill=(255, 255, 255, 255))

    # 信封折线
    draw.line(
        [(front[0], front[1] + int(4 * s)), flap, (front[2], front[1] + int(4 * s))],
        fill=ACCENT,
        width=flap_w,
        joint="curve",
    )

    return img.resize((size, size), Image.LANCZOS)


def write_ico(path: Path, frames: list[tuple[int, bytes]]) -> None:
    header = struct.pack("<HHH", 0, 1, len(frames))
    offset = 6 + 16 * len(frames)
    entries = b""
    payload = b""
    for size, data in frames:
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
        payload += data
    path.write_bytes(header + entries + payload)


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    DOCS.mkdir(parents=True, exist_ok=True)

    frames: list[tuple[int, bytes]] = []
    for size in SIZES:
        image = render(size, detailed=size >= 40)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", optimize=True)
        frames.append((size, buffer.getvalue()))

    ico_path = ASSETS / "LocalMail.ico"
    write_ico(ico_path, frames)
    print(f"ico written: {ico_path} ({ico_path.stat().st_size} bytes, {len(frames)} sizes)")

    render(256, detailed=True).save(DOCS / "icon-256.png")
    render(32, detailed=False).save(DOCS / "icon-32.png")
    render(16, detailed=False).save(DOCS / "icon-16.png")
    print("previews written to docs/")


if __name__ == "__main__":
    main()
