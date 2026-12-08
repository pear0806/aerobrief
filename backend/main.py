import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import time
from contextlib import asynccontextmanager, suppress
from types import SimpleNamespace
from typing import Any, Dict, Optional

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from notam_parser import process_notams, summarize_closures
from ratelimit import RateLimiter
from vatspy import callsign_prefixes

load_dotenv()
if not logging.getLogger().handlers:  # uvicorn 只設定自己的 logger；讓應用程式日誌也有時間戳與等級
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("aerobrief")
START_TIME = time.time()
SLOW_REQUEST_MS = int(os.getenv("SLOW_REQUEST_MS", "2000"))

AVWX_TOKEN = os.getenv("AVWX_TOKEN", "").strip().replace(
    '"', '').replace("'", "")
ICAO_RE = re.compile(r"^[A-Z0-9]{4}$")

DEFAULT_ORIGINS = ["http://localhost:5173",
                   "http://127.0.0.1:5173", "https://aerobrief.vercel.app"]
CORS_ORIGINS = [o.strip() for o in os.getenv(
    "CORS_ORIGINS", ",".join(DEFAULT_ORIGINS)).split(",") if o.strip()]
# Vercel preview 網域需要時再開（例：^https://aerobrief-git-[a-z0-9-]+-<你的帳號>\.vercel\.app$）。
# 預設停用：寬鬆的 regex 可能讓別人註冊的同前綴網域通過 CORS。
CORS_ORIGIN_REGEX = os.getenv("CORS_ORIGIN_REGEX", "") or None

RATE_LIMIT_PER_MIN = int(os.getenv("RATE_LIMIT_PER_MIN", "120"))
TRUST_PROXY = os.getenv("TRUST_PROXY", "").lower() in ("1", "true", "yes")
# 你的部署前面有幾層「可信」反向代理（Render 直接對外＝1；再加 Cloudflare＝2）。
# X-Forwarded-For 由左到右累加，最左邊是客戶端自填的（可偽造），所以從右邊數回來。
TRUST_PROXY_HOPS = max(1, int(os.getenv("TRUST_PROXY_HOPS", "1")))
# 設定後 /api/status 才會回傳內部細節（需帶 X-Status-Token 標頭）；未設定則只回基本資訊。
STATUS_TOKEN = os.getenv("STATUS_TOKEN", "")
rate_limiter = RateLimiter(RATE_LIMIT_PER_MIN)

# ---------------------------------------------------------------- TTL 快取
# METAR 約 30~60 分鐘才更新；前端輪詢不該每次都打 AVWX / FAA。
TTL_SECONDS = {"metar": 120, "taf": 600, "station": 86400, "notam": 600}
# 過期後仍保留的「寬限期」：上游暫時故障時可回傳舊資料（stale-if-error），而不是整頁錯誤
STALE_GRACE_SECONDS = {"metar": 1800, "taf": 3600,
                       "station": 7 * 86400, "notam": 3600}
STALE_RETRY_SECONDS = 30  # 回傳舊資料後，這段時間內不再重打上游（避免故障時每個請求都等逾時）
AVWX_CLIENT_ERROR_TTL = 120  # AVWX 回 4xx（多半是不存在的 ICAO）時短暫記住，避免被重複打
CACHE_MAX_ENTRIES = int(os.getenv("CACHE_MAX_ENTRIES", "2000"))

_UPSTREAM_OF = {"metar": "avwx", "taf": "avwx",
                "station": "avwx", "notam": "faa"}
upstream_health: Dict[str, Dict[str, Any]] = {}


class _Entry:
    __slots__ = ("exp", "value", "stale_until", "fetched", "stale")

    def __init__(self, exp, value, stale_until, fetched, stale=False):
        self.exp, self.value, self.stale_until = exp, value, stale_until
        # fetched: 真實取得時間 (time.time())
        self.fetched, self.stale = fetched, stale


