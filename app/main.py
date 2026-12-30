"""FreeFontPick 백엔드 — FastAPI 앱 진입점

- API: /api/* 에 등록
- 정적 파일: /static/ 아래 + 루트(/) 도 정적 서빙
- 세션 미들웨어: itsdangerous SessionMiddleware
"""
import hashlib
import json
import mimetypes
import os
import re
import secrets
from pathlib import Path
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse,
                               RedirectResponse, Response)
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from .blocked_nets import BlockNetsMiddleware
from .compress import SelectiveGZipMiddleware
from . import content_cache
from .database import SessionLocal as _SessionLocal
from .header import inject_header, not_found_page
from . import renew
from .seed import init_db
from .site import SITE_URL
from .routers import auth, fonts, tags, notices, files as files_router, likes, seo, submissions, design, pairings, og_image, piece_image, preview_phrases, wisefont, use_cases, use_cases_admin, use_case_route, magazine, magazine_links, sample_image, db_migrate, gif_templates, gif, font_pair, stats, find, track, popular, convert, vending, text_design, banners, fontpicksans, handfonts

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """앱 시작 시 DB 초기화 + 시드 데이터 로드.

    실패해도 앱은 계속 살아있도록 try/except로 감싼다.
    그래야 헬스체크가 통과되고 로그로 원인을 확인할 수 있다.
    """
    try:
        init_db()
        print("[startup] init_db OK")
    except Exception as e:
        import traceback
        print(f"[startup] init_db 실패 (앱은 계속 실행됨): {e}")
        traceback.print_exc()

    # 갤러리 서브셋을 걷어냈다(2026-08). 예전 배포가 user_data에 만들어 둔
    # 파일이 남아 있으므로 한 번 치운다. 다음 배포 때 이 블록은 지운다.
    try:
        import shutil
        from pathlib import Path
        old = Path(os.getenv("SUBSETS_DIR", "/app/user_data/subsets"))
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)
            print("[startup] 남아 있던 서브셋 파일을 치웠습니다", flush=True)
    except Exception:
        pass

    # 공유 이미지 중 9/27~10/7 에 글자가 깨진 채 만든 것을 한 번 지운다(app/routers/og_image.py).
    try:
        from .routers.og_image import sweep_broken_cards
        n = sweep_broken_cards()
        if n:
            print(f"[startup] 깨진 공유 이미지 {n}장 지움 — 요청 때 다시 만든다", flush=True)
    except Exception:
        pass

    # 조회수 집계의 오래된 칸을 지운다.
    try:
        from .database import SessionLocal
        from .font_views import prune
        db = SessionLocal()
        try:
            n = prune(db)
        finally:
            db.close()
        if n:
            print(f"[startup] 오래된 조회 기록 {n}행 정리", flush=True)
    except Exception:
        pass

    # 폰트 목록을 미리 굽는다 — 배포 직후 첫 방문자가 굽는 몇 초를 기다리지 않게(2026-10-29). 기동은 막지 않는다.
    try:
        import threading
        threading.Thread(target=fonts.warm_list, daemon=True).start()
        # '이 폰트로 디자인하기' 모달(/text-design?embed)이 쓰는 폰트 자료도 미리 굽는다(11/24)
        from . import text_design_data
        threading.Thread(target=text_design_data.warm, daemon=True).start()
    except Exception:
        pass

    yield


app = FastAPI(
    title="FreeFontPick API",
    version="1.0.0",
    lifespan=lifespan,
)

# 세션 비밀키 — 운영 환경에선 SESSION_SECRET 환경변수로 주입 권장
SESSION_SECRET = os.getenv("SESSION_SECRET") or secrets.token_urlsafe(32)
app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    session_cookie="ffp_session",
    https_only=False,   # 카페24가 SSL 종료 후 HTTP로 전달 가능
    same_site="lax",
    max_age=60 * 60 * 24 * 7,  # 7일
)

