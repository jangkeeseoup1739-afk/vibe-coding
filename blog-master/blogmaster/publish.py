"""4단계(편집기 입력) + 6단계(승인 후 발행).

발행 경로
  네이버 블로그는 공식 쓰기 API가 없다. 그래서 사장님 크롬에 이미 로그인된
  네이버 세션을, 공식 Uplika 확장이 그대로 써서 글을 넣는다.
    - 비밀번호를 코드가 다루지 않는다.
    - CAPTCHA / 보안 인증을 건드리지 않는다. 뜨면 사람이 직접 푼다.
    - 승인 전에는 '임시저장(draftOnly)' 까지만 간다.

연동 방식 두 가지
  mcp   : 이 저장소를 Claude(MCP) 와 함께 쓸 때. 요청서 JSON 을 내보내면
          Claude 가 Uplika MCP 도구로 실행하고 결과를 되돌려 적는다.
  api   : UPLIKA_API_KEY 가 있을 때 Uplika REST API 를 직접 호출한다.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import requests

from .run import Run, now_kst

UPLIKA_BASE = os.getenv("UPLIKA_BASE_URL", "https://api.uplika.com/v1").rstrip("/")
TIMEOUT = 90


# ──────────────────────────────────────────────────────────────
# 연동 1) MCP 핸드오프  (기본)
# ──────────────────────────────────────────────────────────────
STAGE_NOTE = (
    "[네이버 임시저장 요청서] "
    "Uplika MCP 로 ① 이미지 업로드(media_from_url 또는 media_upload_link) → "
    "② 본문의 {{MEDIA:파일명}} 을 받은 media id 로 치환 → "
    "③ publish 호출(options.naver_blog.draftOnly=true) 순서로 실행하세요. "
    "결과(logNo, postId)를 06_stage_result.json 에 저장하면 다음 단계가 이어집니다."
)

PUBLISH_NOTE = (
    "[네이버 발행 요청서] 사용자 승인이 확인된 건입니다. "
    "Uplika MCP 의 publish_naver_draft 를 logNo 로 호출하세요. "
    "결과(permalink, postId)를 09_published.json 에 저장하면 이력이 기록됩니다."
)


def export_stage_request(run: Run, req: dict[str, Any]) -> Path:
    payload = {"_note": STAGE_NOTE, "_run_id": run.run_id,
               "_images_dir": str(run.images_dir), "request": req}
    return run.save_json("publish_request", payload)


def export_publish_request(run: Run, stage: dict[str, Any],
                           account_id: str, approval: dict[str, Any]) -> Path:
    payload = {
        "_note": PUBLISH_NOTE,
        "_run_id": run.run_id,
        "_approved": {"by": approval.get("by"), "at": approval.get("at")},
        "call": {
            "tool": "publish_naver_draft",
            "args": {"logNo": stage.get("log_no"), "accountId": account_id, "wait": True},
        },
    }
    p = run.dir / "08_publish_call.json"
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def read_stage_result(run: Run) -> dict[str, Any]:
    """MCP 쪽이 채워 넣은 임시저장 결과를 읽는다."""
    p = run.path("stage")
    if not p.exists():
        raise SystemExit(
            "네이버 임시저장 결과가 없습니다.\n"
            f"  요청서 : {run.path('publish_request')}\n"
            f"  이 요청서를 실행한 뒤 결과를 {p} 에 저장하세요.\n"
            '  형식 : {"log_no": "223...", "post_id": "...", "status": "draft_saved"}')
    data = json.loads(p.read_text(encoding="utf-8"))
    if not data.get("log_no"):
        raise SystemExit(f"{p} 에 log_no 가 없습니다. 임시저장이 실패했는지 확인하세요.")
    if "stage" not in {h["step"] for h in run.state().get("history", [])}:
        run.mark("stage", log_no=data["log_no"])   # 외부에서 채워진 결과도 단계로 기록
    return data


# ──────────────────────────────────────────────────────────────
# 연동 2) Uplika REST API 직접 호출
# ──────────────────────────────────────────────────────────────
def _headers() -> dict[str, str]:
    key = os.getenv("UPLIKA_API_KEY", "").strip()
    if not key:
        raise SystemExit(
            "UPLIKA_API_KEY 가 없습니다. --via mcp 로 쓰거나 .env 에 키를 넣으세요.")
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def api_check_bridge() -> dict[str, Any]:
    """크롬 확장이 켜져 있는지 확인. 꺼져 있으면 글이 나가지 않는다."""
    r = requests.get(f"{UPLIKA_BASE}/naver/bridge", headers=_headers(), timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def api_upload_image(path: Path) -> str:
    """이미지를 올리고 media id 를 받는다."""
    r = requests.post(f"{UPLIKA_BASE}/media/presign", headers=_headers(),
                      json={"filename": path.name, "contentType": "image/jpeg"},
                      timeout=TIMEOUT)
    r.raise_for_status()
    d = r.json()
    media_id, put_url = d["mediaId"], d["uploadUrl"]
    with path.open("rb") as f:
        up = requests.put(put_url, data=f, headers={"Content-Type": "image/jpeg"},
                          timeout=TIMEOUT)
    up.raise_for_status()
    requests.post(f"{UPLIKA_BASE}/media/{media_id}/complete",
                  headers=_headers(), timeout=TIMEOUT).raise_for_status()
    return media_id


def api_publish(req: dict[str, Any]) -> dict[str, Any]:
    body = {k: v for k, v in req.items() if not k.startswith("_")}
    body["wait"] = True
    r = requests.post(f"{UPLIKA_BASE}/posts", headers=_headers(), json=body,
                      timeout=TIMEOUT)
    if r.status_code >= 400:
        raise SystemExit(f"발행 실패 {r.status_code}: {r.text[:500]}")
    return r.json()


def api_publish_draft(log_no: str, account_id: str) -> dict[str, Any]:
    r = requests.post(f"{UPLIKA_BASE}/naver/drafts/{log_no}/publish",
                      headers=_headers(),
                      json={"accountId": account_id, "wait": True}, timeout=TIMEOUT)
    if r.status_code >= 400:
        raise SystemExit(f"발행 실패 {r.status_code}: {r.text[:500]}")
    return r.json()


# ──────────────────────────────────────────────────────────────
# 결과 정리
# ──────────────────────────────────────────────────────────────
def normalize_result(raw: dict[str, Any], blog_id: str) -> dict[str, Any]:
    """어느 경로로 왔든 같은 모양으로 맞춘다."""
    url = (raw.get("permalink") or raw.get("url") or "").strip()
    log_no = str(raw.get("log_no") or raw.get("logNo") or "").strip()
    if not url and log_no:
        url = f"https://blog.naver.com/{blog_id}/{log_no}"
    return {
        "url": url,
        "log_no": log_no,
        "post_id": raw.get("post_id") or raw.get("postId"),
        "status": raw.get("status") or ("published" if url else "unknown"),
        "at": raw.get("at") or now_kst().isoformat(),
    }
