"""Bounded missing-window discovery plus verification of a cached issuer directory."""
import argparse
from datetime import datetime, timezone
import html
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

from research.collect_rights_documents_v91 import ROOT, fetch, now, sha, write

SPEC = "research/asr_v92_missing_rights_windows.json"
SCRIPT = "asr_rights_discovery_v92.py"
ENDPOINT = "https://www.cninfo.com.cn/new/hisAnnouncement/query"


def checked_spec(registration):
    for rel in (SPEC, SCRIPT, "test_rights_discovery_v92.py"):
        assert (ROOT / rel).read_bytes() == subprocess.check_output(["git", "show", f"{registration}:{rel}"], cwd=ROOT)
    spec = json.loads((ROOT / SPEC).read_text())
    assert spec["maximum_directory_requests"] == 6 and spec["maximum_pdf_requests"] == 8
    for rel, digest in spec["input_sha256"].items():
        assert sha(ROOT / rel) == digest, rel
    return spec


def query_payload(query, page):
    return dict(pageNum=str(page), pageSize="30", column="szse", tabName="fulltext", plate="",
                stock=query["symbol"][2:] + "," + query["org_id"], searchkey="", secid="", category="",
                trade="", seDate=query["start"] + "~" + query["end"], sortName="time", sortType="asc", isHLtitle="true")


def parse_page(body, query, page, prior_total=None):
    total = body["totalAnnouncement"]
    assert type(total) is int and total >= 0
    assert prior_total is None or total == prior_total, "Changed directory total"
    raw_rows = body.get("announcements") or []
    assert isinstance(raw_rows, list)
    assert len(raw_rows) == min(30, max(0, total - (page - 1) * 30)), "Incomplete directory page"
    rows = []
    for raw in raw_rows:
        assert raw["secCode"] == query["symbol"][2:], "Wrong issuer"
        day = datetime.fromtimestamp(raw["announcementTime"] / 1000, timezone.utc).astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat()
        assert query["start"] <= day <= query["end"], "Outside registered window"
        path = raw["adjunctUrl"].lstrip("/")
        assert re.fullmatch(r"finalpage/\d{4}-\d{2}-\d{2}/[A-Za-z0-9_.-]+", path), "Unsafe source link"
        ident = str(raw["announcementId"])
        assert ident.isdigit()
        rows.append(dict(symbol=query["symbol"], announcement_id=ident, published_date=day,
                         title=html.unescape(re.sub("<[^>]+>", "", raw["announcementTitle"])),
                         url="https://static.cninfo.com.cn/" + path, raw=raw))
    return total, rows


def selected(title):
    subjects = ("权益分派", "分红", "派息", "利润分配", "分配方案", "资本公积", "转增股本", "除权", "除息")
    actions = ("实施", "更正", "修正", "补充", "调整", "取消", "说明")
    return (any(s in title for s in subjects) and any(a in title for a in actions)) or title.endswith(("更正公告", "修正公告"))


def unique_rows(rows):
    unique = {}
    duplicates = []
    for row in rows:
        ident = row["announcement_id"]
        if ident in unique:
            assert row == unique[ident], "Conflicting announcement duplicate"
            duplicates.append(ident)
        else:
            unique[ident] = row
    return sorted(unique.values(), key=lambda r: (r["published_date"], r["announcement_id"])), duplicates


def cached_directory(spec):
    query = spec["cached_gongda_query"]
    catalog = json.loads((ROOT / query["catalog_file"]).read_text())
    assert catalog["symbol"] == query["symbol"] and catalog["directory_complete"]
    assert (catalog["query_start"], catalog["query_end"]) == (query["start"], query["end"])
    rows = []
    total = None
    for page, receipt in enumerate(catalog["pages"], 1):
        assert receipt["status"] == 200 and sha(ROOT / receipt["file"]) == receipt["sha256"]
        assert receipt["data"] == query_payload(query, page)
        total, items = parse_page(json.loads((ROOT / receipt["file"]).read_bytes()), query, page, total)
        rows.extend(items)
    assert len(rows) == total == catalog["total"]
    normalized, duplicates = unique_rows(rows)
    fields = ("symbol", "announcement_id", "published_date", "title", "url")
    assert [{k: r[k] for k in fields} for r in normalized] == sorted(
        [{k: r[k] for k in fields} for r in catalog["rows"]], key=lambda r: (r["published_date"], r["announcement_id"]))
    return dict(query=query, total_raw_rows=total, unique_rows=normalized, duplicate_ids=duplicates,
                complete=True, new_http_requests=0, note="A title search does not certify correction or absence of one outside this window")


