"""Write N small, distinct, deterministic JPEGs for the Beta end-to-end suite (B-11)."""

import sys
from pathlib import Path

from PIL import Image, ImageDraw

out, count = Path(sys.argv[1]), int(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
for stale in out.glob("*.jpg"):
    stale.unlink()
for index in range(count):
    color = (30 + index * 7 % 200, 40 + index * 13 % 190, 60 + index * 29 % 180)
    image = Image.new("RGB", (320, 214), color)
    draw = ImageDraw.Draw(image)
    draw.ellipse((index % 200 + 20, 40, index % 200 + 90, 110), fill="white")
    draw.text((20, 150), f"frame {index + 1:03}", fill="white", font_size=32)
    image.save(out / f"frame-{index + 1:03}.jpg", "JPEG", quality=85)
