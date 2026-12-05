"""API 요청/응답 스키마 (Pydantic)"""
from datetime import datetime
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, ConfigDict


# ─────────── Tag ───────────
class TagBase(BaseModel):
    name: str = Field(min_length=1, max_length=50)


class TagCreate(TagBase):
    pass


class TagUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=50)
    sort_order: Optional[int] = None


class TagOut(TagBase):
    id: int
    sort_order: int
    # 'use' | 'shape' | 'mood' | None(미분류)
    axis: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)


# ─────────── Font ───────────
class FontBase(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    maker: str = Field(min_length=1, max_length=100)
    weights: str = "1종"
    url: Optional[str] = ""
    stack: str = "'Nanum Gothic',sans-serif"
    is_english: bool = False
    is_pick: bool = False
    primary_weight: int = 400
    # 웹폰트 CDN 소스 (Google Fonts 등) — 채워져 있으면 파일 업로드 없이 프론트가 이 값으로 로드
    webfont_family: Optional[str] = None
    webfont_css_url: Optional[str] = None
    webfont_weights: List[int] = Field(default_factory=list)


class FontCreate(FontBase):
    tags: List[str] = Field(default_factory=list, description="카테고리 이름 배열")
    meta: Dict[str, Any] = Field(default_factory=dict)


class FontUpdate(BaseModel):
    name: Optional[str] = None
    maker: Optional[str] = None
    weights: Optional[str] = None
    url: Optional[str] = None
    stack: Optional[str] = None
    is_english: Optional[bool] = None
    is_pick: Optional[bool] = None
    primary_weight: Optional[int] = None
    webfont_family: Optional[str] = None
    webfont_css_url: Optional[str] = None
    webfont_weights: Optional[List[int]] = None
    tags: Optional[List[str]] = None
    meta: Optional[Dict[str, Any]] = None
    sort_order: Optional[int] = None


class FontOut(FontBase):
    id: int
    has_file: bool
    has_pairing: bool = False
    sort_order: int
    tags: List[str]  # 이름 배열
    meta: Dict[str, Any] = Field(default_factory=dict)
    like_count: int = 0
    # 상세페이지 '글자 견본' 자리를 대체하는 샘플 이미지 보유 여부.
    # 실제 이미지는 GET /api/fonts/{id}/sample-image 로 받는다.
    has_sample: bool = False
    # 이 폰트가 실제로 쓸 수 있는 굵기. 목록 조회에서는 ?weights=1 로 물어볼
    # 때만 채워지고, 평소에는 빈 배열이다 — 폰트마다 파일을 확인해야 해서
    # 홈 갤러리(모든 방문자)가 늘 낼 비용은 아니기 때문이다.
    available_weights: List[int] = Field(default_factory=list)
    # 라이선스 전문을 펼쳐 볼 수 있는가. 전문 자체는 여기 싣지 않는다 —
    # 4,000자가 넘고 OFL 은 60종 넘게 같은 문서라, 목록·상세 응답마다 실으면
    # 페이지가 서로 닮아진다. 눌렀을 때 /api/fonts/{id}/license 로 따로 받는다.
    has_license_full: bool = False
    # 배포용 ZIP(어드민 업로드)이 있는가. 있으면 상세페이지 다운로드 버튼이
    # 배포처(url) 대신 우리 서버의 파일을 바로 내려준다.
    has_zip: bool = False
    # 전용 소개 페이지가 있는 폰트는 상세페이지 다운로드 버튼이 그 페이지로 간다 (app/landing.py).
    download_page: str = ""
    # 이 폰트의 파일이 어디서 왔는지: 'user'(어드민 업로드) | 'weights' | 'bundled-by-name' | ''
    # 프론트가 '업로드 파일 vs 웹폰트' 우선순위를 판단하는 데 쓴다. 어드민이 직접 올린
    # 파일은 웹폰트 설정보다 앞선다 — 올렸다는 행위 자체가 그 파일을 쓰겠다는 뜻이다.
    file_source: str = ""
    # 파일의 판. 주소에 ?v= 로 붙여 캐시를 가른다 (app/routers/files.py 참조).
    file_version: int = 0
    # 웹폰트 등록값 검증 결과. 생성/수정 응답에서만 채워지고 목록 조회에서는 항상 비어 있다
    # (목록마다 외부 CSS를 받아오면 느려지므로).
    webfont_errors: List[str] = Field(default_factory=list)
    webfont_warnings: List[str] = Field(default_factory=list)
    model_config = ConfigDict(from_attributes=True)


class LikeResponse(BaseModel):
    """좋아요 토글 응답"""
    font_id: int
    like_count: int
    liked: bool  # True=방금 +1, False=방금 -1


class FontReorderItem(BaseModel):
    id: int
    sort_order: int


class FontReorderRequest(BaseModel):
    """폰트 정렬 순서 일괄 변경"""
    items: List[FontReorderItem]


# ─────────── Notice ───────────
class NoticeBase(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = ""
    pinned: bool = False


class NoticeCreate(NoticeBase):
    pass


class NoticeUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    pinned: Optional[bool] = None


class NoticeOut(NoticeBase):
    id: int
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True)


# ─────────── Auth ───────────
class LoginRequest(BaseModel):
    username: str
    password: str


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=200)