_cache: Dict[str, _Entry] = {}
_inflight: Dict[str, "asyncio.Future"] = {}  # 同一 key 同時間只打一次上游
_FAILED = object()  # 負快取標記


def _fresh_entry(key: str):
    hit = _cache.get(key)
    if hit is None:
        return None
    now = time.monotonic()
    if hit.exp > now:
        return hit
    if hit.stale_until <= now:  # 連寬限期都過了才真正丟棄
        _cache.pop(key, None)
    return None


def cache_get(key: str):
    hit = _fresh_entry(key)
    return None if hit is None else hit.value


def _evict(now: float):
    for k in [k for k, e in _cache.items() if e.stale_until <= now]:
        del _cache[k]
    if len(_cache) > CACHE_MAX_ENTRIES:  # 仍超量：丟最舊寫入的，留 10% 餘裕避免頻繁掃描
        keep = int(CACHE_MAX_ENTRIES * 0.9)
        for k in list(_cache)[: len(_cache) - keep]:
            del _cache[k]


def cache_set(key: str, value: Any, ttl: int, stale_ttl: int = 0):
    now = time.monotonic()
    _cache.pop(key, None)  # 重新寫入 → 變成「最新」
    _cache[key] = _Entry(now + ttl, value, now + ttl + stale_ttl, time.time())
    if len(_cache) > CACHE_MAX_ENTRIES:
        _evict(now)


def _mark_upstream(name: str, ok: bool, message: str = ""):
    h = upstream_health.setdefault(
        name, {"last_ok": None, "last_error": None, "last_error_message": None})
    if ok:
        h["last_ok"] = int(time.time())
    else:
        h["last_error"], h["last_error_message"] = int(time.time()), message


# ---------------------------------------------------------------- 共用 HTTP client
# 每次請求都新建 AsyncClient 會重做 DNS + TLS 握手；共用連線池 + keep-alive 可省下數十到數百毫秒。
_http_client = None
_http_client_cls = None


def get_http_client():
    global _http_client, _http_client_cls
    cls = httpx.AsyncClient  # 測試會替換這個類別；類別變了就重建
    if _http_client is None or _http_client_cls is not cls or getattr(_http_client, "is_closed", False):
        _http_client = cls(timeout=10, limits=httpx.Limits(
            max_keepalive_connections=20, keepalive_expiry=30))
        _http_client_cls = cls
    return _http_client


async def close_http_client():
    global _http_client, _http_client_cls
    client, _http_client, _http_client_cls = _http_client, None, None
    if client is not None and hasattr(client, "aclose"):
        await client.aclose()


# ---------------------------------------------------------------- VATSIM 背景抓取
vatsim_cache = {"data": None, "updated_at": None}


def _vatsim_index(data):
    """把 pilots 依出發 / 抵達機場建索引：查詢從掃描全部飛行員（約數千）變成 O(1)。
    索引綁定在 data 物件上，data 被換掉（背景更新、測試注入）就自動重建。"""
    idx = vatsim_cache.get("index")
    if idx is not None and idx[0] is data:
        return idx[1]
    by_icao = {}
    for p in data.get("pilots", []):
        fp = p.get("flight_plan")
        if not fp:
            continue
        dep = (fp.get("departure") or "").upper()
        arr = (fp.get("arrival") or "").upper()
        for code in {dep, arr} - {""}:
            by_icao.setdefault(code, []).append(p)
    vatsim_cache["index"] = (data, by_icao)
    return by_icao


async def fetch_vatsim_data_loop():
    url = "https://data.vatsim.net/v3/vatsim-data.json"
    async with httpx.AsyncClient(timeout=10) as client:
        while True:
            try:
                res = await client.get(url)
                if res.status_code == 200:
                    vatsim_cache["data"] = res.json()
                    vatsim_cache["updated_at"] = time.time()
                    _mark_upstream("vatsim", True)
                else:
                    log.warning("VATSIM HTTP %s", res.status_code)
                    _mark_upstream("vatsim", False, f"HTTP {res.status_code}")
            except Exception as e:  # noqa: BLE001
                log.warning("背景抓取 VATSIM 失敗: %s", e)
                _mark_upstream("vatsim", False, type(e).__name__)
            await asyncio.sleep(15)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(fetch_vatsim_data_loop())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    await close_http_client()


