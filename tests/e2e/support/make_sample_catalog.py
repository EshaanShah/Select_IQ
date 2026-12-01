"""Build tiny, synthetic JPEGs for the mobile sample-gallery tests."""

import json
import sys
from pathlib import Path

from PIL import Image

root = Path(sys.argv[1])
entries = []
for sample_id, name, count, target in (
    ("lethal-shooter", "Lethal Shooter", 40, 8),
    ("kams-game", "Kams Game", 40, 8),
    ("uva", "UVA vs mb flicks", 200, 30),
):
    folder = root / sample_id
    folder.mkdir(parents=True)
    for index in range(count):
        Image.new("RGB", (48, 32), (index, 64, 128)).save(folder / f"{index:03}.jpg")
    entries.append({
        "id": sample_id, "folder": sample_id, "name": name, "photoCount": count, "target": target,
        "brief": "Keep the decisive action and candid reactions.",
    })
(root / "manifest.json").write_text(json.dumps(entries))
