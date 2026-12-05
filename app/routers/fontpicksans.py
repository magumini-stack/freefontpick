"""폰트픽산스 전용 페이지 — /fontpicksans (2026-12-05).

화면(app/pages/fontpicksans.html)은 이 저장소에서 손으로 고치지 않는다. 원본은
projects\\폰트픽\\폰트픽산스_전용페이지 의 template.html·slides.py 이고, 그 폴더의 publish.py 가 갈아 끼운다.
머리글·바닥글은 사이트 것을 쓰지 않는다(전용 디자인). 광고도 넣지 않는다 — 내려받기 단추 곁 광고는 정책 위반이다.

static/ 이 아니라 app/pages/ 에 두는 까닭: static 은 통째로 열려 있어 자리를 안 채운 원본이 그대로 나간다.
파일 내려받기를 이 페이지 단추로만 받게 하는 규칙은 app/landing.py.
"""
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from .. import landing
from ..database import get_db
from ..header import ORIGIN_MARKER, _analytics
from ..site import SITE_URL
from .files import file_version_of

router = APIRouter(tags=["fontpicksans"])

FONT_ID = 1026
TEMPLATE = Path(__file__).resolve().parent.parent / "pages" / "fontpicksans.html"

# 단추 없이 내려받기 주소로 들어와 돌려보낸 사람(?again=1)에게만 보인다.
AGAIN_NOTE = ('<li class="again" role="status">파일은 이 페이지의 단추로 받습니다. '
              '아래 ‘무료 내려받기’를 눌러 주세요.</li>')


@router.get(landing.LANDING_PAGES[FONT_ID], response_class=HTMLResponse)
def fontpicksans_page(request: Request, again: str = "", db: Session = Depends(get_db)):
    try:
        from ..font_views import record_page
        record_page(request, "fontpicksans", "", db)   # 열람 수 (page_views 에 쌓인다)
    except Exception:
        pass
    version = file_version_of(FONT_ID)
    html = TEMPLATE.read_text(encoding="utf-8")
    for marker, value in (
        (ORIGIN_MARKER, SITE_URL),
        ("{{FFPS_V}}", f".v{version}" if version else ""),   # 글꼴 파일의 판 — 파일을 갈면 주소가 바뀐다
        ("{{FFPS_DOWNLOAD}}", landing.download_url(FONT_ID)),
        ("<!--FFPS_AGAIN-->", AGAIN_NOTE if again else ""),
        ("</head>", _analytics() + "</head>"),
    ):
        html = html.replace(marker, value)
    # 단추에 든 표는 시간이 지나면 못 쓴다 — 저장해 둔 사본이 낡은 표를 들고 나오면 안 된다.
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})