app = FastAPI(title="AeroBrief API", description="AeroBrief Backend",
              version="1.1.0", lifespan=lifespan)

# 壓縮：NOTAM 多的機場單次回應可達 50~100+ KB；JSON 文字壓縮後通常剩 15~30%。
# 必須在 @app.middleware("http")（BaseHTTPMiddleware）之前加入＝放在更內層：
# 否則回應會被包成串流，GZip 無法得知大小，minimum_size 就失效（連幾百 bytes 都被壓）。
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)

_RATE_EXEMPT = {"/", "/api/status"}


def _client_key(request: Request) -> str:
    if TRUST_PROXY:
        parts = [p.strip() for p in request.headers.get(
            "x-forwarded-for", "").split(",") if p.strip()]
        if parts:  # 取「可信代理看到的那一段」＝從右邊數第 HOPS 個，客戶端無法偽造
            return parts[max(len(parts) - TRUST_PROXY_HOPS, 0)]
    return request.client.host if request.client else "unknown"


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    t0 = time.perf_counter()
    if request.method == "OPTIONS" or request.url.path in _RATE_EXEMPT:
        return await call_next(request)
    allowed, retry = rate_limiter.check(_client_key(request))
    if not allowed:
        resp = error_response("請求過於頻繁，請稍後再試", 429)
        resp.headers["Retry-After"] = str(retry)
        resp.headers["X-Response-Time"] = f"{(time.perf_counter() - t0) * 1000:.0f}ms"
        return resp
    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    response.headers["X-Response-Time"] = f"{elapsed_ms:.0f}ms"
    if elapsed_ms >= SLOW_REQUEST_MS:
        log.warning("慢請求 %s %s → %s，%.0f ms", request.method, request.url.path,
                    response.status_code, elapsed_ms)
    return response


# 註：CORS 必須最後加入（= 最外層），429 等回應才會帶 CORS 標頭，瀏覽器才讀得到錯誤訊息。
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_origin_regex=CORS_ORIGIN_REGEX,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)


def error_response(message: str, status: int = 400):
    return JSONResponse(status_code=status, content={
        "success": False, "data": None, "error": {"message": message}})


# ---------------------------------------------------------------- 工具
async def _fetch_uncached(key, ttl, call, fail_ttl, client_error_ttl, stale_ttl):
    """回傳 (data, error, stale_age_s)。stale_age_s 不為 None 代表這是過期的備援資料。"""
    upstream = _UPSTREAM_OF.get(key.split(":", 1)[0], key.split(":", 1)[0])

    def fail(msg, status=None):
        _mark_upstream(upstream, False, msg)
        # 暫時性故障（連線錯誤 / 5xx / 429 / 壞 JSON）且手上有寬限期內的舊資料 → 回舊資料
        transient = status is None or status >= 500 or status == 429
        old = _cache.get(key)
        now = time.monotonic()
        if (transient and old is not None and old.stale_until > now
                and not (isinstance(old.value, tuple) and old.value and old.value[0] is _FAILED)):
            _cache[key] = _Entry(now + STALE_RETRY_SECONDS, old.value, old.stale_until,
                                 old.fetched, True)
            return old.value, None, int(time.time() - old.fetched)
        neg = fail_ttl or (
            client_error_ttl if status and 400 <= status < 500 else 0)
        if neg:
            cache_set(key, (_FAILED, msg), neg)
        return None, msg, None

    try:
        res = await call()
    except Exception as e:  # noqa: BLE001
        return fail(type(e).__name__)
    if res.status_code != 200:
        return fail(f"HTTP {res.status_code}", res.status_code)
    try:
        data = res.json()
    except ValueError:
        return fail("invalid JSON")
    cache_set(key, data, ttl, stale_ttl)
    _mark_upstream(upstream, True)
    return data, None, None


