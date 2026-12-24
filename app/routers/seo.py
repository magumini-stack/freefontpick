"""SEO 라우터 — sitemap.xml + robots.txt + 디버그 엔드포인트"""
import os
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import Response, JSONResponse
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Font


router = APIRouter(tags=["seo"])

from ..site import SITE_URL


def _x(s) -> str:
    """XML 특수문자 이스케이프. 폰트 이름에 & 하나만 들어와도
    sitemap 전체가 파싱 불가가 되므로 반드시 거친다."""
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


# ── lastmod: 실제로 내용이 바뀐 날 (2026-10-04) ─────────────────────────────
# 예전에는 모든 주소에 '오늘'을 찍었다. 매일 549개가 전부 바뀌었다고 하는 사이트맵은
# 구글이 lastmod 를 믿지 않고 버린다. 그래서 바뀐 날을 그대로 적는다.
#   폰트 상세  폰트 행 수정일(어드민 편집) · 폰트 파일 · 활용 예시 이미지 중 가장 늦은 날
#   용도 허브  허브 행 수정일(추천 폰트·문구를 바꾸면 올라간다, use_cases_admin.py)
#   홈        허브들 중 가장 늦은 날(홈 본문이 허브 추천이다)
#   전체 폰트  폰트들 중 가장 늦은 날
#   매거진    걸어 둔 글 중 가장 늦은 날
#   그 밖(소개·FAQ·약관·GIF)  믿을 만한 날짜가 없어 lastmod 를 아예 안 쓴다(구글: 선택 항목)
# 좋아요·순서 바꾸기는 수정일을 건드리지 않게 해 두었다(likes.py, fonts.py reorder).
#
# LASTMOD_FLOOR: 상세·허브 '틀'이 검색에 보이게 바뀐 날. 폰트마다의 날짜가 이보다 이르면
# 이 날로 올린다. 2026-10-04 에 전 상세페이지 제목·설명·빵부스러기를 바꿨다.
# 다음에 틀을 크게 바꾸면(제목 형식, 구조화 데이터 등) 이 날짜를 그날로 고친다.
KST = timezone(timedelta(hours=9))
LASTMOD_FLOOR = datetime(2026, 10, 4, tzinfo=KST)


def _as_kst(v):
    """DB 시각(UTC, 시간대 없음)·파일 시각(epoch 초)을 KST datetime 으로. 없으면 None."""
    if v is None or v == 0:
        return None
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v, tz=KST)
    if isinstance(v, str):
        try:
            v = datetime.fromisoformat(v)
        except ValueError:
            return None
    if v.tzinfo is None:
        v = v.replace(tzinfo=timezone.utc)
    return v.astimezone(KST)


def _latest(*vals):
    got = [d for d in (_as_kst(v) for v in vals) if d is not None]
    return max(got) if got else None


# ── 폰트 상세 lastmod 는 '보이는 내용의 지문'이 바뀐 날 (2026-12-01) ────────────────
# 위 방식(폰트 행 수정일·파일 시각)은 한꺼번에 하는 손질에 흔들렸다 — 10/29 에 817곳, 10/04 바닥값에 172곳이
# 같은 날이 됐다(서치콘솔 '발견됨, 색인 안 됨' 827, 사용자님 12/1). 수정일은 실측값·라이선스 표 같은 일괄
# 작업에도 오르고, 파일 시각은 서버를 옮기면 새로 찍힌다. 그런 날짜를 구글은 믿지 않는다.
# 그래서 상세페이지에 보이는 것(이름·제작사·굵기·태그·소개·요약·라이선스·견본 문구·활용 예시 유무·대표 파일 크기)의
# 지문을 user_data/sitemap_dates.json 에 적어 두고, 지문이 달라진 날에만 날짜를 올린다.
# 처음 보는 폰트는 등록한 날(created_at)부터 시작한다.
_SEEN_PATH = Path(os.getenv("SITEMAP_DATES_PATH", "/app/user_data/sitemap_dates.json"))
_SIG_META = ("summary", "intro", "license", "preview_text", "sample_credit", "mood", "usage", "personality")


