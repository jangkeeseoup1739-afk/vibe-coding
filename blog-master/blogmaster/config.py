"""설정 로드. 비밀값은 환경변수(.env)에서만 읽고, 절대 파일로 저장하지 않는다."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    def load_dotenv(*_a, **_k):
        return False

ROOT = Path(__file__).resolve().parent.parent
RUNS_DIR = ROOT / "runs"
DATA_DIR = ROOT / "data"
PROMPTS_DIR = ROOT / "prompts"
TEMPLATES_DIR = ROOT / "templates"

# 네이버 블로그 글 본문 상한 (Uplika/네이버 기준)
NAVER_BODY_LIMIT = 30_000
NAVER_TITLE_LIMIT = 100
NAVER_MAX_TAGS = 30
NAVER_MAX_IMAGES = 40


@dataclass
class Secrets:
    """환경변수에서만 읽히는 값들. repr 에 노출되지 않게 감춘다."""

    openai_api_key: str = field(default="", repr=False)
    openai_base_url: str = ""
    openai_model: str = "gpt-4o"

    naver_ad_api_key: str = field(default="", repr=False)
    naver_ad_secret_key: str = field(default="", repr=False)
    naver_ad_customer_id: str = ""

    naver_openapi_client_id: str = field(default="", repr=False)
    naver_openapi_client_secret: str = field(default="", repr=False)

    pexels_api_key: str = field(default="", repr=False)
    pixabay_api_key: str = field(default="", repr=False)

    def has_openai(self) -> bool:
        return bool(self.openai_api_key)

    def has_searchad(self) -> bool:
        return bool(self.naver_ad_api_key and self.naver_ad_secret_key and self.naver_ad_customer_id)

    def has_openapi(self) -> bool:
        return bool(self.naver_openapi_client_id and self.naver_openapi_client_secret)


@dataclass
class BlogProfile:
    blog_id: str = "ks506l"
    blog_name: str = "분양본부 장소장 | 부동산·생활경제 정보통"
    default_category: str = "부동산 뉴스"
    # 글 톤 - 프롬프트에 그대로 들어간다
    persona: str = (
        "분양 현장을 20년 넘게 뛴 '장소장'. 부동산·생활경제 정책을 "
        "실수요자가 손해 안 보게 풀어 설명한다. 과장·단정·투자 권유는 하지 않는다."
    )
    reader: str = "내 집 마련을 준비하는 30~50대 실수요자, 분양·청약·대출 관심층"


@dataclass
class Config:
    secrets: Secrets
    blog: BlogProfile
    root: Path = ROOT

    @property
    def runs_dir(self) -> Path:
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        return RUNS_DIR

    @property
    def data_dir(self) -> Path:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        return DATA_DIR


def load_config(env_file: str | os.PathLike | None = None) -> Config:
    load_dotenv(env_file or (ROOT / ".env"), override=False)
    g = os.getenv
    secrets = Secrets(
        openai_api_key=g("OPENAI_API_KEY", "").strip(),
        openai_base_url=g("OPENAI_BASE_URL", "").strip(),
        openai_model=g("OPENAI_MODEL", "gpt-4o").strip() or "gpt-4o",
        naver_ad_api_key=g("NAVER_AD_API_KEY", "").strip(),
        naver_ad_secret_key=g("NAVER_AD_SECRET_KEY", "").strip(),
        naver_ad_customer_id=g("NAVER_AD_CUSTOMER_ID", "").strip(),
        naver_openapi_client_id=g("NAVER_OPENAPI_CLIENT_ID", "").strip(),
        naver_openapi_client_secret=g("NAVER_OPENAPI_CLIENT_SECRET", "").strip(),
        pexels_api_key=g("PEXELS_API_KEY", "").strip(),
        pixabay_api_key=g("PIXABAY_API_KEY", "").strip(),
    )
    blog = BlogProfile(
        blog_id=g("BLOG_ID", "ks506l").strip(),
        blog_name=g("BLOG_NAME", BlogProfile.blog_name).strip(),
        default_category=g("DEFAULT_CATEGORY", "부동산 뉴스").strip(),
    )
    return Config(secrets=secrets, blog=blog)