# CORS — 같은 도메인에서 서빙되므로 보수적으로 설정
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 도메인 확정되면 좁히기
    # ⚠ allow_credentials=True 로 두면 안 된다.
    #   CORS 규격상 Access-Control-Allow-Credentials: true 를 보내는 응답의
    #   Access-Control-Allow-Origin 은 * 가 될 수 없다. 둘을 같이 보내면
    #   브라우저가 응답을 통째로 버린다 — curl 로는 200 에 정상 파일이 오는데
    #   브라우저에서만 "A network error occurred" 로 끊긴다.
    #
    #   실제로 홍보물 HTML(file://, Origin: null)에서 웹폰트가 10종 중 8종
    #   안 잡히는 원인이었다. 웹폰트는 언제나 CORS 검사를 거치기 때문이다.
    #
    #   끄더라도 어드민은 영향이 없다 — 같은 출처에서 부르므로 CORS 자체를
    #   타지 않는다. 쿠키가 필요한 교차 출처 호출이 생기면 그때는 * 대신
    #   허용할 도메인을 나열하고 다시 켜야 한다.
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ─── API 응답 캐시 방지 ─────────────────────────────────────
# 커스텀 도메인(freefontpick.co.kr) 앞단에서 /api/* GET 응답이 캐시되어,
# 어드민에서 데이터를 고쳐도 사용자에게 옛 데이터가 나가는 문제가 있었다.
# (2026-08 태그 axis 마이그레이션 때 원본 서버와 도메인 응답이 달랐던 건이 발단)
#
# 단, /api 아래에는 캐시가 이득인 바이너리 응답이 섞여 있으므로 제외한다:
#   - /api/fonts/{id}/og-image.png : OG 이미지 (디스크 캐시 파일)
#   - /api/fonts/{id}/file         : woff2 폰트 파일 (매 페이지뷰마다 재다운로드되면 치명적)
#   - /api/fonts/{id}/sample-image : 상세페이지 샘플 이미지
#   - /api/fonts/{id}/webfont.css  : 외부용 웹폰트 CSS. 홍보물·프레스킷이 매번
#     새로 받을 이유가 없고, 라우터가 직접 max-age=300을 지정한다.
_CACHE_EXEMPT_SUFFIXES = ("/og-image.png", "/file", "/sample-image", "/webfont.css")
# 판이 주소에 박힌 폰트 파일(/api/fonts/58/file/300.v1788317704.p.woff2)은 files.py 가
# 1년 immutable 로 내린다. 그런데 이 미들웨어가 /api/ 라는 이유로 no-store 로
# 덮어써서, 방문할 때마다 폰트 수백 개를 다시 받고 있었다(2026-09-22 실측 —
# 홈 48개·전체 폰트 296개 파일이 매번 새로 내려갔다). 경로에 /file/ 이 있으면 손대지 않는다.
_CACHE_EXEMPT_PARTS = ("/file/", "/webfont/", "/piece/")

# 누구에게나 같은 읽기 전용 목록은 5분 동안 다시 받지 않게 한다(2026-10-23).
# 서치콘솔 크롤링 통계에서 JSON 이 47%(HTML 37%)였고 그 대부분이 이 목록들이었다 — 구글봇과 방문자가
# 페이지마다 같은 116KB 목록을 새로 받아 갔다. 서버 쪽은 이미 content_cache 로 굽는다.
# 관리자 화면은 api-client.js 의 FFP_API_NO_CACHE 로 늘 새로 받는다(고친 직후 옛 목록이 보이지 않게).
_SHORT_CACHE_PATHS = frozenset({"/api/fonts", "/api/fonts/popular", "/api/fonts/popular-order", "/api/font-pair/shapes"})
_SHORT_CACHE = "public, max-age=300"

# 읽기 캐시(app/content_cache.py) — 내용 표에 커밋이 나면 캐시가 낡는다.
content_cache.install(_SessionLocal)


# ══════════════════════════════════════════════════════════════
# 정적 JS/CSS 캐시 무효화
#
# 카페24 앞단이 /static/* 에 Cache-Control: max-age=315360000(10년)을
# 붙인다. 앱이 설정하는 값이 아니라 우리가 끌 수 없다. 그래서 배포로
# api-client.js를 고쳐도 방문자 브라우저는 10년 전 파일을 계속 쓴다.
# 실제로 어드민의 '용도 · 폰트 관리'가 이것 때문에 빈 화면이었다 —
# HTML은 새 파일인데 거기서 부르는 GifUseCaseStore가 옛 JS에는 없었다.
#
# 프록시 설정을 못 바꾸니 URL을 바꾼다. HTML을 내보낼 때
# /static/api-client.js → /s/1a2b3c4d/static/api-client.js 로 고쳐 쓰면
# 파일이 바뀔 때마다 주소가 달라져 캐시가 비켜간다. 주소가 그대로인
# 동안에는 10년 캐시가 그대로 살아 있어 속도 손해도 없다.
#
# ⚠ 2026-09-02: 판을 쿼리(?v=)가 아니라 **경로**에 둔다
#   앞단 CDN 이 쿼리스트링을 무시하고 경로로만 캐싱한다. 그래서
#   /static/ffp-fontface.js?v=<새판> 을 불러도 CDN 에 남아 있던 옛 파일이
#   그 주소로 나갔다. 거기에 앞단이 10년 캐시를 붙이는 바람에, 방문자
#   브라우저가 **새 주소에 옛 코드를 10년 고정으로** 저장해 버렸다.
#   스탬프가 다시 바뀌기 전까지 영영 풀리지 않는 상태였다.
#
#   실측(2026-09-02): 배포 84분 뒤에도 CDN 이 옛 md5(02c306f3)를 HIT 로
#   내보냈고, 그 사이 방문한 브라우저는 transferSize 0 으로 옛 코드를 계속
#   썼다. 상세페이지에서 굵기가 전부 같아 보이던 원인이 이것이었다.
#
#   판이 경로에 있으면 판마다 주소가 진짜로 달라진다. CDN 이 쿼리를
#   무시하든 말든 상관이 없다 — 폰트 파일(/file/300.v….woff2)에서
#   같은 이유로 쓴 방법과 같다.
# ══════════════════════════════════════════════════════════════
# /static/x.js 와 /header.css(루트로도 서빙된다) 둘 다 잡는다.
# 홈·소개·FAQ·폰트 상세는 header.css를 루트 경로로 부르고 있어서
# /static/ 만 보면 정작 손봐야 할 페이지들이 통째로 빠진다.
_ASSET_REF = re.compile(r'(src|href)="(/(?:static/)?[\w./-]+\.(?:js|css))"')
_asset_versions: dict = {}


