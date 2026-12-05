"""폰트 CRUD API"""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import func
from ..database import get_db
from ..preview_lack import lack_of
from .. import content_cache
from ..models import Font, Tag, FontPairing
from ..auth import require_password_changed
from ..license_text import full_text
from ..redistribution import NO_REDISTRIBUTE
from ..landing import page_of
from ..schemas import FontCreate, FontUpdate, FontOut, FontReorderRequest
from ..webfont_check import check_webfont, normalize_css_url

router = APIRouter(prefix="/api/fonts", tags=["fonts"])


class WebfontCheckRequest(BaseModel):
    """어드민이 저장 전에 웹폰트 등록값을 미리 검사할 때 쓰는 입력."""
    webfont_family: Optional[str] = None
    webfont_css_url: Optional[str] = None
    webfont_weights: List[int] = Field(default_factory=list)


class MetricItem(BaseModel):
    """폰트 하나의 조판 실측값 (정의는 app/font_metrics.py).

    범위는 넉넉히 잡되 0 과 음수는 막는다. 지금까지 잰 296종이
    x 0.36~1.06 · w 0.29~1.2 · d 0.12~0.82 안에 있다.
    """
    id: int
    x: float = Field(gt=0, lt=3)
    w: float = Field(gt=0, lt=3)
    d: float = Field(gt=0, le=1)


class MetricsUpload(BaseModel):
    items: List[MetricItem] = Field(min_length=1)


def _paired_font_ids(db: Session) -> set:
    """페어링에 포함된 폰트 id 집합 (조합추천 뱃지용)"""
    ids = set()
    for (a, b) in db.query(FontPairing.title_font_id, FontPairing.body_font_id).all():
        ids.add(a); ids.add(b)
    return ids


def _parse_webfont_weights(csv: str) -> List[int]:
    if not csv:
        return []
    out = []
    for part in csv.split(","):
        part = part.strip()
        if part.isdigit():
            out.append(int(part))
    return out


# 샘플 이미지 보유 여부는 디스크 인덱스로 판단한다 (DB 컬럼 없음).
# 순환 임포트를 피하려고 함수 안에서 늦게 임포트한다.
def _has_sample(font_id: int) -> bool:
    try:
        from .sample_image import has_sample
        return has_sample(font_id)
    except Exception:
        return False


def _file_source(font_id: int) -> str:
    """파일 출처('user' 등). 순환 임포트를 피해 함수 안에서 늦게 임포트한다."""
    try:
        from .files import file_source_of
        return file_source_of(font_id)
    except Exception:
        return ""


def _file_version(font_id: int, wmt: dict = None) -> int:
    """파일의 판. 프론트가 주소에 ?v= 로 붙여 캐시를 가른다. wmt: files.weight_file_mtimes() 결과(목록용)."""
    try:
        from .files import file_version_of
        return file_version_of(font_id, wmt)
    except Exception:
        return 0


def _has_zip(font_id: int) -> bool:
    """배포용 ZIP 보유 여부. files 라우터가 파일 자리를 안다."""
    try:
        from .files import has_zip
        return has_zip(font_id)
    except Exception:
        return False


def _available_weights(font: Font) -> list:
    """이 폰트가 실제로 쓸 수 있는 굵기. 파일을 확인하므로 부를 때만 부른다."""
    try:
        from .files import _merged_weights
        return [w["weight"] for w in _merged_weights(font)]
    except Exception:
        return []


def _has_license_full(font: Font) -> bool:
    """전문을 보여줄 수 있는 폰트인가. 파일 읽기는 한 번만 일어난다(캐시)."""
    lic = (font.meta or {}).get("license")
    return bool(full_text(lic)[0]) if isinstance(lic, dict) else False