async def fetch_json_ex(key: str, ttl: int, call, fail_ttl: int = 0,
                        client_error_ttl: int = 0, stale_ttl: int = 0):
    """回傳 (data, error, stale_age_s)；任何失敗都轉成 error 字串，不會往外拋。
    fail_ttl>0：任何失敗都短暫記住（例如 FAA 持續 403）。
    client_error_ttl>0：只記住 4xx（逾時 / 5xx 等暫時性錯誤不記，下次可重試）。
    stale_ttl>0：過期後仍保留這麼久；上游暫時故障時回傳舊資料（stale_age_s 為其年齡）。
    同一 key 的並行請求共用同一次上游呼叫（避免 thundering herd）。"""
    hit = _fresh_entry(key)
    if hit is not None:
        v = hit.value
        if isinstance(v, tuple) and v and v[0] is _FAILED:
            return None, v[1], None
        return v, None, (int(time.time() - hit.fetched) if hit.stale else None)

    task = _inflight.get(key)
    if task is None:
        task = asyncio.ensure_future(
            _fetch_uncached(key, ttl, call, fail_ttl, client_error_ttl, stale_ttl))
        _inflight[key] = task
        task.add_done_callback(
            lambda t, k=key: _inflight.get(k) is t and _inflight.pop(k, None))
    return await asyncio.shield(task)


async def fetch_json(key: str, ttl: int, call, fail_ttl: int = 0, client_error_ttl: int = 0,
                     stale_ttl: int = 0):
    """相容介面：只回傳 (data, error)。"""
    data, err, _ = await fetch_json_ex(key, ttl, call, fail_ttl, client_error_ttl, stale_ttl)
    return data, err


def runway_heading(ident: Optional[str], bearing) -> Optional[int]:
    """優先用 bearing；缺值時用跑道號碼 ×10 估算（不再退回 0°）。"""
    if bearing is not None:
        return round(bearing) % 360
    m = re.match(r"\d{1,2}", ident or "")
    return (int(m.group()) * 10) % 360 if m else None


def parse_altitude(value) -> Optional[int]:
    """VATSIM 飛行計畫高度 → 英尺。FL350 / F350 / A050 = ×100；純數字 <1000 視為 FL。"""
    s = str(value or "").strip().upper()
    m = re.fullmatch(r"(?:FL|F|A)\s*(\d{2,3})", s)
    if m:
        return int(m.group(1)) * 100
    if s.isdigit():
        n = int(s)
        return n * 100 if n < 1000 else n
    return None


# ---------------------------------------------------------------- FAA NOTAM
# 實測 (2026-10-16)：只帶 "Mozilla/5.0" 的精簡請求會被 Akamai 擋 (403 Access Denied)；
# 帶完整瀏覽器標頭 + 完整表單則回 200。此為非官方介面，可能隨時改版。
FAA_URL = "https://notams.aim.faa.gov/notamSearch/search"
FAA_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "en-US,en;q=0.9",
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "Origin": "https://notams.aim.faa.gov",
    "Referer": "https://notams.aim.faa.gov/notamSearch/nsapp.html",
    "X-Requested-With": "XMLHttpRequest",
}
FAA_PAGE_SIZE = 30   # 實測單頁最多 30 筆
FAA_MAX_PAGES = 4


def _notam_id(item):
    ident = item.get("notamNumber") or item.get("transactionID")
    if ident:
        return ident  # 沒有編號時用內容雜湊，同一則 NOTAM 才會被正確去重
    return hashlib.sha1(json.dumps(item, sort_keys=True, default=str).encode()).hexdigest()


