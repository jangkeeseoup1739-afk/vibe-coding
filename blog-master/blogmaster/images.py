"""3단계: 문단별 관련 이미지 검색 및 배치.

제공자(provider)
  cards   : 섹션 내용으로 정보카드를 직접 렌더링 (기본값, API 키 불필요, 저작권 문제 없음)
  pexels  : PEXELS_API_KEY 필요
  pixabay : PIXABAY_API_KEY 필요
  local   : 지정 폴더의 이미지를 순서대로 사용

배치 규칙: 커버 1장 -> 각 섹션 앞 1장. 네이버 상한 40장을 넘지 않는다.
"""
from __future__ import annotations

import json
import re
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import requests

from .config import TEMPLATES_DIR, NAVER_MAX_IMAGES

TIMEOUT = 30


@dataclass
class Placed:
    section_index: int           # 0-based. -1 은 커버
    media_file: str              # 로컬 파일명
    alt: str
    provider: str
    query: str = ""
    credit: str = ""             # 저작권 표기 (스톡 사진일 때)
    source_url: str = ""
    media_id: str | None = None  # 업로드 후 채워지는 Uplika media id


# ──────────────────────────────────────────────────────────────
# 제공자 1) 정보카드 직접 생성  (기본)
# ──────────────────────────────────────────────────────────────
def build_card_specs(draft: dict[str, Any]) -> list[dict[str, Any]]:
    """원고의 card 지정을 렌더링용 스펙으로 바꾼다."""
    specs = []
    for i, s in enumerate(draft.get("sections", [])):
        card = s.get("card") or {}
        ctype = card.get("type", "none")
        if ctype == "none" or not card.get("data"):
            continue
        data = dict(card["data"])
        data.setdefault("source", f"자료 : 공식 발표 기준 · {draft.get('_asof','')}".strip(" ·"))
        specs.append({
            "id": f"card{i+1}",
            "type": ctype,
            "heading": s.get("heading", ""),
            "section_index": -1 if ctype == "cover" else i,
            "data": data,
        })
    return specs


def render_cards(specs: list[dict[str, Any]], out_dir: Path,
                 scale: int = 2) -> list[Placed]:
    """Jinja2 + Playwright(Chromium)로 카드를 JPG로 떨어뜨린다."""
    if not specs:
        return []
    from jinja2 import Environment, FileSystemLoader, select_autoescape

    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)),
                      autoescape=select_autoescape(["html"]))
    html = env.get_template("cards.html.j2").render(cards=specs)
    html_path = out_dir / "_cards.html"
    html_path.write_text(html, encoding="utf-8")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SystemExit(
            "playwright 가 없습니다. 아래 두 줄을 실행하세요.\n"
            "  pip install playwright\n"
            "  playwright install chromium")

    # 미리 설치된 Chromium 경로를 쓸 수 있게 한다 (CHROMIUM_PATH 환경변수)
    import os
    launch_kw: dict[str, Any] = {"args": ["--no-sandbox"]}
    exe = os.getenv("CHROMIUM_PATH", "").strip()
    if exe and Path(exe).exists():
        launch_kw["executable_path"] = exe

    placed: list[Placed] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_kw)
        page = browser.new_page(viewport={"width": 1240, "height": 900},
                                device_scale_factor=scale)
        page.goto(html_path.as_uri())
        page.wait_for_timeout(1200)          # 웹폰트 로딩 대기
        try:
            page.wait_for_function("document.fonts.ready", timeout=5000)
        except Exception:
            pass
        for n, spec in enumerate(specs, 1):
            fname = f"{n:02d}-{spec['type']}.jpg"
            el = page.locator(f"#{spec['id']}")
            el.screenshot(path=str(out_dir / fname), type="jpeg", quality=92)
            placed.append(Placed(
                section_index=spec["section_index"],
                media_file=fname,
                alt=spec.get("heading") or spec["type"],
                provider="cards",
            ))
        browser.close()
    return placed


# ──────────────────────────────────────────────────────────────
# 제공자 2) 스톡 사진 (키가 있을 때만)
# ──────────────────────────────────────────────────────────────
def search_pexels(query: str, api_key: str) -> dict[str, str] | None:
    r = requests.get("https://api.pexels.com/v1/search",
                     params={"query": query, "per_page": 1, "orientation": "landscape"},
                     headers={"Authorization": api_key}, timeout=TIMEOUT)
    if r.status_code != 200:
        return None
    photos = r.json().get("photos") or []
    if not photos:
        return None
    ph = photos[0]
    return {
        "download_url": ph["src"]["large2x"],
        "credit": f"Photo by {ph['photographer']} on Pexels",
        "source_url": ph["url"],
    }