def _safe_meta(font: Font) -> dict:
    """응답에 나갈 meta. 재배포를 막아 둔 폰트는 라이선스 '원문' 링크도 갈아 끼운다.

    그 폰트들의 meta.license.url 이 구글 드라이브 사본을 가리키고 있었다.
    다운로드만 막고 이 링크를 두면 화면에 "원문"이라는 이름으로 같은 사본을
    안내하는 셈이다. 원본 meta 를 건드리지 않으려고 얕은 복사로 바꾼다.
    """
    meta = font.meta or {}
    official = NO_REDISTRIBUTE.get(font.id)
    lic = meta.get("license")
    if not official or not isinstance(lic, dict):
        return meta
    meta = dict(meta)
    meta["license"] = dict(lic, url=official)
    return meta


def _to_out(font: Font, paired_ids: set = frozenset(),
            with_weights: bool = False, wmt: dict = None) -> FontOut:
    return FontOut(
        has_pairing=font.id in paired_ids,
        id=font.id,
        name=font.name,
        maker=font.maker,
        weights=font.weights or "1종",
        # 재배포를 막아 둔 폰트는 제작사 배포처가 DB 값을 이긴다.
        # (app/redistribution.py 주석 참고)
        url=NO_REDISTRIBUTE.get(font.id) or font.url or "",
        stack=font.stack or "'Nanum Gothic',sans-serif",
        is_english=bool(font.is_english),
        is_pick=bool(font.is_pick),
        primary_weight=int(font.primary_weight or 400),
        webfont_family=font.webfont_family or None,
        webfont_css_url=font.webfont_css_url or None,
        webfont_weights=_parse_webfont_weights(font.webfont_weights),
        has_file=bool(font.has_file),
        sort_order=font.sort_order,
        tags=[t.name for t in font.tags],
        meta=_safe_meta(font),
        has_license_full=_has_license_full(font),
        like_count=font.like_count or 0,
        has_sample=_has_sample(font.id),
        # has_zip 이 True 면 상세페이지 버튼이 우리 서버 파일을 내려받는다.
        # 재배포를 막아 둔 폰트는 파일이 있어도 없는 것으로 알린다 —
        # 그래야 버튼이 위의 배포처 링크로 간다.
        has_zip=(font.id not in NO_REDISTRIBUTE) and _has_zip(font.id),
        download_page=page_of(font.id),
        available_weights=_available_weights(font) if with_weights else [],
        file_source=_file_source(font.id),
        file_version=_file_version(font.id, wmt),
    )


def _attach_webfont_check(font: Font, out: FontOut) -> FontOut:
    """웹폰트로 등록된 폰트면 저장 직후 실제 CSS를 확인해 경고를 응답에 담는다.

    검증 실패가 저장을 막지는 않는다 — 외부 CDN이 잠깐 죽었다고 폰트 등록 자체가
    불가능해지면 곤란하므로, 어드민에게 알리되 저장은 그대로 진행한다.
    """
    if not (font.webfont_css_url or font.webfont_family):
        return out
    try:
        result = check_webfont(
            font.webfont_family, font.webfont_css_url,
            _parse_webfont_weights(font.webfont_weights),
        )
        out.webfont_errors = result["errors"]
        out.webfont_warnings = result["warnings"]
    except Exception:  # noqa: BLE001
        pass
    return out


def _resolve_tags(db: Session, tag_names: list) -> List[Tag]:
    """카테고리 이름 배열 → Tag 객체 배열. 없는 카테고리는 자동 생성."""
    tags = []
    for name in tag_names:
        name = name.strip()
        if not name:
            continue
        tag = db.query(Tag).filter(Tag.name == name).first()
        if not tag:
            max_order = db.query(func.max(Tag.sort_order)).scalar() or 0
            tag = Tag(name=name, sort_order=max_order + 10)
            db.add(tag)
            db.flush()
        tags.append(tag)
    return tags


# 목록에는 싣지 않는 meta 칸 — 상세페이지(GET /api/fonts/{id})가 따로 내려준다.
_META_DETAIL_ONLY = frozenset({"license", "intro"})

