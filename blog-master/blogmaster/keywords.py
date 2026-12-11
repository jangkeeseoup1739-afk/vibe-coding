"""1단계: 키워드 분석 및 블로그 주제 선정.

수집 소스 (있는 것부터 자동 선택)
  searchad : 네이버 검색광고 API  -> 월검색량(PC/모바일)
  openapi  : 네이버 검색 API      -> 블로그 문서수(경쟁도)
  handoff  : 외부 도구(Uplika MCP 등)가 채워 넣을 요청서 생성

판정 기준
  경쟁도 = 블로그 문서수 / 월검색량  (낮을수록 상위노출 쉬움)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

import requests

SEARCHAD_HOST = "https://api.searchad.naver.com"
OPENAPI_BLOG = "https://openapi.naver.com/v1/search/blog.json"
TIMEOUT = 20


# ──────────────────────────────────────────────────────────────
# 데이터 모델
# ──────────────────────────────────────────────────────────────
@dataclass
class KeywordStat:
    keyword: str
    monthly_pc: int | None = None
    monthly_mobile: int | None = None
    monthly_total: int | None = None
    doc_count: int | None = None
    competition: float | None = None     # 문서수 / 검색량
    grade: str = "미측정"
    reason: str = ""
    source: str = ""

    def score(self) -> float:
        """주제 선정용 점수. 검색량 크고 경쟁도 낮을수록 높다."""
        if not self.monthly_total or self.competition is None:
            return 0.0
        import math
        return round(math.log10(self.monthly_total + 10) / (self.competition + 0.3), 3)


GRADES = [
    # (상한 경쟁도, 등급, 설명)
    (0.5, "최고", "검색은 되는데 글이 거의 없습니다. 바로 쓰세요."),
    (2.0, "좋음", "경쟁이 느슨합니다. 제목에 키워드를 정확히 넣으면 상위권 가능."),
    (8.0, "보통", "상위노출 가능하지만 내용 품질로 승부해야 합니다."),
    (30.0, "어려움", "이미 글이 많습니다. 세부 키워드로 쪼개는 편이 낫습니다."),
    (float("inf"), "포화", "레드오션입니다. 다른 키워드를 추천합니다."),
]

# 실측으로 확인된 임계값
VOLUME_FLOOR = 20        # 검색광고 API 의 최소 표시값. 이 값이면 사실상 '검색 안 됨'
VOLUME_MIN = 100         # 이 아래면 1위를 해도 유입이 없다
DOC_WALL = 100_000       # 문서가 이만큼이면 비율과 무관하게 뚫기 어렵다
DOC_HEAVY = 20_000       # 상위 블로그들이 이미 자리를 잡은 수준


def judge(stat: KeywordStat) -> KeywordStat:
    """등급 판정.

    비율(문서수/검색량)만 보면 안 된다. 실측해 보니 '위반건축물 양성화'처럼
    비율은 0.24로 좋아도 문서가 2만 개가 넘으면 뚫기 어렵다.
    그래서 절대 문서수도 함께 본다.
    """
    v, d = stat.monthly_total, stat.doc_count

    if v is None:
        stat.grade, stat.reason = "미측정", "월검색량을 못 가져왔습니다. 철자가 다를 수 있습니다."
        return stat

    if v <= VOLUME_FLOOR:
        stat.grade = "검색없음"
        stat.reason = (f"월 {v}회로 최소 표시값 수준입니다. "
                       "1위를 해도 들어올 사람이 없습니다.")
        return stat
    if v < VOLUME_MIN:
        stat.grade = "검색없음"
        stat.reason = f"월 {v}회. 써도 유입이 거의 없습니다."
        return stat

    if d is None:
        stat.grade, stat.reason = "검색량만", f"월 {v:,}회. 경쟁도는 측정하지 못했습니다."
        return stat

    stat.competition = round(d / max(v, 1), 3)
    base = f"월 {v:,}회 / 문서 {d:,}개 (경쟁도 {stat.competition})"

    # 절대 문서수 우선 판정
    if d >= DOC_WALL:
        stat.grade = "벽"
        stat.reason = f"{base} · 문서가 10만 개를 넘습니다. 비율과 상관없이 뚫기 어렵습니다."
        return stat
    if d >= DOC_HEAVY and stat.competition >= 2.0:
        stat.grade = "어려움"
        stat.reason = f"{base} · 문서가 2만 개를 넘습니다. 세부 키워드로 쪼개세요."
        return stat

    for limit, grade, reason in GRADES:
        if stat.competition < limit:
            stat.grade = grade
            stat.reason = f"{base} · {reason}"
            break
    return stat


# ──────────────────────────────────────────────────────────────
# 소스 1) 네이버 검색광고 API - 월검색량
# ──────────────────────────────────────────────────────────────
def _searchad_headers(api_key: str, secret: str, customer_id: str,
                      method: str, uri: str) -> dict[str, str]:
    ts = str(round(time.time() * 1000))
    msg = f"{ts}.{method}.{uri}"
    sign = base64.b64encode(
        hmac.new(secret.encode(), msg.encode(), hashlib.sha256).digest()).decode()
    return {
        "X-Timestamp": ts,
        "X-API-KEY": api_key,
        "X-Customer": str(customer_id),
        "X-Signature": sign,
        "Content-Type": "application/json; charset=UTF-8",
    }


def _to_int(v: Any) -> int | None:
    """검색광고 API는 10 미만을 '< 10' 문자열로 준다."""
    if v is None:
        return None
    if isinstance(v, int):
        return v
    s = str(v).replace(",", "").strip()
    if s.startswith("<"):
        return 5
    return int(s) if s.isdigit() else None


def fetch_searchad(keywords: list[str], api_key: str, secret: str,
                   customer_id: str) -> dict[str, dict[str, int | None]]:
    """월검색량 조회. 한 번에 5개까지라 묶어서 보낸다."""
    out: dict[str, dict[str, int | None]] = {}
    uri = "/keywordstool"
    for i in range(0, len(keywords), 5):
        chunk = [re.sub(r"\s+", "", k) for k in keywords[i:i + 5]]
        params = {"hintKeywords": ",".join(chunk), "showDetail": "1"}
        r = requests.get(
            SEARCHAD_HOST + uri,
            params=params,
            headers=_searchad_headers(api_key, secret, customer_id, "GET", uri),
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        for row in r.json().get("keywordList", []):
            pc = _to_int(row.get("monthlyPcQcCnt"))
            mo = _to_int(row.get("monthlyMobileQcCnt"))
            out[row["relKeyword"]] = {
                "pc": pc, "mobile": mo,
                "total": (pc or 0) + (mo or 0) if (pc or mo) else None,
            }
        time.sleep(0.3)   # 네이버 호출 간격 예절
    return out


# ──────────────────────────────────────────────────────────────
# 소스 2) 네이버 검색 API - 블로그 문서수
# ──────────────────────────────────────────────────────────────
def fetch_doc_counts(keywords: Iterable[str], client_id: str,
                     client_secret: str) -> dict[str, int]:
    headers = {"X-Naver-Client-Id": client_id,
               "X-Naver-Client-Secret": client_secret}
    out: dict[str, int] = {}
    for kw in keywords:
        r = requests.get(OPENAPI_BLOG, params={"query": kw, "display": 1},
                         headers=headers, timeout=TIMEOUT)
        if r.status_code != 200:
            continue
        out[kw] = int(r.json().get("total", 0))
        time.sleep(0.12)
    return out


# ──────────────────────────────────────────────────────────────
# 소스 3) 핸드오프 - 외부 도구가 채워 넣는 요청서
# ──────────────────────────────────────────────────────────────
HANDOFF_NOTE = (
    "이 파일의 keywords 각 항목에 monthly_total / doc_count 를 채워 "
    "같은 경로에 저장한 뒤 `blogmaster keywords --from-handoff` 를 실행하세요. "
    "Uplika MCP의 research_naver_keywords 결과를 그대로 옮겨 넣어도 됩니다."
)


def make_handoff(keywords: list[str], path: Path) -> Path:
    payload = {
        "_note": HANDOFF_NOTE,
        "keywords": [{"keyword": k, "monthly_total": None, "doc_count": None}
                     for k in keywords],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_handoff(path: Path) -> list[KeywordStat]:
    data = json.loads(path.read_text(encoding="utf-8"))
    stats = []
    for row in data.get("keywords", []):
        s = KeywordStat(
            keyword=row["keyword"],
            monthly_total=row.get("monthly_total"),
            doc_count=row.get("doc_count"),
            source="handoff",
        )
        stats.append(judge(s))
    return sorted(stats, key=lambda x: x.score(), reverse=True)


# ──────────────────────────────────────────────────────────────
# 통합 분석
# ──────────────────────────────────────────────────────────────
def analyze(keywords: list[str], secrets) -> list[KeywordStat]:
    """가진 키에 맞춰 가능한 데이터를 모아 판정한다."""
    volumes: dict[str, dict[str, int | None]] = {}
    docs: dict[str, int] = {}
    used: list[str] = []

    if secrets.has_searchad():
        try:
            volumes = fetch_searchad(keywords, secrets.naver_ad_api_key,
                                     secrets.naver_ad_secret_key,
                                     secrets.naver_ad_customer_id)
            used.append("searchad")
        except Exception as e:  # 네트워크/권한 문제여도 파이프라인은 계속
            print(f"[경고] 검색광고 API 실패: {e}")

    if secrets.has_openapi():
        try:
            docs = fetch_doc_counts(keywords, secrets.naver_openapi_client_id,
                                    secrets.naver_openapi_client_secret)
            used.append("openapi")
        except Exception as e:
            print(f"[경고] 검색 API 실패: {e}")

    stats = []
    for kw in keywords:
        norm = re.sub(r"\s+", "", kw)
        v = volumes.get(norm) or volumes.get(kw) or {}
        s = KeywordStat(
            keyword=kw,
            monthly_pc=v.get("pc"),
            monthly_mobile=v.get("mobile"),
            monthly_total=v.get("total"),
            doc_count=docs.get(kw),
            source="+".join(used) or "none",
        )
        stats.append(judge(s))
    return sorted(stats, key=lambda s: s.score(), reverse=True)


# ──────────────────────────────────────────────────────────────
# 주제 선정
# ──────────────────────────────────────────────────────────────
WRITABLE = {"최고", "좋음", "보통", "검색량만"}   # 벽/포화/어려움/검색없음 은 제외


def read_written_topics(path: Path) -> list[str]:
    if not path.exists():
        return []
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip().lstrip("-").strip()
        if line:
            lines.append(line)
    return lines


def _tokens(text: str) -> set[str]:
    return {t for t in re.split(r"[^0-9A-Za-z가-힣]+", text) if len(t) >= 2}


def is_duplicate(candidate: str, written: list[str], threshold: float = 0.6) -> tuple[bool, str]:
    """이미 쓴 주제와 겹치는지 단어 기준으로 확인."""
    ct = _tokens(candidate)
    if not ct:
        return False, ""
    for w in written:
        wt = _tokens(w)
        if not wt:
            continue
        overlap = len(ct & wt) / len(ct)
        if overlap >= threshold:
            return True, w
    return False, ""


def pick_topic(stats: list[KeywordStat], written: list[str],
               keyword_sets: int = 1) -> dict[str, Any]:
    """메인 키워드 1개 + 보조 키워드 2~5개로 한 편의 주제를 만든다."""
    usable = [s for s in stats if s.grade in WRITABLE]
    if not usable:
        raise SystemExit(
            "쓸 만한 키워드가 없습니다. 키워드를 더 넣거나 세부 키워드로 쪼개 보세요.")

    main = None
    skipped = []
    for s in usable:
        dup, which = is_duplicate(s.keyword, written)
        if dup:
            skipped.append({"keyword": s.keyword, "duplicate_of": which})
            continue
        main = s
        break
    if main is None:
        raise SystemExit(
            "후보가 모두 이미 쓴 주제와 겹칩니다.\n겹친 목록: "
            + ", ".join(f"{x['keyword']} ≈ {x['duplicate_of']}" for x in skipped))

    subs = [s for s in usable if s.keyword != main.keyword][:5]
    return {
        "main_keyword": asdict(main),
        "sub_keywords": [asdict(s) for s in subs],
        "skipped_duplicates": skipped,
        "all_stats": [asdict(s) for s in stats],
    }
