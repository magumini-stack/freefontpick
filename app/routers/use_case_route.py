"""용도 허브 페이지 SSR — GET /use/{slug}

wisefont.py / design.py와 동일한 방식이다: static/use.html의 {{UC_*}} 마커를
서버가 치환해서 내려준다. 페이지마다 고유한 title·description·JSON-LD가
HTML에 박혀 있어야 검색엔진이 허브를 각각 다른 페이지로 색인한다.
JS로 채우면 색인이 안 되거나 전부 같은 페이지로 취급된다 — 이 페이지들을
만드는 목적 자체가 그거라서 SSR이 필수다.

추천 폰트도 서버에서 렌더한다(#picksSsr). JS가 뜨면 미리보기가 들어간
카드로 교체되지만, 크롤러와 JS 차단 환경에서는 정적 목록이 그대로 남는다.
"""
import html as _html
import json
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import UseCase, Font, Tag
from ..header import inject_header, not_found_page

router = APIRouter(tags=["use-case-page"])

BASE_DIR = Path(__file__).resolve().parent.parent.parent
TEMPLATE_PATH = BASE_DIR / "static" / "use.html"
# 사이트 주소는 app/site.py 한 곳에서만 정한다.
from ..site import SITE_URL as BASE_URL, breadcrumb_jsonld


def _esc(s) -> str:
    return _html.escape(str(s or ""))


# 1~4위만 추천 이유를 단 카드로 노출하고, 5위 이후는 목록으로 내려간다.
PICK_CARD_LIMIT = 4


def hub_font_total(db: Session, uc: UseCase) -> int:
    """허브가 '몇 종'이라고 말하는 그 숫자.

    페이지 제목·설명과 og:image 배지가 같은 값을 써야 한다. 두 곳에서 따로
    세면 반드시 어긋나고, 어긋난 쪽이 공유 카드라 눈에 잘 안 띈다.
    """
    linked = [f for f in uc.fonts if f.font is not None]
    total = len(linked)
    if uc.tag_id:
        q = db.query(Font).join(Font.tags).filter(Tag.id == uc.tag_id)
        linked_ids = {f.font_id for f in linked}
        if linked_ids:
            q = q.filter(~Font.id.in_(linked_ids))
        total += q.count()
    return total


def _hub_boot(slug: str, db: Session) -> str:
    """허브 화면이 불러오던 /api/use-cases/{slug} 의 답을 페이지 안에 함께 싣는다(2026-10-07).

    화면(static/use.html)은 이 블록이 있으면 API 를 부르지 않고 바로 꾸민 카드를 그린다 —
    예전에는 서버 목록이 보이다가 0.3초쯤 뒤 카드로 바뀌었다. 같은 함수(use_cases.get_use_case)로
    만들되, 화면이 읽지 않는 소개글·약관 원문(meta.intro·license)은 뺀다. 전체 폰트 목록 API 와
    같은 기준이다(fonts._META_DETAIL_ONLY). 큰 허브는 85KB 가 그 둘이 대부분이다.
    무엇이든 실패하면 빈 문자열을 돌려준다 — 그러면 화면이 예전처럼 API 를 부른다.
    """
    try:
        from fastapi.encoders import jsonable_encoder
        from .use_cases import get_use_case
        from .fonts import _META_DETAIL_ONLY
        data = jsonable_encoder(get_use_case(slug, db))

        def trim(f):
            m = f.get("meta") if isinstance(f, dict) else None
            if isinstance(m, dict):
                f["meta"] = {k: v for k, v in m.items() if k not in _META_DETAIL_ONLY}

        for p in data.get("picks") or []:
            trim(p.get("font"))
        for f in data.get("more") or []:
            trim(f)
    except Exception:
        return ""
    txt = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    txt = txt.replace("</", "<\\/").replace("<!--", "<\\!--")   # </script> 로 블록이 끊기지 않게
    return f'<script type="application/json" id="hubBoot">{txt}</script>'


