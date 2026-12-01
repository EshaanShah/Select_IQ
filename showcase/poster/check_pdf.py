"""Check the finished poster PDFs: page size, that the design fills the sheet, and that the QR code scans.

    uv run --no-project --with pypdfium2 --with pillow --with numpy --with zxing-cpp \
      python showcase/poster/check_pdf.py <out>/*.pdf
"""

import json
import re
import sys
from pathlib import Path

import numpy as np
import pypdfium2
import zxingcpp

url = json.loads((Path(__file__).resolve().parents[1] / "facts.json").read_text())["url"]
failed = False
for path in sys.argv[1:]:
    document = pypdfium2.PdfDocument(path)
    page = document[0]
    width, height = (round(side / 72, 2) for side in page.get_size())
    expected = tuple(map(float, re.search(r"(\d+)x(\d+)in", path).groups()))
    ink = np.array(page.render(scale=0.25).to_pil().convert("L")) < 200
    rows, columns = np.where(ink.any(axis=1))[0], np.where(ink.any(axis=0))[0]
    filled = (rows[-1] / ink.shape[0], columns[-1] / ink.shape[1])
    top = page.render(scale=0.7, crop=(0, page.get_size()[1] * 0.78, 0, 0)).to_pil().convert("L")
    codes = [code.text for code in zxingcpp.read_barcodes(np.array(top))]
    problems = []
    if len(document) != 1:
        problems.append(f"{len(document)} pages")
    if (width, height) != expected:
        problems.append(f"page is {width}x{height} in")
    if min(filled) < 0.96:
        problems.append(f"the design covers only {filled[1]:.0%} of the width and {filled[0]:.0%} of the height")
    if codes != [url]:
        problems.append(f"QR code reads {codes}")
    failed |= bool(problems)
    print(f"{Path(path).name}: {'; '.join(problems) or f'{width:g}x{height:g} in, fills the sheet, QR code scans'}")
sys.exit(failed)
