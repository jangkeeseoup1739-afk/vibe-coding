"""BLOG MASTER 명령줄 도구.

    blogmaster start     --label "취득세"            새 실행 시작
    blogmaster keywords  --kw "취득세 중과 완화" ...   1. 키워드 분석
    blogmaster topic                                 1. 주제 선정 (중복 자동 제외)
    blogmaster draft     --ref notes.md              2. OpenAI 원고 작성
    blogmaster images    --provider cards            3. 문단별 이미지
    blogmaster assemble  --category "부동산 뉴스"     4. 네이버 본문 조립
    blogmaster stage                                 4. 네이버 임시저장
    blogmaster review                                5. 검수 요청
    blogmaster approve / reject                      6. 승인 / 반려
    blogmaster publish                               6. 발행
    blogmaster history                               7. 이력 조회
    blogmaster status                                현재 실행 상태
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .config import load_config
from .run import Run, STEPS, now_kst


def _run(cfg, args) -> Run:
    return Run.load(cfg.runs_dir, getattr(args, "run", None))


def _topics_md(cfg) -> Path:
    """기존 blog-images/written-topics.md 가 있으면 그것을 이어서 쓴다."""
    legacy = cfg.root.parent / "blog-images" / "written-topics.md"
    local = cfg.data_dir / "written-topics.md"
    return local if local.exists() or not legacy.exists() else legacy


# ── 명령별 구현 ───────────────────────────────────────────────
def cmd_start(cfg, args):
    run = Run.create(cfg.runs_dir, args.label or "")
    print(f"새 실행 시작: {run.run_id}\n폴더: {run.dir}")


def cmd_keywords(cfg, args):
    from . import keywords as kwmod
    run = _run(cfg, args)

    if args.from_handoff:
        stats = kwmod.load_handoff(run.dir / "01_handoff.json")
        payload = {"source": "handoff", "stats": [s.__dict__ for s in stats]}
    else:
        kws = [k.strip() for k in args.kw if k.strip()]
        if not kws:
            raise SystemExit("--kw 로 키워드를 1개 이상 넣으세요.")
        if args.handoff:
            p = kwmod.make_handoff(kws, run.dir / "01_handoff.json")
            print(f"요청서를 만들었습니다: {p}\n"
                  "월검색량/문서수를 채운 뒤 `blogmaster keywords --from-handoff` 를 실행하세요.")
            return
        stats = kwmod.analyze(kws, cfg.secrets)
        payload = {"source": stats[0].source if stats else "none",
                   "stats": [s.__dict__ for s in stats]}

    for s in payload["stats"]:
        print(f"  {s['grade']:5} | {s['keyword']} :: {s['reason']}")
    run.save_json("keywords", payload)
    run.mark("keywords", keyword_count=len(payload["stats"]))
    print(f"\n저장: {run.path('keywords')}")


def cmd_topic(cfg, args):
    from .keywords import KeywordStat, pick_topic, read_written_topics
    run = _run(cfg, args)
    run.require("keywords")

    stats = [KeywordStat(**s) for s in run.load_json("keywords")["stats"]]
    written = read_written_topics(_topics_md(cfg))
    topic = pick_topic(stats, written)
    if args.brief:
        topic["topic_brief"] = args.brief

    run.save_json("topic", topic)
    run.mark("topic", main_keyword=topic["main_keyword"]["keyword"])
    print(f"메인 키워드 : {topic['main_keyword']['keyword']}")
    print(f"보조 키워드 : {', '.join(s['keyword'] for s in topic['sub_keywords']) or '(없음)'}")
    if topic["skipped_duplicates"]:
        print("이미 쓴 주제라 건너뜀 : "
              + ", ".join(x["keyword"] for x in topic["skipped_duplicates"]))


def cmd_draft(cfg, args):
    from .writer import generate, to_markdown
    run = _run(cfg, args)
    run.require("topic")

    reference = Path(args.ref).read_text(encoding="utf-8") if args.ref else ""
    topic = run.load_json("topic")
    draft = generate(cfg, topic, reference, temperature=args.temperature)
    draft["_asof"] = now_kst().strftime("%Y.%m 기준")

    run.save_json("draft", draft)
    run.save_text("draft_md", to_markdown(draft))
    run.mark("draft", title=draft["title"])

    st = draft["_stats"]
    print(f"제목 : {draft['title']}")
    print(f"본문 {st['body_chars']:,}자 / 섹션 {st['sections']}개 / 태그 {st['tags']}개")
    for w in draft.get("_warnings", []):
        print(f"  ⚠ {w}")
    print(f"\n원고: {run.path('draft_md')}")


def cmd_images(cfg, args):
    from .images import collect
    run = _run(cfg, args)
    run.require("draft")

    draft = run.load_json("draft")
    res = collect(draft, run.images_dir, args.provider, cfg.secrets,
                  Path(args.local_dir) if args.local_dir else None)
    run.save_json("images", res)
    run.mark("images", image_count=res["count"])
    print(f"{args.provider} 방식으로 이미지 {res['count']}장 준비")
    for p in res["placed"]:
        where = "커버" if p["section_index"] == -1 else f"{p['section_index']+1}번 섹션"
        print(f"  {where:8} {p['media_file']}")


def cmd_assemble(cfg, args):
    from .naver import build_body, build_publish_request, preflight
    run = _run(cfg, args)
    run.require("images")

    draft, images, topic = (run.load_json("draft"), run.load_json("images"),
                            run.load_json("topic"))
    body = build_body(draft, images, closing=args.closing or "")
    run.save_text("assemble", body)

    seo = {"main": topic["main_keyword"]["keyword"],
           "subs": [s["keyword"] for s in topic["sub_keywords"]][:5]}
    req = build_publish_request(
        draft, images, body,
        account_id=args.account or "", category=args.category or cfg.blog.default_category,
        open_type=args.open_type, draft_only=True, seo=seo)

    from .publish import export_stage_request
    export_stage_request(run, req)
    run.mark("assemble", body_len=len(body))

    print(f"본문 조립 완료 ({len(body):,}자)")
    probs = [p for p in preflight(req) if "자리표시자" not in p]
    for p in probs:
        print(f"  ⛔ {p}")
    print(f"\n본문   : {run.path('assemble')}")
    print(f"요청서 : {run.path('publish_request')}")


def cmd_stage(cfg, args):
    """네이버 편집기에 임시저장. --via api 면 직접 실행, 기본은 MCP 핸드오프."""
    from . import publish as pub
    from .naver import resolve_media, build_publish_request, preflight
    run = _run(cfg, args)
    run.require("assemble")

    if args.via == "mcp":
        print("MCP 핸드오프 모드입니다. 아래 요청서를 Uplika MCP 로 실행하세요.")
        print(f"  요청서     : {run.path('publish_request')}")
        print(f"  이미지 폴더: {run.images_dir}")
        print(f"  결과 저장  : {run.path('stage')}")
        print('  형식       : {"log_no": "...", "post_id": "...", "status": "draft_saved"}')
        return

    bridge = pub.api_check_bridge()
    if not bridge.get("online"):
        raise SystemExit(
            f"크롬 확장이 꺼져 있습니다 ({bridge.get('state')}). "
            f"{bridge.get('userMessage','브라우저를 켜고 다시 실행하세요.')}")

    req = run.load_json("publish_request")["request"]
    media_map = {}
    for item in req.get("_local_images", []):
        media_map[item["file"]] = pub.api_upload_image(run.images_dir / item["file"])
        print(f"  업로드 {item['file']} -> {media_map[item['file']]}")
    req["content"] = resolve_media(req["content"], media_map)

    probs = preflight(req)
    if probs:
        for p in probs:
            print(f"  ⛔ {p}")
        raise SystemExit("문제를 고친 뒤 다시 실행하세요.")

    raw = pub.api_publish(req)
    res = pub.normalize_result(raw, cfg.blog.blog_id)
    res["status"] = "draft_saved"
    run.save_json("stage", res)
    run.mark("stage", log_no=res["log_no"])
    print(f"네이버 임시저장 완료. logNo={res['log_no']}")


def cmd_review(cfg, args):
    from .naver import preflight
    from .review import build_review_html, open_in_browser
    run = _run(cfg, args)
    run.require("assemble")

    draft, images = run.load_json("draft"), run.load_json("images")
    req = run.load_json("publish_request")["request"]
    probs = [p for p in preflight(req) if "자리표시자" not in p]

    path = build_review_html(run, draft, images, req, probs, cfg.blog.blog_name)
    run.mark("review")
    print("─" * 56)
    print(f"  검수 요청  :  {draft['title']}")
    print("─" * 56)
    for w in draft.get("_warnings", []):
        print(f"  ⚠ {w}")
    for p in probs:
        print(f"  ⛔ {p}")
    if not probs and not draft.get("_warnings"):
        print("  자동 점검 통과. 숫자와 날짜만 확인해 주세요.")
    print(f"\n  검수 화면 : {path}")
    print(f"  승인      : blogmaster approve --run {run.run_id}")
    print(f"  반려      : blogmaster reject  --run {run.run_id} --reason \"...\"")
    if args.open:
        open_in_browser(path)


def cmd_approve(cfg, args):
    from .review import record_decision
    run = _run(cfg, args)
    run.require("review")
    d = record_decision(run, "approved", by=args.by)
    run.mark("approved", approved_by=d["by"])
    print(f"승인 기록 완료 ({d['by']}, {d['at']})")
    print(f"발행 : blogmaster publish --run {run.run_id}")


def cmd_reject(cfg, args):
    from .review import record_decision
    run = _run(cfg, args)
    run.require("review")
    d = record_decision(run, "rejected", reason=args.reason or "", by=args.by)
    print(f"반려 기록 완료. 사유: {d['reason'] or '(없음)'}")


def cmd_publish(cfg, args):
    from . import publish as pub
    from .history import append_topic_line, record
    from .review import require_approval
    run = _run(cfg, args)
    approval = require_approval(run)          # 승인 없으면 여기서 멈춘다
    stage = pub.read_stage_result(run)

    if args.via == "mcp":
        p = pub.export_publish_request(run, stage, args.account or "", approval)
        print("MCP 핸드오프 모드입니다. 아래 요청서를 Uplika MCP 로 실행하세요.")
        print(f"  요청서    : {p}")
        print(f"  결과 저장 : {run.path('published')}")
        print('  형식      : {"permalink": "https://blog.naver.com/...", "status": "published"}')
        return

    raw = pub.api_publish_draft(stage["log_no"], args.account or "")
    res = pub.normalize_result(raw, cfg.blog.blog_id)
    run.save_json("published", res)
    _finish(cfg, run, res, approval)


def cmd_log(cfg, args):
    """MCP 로 발행한 결과를 읽어 이력에 기록한다 (7단계 마무리)."""
    from . import publish as pub
    from .review import require_approval
    run = _run(cfg, args)
    approval = require_approval(run)
    pub.read_stage_result(run)                       # stage 단계도 기록된다
    res = pub.normalize_result(run.load_json("published"), cfg.blog.blog_id)
    run.save_json("published", res)
    _finish(cfg, run, res, approval)


def _finish(cfg, run, res, approval):
    from .history import append_topic_line, record
    draft, images, topic = (run.load_json("draft"), run.load_json("images"),
                            run.load_json("topic"))
    db = cfg.data_dir / "history.db"
    record(db, {
        "run_id": run.run_id, "published_at": res.get("at"),
        "blog_id": cfg.blog.blog_id, "title": draft["title"],
        "url": res.get("url"), "log_no": res.get("log_no"),
        "category": run.load_json("publish_request")["request"]["options"]["naver_blog"]["category"],
        "open_type": run.load_json("publish_request")["request"]["options"]["naver_blog"]["openType"],
        "main_keyword": topic["main_keyword"]["keyword"],
        "sub_keywords": [s["keyword"] for s in topic["sub_keywords"]],
        "tags": draft.get("tags", []),
        "body_chars": draft.get("_stats", {}).get("body_chars"),
        "image_count": images.get("count"), "image_provider": images.get("provider"),
        "model": draft.get("_meta", {}).get("model"),
        "status": res.get("status", "published"),
        "approved_by": approval.get("by"), "approved_at": approval.get("at"),
    })
    append_topic_line(_topics_md(cfg), res.get("at", now_kst().isoformat()),
                      draft["title"], res.get("url", ""))
    run.mark("published", url=res.get("url"))
    run.mark("logged")
    print(f"발행 완료\n  URL  : {res.get('url') or '(확인 필요)'}\n  이력 : {db}")


def cmd_history(cfg, args):
    from .history import recent
    rows = recent(cfg.data_dir / "history.db", args.limit)
    if not rows:
        print("아직 기록된 발행 이력이 없습니다.")
        return
    for r in rows:
        print(f"{r['published_at'][:16]}  [{r['status']}]  {r['title']}")
        if r.get("url"):
            print(f"    {r['url']}")
        if r.get("main_keyword"):
            print(f"    키워드: {r['main_keyword']}")


def cmd_status(cfg, args):
    run = _run(cfg, args)
    st = run.state()
    done = [h["step"] for h in st.get("history", [])]
    print(f"실행 : {run.run_id}")
    for s in STEPS:
        print(f"  {'✔' if s in done else '·'} {s}")


# ── 파서 ─────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="blogmaster",
                                description="네이버 블로그 운영 자동화 (BLOG MASTER)")
    p.add_argument("--version", action="version", version=f"BLOG MASTER {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_):
        s = sub.add_parser(name, help=help_)
        s.add_argument("--run", default="latest", help="실행 ID (기본: 가장 최근)")
        s.set_defaults(func=fn)
        return s

    s = sub.add_parser("start", help="새 실행 시작")
    s.add_argument("--label", default="", help="실행 이름")
    s.set_defaults(func=cmd_start)

    s = add("keywords", cmd_keywords, "1. 키워드 분석")
    s.add_argument("--kw", nargs="*", default=[], help="분석할 키워드들")
    s.add_argument("--handoff", action="store_true", help="외부 도구용 요청서만 생성")
    s.add_argument("--from-handoff", action="store_true", help="채워진 요청서 읽기")

    s = add("topic", cmd_topic, "1. 주제 선정")
    s.add_argument("--brief", default="", help="글의 구체적 주제 한 줄")

    s = add("draft", cmd_draft, "2. OpenAI 원고 작성")
    s.add_argument("--ref", default="", help="참고 자료 파일 (보도자료 등)")
    s.add_argument("--temperature", type=float, default=0.6)

    s = add("images", cmd_images, "3. 문단별 이미지")
    s.add_argument("--provider", default="cards",
                   choices=["cards", "pexels", "pixabay", "local"])
    s.add_argument("--local-dir", default="", help="provider=local 일 때 이미지 폴더")

    s = add("assemble", cmd_assemble, "4. 네이버 본문 조립")
    s.add_argument("--category", default="", help="네이버 블로그 카테고리 이름")
    s.add_argument("--account", default="", help="Uplika 계정 id")
    s.add_argument("--open-type", default="public",
                   choices=["public", "neighbor", "mutual", "private"])
    s.add_argument("--closing", default="", help="맺음말")

    s = add("stage", cmd_stage, "4. 네이버 임시저장")
    s.add_argument("--via", default="mcp", choices=["mcp", "api"])

    s = add("review", cmd_review, "5. 검수 요청")
    s.add_argument("--open", action="store_true", help="브라우저로 바로 열기")

    s = add("approve", cmd_approve, "6. 승인")
    s.add_argument("--by", default="user")

    s = add("reject", cmd_reject, "6. 반려")
    s.add_argument("--reason", default="")
    s.add_argument("--by", default="user")

    s = add("publish", cmd_publish, "6. 발행")
    s.add_argument("--via", default="mcp", choices=["mcp", "api"])
    s.add_argument("--account", default="")

    add("log", cmd_log, "7. 발행 결과를 이력에 기록 (MCP 경로)")
    add("status", cmd_status, "현재 실행 상태")

    s = sub.add_parser("history", help="7. 발행 이력 조회")
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(func=cmd_history)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config()
    try:
        args.func(cfg, args)
    except SystemExit as e:
        if isinstance(e.code, str):
            print(f"\n{e.code}", file=sys.stderr)
            return 1
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
