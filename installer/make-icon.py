# -*- coding: utf-8 -*-
"""
make-icon.py - рендерит llama-tray.ico (и превью PNG, если дан второй аргумент).

Дизайн совпадает с иконками в трее (llama-tray.py): тёмный скруглённый
квадрат, зелёная рамка, белая "L". Зелёная рамка = "оба сервиса работают"
(состояния в трее перекрашиваются на лету, файл .ico - статичный значок
для ярлыков).

Использование:  python make-icon.py [выход.ico] [превью.png]
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SIZES = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (20, 20), (16, 16)]


def render(size=256):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad = max(2, size // 32)
    radius = size // 9
    width = max(2, size // 26)
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad], radius=radius,
        fill=(32, 36, 43, 255), outline=(67, 209, 124, 255), width=width)
    try:
        font = ImageFont.load_default(size=int(size * 0.58))
    except TypeError:
        font = ImageFont.load_default()
    draw.text((size // 2, int(size * 0.54)), "L",
              fill=(255, 255, 255, 255), font=font, anchor="mm")
    return img


def main(argv):
    out = Path(argv[1]) if len(argv) > 1 else Path(r"C:\llama\llama-tray.ico")
    out.parent.mkdir(parents=True, exist_ok=True)
    img = render(256)
    img.save(str(out), format="ICO", sizes=SIZES)
    print("ico:", out, out.stat().st_size, "bytes")
    if len(argv) > 2:
        preview = Path(argv[2])
        img.resize((256, 256)).save(str(preview))
        print("preview:", preview)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