async def fetch_faa_notams(client, icao: str):
    """抓 FAA NOTAM（含分頁，最多 FAA_MAX_PAGES 頁）。回傳像 httpx.Response 的物件。
    資料不完整時於結果加上 _truncated=True。"""
    def form(offset):
        return {"searchType": 0, "designatorsForLocation": icao, "formatType": "ICAO",
                "radius": -1, "offset": offset, "notamsOnly": "false",
                "sortColumns": "5 false", "sortDirection": "true"}

    first = await client.post(FAA_URL, headers=FAA_HEADERS, data=form(0))
    if first.status_code != 200:
        return first
    try:
        data = first.json()
    except ValueError:
        return first

    err = data.get("error")
    if err:  # 實測正常回應為空字串；非空代表 FAA 回報錯誤
        return SimpleNamespace(status_code=502, json=lambda: {"error": err})

    items = list(data.get("notamList") or [])
    total = data.get("totalNotamCount")
    seen = {_notam_id(i) for i in items}

    if isinstance(total, int) and len(items) < total and items:
        step = len(items)  # 第一頁實際筆數（實測 30）
        offsets = list(range(step, min(total, step * FAA_MAX_PAGES), step))

        async def page(off):
            try:
                r = await client.post(FAA_URL, headers=FAA_HEADERS, data=form(off))
                return (r.json().get("notamList") or []) if r.status_code == 200 else []
            except Exception:  # noqa: BLE001  單頁失敗：保留其餘頁
                return []

        for more in await asyncio.gather(*(page(o) for o in offsets)):
            for i in more:
                if _notam_id(i) not in seen:
                    seen.add(_notam_id(i))
                    items.append(i)

    if isinstance(total, int):
        truncated = len(items) < total
    else:  # 沒有總數欄位時，剛好滿一頁就視為可能不完整
        truncated = len(items) >= FAA_PAGE_SIZE
    data = {**data, "notamList": items, "_truncated": truncated,
            "_total": total if isinstance(total, int) else None}
    return SimpleNamespace(status_code=200, json=lambda: data)


# ---------------------------------------------------------------- 天氣
async def get_weather(icao: str):
    icao = (icao or "").strip().upper()
    if not ICAO_RE.match(icao):
        return {"error": "ICAO 代碼格式不正確（需為 4 碼英數字）", "status": 400}
    if not AVWX_TOKEN:
        return {"error": "server missing AVWX_TOKEN", "status": 500}

    avwx_headers = {"Authorization": AVWX_TOKEN, "User-Agent": "AeroBrief/1.1"}

    client = get_http_client()
    (taf, taf_err, taf_age), (metar, metar_err, metar_age), (station, st_err, st_age), \
        (notam, notam_err, notam_age) = await asyncio.gather(
            fetch_json_ex(f"taf:{icao}", TTL_SECONDS["taf"], lambda: client.get(
                f"https://avwx.rest/api/taf/{icao}", headers=avwx_headers),
                client_error_ttl=AVWX_CLIENT_ERROR_TTL, stale_ttl=STALE_GRACE_SECONDS["taf"]),
            fetch_json_ex(f"metar:{icao}", TTL_SECONDS["metar"], lambda: client.get(
                f"https://avwx.rest/api/metar/{icao}", headers=avwx_headers),
                client_error_ttl=AVWX_CLIENT_ERROR_TTL, stale_ttl=STALE_GRACE_SECONDS["metar"]),
            fetch_json_ex(f"station:{icao}", TTL_SECONDS["station"], lambda: client.get(
                f"https://avwx.rest/api/station/{icao}", headers=avwx_headers),
                client_error_ttl=AVWX_CLIENT_ERROR_TTL, stale_ttl=STALE_GRACE_SECONDS["station"]),
            fetch_json_ex(f"notam:{icao}", TTL_SECONDS["notam"],
                          lambda: fetch_faa_notams(client, icao), fail_ttl=300,
                          stale_ttl=STALE_GRACE_SECONDS["notam"]),
    )

    # METAR / 測站是必要資料；TAF / NOTAM 失敗則降級並回報 warnings
    if metar is None:
        return {"error": f"無法取得 {icao} 的 METAR（{metar_err}）", "status": 502}
    if station is None:
        return {"error": f"無法取得 {icao} 的測站資料（{st_err}）", "status": 502}

    warnings = []
    for label, age in (("METAR", metar_age), ("TAF", taf_age), ("NOTAM", notam_age),
                       ("測站資料", st_age)):
        if age is not None:  # 上游暫時故障，回傳的是寬限期內的舊資料
            warnings.append(f"{label}為 {max(1, age // 60)} 分鐘前的快取資料（上游暫時無法連線）")
    if taf is None:
        warnings.append(f"TAF 暫時無法取得（{taf_err}）")
    if notam is None:
        warnings.append(f"NOTAM 暫時無法取得（{notam_err}）")
    elif notam.get("_truncated"):
        total = notam.get("_total")
        shown = len(notam.get("notamList") or [])
        warnings.append(
            f"NOTAM 可能不完整：僅顯示 {shown} 筆" + (f"（共 {total} 筆）" if total else "")
            + "，請另行查閱官方 NOTAM")

    runways = []
    for rwy in station.get("runways") or []:
        for n in ("1", "2"):
            ident = rwy.get(f"ident{n}")
            if not ident:
                continue
            heading = runway_heading(ident, rwy.get(f"bearing{n}"))
            if heading is None:
                continue
            # approx=True：沒有 bearing，用跑道號碼×10（磁方位）估算，與 METAR 的真北風向有磁偏角誤差
            runways.append({"name": ident, "heading": heading, "isFirst": False,
                            "approx": rwy.get(f"bearing{n}") is None})

    notams = process_notams(notam)
    return {
        "taf": taf,
        "common": {**station, **metar},
        "runways": runways,
        "notam": notams,
        "closures": summarize_closures(notams),
        "warnings": warnings,
    }


