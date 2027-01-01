"""선택 E2E: Playwright와 Chromium 설치 후 pytest로 실행."""
import json
import shutil
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from news_brief import analyze, render_section
from render import clock, config
from render.layout import render_html


def test_briefing_browser(tmp_path, monkeypatch):
    sync = pytest.importorskip("playwright.sync_api")
    chromium = shutil.which("chromium")
    if not chromium:
        pytest.skip("Chromium required")
    client = Mock()
    response = Mock()
    response.message.content = json.dumps({"picks": [
        {"index": 0, "headline": "연준 기준금리 동결", "summary": "기준금리를 유지했다.",
         "easy": "돈을 빌릴 때 기준이 되는\n금리가 <그대로>예요."},
        {"index": 1, "headline": "아파트 거래 증가", "summary": "거래가 늘었다."},
    ]})
    client.chat.completions.create.return_value.choices = [response]
    pool = [{"title": title, "publisher": "테스트"} for title in ("금리", "거래")]
    today, picks, outlook = analyze(pool, client, role="기자", theme_options="경제", top_n=2)
    body = "\n\n".join(render_section(header, today, picks, outlook, "[오늘 한눈에]")
                       for header in ("💹 경제 PART", "🌐 코인시장 PART", "🏘️ 부동산 PART"))
    monkeypatch.setattr(clock, "now", lambda: config.KST.localize(datetime(2027, 1, 1)))
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "ECON_DIR", str(tmp_path))
    body += "\n📈 해외주식 PART\n📰 [TSLA] 차량 판매\n→ 전기차 판매 증가"
    (tmp_path / "2027-01-01-am.txt").write_text(
        "2027-01-01T00:00:00+09:00\n\n💹 경제 PART\n[오늘 한눈에]\n경제 요약입니다.")
    html = render_html(body, schedule=True)
    assets = Path(config.DOCS_DIR) / "assets"

    def serve(route):
        url = route.request.url.split("?")[0]
        if url == "http://localhost/":
            route.fulfill(content_type="text/html; charset=utf-8", body=html)
        elif url.startswith("http://localhost/assets/") and url.endswith((".js", ".css")):
            route.fulfill(path=assets / Path(url).name)
        else:
            route.abort()
    with sync.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium)
        for width in (390, 1366):
            page = browser.new_page(viewport={"width": width, "height": 850})
            page.set_default_timeout(15000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.route("**/*", serve)
            page.goto("http://localhost/")
            page.locator(".weekly summary").click()
            assert page.locator(".weekly li").is_visible()
            assert "자동 갱신" in page.locator(".updates").inner_text()
            for tab in ("뉴스", "부동산"):
                page.get_by_role("button", name=tab, exact=True).click()
                line = page.locator(".panel.on .easy:visible").first
                assert "금리가 <그대로>예요." in line.inner_text()
                assert line.locator("strong").inner_text() == "즉"
                assert page.locator(".panel.on .easy").count() == (2 if tab == "뉴스" else 1)
            page.locator("#re .related summary").click()
            page.locator("#re [data-stock=TSLA]").click()
            assert page.locator("#os .qtab.sel[data-t=TSLA]").is_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.get_by_role("button", name="일정", exact=True).click()
            assert "표시할 경제지표가 없습니다" in page.locator("#tpS").inner_text()
            assert page.locator(".cal-title").inner_text() == "2027년 1월"
            page.locator('#tpS [data-sub="res"]').first.click()
            assert page.locator(".res-col").is_visible()
            assert not errors
            page.close()
        browser.close()