# 목록에는 약관 원문 대신 허용 여부만 8글자로 싣는다(2026-10-27, 전체 무료폰트 '라이선스 조건' 거르기·정렬용).
# 자리 순서: 인쇄·웹사이트·포장지·영상·임베딩·BI/CI·수정·재배포. 글자: y 가능 · c 조건부 · n 불가 · q 확인 필요.
# 확인(verified)한 폰트만 싣는다 — 확인 전 값을 '가능'으로 보여 주면 안 된다(상세페이지와 같은 원칙).
_LIC_KEYS = ("print", "web", "package", "video", "embed", "bici", "modify", "redist")


def _license_code(lic) -> str:
    if not isinstance(lic, dict) or not lic.get("verified"):
        return ""
    perms = lic.get("perms") if isinstance(lic.get("perms"), dict) else {}
    out = ""
    for k in _LIC_KEYS:
        v = str(perms.get(k) or "q").lower()[:1]
        out += v if v in "ycnq" else "q"
    return out


_RELEASE_DATES = None


def _release_dates() -> dict:
    """폰트별 출시일 {id: 'YYYY-MM-DD'} — app/release_dates.json (2026-10-27).
    폰트 파일 안 날짜(head.created)를 모아 말이 안 되는 값을 손본 표다. 만든 도구·기준은
    projects/폰트픽/출시일_2026-10-27. 표에 없는 폰트(새로 등록한 것)는 등록한 날을 쓴다."""
    global _RELEASE_DATES
    if _RELEASE_DATES is None:
        import json as _json
        from pathlib import Path as _Path
        p = _Path(__file__).resolve().parent.parent / "release_dates.json"
        try:
            _RELEASE_DATES = {int(k): v for k, v in _json.loads(p.read_text(encoding="utf-8")).items() if v}
        except Exception:
            _RELEASE_DATES = {}
    return _RELEASE_DATES


def _hub_picks(db: Session):
    """용도 허브에서 뽑힌 자리 → (신상폰트 순서 {font_id: 1부터}, 허브 점수 {font_id: 0~2},
    폰트픽 오리지널 순서 {font_id: 1부터}).

    허브 점수(2026-10-27 '추천순'): 공개 중인 허브(신상폰트 빼고)마다 그 칸에 들었으면
    맨 위 1.0 ~ 맨 아래 0.5 를 더하고 2 에서 자른다 — 여러 쓰임에 두루 뽑힌 폰트가 앞선다.
    어드민이 칸을 고치면 use_case_fonts 가 바뀌어 목록 캐시 판도 오른다(content_cache._CONTENT_TABLES)."""
    from ..models import UseCase
    new_rank, hub, orig_rank = {}, {}, {}
    for uc in db.query(UseCase).all():
        picks = list(uc.fonts)
        if uc.slug == "new":
            new_rank = {x.font_id: i + 1 for i, x in enumerate(picks)}
            continue
        # '폰트픽 오리지널'(12/2)은 쓰임 허브가 아니라 만든 곳으로 모은 칸이라 추천 점수에 넣지 않는다.
        # 대신 전체 무료폰트 정렬 칸의 '폰트픽 오리지널'이 이 순서를 쓴다.
        if uc.slug == "original":
            if uc.is_active:
                orig_rank = {x.font_id: i + 1 for i, x in enumerate(picks)}
            continue
        if not uc.is_active or not picks:
            continue
        n = len(picks)
        for i, x in enumerate(picks):
            hub[x.font_id] = hub.get(x.font_id, 0) + 1.0 - 0.5 * i / max(1, n - 1)
    return new_rank, {k: min(2.0, v) for k, v in hub.items()}, orig_rank


def _rec_score(hub: float, lic8: str, weights: str) -> int:
    """'추천순' 점수 0~1000 (2026-10-27, 사용자님이 (나) 자동 추천 점수로 정함).
    허브 선정 60% · 라이선스 폭 25%(가능 1·조건부 0.5, 확인 전 0) · 굵기 수 15%(9개에서 가득).
    인기(조회수)는 넣지 않는다 — 그건 '인기순'이 맡는다. 한글 글자 수는 1,000종 중 295종만 재 두어 뺐다."""
    import re as _re
    lic = sum(1.0 if c == "y" else 0.5 if c == "c" else 0.0 for c in (lic8 or "")) / 8
    m = _re.match(r"\d+", str(weights or ""))
    wt = min(int(m.group()) if m else 1, 9) / 9
    return round(1000 * (0.6 * hub / 2 + 0.25 * lic + 0.15 * wt))


