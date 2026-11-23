"""Extract and render all acquired pages. This does not certify event terms."""
import json
import subprocess

from pypdf import PdfReader

from collect_rights_documents_v91 import ROOT, SPEC, checked_spec, sha, write


def prepare():
    spec = checked_spec("af393c8")
    source = ROOT / spec["output_directory"]
    acquired = json.loads((source / "collection_summary.json").read_text())
    output = ROOT / "data_research/asr_v91/pages_20261118"
    output.mkdir(parents=True, exist_ok=False)
    pack = []
    for row in acquired["documents"]:
        doc = row["document"]
        entry = dict(document=doc, download_ok=row["complete_pdf"], pages=[],
                     visual_reviewed=False, source_terms_certified=False)
        if row["complete_pdf"]:
            pdf = ROOT / row["folder"] / row["response"]["file"]
            assert sha(pdf) == row["response"]["sha256"]
            folder = output / doc["announcement_id"]
            folder.mkdir()
            texts = [page.extract_text() or "" for page in PdfReader(pdf).pages]
            subprocess.run(["pdftoppm", "-scale-to", "1400", "-png", str(pdf), str(folder / "page")],
                           check=True, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            images = sorted(folder.glob("page-*.png"), key=lambda p: int(p.stem.split("-")[-1]))
            assert len(images) == len(texts) > 0
            entry.update(source_file=str(pdf.relative_to(ROOT)), source_sha256=sha(pdf))
            for n, (text, image) in enumerate(zip(texts, images), 1):
                text_file = folder / f"page-{n}.txt"
                with text_file.open("x") as stream:
                    stream.write(text)
                entry["pages"].append(dict(page=n, text_file=str(text_file.relative_to(ROOT)),
                                           text_sha256=sha(text_file), image_file=str(image.relative_to(ROOT)),
                                           image_sha256=sha(image)))
        pack.append(entry)
    write(ROOT / "reports_v3/asr_v91/source_pages.json", dict(documents=pack,
          collection_summary_sha256=sha(source / "collection_summary.json"),
          spec_sha256=sha(ROOT / SPEC), total_pages=sum(len(d["pages"]) for d in pack)))
    print({"documents": len(pack), "pages": sum(len(d["pages"]) for d in pack)})


if __name__ == "__main__":
    prepare()