def worker(request_file, output):
    request = json.loads(Path(request_file).read_text())
    output = Path(output)
    if request["kind"] == "pdf":
        fetch(request["document"], output)
        return
    import requests
    assert request["url"] == ENDPOINT and request["kind"] == "directory"
    write(output / "request_started.json", dict(started_at=now(), request=request, request_attempts=1))
    result = dict(url=ENDPOINT, started_at=now(), body_complete=False)
    body_file = output / "body.bin"
    try:
        with requests.Session() as session:
            with session.post(ENDPOINT, data=request["payload"], timeout=(3, 5), allow_redirects=False,
                              stream=True, headers={"User-Agent": "ASR public financial research", "Referer": "https://www.cninfo.com.cn/"}) as response:
                result.update(status_code=response.status_code, content_type=response.headers.get("Content-Type"), location=response.headers.get("Location"))
                size = 0
                with body_file.open("xb") as stream:
                    for chunk in response.iter_content(65536):
                        if size + len(chunk) > 6 * 1024 * 1024:
                            raise ValueError("Registered directory response size exceeded")
                        stream.write(chunk)
                        size += len(chunk)
                result["body_complete"] = True
    except Exception as exc:
        result.update(error_type=type(exc).__name__, error=str(exc))
    if body_file.exists():
        result.update(file=body_file.name, sha256=sha(body_file), bytes=body_file.stat().st_size)
    result["finished_at"] = now()
    write(output / "response.json", result)


def supervise(request, folder):
    folder.mkdir()
    request_file = folder / "reserved.json"
    write(request_file, request)
    started = time.monotonic()
    with (folder / "worker_stderr.txt").open("x") as stderr:
        child = subprocess.Popen([sys.executable, str(ROOT / SCRIPT), "worker", "--request", str(request_file),
                                  "--output", str(folder)], stdout=subprocess.DEVNULL, stderr=stderr)
        timeout = False
        try:
            child.wait(timeout=12)
        except subprocess.TimeoutExpired:
            timeout = True
            child.terminate()
            try:
                child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=1)
    response_file = folder / "response.json"
    response = json.loads(response_file.read_text()) if response_file.exists() else None
    result = dict(folder=str(folder.relative_to(ROOT)), child_reaped=child.returncode is not None,
                  returncode=child.returncode, hard_timeout=timeout, elapsed_seconds=time.monotonic() - started,
                  response=response, successful=not timeout and child.returncode == 0 and response is not None and
                  response.get("status_code") == 200 and response.get("body_complete", False))
    if request["kind"] == "pdf":
        result["successful"] = result["successful"] and response.get("complete_pdf", False)
    write(folder / "supervisor.json", result)
    return result


def collect(registration):
    spec = checked_spec(registration)
    output = ROOT / spec["output_directory"]
    output.mkdir(parents=True, exist_ok=False)
    write(output / "started.json", dict(registration=registration, started_at=now(), spec_sha256=sha(ROOT / SPEC)))
    cached = cached_directory(spec)
    write(output / "gongda_cached_directory_verified.json", cached)
    query = spec["live_query"]
    rows, receipts, errors = [], [], []
    total = None
    for page in range(1, 7):
        result = supervise(dict(kind="directory", url=ENDPOINT, payload=query_payload(query, page)), output / f"directory_{page}")
        receipts.append(result)
        if not result["successful"]:
            errors.append(f"Directory request {page} failed; no retry or redirect")
            break
        try:
            body = json.loads((ROOT / result["folder"] / result["response"]["file"]).read_bytes())
            total, items = parse_page(body, query, page, total)
            if rows and items and {r["announcement_id"] for r in items}.issubset({r["announcement_id"] for r in rows}):
                raise ValueError("Repeated directory page")
            rows.extend(items)
        except (AssertionError, KeyError, ValueError, TypeError) as exc:
            errors.append(f"Page {page}: {exc}")
            break
        if len(rows) == total:
            break
    normalized, duplicates = unique_rows(rows)
    complete = not errors and total is not None and len(rows) == total
    if not complete and not errors:
        errors.append("Registered page limit reached; directory incomplete")
    leads = [r for r in normalized if selected(r["title"])]
    available = [r for r in leads if r["url"].lower().endswith(".pdf")]
    chosen = available[:8]
    directory = dict(query=query, total_raw_rows=total, observed_raw_rows=len(rows), unique_rows=normalized,
                     duplicate_ids=duplicates, complete=complete, errors=errors, receipts=receipts,
                     all_title_leads=leads, selected_pdf_ids=[r["announcement_id"] for r in chosen],
                     over_cap_ids=[r["announcement_id"] for r in available[8:]])
    write(output / "missing_window_directory.json", directory)
    pdfs = []
    for doc in chosen:
        result = supervise(dict(kind="pdf", document=doc), output / ("pdf_" + doc["announcement_id"]))
        result["document"] = doc
        pdfs.append(result)
        print("PDF", doc["announcement_id"], result["successful"], flush=True)
    summary = dict(registration=registration, finished_at=now(), directory_complete=complete,
                   new_directory_requests=len(receipts), new_pdf_requests=len(pdfs),
                   total_new_request_upper_bound=len(receipts) + len(pdfs),
                   actual_request_start_markers=len(list(output.glob("*/request_started.json"))),
                   all_children_reaped=all(r["child_reaped"] for r in receipts + pdfs),
                   pdf_results=pdfs, qualified_win_rate=None, new_training_runs=0, new_account_replays=0)
    write(output / "summary.json", summary)
    print(json.dumps({k: v for k, v in summary.items() if k != "pdf_results"}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["collect", "worker"])
    parser.add_argument("--registration")
    parser.add_argument("--request")
    parser.add_argument("--output")
    args = parser.parse_args()
    if args.command == "collect":
        if not args.registration:
            parser.error("--registration required")
        collect(args.registration)
    else:
        worker(args.request, args.output)
