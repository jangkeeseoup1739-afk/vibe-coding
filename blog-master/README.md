# BLOG MASTER

네이버 블로그 **분양본부 장소장 | 부동산·생활경제 정보통** (`ks506l`) 운영 자동화.

키워드 분석 → 주제 선정 → 원고 작성 → 이미지 → 네이버 임시저장 → **사람 검수** → 발행 → 이력 저장.

---

## 안전 원칙 (타협하지 않는 부분)

| 항목 | 이 프로젝트가 하는 일 |
|---|---|
| 네이버 비밀번호 | **코드가 다루지 않습니다.** 사장님 크롬에 이미 로그인된 세션을 그대로 씁니다. |
| CAPTCHA·보안 인증 | **우회하지 않습니다.** 뜨면 사람이 직접 풉니다. |
| API 키 | `.env` (환경변수)에서만 읽습니다. `.env` 는 깃에 올라가지 않습니다. |
| 발행 | **승인 없이는 발행 단계가 아예 실행되지 않습니다.** 승인 전에는 임시저장까지만 갑니다. |
| 이미지 저작권 | 기본값은 직접 만드는 정보카드라 저작권 문제가 없습니다. 스톡 사진을 쓰면 출처를 본문에 자동 표기합니다. |

---

## 네이버 블로그 자동 발행, 왜 되는가

네이버 블로그는 **공식 글쓰기 API가 없습니다.** 그래서 아무 서버에서나 글을 넣을 수 없습니다.

이 프로젝트는 **Uplika 크롬 확장** 경로를 씁니다.

```
BLOG MASTER (이 코드)
      │  원고 + 이미지 + 발행 요청서
      ▼
   Uplika 서버
      │
      ▼
사장님 PC의 크롬 (이미 네이버 로그인됨)
      │  ← 확장이 편집기를 열고 내용을 채움
      ▼
   네이버 블로그
```

그래서 **크롬이 켜져 있어야** 글이 나갑니다. 꺼져 있으면 최대 7일간 대기했다가, 크롬을 켜면 나갑니다.

검증된 현재 상태(2026-12-11): 계정 `ks506l` 연결됨 · 확장 v0.7.78 온라인 · 카테고리 15개.

---

## 설치

```bash
cd blog-master
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium          # 정보카드 이미지 생성용
cp .env.example .env                 # 그리고 .env 를 열어 값을 채웁니다
```

`.env` 에서 **반드시 필요한 것은 `OPENAI_API_KEY` 하나**입니다. 나머지는 선택입니다.

| 환경변수 | 없으면 |
|---|---|
| `OPENAI_API_KEY` | 원고 작성 불가 (필수) |
| `NAVER_AD_*` | 월검색량 측정 불가 → 핸드오프 모드로 대체 |
| `NAVER_OPENAPI_*` | 문서수(경쟁도) 측정 불가 |
| `PEXELS_API_KEY` 등 | 스톡 사진 불가 → 기본값인 정보카드로 동작 |

---

## 쓰는 법 — 한 편 쓰기

```bash
blogmaster() { python3 -m blogmaster.cli "$@"; }

blogmaster start --label "취득세"
blogmaster keywords --kw "취득세율 2027" "다주택자 취득세" "취득세 중과 완화"
blogmaster topic --brief "2027년 취득세 개편, 실수요자가 확인할 점"
blogmaster draft --ref 보도자료.txt
blogmaster images --provider cards
blogmaster assemble --category "부동산 뉴스" --account conn_93e544b166e35e20
blogmaster stage                     # 네이버 임시저장 (발행 아님)
blogmaster review --open             # 검수 화면이 브라우저에 뜹니다
#  ↓ 여기서 사람이 직접 읽고 판단합니다
blogmaster approve --by "장소장"
blogmaster publish                   # 승인된 건만 나갑니다
blogmaster log                       # 발행 URL과 이력 저장
```

중간에 멈췄다면 `blogmaster status` 로 어디까지 왔는지 봅니다.

고칠 곳이 있으면 `blogmaster reject --reason "세율 수치 재확인"` → 발행이 막힙니다.

---

## 파이프라인

| 단계 | 명령 | 하는 일 | 산출물 |
|---|---|---|---|
| 1 | `keywords` | 월검색량·문서수 측정, 경쟁도 등급 판정 | `01_keywords.json` |
| 1 | `topic` | 메인 1개 + 보조 2~5개 선정, **이미 쓴 주제 자동 제외** | `02_topic.json` |
| 2 | `draft` | OpenAI 로 원고 작성 + 규칙 검증 | `03_draft.md` |
| 3 | `images` | 섹션별 이미지 생성/검색 후 배치 | `images/*.jpg` |
| 4 | `assemble` | 네이버 본문 조립 + 상한 점검 | `05_post.md` |
| 4 | `stage` | 네이버 편집기에 임시저장 | `06_stage_result.json` |
| 5 | `review` | 검수 화면 생성 | `07_review.html` |
| 6 | `approve` / `reject` | 승인 기록 (발행 관문) | `08_approval.json` |
| 6 | `publish` | 임시저장 글을 발행 | `09_published.json` |
| 7 | `log` | URL·이력 저장 | `data/history.db` |

---

## 키워드 등급 읽는 법

경쟁도 = 블로그 문서수 ÷ 월검색량. **낮을수록 상위노출이 쉽습니다.**

| 등급 | 경쟁도 | 뜻 |
|---|---|---|
| 최고 | 0.5 미만 | 검색은 되는데 글이 거의 없음. 바로 쓰세요. |
| 좋음 | 2 미만 | 제목에 키워드를 정확히 넣으면 상위권 가능. |
| 보통 | 8 미만 | 가능하지만 내용 품질로 승부. |
| 어려움 | 30 미만 | 세부 키워드로 쪼개는 편이 낫습니다. |
| 포화 | 30 이상 | 레드오션. 다른 키워드 추천. |

검색광고 API 키가 없으면:

```bash
blogmaster keywords --kw "키워드1" "키워드2" --handoff   # 요청서 생성
# 01_handoff.json 에 숫자를 채운 뒤
blogmaster keywords --from-handoff
```

---

## 이미지 방식 4가지

| provider | 키 필요 | 설명 |
|---|---|---|
| `cards` (기본) | 없음 | 원고 내용으로 표·비교·체크리스트 카드를 직접 만듭니다. 저작권 안전. |
| `pexels` | 있음 | 무료 스톡 사진. 출처를 본문 하단에 자동 표기. |
| `pixabay` | 있음 | 위와 같음 |
| `local` | 없음 | 지정한 폴더의 이미지를 순서대로 사용 |

---

## 두 가지 연동 방식

**`--via mcp` (기본)** — Claude 와 함께 쓸 때. 요청서 JSON 을 내보내면 Claude 가 Uplika MCP 도구로 실행하고 결과를 되돌려 적습니다.

**`--via api`** — `UPLIKA_API_KEY` 가 있으면 코드가 직접 호출합니다. 완전 무인 운영용.

---

## 자주 겪는 문제

**"크롬 확장이 꺼져 있습니다"** — 크롬을 켜세요. 글은 큐에 남아 있다가 나갑니다.

**"네이버가 거부하는 태그"** — 태그에 `-`, `.`, 공백이 들어갔습니다. 한글·영문·숫자·`_` 만 됩니다.

**"아직 승인되지 않았습니다"** — 정상입니다. `review` → `approve` 순서로 진행하세요.

**카드 이미지 글자가 깨짐** — 한글 폰트 문제입니다. 템플릿이 Google Fonts 를 불러오니 인터넷 연결을 확인하세요.
