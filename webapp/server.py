"""ASR 研究用筛股网页服务。

服务读取最近一次已封存的四模型排名，并为页面按需补充免费实时行情。它不
训练模型、不修改研究证据，也不提供下单接口。
"""

from __future__ import annotations

import argparse
import json
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from typing import Callable, Iterable, Mapping
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from calendar_v3 import is_session, previous_session
from data_sources import ROOT, quotes as tencent_quotes


CN = ZoneInfo("Asia/Shanghai")
MAIN_BOARD = re.compile(r"(?:sh60[0135]\d{3}|sz00[0123]\d{3})$")
MODEL_FILES = {
    "asr": "asr.parquet",
    "ridge": "ridge.parquet",
    "asr_ranker_v58": "asr_ranker_v58.parquet",
    "asr_no_upfrac_v85": "asr_no_upfrac_v85.parquet",
}
MODEL_LABELS = {
    "asr": "ASR",
    "ridge": "Ridge",
    "asr_ranker_v58": "v58",
    "asr_no_upfrac_v85": "ASR 去 upfrac v85",
}
RISK_NAME = re.compile(r"ST|退", re.IGNORECASE)
SEALED_RANKINGS = "SEALED_FOUR_MODEL_BATCH_RANKINGS"


def _now() -> datetime:
    return datetime.now(CN)


def _jsonable(value):
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    if hasattr(value, "item"):
        return value.item()
    return value


def _is_main_board(symbol: str) -> bool:
    return bool(MAIN_BOARD.fullmatch(str(symbol)))


def _safe_name(name: str) -> bool:
    text = str(name or "").strip()
    upper = text.upper()
    return not bool(RISK_NAME.search(upper)) and not upper.startswith(("N", "C"))


def _parse_quote_time(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value)
    for fmt in ("%Y%m%d%H%M%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            parsed = datetime.strptime(text, fmt)
            return parsed.replace(tzinfo=CN) if parsed.tzinfo is None else parsed.astimezone(CN)
        except ValueError:
            continue
    return None


def _quote_state(quote: Mapping[str, object], now: datetime) -> str:
    if not quote.get("source"):
        return "NO_QUOTE"
    parsed = _parse_quote_time(quote.get("quote_time"))
    if parsed is None:
        return "UNVERIFIED_TIME"
    age = (now - parsed).total_seconds()
    minute = now.hour * 60 + now.minute
    in_session = _is_trading_day(now) and (570 <= minute <= 690 or 780 <= minute < 900)
    if age < -30:
        return "UNVERIFIED_TIME"
    if parsed.date() == now.date() and in_session and age <= 300:
        return "LIVE"
    if parsed.date() == now.date() and not in_session:
        return "SAME_DAY_SNAPSHOT"
    return "STALE"


def _is_trading_day(now: datetime) -> bool:
    try:
        return is_session(now.date())
    except (ValueError, OSError):
        return False


@dataclass(frozen=True)
class Snapshot:
    asof: str
    directory: Path
    frames: Mapping[str, pd.DataFrame]
    verification: Mapping[str, object]


def _normalise_ranking(frame: pd.DataFrame, asof: str) -> pd.DataFrame:
    required = {"date", "symbol", "turnover20", "score"}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"排名缺少字段: {sorted(missing)}")
    result = frame.copy()
    result["symbol"] = result["symbol"].astype(str)
    result["date"] = result["date"].astype(str)
    result["turnover20"] = pd.to_numeric(result["turnover20"], errors="coerce")
    result["score"] = pd.to_numeric(result["score"], errors="coerce")
    result = result[
        result.symbol.map(_is_main_board)
        & result.score.notna()
        & result.turnover20.notna()
        & result.date.eq(asof)
    ].copy()
    if result.empty or result.symbol.duplicated().any():
        raise ValueError(f"{asof} 排名为空或证券重复")
    result = result.sort_values(["score", "symbol"], ascending=[False, True]).reset_index(drop=True)
    result["rank"] = result.index + 1
    result["rank_pct"] = result.score.rank(method="average", pct=True) * 100
    return result[["date", "symbol", "turnover20", "score", "rank", "rank_pct"]]