def search_pixabay(query: str, api_key: str) -> dict[str, str] | None:
    r = requests.get("https://pixabay.com/api/",
                     params={"key": api_key, "q": query, "image_type": "photo",
                             "orientation": "horizontal", "per_page": 3, "safesearch": "true"},
                     timeout=TIMEOUT)
    if r.status_code != 200:
        return None
    hits = r.json().get("hits") or []
    if not hits:
        return None
    h = hits[0]
    return {
        "download_url": h.get("largeImageURL") or h["webformatURL"],
        "credit": f"Image by {h.get('user','Pixabay')} on Pixabay",
        "source_url": h.get("pageURL", ""),
    }


def download(url: str, dest: Path) -> bool:
    try:
        r = requests.get(url, timeout=TIMEOUT, stream=True)
        r.raise_for_status()
        with dest.open("wb") as f:
            for chunk in r.iter_content(65536):
                f.write(chunk)
        return True
    except Exception as e:
        print(f"[경고] 이미지 내려받기 실패 ({url[:60]}...): {e}")
        return False


def fetch_stock(draft: dict[str, Any], out_dir: Path, provider: str,
                secrets) -> list[Placed]:
    placed: list[Placed] = []
    for i, s in enumerate(draft.get("sections", [])):
        q = (s.get("image_query") or s.get("heading") or "").strip()
        if not q:
            continue
        hit = None
        if provider == "pexels" and secrets.pexels_api_key:
            hit = search_pexels(q, secrets.pexels_api_key)
        elif provider == "pixabay" and secrets.pixabay_api_key:
            hit = search_pixabay(q, secrets.pixabay_api_key)
        if not hit:
            print(f"[알림] '{q}' 사진을 찾지 못했습니다. 이 섹션은 사진 없이 갑니다.")
            continue
        fname = f"{i+1:02d}-photo.jpg"
        if not download(hit["download_url"], out_dir / fname):
            continue
        placed.append(Placed(section_index=i, media_file=fname,
                             alt=s.get("heading") or q, provider=provider,
                             query=q, credit=hit["credit"],
                             source_url=hit["source_url"]))
    return placed


# ──────────────────────────────────────────────────────────────
# 제공자 3) 로컬 폴더
# ──────────────────────────────────────────────────────────────
def fetch_local(draft: dict[str, Any], out_dir: Path, folder: Path) -> list[Placed]:
    exts = {".jpg", ".jpeg", ".png", ".webp"}
    files = sorted(f for f in folder.iterdir() if f.suffix.lower() in exts)
    if not files:
        raise SystemExit(f"폴더에 이미지가 없습니다: {folder}")
    placed = []
    for i, s in enumerate(draft.get("sections", [])):
        if i >= len(files):
            break
        src = files[i]
        fname = f"{i+1:02d}-{src.name}"
        shutil.copy2(src, out_dir / fname)
        placed.append(Placed(section_index=(-1 if i == 0 else i), media_file=fname,
                             alt=s.get("heading", ""), provider="local",
                             source_url=str(src)))
    return placed


# ──────────────────────────────────────────────────────────────
# 통합
# ──────────────────────────────────────────────────────────────
def collect(draft: dict[str, Any], out_dir: Path, provider: str,
            secrets, local_dir: Path | None = None) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)

    if provider == "cards":
        specs = build_card_specs(draft)
        if not specs:
            raise SystemExit(
                "원고에 카드 데이터가 없습니다. --provider pexels 또는 local 을 쓰세요.")
        placed = render_cards(specs, out_dir)
    elif provider in ("pexels", "pixabay"):
        placed = fetch_stock(draft, out_dir, provider, secrets)
    elif provider == "local":
        placed = fetch_local(draft, out_dir, Path(local_dir or "."))
    else:
        raise SystemExit(f"알 수 없는 provider: {provider}")

    if len(placed) > NAVER_MAX_IMAGES:
        print(f"[알림] 이미지가 {len(placed)}장입니다. 네이버 상한 {NAVER_MAX_IMAGES}장까지만 씁니다.")
        placed = placed[:NAVER_MAX_IMAGES]

    credits = [p.credit for p in placed if p.credit]
    return {
        "provider": provider,
        "count": len(placed),
        "placed": [asdict(p) for p in placed],
        "credits": sorted(set(credits)),
    }
