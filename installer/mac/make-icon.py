#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make-icon.py - macOS menu-bar template icon for the Slate tray (optional).

The Windows tray ships llama-tray.ico; macOS menu bars want a small
monochrome template PNG. install.command --with-tray calls this script with the
pinned Slate Python and writes ~/Applications/Slate/tray-icon.png. The tray
also draws the same glyph at runtime with Pillow when this file is absent, so
the icon is a build-time nicety, not a runtime dependency.

Usage:
  python make-icon.py [--out PATH] [--size 44]

No AppKit/pyobjc needed: only Pillow.
"""
import argparse
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except Exception as exc:  # pragma: no cover - depends on the environment
    raise SystemExit("Pillow is required: pip install Pillow (%s)" % exc)


def draw_icon(size=44):
    """Black-on-transparent 'L' badge; macOS renders it as a template image."""
    size = int(size)
    ink = (0, 0, 0, 255)
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    inset = max(2, size // 9)
    draw.rounded_rectangle([inset, inset, size - inset, size - inset],
                           radius=max(3, size // 5), outline=ink,
                           width=max(2, size // 11))
    try:
        font = ImageFont.load_default(size=max(10, int(size * 0.55)))
    except TypeError:  # Pillow < 10.1
        font = ImageFont.load_default()
    draw.text((size // 2, int(size * 0.53)), "L", fill=ink, font=font, anchor="mm")
    return img


def main(argv=None):
    repo = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description="Slate macOS tray template icon")
    parser.add_argument("--out", default=str(repo / "installer" / "mac"
                                             / "llama-tray-template.png"))
    parser.add_argument("--size", type=int, default=44)
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    img = draw_icon(args.size)
    img.save(out)
    print("[make-icon] %s (%dx%d)" % (out, img.width, img.height))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())