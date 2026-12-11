"""2단계: OpenAI API로 네이버 블로그 원고 작성."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .config import Config, PROMPTS_DIR

ALLOWED_CARDS = {"cover", "table", "compare", "checklist", "stat", "none"}
BANNED = ["무조건", "100% 보장", "수익 보장", "절대 오릅니다", "지금 안 사면 끝"]


def build_prompt(cfg: Config, topic: dict[str, Any], reference: str = "") -> str:
    tpl = (PROMPTS_DIR / "draft_ko.md").read_text(encoding="utf-8")
    main = topic["main_keyword"]["keyword"]
    subs = ", ".join(s["keyword"] for s in topic.get("sub_keywords", [])) or "(없음)"
    return tpl.format(
        blog_name=cfg.blog.blog_name,
        persona=cfg.blog.persona,
        reader=cfg.blog.reader,
        main_keyword=main,
        sub_keywords=subs,
        topic=topic.get("topic_brief") or main,
        reference=reference.strip() or "(별도 자료 없음. 공식 발표 기준으로 일반론만 쓸 것)",
    )


def _extract_json(text: str) -> dict[str, Any]:
    """모델이 코드블록을 붙여도 JSON을 건져낸다."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"JSON을 찾지 못했습니다:\n{text[:400]}")
    return json.loads(text[start:end + 1])


def generate(cfg: Config, topic: dict[str, Any], reference: str = "",
             temperature: float = 0.6) -> dict[str, Any]:
    if not cfg.secrets.has_openai():
        raise SystemExit(
            "OPENAI_API_KEY 가 없습니다. .env 에 넣고 다시 실행하세요. "
            "(키는 코드에 하드코딩하지 않습니다)")

    from openai import OpenAI

    client = OpenAI(
        api_key=cfg.secrets.openai_api_key,
        **({"base_url": cfg.secrets.openai_base_url} if cfg.secrets.openai_base_url else {}),
    )
    prompt = build_prompt(cfg, topic, reference)
    resp = client.chat.completions.create(
        model=cfg.secrets.openai_model,
        temperature=temperature,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system",
             "content": "너는 한국 부동산·생활경제 분야 네이버 블로그 전문 작가다. "
                        "요청된 JSON 형식만 정확히 출력한다."},
            {"role": "user", "content": prompt},
        ],
    )
    draft = _extract_json(resp.choices[0].message.content or "")
    draft["_meta"] = {
        "model": cfg.secrets.openai_model,
        "usage": getattr(resp, "usage", None).model_dump() if getattr(resp, "usage", None) else None,
    }
    return validate(draft, topic)


def validate(draft: dict[str, Any], topic: dict[str, Any] | None = None) -> dict[str, Any]:
    """원고가 규칙을 지켰는지 확인. 문제는 draft['_warnings'] 에 모아 검수 단계에서 보여준다."""
    warns: list[str] = []
    title = (draft.get("title") or "").strip()
    if not title:
        raise SystemExit("원고에 제목이 없습니다.")
    if len(title) > 45:
        warns.append(f"제목이 {len(title)}자입니다. 45자 이내로 줄이는 게 좋습니다.")

    if topic:
        main = topic["main_keyword"]["keyword"]
        if re.sub(r"\s+", "", main) not in re.sub(r"\s+", "", title):
            warns.append(f"제목에 메인 키워드 '{main}' 가 그대로 들어가지 않았습니다.")

    sections = draft.get("sections") or []
    if len(sections) < 3:
        raise SystemExit(f"섹션이 {len(sections)}개뿐입니다. 원고를 다시 생성하세요.")

    for i, s in enumerate(sections, 1):
        if not s.get("heading"):
            warns.append(f"{i}번 섹션에 소제목이 없습니다.")
        if not (s.get("body") or "").strip():
            warns.append(f"{i}번 섹션 본문이 비었습니다.")
        card = s.get("card") or {}
        if card.get("type") not in ALLOWED_CARDS:
            s["card"] = {"type": "none", "data": {}}
        s.setdefault("image_query", "")

    body_all = "\n".join(s.get("body", "") for s in sections)
    chars = len(re.sub(r"\s+", "", body_all))
    if chars < 1200:
        warns.append(f"본문이 {chars}자로 짧습니다. 1,800자 이상을 권합니다.")
    if chars > 4000:
        warns.append(f"본문이 {chars}자로 깁니다. 핵심만 남기세요.")

    for word in BANNED:
        if word in body_all:
            warns.append(f"금지 표현 '{word}' 가 본문에 있습니다. 반드시 고치세요.")

    tags = [t.lstrip("#").strip() for t in (draft.get("tags") or []) if t.strip()]
    draft["tags"] = [re.sub(r"[^0-9A-Za-z가-힣_]", "", t) for t in tags][:30]
    draft["_stats"] = {"title_len": len(title), "body_chars": chars,
                       "sections": len(sections), "tags": len(draft["tags"])}
    draft["_warnings"] = warns
    return draft


def to_markdown(draft: dict[str, Any]) -> str:
    """사람이 읽기 좋은 마크다운. 검수용."""
    out = [f"# {draft['title']}", ""]
    if draft.get("summary"):
        out += [f"> {draft['summary']}", ""]
    for s in draft.get("sections", []):
        out += [f"## {s['heading']}", "", s.get("body", "").strip(), ""]
    if draft.get("tags"):
        out += ["", " ".join("#" + t for t in draft["tags"])]
    return "\n".join(out)