def _asset_version(url_path: str) -> str:
    """파일 '내용'이 바뀔 때만 바뀌는 짧은 문자열.

    수정시각이 아니라 내용으로 해시하는 이유: git으로 배포하면 파일을 새로
    받으면서 수정시각이 전부 바뀐다. 시각으로 잡으면 고치지도 않은 파일까지
    배포할 때마다 다시 내려받게 된다.

    한 번 계산하면 프로세스가 살아있는 동안 재사용한다 —
    정적 파일은 재배포(=새 컨테이너)로만 바뀐다. 실제로 참조된 파일만
    읽으므로 시작이 느려지지도 않는다.
    """
    if url_path in _asset_versions:
        return _asset_versions[url_path]
    rel = url_path[len("/static/"):] if url_path.startswith("/static/") else url_path[1:]
    try:
        v = hashlib.md5((STATIC_DIR / rel).read_bytes()).hexdigest()[:8]
    except OSError:
        v = ""           # 실제 파일이 아니면 주소를 건드리지 않는다 (라우트일 수 있다)
    _asset_versions[url_path] = v
    return v


def _stamp_assets(html: str) -> str:
    def rep(m):
        v = _asset_version(m.group(2))
        return f'{m.group(1)}="/s/{v}{m.group(2)}"' if v else m.group(0)
    return _ASSET_REF.sub(rep, html)


# ── 정규 주소로 모으기 (http→https, www 제거) ────────────────────
# 같은 사이트가 http/https × www 유무로 네 주소에서 열리면 검색엔진이
# 중복으로 본다. canonical 태그로 한 번 정리해 두었지만, 리다이렉트로
# 실제 응답을 하나로 모으는 편이 낫다.
#
# 주의: TLS 는 앞단에서 끊기므로 앱이 보는 request.url.scheme 은 늘 http 다.
# 그걸로 판단하면 https 로 들어온 요청까지 https 로 다시 보내 무한 루프가
# 된다. 방문자가 무슨 프로토콜을 썼는지는 _visitor_scheme 으로만 판단한다.
CANONICAL_HOST = (urlsplit(SITE_URL).hostname or "").lower()

# 옛 도메인 → 새 도메인 301. 쉼표로 여러 개 적는다.
#
#     LEGACY_HOSTS=freefontpick.co.kr,www.freefontpick.co.kr
#
# (지금 운영값이 바로 이것이다 — 정본은 SITE_URL=https://freefontpick.tdtd.io)
#
# 도메인을 옮길 때 **경로를 그대로 물고 가는 것**이 핵심이다. 등록기관의
# 도메인 포워딩 기능은 대개 모든 요청을 루트로 보내 버려서, 색인된
# /font/{id} 239개가 전부 첫 화면으로 뭉개진다. 그래서 포워딩에 맡기지
# 않고 앱이 직접 301 한다. 옛 스페이스를 최소 6개월 살려 두어야 한다.
#
# 기본값은 비어 있다 — 이사 전에는 켜지 않는다. 그리고 지금 쓰는 도메인이
# 실수로 들어와도 자기 자신으로 무한 리다이렉트하지 않도록 아래에서 뺀다.
LEGACY_HOSTS = {
    h.strip().lower()
    for h in (os.getenv("LEGACY_HOSTS") or "").split(",")
    if h.strip()
} - {CANONICAL_HOST, "www." + CANONICAL_HOST}


# 네이버 클라우드 CDN 이 앞에 서 있는 호스트.
#
# CDN 은 원본(카페24)에 요청을 넘길 때 Host 를 카페24 주소로 갈아 끼운다.
# 그래야 카페24 앞단이 이 프로젝트로 보내 주기 때문이다. 그래서 앱이 보는
# Host 만으로는 **tdtd.io 로 온 방문자**와 **카페24 주소로 직접 온 요청**을
# 구별할 수 없다 — 둘 다 freefontpick-freefontpick.mycafe24.ai 로 보인다.
#
# 대신 CDN 을 거친 요청에만 x-ncp-cdn-origin 이 붙는다(값은 CDN 서비스
# 번호). 직접 접속에는 없다 — 둘 다 실측으로 확인했다. 이 CDN 은 이 호스트
# 하나만 받으므로, 헤더가 있으면 방문자가 친 주소는 이 호스트다.
#
# 이게 없으면 tdtd.io 를 옛 주소로 돌렸을 때(LEGACY_HOSTS) 301 이 안 나간다.
# 앱 눈에는 tdtd.io 가 아예 들어오지 않기 때문이다.
CDN_FRONT_HOST = "freefontpick.tdtd.io"