# 공개 API
@router.get("", response_model=List[FontOut])
def list_fonts(weights: int = 0):
    """모든 방문자가 호출. sort_order 순으로 정렬.

    weights=1 이면 폰트마다 쓸 수 있는 굵기(available_weights)를 함께 싣는다.
    기본으로 싣지 않는 이유: 폰트마다 파일 존재를 확인해야 해서 227종이면
    약 30ms 가 는다. 그 값이 필요한 곳은 조합 페이지의 폰트 선택창 하나뿐이라,
    홈 갤러리를 여는 모든 사람이 낼 비용은 아니다.

    meta 중 상세페이지에서만 쓰는 칸은 응답에서 뺀다(_META_DETAIL_ONLY).
    상세페이지는 GET /api/fonts/{id} 를 따로 부르므로 화면에 나오는 정보는
    그대로다. 어드민 편집창도 폰트 하나를 다시 불러오도록 맞춰져 있다
    (static/admin.html).

      license  약관 원문이 길어 목록의 35%(127KB)를 차지했다
      intro    큐레이터 소개글. 239종 전부에 있어 115KB — 뺀 시점 기준으로
               목록 응답의 38% 였다. 홈 갤러리는 이 글을 쓰지 않는다
               (쓰는 것은 meta.preview_text 와 추천용 태그뿐)
    """
    # 응답을 JSON 바이트째 캐시한다(app/content_cache.py). 어드민이 폰트·태그를
    # 고치면 판이 올라 다음 요청이 새로 굽고, 파일만 바뀌는 경우는 TTL 이 받는다.
    # Response 를 직접 돌려주므로 response_model 검증도 건너뛴다 — 만들 때 이미
    # FontOut 으로 검증한 값이다.
    # TTL 이 지나면 옛 목록으로 바로 답하고 새 목록은 뒤에서 굽는다(background) — 예전에는 2분이 지난 뒤
    # 처음 들어온 사람이 굽는 몇 초를 그대로 기다려 '처음 들어가면 카드가 1초 넘게 안 나왔다'(2026-10-29).
    w = int(bool(weights))
    body = content_cache.get(f"fonts:list:{w}", ttl=_LIST_TTL[w], build=lambda: _build_list(bool(w)), background=True)
    return Response(content=body, media_type="application/json")


# weights=1 은 조합 찾기 '폰트 고르기' 창 하나만 쓰는데, 굽는 데 2초가 걸린다(2026-10-07 실측, 528종).
# 방문이 드물면 2분 TTL 이 늘 지나 있어서 창을 여는 사람마다 기다렸다 → 30분으로 늘린다.
# 폰트·태그·파일을 고치면 판이 올라 곧바로 새로 구우므로(content_cache.bump) 낡은 값이 남지 않는다.
_LIST_TTL = {0: 120, 1: 1800}


def warm_list() -> None:
    """기동 직후 목록을 미리 굽는다(app/main.py) — 배포 뒤 첫 방문자가 굽는 시간을 기다리지 않게."""
    content_cache.get("fonts:list:0", ttl=_LIST_TTL[0], build=lambda: _build_list(False))