def _load_seen() -> dict:
    import json
    try:
        return json.loads(_SEEN_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_seen(seen: dict) -> None:
    import json
    try:
        _SEEN_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = _SEEN_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_SEEN_PATH)
    except OSError:
        pass


def _font_sig(f, sample: bool) -> str:
    import hashlib
    import json
    from .files import _pick_font_file
    meta = f.meta if isinstance(f.meta, dict) else {}
    try:
        fp, _ = _pick_font_file(f.id, 0)
        size = fp.stat().st_size if fp else 0
    except Exception:
        size = 0
    body = {
        "n": f.name, "m": f.maker, "w": f.weights, "en": bool(f.is_english), "url": f.url,
        "t": sorted(t.name for t in (f.tags or [])),
        "meta": {k: meta.get(k) for k in _SIG_META},
        "s": bool(sample), "size": size,
    }
    return hashlib.sha1(json.dumps(body, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:12]


def _content_date(seen: dict, f, sample: bool):
    """(lastmod, 기록을 바꿨는지). 지문이 처음이면 등록일, 바뀌었으면 오늘."""
    sig = _font_sig(f, sample)
    row = seen.get(str(f.id))
    if row and row[0] == sig:
        return datetime.fromisoformat(row[1]).replace(tzinfo=KST), False
    d = datetime.now(KST) if row else (_as_kst(f.created_at) or datetime.now(KST))
    d = datetime(d.year, d.month, d.day, tzinfo=KST)
    seen[str(f.id)] = [sig, d.strftime("%Y-%m-%d")]
    return d, True


@router.get("/sitemap.xml", include_in_schema=False)
def sitemap(db: Session = Depends(get_db)):
    pages = [
        {"loc": f"{SITE_URL}/", "priority": "1.0", "changefreq": "weekly"},
        # 전체 무료폰트 보기 — 2026-09-22 홈에서 분리된 갤러리. 폰트 링크가 전부
        # 여기 실리므로 홈 다음으로 중요하다.
        {"loc": f"{SITE_URL}/fonts", "priority": "0.9", "changefreq": "weekly"},
        # 인기 무료폰트 TOP 100 (2026-10-05) — 하루에 한 번 순위가 바뀐다. lastmod 는 아래에서 순위 기준일로.
        {"loc": f"{SITE_URL}/popular", "priority": "0.9", "changefreq": "daily"},
        # /find-font 는 아래에서 답변 글이 얼마나 쌓였는지 보고 넣는다 —
        # 읽을 글이 없는 게시판을 검색엔진에 먼저 알릴 이유가 없다.
        # /#notice 는 뺐다. 조각(#)은 구글이 무시하므로 "/" 와 같은 URL 로 취급되고,
        # 사이트맵에 중복 URL 을 올리면 색인 판단만 헷갈리게 만든다.
        {"loc": f"{SITE_URL}/magazine", "priority": "0.8", "changefreq": "weekly"},
        {"loc": f"{SITE_URL}/about", "priority": "0.5", "changefreq": "monthly"},
        {"loc": f"{SITE_URL}/faq.html", "priority": "0.5", "changefreq": "monthly"},
        # GIF 생성기는 페이지 2개뿐이다. 템플릿별 URL을 만들지 않은 이유는
        # gif.py 주석 참고 — 페이로드만 다른 페이지 48개는 중복 색인 판정을 부른다.
        # 템플릿 목록이 위다 — 헤더 메뉴도 여기로 보내는 대표 페이지이고,
        # 빈 편집기보다 '무엇을 만들 수 있는지'가 검색 결과에 더 맞는다.
        {"loc": f"{SITE_URL}/gif/templates", "priority": "0.8", "changefreq": "weekly"},
        {"loc": f"{SITE_URL}/gif", "priority": "0.7", "changefreq": "weekly"},
        # 폰트 조합 찾기 — 헤더 메뉴에 있는 대표 도구인데 사이트맵에 빠져 있었다(2026-12-24).
        {"loc": f"{SITE_URL}/font-pair", "priority": "0.8", "changefreq": "weekly"},
        # 폰트 변환(2026-10-06) — 변환은 브라우저에서 하고 페이지 자체는 거의 안 바뀐다.
        {"loc": f"{SITE_URL}/font-convert", "priority": "0.8", "changefreq": "monthly"},
        # 추천 폰트 자판기(2026-10-16) — 뽑기는 브라우저에서, 후보는 가끔 다시 만든다.
        {"loc": f"{SITE_URL}/font-vending", "priority": "0.8", "changefreq": "weekly"},
        {"loc": f"{SITE_URL}/text-design", "priority": "0.8", "changefreq": "weekly"},   # 텍스트 디자인 (2026-10-21)
        {"loc": f"{SITE_URL}/fontpicksans", "priority": "0.8", "changefreq": "monthly"},   # 폰트픽산스 전용 페이지 (2026-12-05)
        {"loc": f"{SITE_URL}/policy.html", "priority": "0.3", "changefreq": "yearly"},
        # 개인정보처리방침은 광고 심사에서 실제로 확인하는 문서다. 푸터에만
        # 걸려 있고 사이트맵에는 빠져 있었다.
        {"loc": f"{SITE_URL}/privacy.html", "priority": "0.3", "changefreq": "yearly"},
    ]

    # 폰트 찾기 게시판 — design.py 와 같은 기준으로 판단한다. 두 곳이 어긋나면
    # 사이트맵은 올리라 하고 페이지는 noindex 인 모순이 생긴다.
    try:
        from ..models import SubmissionAnswer
        from .design import FIND_FONT_INDEX_MIN
        if db.query(SubmissionAnswer).count() >= FIND_FONT_INDEX_MIN:
            pages.append({"loc": f"{SITE_URL}/find-font",
                          "priority": "0.7", "changefreq": "weekly"})
    except Exception:
        pass
    # 매거진 글(/magazine/{slug})은 2026-09-29 에 지웠다 — 이제 티스토리 글을 건다.

    font_dates, hub_dates = [], []   # 아래 블록 하나가 실패해도 다음 블록이 이름 오류로 죽지 않게

    # 폰트별 상세페이지 (핵심 SEO 자산)
    # 2026-07: /design/{id}는 /font/{id}의 canonical 페이지이므로 sitemap에서 제외.
    # canonical이 아닌 URL을 sitemap에 올리면 구글에게 엇갈린 신호를 줘서
    # 중복 색인 판단을 더 헷갈리게 만든다 (/font/ 색인 누락의 원인 중 하나였음).
    try:
        from .sample_image import has_sample, sample_version
        from .files import file_version_of

        fonts = db.query(Font).all()
        seen = _load_seen()
        font_dates, changed = [], False
        for f in fonts:
            fid, fname = f.id, f.name
            mod, ch = _content_date(seen, f, has_sample(fid))
            changed |= ch
            font_dates.append(mod)
            page = {
                "loc": f"{SITE_URL}/font/{fid}",
                "priority": "0.9",
                "changefreq": "monthly",
                "lastmod": mod,
            }
            if has_sample(fid):
                page["image"] = {
                    "loc": f"{SITE_URL}/api/fonts/{fid}/sample-image?v={sample_version(fid)}",
                    "title": f"무료폰트 {fname} 활용 예시",
                }
            pages.append(page)
    except Exception:
        # DB 접근 실패해도 sitemap은 정적 페이지만이라도 반환
        pass
    else:
        if changed:
            _save_seen(seen)

    # (주)와이즈폰트 자사 폰트 배포 페이지 (/wisefont/{slug})는 sitemap에서 뺐다.
    #
    # 이 14개 URL은 canonical이 /font/{id}를 가리킨다 — 상세페이지와 내용이
    # 겹쳐서 대표 URL을 그쪽으로 몰아준 것이다. 그런데 sitemap에는 그대로
    # 올라가 있었다. 사이트맵은 "이걸 색인해라", canonical은 "아니다, 저걸
    # 봐라"라고 서로 다른 말을 하는 꼴이라 구글에게 엇갈린 신호가 된다.
    # 바로 위 /design/{id}를 뺀 것과 같은 이유다.
    #
    # 페이지 자체는 그대로 살아 있고 링크로도 들어갈 수 있다. 다만 검색엔진에
    # 우리가 먼저 알리는 목록에서 빠질 뿐이다.

    # 용도 허브 (/use/{slug}) — 검색 진입을 노리는 핵심 랜딩 페이지
    # 허브 목록은 DB에서 읽는다. 여기에 slug를 다시 적어두면 어드민에서
    # 허브를 켜고 끌 때 sitemap이 어긋난다.
    try:
        from ..models import UseCase
        hub_dates = []
        for uslug, uupd in (db.query(UseCase.slug, UseCase.updated_at)
                            .filter(UseCase.is_active.is_(True)).all()):
            mod = _latest(LASTMOD_FLOOR, uupd)
            hub_dates.append(mod)
            pages.append({
                "loc": f"{SITE_URL}/use/{uslug}",
                "priority": "0.9",
                "changefreq": "weekly",
                "lastmod": mod,
            })
        # 홈 본문은 허브 추천이고, 전체 폰트 보기는 폰트 전부의 목록이다.
        for p in pages:
            if p["loc"] == f"{SITE_URL}/" and hub_dates:
                p["lastmod"] = max(hub_dates)
            elif p["loc"] == f"{SITE_URL}/fonts" and font_dates:
                p["lastmod"] = max(font_dates)
    except Exception:
        pass

    # 인기 TOP 100 — 순위 기준일(어제까지 7일, app/font_views.py top100). 실제로 매일 바뀐다.
    try:
        from ..font_views import top100
        end = top100(db)["end"]
        for p in pages:
            if p["loc"] == f"{SITE_URL}/popular":
                p["lastmod"] = datetime(end.year, end.month, end.day, tzinfo=KST)
    except Exception:
        pass

    # 매거진 — 걸어 둔 티스토리 글 중 가장 늦게 넣거나 고친 날
    try:
        from ..models import MagazineLink
        from sqlalchemy import func as _f
        mz = db.query(_f.max(MagazineLink.updated_at), _f.max(MagazineLink.created_at)).one()
        mz_mod = _latest(*mz)
        if mz_mod:
            for p in pages:
                if p["loc"] == f"{SITE_URL}/magazine":
                    p["lastmod"] = mz_mod
    except Exception:
        pass

    def _one(p):
        out = f"  <url>\n    <loc>{p['loc']}</loc>\n"
        if p.get("lastmod"):
            out += f"    <lastmod>{p['lastmod'].strftime('%Y-%m-%d')}</lastmod>\n"
        out += (
            f"    <changefreq>{p['changefreq']}</changefreq>\n"
            f"    <priority>{p['priority']}</priority>\n"
        )
        # 활용 예시 이미지가 있으면 이미지 사이트맵으로도 알린다. 페이지 안에
        # <img>로 들어 있어도, 여기 적어 두면 이미지 검색이 훨씬 빨리 집는다.
        img = p.get("image")
        if img:
            out += (
                "    <image:image>\n"
                f"      <image:loc>{_x(img['loc'])}</image:loc>\n"
                f"      <image:title>{_x(img['title'])}</image:title>\n"
                "    </image:image>\n"
            )
        return out + "  </url>"

    items = "\n".join(_one(p) for p in pages)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"\n'
        '        xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">\n'
        f"{items}\n</urlset>\n"
    )
    return Response(content=xml, media_type="application/xml",
                    headers={"Cache-Control": "public, max-age=3600"})