def _audit_reports(root: Path):
    parent = root / "reports_v3" / "asr_batch_current"
    for path in sorted(parent.glob("*/audit/verification.json"), reverse=True):
        asof = path.parent.parent.name
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", asof):
            continue
        try:
            report = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(report, dict) and report.get("day") == asof:
            yield asof, path.parent, report


def load_latest_snapshot(root: Path = ROOT, cached: Snapshot | None = None) -> Snapshot:
    """Only expose complete rankings that match their closing audit."""
    for asof, directory, verification in _audit_reports(root):
        if verification.get("status") != SEALED_RANKINGS or verification.get("source_qualified") is not True:
            continue
        if cached and cached.directory == directory and cached.verification == verification:
            return cached
        try:
            frames = {}
            for model, filename in MODEL_FILES.items():
                data = (directory / filename).read_bytes()
                if sha256(data).hexdigest() != verification["rankings"][model]["sha256"]:
                    break
                frame = _normalise_ranking(pd.read_parquet(BytesIO(data)), asof)
                if len(frame) != verification["candidates"]:
                    break
                frames[model] = frame
            if len(frames) == len(MODEL_FILES):
                return Snapshot(asof, directory, frames, verification)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    raise FileNotFoundError("没有找到完整的四模型封存排名")


class QuoteCache:
    """带短 TTL 的行情缓存，避免页面轮询放大上游请求。"""

    def __init__(self, ttl_seconds: int = 20, providers: Iterable[tuple[str, Callable]] | None = None):
        self.ttl_seconds = ttl_seconds
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.last_refresh_at: str | None = None
        self.last_sources: list[dict] = []
        self._providers = list(providers or (
            ("tencent", self._fetch_tencent),
            ("akshare", self._fetch_akshare),
            ("eastmoney", self._fetch_eastmoney),
        ))

    @staticmethod
    def _fetch_tencent(symbols: list[str]) -> dict[str, dict]:
        rows = tencent_quotes(symbols)
        return {
            symbol: {**row, "quote_time": row.get("timestamp"), "source": "tencent"}
            for symbol, row in rows.items()
        }

    @staticmethod
    def _symbol_from_code(code: object) -> str:
        text = str(code).zfill(6)
        return ("sh" if text.startswith("6") else "sz") + text

    @classmethod
    def _fetch_akshare(cls, symbols: list[str]) -> dict[str, dict]:
        import akshare as ak

        frame = ak.stock_zh_a_spot_em()
        if frame.empty:
            return {}
        wanted = set(symbols)
        result = {}
        for row in frame.to_dict("records"):
            symbol = cls._symbol_from_code(row.get("代码"))
            if symbol not in wanted:
                continue
            result[symbol] = {
                "symbol": symbol,
                "name": row.get("名称", ""),
                "price": row.get("最新价"),
                "prev_close": row.get("昨收"),
                "open": row.get("今开"),
                "change_pct": row.get("涨跌幅"),
                "volume_lots": row.get("成交量"),
                "amount_cny": row.get("成交额"),
                "turnover_pct": row.get("换手率"),
                "pe_ttm": row.get("市盈率-动态"),
                "market_cap_100m": (float(row["总市值"]) / 1e8 if row.get("总市值") else None),
                "pb": row.get("市净率"),
                "source": "akshare",
            }
        return result

    @classmethod
    def _fetch_eastmoney(cls, symbols: list[str]) -> dict[str, dict]:
        fields = "f2,f3,f5,f6,f8,f9,f12,f14,f17,f18,f20,f23"
        response = requests.get(
            "https://push2.eastmoney.com/api/qt/clist/get",
            params={
                "pn": 1,
                "pz": 5000,
                "po": 1,
                "np": 1,
                "fid": "f3",
                "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23",
                "fields": fields,
            },
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=(3, 8),
        )
        response.raise_for_status()
        data = (response.json().get("data") or {}).get("diff") or []
        wanted = set(symbols)
        result = {}
        for row in data:
            symbol = cls._symbol_from_code(row.get("f12"))
            if symbol not in wanted:
                continue
            result[symbol] = {
                "symbol": symbol,
                "name": row.get("f14", ""),
                "price": row.get("f2"),
                "prev_close": row.get("f18"),
                "open": row.get("f17"),
                "change_pct": row.get("f3"),
                "volume_lots": row.get("f5"),
                "amount_cny": row.get("f6"),
                "turnover_pct": row.get("f8"),
                "pe_ttm": row.get("f9"),
                "market_cap_100m": (float(row["f20"]) / 1e8 if row.get("f20") else None),
                "pb": row.get("f23"),
                "source": "eastmoney",
            }
        return result

    def get(self, symbols: Iterable[str], force: bool = False) -> dict[str, dict]:
        requested = list(dict.fromkeys(str(symbol) for symbol in symbols if _is_main_board(str(symbol))))
        now = time.monotonic()
        with self._lock:
            pending = [
                symbol
                for symbol in requested
                if force or symbol not in self._cache or now - self._cache[symbol]["_cached_monotonic"] > self.ttl_seconds
            ]
            if not pending:
                return {symbol: self._public(self._cache[symbol]) for symbol in requested if symbol in self._cache}

            fetched: dict[str, dict] = {}
            source_log = []
            for name, provider in self._providers:
                if not pending:
                    break
                started = time.monotonic()
                try:
                    rows = provider(pending)
                    usable = {symbol: row for symbol, row in rows.items() if symbol in pending}
                    fetched.update(usable)
                    pending = [symbol for symbol in pending if symbol not in usable]
                    source_log.append({"source": name, "ok": True, "rows": len(usable), "seconds": round(time.monotonic() - started, 3)})
                except Exception as error:
                    source_log.append({"source": name, "ok": False, "rows": 0, "seconds": round(time.monotonic() - started, 3), "error": f"{type(error).__name__}: {error}"[:240]})
            cached_at = time.monotonic()
            for symbol, row in fetched.items():
                self._cache[symbol] = {**row, "_cached_monotonic": cached_at}
            self.last_refresh_at = _now().isoformat()
            self.last_sources = source_log
            return {symbol: self._public(self._cache[symbol]) for symbol in requested if symbol in self._cache}

    @staticmethod
    def _public(row: Mapping[str, object]) -> dict:
        return {key: value for key, value in row.items() if not key.startswith("_")}