def _build_list(weights: bool) -> bytes:
    """목록 JSON 을 굽는다. 뒤에서(스레드) 구울 때도 쓰므로 요청의 DB 세션 대신 제 세션을 연다.

    폰트마다 태그를 따로 묻고(지연 로딩) 굵기 파일 폴더를 따로 훑던 것을 한 번씩으로 줄였다(2026-10-29)."""
    import json as _json
    from fastapi.encoders import jsonable_encoder
    from sqlalchemy.orm import selectinload
    from ..database import SessionLocal
    from .files import weight_file_mtimes
    db = SessionLocal()
    try:
        fonts = db.query(Font).options(selectinload(Font.tags)).order_by(Font.sort_order, Font.id).all()
        paired = _paired_font_ids(db)
        new_rank, hub, orig_rank = _hub_picks(db)
        rel = _release_dates()
        wmt = weight_file_mtimes()
        out = []
        for f in fonts:
            item = _to_out(f, paired, with_weights=weights, wmt=wmt)
            # font.meta를 직접 지우면 SQLAlchemy가 변경으로 보고 DB에 반영한다.
            # 반드시 복사본에서 빼고 더한다.
            meta = dict(item.meta or {})
            lic8 = _license_code(meta.get("license"))
            for k in _META_DETAIL_ONLY:
                meta.pop(k, None)
            if lic8:
                meta["lic"] = lic8
            # '최근 추가순'(전체 무료폰트, 2026-10-27): 신상폰트 칸 순서 → 출시일(rel) 내림차순.
            # 출시일은 폰트 파일 안 날짜를 손본 표(app/release_dates.json), 없으면 등록한 날.
            d = rel.get(f.id) or (f.created_at.strftime("%Y-%m-%d") if f.created_at else "")
            if d:
                meta["rel"] = d
            if f.id in new_rank:
                meta["new"] = new_rank[f.id]
            if f.id in orig_rank:
                meta["orig"] = orig_rank[f.id]   # 전체 무료폰트 정렬 '폰트픽 오리지널'(12/2)
            meta["rec"] = _rec_score(hub.get(f.id, 0.0), lic8, f.weights)
            lack = lack_of(f)          # 견본 문구 글자 중 이 폰트에 없는 것(app/preview_lack.py, 11/13)
            if lack:
                meta["lack"] = lack
            item.meta = meta
            out.append(item)
        return _json.dumps(jsonable_encoder(out), ensure_ascii=False).encode("utf-8")
    finally:
        db.close()


# ⚠️ 아래 두 경로는 반드시 `/{font_id}` 보다 먼저 선언해야 한다.
#    FastAPI는 선언 순서대로 매칭하므로, 뒤에 두면 "webfont-audit"을 font_id(int)로
#    파싱하려다 422를 낸다.

@router.post("/webfont-check")
def webfont_check(
    payload: WebfontCheckRequest,
    _admin = Depends(require_password_changed),
) -> dict:
    """저장 전에 웹폰트 등록값이 실제로 동작하는지 검사한다 (DB 변경 없음).

    CSS를 실제로 받아와서 @font-face 존재 여부, font-family 일치, 굵기 제공 여부를
    확인해 errors/warnings로 돌려준다.
    """
    return check_webfont(
        payload.webfont_family, payload.webfont_css_url, payload.webfont_weights,
    )


@router.get("/webfont-audit")
def webfont_audit(
    db: Session = Depends(get_db),
    _admin = Depends(require_password_changed),
) -> dict:
    """웹폰트로 등록된 폰트를 전수 점검한다.

    등록 시점 검증이 없던 때 들어간 잘못된 값을 찾아내기 위한 관리자용 도구.
    """
    rows = (
        db.query(Font)
        .filter(Font.webfont_css_url.isnot(None))
        .order_by(Font.sort_order, Font.id)
        .all()
    )
    items, broken = [], 0
    for f in rows:
        result = check_webfont(
            f.webfont_family, f.webfont_css_url, _parse_webfont_weights(f.webfont_weights),
        )
        if not result["ok"] or result["warnings"]:
            broken += 1
        items.append({
            "id": f.id,
            "name": f.name,
            "webfont_family": f.webfont_family,
            "webfont_css_url": f.webfont_css_url,
            "webfont_weights": _parse_webfont_weights(f.webfont_weights),
            **result,
        })
    return {"checked": len(items), "problem_count": broken, "items": items}