def _visitor_host(request: Request) -> str:
    """방문자가 주소창에 친 호스트. 포트는 뗀다."""
    if request.headers.get("x-ncp-cdn-origin"):
        return CDN_FRONT_HOST
    return (request.headers.get("host") or "").split(":")[0].lower()


def _visitor_scheme(request: Request) -> str:
    """방문자↔앞단 구간의 프로토콜. 알 수 없으면 빈 문자열.

    앞단이 두 겹이라 헤더 하나로는 알 수 없다.

        방문자 ──https──> Cloudflare ──http──> 카페24 엣지 ──> 이 앱

    카페24 엣지는 **자기가 받은** 프로토콜로 X-Forwarded-Proto 를
    덮어쓴다(실측 확인). Cloudflare 를 Flexible 로 두면 그 구간이 http 라
    엣지는 늘 `http` 를 적어 준다. 그걸 믿고 방문자를 https 로 돌려보내면
    그 요청이 또 http 로 원본에 닿아 **무한 리다이렉트**가 된다.

    그래서 Cloudflare 가 붙이는 CF-Visitor 를 먼저 본다. 이건 방문자↔
    Cloudflare 구간의 프로토콜이라 우리가 알고 싶은 바로 그 값이고,
    Cloudflare 는 클라이언트가 보낸 CF-* 헤더를 버리고 자기 값으로 새로
    쓴다. Cloudflare 를 거치지 않는 직접 접속에는 이 헤더가 없으므로
    그때는 예전처럼 X-Forwarded-Proto 로 떨어진다.

    둘 다 없으면 빈 문자열을 돌려준다 — 판단할 근거가 없을 때는
    건드리지 않는 쪽이 안전하다.
    """
    cf = request.headers.get("cf-visitor") or ""
    if cf:
        # 형식은 {"scheme":"https"}. 남이 보낸 값일 수도 있으니 깨져 있어도
        # 그냥 다음 헤더로 넘어간다.
        try:
            scheme = (json.loads(cf).get("scheme") or "").strip().lower()
        except Exception:
            scheme = ""
        if scheme in ("http", "https"):
            return scheme
    return (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()


# 옛 도메인에서 넘겨받은 뒤 잠깐 남겨 두는 표시. 아래 _legacy_redirect 참고.
_HOP_COOKIE = "ffp_hop"


def _legacy_redirect(request: Request):
    """옛 도메인 → SITE_URL. 주소 방향을 뒤집었을 때 생기는 고리를 끊는다.

    무엇이 문제인가
    --------------
    주소를 두 번 뒤집었다 — 9/2 co.kr → tdtd.io, 9/11 tdtd.io → co.kr,
    9/16 다시 co.kr → tdtd.io. 그 사이 tdtd.io 는 co.kr 로 301 을 보냈고,
    그 301 에는 캐시 헤더가 없었다. 크롬은 그런 301 을 사실상 무기한
    기억한다(9/16 실측 — 서버가 200 으로 바뀐 뒤에도 tdtd.io/font/141 이
    서버에 묻지 않고 co.kr 로 갔다. ?x=1 을 붙이면 멀쩡히 열렸다).

    그 기억을 가진 브라우저에 이제 co.kr 이 tdtd.io 로 301 을 보내면

        tdtd.io/X ─(기억)→ co.kr/X ─(301)→ tdtd.io/X ─(기억)→ co.kr/X …

    를 돌다가 ERR_TOO_MANY_REDIRECTS 로 끝난다. 방문자가 캐시를 지우기
    전까지는 사이트가 안 열리는 것과 같다.

    어떻게 끊나
    ----------
    1) 처음 오면 평소대로 301 을 주고 30초짜리 쿠키를 심는다.
    2) 쿠키를 들고 또 오면 기억된 301 을 따라 되돌아온 것이다. 기억에 없는
       주소(_r=1 을 덧붙인 주소)로 302 를 보내 고리를 끊고 쿠키를 지운다.
    3) 둘 다 no-store 다. 이 응답까지 기억되면 두 번째 방문이 서버에 오지
       않아 2) 가 영영 돌지 않는다.

    크롤러는 쿠키를 들고 다니지 않으므로 늘 깨끗한 301 만 본다 — 구글
    주소 변경 도구도 그대로 쓸 수 있다. canonical 은 쿼리를 무시하고 만들어
    지므로 _r=1 이 색인에 섞이지 않는다.

    _r=1 을 도착한 뒤 주소창에서 지우지 않는다. 지우면 새로고침이 다시
    기억된 주소로 가서 고리에 빠진다.
    """
    target = SITE_URL + request.url.path
    query = request.url.query

    if request.cookies.get(_HOP_COOKIE):
        query = (query + "&" if query else "") + "_r=1"
        response = RedirectResponse(target + "?" + query, status_code=302)
        response.delete_cookie(_HOP_COOKIE, path="/")
    else:
        if query:
            target += "?" + query
        response = RedirectResponse(target, status_code=301)
        response.set_cookie(_HOP_COOKIE, "1", max_age=30, path="/",
                            httponly=True, secure=True, samesite="lax")

    response.headers["Cache-Control"] = "no-store"
    return response


@app.middleware("http")
async def canonical_redirect(request: Request, call_next):
    proto = _visitor_scheme(request)
    host = _visitor_host(request)

    def _to(base: str):
        target = base + request.url.path
        if request.url.query:
            target += "?" + request.url.query
        # 301: 검색엔진이 색인을 옮기도록.
        return RedirectResponse(target, status_code=301)

    # 옛 도메인으로 들어온 요청 — 경로째로 새 도메인에 넘긴다.
    # 프로토콜은 따지지 않는다. 어차피 목적지가 https 라서 한 번에 끝난다.
    if host in LEGACY_HOSTS:
        return _legacy_redirect(request)

    # 운영 도메인이 아닐 때(로컬, 카페24 컨테이너 주소, 헬스체크)는 그대로 둔다.
    if host not in (CANONICAL_HOST, "www." + CANONICAL_HOST):
        return await call_next(request)

    need_https = proto == "http"          # 헤더가 없으면 False — 손대지 않는다
    need_apex = host.startswith("www.")
    if need_https or need_apex:
        return _to("https://" + CANONICAL_HOST)

    return await call_next(request)


@app.middleware("http")
async def stamp_static_assets(request: Request, call_next):
    response = await call_next(request)
    if not response.headers.get("content-type", "").startswith("text/html"):
        return response

    body = b""
    async for chunk in response.body_iterator:
        body += chunk
    try:
        # 리뉴얼 D 가 켜져 있으면 renew.css·js 를 먼저 끼운다 — 그래야 아래 판 찍기가 그 주소도 잡는다
        body = _stamp_assets(renew.inject(body.decode("utf-8"), request.url.path)).encode("utf-8")
    except UnicodeDecodeError:
        pass                                  # HTML이 아니면 손대지 않고 그대로 돌려준다

    out = Response(status_code=response.status_code)
    out.body = body
    # dict(response.headers)로 옮기면 같은 이름의 헤더가 하나로 뭉개진다.
    # Set-Cookie가 둘 이상일 때 로그인 세션이 조용히 사라지므로 raw로 옮긴다.
    out.raw_headers = [
        (k, v) for (k, v) in response.raw_headers if k.lower() != b"content-length"
    ] + [(b"content-length", str(len(body)).encode())]
    return out


@app.middleware("http")
async def no_store_for_api(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path in _SHORT_CACHE_PATHS and request.method == "GET" and response.status_code == 200:
        response.headers["Cache-Control"] = _SHORT_CACHE
    elif (path.startswith("/api/") and not path.endswith(_CACHE_EXEMPT_SUFFIXES)
            and not any(part in path for part in _CACHE_EXEMPT_PARTS)):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    elif (response.headers.get("content-type", "").startswith("text/html")
            and "cache-control" not in response.headers):
        # HTML 은 캐시하지 말라고 못 박는다.
        #
        # 여태 아무 헤더도 안 붙여 보냈다. 우리 서버만 있을 때는 문제가 없었는데,
        # 앞에 CDN 을 세우면 헤더가 없는 응답에 CDN 이 **자기 기본 TTL 을**
        # 적용한다. 상세페이지가 캐시되면 요청이 원본까지 오지 않아서 조회수·
        # 인기순위 집계가 조용히 멈추고, 폰트를 고쳐도 한동안 옛 화면이 나간다.
        #
        # 대가는 있다. 이 응답에는 ETag 가 없어서 되물어도 304 로 못 끝내고
        # 매번 전체를 다시 받는다. 헤더가 없던 동안은 브라우저가 알아서
        # 얼마간 캐시하고 있었으니, 재방문자 트래픽은 늘어난다.
        #
        # 그래도 이쪽이 맞다. 이 페이지들은 인기순위·급상승처럼 자주 바뀌는
        # 내용을 담고 있어서 원래 캐시하면 안 되는 것이었다.
        response.headers["Cache-Control"] = "no-cache"
    return response


# 응답 압축. 반드시 **마지막에** 등록한다 — Starlette 는 나중에 등록한
# 미들웨어를 바깥에 감싸므로, 여기 두어야 가장 바깥에서 최종 응답을 누른다.
#
# 안쪽에 두면 stamp_static_assets 가 압축된 바이트를 UTF-8 로 읽으려다
# 실패하고(UnicodeDecodeError 는 조용히 넘긴다) 자산 경로 스탬프가 꺼진다.
# 그러면 CSS·JS 가 /s/{hash}/ 없는 주소로 나가 CDN·브라우저가 옛 파일을 잡는다.
app.add_middleware(SelectiveGZipMiddleware)


class HeadAsGetMiddleware:
    """HEAD 요청을 GET 으로 처리하고 본문만 버린다 — 가장 바깥에 둔다(압축보다도 바깥).

    FastAPI 는 GET 경로에 HEAD 를 붙이지 않아 모든 페이지가 HEAD 에 405 를 줬다. 에그호스팅 감시가
    'HEAD /' 로 살아 있는지 묻다가 405 를 받아 대시보드에 앱이 '다운'으로 떴다(2026-09-23, 사이트는 정상).
    링크 검사기·일부 검색 로봇도 HEAD 를 쓴다. 머리글(Content-Length 포함)은 GET 과 똑같이 보내고
    본문은 보내지 않는다(HTTP 규약). 안쪽 앱은 GET 으로 보고 평소처럼 응답을 만든다.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") != "HEAD":
            await self.app(scope, receive, send)
            return
        scope = dict(scope, method="GET")      # 서버(uvicorn)가 쥔 원래 scope 는 그대로 HEAD — 본문을 안 보낸다

        async def send_no_body(message):
            if message["type"] == "http.response.body":
                message = {"type": "http.response.body", "body": b"", "more_body": message.get("more_body", False)}
            await send(message)

        await self.app(scope, receive, send_no_body)


app.add_middleware(HeadAsGetMiddleware)

# 봇 서버 대역(텐센트 클라우드) 차단 — HEAD 처리보다도 바깥, 맨 마지막에 등록한다(2026-12-30)
app.add_middleware(BlockNetsMiddleware)

# API 라우터 등록
app.include_router(auth.router)
app.include_router(fonts.router)
app.include_router(tags.router)
app.include_router(notices.router)
app.include_router(files_router.router)
app.include_router(likes.router)
app.include_router(seo.router)
app.include_router(submissions.router)
app.include_router(pairings.router)
app.include_router(font_pair.router)
app.include_router(preview_phrases.router)
app.include_router(use_cases.router)
app.include_router(use_cases_admin.router)
app.include_router(sample_image.router)
app.include_router(og_image.router)
app.include_router(og_image.hub_router)
# 홍보물용 글자 조각 PNG. og_image 와 같은 /api/fonts prefix 라 함께 둔다.
app.include_router(piece_image.router)
app.include_router(gif_templates.router)
# SQLite → MySQL 일회용 이관 도구 (관리자 전용). 이관이 끝나면 지워도 된다.
app.include_router(db_migrate.router)
# 어드민 통계. design.router(캐치올 성격의 페이지 라우트)보다 먼저 등록해야
# /api/admin/stats/* 가 정적 파일 서빙으로 새지 않는다.
app.include_router(stats.router)
app.include_router(track.router)   # 메인 4칸 메뉴 클릭 기록 (2026-10-04)
app.include_router(banners.router)   # 타닥타닥 배너 관리·그림(/media/banners) — 관리자 '배너 관리' 탭 (2026-11-10)
# wisefont / design / use 라우터는 catch-all(/{full_path:path})보다 반드시 먼저 등록해야
# /wisefont/{slug}, /design/{id}, /use/{slug}, /find-font 요청이 catch-all에 가로채이지 않는다.
app.include_router(wisefont.router)
app.include_router(fontpicksans.router)  # 폰트픽산스 전용 페이지 — /fontpicksans (2026-12-05)
app.include_router(handfonts.router)  # 손글씨 폰트 만들기 — /handwriting-font, 받은 폰트 저장 (2026-12-30)
app.include_router(use_case_route.router)
app.include_router(popular.router)   # 인기 무료폰트 TOP 100 — /popular (2026-10-05)
app.include_router(convert.router)   # 폰트 변환 — /font-convert, 변환은 브라우저에서 (2026-10-06)
app.include_router(vending.router)   # 추천 폰트 자판기 — /font-vending, 뽑기는 브라우저에서 (2026-10-16)
app.include_router(text_design.router)   # 텍스트 디자인 — /text-design, 그리기는 브라우저 캔버스에서 (2026-10-21)
# 매거진 — /about.html 301 이 여기 들어 있어 정적 catch-all 보다 먼저 등록해야 한다.
app.include_router(magazine.router)
app.include_router(magazine_links.router)   # 매거진에 거는 티스토리 글 (2026-09-29)
app.include_router(gif.router)
app.include_router(design.router)
app.include_router(find.router)      # 이미지로 폰트 찾기 — finder 서비스로 넘긴다(2026-09-22)


# 헬스체크 — DB 종류와 경로/호스트도 함께 노출 (운영 데이터 보존 진단용)
@app.get("/api/health")
def health(request: Request):
    """기본 헬스 + DB 연결 상태 + 폰트/태그 카운트 + DB 종류

    canonical_redirect 가 제대로 판단하는지 보려면 proxy 항목을 확인한다.
    visitor_scheme 이 실제로 쓰이는 값이다. 이게 빈 값이면 프로토콜을
    알려 주는 앞단이 없다는 뜻이고, 그때는 http→https 리다이렉트가
    (안전하게) 동작하지 않는다.

    Cloudflare 를 앞에 세운 뒤에는 cf_visitor 가 {"scheme":"https"} 로,
    visitor_scheme 이 https 로 찍혀야 한다. x_forwarded_proto 는 그때
    http 로 남는데(Cloudflare→카페24 구간이 http 라서) 정상이다.
    cf_connecting_ip 가 채워지면 Cloudflare 를 거쳐 들어온 요청이다."""
    info = {"status": "ok", "service": "freefontpick-api", "version": "1.0.0"}
    info["proxy"] = {
        "host": request.headers.get("host"),
        "visitor_scheme": _visitor_scheme(request),
        "cf_visitor": request.headers.get("cf-visitor"),
        "cf_connecting_ip": request.headers.get("cf-connecting-ip"),
        "x_forwarded_proto": request.headers.get("x-forwarded-proto"),
        "x_forwarded_host": request.headers.get("x-forwarded-host"),
        "x_forwarded_for": request.headers.get("x-forwarded-for"),
    }
    try:
        from .database import SessionLocal, DATABASE_URL
        from .models import Font, Tag, AdminUser

        # DB 종류 식별 (비밀번호는 가림)
        if DATABASE_URL.startswith("mysql"):
            info["db_type"] = "mysql"
            # mysql+pymysql://user:pass@host:port/db?...
            try:
                # 비밀번호 부분만 마스킹
                masked = DATABASE_URL
                if "://" in masked and "@" in masked:
                    prefix, rest = masked.split("://", 1)
                    if "@" in rest:
                        creds, host = rest.split("@", 1)
                        if ":" in creds:
                            user, _ = creds.split(":", 1)
                            masked = f"{prefix}://{user}:***@{host}"
                info["db_url"] = masked
            except Exception:
                info["db_url"] = "mysql (parse error)"
        elif DATABASE_URL.startswith("sqlite"):
            info["db_type"] = "sqlite"
            info["db_url"] = DATABASE_URL
        else:
            info["db_type"] = "other"

        db = SessionLocal()
        try:
            info["fonts"] = db.query(Font).count()
            info["tags"] = db.query(Tag).count()
            info["admins"] = db.query(AdminUser).count()
            info["db"] = "connected"
        finally:
            db.close()
    except Exception as e:
        info["db"] = "error"
        info["db_error"] = str(e)[:200]
    return info


# ─── 정적 파일 서빙 ─────────────────────────────────────
# 우선순위: API 경로(/api/*)가 먼저 매칭되고, 나머지는 정적 파일

# 슬림 도커 이미지에는 /etc/mime.types 가 없어서 파이썬이 .webp 를 모른다.
# 그래서 StaticFiles 가 앱 아이콘·매거진 사진(static/**/*.webp)을 text/plain 으로
# 내보냈다(2026-09-18 실측). 브라우저는 내용을 보고 그려 주지만, 이미지 검색과
# 공유 미리보기는 형식을 보고 거른다.
mimetypes.add_type("image/webp", ".webp")

# 자산 경로(/static/*, /s/{판}/*)로는 **페이지를 내주지 않는다.**
#
# static/ 에는 페이지 원본(index.html·font.html …)도 같이 들어 있다. 그걸
# 자산 경로로 그대로 주면 마커가 안 채워진 채 나간다 — canonical 이
# "{{FFP_ORIGIN}}/" 같은 깨진 값인데 robots 는 index, follow 라서, 정본과
# 같은 내용의 중복 주소가 색인될 수 있다(2026-09-27 운영 실측:
# /static/index.html·/s/아무거나/index.html 이 200). 페이지는 루트 주소로만
# 연다.
_PAGE_SUFFIXES = (".html", ".htm")


def _is_page_file(path: str) -> bool:
    return path.lower().rstrip("/").endswith(_PAGE_SUFFIXES)


class _AssetFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        if _is_page_file(path):
            raise StarletteHTTPException(status_code=404)
        return await super().get_response(path, scope)


# /static/* 명시적 경로 (이미지, JS, CSS 등 직접 참조)
if STATIC_DIR.exists():
    app.mount("/static", _AssetFiles(directory=str(STATIC_DIR)), name="static")


# 서버가 마커를 채워야 완성되는 템플릿. 직접 주소로 열면 {{FFP_TITLE}} 같은
# 마커가 그대로 보이는 깨진 페이지가 나가고, canonical 도 "{{FFP_CANONICAL}}"
# 이라 정식 주소로 모아 주지도 못한다. 색인 허용 상태라 그대로 두면 검색에
# 걸릴 수 있으므로 없는 주소로 취급한다.
#
# 라우트는 이 파일들을 디스크에서 직접 읽으므로(FONT_PAGE_PATH 등) 여기서
# 막아도 정상 페이지에는 영향이 없다.
SSR_ONLY_TEMPLATES = {
    "font.html", "use.html", "wisefont.html", "font-pair.html", "popular.html",
    "gif-templates.html", "magazine.html", "about.html",
    # 폰트 찾기는 /find-font 로만 연다 — 원본 파일을 그대로 주면 {{FFP_FIND_SSR}}
    # 마커와 헤더 자리가 빈 채로 보인다(2026-09-22 index.html 에서 떼어 냄).
    "find-font.html",
    # 폰트 변환은 /font-convert 로만 연다 — 원본 파일엔 머리글·바닥글 자리가 비어 있다(2026-10-06).
    "font-convert.html",
    # 추천 폰트 자판기는 /font-vending 으로만 연다 — 원본 파일엔 머리글·바닥글 자리가 비어 있다(2026-10-16).
    "font-vending.html",
    # 텍스트 디자인은 /text-design 으로만 연다 — 원본 파일엔 머리글·바닥글 자리가 비어 있다(2026-10-21).
    "text-design.html",
}


def _static_not_found(request: Request):
    """정적 경로에서 못 찾았을 때.

    브라우저에는 404 페이지를, 그 밖(API 클라이언트·크롤러의 자산 요청 등)
    에는 기존처럼 JSON 을 준다. 어느 쪽이든 상태 코드는 404 다."""
    if "text/html" in (request.headers.get("accept") or ""):
        return not_found_page()
    return JSONResponse({"detail": "Not Found"}, status_code=404)


@app.get("/s/{ver}/{full_path:path}")
async def serve_stamped_asset(ver: str, full_path: str, request: Request):
    """판이 경로에 박힌 정적 자산.  /s/9388fd96/static/ffp-fontface.js

    ver 은 읽기만 하고 쓰지 않는다. 하는 일은 **주소를 가르는 것**뿐이다.
    파일이 바뀌면 _stamp_assets 가 다른 판으로 주소를 만들고, 그러면
    CDN·브라우저 모두에게 처음 보는 주소가 되어 옛 사본을 비켜간다.
    위 '정적 JS/CSS 캐시 무효화' 주석 참고.

    판이 주소에 있으므로 1년 고정으로 내려도 안전하다. 파일이 바뀌면
    주소가 바뀌니 옛 사본이 남아 있어도 아무도 부르지 않는다.

    옛 주소(/static/x.js, /header.css)도 그대로 살려 둔다 — 이미 나간
    HTML 을 물고 있는 브라우저가 있고, 외부에서 걸어 둔 것도 있다.
    """
    if not full_path or _is_page_file(full_path):
        return _static_not_found(request)
    target = STATIC_DIR / (full_path[len("static/"):]
                           if full_path.startswith("static/") else full_path)
    try:
        target = target.resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())):
            return _static_not_found(request)
    except Exception:
        return _static_not_found(request)
    if not target.exists() or not target.is_file():
        return _static_not_found(request)
    return FileResponse(target, headers={
        "Cache-Control": "public, max-age=31536000, immutable",
    })


@app.get("/{full_path:path}")
async def serve_static(full_path: str, request: Request):
    """루트의 모든 경로 → static/ 폴더의 파일로 서빙

    - / → static/index.html
    - /admin.html → static/admin.html
    - /logo.png → static/logo.png
    """
    # 빈 경로는 index
    if not full_path or full_path == "/":
        target = STATIC_DIR / "index.html"
    else:
        if full_path.strip("/").lower() in SSR_ONLY_TEMPLATES:
            return _static_not_found(request)
        target = STATIC_DIR / full_path

    # 디렉토리 traversal 방지
    try:
        target = target.resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())):
            return _static_not_found(request)
    except Exception:
        return _static_not_found(request)

    if not target.exists() or not target.is_file():
        return _static_not_found(request)

    # HTML 은 공유 헤더·푸터를 넣어서 내보낸다. 이 길로 나가는 페이지가
    # 약관·개인정보처리방침인데, 라우터를 거치지 않는다는 이유로 이 둘만
    # 예전 푸터를 달고 있었다 — 회사 정보도 약관 링크도 없는 짧은 판이었다.
    #
    # 마커가 없는 파일에는 아무 일도 일어나지 않는다(문자열 치환일 뿐이다).
    # 관리자 페이지처럼 마커를 안 쓰는 파일은 그대로 나간다.
    if target.suffix.lower() == ".html":
        try:
            return HTMLResponse(inject_header(target.read_text(encoding="utf-8")))
        except OSError:
            return _static_not_found(request)

    return FileResponse(target)