class ScreeningService:
    def __init__(self, root: Path = ROOT, quote_cache: QuoteCache | None = None):
        self.root = Path(root)
        self.snapshot = load_latest_snapshot(self.root)
        self.quote_cache = quote_cache or QuoteCache()

    def _refresh_snapshot(self) -> None:
        self.snapshot = load_latest_snapshot(self.root, cached=self.snapshot)

    def _forward_progress(self) -> dict:
        paths = sorted((self.root / "reports_v3" / "asr_forward_afterclose").glob("*/prospective_net_progress.json"))
        if not paths:
            return {}
        try:
            payload = json.loads(paths[-1].read_text())
            horizons = payload.get("horizons", {})
            return {
                "as_of": payload.get("as_of"),
                "observed_benchmark_sessions": payload.get("observed_benchmark_sessions"),
                "minimum_sessions": payload.get("minimum_sessions"),
                "minimum_session_gate_passed": payload.get("minimum_session_gate_passed"),
                "horizons": {
                    str(horizon): {
                        "mature": value.get("mature"),
                        "fully_settled": value.get("fully_settled"),
                    }
                    for horizon, value in horizons.items()
                    if isinstance(value, dict)
                },
            }
        except (OSError, json.JSONDecodeError):
            return {}

    def status(self) -> dict:
        self._refresh_snapshot()
        snapshot = self.snapshot
        verification = snapshot.verification
        now = _now()
        expected = None
        try:
            if _is_trading_day(now) and (now.hour, now.minute) >= (15, 10):
                expected = now.date().isoformat()
            else:
                expected = previous_session(now.date()).date().isoformat()
        except (ValueError, OSError):
            pass
        latest_audit = next(_audit_reports(self.root), None)
        attempt = None
        if latest_audit and latest_audit[0] > snapshot.asof:
            day, _, report = latest_audit
            attempt = {
                "date": day,
                "status": report.get("status"),
                "unknown_count": len(report.get("unknown", [])),
            }
        return {
            "status": "RESEARCH_ONLY_NO_AUTO_ORDER",
            "primary_model": "asr",
            "model_asof": snapshot.asof,
            "expected_ranking_date": expected,
            "latest_ranking_attempt": attempt,
            "snapshot_directory": str(snapshot.directory.relative_to(self.root)),
            "models": list(snapshot.frames),
            "candidate_count": len(snapshot.frames["asr"]),
            "universe_count": verification.get("universe_count"),
            "verified_bars": verification.get("verified_bars"),
            "excluded_whole_day_halts": verification.get("excluded_whole_day_halts", []),
            "quote_cache_count": len(self.quote_cache._cache),
            "quote_last_refresh_at": self.quote_cache.last_refresh_at,
            "quote_sources": self.quote_cache.last_sources,
            "prospective": self._forward_progress(),
            "generated_at": now.isoformat(),
        }

    def models(self) -> list[dict]:
        self._refresh_snapshot()
        result = []
        for model, frame in self.snapshot.frames.items():
            result.append({
                "model": model,
                "label": MODEL_LABELS[model],
                "date": self.snapshot.asof,
                "candidate_count": len(frame),
                "top_score": float(frame.score.iloc[0]),
            })
        return result

    @staticmethod
    def _number(params: Mapping[str, list[str]], key: str, default: float, lower: float, upper: float) -> float:
        try:
            value = float(params.get(key, [str(default)])[0])
        except (TypeError, ValueError):
            raise ValueError(f"参数 {key} 不是数字")
        if not lower <= value <= upper:
            raise ValueError(f"参数 {key} 超出范围")
        return value

    @staticmethod
    def _integer(params: Mapping[str, list[str]], key: str, default: int, lower: int, upper: int) -> int:
        try:
            value = int(params.get(key, [str(default)])[0])
        except (TypeError, ValueError):
            raise ValueError(f"参数 {key} 不是整数")
        if not lower <= value <= upper:
            raise ValueError(f"参数 {key} 超出范围")
        return value

    def screen(self, params: Mapping[str, list[str]]) -> dict:
        self._refresh_snapshot()
        snapshot = self.snapshot
        model = params.get("model", ["asr"])[0]
        if model not in snapshot.frames:
            raise ValueError(f"未知模型 {model}")
        min_rank_pct = self._number(params, "min_rank_pct", 95, 0, 100)
        min_turnover20 = self._number(params, "min_turnover20", 0, 0, 1e14)
        limit = self._integer(params, "limit", 50, 1, 200)
        force = params.get("force", ["0"])[0] == "1"
        selected = snapshot.frames[model]
        selected = selected[(selected.rank_pct >= min_rank_pct) & (selected.turnover20 >= min_turnover20)].copy()

        intersection_models = [name for name in params.get("intersection_models", [""])[0].split(",") if name]
        intersection_models = list(dict.fromkeys(intersection_models))
        if intersection_models:
            for other in intersection_models:
                if other not in snapshot.frames:
                    raise ValueError(f"未知交集模型 {other}")
                other_frame = snapshot.frames[other]
                eligible = other_frame.loc[other_frame.rank_pct >= min_rank_pct, "symbol"]
                selected = selected[selected.symbol.isin(set(eligible))]

        matched = len(selected)
        selected = selected.head(limit)
        quote_map = self.quote_cache.get(selected.symbol.tolist(), force=force)
        now = _now()
        rows = []
        for row in selected.to_dict("records"):
            quote = quote_map.get(row["symbol"], {})
            name = str(quote.get("name", ""))
            if name and not _safe_name(name):
                continue
            quote_time = quote.get("quote_time")
            rows.append({
                "date": row["date"],
                "symbol": row["symbol"],
                "name": name or "—",
                "score": float(row["score"]),
                "rank": int(row["rank"]),
                "rank_pct": float(row["rank_pct"]),
                "turnover20_cny": float(row["turnover20"]),
                "price": _jsonable(quote.get("price")),
                "change_pct": _jsonable(quote.get("change_pct")),
                "amount_cny": _jsonable(quote.get("amount_cny")),
                "quote_time": quote_time,
                "quote_state": _quote_state(quote, now),
                "quote_source": quote.get("source"),
            })
        return {
            "model": model,
            "model_label": MODEL_LABELS[model],
            "model_asof": snapshot.asof,
            "candidate_count": len(snapshot.frames[model]),
            "matched_before_limit": matched,
            "filters": {
                "min_rank_pct": min_rank_pct,
                "min_turnover20": min_turnover20,
                "limit": limit,
                "intersection_models": intersection_models,
            },
            "returned": len(rows),
            "quote_count": sum(bool(row["quote_source"]) for row in rows),
            "generated_at": now.isoformat(),
            "source_status": self.quote_cache.last_sources,
            "rows": rows,
        }

    def quotes(self, symbols: Iterable[str], force: bool = False) -> dict:
        requested = list(dict.fromkeys(str(symbol) for symbol in symbols))[:200]
        rows = self.quote_cache.get(requested, force=force)
        return {
            "generated_at": _now().isoformat(),
            "returned": len(rows),
            "source_status": self.quote_cache.last_sources,
            "rows": list(rows.values()),
        }


