"""4단계: 원고 + 이미지를 네이버 블로그 본문으로 조립한다.

네이버 본문 규칙 (Uplika 확장 기준)
  - 본문은 마크다운. ## 소제목은 밑줄 인용 헤딩으로 변환된다.
  - 이미지는 `![설명](media:<media_id>)` 를 한 줄에 단독으로 쓰면 그 자리에 들어간다.
  - 본문 30,000자 / 제목 100자 / 태그 30개 / 이미지 40장 상한.
  - 마지막 줄의 #해시태그 줄은 자동으로 태그로 옮겨지므로 본문에 넣지 않는다.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .config import (NAVER_BODY_LIMIT, NAVER_MAX_IMAGES, NAVER_MAX_TAGS,
                     NAVER_TITLE_LIMIT)

# media_id 가 아직 없을 때 쓰는 자리표시자
PLACEHOLDER = "{{MEDIA:%s}}"


def build_body(draft: dict[str, Any], images: dict[str, Any],
               closing: str = "") -> str:
    """섹션 순서대로 이미지와 본문을 끼워 넣은 마크다운을 만든다."""
    by_section: dict[int, list[dict]] = {}
    for p in images.get("placed", []):
        by_section.setdefault(p["section_index"], []).append(p)

    lines: list[str] = []

    def put_images(idx: int) -> None:
        for p in by_section.get(idx, []):
            ref = p.get("media_id") or PLACEHOLDER % p["media_file"]
            alt = (p.get("alt") or "").replace("]", "").replace("[", "")
            lines.append(f"![{alt}](media:{ref})")
            lines.append("")

    put_images(-1)                                # 커버 이미지
    if draft.get("summary"):
        lines += [draft["summary"].strip(), ""]

    for i, s in enumerate(draft.get("sections", [])):
        lines += [f"## {s['heading']}", ""]
        put_images(i)
        body = (s.get("body") or "").strip()
        lines += [body, ""]

    # 저작권 표기가 필요한 스톡 사진이면 하단에 밝힌다
    credits = images.get("credits") or []
    if credits:
        lines += ["---", "", "이미지 출처 : " + " / ".join(credits), ""]

    if closing:
        lines += [closing.strip(), ""]

    return "\n".join(lines).strip() + "\n"


def resolve_media(body: str, media_map: dict[str, str]) -> str:
    """자리표시자를 실제 media_id 로 치환한다. {파일명: media_id}"""
    def sub(m: re.Match) -> str:
        return media_map.get(m.group(1), m.group(0))
    return re.sub(r"\{\{MEDIA:(.+?)\}\}", sub, body)


def unresolved(body: str) -> list[str]:
    return re.findall(r"\{\{MEDIA:(.+?)\}\}", body)


def build_publish_request(draft: dict[str, Any], images: dict[str, Any],
                          body: str, account_id: str, category: str,
                          open_type: str = "public",
                          form: str = "photo-story",
                          layout: str = "as-is",
                          draft_only: bool = True,
                          seo: dict[str, Any] | None = None) -> dict[str, Any]:
    """발행 요청서. 이 JSON 하나로 네이버 임시저장/발행이 모두 돌아간다."""
    req = {
        "accountIds": [account_id],
        "content": body,
        "options": {
            "naver_blog": {
                "title": draft["title"],  # 자르지 않는다. 길면 preflight 가 잡아낸다
                "category": category,
                "tags": draft.get("tags", [])[:NAVER_MAX_TAGS],
                "openType": open_type,
                "form": form,
                "layout": layout,
                "draftOnly": draft_only,
            }
        },
        "_local_images": [
            {"file": p["media_file"], "alt": p["alt"], "section": p["section_index"]}
            for p in images.get("placed", [])
        ],
    }
    if seo:
        req["options"]["naver_blog"]["seoKeywords"] = seo
    return req


def preflight(req: dict[str, Any]) -> list[str]:
    """발행 전에 네이버 상한과 형식을 점검한다. 문제 목록을 돌려준다."""
    problems: list[str] = []
    nb = req["options"]["naver_blog"]
    body = req["content"]

    if not nb.get("title"):
        problems.append("제목이 비었습니다.")
    if len(nb.get("title", "")) > NAVER_TITLE_LIMIT:
        problems.append(f"제목이 {len(nb['title'])}자입니다 (상한 {NAVER_TITLE_LIMIT}자).")
    if not nb.get("category"):
        problems.append("카테고리가 지정되지 않았습니다. 네이버가 엉뚱한 게시판에 넣습니다.")
    if len(body) > NAVER_BODY_LIMIT:
        problems.append(f"본문이 {len(body):,}자입니다 (상한 {NAVER_BODY_LIMIT:,}자).")
    if not body.strip():
        problems.append("본문이 비었습니다.")

    tags = nb.get("tags", [])
    if len(tags) > NAVER_MAX_TAGS:
        problems.append(f"태그가 {len(tags)}개입니다 (상한 {NAVER_MAX_TAGS}개).")
    bad = [t for t in tags if not re.fullmatch(r"[0-9A-Za-z가-힣_]+", t or "")]
    if bad:
        problems.append(f"네이버가 거부하는 태그: {', '.join(bad)} (한글·영문·숫자·_ 만 됩니다)")

    imgs = re.findall(r"!\[[^\]]*\]\(media:[^)]+\)", body)
    if len(imgs) > NAVER_MAX_IMAGES:
        problems.append(f"이미지가 {len(imgs)}장입니다 (상한 {NAVER_MAX_IMAGES}장).")

    left = unresolved(body)
    if left:
        problems.append(f"업로드되지 않은 이미지 자리표시자가 남았습니다: {', '.join(left)}")

    if re.search(r"^\s*#\S+(\s+#\S+)*\s*$", body.splitlines()[-1] if body.splitlines() else ""):
        problems.append("본문 마지막 줄이 해시태그 줄입니다. 태그 필드로 옮기세요.")

    return problems


def plain_text(body: str) -> str:
    """글자수 세기용. 이미지 줄과 마크다운 기호를 뺀다."""
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", body)
    t = re.sub(r"^#{1,6}\s*", "", t, flags=re.M)
    t = re.sub(r"[*_>`\-]{1,}", "", t)
    return t