class AuthStatus(BaseModel):
    authenticated: bool
    username: Optional[str] = None
    must_change_password: bool = False


# ─────────── File ───────────
class FileUploadResponse(BaseModel):
    id: int
    file_size: int
    original_size: int
    ratio: float
    format: str = "woff2"
    message: str = ""


# ─────────── SubmissionAnswer (폰트 찾기 답변 — 누구나 작성) ───────────
class AnswerOut(BaseModel):
    id: int
    nickname: str
    content: str
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


# ─────────── FontSubmission (폰트 찾기) ───────────
class SubmissionOut(BaseModel):
    id: int
    nickname: str
    font_name: str
    content: str
    link: str = ""
    image_path: Optional[str] = None
    status: str
    admin_reply: str = ""
    answers: List[AnswerOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True)


class SubmissionUpdate(BaseModel):
    """관리자 전용 — 상태/답변 수정 (하위호환용, 더 이상 UI에서 사용 안 함)"""
    status: Optional[str] = None
    admin_reply: Optional[str] = None


# ─────────── FontPairing (페어링 어드민 CRUD) ───────────
class PairingBase(BaseModel):
    theme: str = Field(min_length=1, max_length=50)
    title_font_id: int
    body_font_id: int
    sample_title: str = ""
    sample_body: str = ""
    description: str = ""
    title_weight: int = 700
    body_weight: int = 400
    sort_order: int = 0


class PairingCreate(PairingBase):
    pass


class PairingUpdate(BaseModel):
    theme: Optional[str] = None
    title_font_id: Optional[int] = None
    body_font_id: Optional[int] = None
    sample_title: Optional[str] = None
    sample_body: Optional[str] = None
    description: Optional[str] = None
    title_weight: Optional[int] = None
    body_weight: Optional[int] = None
    sort_order: Optional[int] = None


# ─────────── PreviewPhrase (문구 미리보기로 추천 받기) ───────────
class PreviewPhraseBase(BaseModel):
    text: str = Field(min_length=1, max_length=100)
    tags: Dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True
    sort_order: int = 0


class PreviewPhraseCreate(PreviewPhraseBase):
    pass


class PreviewPhraseUpdate(BaseModel):
    text: Optional[str] = Field(default=None, min_length=1, max_length=100)
    tags: Optional[Dict[str, Any]] = None
    is_active: Optional[bool] = None
    sort_order: Optional[int] = None


# ─────────── FontWeight (어드민 굵기 등록) ───────────
class FontWeightOut(BaseModel):
    weight: int
    label: str = ""
    source: str = "extra"  # "primary" | "extra" | "legacy" | "webfont"
    has_file: bool = True
