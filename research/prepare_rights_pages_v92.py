"""Read and render all newly selected v92 originals, including unrelated corrections."""
import json
import subprocess
import sys
from pathlib import Path

from pypdf import PdfReader

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from asr_rights_discovery_v92 import ROOT, SPEC, checked_spec, sha, write


if __name__ == "__main__":
    spec = checked_spec("5919052")
    folder = ROOT / spec["output_directory"]
    summary = json.loads((folder / "summary.json").read_text())
    output = ROOT / "data_research/asr_v92/pages_20261118"
    output.mkdir(parents=True, exist_ok=False)
    docs = []
    for row in summary["pdf_results"]:
        entry = dict(document=row["document"], download_ok=row["successful"], pages=[])
        if row["successful"]:
            pdf = ROOT / row["folder"] / row["response"]["file"]
            assert sha(pdf) == row["response"]["sha256"]
            dest = output / row["document"]["announcement_id"]
            dest.mkdir()
            texts = [p.extract_text() or "" for p in PdfReader(pdf).pages]
            subprocess.run(["pdftoppm", "-scale-to", "1400", "-png", str(pdf), str(dest / "page")],
                           check=True, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            images = sorted(dest.glob("page-*.png"), key=lambda p: int(p.stem.split("-")[-1]))
            assert len(images) == len(texts) > 0
            entry.update(source_file=str(pdf.relative_to(ROOT)), source_sha256=sha(pdf))
            for n, (text, image) in enumerate(zip(texts, images), 1):
                text_file = dest / f"page-{n}.txt"
                with text_file.open("x") as stream:
                    stream.write(text)
                entry["pages"].append(dict(page=n, text_file=str(text_file.relative_to(ROOT)),
                                           text_sha256=sha(text_file), image_file=str(image.relative_to(ROOT)), image_sha256=sha(image)))
        docs.append(entry)
    write(ROOT / "reports_v3/asr_v92/source_pages.json", dict(documents=docs, total_pages=sum(len(d["pages"]) for d in docs),
          source_summary_sha256=sha(folder / "summary.json"), spec_sha256=sha(ROOT / SPEC)))
    print({"documents": len(docs), "pages": sum(len(d["pages"]) for d in docs)})