# 지금 광고에 쓰는 게시자 ID. 비어 있으면 ads.txt 를 아예 내보내지 않는다.
#
# 왜 '막을 것'이 아니라 '내보낼 것'을 적나 (2026-09)
# ------------------------------------------------
# 예전에는 해지한 ID 하나만 막았다. 그런데 막던 ID(pub-3337261318293302)와 서버에
# 남아 있던 파일의 ID(pub-4036975940442022)가 서로 달라서, 광고를 하나도 안 하는
# 사이트가 계속 게시자 ID 를 광고하고 있었다 — 실제로 200 으로 나갔다.
# ID 가 여럿 섞이면 막을 것을 세는 방식은 반드시 하나를 빠뜨린다.
#
# 그래서 뒤집었다. 여기 적힌 ID 가 든 파일만 내보낸다.
ACTIVE_ADS_PUBLISHER = ""   # 예: "pub-6258337579944977"
ADS_TXT_PATH = Path(__file__).resolve().parent.parent.parent / "static" / "ads.txt"


@router.get("/ads.txt", include_in_schema=False)
def ads_txt():
    """지금 쓰는 게시자 ID 가 든 ads.txt 만 내보낸다.

    저장소에서 static/ads.txt 를 지워도 운영에서는 계속 나간다 — 배포가 파일을
    덮어쓰기만 하고 '없어진 파일'은 지우지 않기 때문이다. 카페24 쪽에 파일을
    지우는 수단이 없어서 이 라우트가 유일한 차단 수단이다. catch-all 정적
    서빙보다 먼저 잡힌다.

    광고를 다시 붙일 때
    ------------------
    ① 새 계정의 ads.txt 를 static/ads.txt 로 넣고
    ② 위 ACTIVE_ADS_PUBLISHER 에 그 게시자 ID 를 적어
    한 번에 배포한다. 애드센스는 파일이 없으면 '파일 없음'으로 보고 수익을
    제한하므로, 광고를 켜는 날 둘을 같이 해야 한다.

    **단, 하위 도메인(freefontpick.tdtd.io)에 있는 동안은 할 일이 없다.**
    2026-09-17 광고를 다시 붙였지만 이 라우트는 404 그대로 둔다. 구글은 루트
    도메인의 ads.txt(tdtd.io/ads.txt, 타닥타닥 서버)로 하위 도메인까지 판단하고,
    거기에 우리 게시자(pub-4036975940442022)가 이미 있다. 하위 도메인의 파일은
    루트가 subdomain= 으로 가리킬 때만 읽힌다. 위 ①② 는 독립 도메인으로 옮길 때의
    이야기다. 게시자 ID 는 app/header.py 의 ADSENSE_CLIENT 와 같아야 한다.
    """
    if not ACTIVE_ADS_PUBLISHER:
        raise HTTPException(status_code=404)
    try:
        body = ADS_TXT_PATH.read_text(encoding="utf-8")
    except OSError:
        raise HTTPException(status_code=404)
    if ACTIVE_ADS_PUBLISHER not in body:
        raise HTTPException(status_code=404)
    return Response(content=body, media_type="text/plain",
                    headers={"Cache-Control": "public, max-age=3600"})


