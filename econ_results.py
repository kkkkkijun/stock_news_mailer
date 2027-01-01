"""경제지표 일정과 발표 결과 수집 (FXStreet 캘린더 API, 무키).

data/econ/*.csv 의 Id 와 API 의 eventDate id 가 동일하므로 id 로 정확히 붙인다.
높음(HIGH) · 미국/한국/일본 지표만 저장 → data/econ_results.json
  { "<id>": {"name":..., "dt":"UTC ISO", "act":"48.7", "cons":"49.0", "prev":"48.0",
             "act_n":48.7, "cons_n":49.0} }
브리핑 발행(main.py) 때 refresh() 호출 → 지난 며칠 결과 + 향후 예상치를 병합 저장.

입력: FXStreet 캘린더 API
출력: data/econ_results.json, data/econ_calendar.json
실행: python econ_results.py (refresh() 실행 후 결과 건수 출력). 평소엔 main.py가 refresh() 호출
관련: main.py, publish_site.py, netutil.py
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import netutil

log = logging.getLogger(__name__)

API = "https://calendar-api.fxstreet.com/en/api/v1/eventDates/{a}/{b}"
HDR = {"Referer": "https://www.fxstreet.com/", "Origin": "https://www.fxstreet.com",
       "User-Agent": "Mozilla/5.0"}
BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "data", "econ_results.json")
CALENDAR = os.path.join(BASE, "data", "econ_calendar.json")
CCY = {"USD", "KRW", "JPY"}


def _num(v):
    if v is None:
        return None
    s = f"{float(v):.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def fmt(v: float | None, unit: str | None, potency: str | None) -> str | None:
    """FXStreet 수치 → 표시 문자열. potency(K/M/B) + unit($/%)."""
    s = _num(v)
    if s is None:
        return None
    if potency in ("K", "M", "B"):
        s += potency
    if unit == "%":
        s += "%"
    elif unit == "$":
        s = ("-$" + s[1:]) if s.startswith("-") else ("$" + s)
    return s


def load() -> dict[str, Any]:
    try:
        with open(OUT, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(data, f, ensure_ascii=False, indent=0)
    os.replace(f.name, path)


def _window(items, start, end):
    """완전한 응답만 반영한다. 구간은 UTC 기준 [start, end)."""
    if not isinstance(items, list) or not items:
        raise ValueError("empty calendar response")
    events, results = {}, {}
    for it in items:
        if it["currencyCode"] not in CCY:
            continue
        key, name, impact = it["id"], it["name"], it["volatility"]
        if not isinstance(key, str) or not key or not isinstance(name, str) or not name or impact not in ("HIGH", "MEDIUM", "LOW", "NONE"):
            raise ValueError("invalid calendar event")
        dt = datetime.fromisoformat(it["dateUtc"].replace("Z", "+00:00"))
        if not start <= dt < end:
            continue
        events[key] = {"dt": dt.astimezone(timezone.utc).isoformat(), "name": name, "impact": impact,
                       "cur": it["currencyCode"], "tentative": bool(it.get("isTentative"))}
        if impact != "HIGH":
            continue
        u, p = it.get("unit"), it.get("potency")
        prev = it.get("revised") if it.get("revised") is not None else it.get("previous")
        results[key] = {
            "name": name, "dt": it["dateUtc"],
            "act": fmt(it.get("actual"), u, p),
            "cons": fmt(it.get("consensus"), u, p),
            "prev": fmt(prev, u, p),
            "act_n": it.get("actual"), "cons_n": it.get("consensus"),
        }
    if not events:
        raise ValueError("no supported calendar events")
    return events, results


def refresh(days_back: int = 9, days_fwd: int = 45) -> str:
    """발표 결과와 일정을 한 번에 갱신하고 실패한 주의 이전 일정을 보존한다."""
    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=days_back)).replace(hour=0, minute=0, second=0, microsecond=0)
    end = (now + timedelta(days=days_fwd)).replace(hour=0, minute=0, second=0, microsecond=0)
    res = load()
    try:
        calendar = json.loads(Path(CALENDAR).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        calendar = {}
    events = {k: v for k, v in calendar.get("events", {}).items() if v["dt"] >= start.isoformat()}
    covered = {d for d in calendar.get("covered", []) if d >= start.date().isoformat()}
    failed, updates, got = [], {}, 0
    cur = start
    while cur < end:
        nxt = min(cur + timedelta(days=7), end)
        url = API.format(a=cur.strftime("%Y-%m-%dT%H:%M:%SZ"),
                         b=nxt.strftime("%Y-%m-%dT%H:%M:%SZ"))
        try:
            batch, values = _window(netutil.get(url, headers=HDR, timeout=20).json(), cur, nxt)
        except Exception:
            log.warning("[econ] fetch 실패 %s~%s", cur, nxt, exc_info=True)
            failed.append([cur.date().isoformat(), (nxt - timedelta(days=1)).date().isoformat()])
        else:
            # 취소된 일정은 성공한 구간에서만 제거. 변경 날짜가 다른 주로 넘어가도 ID당 한 건.
            events = {k: v for k, v in events.items() if not cur.isoformat() <= v["dt"] < nxt.isoformat()}
            covered.update((cur + timedelta(days=i)).date().isoformat() for i in range((nxt-cur).days))
            updates.update(batch)
            res.update(values)
            got += len(values)
        cur = nxt
    events.update(updates)
    cutoff = (now - timedelta(days=120)).strftime("%Y-%m-%dT")
    if updates:
        _save(OUT, {k: v for k, v in res.items() if (v.get("dt") or "9") >= cutoff})
    _save(CALENDAR, {"checked": now.isoformat(), "failed": failed, "covered": sorted(covered),
                     "success": now.isoformat() if not failed else calendar.get("success"),
                     "events": events})
    return f"일정 {len(updates)}건 · 주요 지표 {got}건 · 실패 구간 {len(failed)}개"


if __name__ == "__main__":
    from settings import configure_logging
    configure_logging()
    print(refresh())