@router.get("/license-axes")
def license_axes():
    """라이선스 표의 축 정의. 어드민 입력 화면이 이걸 받아 칸을 그린다.

    같은 표가 세 군데 있었다 — app/routers/design.py 의 _PERM_LABELS(크롤러가
    읽는 SSR 표), static/font.html 의 LIC_AXES(화면이 그리는 표), 그리고
    static/admin.html 의 LIC_AXES(입력 칸). 어드민 것만 어긋나 있었다:
    '조건부 허용' 을 넣을 버튼이 아예 없어서, 상세페이지는 표시할 수 있는
    값을 **입력할 방법이 없었다**. 실제로 상세페이지 80장을 훑어 보니
    조건부는 한 번도 안 쓰였다.

    그래서 어드민의 사본을 지우고 여기서 받아 가게 한다. 남은 사본은 둘인데,
    그쪽은 같은 표를 서버와 화면이 각각 그리는 것이라 성격이 다르다.

    로그인 없이도 열어 둔다 — 공개된 상세페이지에 이미 그대로 적혀 있는
    내용이라 감출 것이 없고, 어드민 화면이 로그인 전에도 칸을 그릴 수 있다.
    """
    from .design import _OFL_SCOPE, _PERM_LABELS, _PERM_SHORT
    return {
        "axes": [{"key": k, "label": lab, "scope": sc}
                 for k, lab, sc in _PERM_LABELS],
        # 상세페이지는 이 둘을 'OFL' 한 줄로 합쳐 보여 준다. 입력은 따로 받는다.
        "ofl": {"keys": ["modify", "redist"], "label": "OFL",
                "scope": _OFL_SCOPE},
        "values": [{"key": k, "short": v} for k, v in _PERM_SHORT.items()],
    }


@router.get("/popular")
def popular_fonts(days: int = 7, limit: int = 10, mode: str = "mixed",
                  db: Session = Depends(get_db)):
    """상세페이지 조회 기준 순위. 순위만 준다.

    기본은 **섞기(mixed)** 다 — 홀수 자리는 최근 N일 누적 상위, 짝수 자리는
    급상승. 누적만 쓰면 순위가 굳기 때문이다(app/font_views.py 의 급상승
    주석에 실측값이 있다). 화면에는 둘 다 '인기 N' 으로 나간다.

    mode 로 한쪽만 볼 수도 있다: total(누적만) · trending(급상승만).
    바꾸기 전에 어떻게 달라지는지 견주어 보라고 남겨 둔 것이다.

    조회수 숫자는 담지 않는다 — 방문이 적을 때 '조회 3' 같은 수가 보이면
    오히려 허술해 보인다. 화면은 순위만 쓴다.

    자료가 없으면 빈 목록이다. 그때 갤러리는 예전과 똑같이 보인다.

    ⚠️ 이 경로는 "/{font_id}" 보다 위에 있어야 한다. 아래에 두면
    'popular' 를 font_id 로 읽으려다 422 가 난다.
    """
    days = max(1, min(int(days or 7), 90))
    limit = max(1, min(int(limit or 10), 50))

    def build():
        try:
            from ..font_views import mixed_top, top_fonts, trending_fonts
            if mode == "total":
                ids = top_fonts(db, days=days, limit=limit)
            elif mode == "trending":
                ids = trending_fonts(db, limit=limit)
            else:
                ids = mixed_top(db, days=days, limit=limit)
        except Exception:
            ids = []
        return [{"id": fid, "rank": i + 1} for i, fid in enumerate(ids)]

    # 폰트 1,000종의 바탕 점수·조회수를 섞어 매번 계산하던 것을 5분 캐시한다(2026-10-23 — 서치콘솔
    # 평균 응답 508ms, 101바이트 답에 0.3~0.5초). 순위는 조회수라 판(content_cache 버전)이 아니라 TTL 로 낡는다.
    return content_cache.get(f"fonts:popular:{mode}:{days}:{limit}", ttl=300, build=build)


