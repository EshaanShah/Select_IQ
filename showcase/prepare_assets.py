"""Small copies of gallery photos and the QR code for the showcase video and poster.

Output contains photographs: keep it outside the repository.

    backend/.venv/bin/python showcase/prepare_assets.py --galleries ~/Downloads/sample-galleries --out <private>
"""

import argparse
import json
from pathlib import Path

import cv2
import segno
from PIL import Image, ImageOps

here = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--galleries", type=Path, required=True)
parser.add_argument("--out", type=Path, required=True)
args = parser.parse_args()
facts = json.loads((here / "facts.json").read_text())

catalog = {}
for folder in sorted(path for path in args.galleries.iterdir() if path.is_dir()):
    catalog[folder.name] = []
    for source in sorted(folder.iterdir()):
        if source.suffix.lower() not in (".jpg", ".jpeg") or source.name.startswith("."):
            continue
        catalog[folder.name].append(source.name)
        # Only the gallery used for the demo cull is shown large.
        for kind, size in (("small", 420), ("print", 900), ("large", 1600)):
            target = args.out / kind / folder.name / source.name
            if target.exists() or (kind != "small" and folder.name != "lethal-shooter"):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(source) as photo:
                photo.draft("RGB", (size * 2, size * 2))
                photo = ImageOps.exif_transpose(photo)
                photo.thumbnail((size, size))
                photo.convert("RGB").save(target, quality=88)  # no EXIF: no camera or location data
(args.out / "catalog.json").write_text(json.dumps(catalog))

qr = segno.make(facts["url"], error="m", micro=False)
qr.save(str(args.out / "qr.svg"), border=4, dark="#070a0f", light="#ffffff", xmldecl=False, svgclass=None)
qr.save(str(args.out / "qr.png"), border=4, scale=12)
decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(cv2.imread(str(args.out / "qr.png")))
if decoded != facts["url"]:
    raise SystemExit(f"The QR code reads {decoded!r}, not {facts['url']!r}.")
print(f"QR code checked: {decoded}")
