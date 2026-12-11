"""실행(run) 단위 상태 관리. 각 단계 산출물을 runs/<run_id>/ 에 파일로 남긴다."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

KST = timezone(timedelta(hours=9))

# 파이프라인 단계 순서
STEPS = [
    "keywords",   # 1. 키워드 분석
    "topic",      # 1. 주제 선정
    "draft",      # 2. 원고 작성
    "images",     # 3. 이미지 검색/배치
    "assemble",   # 4. 네이버 본문 조립
    "stage",      # 4. 네이버 편집기(임시저장)에 입력
    "review",     # 5. 사용자 최종 검수 요청
    "approved",   # 6. 사용자 승인
    "published",  # 6. 발행
    "logged",     # 7. 이력 저장
]

FILES = {
    "keywords": "01_keywords.json",
    "topic": "02_topic.json",
    "draft": "03_draft.json",
    "draft_md": "03_draft.md",
    "images": "04_images.json",
    "assemble": "05_post.md",
    "publish_request": "05_publish_request.json",
    "stage": "06_stage_result.json",
    "review": "07_review.html",
    "approval": "08_approval.json",
    "published": "09_published.json",
}


def now_kst() -> datetime:
    return datetime.now(KST)


def slugify(text: str, limit: int = 40) -> str:
    s = re.sub(r"[^0-9A-Za-z가-힣]+", "-", text).strip("-")
    return s[:limit] or "post"


@dataclass
class Run:
    run_id: str
    dir: Path

    # ── 생성 / 조회 ────────────────────────────────────────────
    @classmethod
    def create(cls, runs_dir: Path, label: str = "") -> "Run":
        stamp = now_kst().strftime("%Y%m%d-%H%M%S")
        run_id = f"{stamp}-{slugify(label)}" if label else stamp
        d = runs_dir / run_id
        d.mkdir(parents=True, exist_ok=True)
        run = cls(run_id=run_id, dir=d)
        run.write_state({"run_id": run_id, "label": label, "created_at": now_kst().isoformat(),
                         "step": None, "history": []})
        (runs_dir / "LATEST").write_text(run_id, encoding="utf-8")
        return run

    @classmethod
    def load(cls, runs_dir: Path, run_id: str | None = None) -> "Run":
        if not run_id or run_id == "latest":
            latest = runs_dir / "LATEST"
            if not latest.exists():
                raise SystemExit("진행 중인 실행이 없습니다. 먼저 `blogmaster start` 를 실행하세요.")
            run_id = latest.read_text(encoding="utf-8").strip()
        d = runs_dir / run_id
        if not d.exists():
            raise SystemExit(f"실행 폴더가 없습니다: {d}")
        return cls(run_id=run_id, dir=d)

    # ── 상태 ──────────────────────────────────────────────────
    @property
    def state_path(self) -> Path:
        return self.dir / "state.json"

    def state(self) -> dict[str, Any]:
        if not self.state_path.exists():
            return {"run_id": self.run_id, "step": None, "history": []}
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def write_state(self, state: dict[str, Any]) -> None:
        self.state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    def mark(self, step: str, **extra: Any) -> dict[str, Any]:
        if step not in STEPS:
            raise ValueError(f"알 수 없는 단계: {step}")
        st = self.state()
        st["step"] = step
        st.setdefault("history", []).append(
            {"step": step, "at": now_kst().isoformat(), **extra})
        st.update(extra)
        self.write_state(st)
        return st

    def require(self, step: str) -> None:
        """해당 단계가 끝났는지 확인. 순서를 건너뛰는 실행을 막는다."""
        done = {h["step"] for h in self.state().get("history", [])}
        if step not in done:
            raise SystemExit(
                f"'{step}' 단계가 아직 끝나지 않았습니다. 순서: {' → '.join(STEPS)}")

    # ── 산출물 입출력 ──────────────────────────────────────────
    def path(self, key: str) -> Path:
        return self.dir / FILES[key]

    def save_json(self, key: str, payload: Any) -> Path:
        p = self.path(key)
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return p

    def load_json(self, key: str) -> Any:
        p = self.path(key)
        if not p.exists():
            raise SystemExit(f"필요한 파일이 없습니다: {p}")
        return json.loads(p.read_text(encoding="utf-8"))

    def save_text(self, key: str, text: str) -> Path:
        p = self.path(key)
        p.write_text(text, encoding="utf-8")
        return p

    def load_text(self, key: str) -> str:
        p = self.path(key)
        if not p.exists():
            raise SystemExit(f"필요한 파일이 없습니다: {p}")
        return p.read_text(encoding="utf-8")

    @property
    def images_dir(self) -> Path:
        d = self.dir / "images"
        d.mkdir(parents=True, exist_ok=True)
        return d