def _html_path() -> Path:
    return Path(__file__).with_name("index.html")


class _Handler(BaseHTTPRequestHandler):
    service: ScreeningService

    def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: HTTPStatus, value: object) -> None:
        body = json.dumps(value, ensure_ascii=False, default=_jsonable).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        try:
            if parsed.path in ("/", "/index.html"):
                self._send(HTTPStatus.OK, _html_path().read_bytes(), "text/html; charset=utf-8")
            elif parsed.path == "/api/status":
                self._json(HTTPStatus.OK, self.service.status())
            elif parsed.path == "/api/models":
                self._json(HTTPStatus.OK, {"models": self.service.models()})
            elif parsed.path in ("/api/rankings", "/api/screen"):
                self._json(HTTPStatus.OK, self.service.screen(params))
            elif parsed.path == "/api/quotes":
                symbols = params.get("symbols", [""])[0].split(",")
                self._json(HTTPStatus.OK, self.service.quotes(symbols, force=params.get("force", ["0"])[0] == "1"))
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "路径不存在"})
        except (ValueError, FileNotFoundError) as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        except Exception as error:  # keep the API response useful during provider failures
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"{type(error).__name__}: {error}"})

    def log_message(self, format: str, *args) -> None:
        return


def build_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    root: Path = ROOT,
    quote_cache: QuoteCache | None = None,
) -> ThreadingHTTPServer:
    service = ScreeningService(root, quote_cache)

    class Handler(_Handler):
        pass

    Handler.service = service
    return ThreadingHTTPServer((host, port), Handler)


def serve(host: str = "127.0.0.1", port: int = 8765, root: Path = ROOT) -> None:
    server = build_server(host, port, root)
    print(f"ASR 网页客户端已启动: http://{host}:{port}", flush=True)
    print("研究/模拟用途，当前不自动下单。", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="ASR 研究用实时筛股网页客户端")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8765, type=int)
    args = parser.parse_args()
    serve(args.host, args.port)
