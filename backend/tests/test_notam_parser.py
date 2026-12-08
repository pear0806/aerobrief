import pytest

from notam_parser import categorize_notam, process_notams


@pytest.mark.parametrize("text,expected", [
    ("RWY 05L/23R CLSD", "🚨 跑道關閉"),
    ("TWY A CLSD", "🚧 滑行道關閉"),
    ("TWY B LIGHTING U/S", "🚕 滑行道資訊"),
    ("VOR TPE U/S", "📡 導航設施"),
    ("CRANE ERECTED", "🏗️ 施工與障礙物"),
])
def test_basic_categories(text, expected):
    assert categorize_notam(text) == expected


# ---- 以下是「應該要對、目前可能錯」的行為；失敗 = 已確認的 bug ----

def test_bug_negation_not_clsd_is_not_closure():
    assert categorize_notam("RWY 05L NOT CLSD") != "🚨 跑道關閉"


def test_bug_ils_on_runway_is_navaid():
    assert categorize_notam("ILS RWY 05L U/S") == "📡 導航設施"


def test_bug_crane_near_runway_is_obstacle():
    assert categorize_notam("CRANE ERECTED 300FT RWY 23 APCH") == "🏗️ 施工與障礙物"


def test_bug_substring_false_positive_favorable():
    assert categorize_notam("FAVORABLE CONDITIONS") == "📝 一般資訊"


def test_bug_wip_on_taxiway_is_construction_or_twy():
    # 至少不應被歸為純「滑行道資訊」而漏掉施工資訊（需產品決策，這裡只記錄現況）
    assert categorize_notam("WIP ON TWY B") in ("🏗️ 施工與障礙物", "🚧 滑行道關閉")


def test_process_notams_empty_inputs():
    assert process_notams(None) == []
    assert process_notams({}) == []
    assert process_notams({"notamList": [{"icaoMessage": " ", "traditionalMessageFrom4thWord": ""}]}) == []


def test_process_notams_sorted_by_severity():
    out = process_notams({"notamList": [
        {"icaoMessage": "GENERAL TEXT"},
        {"icaoMessage": "RWY 05 CLSD"},
    ]})
    assert out[0]["category"] == "🚨 跑道關閉"


def test_bug_missing_dates_not_none():
    out = process_notams({"notamList": [{"icaoMessage": "RWY 05 CLSD", "startDate": None}]})
    assert out[0]["start_time"] not in (None, "None")


# ---------------- 機場關閉 / NOT AVBL / 結構化跑道 ----------------
import pytest  # noqa: E402

from notam_parser import (CAT_AD_CLOSED, CAT_GENERAL, CAT_NAV, CAT_RWY,  # noqa: E402
                          CAT_RWY_CLOSED, CAT_TWY_CLOSED, analyze_closure, _body,
                          process_notams, summarize_closures)


@pytest.mark.parametrize("text,cat", [
    ("E) AD AP CLSD", CAT_AD_CLOSED),
    ("E) AERODROME CLOSED DUE TO WX", CAT_AD_CLOSED),
    ("E) AIRPORT CLSD", CAT_AD_CLOSED),
    ("E) AD CLSD TO ALL TFC EXC EMERG", CAT_AD_CLOSED),
    ("E) AD NOT CLSD", CAT_GENERAL),
    ("E) AD TWY A CLSD", CAT_TWY_CLOSED),          # AD 沒有緊接 CLSD
    ("E) RWY 05L/23R NOT AVBL", CAT_RWY_CLOSED),
    ("E) RWY 05L U/S", CAT_RWY_CLOSED),
    ("E) RUNWAY 05L CLOSURE", CAT_RWY_CLOSED),
    ("E) RWY 05L PAPI NOT AVBL", CAT_RWY),         # 設施不可用 ≠ 跑道不可用
    ("E) RWY 05L LGT U/S", CAT_RWY),
    ("E) ILS RWY 05L U/S", CAT_NAV),
])
def test_closure_categories(text, cat):
    assert categorize_notam(text) == cat


@pytest.mark.parametrize("text,runways", [
    ("E) RWY 05L/23R CLSD", ["05L", "23R"]),
    ("E) RWY 05L AND 23R CLSD", ["05L", "23R"]),
    ("E) RWY 09/27 CLOSED EXC FOR LANDING", ["09", "27"]),
    ("E) ALL RWY CLSD", ["ALL"]),
    ("E) RWY CLSD", []),
    ("E) ILS RWY 05L CLSD", []),
    ("E) RWY 05L CLSD. TWY B CLSD", ["05L"]),
])
def test_closed_runway_extraction(text, runways):
    assert analyze_closure(_body(text))[1] == runways


