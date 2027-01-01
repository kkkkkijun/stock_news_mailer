from datetime import datetime, timezone
import json
from types import SimpleNamespace
from unittest.mock import Mock

import econ_results as econ
import news_brief
from render import config
from render.files import _load_econ_events
from render.insights import calendar_status, related_stocks, week_prompt, weekly
from render.schedule import _indicator_help


class Fixed(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 31, 14, tzinfo=timezone.utc).astimezone(tz)


def test_calendar_rollover_partial_failure_and_cancellation(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "ECON_DIR", str(tmp_path))
    monkeypatch.setattr(econ, "OUT", tmp_path / "results.json")
    path = tmp_path / "econ_calendar.json"
    monkeypatch.setattr(econ, "CALENDAR", path)
    monkeypatch.setattr(econ, "datetime", Fixed)
    row = {"currencyCode": "USD", "name": "Consumer Price Index (MoM)",
           "id": "first", "dateUtc": "2026-12-31T16:00:00Z", "volatility": "HIGH"}
    later = dict(row, id="second", dateUtc="2027-01-10T16:00:00Z", volatility="LOW")
    response = Mock()
    response.json.side_effect = [[row], [later], [dict(row, id="new")], [], [], []]
    monkeypatch.setattr(econ.netutil, "get", lambda *a, **kw: response)
    econ.refresh(0, 14)
    now = Fixed.now(config.KST)
    months = _load_econ_events(now)
    assert len(months) == 1 and months[0][0] == "2027-01"
    assert months[0][2][0]["dt"].hour == 1
    assert not calendar_status(now)
    econ.refresh(0, 14)
    assert set(json.loads(path.read_text())["events"]) == {"second", "new"}
    assert "갱신 실패" in calendar_status(now)
    econ.refresh(0, 14)
    assert len(_load_econ_events(now)[0][2]) == 2
    assert len(json.loads(path.read_text())["failed"]) == 2


def test_week_dedup_and_time_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    for day, slot, hour in [("2026-12-25", "am", 6), ("2026-12-26", "am", 6),
                            ("2026-12-26", "pm", 17), ("2027-01-01", "am", 6),
                            ("2027-01-01", "pm", 17)]:
        (tmp_path / f"{day}-{slot}.txt").write_text(
            f"{day}T{hour:02d}:30:00+09:00\n\n💹 경제 PART\n[오늘 한눈에]\n{day}{slot} 요약입니다. 두 번째.\n"
            f"[핵심 뉴스]\n1. (금리) <테스트> {day}{slot}")
    now = config.KST.localize(datetime(2027, 1, 1, 11))
    html = weekly(now)
    assert "금리 2일" in html and "2026-12-26pm" in html and "&lt;테스트&gt;" in html
    assert "2026-12-25" not in html and "2027-01-01pm" not in html
    assert "두 번째" not in html
    assert "새 브리핑" in week_prompt(now, "💹 경제 PART\n[오늘 한눈에]\n새 브리핑")
    assert "&lt;흐름&gt;" in weekly(now, [("💹 경제 PART", ["주간 흐름: <흐름>"])])


def test_empty_feed_and_failed_feed_are_distinct(monkeypatch):
    args = dict(header="💹 경제 PART", queries=[("x", "ko", "KR", "KR:ko")],
                role="기자", theme_options="금리", client=Mock())
    feed = SimpleNamespace(status=200, entries=[], bozo=False)
    monkeypatch.setattr(news_brief.feedparser, "parse", lambda url: feed)
    assert "수집된 뉴스가 없습니다" in news_brief.build_briefing(**args)
    feed.status = 503
    assert "수집에 실패" in news_brief.build_briefing(**args)


def test_indicator_and_connections_are_specific():
    assert "지난달" in _indicator_help("Consumer Price Index (MoM)")
    assert "식품" in _indicator_help("Core Personal Consumption Expenditures - Price Index (YoY)")
    assert not _indicator_help("Unknown")
    item = {"title": "전기차 판매 증가", "desc": ""}
    assert "TSLA" in related_stocks(item, ["TSLA"])
    assert not related_stocks(item, ["RKLB"])
