"""저장된 브리핑에서 주간 흐름과 관심 종목별 확인 포인트를 만든다."""
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from render import config
from render.common import _e
from render.files import _calendar_cache, _load_body
from render.parse import _parse_part, _split_sections


def calendar_range():
    cache = _calendar_cache()
    covered = cache.get("covered")
    if not covered:
        return ""
    return (f'경제지표 수집 범위 · {covered[0]} ~ {covered[-1]} (UTC)')


def calendar_status(now):
    cache = _calendar_cache()
    try:
        checked = datetime.fromisoformat(cache["checked"]).astimezone(config.KST)
    except (KeyError, TypeError, ValueError):
        return "경제지표 자동 갱신을 확인할 수 없습니다. 저장된 일정만 표시합니다."
    if cache.get("failed"):
        ranges = ", ".join(f"{a[5:]}~{b[5:]}" for a, b in cache["failed"])
        return f"경제지표 갱신 실패 ({ranges} UTC) · 이전 일정이 표시되거나 일부 일정이 빠질 수 있습니다."
    if now - checked > timedelta(hours=24):
        return f"경제지표 갱신 지연 · 마지막 확인 {checked:%m/%d %H:%M} KST"
    return ""


# 기사 주제와 사업의 연결 고리만 설명한다. 주가 방향이나 직접적인 수혜를 추정하지 않는다.
_CONNECTIONS = (
    (("전기차", "배터리", "테슬라"), ("TSLA",),
     "전기차 가격과 보조금이 바뀌면 소비자가 실제로 내는 차값도 달라져요."),
    (("데이터센터", "데이터 센터", "AI 인프라", "인공지능 인프라", "광통신"),
     ("COHR", "AAOI", "IREN", "NVDA"), "데이터센터 투자는 서버와 광통신 장비 주문, 전산 시설 수요와 연결돼요."),
    (("우주", "위성", "발사체", "국방 예산"), ("RDW", "RKLB"),
     "정부의 우주 사업 예산이 실제 위성·발사 계약으로 이어지는지 살펴보세요."),
    (("전기료", "전기요금", "전력 가격", "비트코인 채굴"), ("IREN",),
     "전력 비용은 데이터센터와 채굴 시설을 운영하는 데 드는 비용에 영향을 줘요."),
    (("미국 금리", "미 기준금리", "연준", "미 국채", "미국 국채", "미 연방준비", "FOMC"),
     ("TSLA",), "미국 금리 변화가 자동차 할부 이자에 반영되면 구매자의 월 납입금이 달라질 수 있어요."),
    (("원/달러", "원·달러", "원달러", "달러/원"), None,
     "달러 주가가 그대로여도 원화로 환산한 보유 금액은 환율에 따라 달라져요."),
)


def related_stocks(item, watch):
    text = item["title"] + " " + item["desc"]
    for terms, symbols, reason in _CONNECTIONS:
        if not any(term in text for term in terms):
            continue
        matches = [t for t in watch if symbols is None or t in symbols]
        if matches:
            buttons = "".join(f'<button type="button" data-stock="{_e(t)}">{_e(t)}</button>'
                              for t in matches)
            return ('<details class="related"><summary>내 종목과 어떤 관계인가요?</summary>'
                    f'<p>{reason}</p><div>종목 뉴스 {buttons}</div></details>')
    return ""


def _week_data(asof):
    """한국 시간 발행일 포함 7일. 같은 날 두 회차의 같은 주제는 하루로 계산한다."""
    start = asof.date() - timedelta(days=6)
    topics = defaultdict(dict)
    daily = {}
    for i in range(7):
        day = start + timedelta(days=i)
        for slot in ("am", "pm"):
            path = Path(config.DATA_DIR) / f"{day}-{slot}.txt"
            if not path.is_file():
                continue
            try:
                stamp, body = _load_body(path)
                if not stamp or stamp.astimezone(config.KST) > asof:
                    continue
            except (OSError, ValueError):
                continue
            for name, lines in _split_sections(body):
                if "경제 PART" not in name:
                    continue
                summary, items, _, _ = _parse_part(lines)
                if summary:
                    first, end, _ = summary.partition("다. ")
                    daily[day] = first + end.strip()
                for item in items:
                    if item["label"] and item["title"]:
                        topics[item["label"]][day] = item["title"]
                        daily.setdefault(day, item["title"])
    return start, daily, topics


def week_prompt(asof, economy):
    """이번 회차의 원문이 아직 파일에 저장되기 전 호출한다."""
    _, daily, _ = _week_data(asof)
    for name, lines in _split_sections(economy):
        if "경제 PART" in name:
            summary = _parse_part(lines)[0]
            if summary:
                daily[asof.date()] = summary
    if len(daily) < 2:
        return ""
    return ("아래 날짜별 경제 요약만 근거로, 가장 많이 이어진 이슈와 기간 초반부터 "
            "마지막까지의 변화를 쉬운 한국어 두세 문장으로 정리해 줘. 전망은 사실과 "
            "구분하고 없는 수치나 인과관계, 투자 조언을 덧붙이지 마. 제목 없이 본문만 써 줘.\n"
            + "\n".join(f"{day} {text}" for day, text in daily.items()))


def weekly(asof, sections=()):
    start, daily, topics = _week_data(asof)
    overview = next((line.partition(":")[2].strip() for title, lines in sections
                     if "경제 PART" in title for line in lines if line.startswith("주간 흐름:")), "")
    label = f"{start:%m.%d} – {asof:%m.%d}"
    if not daily:
        return '<p class="notice">최근 7일 동안 요약할 경제 브리핑이 없습니다.</p>'
    top = sorted(topics, key=lambda key: len(topics[key]), reverse=True)[:3]
    frequent = [f"{_e(t)} {len(topics[t])}일" for t in top if len(topics[t]) > 1]
    lead = ("자주 다룬 주제  " + " · ".join(frequent) if frequent else _e(next(reversed(daily.values()))))
    timeline = "".join(f'<li><time>{day:%m.%d}</time><span>{_e(line)}</span></li>'
                       for day, line in reversed(daily.items()))
    comparison = f"<p>{_e(overview)}</p>" if overview else ""
    if frequent and not overview:
        trend = topics[top[0]]
        first, last = min(trend), max(trend)
        comparison = (f'<p>{first:%m/%d}  {_e(trend[first])}</p>'
                      f'<p>{last:%m/%d}  {_e(trend[last])}</p>')
    return (f'<details class="hm-card weekly"><summary><span>주간 경제 흐름</span>'
            f'<small>{label} · {len(daily)}일 집계</small><b>{lead}</b></summary>'
            + comparison + '<h3>날짜별 한 줄 요약</h3><ol>' + timeline + '</ol></details>')