@router.get("/popular-order")
def popular_order(days: int = 30, db: Session = Depends(get_db)):
    """갤러리 '인기순' — 최근 N일 조회가 있는 폰트 id 를 많이 본 순서대로.

    /popular 는 배지용 열 자리뿐이라, 그 뒤를 줄 세울 순서가 따로 필요하다.
    숫자는 담지 않는다(/popular 와 같은 이유). 조회가 없는 폰트는 목록에
    없고, 화면은 그 폰트들을 어드민 저장 순서대로 맨 뒤에 둔다.

    조회수 표는 content_cache 가 지켜보는 표가 아니므로(매 조회마다 쓰인다)
    10분 TTL 로만 캐시한다.

    ⚠️ 이 경로는 "/{font_id}" 보다 위에 있어야 한다(위 popular 와 같은 이유).
    """
    days = max(7, min(int(days or 30), 90))

    def build():
        try:
            from ..font_views import view_order
            return view_order(db, days=days)
        except Exception:
            return []

    return {"ids": content_cache.get(f"fonts:order:{days}", ttl=600, build=build)}


@router.get("/metrics")
def list_metrics(db: Session = Depends(get_db)):
    """폰트마다 조판 실측값(x·w·d). 값이 없는 폰트는 셋 다 null 이다.

    tools/measure_metrics.py 가 '아직 안 잰 폰트'를 찾고, 다시 잰 값이 DB 와
    같은지 대 볼 때 쓴다. 숫자 세 개뿐이라 로그인 없이 열어 둔다.

    ⚠️ 이 경로는 "/{font_id}" 보다 위에 있어야 한다(위 popular 와 같은 이유).
    """
    rows = db.query(Font.id, Font.name, Font.metric_x, Font.metric_w,
                    Font.metric_d).order_by(Font.id).all()
    return [{"id": i, "name": n, "x": x, "w": w, "d": d}
            for i, n, x, w, d in rows]


@router.post("/metrics")
def save_metrics(
    payload: MetricsUpload,
    db: Session = Depends(get_db),
    _admin = Depends(require_password_changed),
):
    """재 온 실측값을 폰트에 적는다. 배포 없이 조합 점수에 바로 쓰인다.

    값은 로컬에서 tools/measure_metrics.py 로 잰다(운영에서 재지 않는 이유는
    app/font_metrics.py). ORM 으로 고치므로 updated_at 이 바뀌고, 조합 페이지의
    계열별 추천 캐시(font_pair_engine._catalog_stamp)도 그걸 보고 새로 계산한다.
    """
    by_id = {f.id: f for f in db.query(Font).filter(
        Font.id.in_([it.id for it in payload.items])).all()}
    updated, not_found = [], []
    for it in payload.items:
        f = by_id.get(it.id)
        if f is None:
            not_found.append(it.id)
            continue
        f.metric_x = round(it.x, 3)
        f.metric_w = round(it.w, 3)
        f.metric_d = round(it.d, 3)
        updated.append(it.id)
    db.commit()
    return {"updated": len(updated), "ids": updated, "not_found": not_found}


@router.get("/{font_id}/license", include_in_schema=False)
def get_license_text(font_id: int, db: Session = Depends(get_db)):
    """라이선스 전문. 상세페이지에서 '펼쳐 보기'를 눌렀을 때만 부른다.

    페이지 HTML 에 미리 싣지 않는 이유는 app/license_text.py 주석 참고 —
    OFL 만 60종 넘게 같은 문서라, 전부 실으면 상세페이지가 서로 닮아진다.
    """
    font = db.query(Font).filter(Font.id == font_id).first()
    if font is None:
        raise HTTPException(status_code=404, detail="폰트를 찾을 수 없습니다")
    lic = (font.meta or {}).get("license")
    lic = lic if isinstance(lic, dict) else {}
    text, origin = full_text(lic)
    return {
        "name": lic.get("name") or "",
        "url": NO_REDISTRIBUTE.get(font_id) or lic.get("url") or "",
        "full": text,
        "origin": origin,
    }


@router.get("/{font_id}", response_model=FontOut)
def get_font(font_id: int, db: Session = Depends(get_db)):
    font = db.query(Font).filter(Font.id == font_id).first()
    if not font:
        raise HTTPException(status_code=404, detail="폰트를 찾을 수 없습니다")
    return _with_lack(_to_out(font, _paired_font_ids(db)), font)


