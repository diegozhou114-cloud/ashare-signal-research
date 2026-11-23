"""Compose two complete source pages per reading sheet, without cropping."""
import json
import sys

from collect_rights_documents_v91 import ROOT, sha, write

sys.path.append("/Users/diegozhou/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/site-packages")
from PIL import Image


if __name__ == "__main__":
    pack = json.loads((ROOT / "reports_v3/asr_v91/source_pages.json").read_text())
    output = ROOT / "data_research/asr_v91/reading_sheets_20261118"
    output.mkdir(parents=True, exist_ok=False)
    sheets = []
    for doc in pack["documents"]:
        for start in range(0, len(doc["pages"]), 2):
            pages = doc["pages"][start:start + 2]
            images = [Image.open(ROOT / p["image_file"]).convert("RGB") for p in pages]
            canvas = Image.new("RGB", (sum(i.width for i in images), max(i.height for i in images)), "#cccccc")
            x = 0
            for image in images:
                canvas.paste(image, (x, 0))
                x += image.width
            path = output / f'{doc["document"]["announcement_id"]}_{start // 2 + 1}.png'
            canvas.save(path)
            sheets.append(dict(announcement_id=doc["document"]["announcement_id"],
                               pages=[p["page"] for p in pages], image_file=str(path.relative_to(ROOT)),
                               image_sha256=sha(path)))
    write(ROOT / "reports_v3/asr_v91/reading_sheets.json", sheets)
    print({"reading_sheets": len(sheets), "pages": sum(len(s["pages"]) for s in sheets)})
