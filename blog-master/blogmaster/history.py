"""7단계: 발행 URL과 발행 이력 저장.

SQLite(data/history.db) 에 쌓고, 사람이 보는 목록은 data/written-topics.md 로 유지한다.
written-topics.md 는 다음 글 주제 선정 때 중복 검사에 그대로 쓰인다.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .run import now_kst

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id          TEXT    NOT NULL UNIQUE,
  published_at    TEXT    NOT NULL,
  blog_id         TEXT    NOT NULL,
  title           TEXT    NOT NULL,
  url             TEXT,
  log_no          TEXT,
  category        TEXT,
  open_type       TEXT,
  main_keyword    TEXT,
  sub_keywords    TEXT,
  tags            TEXT,
  body_chars      INTEGER,
  image_count     INTEGER,
  image_provider  TEXT,
  model           TEXT,
  status          TEXT    NOT NULL,   -- draft_saved | published | failed
  approved_by     TEXT,
  approved_at     TEXT,
  note            TEXT
);
CREATE INDEX IF NOT EXISTS idx_posts_published_at ON posts(published_at);
CREATE INDEX IF NOT EXISTS idx_posts_main_keyword ON posts(main_keyword);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    with closing(conn.cursor()) as cur:
        cur.executescript(SCHEMA)
    conn.commit()
    return conn


def record(db_path: Path, entry: dict[str, Any]) -> int:
    """발행 결과 1건 저장. 같은 run_id 는 덮어쓴다."""
    cols = ["run_id", "published_at", "blog_id", "title", "url", "log_no",
            "category", "open_type", "main_keyword", "sub_keywords", "tags",
            "body_chars", "image_count", "image_provider", "model", "status",
            "approved_by", "approved_at", "note"]
    row = {c: entry.get(c) for c in cols}
    row["published_at"] = row["published_at"] or now_kst().isoformat()
    for k in ("sub_keywords", "tags"):
        if isinstance(row[k], (list, tuple)):
            row[k] = ", ".join(map(str, row[k]))

    conn = connect(db_path)
    with closing(conn):
        placeholders = ", ".join("?" for _ in cols)
        updates = ", ".join(f"{c}=excluded.{c}" for c in cols if c != "run_id")
        conn.execute(
            f"INSERT INTO posts ({', '.join(cols)}) VALUES ({placeholders}) "
            f"ON CONFLICT(run_id) DO UPDATE SET {updates}",
            [row[c] for c in cols])
        conn.commit()
        return conn.execute(
            "SELECT id FROM posts WHERE run_id=?", (row["run_id"],)).fetchone()["id"]


def recent(db_path: Path, limit: int = 20) -> list[dict[str, Any]]:
    if not db_path.exists():
        return []
    conn = connect(db_path)
    with closing(conn):
        rows = conn.execute(
            "SELECT * FROM posts ORDER BY published_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


def find_similar(db_path: Path, keyword: str) -> list[dict[str, Any]]:
    if not db_path.exists():
        return []
    conn = connect(db_path)
    with closing(conn):
        rows = conn.execute(
            "SELECT run_id, published_at, title, url FROM posts "
            "WHERE main_keyword LIKE ? OR title LIKE ? ORDER BY published_at DESC",
            (f"%{keyword}%", f"%{keyword}%")).fetchall()
        return [dict(r) for r in rows]


# ── 사람이 읽는 목록 ──────────────────────────────────────────
def append_topic_line(md_path: Path, published_at: str, title: str,
                      url: str = "", note: str = "") -> None:
    md_path.parent.mkdir(parents=True, exist_ok=True)
    date = published_at[:10]
    line = f"- {date} {title}"
    if url:
        line += f" — {url}"
    if note:
        line += f" ({note})"
    existing = md_path.read_text(encoding="utf-8") if md_path.exists() else ""
    if line in existing:
        return
    md_path.write_text((line + "\n" + existing) if existing else line + "\n",
                       encoding="utf-8")


def export_json(db_path: Path, out: Path, limit: int = 1000) -> Path:
    out.write_text(json.dumps(recent(db_path, limit), ensure_ascii=False, indent=2),
                   encoding="utf-8")
    return out