@router.get("/robots.txt", include_in_schema=False)
def robots():
    # /api/ 는 막는다(2026-12-01 사용자님 — 서치콘솔 '발견됨, 색인 안 됨' 827). 10월 크롤링 통계에서 구글 요청의
    # 절반 가까이가 JSON 이었다. 페이지 본문은 서버가 그려 넣으므로(목록·허브·상세 boot) JSON 없이도 읽힌다.
    # 페이지가 그림으로 쓰는 공유 이미지·활용 예시만 연다 — 구글 규칙은 더 긴(구체적인) 줄이 이긴다.
    body = (
        "User-agent: *\nAllow: /\nDisallow: /admin.html\nDisallow: /admin/gif\n"
        "Disallow: /api/\n"
        "Allow: /api/fonts/*/og-image.png\n"
        "Allow: /api/fonts/*/sample-image\n"
        "Allow: /api/use-cases/*/og-image.png\n\n"
        f"Sitemap: {SITE_URL}/sitemap.xml\n"
    )
    return Response(content=body, media_type="text/plain",
                    headers={"Cache-Control": "public, max-age=3600"})


@router.get("/api/debug/upload-env", include_in_schema=False)
def debug_upload_env():
    info = {"python_version": sys.version, "cwd": str(Path.cwd())}
    try:
        from .files import FONTS_DIR, BUNDLED_FONTS_DIR
        info["fonts_dir"] = str(FONTS_DIR)
        info["fonts_dir_exists"] = FONTS_DIR.exists()
        info["bundled_fonts_dir"] = str(BUNDLED_FONTS_DIR)
        info["bundled_fonts_dir_exists"] = BUNDLED_FONTS_DIR.exists()
        if BUNDLED_FONTS_DIR.exists():
            files = list(BUNDLED_FONTS_DIR.iterdir())
            info["bundled_count"] = len(files)
        test = FONTS_DIR / ".write_test"
        try:
            FONTS_DIR.mkdir(parents=True, exist_ok=True)
            test.write_text("ok")
            test.unlink()
            info["fonts_dir_writable"] = True
        except Exception as e:
            info["fonts_dir_writable"] = False
            info["fonts_dir_write_error"] = str(e)
    except Exception as e:
        info["files_import_error"] = str(e)

    for mod_name in ["fontTools", "brotli", "multipart"]:
        try:
            __import__(mod_name)
            info[mod_name] = "ok"
        except Exception as e:
            info[f"{mod_name}_error"] = str(e)

    try:
        ud = Path("/app/user_data")
        if ud.exists():
            info["app_user_data_contents"] = [p.name for p in list(ud.iterdir())[:20]]
            fonts_in_ud = ud / "fonts"
            if fonts_in_ud.exists():
                files = list(fonts_in_ud.iterdir())
                info["user_data_fonts_count"] = len(files)
    except Exception as e:
        info["app_user_data_error"] = str(e)

    # 메모리 정보
    try:
        import resource
        usage = resource.getrusage(resource.RUSAGE_SELF)
        info["max_rss_kb"] = usage.ru_maxrss
    except Exception as e:
        info["mem_error"] = str(e)

    return JSONResponse(content=info)


@router.post("/api/debug/upload-echo", include_in_schema=False)
async def debug_upload_echo(request: Request):
    """파일을 받기만 하고 메모리에 로드 안 함. multipart 파싱이 가능한지만 확인.

    이게 통과하면 → uvicorn/multipart는 OK, 우리 변환 코드가 OOM 유발
    이게 실패하면 → uvicorn/nginx 단계에서 막힘
    """
    info = {"steps": []}
    try:
        # Content-Length만 확인 (본문은 안 읽음)
        cl = request.headers.get("content-length", "?")
        info["steps"].append(f"content-length header: {cl}")
        info["headers"] = dict(request.headers)
    except Exception as e:
        info["steps"].append(f"header read FAILED: {e}")
        info["traceback"] = traceback.format_exc()
        return JSONResponse(content=info, status_code=200)

    try:
        # 본문을 청크 단위로 읽기만 하고 버림 (메모리 소비 안 함)
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
        info["steps"].append(f"streamed bytes: {total}")
        info["bytes_received"] = total
        return JSONResponse(content=info, status_code=200)
    except Exception as e:
        info["steps"].append(f"stream FAILED: {type(e).__name__}: {e}")
        info["traceback"] = traceback.format_exc()
        return JSONResponse(content=info, status_code=200)
