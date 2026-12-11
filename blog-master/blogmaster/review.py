"""5단계: 게시 전 사용자 최종 검수 요청.

자동 점검 결과 + 실제 글 모양을 HTML 한 장으로 만들어 보여준다.
승인/반려 기록은 파일로 남겨, 승인 없이는 발행 단계가 돌지 않게 한다.
"""
from __future__ import annotations

import re
import webbrowser
from pathlib import Path
from typing import Any

from .config import TEMPLATES_DIR
from .run import Run, now_kst


def build_review_html(run: Run, draft: dict[str, Any], images: dict[str, Any],
                      req: dict[str, Any], problems: list[str],
                      blog_name: str) -> Path:
    from jinja2 import Environment, FileSystemLoader, select_autoescape

    by_section: dict[int, list[str]] = {}
    for p in images.get("placed", []):
        by_section.setdefault(p["section_index"], []).append(p["media_file"])
    cover = (by_section.get(-1) or [None])[0]

    sections = []
    for i, s in enumerate(draft.get("sections", [])):
        sections.append({
            "heading": s.get("heading", ""),
            "paragraphs": [p.strip() for p in (s.get("body") or "").split("\n\n") if p.strip()],
            "images": by_section.get(i, []),
        })

    nb = req["options"]["naver_blog"]
    body_chars = len(re.sub(r"\s", "", "".join(
        s.get("body", "") for s in draft.get("sections", []))))

    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)),
                      autoescape=select_autoescape(["html"]))
    html = env.get_template("review.html.j2").render(
        run_id=run.run_id, blog_name=blog_name,
        title=nb["title"], summary=draft.get("summary", ""),
        sections=sections, cover=cover, tags=nb.get("tags", []),
        category=nb.get("category", "(미지정)"), open_type=nb.get("openType", "public"),
        problems=problems, warnings=draft.get("_warnings", []),
        stats={"body_chars": f"{body_chars:,}", "sections": len(sections),
               "images": images.get("count", 0), "tags": len(nb.get("tags", []))},
    )
    return run.save_text("review", html)


def open_in_browser(path: Path) -> bool:
    try:
        return webbrowser.open(path.as_uri())
    except Exception:
        return False


def record_decision(run: Run, decision: str, reason: str = "",
                    by: str = "user") -> dict[str, Any]:
    if decision not in ("approved", "rejected"):
        raise ValueError("decision 은 approved 또는 rejected 여야 합니다.")
    payload = {"decision": decision, "reason": reason, "by": by,
               "at": now_kst().isoformat(), "run_id": run.run_id}
    run.save_json("approval", payload)
    return payload


def require_approval(run: Run) -> dict[str, Any]:
    """승인 없이 발행되는 일을 막는 관문."""
    p = run.path("approval")
    if not p.exists():
        raise SystemExit(
            "아직 승인되지 않았습니다.\n"
            f"  1) 검수 화면 열기 : {run.path('review')}\n"
            f"  2) 승인           : blogmaster approve --run {run.run_id}")
    import json
    data = json.loads(p.read_text(encoding="utf-8"))
    if data.get("decision") != "approved":
        raise SystemExit(
            f"반려된 글입니다. 사유: {data.get('reason') or '(없음)'}\n"
            "원고를 고친 뒤 다시 검수를 받으세요.")
    return data
