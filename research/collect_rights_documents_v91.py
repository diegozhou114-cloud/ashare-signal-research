"""One bounded, preregistered pass over nine existing public-document leads."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]
SPEC = "research/asr_v91_public_rights_documents.json"
SCRIPT = "research/collect_rights_documents_v91.py"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def write(path, obj):
    with path.open("x") as stream:
        json.dump(obj, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def validate(spec):
    docs = spec["documents"]
    assert len(docs) == 9 and len({d["announcement_id"] for d in docs}) == 9
    assert spec["maximum_http_requests"] == 9
    for doc in docs:
        ident, day = doc["announcement_id"], doc["published_date"]
        assert ident.isdigit()
        datetime.strptime(day, "%Y-%m-%d")
        expected = f"https://static.cninfo.com.cn/finalpage/{day}/{ident}.PDF"
        assert doc["url"] == expected
        assert urlparse(doc["url"]).hostname == "static.cninfo.com.cn"
    return spec


def checked_spec(registration):
    for rel in (SPEC, SCRIPT, "test_rights_download_v91.py"):
        registered = subprocess.check_output(["git", "show", f"{registration}:{rel}"], cwd=ROOT)
        assert (ROOT / rel).read_bytes() == registered, f"Changed registration: {rel}"
    spec = validate(json.loads((ROOT / SPEC).read_text()))
    for rel, digest in spec["input_sha256"].items():
        assert sha(ROOT / rel) == digest, f"Changed input: {rel}"
    return spec


def fetch(doc, output):
    import requests

    write(output / "request_started.json", {"url": doc["url"], "started_at": now(),
                                           "request_attempts": 1})
    result = {"url": doc["url"], "started_at": now(), "complete_pdf": False}
    body = output / "body.bin"
    try:
        # A fresh Session has zero adapter retries. Never follow redirects.
        with requests.Session() as session:
            with session.get(doc["url"], timeout=(3, 5), allow_redirects=False,
                             stream=True, headers={"User-Agent": "ASR public financial research"}) as response:
                result.update(status_code=response.status_code,
                              content_type=response.headers.get("Content-Type"),
                              location=response.headers.get("Location"))
                size = 0
                with body.open("xb") as stream:
                    for chunk in response.iter_content(65536):
                        if size + len(chunk) > 10 * 1024 * 1024:
                            raise ValueError("Response exceeds registered 10 MiB limit")
                        stream.write(chunk)
                        size += len(chunk)
                result["body_complete"] = True
                if response.status_code == 200 and body.read_bytes().startswith(b"%PDF"):
                    body = body.rename(output / "source.pdf")
                    result["complete_pdf"] = True
    except Exception as exc:
        result.update(error_type=type(exc).__name__, error=str(exc), body_complete=False)
    if body.exists():
        result.update(file=body.name, sha256=sha(body), bytes=body.stat().st_size)
    result["finished_at"] = now()
    write(output / "response.json", result)


def collect(registration):
    spec = checked_spec(registration)
    output = ROOT / spec["output_directory"]
    output.mkdir(parents=True, exist_ok=False)
    write(output / "collection_started.json", {"started_at": now(), "registration": registration,
                                               "spec_sha256": sha(ROOT / SPEC)})
    rows = []
    for doc in spec["documents"]:
        folder = output / doc["announcement_id"]
        folder.mkdir()
        write(folder / "reserved.json", {"reserved_at": now(), "document": doc,
                                          "reserved_requests": 1})
        started = time.monotonic()
        process = subprocess.Popen([sys.executable, str(ROOT / SCRIPT), "worker",
                                    "--id", doc["announcement_id"], "--output", str(folder)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        timed_out = False
        try:
            process.wait(timeout=12)
        except subprocess.TimeoutExpired:
            timed_out = True
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=1)
        receipt = folder / "response.json"
        response = json.loads(receipt.read_text()) if receipt.exists() else None
        row = dict(document=doc, pid=process.pid, returncode=process.returncode,
                   child_reaped=process.returncode is not None, hard_timeout=timed_out,
                   elapsed_seconds=time.monotonic() - started, response=response,
                   complete_pdf=not timed_out and process.returncode == 0 and
                   response is not None and response["complete_pdf"],
                   folder=str(folder.relative_to(ROOT)))
        write(folder / "supervisor.json", row)
        rows.append(row)
        print(doc["announcement_id"], "PDF" if row["complete_pdf"] else "UNAVAILABLE",
              round(row["elapsed_seconds"], 3), flush=True)
    summary = dict(started_registration=registration, finished_at=now(), documents=rows,
                   reserved_request_upper_bound=len(rows),
                   request_start_markers=sum((output / d["announcement_id"] / "request_started.json").exists()
                                             for d in spec["documents"]),
                   complete_pdf_count=sum(r["complete_pdf"] for r in rows),
                   all_children_reaped=all(r["child_reaped"] for r in rows),
                   new_account_replays=0, new_model_runs=0, qualified_win_rate=None)
    write(output / "collection_summary.json", summary)
    print(json.dumps({k: v for k, v in summary.items() if k != "documents"}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["collect", "worker"])
    parser.add_argument("--registration")
    parser.add_argument("--id")
    parser.add_argument("--output")
    args = parser.parse_args()
    if args.command == "collect":
        if not args.registration:
            parser.error("--registration is required before network collection")
        collect(args.registration)
    else:
        spec = validate(json.loads((ROOT / SPEC).read_text()))
        doc = next(d for d in spec["documents"] if d["announcement_id"] == args.id)
        fetch(doc, Path(args.output))