# ---------------------------------------------------------------- VATSIM
async def get_vatsim(icao: str):
    icao = (icao or "").strip().upper()
    data = vatsim_cache["data"]
    if not data:
        return {"error": "雷達系統啟動中，請稍候"}

    controllers = []
    # 呼號第一段不一定是 ICAO：澳洲 YBBN → BN_TWR、美國 KJFK → JFK_TWR（VATSpy 對照表）
    prefixes = callsign_prefixes(icao)
    for c in data.get("controllers", []):
        callsign = c.get("callsign", "")
        parts = callsign.upper().split("_")
        # 觀察員 (facility 0 / *_OBS) 不是航管，排除
        if c.get("facility") == 0 or parts[-1] == "OBS":
            continue
        # 以 "_" 分段精確比對，避免 RCTPX_xxx 命中 RCTP、BN-DOS_CTR（區域管制中心）命中 YBBN；
        # 支援 WSSS_3_GND 這類多段呼號
        if parts[0] in prefixes:
            controllers.append({"callsign": callsign, "cid": c.get("cid"),
                                "frequency": c.get("frequency"), "name": c.get("name")})

    order_map = {s: i for i, s in enumerate(
        ["DEL", "GND", "TWR", "DEP", "APP", "CTR"])}
    controllers.sort(key=lambda x: order_map.get(
        x["callsign"].upper().split("_")[-1], 99))

    departures, arrivals, cruisings = [], [], []
    for p in _vatsim_index(data).get(icao, []):
        fp = p["flight_plan"]
        dep = (fp.get("departure") or "").upper()
        arr = (fp.get("arrival") or "").upper()
        is_dep, is_arr = dep == icao, arr == icao

        info = {
            "callsign": p.get("callsign"), "name": p.get("name"), "cid": p.get("cid"),
            "aircraft_short": fp.get("aircraft_short"),
            "departure": fp.get("departure"), "arrival": fp.get("arrival"),
            "altitude": p.get("altitude"), "cruising_altitude": fp.get("altitude"),
            "groundspeed": p.get("groundspeed"),
            "latitude": p.get("latitude"), "longitude": p.get("longitude"),
            "heading": p.get("heading"),
        }
        if is_dep:
            departures.append(info)
        if is_arr:
            arrivals.append(info)

        cur = p.get("altitude")
        target = parse_altitude(fp.get("altitude"))
        airborne = (p.get("groundspeed") or 0) > 80
        if (target is not None and isinstance(cur, (int, float)) and airborne
                and target - 1000 <= cur <= target + 1000):
            cruisings.append(info)

    age = None
    if vatsim_cache["updated_at"]:
        age = round(time.time() - vatsim_cache["updated_at"])
    return {"controllers": controllers, "departures": departures,
            "arrivals": arrivals, "cruisings": cruisings, "data_age_s": age}