def test_summarize_closures_ignores_upcoming_and_expired():
    items = [
        {"id": "1", "state": "active", "category": CAT_RWY_CLOSED, "closed_runways": ["05L"], "aerodrome_closed": False},
        {"id": "2", "state": "upcoming", "category": CAT_RWY_CLOSED, "closed_runways": ["09"], "aerodrome_closed": False},
        {"id": "3", "state": "unknown", "category": CAT_AD_CLOSED, "closed_runways": [], "aerodrome_closed": True},
    ]
    s = summarize_closures(items)
    assert s["closed_runways"] == ["05L"] and s["aerodrome_closed"] is True
    assert s["notam_ids"] == ["1", "3"]
    assert summarize_closures(None) == {"aerodrome_closed": False, "closed_runways": [], "notam_ids": []}


def test_process_notams_exposes_structured_fields():
    out = process_notams({"notamList": [{"notamNumber": "X", "icaoMessage": "E) RWY 05L/23R CLSD",
                                         "startDate": "01/01/2020 0000", "endDate": "PERM"}]})
    assert out[0]["closed_runways"] == ["05L", "23R"] and out[0]["aerodrome_closed"] is False


# ---------------- 每日排程（D 欄位）----------------
from datetime import datetime, timezone  # noqa: E402

from notam_parser import in_schedule, parse_schedule, process_notams, summarize_closures  # noqa: E402


def _n(d_field, body="ALL RWY CLSD"):
    d = f"\r\nD) {d_field}" if d_field is not None else ""
    return {"notamNumber": "A1/26", "startDate": "12/01/2026 0000", "endDate": "12/31/2026 2359",
            "icaoMessage": ("A1/26 NOTAMN\r\nQ) RCAA/QMRLC/IV/NBO/A/000/999/2505N12114E005\r\n"
                            f"A) RCTP\r\nB) 2612010000 C) 2612312359{d}\r\nE) {body}")}


def _at(h, m=0, day=8):  # 2026-12-08 是星期二
    return datetime(2026, 12, day, h, m, tzinfo=timezone.utc)


def test_daily_window_only_closes_inside_the_window():
    item = {"notamList": [_n("DLY 1900-2000")]}  # UTC 19–20 = 台灣 03–04
    for h, m, closed in [(18, 59, False), (19, 0, True), (19, 59, True), (20, 0, False), (7, 30, False)]:
        out = process_notams(item, now=_at(h, m))
        assert out[0]["schedule"] == "DLY 1900-2000"
        assert out[0]["schedule_active"] is closed
        assert bool(summarize_closures(out)["closed_runways"]) is closed, (h, m)


def test_no_schedule_means_closed_whole_validity_period():
    out = process_notams({"notamList": [_n(None)]}, now=_at(7, 30))
    assert out[0]["schedule_active"] is None
    assert summarize_closures(out)["closed_runways"] == ["ALL"]


def test_schedule_crossing_midnight_and_weekdays():
    kind, w, d, _ = parse_schedule(_n("MON-FRI 2300-0100")["icaoMessage"])
    assert kind == "windows" and d == {0, 1, 2, 3, 4}
    assert in_schedule(w, d, _at(23, 30, day=8))      # 週二 23:30
    assert in_schedule(w, d, _at(0, 30, day=9))       # 週三 00:30（週二那段的延續）
    assert in_schedule(w, d, _at(0, 30, day=12))      # 週六 00:30（週五那段的延續）
    assert not in_schedule(w, d, _at(0, 30, day=13))  # 週日 00:30（週六不在 MON-FRI）
    assert not in_schedule(w, d, _at(12, 0, day=8))


def test_h24_and_unparseable_schedules_stay_conservative():
    out = process_notams({"notamList": [_n("H24")]}, now=_at(7, 30))
    assert out[0]["schedule_active"] is True
    for weird in ("JAN 05 12 19 0800-1200", "SR-SS", "DLY 1900-2000 EXC SUN"):
        out = process_notams({"notamList": [_n(weird)]}, now=_at(7, 30))
        assert out[0]["schedule_active"] is None and out[0]["schedule_unparsed"] is True, weird
        assert summarize_closures(out)["closed_runways"] == ["ALL"], weird  # 看不懂就不要放行


def test_dly_inside_e_text_is_understood_when_no_d_field():
    out = process_notams({"notamList": [_n(None, body="ALL RWY CLSD DLY 1900-2000")]}, now=_at(7, 30))
    assert out[0]["schedule"] == "DLY 1900-2000" and out[0]["schedule_active"] is False
    assert summarize_closures(out)["closed_runways"] == []