def _with_lack(item, font):
    """meta 사본에 lack(그 폰트에 없는 견본 글자)을 더한다 — font.meta 를 직접 바꾸면 DB 에 쓰인다."""
    lack = lack_of(font)
    if lack:
        item.meta = dict(item.meta or {}, lack=lack)
    return item


# 관리자 API
@router.post("", response_model=FontOut, status_code=status.HTTP_201_CREATED)
def create_font(
    payload: FontCreate,
    db: Session = Depends(get_db),
    _admin = Depends(require_password_changed),
):
    if not payload.tags:
        raise HTTPException(status_code=400, detail="카테고리를 1개 이상 선택해야 합니다")

    # sort_order: 가장 끝으로
    max_order = db.query(func.max(Font.sort_order)).scalar() or 0
    font = Font(
        name=payload.name,
        maker=payload.maker,
        weights=payload.weights,
        url=payload.url or "",
        stack=payload.stack,
        is_english=payload.is_english,
        is_pick=payload.is_pick,
        primary_weight=payload.primary_weight or 400,
        webfont_family=(payload.webfont_family or "").strip() or None,
        # @import url("...") 처럼 복사해 붙여넣어도 주소만 뽑아서 저장한다
        webfont_css_url=normalize_css_url(payload.webfont_css_url) or None,
        webfont_weights=",".join(str(w) for w in (payload.webfont_weights or [])) or None,
        meta=payload.meta or {},
        sort_order=max_order + 10,
    )
    font.tags = _resolve_tags(db, payload.tags)
    db.add(font)
    db.commit()
    db.refresh(font)
    return _attach_webfont_check(font, _to_out(font))


@router.patch("/{font_id}", response_model=FontOut)
def update_font(
    font_id: int,
    payload: FontUpdate,
    db: Session = Depends(get_db),
    _admin = Depends(require_password_changed),
):
    font = db.query(Font).filter(Font.id == font_id).first()
    if not font:
        raise HTTPException(status_code=404, detail="폰트를 찾을 수 없습니다")

    data = payload.model_dump(exclude_unset=True)
    if "tags" in data:
        tag_names = data.pop("tags")
        font.tags = _resolve_tags(db, tag_names)
    if "webfont_weights" in data:
        weights = data.pop("webfont_weights") or []
        font.webfont_weights = ",".join(str(w) for w in weights) or None
    if "webfont_family" in data:
        v = (data.pop("webfont_family") or "").strip()
        font.webfont_family = v or None
    if "webfont_css_url" in data:
        # @import url("...") 처럼 복사해 붙여넣어도 주소만 뽑아서 저장한다
        font.webfont_css_url = normalize_css_url(data.pop("webfont_css_url")) or None
    for k, v in data.items():
        setattr(font, k, v)
    db.commit()
    db.refresh(font)
    return _attach_webfont_check(font, _to_out(font))


@router.delete("/{font_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_font(
    font_id: int,
    db: Session = Depends(get_db),
    _admin = Depends(require_password_changed),
):
    font = db.query(Font).filter(Font.id == font_id).first()
    if not font:
        raise HTTPException(status_code=404, detail="폰트를 찾을 수 없습니다")
    db.delete(font)
    db.commit()


@router.post("/reorder", response_model=List[FontOut])
def reorder_fonts(
    payload: FontReorderRequest,
    db: Session = Depends(get_db),
    _admin = Depends(require_password_changed),
):
    """폰트 정렬 순서 일괄 변경. items: [{id, sort_order}, ...]"""
    for item in payload.items:
        # 순서만 바꾸는 것이라 수정일(updated_at)은 그대로 — 사이트맵 lastmod 가 거짓이 되지 않게.
        db.query(Font).filter(Font.id == item.id).update(
            {"sort_order": item.sort_order, "updated_at": Font.updated_at})
    db.commit()
    fonts = db.query(Font).order_by(Font.sort_order, Font.id).all()
    paired = _paired_font_ids(db)
    return [_to_out(f, paired) for f in fonts]