@router.get("/use/{slug}", response_class=HTMLResponse)
def use_case_page(request: Request, slug: str, db: Session = Depends(get_db)):
    # 합쳐져 꺼진 허브는 남은 허브로 보낸다(app/use_case_reshape.py). 404 로 두면
    # 색인된 주소와 외부 링크가 끊긴다.
    from ..use_case_reshape import HUB_REDIRECTS
    if slug in HUB_REDIRECTS:
        return RedirectResponse(f"/use/{HUB_REDIRECTS[slug]}", status_code=301)
    uc = db.query(UseCase).filter(UseCase.slug == slug).first()
    if uc is None or not uc.is_active:
        return not_found_page()

    # 어드민 통계용. 없는 허브는 위에서 이미 돌아갔으므로 여기 오는 건
    # 실제로 열린 허브다. 세는 규칙은 폰트 상세와 같다.
    try:
        from ..font_views import record_page
        record_page(request, "use", slug, db)
    except Exception:
        pass

    linked = [f for f in uc.fonts if f.font is not None]
    picks = linked[:PICK_CARD_LIMIT]
    rest = linked[PICK_CARD_LIMIT:]
    total = hub_font_total(db, uc)

    url = f"{BASE_URL}/use/{slug}"
    title = f"{uc.title} 무료폰트 추천 {total}종 - 상업적 이용 가능 | 폰트픽"
    # 검색결과에 걸리는 줄이다. 짧으면 구글이 본문에서 아무 문장이나 끌어다
    # 채운다 — 120~160자 사이로 채워 두는 편이 낫다.
    desc = (
        f"{uc.title}에 어울리는 무료 한글 폰트 {total}종을 골랐습니다. "
        f"{uc.subtitle}. 왜 그 폰트를 골랐는지 기준을 밝히고, 크기와 굵기를 "
        f"어떻게 잡아야 하는지까지 적었습니다. 모두 상업적으로 쓸 수 있고 "
        f"라이선스 주의사항도 폰트마다 확인할 수 있습니다."
    )
    # 허브 전용 og:image. 예전엔 추천 1순위 폰트의 카드를 그대로 썼는데,
    # 허브 링크를 공유하면 폰트 이름만 큼지막하게 뜨고 어느 허브인지 알 수 없었다.
    # (1순위가 같은 허브끼리는 아예 같은 그림이 나왔다.)
    og_image = f"{BASE_URL}/api/use-cases/{slug}/og-image.png?v=3"

    # ── JSON-LD: 추천 4종을 ItemList로 노출 ──────────────────
    json_ld = json.dumps({
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": title,
        "description": desc,
        "url": url,
        "inLanguage": "ko",
        "isPartOf": {"@type": "WebSite", "name": "폰트픽", "url": BASE_URL},
        "mainEntity": {
            "@type": "ItemList",
            "numberOfItems": len(picks),
            "itemListElement": [
                {
                    "@type": "ListItem",
                    "position": p.rank,
                    "name": p.font.name,
                    "url": f"{BASE_URL}/font/{p.font_id}",
                    "description": p.reason,
                }
                for p in picks
            ],
        },
    }, ensure_ascii=False)

    # ── 서버 렌더 추천 목록 (크롤러 / JS 차단 환경용) ──────────
    picks_ssr = "<ul class=\"ssr-list\">" + "".join(
        f'<li><a href="/font/{p.font_id}"><strong>{_esc(p.font.name)}</strong></a>'
        f' — {_esc(p.reason)}</li>'
        for p in picks
    ) + "</ul>"
    # 5위 이후도 이름만이라도 HTML에 남긴다 — 크롤러가 이 페이지에서
    # 어떤 폰트를 다루는지 알 수 있어야 하고, JS 차단 환경에서도 목록이 보여야 한다.
    # 제목이 말하는 "N종"은 큐레이션한 것 + 이 허브의 태그가 붙은 것을 합한
    # 수다(hub_font_total). 그런데 여기서는 큐레이션한 것만 내보내고 있어서,
    # 예컨대 유튜브 썸네일은 제목에 23종이라 적어 놓고 크롤러에게는 9개만
    # 보여줬다. 화면에서는 '더 보기' 자리에 둘 다 나오므로 여기에도 함께 낸다.
    others = []
    if uc.tag_id:
        linked_ids = {f.font_id for f in linked}
        q = db.query(Font).join(Font.tags).filter(Tag.id == uc.tag_id)
        if linked_ids:
            q = q.filter(~Font.id.in_(linked_ids))
        others = q.order_by(Font.sort_order, Font.id).all()

    tail = [(r.font_id, r.font.name) for r in rest] + [(f.id, f.name) for f in others]
    if tail:
        picks_ssr += (
            '<p class="ssr-list" style="margin-top:10px">그 밖에 '
            + ", ".join(
                f'<a href="/font/{fid}">{_esc(fname)}</a>' for fid, fname in tail
            )
            + " 등이 있습니다.</p>"
        )

    # ── 활용 방법 3단 ──
    # [라벨, 내용]을 좌우로 갈라 렌더한다. 한 문단으로 붙이면 숫자가 문장 속에
    # 묻혀 안 읽힌다 — 규격을 주는 게 이 페이지의 핵심이라 스캔이 되게 해야 한다.
    tips = [t for t in (uc.tips or []) if t and len(t) >= 2 and t[0] and t[1]]
    if tips:
        howto_html = "".join(
            f'<div class="tip-row"><span class="tip-k">{_esc(t[0])}</span>'
            f'<span class="tip-v">{_esc(t[1])}</span></div>'
            for t in tips
        )
    else:
        # 구버전 데이터(한 문단) 폴백
        howto_html = f'<p>{_esc(uc.howto)}</p>'

    phrase_chips = "".join(
        f'<button type="button" class="chip" data-text="{_esc(ph.text)}">{_esc(ph.text)}</button>'
        for ph in uc.phrases
    )

    # ── 다른 허브 내부 링크 (사이트 내 순환 + 색인 도움) ────────
    others = (
        db.query(UseCase)
        .filter(UseCase.is_active.is_(True), UseCase.slug != slug)
        .order_by(UseCase.sort_order, UseCase.id)
        .all()
    )
    other_links = "".join(
        f'<a href="/use/{o.slug}">{_esc(o.title)}</a>' for o in others
    )

    html = TEMPLATE_PATH.read_text(encoding="utf-8")
    html = inject_header(html, "")

    repl = {
        "{{UC_TITLE}}": _esc(title),
        "{{UC_DESC}}": _esc(desc),
        "{{UC_CANONICAL}}": url,
        "{{UC_OG_IMAGE}}": og_image,
        "{{UC_JSONLD}}": f'<script type="application/ld+json">{json_ld}</script>'
                         + breadcrumb_jsonld([("폰트픽", "/"), (uc.title, f"/use/{slug}")]),
        "{{UC_H1}}": _esc(f"{uc.title} 무료폰트 추천"),
        "{{UC_H1_SHORT}}": _esc(uc.title),
        "{{UC_SUBTITLE}}": _esc(uc.subtitle),
        "{{UC_COUNT}}": str(total),
        "{{UC_CRITERIA}}": _esc(uc.criteria),
        "{{UC_HOWTO}}": howto_html,
        "{{UC_PHRASE_CHIPS}}": phrase_chips,
        "{{UC_PICKS_SSR}}": picks_ssr,
        "{{UC_BOOT}}": _hub_boot(slug, db),
        "{{UC_OTHERS}}": other_links,
        "{{UC_SLUG}}": slug,
    }
    for k, v in repl.items():
        html = html.replace(k, v)
    return HTMLResponse(html)