# ---------------------------------------------------------------- Gateway
class GatewayRequest(BaseModel):
    action: str
    payload: Dict[str, Any] = {}


@app.post("/api/gateway")
async def api_gateway(req: GatewayRequest):
    try:
        if req.action in ("GET_FULL_BRIEFING", "GET_VATSIM"):
            icao = str(req.payload.get("icao", "")).strip().upper()
            if not icao:
                return error_response("缺少 ICAO 代碼", 400)
            if not ICAO_RE.match(icao):
                return error_response("ICAO 代碼格式不正確（需為 4 碼英數字）", 400)

            if req.action == "GET_VATSIM":
                return JSONResponse(content={
                    "success": True, "data": await get_vatsim(icao), "error": None})

            weather_res, vatsim_res = await asyncio.gather(
                get_weather(icao), get_vatsim(icao), return_exceptions=True)

            if isinstance(weather_res, Exception):
                log.exception("weather failed", exc_info=weather_res)
                return error_response("天氣資料擷取發生內部錯誤", 500)
            if "error" in weather_res:
                return error_response(weather_res["error"], weather_res.get("status", 502))
            if isinstance(vatsim_res, Exception):
                vatsim_res = {"error": "VATSIM 資料擷取失敗"}

            # 直接回 JSONResponse：跳過 FastAPI 的 jsonable_encoder（遞迴走訪整份資料，實測占 CPU 約 4 成）
            return JSONResponse(content={"success": True, "error": None, "data": {
                "icao": icao,
                "weather": weather_res["common"],
                "taf": weather_res["taf"],
                "runways": weather_res["runways"],
                "notams": weather_res["notam"],
                "closures": weather_res["closures"],
                "warnings": weather_res["warnings"],
                "fetched_at": int(time.time()),
                "vatsim": vatsim_res,
            }})

        return error_response(f"未知的操作: {req.action}", 400)
    except Exception:  # noqa: BLE001
        log.exception("gateway error")
        return error_response("伺服器內部錯誤", 500)


@app.get("/")
async def root():
    return {"message": "AeroBrief backend is running"}


@app.get("/api/status")
async def get_status(request: Request):
    updated = vatsim_cache.get("updated_at")
    out = {"status": "online", "service": "AeroBrief Backend API",
           "version": app.version,
           "vatsim_ready": vatsim_cache["data"] is not None}
    # 內部細節（uptime、快取、上游錯誤訊息、是否設了 token）只給帶正確 token 的維運者
    supplied = request.headers.get("x-status-token", "")
    if STATUS_TOKEN and hmac.compare_digest(supplied, STATUS_TOKEN):
        out.update({
            "uptime_s": int(time.time() - START_TIME),
            "vatsim_data_age_s": int(time.time() - updated) if updated else None,
            "has_avwx_token": bool(AVWX_TOKEN),
            "cache_entries": len(_cache),
            "cache_max_entries": CACHE_MAX_ENTRIES,
            # 各上游最近一次成功 / 失敗的 Unix 秒；用來判斷是上游掛了還是自己的問題
            "upstreams": upstream_health})
    return out
