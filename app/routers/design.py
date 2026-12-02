"""디자인 페이지 라우터 — SEO/애드센스용 폰트별 고유 URL

- /font/{font_id}/design → 폰트별 title/description/canonical/OG/JSON-LD가 주입된 font.html
                        (2026-07 URL 구조 변경: 평면 구조였던 /design/{id}를 상세페이지의
                         하위 경로로 이동. 클라이언트에서 경로가 /design으로 끝나는 것을
                         감지해 상세페이지 위에 텍스트 디자인 모달을 자동으로 연다.)
- /design/{font_id}  → 구 URL. /font/{font_id}/design 으로 301 리다이렉트만 수행해
                        기존 검색엔진 색인·외부 백링크 자산을 보존한다.
- /font/{font_id}    → 폰트별 title/description/canonical/OG(폰트별 og-image)/JSON-LD가
                        주입된 font.html (2026-07 추가: 상세페이지 SEO 강화)
- /find-font        → 폰트 찾기 게시판 (SEO용 title/description 변경)

실제 콘텐츠는 SPA(index.html/font.html)가 클라이언트에서 렌더한다.
서버는 <head> 메타데이터만 폰트별로 치환해서, 검색엔진이 개별 페이지로 색인하게 한다.
"""
import html as _html
import json as _json
import re
from pathlib import Path
from urllib.parse import urlencode
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (Font, FontPairing, FontSubmission, SubmissionAnswer,
                      UseCase, UseCaseFont, FontTag)
from ..header import inject_header, not_found_page
from .. import content_cache
from ..preview_lack import lack_of


def _esc(s) -> str:
    """use_case_route.py와 같은 이스케이프. 어드민이 쓴 자유 문자열이
    본문 HTML로 들어가므로 반드시 거친다."""
    return _html.escape(str(s or ""))

router = APIRouter(tags=["design"])

STATIC_DIR = Path(__file__).resolve().parent.parent.parent / "static"
INDEX_PATH = STATIC_DIR / "index.html"
FONTS_PAGE_PATH = STATIC_DIR / "fonts.html"   # 전체 무료폰트 보기 (/fonts, 2026-09-22)
FONT_PAGE_PATH = STATIC_DIR / "font.html"
FIND_FONT_PATH = STATIC_DIR / "find-font.html"

# 사이트 주소는 app/site.py 한 곳에서만 정한다.
from ..site import SITE_URL as BASE_URL, breadcrumb_jsonld


def _load_index() -> str:
    """index.html 원본 로드 (매 요청 파일 IO — 트래픽 규모에서 문제 없음)"""
    return INDEX_PATH.read_text(encoding="utf-8")


def _load_font_page() -> str:
    """font.html 원본 로드"""
    return FONT_PAGE_PATH.read_text(encoding="utf-8")


def _home_ssr_block(db: Session) -> str:
    """홈 본문 — 크롤러가 읽을 수 있는 정적 HTML.

    왜 바꿨나 (2026-08, 애드센스 리젝 대응)
    ---------------------------------------
    홈도 폰트 상세페이지와 같은 문제였다. 용도 허브(#useSection)는
    display:none으로 시작하고 폰트 갤러리(#fontGrid)는 빈 채로 시작해서,
    서버가 내려주는 본문 1,155자가 **전부 헤더·푸터·안내문**이었다.
    폰트 카드 0개, noscript 밖으로 나가는 /font/ 링크 0개.

    예전에는 <noscript>에 폰트 이름만 나열한 링크 목록을 넣어 뒀는데,
    링크 역할은 해도 콘텐츠는 아니었다(이름만 8,602자). 이제 제작사와
    한줄요약을 함께 넣어 실제 내용이 되게 하고, noscript가 아니라 보이는
    HTML로 내린다 — use.html의 #picksSsr, font.html의 #fontSsr과 같은 방식이다.
    JS가 뜨면 진짜 갤러리가 그려지므로 이 블록은 감춘다.
    """
    parts = []

    # ① 용도 허브 — /use/{slug} 로 가는 진짜 링크. 홈에서 크롤러가 따라갈
    #    내부 링크가 지금은 하나도 없다.
    try:
        hubs = (
            db.query(UseCase)
            .filter(UseCase.is_active.is_(True))
            .order_by(UseCase.sort_order, UseCase.id)
            .all()
        )
    except Exception:
        hubs = []
    if hubs:
        # 부제(subtitle)는 넣지 않는다 — 홈 그리드(#useGrid)가 제목만 보여주므로
        # 부제를 여기 넣으면 화면 어디에도 없는 '크롤러 전용 텍스트'가 된다.
        # 구글이 CSS로 숨긴 텍스트를 금지하므로, 이 블록에는 사용자도 보는 것만 담는다.
        items = "".join(
            f'<li><a href="/use/{_esc(u.slug)}">{_esc(u.title)}</a></li>'
            for u in hubs
        )
        parts.append(
            "<section><h2>어디에 쓰실 건가요</h2>"
            "<ul>" + items + "</ul></section>"
        )

    # ② 폰트 목록 — 갤러리 카드가 보여주는 것과 같은 항목(이름·제작사)만 담는다.
    #    한줄요약(meta.summary)은 카드에 없어서 넣으면 크롤러 전용 텍스트가 된다.
    #    그 요약은 각 폰트 상세페이지에서 이미 본문으로 나가고 있다.
    try:
        fonts = db.query(Font).order_by(Font.sort_order, Font.id).all()
    except Exception:
        fonts = []
    if fonts:
        rows = []
        for f in fonts:
            line = f'<li><a href="/font/{f.id}">{_esc(f.name)}</a>'
            if f.maker:
                line += f" · {_esc(f.maker)}"
            rows.append(line + "</li>")
        # 제목에 총수를 넣지 않는다 — 화면 어디에도 전체 폰트 수를 쓰지 않기로
        # 했다(2026-09-22). 용도별 개수는 괜찮다.
        parts.append(
            "<section><h2>전체 무료폰트</h2>"
            "<ul>" + "".join(rows) + "</ul></section>"
        )

    if not parts:
        return ""
    return f'<div id="homeSsr">{"".join(parts)}</div>'


# ── 새 홈 (2026-09-22 메인 개편) ───────────────────────────────────
# 홈 본문은 '용도별 추천 4종' 섹션 12개다. 서버가 통째로 그려서 내린다.
#
# 왜 서버 렌더인가: 예전 홈은 빈 그리드를 JS 가 채워서 크롤러가 보는 본문이
# 헤더·푸터뿐이었고(애드센스 리젝 사유), 그걸 메우려고 숨긴 목록(#homeSsr)을
# 따로 심었다. 새 홈은 카드 자체를 서버가 그리므로 화면과 크롤러가 같은 것을
# 본다. JS 는 카드에 글꼴을 입히는 일만 한다(index.html 의 짧은 스크립트).
# 카드 자료는 <script type="application/json" id="homeFonts"> 로 함께 내린다 —
# 12개 용도 API 를 따로 부르지 않는다.
#
# 카드 모양·정보(이름·종수·제작사·태그·인기 배지·견본·화살표)는 /fonts 격자
# 보기와 같다. 견본 문구는 app/home_phrases.py.

HOME_PICKS = 4   # 용도마다 카드로 보여줄 추천 수


def _home_font_slim(f: Font) -> dict:
    """카드에 글꼴을 입히는 데 필요한 것만. fonts.py _to_out 의 부분집합이라
    같은 필드 이름을 쓴다(ffp-fontface.js 가 그 이름으로 읽는다)."""
    from .fonts import _file_source, _file_version, _parse_webfont_weights
    return {
        "id": f.id,
        "name": f.name,
        "stack": f.stack or "'Nanum Gothic',sans-serif",
        "is_english": bool(f.is_english),
        "primary_weight": int(f.primary_weight or 400),
        "webfont_family": f.webfont_family or None,
        "webfont_css_url": f.webfont_css_url or None,
        "webfont_weights": _parse_webfont_weights(f.webfont_weights),
        "has_file": bool(f.has_file),
        "file_source": _file_source(f.id),
        "file_version": _file_version(f.id),
    }


def _home_sections_data(db: Session) -> list:
    """홈 섹션 자료. 화면에 그릴 것만 담은 순수 dict 목록이라 렌더 함수와 분리한다
    (미리보기 도구가 라이브 API 자료로 같은 렌더를 돌려 보기 위해서다)."""
    from ..home_phrases import phrase_for
    from .use_cases import _tag_fonts
    try:
        hubs = (db.query(UseCase).filter(UseCase.is_active.is_(True))
                .order_by(UseCase.sort_order, UseCase.id).all())
    except Exception:
        return []
    try:
        from ..font_views import mixed_top
        rank = {fid: i + 1 for i, fid in enumerate(mixed_top(db, days=7, limit=10))}
    except Exception:
        rank = {}
    out = []
    for uc in hubs:
        linked = [x for x in uc.fonts if x.font is not None]
        pick_ids = {x.font_id for x in linked}
        tag_ids = {f.id for f in _tag_fonts(db, uc.tag_id)}
        chips = [p.text for p in uc.phrases]
        cards = []
        for i, x in enumerate(linked[:HOME_PICKS], start=1):
            f = x.font
            own = ((getattr(f, "meta", None) or {}).get("preview_text") or "").strip()
            is_en = bool(f.is_english)
            # 어드민이 그 폰트에 직접 정한 문구가 있으면 그것(갤러리와 같은 규칙).
            # 단 영문 전용 폰트에 한글 문구면 깨지므로 거른다.
            if own and not (is_en and re.search(r"[가-힣]", own)):
                text = own
            else:
                text = phrase_for(uc.slug, i, is_en, chips, lack_of(f))
            cards.append({
                "font": _home_font_slim(f),
                "maker": f.maker or "",
                "weights": f.weights or "1종",
                "tags": [t.name for t in f.tags],
                "rank": rank.get(f.id),
                "text": text,
            })
        out.append({
            "slug": uc.slug, "title": uc.title, "subtitle": uc.subtitle or "",
            "count": len(pick_ids | tag_ids), "cards": cards,
        })

    # 인기 TOP 100 — 용도 허브들 맨 위에 1~4위 (2026-10-05, app/routers/popular.py)
    try:
        from ..font_views import top100
        top = top100(db)["rows"][:HOME_PICKS]
        fmap = {f.id: f for f in db.query(Font).filter(
            Font.id.in_([r["font_id"] for r in top])).all()} if top else {}
        pcards = []
        for r in top:
            f = fmap.get(r["font_id"])
            if f is None:
                continue
            pcards.append({
                "font": _home_font_slim(f), "maker": f.maker or "", "weights": f.weights or "1종",
                "tags": [t.name for t in f.tags], "rank": r["rank"], "rank_text": f"{r['rank']}위",
                "text": phrase_for("popular", r["rank"], bool(f.is_english), [], lack_of(f)),
            })
        if pcards:
            # 12/2 사용자님: '폰트픽 오리지널'을 메인 맨 위에 — 인기 TOP 100 은 그 바로 아래로
            at = 1 if out and out[0]["slug"] == "original" else 0
            out.insert(at, {
                "slug": "popular", "title": "인기 TOP 100",
                "subtitle": "요즘 많이 쓰는 무료폰트 — 매일 바뀌어요",
                "count": None, "cards": pcards,
                "href": "/popular", "more": "100위까지 보기 →",
            })
    except Exception:
        pass
    return out


# 배너 두 장 번갈아 보이기 (2026-10-13) — 바로 앞 .ad-roll 안의 <a> 들을 6초마다 넘긴다.
# 처음 보일 장은 무작위로 고른다 — 늘 첫 장부터면 대부분 6초 안에 지나가서 앞 장만 보인다.
# 바로 뒤에 두는 이유: 맨 끝에 두면 첫 장이 잠깐 보였다가 바뀐다. 마우스를 올려 두었거나 탭이
# 가려졌으면 멈추고, '움직임 줄이기' 설정이면 넘기지 않는다. 전체 무료폰트 보기(static/fonts.html
# #subAd 뒤)에도 같은 스크립트가 있다 — 고치면 둘 다 고칠 것.
_AD_ROLL_SCRIPT = (
    "<script>(function(roll){"
    "if(!roll)return;var s=roll.querySelectorAll('a'),i=Math.floor(Math.random()*s.length),hold=false;"
    "function show(n){for(var k=0;k<s.length;k++)s[k].classList.toggle('on',k===n);i=n;}"
    "show(i);if(s.length<2)return;"
    "try{if(window.matchMedia('(prefers-reduced-motion: reduce)').matches)return;}catch(e){}"
    "roll.addEventListener('mouseenter',function(){hold=true;});"
    "roll.addEventListener('mouseleave',function(){hold=false;});"
    "setInterval(function(){if(!hold&&!document.hidden&&!roll.hidden)show((i+1)%s.length);},6000);"
    "})(document.currentScript&&document.currentScript.previousElementSibling);</script>"
)


def render_home_sections(sections: list, banner_items: str = "") -> str:
    """섹션 자료 → 홈 본문 HTML. 카드 마크업은 fonts.html 격자 보기와 같은 이름을 쓴다.
    banner_items: 쓰는 자리 바 아래 배너 <a> 들(banners.roll_items(db, 'home'))."""
    if not sections:
        return ""
    chips = "".join(
        f'<a class="use-chip" href="#use-{_esc(s["slug"])}">{_esc(s["title"])}</a>'
        for s in sections)
    html = [
        '<div class="use-bar" id="useBar" role="navigation" aria-label="쓰는 자리로 이동">'
        '<span class="use-bar-label">쓰는 자리</span>'
        f'<div class="use-bar-scroll">{chips}</div></div>',
        # 타닥타닥 구독 광고 — 쓰는 자리 바 바로 아래 (2026-10-05 사용자님: 폰트 목록 대신 깔끔한 광고,
        # 누르면 tdtd.io). 그림은 Desktop/projects/폰트픽/구독광고_배너/build.py 가 만든다
        # (PC 1200×200 · 휴대폰 720×520, 둘 다 2배 해상도 WebP). 문구는 그림 안에 있으므로
        # alt 에 같은 문장을 적는다. 이 자리는 10/1 광고 띠 → 구독 폰트 카드 → 이 그림 순으로 바뀌었다.
        # data-tdtd-ad: 누르면 클릭 수를 센다(static/index.html 맨 끝 스크립트 → app/routers/track.py, 10/7)
        # 10/13 사용자님: 같은 자리에 '글자로 노는 앱' 다운로드 배너(→ tdtd.io/apps.html)를 더해 두 장을
        # 번갈아 보인다. 그림은 같은 폴더의 build_apps.py. 넘기는 방식은 _AD_ROLL_SCRIPT.
        # 10/16 사용자님: 세로 30% 줄인 판으로(PC 1200×140 · 휴대폰 720×364, 같은 폴더 build_slim.py → *-slim.webp).
        # 이름을 바꿔 둔 건 옛 그림이 브라우저·CDN 캐시에 남아 새 크기와 섞이지 않게 하려는 것이다.
        # 11/10 사용자님: "관리자 페이지에서 배너 바꿀 수 있게" — 그림·링크는 이제 관리자 '배너 관리' 탭(app/routers/banners.py)이
        # 정한다. 여기서는 자리(home)만 정해 그린다. 11/10 까지의 두 장(구독·오늘의기록)은 처음 시작할 때 표로 옮겨진다.
        ('<div class="home-sub-ad ad-roll">' + banner_items + '</div>' + _AD_ROLL_SCRIPT if banner_items else ''),
    ]
    for s in sections:
        cards = []
        for c in s["cards"]:
            f = c["font"]
            rank = (f'<span class="font-tag rank" title="요즘 많이 보는 폰트 {c["rank"]}위">'
                    f'{_esc(c.get("rank_text") or "인기 " + str(c["rank"]))}</span>'
                    if c.get("rank") else "")
            tags = "".join(f'<span class="font-tag">{_esc(t)}</span>' for t in c["tags"])
            text = "<br>".join(_esc(p) for p in c["text"].split("|"))
            cards.append(
                f'<a class="font-card" href="/font/{f["id"]}" data-font-id="{f["id"]}">'
                '<div class="font-meta"><div>'
                f'<div class="font-line1">{rank}<span class="font-name">{_esc(f["name"])}</span>'
                f'<span class="font-weights">{_esc(c["weights"])}</span></div>'
                f'<div class="font-line2"><span class="font-maker">{_esc(c["maker"])}</span>{tags}</div>'
                '</div></div>'
                f'<div class="font-preview"><div class="font-preview-text" data-english="{1 if f["is_english"] else 0}">{text}</div></div>'
                '<div class="font-actions"><span class="btn-download" aria-hidden="true">'
                '<svg viewBox="0 0 24 24"><line x1="7" y1="17" x2="17" y2="7"/><polyline points="8 7 17 7 17 16"/></svg>'
                '</span></div></a>')
        sub = f'<p>{_esc(s["subtitle"])}</p>' if s["subtitle"] else ""
        html.append(
            f'<section class="use-sec" id="use-{_esc(s["slug"])}">'
            f'<div class="use-head"><div><h2>{_esc(s["title"])}</h2>{sub}</div>'
            f'<a class="more" href="{_esc(s.get("href") or "/use/" + s["slug"])}">'
            f'{_esc(s.get("more") or str(s["count"]) + "종 전체 보기 →")}</a></div>'
            f'<div class="font-grid">{"".join(cards)}</div></section>')
    return "".join(html)


def home_fonts_json(sections: list) -> str:
    fonts = [c["font"] for s in sections for c in s["cards"]]
    # </script> 가 자료 안에 있으면 스크립트가 끊긴다 — 부등호를 이스케이프한다.
    return _json.dumps(fonts, ensure_ascii=False).replace("<", "\\u003c")




def _design_page_meta(font: Font) -> dict:
    """디자인하기 페이지(/font/{id}/design)용 title/description/keywords/url/og_image 생성

    (2026-07 이관: 텍스트 디자인 모달이 font.html로 옮겨가면서, 이 페이지도
     index.html이 아닌 font.html을 서빙한다. font.html은 상세페이지 콘텐츠를
     보여주면서 모달을 자동으로 연다. 그래서 og_image는 상세페이지와 동일한
     og-image.png를 재사용하되, title/description은 '텍스트 디자인' 의도에 맞춘다.)

    (2026-07 SEO 수정: 이 페이지는 /font/{id}와 실제로 렌더되는 콘텐츠가
     거의 동일(모달 자동오픈 여부만 다름)해서, 구글이 두 URL을 중복 콘텐츠로
     판단해 한쪽만 색인하고 다른 쪽은 "크롤링됨-색인생성안됨"으로 빠뜨렸다.
     canonical(및 og:url)을 /font/{id}로 통일해서 색인을 상세페이지 하나로
     합친다. /font/{id}/design URL 자체는 그대로 동작하며 접속/공유 가능.)
    """
    name = font.name
    maker = font.maker or ""
    tags = [t.name for t in font.tags] if font.tags else []

    title = f"{name} 텍스트 디자인 만들기 - 무료 PNG 저장 | 폰트픽"
    desc = (
        f"{name}({maker}) 폰트로 예쁜 텍스트 디자인을 만들어보세요. "
        f"외곽선, 그라데이션, 그림자, 네온 등 30여 가지 효과를 적용하고 "
        f"투명배경 PNG로 무료 저장할 수 있습니다."
    )
    keywords = ", ".join(
        [name, f"{name} 다운로드", "텍스트 디자인", "글자 꾸미기"] + tags[:4]
    )
    # canonical/og:url은 상세페이지(/font/{id})로 통일 (중복 색인 방지)
    url = f"{BASE_URL}/font/{font.id}"
    og_image = f"{BASE_URL}/api/fonts/{font.id}/og-image.png"
    return {
        "title": title, "desc": desc, "keywords": keywords,
        "url": url, "og_image": og_image, "name": name, "maker": maker, "tags": tags,
    }


def _replace_meta_for_design(html: str, font: Font) -> str:
    """font.html의 {{FFP_*}} 마커를 '디자인하기' 페이지용 값으로 치환"""
    m = _design_page_meta(font)

    json_ld = _json.dumps({
        "@context": "https://schema.org",
        "@type": "WebPage",
        "name": m["title"],
        "description": m["desc"],
        "url": m["url"],
        "inLanguage": "ko",
        "isPartOf": {"@type": "WebSite", "name": "폰트픽", "url": BASE_URL},
        "primaryImageOfPage": {"@type": "ImageObject", "url": m["og_image"], "width": 1200, "height": 630},
        "mainEntity": {
            "@type": "CreativeWork",
            "name": m["name"],
            "creator": {"@type": "Organization", "name": m["maker"]},
            "keywords": ", ".join(m["tags"]),
        },
    }, ensure_ascii=False)
    json_ld_tag = f'<script type="application/ld+json" id="serverJsonLd">{json_ld}</script>'

    # 제목·설명은 <title> 말고도 og/twitter 속성 여러 곳에 들어간다.
    # 폰트 이름이나 소개문에 따옴표가 하나만 섞여도 <head>가 깨지므로
    # 어드민에서 무엇이 들어오든 이스케이프해서 넣는다.
    html = html.replace("{{FFP_TITLE}}", _esc(m["title"]))
    html = html.replace("{{FFP_DESC}}", _esc(m["desc"]))
    html = html.replace("{{FFP_KEYWORDS}}", _esc(m["keywords"]))
    html = html.replace("{{FFP_CANONICAL}}", m["url"])
    html = html.replace("{{FFP_OG_IMAGE}}", m["og_image"])
    html = html.replace("{{FFP_JSONLD}}", json_ld_tag)
    for k, v in _sample_markers(font).items():
        html = html.replace(k, v)

    seo_block = (
        f'<noscript><section><h1>{m["name"]} 텍스트 디자인</h1>'
        f"<p>{m['name']} — {m['maker']}에서 제공하는 무료 폰트입니다. "
        f"폰트픽 텍스트 디자인 도구에서 {m['name']} 폰트에 30여 가지 스타일 효과("
        f"외곽선, 그림자, 네온, 그라데이션 등)를 적용하고, 글자색·자간·줄간격을 "
        f"조절해 투명배경 PNG 이미지로 저장할 수 있습니다. "
        f'관련 태그: {", ".join(m["tags"]) if m["tags"] else "무료폰트"}</p>'
        f'</section></noscript>'
    )
    html = html.replace("</body>", seo_block + "\n</body>", 1)
    return html


@router.get("/font/{font_id}/design", response_class=HTMLResponse)
def font_design_page(font_id: int, db: Session = Depends(get_db)):
    """디자인하기 고유 URL — font.html(상세페이지)을 서빙하고, 클라이언트에서
    경로가 /design으로 끝나는 것을 감지해 텍스트 디자인 모달을 자동으로 연다.
    (2026-07 URL 구조 변경: /design/{id} 평면 구조에서 /font/{id}/design 계층
     구조로 이동. 상세페이지의 하위 리소스임이 URL로도 드러나고, 상세↔디자인
     간 내부링크가 같은 폰트 안에서의 이동임을 크롤러도 이해하기 쉬워진다.)"""
    font = db.query(Font).filter(Font.id == font_id).first()
    if font is None:
        return not_found_page()
    html = _load_font_page()
    html = inject_header(html, "")
    html = _replace_meta_for_design(html, font)
    # 이 페이지도 font.html을 그대로 쓰므로 마커를 채워야 한다.
    # 안 채우면 "{{FFP_SSR}}" 글자가 화면에 그대로 보인다.
    return HTMLResponse(_fill_font_markers(html, font, db))


@router.get("/design/{font_id}")
def design_page_legacy_redirect(font_id: int):
    """구 URL(/design/{id}) → 신 URL(/font/{id}/design) 301 리다이렉트.

    2026-07 URL 개편 이전에 구글에 색인되었거나 외부에서 걸린 백링크가
    끊기지 않도록, 이 경로 자체는 남겨두고 영구 리다이렉트만 수행한다."""
    return RedirectResponse(url=f"/font/{font_id}/design", status_code=301)


# ── 상세페이지 본문 서버 렌더링 ──────────────────────────────────────
#
# 왜 필요한가 (2026-08, 애드센스 '가치가 별로 없는 콘텐츠' 리젝 대응)
# ------------------------------------------------------------------
# 이 페이지는 <head>만 폰트별로 치환하고 본문은 JS가 채웠다. 그 결과 서버가
# 내려주는 본문이 216개 폰트 전부 **글자 하나까지 같은 1,191자**였다
# (내용은 헤더·푸터와 "폰트 정보를 불러오는 중…"). 사이트맵 250개 중 216개가
# 이 껍데기였고, 구글 판정 기준인 *"pages have enough unique content"* 에
# 정면으로 걸렸다. 게다가 그 1,191자 안에는 라이선스 섹션의 폴백 문구
# ("아직 확인하지 못한 폰트입니다 … 믿고 쓰시면 안 됩니다")가 들어 있어,
# 실제로는 214/216이 확인 완료인데 크롤러는 전 페이지에서 정반대를 읽었다.
#
# 콘텐츠가 없어서가 아니라 안 보여서 생긴 문제다. 큐레이터 코멘트 94%,
# 라이선스 권한표 99%, 조합 95%가 이미 DB에 있다. 그래서 새 글을 쓰지 않고
# 있는 것을 HTML 본문으로 내보낸다.
#
# 방식은 use_case_route.py의 #picksSsr 과 같다 — 서버가 마커를 채우고,
# JS가 뜨면 그 블록을 display:none 으로 덮는다. 크롤러와 JS 차단 환경에는
# 정적 내용이 그대로 남는다.

# 라이선스 표 — 화면(static/font.html 의 LIC_AXES)과 같은 줄, 같은 문구를 쓴다.
# 크롤러에게만 다른 표를 보여주면 그 자체가 위반이라, 두 곳을 반드시 맞춘다.
#
# 어드민이 다루는 값은 여전히 8개 축이다. 마지막 OFL 줄만 수정·재배포 두 값을
# 한 줄에 합쳐 보여 준다 — 합치되 값은 둘 다 적는다. 237종 중 55종(23%)이
# 두 값이 서로 달라서, 하나로 뭉뚱그리면 실제로 있는 구분이 사라진다.
_PERM_LABELS = [
    ("print", "인쇄", "브로슈어, 포스터, 책, 잡지 및 출판용 인쇄물 등"),
    ("web", "웹사이트", "웹페이지, 광고 배너, 메일, E-브로슈어 등"),
    ("package", "포장지", "판매용 상품의 패키지"),
    ("video", "영상", "유튜브, CF, 상업영화, 뮤직비디오, 영상 자막, 오프닝/엔딩 크레딧 등"),
    ("embed", "임베딩", "웹사이트 및 프로그램 서버 내 폰트 탑재, E-book 제작"),
    ("bici", "BI/CI", "회사명, 브랜드명, 상품명, 로고, 마크, 슬로건, 캐치프레이즈"),
]
_OFL_SCOPE = "폰트 파일 자체를 고쳐 파생 폰트를 만들거나, 파일을 다시 배포하는 것"
_PERM_TEXT = {"y": "사용 가능", "c": "조건부 허용", "n": "사용 불가", "q": "확인 필요"}
_PERM_SHORT = {"y": "가능", "c": "조건부", "n": "불가", "q": "확인 필요"}


def _ofl_cell(perms: dict) -> str:
    """OFL 줄의 허용 여부. 두 값이 같으면 한 마디로, 다르면 둘 다 적는다."""
    m = str(perms.get("modify") or "q").lower()
    r = str(perms.get("redist") or "q").lower()
    if m == r:
        return {"y": "수정·재배포 가능", "c": "조건부 허용",
                "n": "수정·재배포 불가"}.get(m, "확인 필요")
    return "수정 %s · 재배포 %s" % (_PERM_SHORT.get(m, "확인 필요"),
                                 _PERM_SHORT.get(r, "확인 필요"))


_LIC_PENDING_HTML = (
    '<div class="lic-pending" id="licPending" hidden>'
    '<i class="ti ti-alert-triangle"></i>'
    '<div><b>아직 확인하지 못한 폰트입니다.</b> '
    '아래 표는 <u>확인된 내용이 아니라 일반적인 무료폰트 기준</u>이므로 그대로 '
    '믿고 쓰시면 안 됩니다. 사용 전에 반드시 저작권자 페이지에서 직접 확인해 주세요.'
    '</div></div>'
)


def _lic_pending_block(font: Font) -> str:
    """라이선스 미확인 경고 — 정말 미확인인 폰트에만 내려보낸다.

    216종 중 214종이 확인 완료인데, 예전에는 이 경고 마크업이 모든 페이지에
    실려 나갔다(hidden이라 화면에는 안 보였다). 실제 라이선스와 "확인하지
    못했다"는 문장이 한 HTML 안에 같이 있으면 읽는 쪽이 헷갈린다.
    """
    meta = font.meta if isinstance(font.meta, dict) else {}
    lic = meta.get("license") if isinstance(meta.get("license"), dict) else None
    return "" if (lic and lic.get("verified")) else _LIC_PENDING_HTML


# '실제 사용 예시' 문구 10벌.
#
# 조합 문구 뱅크(pairing_phrases.py)에서 뽑아 쓴 적이 있는데, 거기 문장은
# 한 문장이 20자 안팎이라(456개 중 40자 넘는 것이 5개뿐) 본문이 예전의
# 5분의 1로 짧아졌다. 이 자리는 '이 폰트로 제목과 문단을 짜면 어떻게 보이나'를
# 보여주는 곳이라 문단다운 길이가 있어야 한다. 그래서 직접 쓴다.
#
# 결은 원래 있던 문구를 따른다 — 헤드라인은 서정적인 한 줄, 서브헤드는
# 타이포그래피에 대한 짧은 문장, 본문은 이 서체에서 무엇을 살펴봐야 하는지.
# 길이는 대략 헤드라인 16~20자 / 서브헤드 14~18자 / 본문 100~120자.
_USAGE_SETS = [
    ("봄이 오면, 오래된 것들이 새로워진다",
     "좋은 폰트는 문장의 온도를 바꾼다",
     "글꼴은 단순한 장식이 아니라 목소리입니다. 같은 문장도 어떤 폰트로 담느냐에 따라 "
     "다정하게, 단단하게, 혹은 우아하게 들립니다. 화면과 인쇄물 모두에서 안정적으로 "
     "읽히는지 직접 확인해 보세요.",
     "Every great story starts with a single line",
     "Typography sets the tone before words are read",
     "A typeface is not mere decoration but a voice. The same sentence can sound warm, "
     "bold, or elegant depending on the font that carries it. Check how it reads on both "
     "screen and print."),

    ("오래 머문 자리에는 흔적이 남는다",
     "읽는 속도는 서체가 정한다",
     "좋은 서체는 읽는 사람을 재촉하지 않습니다. 획이 고르면 눈이 문장을 따라가는 데 "
     "힘이 들지 않고, 그만큼 오래 읽어도 지치지 않습니다. 긴 글을 얹어 보고 끝까지 "
     "편안한지 확인해 보세요.",
     "What stays long enough leaves a mark",
     "A typeface decides how fast you read",
     "A good typeface never rushes the reader. When the strokes are even, the eye follows "
     "the line without effort and stays with it longer. Set a long passage and see whether "
     "it holds to the end."),

    ("겨울의 끝에서 우리는 조금 자랐다",
     "여백이 문장의 숨을 만든다",
     "글자 사이와 줄 사이의 빈 곳이 문장의 호흡을 정합니다. 같은 서체라도 자간과 행간을 "
     "달리하면 인상이 완전히 달라집니다. 제목과 본문에 각각 올려 보고 두 크기에서 모두 "
     "살아나는지 살펴보세요.",
     "We grew a little at the end of winter",
     "White space gives a sentence its breath",
     "The gaps between letters and lines set the rhythm of a sentence. The same typeface "
     "changes character entirely with different tracking and leading. Try it as a heading "
     "and as body text, and see if it holds at both sizes."),

    ("낡은 것들이 다시 말을 걸어온다",
     "굵기 하나로 위계가 생긴다",
     "크기를 키우지 않아도 굵기만 바꾸면 무엇을 먼저 읽어야 할지 정해집니다. 굵기가 여럿인 "
     "서체는 색을 쓰지 않고도 정보를 정리할 수 있습니다. 제목과 본문의 굵기를 두 단계 "
     "벌려 보고 차이가 또렷한지 보세요.",
     "Old things begin to speak again",
     "Weight alone can build a hierarchy",
     "You do not need a larger size to say what comes first; weight already does it. A "
     "family with many weights can organise information without relying on colour. Put two "
     "steps between heading and body and see if the difference reads."),

    ("멀리 가는 마음은 천천히 걷는다",
     "작게 줄였을 때 진짜가 보인다",
     "서체의 완성도는 크게 키웠을 때가 아니라 작게 줄였을 때 드러납니다. 획이 뭉치거나 "
     "속공간이 막히면 그 크기에서 문장이 무너집니다. 본문 크기까지 내려 보고 글자가 서로 "
     "붙지 않는지 확인해 보세요.",
     "A heart going far walks slowly",
     "The truth shows up at small sizes",
     "A typeface proves itself when it shrinks, not when it grows. If the strokes clot or "
     "the counters close, the sentence collapses at that size. Bring it down to body size "
     "and check that the letters stay apart."),

    ("문 앞에 두고 온 계절이 있다",
     "한글과 영문은 함께 걸어야 한다",
     "한글 옆에 숫자와 알파벳이 나란히 설 때 비로소 서체의 균형이 보입니다. 높이와 굵기가 "
     "어긋나면 한 문장 안에서 두 언어가 따로 놉니다. 날짜와 가격을 섞어 넣고 어색한 곳이 "
     "없는지 살펴보세요.",
     "Some seasons wait outside the door",
     "Latin and numerals must walk together",
     "Balance shows itself when numerals and letters stand beside one another. If height or "
     "weight drifts apart, two scripts pull in different directions inside one line. Mix in "
     "dates and prices and look for the seams."),

    ("아무도 없는 길에서 소리를 들었다",
     "인쇄와 화면은 다른 눈을 쓴다",
     "종이에서 단정하던 서체가 화면에서는 흐리게 번지기도 합니다. 가는 획일수록 그 차이가 "
     "크게 벌어집니다. 쓰려는 환경에서 실제 크기로 띄워 보고 획이 사라지지 않는지 "
     "확인하는 것이 가장 빠릅니다.",
     "I heard something on an empty road",
     "Print and screen ask for different eyes",
     "A face that looks crisp on paper can blur on a display, and the thinner the stroke the "
     "wider that gap becomes. Put it on the medium you actually plan to use, at the size you "
     "plan to use, and see whether the strokes survive."),

    ("여름은 언제나 갑자기 끝난다",
     "제목과 본문은 다른 일을 한다",
     "제목은 붙잡는 일을 하고 본문은 데리고 가는 일을 합니다. 한 서체가 두 가지를 다 잘하는 "
     "경우는 흔치 않습니다. 같은 문장을 큰 크기와 작은 크기로 나란히 놓고 어느 쪽에 더 "
     "어울리는지 가늠해 보세요.",
     "Summer always ends without warning",
     "Headings and body text do different work",
     "A heading has to catch you; body text has to carry you. Few faces do both equally well. "
     "Set the same sentence large and small side by side, and judge which job it is better "
     "suited to."),

    ("돌아오는 길이 더 짧게 느껴졌다",
     "오래 쓸 서체는 조용한 쪽이다",
     "처음 볼 때 눈에 띄는 서체가 반년 뒤에도 좋은 경우는 드뭅니다. 개성이 강할수록 문장의 "
     "내용보다 글자가 먼저 보입니다. 브랜드처럼 오래 쓸 자리라면 며칠 두고 다시 보는 편이 "
     "안전합니다.",
     "The way back always felt shorter",
     "What lasts is usually the quieter face",
     "The typeface that stands out at first sight is rarely the one you still like six months "
     "later. The stronger the character, the more the letters arrive before the meaning. For "
     "something you will keep, look again after a few days."),

    ("잊은 줄 알았던 이름이 떠올랐다",
     "읽히지 않으면 아무 소용이 없다",
     "아무리 아름다운 서체도 읽히지 않으면 제 몫을 못 합니다. 멋과 가독성이 부딪힐 때는 "
     "읽는 쪽을 먼저 챙기는 것이 안전합니다. 처음 보는 사람의 눈으로 한 번 읽어 보고 "
     "걸리는 곳이 있는지 보세요.",
     "A name I thought forgotten came back",
     "Beauty means nothing if it is not read",
     "However handsome a typeface is, it fails when the reader stumbles. Where charm and "
     "legibility pull against each other, it is safer to protect the reading. Read it once "
     "with a stranger's eyes and mark where you snag."),
]


def _usage_examples(font: Font) -> str:
    """'실제 사용 예시' 세 칸 — 폰트마다 다른 문구로 채운다.

    예전에는 세 문장이 font.html에 하드코딩돼 216개 페이지에 그대로 복사됐다.
    위 _USAGE_SETS 열 벌을 폰트마다 돌려 쓴다.

    고르는 기준은 폰트 id다 — 매번 무작위로 뽑으면 같은 폰트를 다시 방문했을
    때 예시가 바뀌어, 서체가 달라 보이는 건지 문구가 달라진 건지 알 수 없다.
    id를 쓰면 폰트마다 다르면서 그 폰트에는 늘 같은 예시가 붙는다.
    """
    fid = font.id or 0
    ko_head, ko_sub, ko_body, en_head, en_sub, en_body = \
        _USAGE_SETS[fid % len(_USAGE_SETS)]

    rows = [
        ("Headline", "u-h1", 800, ko_head, en_head, ""),
        ("Subhead", "u-h2", 700, ko_sub, en_sub, "margin-top:28px"),
        ("Body", "u-body", 400, ko_body, en_body, "margin-top:28px"),
    ]
    out = []
    for cap, cls, weight, ko, en, cap_style in rows:
        style_attr = f' style="{cap_style}"' if cap_style else ""
        tag = "p" if cls == "u-body" else "div"
        out.append(f'<div class="u-cap"{style_attr}>{cap}</div>')
        out.append(
            f'<{tag} class="{cls} uses-font" style="font-weight:{weight}"'
            f' data-ko="{_esc(ko)}" data-en="{_esc(en)}">{_esc(ko)}</{tag}>'
        )
    return "".join(out)


# ── '미리 써보기' 기본 문구 ─────────────────────────────────────────
#
# 홈에서 카드를 눌러 들어오면 그 카드의 문구가 sessionStorage로 따라온다.
# 그런데 검색(네이버·구글)에서 상세페이지로 바로 들어오면 이어받을 값이 없어
# 판그램 '다람쥐 헌 쳇바퀴에 타고파'가 그대로 나왔다. 판그램은 자모가 다 들어
# 있는지 보는 시험 문장이라, 서체를 구경하러 온 사람에게는 뜬금없다.
#
# 그래서 폰트마다 다른 일반 문구를 서버가 넣어 준다. 고르는 기준은 폰트 id다
# (_USAGE_SETS와 같은 이유 — 같은 폰트를 다시 열었을 때 문구가 바뀌면 서체가
# 달라 보이는 건지 문구가 달라진 건지 알 수 없다).
_PREVIEW_PHRASES = [
    ("오늘 하루도 잘 지나갔습니다", "Every good day starts here"),
    ("천천히 읽어도 괜찮은 문장입니다", "Take your time with this line"),
    ("작은 차이가 오래 남습니다", "Small details, long remembered"),
    ("좋은 글씨는 먼저 읽힙니다", "Good type reads before it speaks"),
    ("내일은 조금 더 나아질 거예요", "Tomorrow arrives a little brighter"),
    ("한 줄로도 충분한 이야기가 있어요", "Some stories fit in one line"),
    ("계절이 바뀌는 냄새가 납니다", "The season turns overnight"),
    ("오래 두고 볼수록 편안합니다", "Easier on the eyes over time"),
    ("문장의 온도는 서체가 정합니다", "Type sets the tone of a sentence"),
    ("가까이서 보면 더 잘 보입니다", "Look closer and it shows"),
    ("오늘 저녁에는 국수를 삶을까 해요", "Warm bowls for a cool evening"),
    ("적당한 여백이 글을 살립니다", "Whitespace does half the work"),
    ("멀리 가려면 천천히 걸어야죠", "Go slow to go far"),
    ("이 문장을 소리 내어 읽어 보세요", "Try reading this one out loud"),
    ("봄볕이 창가에 오래 머뭅니다", "Sunlight lingers by the window"),
    ("필요한 말만 남기고 지웠어요", "Only what needed saying"),
    ("처음 만든 것을 아직 갖고 있어요", "Still keeping the very first one"),
    ("읽는 사람을 재촉하지 않습니다", "It never rushes the reader"),
    ("조용한 아침이 가장 좋습니다", "Quiet mornings suit us best"),
    ("끝까지 읽어 주셔서 고맙습니다", "Thanks for reading to the end"),
]

_HANGUL_RE = re.compile(r"[가-힣ㄱ-ㆎ]")


def _preview_phrase(font: Font) -> tuple:
    """이 폰트의 '미리 써보기' 기본 문구 (한글용, 영문용).

    어드민이 폰트에 문구를 지정해 뒀으면(meta.preview_text) 그게 우선이다.
    다만 영문 전용 폰트에 한글 문구가 들어 있으면 글자가 통째로 깨지므로
    그때는 쓰지 않는다 — 홈(index.html getPreviewTextFor)과 같은 규칙이다.
    """
    n = len(_PREVIEW_PHRASES)
    ko, en = _PREVIEW_PHRASES[(font.id or 0) % n]
    lack = lack_of(font)   # 그 폰트에 없는 글자가 든 문구는 건너뛴다(11/13 리아체 '떤')
    if lack:
        for i in range(n):
            k2, e2 = _PREVIEW_PHRASES[((font.id or 0) + i) % n]
            if not any(c in lack for c in k2):
                ko, en = k2, e2
                break
    meta = font.meta or {}
    own = str(meta.get("preview_text") or "").strip()
    if own:
        if font.is_english:
            if not _HANGUL_RE.search(own):
                en = own
        else:
            ko = own
    return ko, en


def _font_boot_block(font: Font, db: Session) -> str:
    """상세페이지 첫 화면이 부르던 API 세 개의 답을 페이지 안에 함께 싣는다(2026-10-07).

        폰트 정보  /api/fonts/{id}           fonts.get_font 와 같은 _to_out
        굵기       /api/fonts/{id}/weights   files._merged_weights (FontWeightOut 모양)
        조합       /api/fonts/{id}/pairings  pairings.font_pairings — 화면에 쓰는 앞 6개만

    서치콘솔 크롤링 통계에서 구글 요청의 절반(JSON 52%)이 상세페이지마다 이 셋을 따로
    가져가는 데 쓰였다. 화면(static/font.html)은 이 블록이 있으면 API 를 부르지 않고,
    없거나 깨졌으면 예전처럼 부른다. 같은 함수로 만들어 API 응답과 같은 모양이 되게 한다.
    무엇이든 실패하면 빈 문자열을 돌려준다 — 그러면 화면이 API 로 간다.
    상세페이지(/font/{id}, /font/{id}/design)에만 쓴다. 메인은 건드리지 않는다(사용자님).
    """
    try:
        from fastapi.encoders import jsonable_encoder
        from .fonts import _to_out, _paired_font_ids, _with_lack
        from .files import _merged_weights
        from .pairings import pairings_for_font
        from .files import weight_file_mtimes
        from ..schemas import FontWeightOut
        # 굵기 폴더는 한 번만 훑고(wmt), 조합 표 전체 훑기(_paired_font_ids)도 한 번만 한다 (11/19 SEO 4번)
        wmt = weight_file_mtimes()
        paired = _paired_font_ids(db)
        data = {
            "font": jsonable_encoder(_with_lack(_to_out(font, paired, wmt=wmt), font)),
            "weights": jsonable_encoder([FontWeightOut(**w) if isinstance(w, dict) else w
                                         for w in _merged_weights(font)]),
            # 화면은 앞 6개만 그린다(font.html renderPairings). 아리따부리처럼 조합이 168개인 폰트를
            # 통째로 실으면 162KB 가 붙으므로 그 6개만 싣는다 — 순서는 API 와 같다.
            "pairings": jsonable_encoder(pairings_for_font(font.id, db, limit=6)),
        }
        # 같은 계열 10종(2026-10-23) — 화면은 이 폰트들을 그 폰트 모양으로 다시 그리려고 전체 목록
        # /api/fonts(압축 116KB)를 받아 다시 골랐다. 서치콘솔 크롤링에서 JSON 이 HTML 보다 많던
        # 주된 까닭이라, 서버가 고른 같은 8종을 실어 두고 화면은 이걸로 그린다(없으면 예전처럼).
        # 화면(renderRelated·stackOf)이 쓰는 칸만 — 통째로 실으면 소개글·라이선스까지 붙어 수십 KB 가 된다
        keep = ("id", "name", "has_file", "stack", "webfont_family", "webfont_css_url", "file_source", "file_version")
        data["related"] = [{k: v for k, v in jsonable_encoder(_to_out(r, paired, wmt=wmt)).items() if k in keep}
                           for r in _related_fonts(font, db)]
    except Exception:
        return ""
    txt = _json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    txt = txt.replace("</", "<\\/").replace("<!--", "<\\!--")   # </script> 로 블록이 끊기지 않게
    return f'<script type="application/json" id="fontBoot">{txt}</script>'


def _fill_font_markers(html: str, font: Font, db: Session) -> str:
    """font.html의 {{FFP_*}} 마커를 전부 채운다.

    /font/{id} 와 /font/{id}/design 이 같은 파일을 쓴다. 예전에는 두 라우트가
    같은 replace 네 줄을 각각 갖고 있어서, 마커를 하나 추가할 때 한쪽만 고치면
    그 페이지에 "{{FFP_...}}" 글자가 그대로 보였다. 한 곳에 모은다.
    """
    ko, en = _preview_phrase(font)
    # 빵부스러기 — 화면(.crumb)과 구조화 데이터를 같은 이름·순서로 (app/site.py breadcrumb_jsonld)
    crumbs = breadcrumb_jsonld([("폰트픽", "/"), ("무료폰트", "/fonts"), (font.name, f"/font/{font.id}")])
    return (
        html.replace("{{FFP_CRUMB_NAME}}", _esc(font.name), 1)
            .replace("{{FFP_CRUMB_LD}}", crumbs, 1)
            .replace("{{FFP_SSR}}", _font_ssr_block(font, db), 1)
            .replace("{{FFP_FONT_BOOT}}", _font_boot_block(font, db), 1)
            .replace("{{FFP_USAGE}}", _usage_examples(font), 1)
            .replace("{{FFP_LIC_PENDING}}", _lic_pending_block(font), 1)
            .replace("{{FFP_HUBS}}", _font_hub_block(font, db), 1)
            .replace("{{FFP_WEBFONT}}", _webfont_block(font), 1)
            .replace("{{FFP_RELATED}}", _related_block(font, db), 1)
            .replace("{{FFP_TRY_KO}}", _esc(ko), 1)
            .replace("{{FFP_TRY_EN}}", _esc(en), 1)
    )


def _jsonld_images(font: Font, og_image: str):
    """구조화 데이터에 실을 이미지 목록.

    활용 예시가 있으면 대표(og) 이미지와 함께 배열로 낸다. 없으면 예전처럼
    문자열 하나 — 값의 모양이 바뀌면 파서가 까다로운 경우가 있어서다.
    """
    from .sample_image import has_sample, sample_version

    if not has_sample(font.id):
        return og_image
    sample = f"{BASE_URL}/api/fonts/{font.id}/sample-image?v={sample_version(font.id)}"
    return [og_image, sample]


def _sample_markers(font: Font) -> dict:
    """④번 블록(글자 견본 / 활용 예시)의 초기 상태를 서버가 확정한다.

    활용 예시 이미지가 있으면 <img> 에 src 와 alt 를 박아서 내보낸다. 예전에는
    JS 가 채웠는데, 그러면 서버 응답 HTML 에 이미지가 없어 이미지 검색에
    잡히지 않았다. 이미지가 없는 폰트는 예전과 똑같이 글자 견본을 보여준다.
    """
    from .sample_image import has_sample, sample_version

    if not has_sample(font.id):
        return {
            "{{FFP_SPECIMEN_LBL}}": "글자 견본",
            "{{FFP_SAMPLE_HIDDEN}}": " hidden",
            "{{FFP_SAMPLE_SRC}}": "",
            "{{FFP_SAMPLE_ALT}}": "",
            "{{FFP_GLYPHS_HIDDEN}}": "",
        }

    name = _esc(font.name)
    return {
        "{{FFP_SPECIMEN_LBL}}": "활용 예시",
        "{{FFP_SAMPLE_HIDDEN}}": "",
        # 파일을 갈아끼우면 내용이 바뀌므로 버전을 붙여 캐시를 무효화한다.
        "{{FFP_SAMPLE_SRC}}": f' src="/api/fonts/{font.id}/sample-image?v={sample_version(font.id)}"',
        # alt 는 이미지 안에 무엇이 그려졌는지 모르므로 지어내지 않는다.
        # 확실한 것(어떤 폰트를 쓴 활용 예시인지)만 적는다.
        "{{FFP_SAMPLE_ALT}}": f"무료폰트 {name} 활용 예시",
        "{{FFP_GLYPHS_HIDDEN}}": " hidden",
    }


def _font_ssr_block(font: Font, db: Session) -> str:
    """폰트 상세페이지 본문 — 크롤러가 읽을 수 있는 정적 HTML.

    여기 들어가는 것은 전부 이미 DB에 있는 값이다. 새로 만들어내지 않는다.
    """
    meta = font.meta if isinstance(font.meta, dict) else {}
    parts = []

    name = _esc(font.name)
    maker = _esc(font.maker or "")

    parts.append(f"<h1>{name} 무료폰트</h1>")

    summary = str(meta.get("summary") or "").strip()
    # 조사를 괄호로 병기하면("산스은(는)") 자동 생성 티가 나고, 폰트 이름은
    # 한글·라틴·숫자로 끝나는 것이 뒤섞여 있어 규칙으로 딱 떨어지지도 않는다.
    # ("Basic" 은 "베이직은", "Anton" 은 "안톤은", "Mint" 는 "민트는")
    # 그래서 조사가 필요 없는 문장으로 쓴다.
    lead = f"{name} — {maker}에서 배포하는 무료 폰트입니다."
    if summary:
        lead += f" {_esc(summary)}"
    parts.append(f"<p>{lead}</p>")

    # 기본 정보 — 폰트마다 값이 달라 이것만으로도 216개가 서로 구분된다.
    # 태그(분류)는 넣지 않는다: 화면에서 뺀 항목이라(font.html 주석 참고 —
    # "예전에는 이 자리에 카테고리 태그 알약이 깔렸는데") 여기 넣으면 사용자에게는
    # 없고 크롤러에게만 있는 텍스트가 된다.
    facts = [("제작사", maker), ("굵기", _esc(font.weights or ""))]
    parts.append(
        "<ul>" + "".join(f"<li><b>{k}</b> {v}</li>" for k, v in facts if v) + "</ul>"
    )

    # 큐레이터 코멘트 — 폰트픽이 직접 쓴 글. 구글이 요구하는
    # additional commentary 에 가장 정확히 대응하므로 위쪽에 둔다.
    intro = str(meta.get("intro") or "").strip()
    if intro:
        # 소개글은 빈 줄로 나뉜 여러 문단일 수 있다. 한 덩어리로 넣으면
        # 화면(font.html)과 문단 구성이 달라지므로 여기서도 같게 나눈다.
        paras = [p.strip() for p in re.split(r"\n\s*\n", intro) if p.strip()]
        body = "".join(f"<p>{_esc(' '.join(p.split()))}</p>" for p in paras)
        parts.append(
            "<section><h2>왜 골랐나요</h2>"
            f"{body}"
            "<p>— 폰트픽 큐레이션팀</p></section>"
        )

    # 라이선스 권한표 — 직접 조사한 값. 이 사이트의 가장 강한 고유 정보다.
    lic = meta.get("license") if isinstance(meta.get("license"), dict) else None
    if lic and lic.get("verified"):
        perms = lic.get("perms") if isinstance(lic.get("perms"), dict) else {}
        rows = [
            "<tr><th scope=\"row\">%s</th><td>%s</td><td>%s</td></tr>"
            % (_esc(label), _esc(scope),
               _esc(_PERM_TEXT.get(str(perms.get(key) or "").lower(), "확인 필요")))
            for key, label, scope in _PERM_LABELS
        ]
        rows.append(
            "<tr><th scope=\"row\">OFL</th><td>%s</td><td>%s</td></tr>"
            % (_esc(_OFL_SCOPE), _esc(_ofl_cell(perms)))
        )
        block = [f"<section><h2>{name} 라이선스</h2>"]
        if lic.get("name"):
            block.append(f"<p>{_esc(lic['name'])}</p>")
        block.append(
            "<table><thead><tr><th>카테고리</th><th>사용 범위</th>"
            "<th>허용 여부</th></tr></thead><tbody>"
            + "".join(rows) + "</tbody></table>"
        )
        note = str(lic.get("note") or "").strip()
        if note:
            # 줄바꿈이 들어 있는 원문이라 그대로 넣으면 한 덩어리로 뭉친다
            block.append(
                "".join(f"<p>{_esc(ln)}</p>" for ln in note.splitlines() if ln.strip())
            )
        if lic.get("url"):
            block.append(f'<p><a href="{_esc(lic["url"])}" rel="nofollow">저작권자 원문 확인</a></p>')
        block.append("</section>")
        parts.append("".join(block))

    # 어울리는 조합 — 페이지끼리 내부 링크가 생기는 자리이기도 하다.
    # 지금 크롤러는 폰트 페이지 사이를 오갈 링크를 하나도 못 본다.
    pairs = (
        db.query(FontPairing)
        .filter((FontPairing.title_font_id == font.id) | (FontPairing.body_font_id == font.id))
        .order_by(FontPairing.sort_order, FontPairing.id)
        .limit(8)
        .all()
    )
    if pairs:
        items = []
        for p in pairs:
            other = p.body_font if p.title_font_id == font.id else p.title_font
            if other is None:
                continue
            role = "제목" if p.title_font_id == font.id else "본문"
            items.append(
                f'<li><a href="/font/{other.id}">{_esc(other.name)}</a>'
                # 이 페이지의 폰트 이름은 바로 위 제목에 이미 있다. 여덟 줄에
                # 반복하면 조사 문제도 생기고 읽기도 지겹다.
                f" — {_esc(p.theme)}에서 {role}을 맡는 조합</li>"
            )
        if items:
            parts.append(
                f"<section><h2>{name} — 어울리는 폰트</h2>"
                "<ul>" + "".join(items) + "</ul></section>"
            )

    return f'<div id="fontSsr">{"".join(parts)}</div>'


def _font_hub_block(font: Font, db: Session) -> str:
    """이 폰트를 추천한 용도 허브 — 화면에 계속 보이는 섹션.

    #fontSsr 안에 있던 것을 떼어냈다. 그 블록은 JS가 뜨면 감추는데 화면 어디에도
    같은 내용이 없어서, 크롤러만 읽는 텍스트가 되고 있었다(블록의 27%).
    구글은 CSS로 숨긴 텍스트를 금지하므로 지우거나 보이게 해야 하는데,
    순위와 추천 이유는 사용자에게도 쓸모 있는 정보라 보이는 쪽을 택했다.
    """
    memberships = (
        db.query(UseCaseFont)
        .join(UseCase, UseCase.id == UseCaseFont.use_case_id)
        .filter(UseCaseFont.font_id == font.id, UseCase.is_active.is_(True))
        .order_by(UseCase.sort_order, UseCaseFont.rank)
        .all()
    )
    items = []
    for m in memberships:
        uc = m.use_case
        if uc is None:
            continue
        line = (f'<a href="/use/{_esc(uc.slug)}"><b>{_esc(uc.title)}</b></a>'
                f' <span class="hub-rank">{m.rank}위</span>')
        if (m.reason or "").strip():
            line += f" — {_esc(m.reason.strip())}"
        items.append(f"<li>{line}</li>")
    if not items:
        return ""
    return (
        '<section class="blk" id="hubSec">'
        f'<div class="sec-head"><h2>{_esc(font.name)} — 추천 용도</h2></div>'
        '<ul class="hub-list">' + "".join(items) + "</ul></section>"
    )


# 상업적 이용 — 검색하는 사람이 가장 먼저 묻는 것("OO체 상업용")이라 제목·설명에 넣는다
# (2026-10-04). 근거는 직접 조사한 라이선스 권한표뿐이다. 확인한 폰트에서 인쇄·웹·영상·
# 포장 넷이 모두 '사용 가능'일 때만 "상업적 이용 가능"이라고 쓴다. 하나라도 조건부·불가면
# 범위를 확인하라고 쓰고, 확인 전 폰트에는 아무 말도 하지 않는다 — 틀린 "가능"이 가장 나쁘다.
_COMMERCIAL_KEYS = ("print", "web", "video", "package")


def _commercial_status(font: Font):
    """'yes' | 'partial' | None(미확인)"""
    meta = font.meta if isinstance(font.meta, dict) else {}
    lic = meta.get("license") if isinstance(meta.get("license"), dict) else None
    if not lic or not lic.get("verified"):
        return None
    perms = lic.get("perms") if isinstance(lic.get("perms"), dict) else {}
    vals = [str(perms.get(k) or "").lower() for k in _COMMERCIAL_KEYS]
    return "yes" if all(v == "y" for v in vals) else "partial"


def _related_fonts(font: Font, db: Session) -> list:
    """같은 계열 10종(10/23 8 → 10, 한 칸씩 낮게 바꾸면서) — 태그가 겹친 수 → 좋아요 수 → 갤러리 순서. 서버 그림(_related_block)과
    화면 다시 그리기용 boot 자료(_font_boot_block 'related')가 같은 목록을 쓴다. 한 요청 안에서
    두 번 부르므로 font 객체에 붙여 둔다."""
    cached = getattr(font, "_ffp_related", None)
    if cached is not None:
        return cached
    tag_ids = [t.id for t in (font.tags or [])]
    rows = []
    if tag_ids:
        from sqlalchemy import func as _f
        rows = (
            db.query(Font)
            .join(FontTag, FontTag.font_id == Font.id)
            .filter(FontTag.tag_id.in_(tag_ids), Font.id != font.id)
            .group_by(Font.id)
            .order_by(_f.count(FontTag.tag_id).desc(), Font.like_count.desc(), Font.sort_order, Font.id)
            .limit(10)
            .all()
        )
    pins = _house_pins(font, db)
    if pins:
        pin_ids = {p.id for p in pins}
        rows = (pins + [r for r in rows if r.id not in pin_ids])[:10]
    try:
        font._ffp_related = rows
    except Exception:
        pass
    return rows


# 폰트픽이 직접 만든 폰트를 '같은 계열' 맨 앞에 (2026-11-13).
# 사용자님: 폰트픽916 출시를 알리고 싶은데 광고 칸은 늘리기 싫다 → 비슷한 장체 고딕의 상세페이지에서
# 보이게. 태그만으로는 916 처럼 새로 올라와 좋아요가 없는 폰트가 10위 안에 못 든다.
# 조건: 지금 폰트가 한글 고딕(아래 태그)이고 실측 폭(metric_w)이 _HOUSE_NARROW 이하인 '장체'일 때,
# 폰트픽이 만든 장체 고딕을 앞에 둔다. 11/13 기준 느좋체·하다 콘덴스드·프리젠테이션·동그라미재단·
# 굿네이버스 좋은이웃체·사월십육일체 약속·비트로 인스파이어체 7종. 손글씨 장체에는 넣지 않는다.
# 12/2 폰트픽916 제작사가 '폰트픽' → '(주)와이즈폰트' 로 바뀌어 제작사로 찾지 않고 id 로 고른다
# (와이즈폰트 손글씨들이 장체 고딕 칸에 끼지 않게).
_HOUSE_IDS = (1009,)
_HOUSE_NARROW = 0.80
_HOUSE_GOTHIC_TAGS = {"제목-본문용 고딕", "네모틀 고딕"}


def _house_pins(font: Font, db: Session) -> list:
    try:
        if font.is_english or font.id in _HOUSE_IDS:
            return []
        if font.metric_w is None or font.metric_w > _HOUSE_NARROW:
            return []
        if not ({t.name for t in (font.tags or [])} & _HOUSE_GOTHIC_TAGS):
            return []
        return (
            db.query(Font)
            .filter(Font.id.in_(_HOUSE_IDS), Font.has_file.is_(True), Font.id != font.id,
                    Font.metric_w.isnot(None), Font.metric_w <= _HOUSE_NARROW)
            .order_by(Font.id.desc())
            .limit(2)
            .all()
        )
    except Exception:  # noqa: BLE001 — 덤으로 붙이는 칸이라 실패해도 원래 목록을 낸다
        return []


def _related_block(font: Font, db: Session) -> str:
    """같은 계열 폰트 — 상세페이지 오른쪽 칸. 서버가 먼저 그린다 (2026-10-04).

    예전에는 JS(font.html fetchRelated)만 그렸다. 그러면 처음 받은 HTML 에는 링크가 없어서,
    스크립트를 돌리지 않는 크롤러는 폰트 페이지 사이의 길을 못 봤다(용도 허브에 든 폰트가
    527종 중 175종뿐이라 나머지 페이지는 갈 곳이 거의 없었다). 같은 목록을 여기서 미리 그리고,
    JS 는 뜨면 같은 목록을 그 폰트 모양으로 다시 그린다.

    규칙은 JS 와 같아야 한다: 태그가 하나라도 겹치는 폰트를 겹친 수 → 좋아요 수 → 갤러리
    순서로 10개. 둘이 다르면 화면이 뜨는 순간 목록이 바뀌어 보인다.

    (같은 날 처음에는 아래쪽에 '비슷한 모양의 무료폰트' 섹션을 따로 붙였다가, 오른쪽의 이
    칸과 겹친다는 지적(사용자님)을 받고 이 칸을 서버가 그리는 쪽으로 바꿨다.)
    """
    empty = ('<section class="blk side-card hidden" id="relatedSec">'
             '<div class="lbl">같은 계열 폰트</div><div class="rel-grid" id="relatedGrid"></div></section>')
    rows = _related_fonts(font, db)
    if not rows:
        return empty
    cards = "".join(
        f'<a class="rel-card" href="/font/{f.id}"><div class="rel-spec">{_esc(f.name)}</div></a>'
        for f in rows
    )
    return ('<section class="blk side-card" id="relatedSec">'
            '<div class="lbl">같은 계열 폰트</div>'
            f'<div class="rel-grid" id="relatedGrid">{cards}</div></section>')


def _webfont_block(font: Font) -> str:
    """'웹폰트로 쓰기' — 상세페이지 오른쪽 맨 위 (2026-10-06, 사용자님 제안).

    공식 배포처가 공개한 웹폰트 주소와 font-family 이름을 복사해 가게 한다. 주소는
    app/webfont_sources.py 표에서 온다(구글 폰트·네이버·제작사 CDN·제작자 저장소만, 눈누 제외).
    폰트픽 서버는 아무것도 내주지 않는다 — 화면에 주소와 출처만 적는다.

    라이선스를 확인했고 '임베딩'(웹사이트에 폰트 탑재)이 가능·조건부일 때만 그린다.
    표에 주소가 있어도 미확인·불가면 그리지 않는다 — 쓸 수 없는 폰트에 코드를 주면 안 된다.
    """
    from ..webfont_sources import WEBFONT_SOURCES

    src = WEBFONT_SOURCES.get(font.id)
    if not src:
        return ""
    meta = font.meta if isinstance(font.meta, dict) else {}
    lic = meta.get("license") if isinstance(meta.get("license"), dict) else {}
    perms = lic.get("perms") if isinstance(lic.get("perms"), dict) else {}
    embed = str(perms.get("embed") or "").lower()
    if not lic.get("verified") or embed not in ("y", "c"):
        return ""

    def step(cap: str, part: str, code: str) -> str:
        return ('<div class="wf-step">'
                f'<div class="wf-cap"><span>{cap}</span>'
                f'<button type="button" class="wf-copy" data-part="{part}">복사</button></div>'
                f'<pre class="wf-code">{_esc(code)}</pre></div>')

    family = f"font-family: '{src['family']}', {src.get('generic') or 'sans-serif'};"
    if src.get("css"):
        first = step("① HTML &lt;head&gt; 안에", "link", f'<link rel="stylesheet" href="{src["css"]}">')
    else:
        first = step("① CSS 맨 위에", "fontface", src["fontface"])
    parts = [
        f'<section class="blk side-card wf-card" id="webfontSec" data-font-id="{font.id}">',
        '<div class="lbl">웹폰트로 쓰기</div>',
        '<p class="wf-lead">파일을 받지 않고 내 사이트에 바로 쓰는 공식 주소예요.</p>',
        first,
        step("② CSS 에서 이 이름으로", "family", family),
    ]
    if src.get("weights_by_name"):
        names = " · ".join(f"<code>{_esc(n)}</code>" for n in src["weights_by_name"])
        parts.append(f'<p class="wf-note">굵기는 이름을 바꿔 써요: {names}</p>')
    if src.get("note"):
        parts.append(f'<p class="wf-note">{_esc(src["note"])}</p>')
    if embed == "c":
        parts.append('<p class="wf-cond">임베딩은 <b>조건부 허용</b>이에요. '
                     '아래 라이선스 표의 조건을 확인한 뒤 쓰세요.</p>')
    def link(text: str) -> str:
        return (f'<a href="{_esc(src["src"])}" target="_blank" rel="noopener nofollow">{_esc(text)}</a>'
                if src.get("src") else f"<b>{_esc(text)}</b>")

    if src.get("origin"):
        # jsDelivr 로 받는 폰트 — 전해 주는 곳(CDN)과 파일을 올린 제작자의 저장소를 나눠 적는다.
        # 한 줄('jsDelivr · 제작자 GitHub')로 쓰면 '제작자가 GitHub'으로 읽힌다(사용자님 지적).
        parts.append(f'<p class="wf-src">제공 <b>{_esc(src["provider"])}</b><br>'
                     f'원본 제작자 공식 저장소 {link(src["origin"])}</p></section>')
    else:
        parts.append(f'<p class="wf-src">제공 {link(src["provider"])}</p></section>')
    return "".join(parts)


def _font_detail_meta(font: Font) -> dict:
    """폰트 상세페이지(/font/{id})용 title/description/keywords/url/og_image 생성"""
    name = font.name
    maker = font.maker or ""
    tags = [t.name for t in font.tags] if font.tags else []
    intro = ""
    summary = ""
    if font.meta and isinstance(font.meta, dict):
        intro = str(font.meta.get("intro") or "").strip()
        summary = str(font.meta.get("summary") or "").strip()

    status = _commercial_status(font)
    _lic = (font.meta or {}).get("license") if isinstance(font.meta, dict) else None
    perms = _lic.get("perms") if isinstance(_lic, dict) and isinstance(_lic.get("perms"), dict) else {}
    if status == "yes":
        title = f"{name} 무료폰트 다운로드 · 상업적 이용 가능 | 폰트픽"
        uses = "인쇄·웹·영상" + ("·로고" if str(perms.get("bici") or "").lower() == "y" else "")
        lead = f"{name} 무료 다운로드, 상업적 이용 가능({uses})."
    elif status == "partial":
        title = f"{name} 무료폰트 다운로드 · 상업용 사용 범위 | 폰트픽"
        lead = f"{name} 무료 다운로드. 상업적 이용 범위는 라이선스 표에서 확인하세요."
    else:
        title = f"{name} 무료폰트 다운로드 - 어울리는 폰트 조합까지 | 폰트픽"
        lead = ""
    # meta description — 검색결과에 뜨는 자리라 길이를 맞춰야 한다.
    #   · 너무 길면 잘린다. 소개글(본문용, 500자 이상)을 그대로 쓰면 안 된다.
    #   · 너무 짧아도 손해다. 한 줄 요약만 쓰면 20자 안팎이라 스니펫이 빈다.
    # 그래서 한 줄 요약으로 시작하고, 모자라는 만큼 소개글 첫 문단을 문장
    # 단위로 이어 붙여 120~155자를 채운다.
    TARGET, HARD_MAX = 120, 155
    DESC_MAX = HARD_MAX
    if lead:
        # 앞머리(무료 다운로드·상업적 이용)만큼 소개에 쓸 몫을 줄인다 — 문장 중간에서 잘리지 않게.
        TARGET, HARD_MAX = max(50, TARGET - len(lead) - 1), HARD_MAX - len(lead) - 1
    first_para = " ".join(re.split(r"\n\s*\n", intro)[0].split()) if intro else ""
    desc = " ".join(summary.split())
    if len(desc) < TARGET and first_para:
        # 숫자 사이의 점(2.0 · 3.0 · 0.60)은 문장 끝이 아니다. 예전 식은 거기서
        # 끊고 공백을 넣어 이어 붙여서 "2. 0으로" 가 검색 설명에 그대로 나갔다
        # (2026-09 확인 당시 8종 — 세방고딕 2.0 · 하나체 · 서울알림체 …).
        for sent in re.findall(r"(?:\d\.\d|[^.!?])+[.!?]*", first_para):
            sent = sent.strip()
            if not sent or sent in desc:
                continue
            # 한 줄 요약은 마침표 없이 쓰여 있어 소개와 붙으면 한 문장처럼 읽혔다 — 사이에 마침표.
            joiner = " " if desc[-1:] in ".!?…" else ". "
            cand = f"{desc}{joiner}{sent}".strip() if desc else sent
            if len(cand) > HARD_MAX:
                break
            desc = cand
            if len(desc) >= TARGET:
                break
    if not desc:
        desc = (
            f"{name}({maker}) 무료 한글 폰트를 미리 써보고 다운로드하세요. "
            f"어울리는 폰트 조합까지 폰트픽에서 한 번에 확인할 수 있습니다."
        )
        desc = " ".join(desc.split())
    if lead:
        # 검색 의도 1순위(무료 다운로드·상업적 이용)를 맨 앞에 두고 소개를 잇는다.
        desc = f"{lead} {desc}".strip()
    if len(desc) > DESC_MAX:
        desc = desc[: DESC_MAX - 1].rstrip() + "…"
    keywords = ", ".join(
        [name, f"{name} 다운로드", f"{name} 상업용", "무료폰트", "무료 한글 폰트", maker] + tags[:4]
    )
    url = f"{BASE_URL}/font/{font.id}"
    og_image = f"{BASE_URL}/api/fonts/{font.id}/og-image.png"
    return {
        "title": title, "desc": desc, "keywords": keywords,
        "url": url, "og_image": og_image, "name": name, "maker": maker, "tags": tags,
    }


def _replace_meta_for_font_detail(html: str, font: Font) -> str:
    """font.html의 {{FFP_*}} 마커를 폰트별 실제 값으로 치환"""
    m = _font_detail_meta(font)

    json_ld = _json.dumps({
        "@context": "https://schema.org",
        "@type": "WebPage",
        "name": m["title"],
        "description": m["desc"],
        "url": m["url"],
        "inLanguage": "ko",
        "isPartOf": {"@type": "WebSite", "name": "폰트픽", "url": BASE_URL},
        "primaryImageOfPage": {"@type": "ImageObject", "url": m["og_image"], "width": 1200, "height": 630},
        "mainEntity": {
            "@type": "CreativeWork",
            "name": m["name"],
            "creator": {"@type": "Organization", "name": m["maker"]},
            "keywords": ", ".join(m["tags"]),
            # 활용 예시 이미지가 있으면 대표 이미지와 함께 알린다. 구조화
            # 데이터에서 image 는 배열도 받으므로, 있는 것만 순서대로 넣는다.
            "image": _jsonld_images(font, m["og_image"]),
            "license": "https://scripts.sil.org/OFL",
        },
    }, ensure_ascii=False)
    json_ld_tag = f'<script type="application/ld+json" id="serverJsonLd">{json_ld}</script>'

    # 제목·설명은 <title> 말고도 og/twitter 속성 여러 곳에 들어간다.
    # 폰트 이름이나 소개문에 따옴표가 하나만 섞여도 <head>가 깨지므로
    # 어드민에서 무엇이 들어오든 이스케이프해서 넣는다.
    html = html.replace("{{FFP_TITLE}}", _esc(m["title"]))
    html = html.replace("{{FFP_DESC}}", _esc(m["desc"]))
    html = html.replace("{{FFP_KEYWORDS}}", _esc(m["keywords"]))
    html = html.replace("{{FFP_CANONICAL}}", m["url"])
    html = html.replace("{{FFP_OG_IMAGE}}", m["og_image"])
    html = html.replace("{{FFP_JSONLD}}", json_ld_tag)
    for k, v in _sample_markers(font).items():
        html = html.replace(k, v)

    return html


@router.get("/font/{font_id}", response_class=HTMLResponse)
def font_detail_page(font_id: int, request: Request, db: Session = Depends(get_db)):
    font = db.query(Font).filter(Font.id == font_id).first()
    if font is None:
        return not_found_page()

    # 실시간 인기 순위의 근거. 봇과 새로고침은 여기서 걸러진다
    # (app/font_views.py). 지표 때문에 페이지가 안 뜨면 본말이 뒤집히므로
    # 무슨 일이 있어도 삼킨다.
    try:
        from ..font_views import record_view
        record_view(request, font.id, db)
    except Exception:
        pass
    html = _load_font_page()
    # 상세페이지는 nav 항목 중 활성 표시할 게 없음. 하단 앵커 광고는 켠다(홈과 여기만).
    # /font/{id}/design 은 같은 파일이지만 켜지 않는다 — 텍스트 디자인 창이 곧바로
    # 열리는 주소라, 들어오자마자 광고가 그 창 밑을 차지해 작업 자리를 줄인다.
    html = inject_header(html, "", anchor=True)
    html = _replace_meta_for_font_detail(html, font)
    # 본문 서버 렌더링 — 옛 <noscript> 두 줄을 대신한다. 자세한 이유는
    # _font_ssr_block 주석 참조.
    return HTMLResponse(_fill_font_markers(html, font, db))


# ── 홈 주소는 하나로 ─────────────────────────────────────────────
#
# 2026-09-21 네이버를 보니 홈이 `/` 가 아니라 `/?v=3` 으로 색인돼 있었다
# (옛 co.kr 홈은 `/?gad_source=1&gad_campaignid=…`). canonical 은 `/` 를
# 가리키지만 네이버는 그걸 참고만 한다. 그래서 "폰트픽"으로 찾으면 홈은 안 나오고
# 상세페이지만 나왔다. `?v=3` 은 우리 코드 어디에도 없는 꼬리다 — 예전에 어딘가
# 걸렸던 링크로 들어온 것이다.
#
# 홈이 쓰지 않는 꼬리는 떼고 `/` 로 301 을 보낸다. 대신 아래는 남긴다:
#   license  상세페이지 [라이선스 보기] 가 여는 요약표 (static/index.html)
#   _r       옛 도메인 301 고리를 끊는 표시. 떼면 고리가 되살아난다
#            (app/main.py _legacy_redirect)
#   광고·분석 꼬리  떼면 광고 성과와 유입 경로가 끊긴다. 이 주소들은 canonical 에 맡긴다
#
# /index.html 도 같은 홈이라 `/` 로 보낸다.
# no-store 를 붙이는 것은 옛 주소 301 과 같은 이유다 — 브라우저가 301 을 무기한
# 기억하면, 나중에 꼬리를 쓰게 됐을 때 되돌릴 수가 없다.
_HOME_KEEP = {"license", "_r"}
_TRACKING_KEYS = {
    "gclid", "gad_source", "gad_campaignid", "gbraid", "wbraid", "dclid",   # 구글 광고
    "_gl", "_ga",                                                          # 구글 애널리틱스
    "fbclid", "msclkid", "NaPm",                                           # 메타·빙·네이버 광고
}
_TRACKING_PREFIXES = ("utm_", "n_")     # n_media · n_query … = 네이버 검색광고


def _home_param_ok(key: str) -> bool:
    return (key in _HOME_KEEP or key in _TRACKING_KEYS
            or key.startswith(_TRACKING_PREFIXES))


@router.get("/", response_class=HTMLResponse)
@router.get("/index.html", response_class=HTMLResponse)
def home_page(request: Request, db: Session = Depends(get_db)):
    """홈 — 서버가 공유 헤더를 주입해서 응답 (헤더 단일 소스화)

    + 용도 허브와 전체 폰트 목록을 본문 HTML로 심는다(_home_ssr_block).
      갤러리와 허브 그리드가 모두 JS로 그려져서, 서버 응답만 보면 헤더·푸터밖에
      없던 것을 메운다.
    """
    params = request.query_params.multi_items()
    kept = [(k, v) for k, v in params if _home_param_ok(k)]
    if request.url.path != "/" or len(kept) != len(params):
        target = "/" + ("?" + urlencode(kept) if kept else "")
        response = RedirectResponse(target, status_code=301)
        response.headers["Cache-Control"] = "no-store"
        return response

    html = _load_index()
    html = inject_header(html, "home", anchor=True)   # 하단 앵커 광고 — 홈·전체 폰트·상세
    # 2026-09-22 메인 개편: 본문은 용도별 추천 4종 섹션(서버 렌더). 옛 갤러리와
    # 숨긴 목록(_home_ssr_block)은 /fonts 로 갔다.
    # 섹션 자료는 순수 dict 라 캐시해도 세션과 무관하다. 폰트·용도를 고치면
    # 판이 올라 바로 새로 만들고, 인기 배지(조회수 기반)는 5분 안에 따라온다.
    sections = content_cache.get("home:sections", ttl=300,
                                 build=lambda: _home_sections_data(db))
    from .banners import roll_items
    html = html.replace("{{FFP_HOME_SECTIONS}}", render_home_sections(sections, roll_items(db, "home")), 1)
    html = html.replace("{{FFP_HOME_FONTS}}", home_fonts_json(sections), 1)
    return HTMLResponse(html)


@router.get("/fonts", response_class=HTMLResponse)
def fonts_page(db: Session = Depends(get_db)):
    """전체 무료폰트 보기 — static/fonts.html (2026-09-22 메인 개편으로 홈에서 분리)

    옛 홈의 갤러리(태그 필터·한 줄/격자 보기·검색·첫 칸 광고)가 통째로 이리
    옮겨 왔고, 홈은 용도별 추천으로 바뀌었다. 서버가 채우는 목록(용도 링크 +
    전체 폰트)도 이 페이지의 본문이다 — 같은 목록이 홈에도 실리면 중복 콘텐츠다.

    하단 앵커 광고는 갤러리를 따라온다(홈·상세와 같은 anchor=True).
    """
    html = FONTS_PAGE_PATH.read_text(encoding="utf-8")
    html = inject_header(html, "fonts", anchor=True)
    ssr = content_cache.get("fonts:ssr", ttl=300, build=lambda: _home_ssr_block(db))
    html = html.replace("{{FFP_HOME_SSR}}", ssr, 1)
    from .banners import roll_items   # 목록 위 배너 — 관리자 '배너 관리' 탭이 정한다(11/10)
    html = html.replace("{{FFP_TDTD_ADS}}", roll_items(db, "fonts"), 1)
    return HTMLResponse(html)


# [이동 2026-08] 소개 페이지는 매거진 첫 글이 되었다.
# /about.html 301 은 magazine.py 가 맡는다 (그쪽이 먼저 등록된다).


@router.get("/faq.html", response_class=HTMLResponse)
def faq_page():
    """자주 묻는 질문 페이지 — 서버가 공유 헤더를 주입해서 응답"""
    html = (STATIC_DIR / "faq.html").read_text(encoding="utf-8")
    return HTMLResponse(inject_header(html, "faq"))


# 게시판에 답변 글이 이만큼은 쌓여야 색인시킨다. 아래면 noindex 로 내보낸다.
#
# 질문 수가 아니라 '답변 수'로 세는 이유: 이 게시판의 질문은 대부분 사진 한 장이고
# 글이 없다(실측 28건 중 글이 있는 질문은 9건, 합쳐서 95자). 읽을 값이 있는 글은
# 답변 쪽에 있다(20건, 1,328자). 질문 수로 세면 사진만 잔뜩 쌓인 빈 페이지도
# 색인 대상이 된다.
FIND_FONT_INDEX_MIN = 3


def _find_font_ssr(db: Session) -> str:
    """'폰트 찾기' 게시판을 서버가 글로도 내보낸다.

    이 게시판은 목록도 답변도 전부 JS가 그린다. 그래서 답변 글이 1,300자 넘게
    쌓여 있는데도 크롤러가 이 URL 에서 읽는 고유 본문은 168자였다(실측).
    index.html 을 그대로 쓰는 URL 이라 홈과 원문 HTML 이 96% 같았고, 검색엔진
    입장에서는 '홈의 복사본인데 내용은 없는 페이지'로 보였다.

    담는 것은 글뿐이다. 이용자가 올린 사진은 넣지 않는다 — 남의 디자인을 찍어
    올린 것이 대부분이라 검색 이미지에 실릴 이유가 없다.

    화면에 없는 것을 크롤러에게만 주지 않는다. 여기 담는 질문 글과 답변은
    사람이 보는 화면에도 그대로 나오는 것들이고, 없는 항목을 지어내지 않으려고
    글이 하나도 없는 질문(사진만 올라온 것)은 아예 건너뛴다.

    id 는 findSsr 다. static/find-font.html 의 JS 가 목록을 그리기 전에 감추고,
    목록을 못 불러오면 되살린다(2026-09-22 페이지를 떼어 내기 전에는 index.html 의
    homeSsr 을 빌려 썼다).
    """
    try:
        subs = (db.query(FontSubmission)
                .order_by(FontSubmission.created_at.desc())
                .limit(50).all())
    except Exception:
        return ""

    rows = []
    for sb in subs:
        q = " ".join(x.strip() for x in ((sb.font_name or ""), (sb.content or ""))
                     if x and x.strip())
        answers = [(a.content or "").strip() for a in (sb.answers or [])
                   if (a.content or "").strip()]
        if not q and not answers:
            continue
        line = "<li>"
        if q:
            line += f"<b>{_esc(q)}</b> "
        if sb.created_at:
            line += f"<span>{sb.created_at.strftime('%Y-%m-%d')}</span>"
        for a in answers:
            line += f"<p>{_esc(a)}</p>"
        rows.append(line + "</li>")

    if not rows:
        return ""
    return ('<div id="findSsr"><section><h2>폰트 찾기 — 질문과 답변</h2>'
            '<ul>' + "".join(rows) + "</ul></section></div>")


@router.get("/find-font", response_class=HTMLResponse)
def find_font_page(db: Session = Depends(get_db)):
    """폰트 찾기 페이지 — static/find-font.html (2026-09-22 index.html 에서 떼어 냄)

    예전에는 index.html 을 그대로 쓰면서 title·description·canonical·og 를 정규식으로
    갈아 끼우고, 홈의 h1 과 이 화면의 h2 를 맞바꿔 주제를 맞췄다. 이제 페이지가 따로
    있어 그 값들이 파일에 바로 적혀 있다. 여기서 하는 일은 헤더를 넣고 게시판 글을
    서버에서 채우고, 답변이 모자라면 색인에서 빼는 것뿐이다.
    """
    html = FIND_FONT_PATH.read_text(encoding="utf-8")
    html = inject_header(html, "findfont")
    # 담을 글이 없으면 빈 문자열이 들어간다 — 마커를 남기면 글자 그대로 보인다.
    html = html.replace("{{FFP_FIND_SSR}}", _find_font_ssr(db), 1)

    # 읽을 글이 거의 없으면 색인에서 뺀다.
    #
    # title 과 description 은 "다른 사용자들이 답변해드려요"라고 약속한다. 답변이
    # 없는 상태로 색인에 남으면 약속만 있고 내용이 없는 페이지가 된다.
    #
    # 아예 막지 않고 답변 수로 판단하는 이유는, 게시판이 채워지면 사람이 다시
    # 손대지 않아도 저절로 색인 대상이 되게 하기 위해서다. follow 는 남겨
    # 이 페이지를 거쳐 가는 링크는 그대로 따라가게 둔다.
    try:
        n_a = db.query(SubmissionAnswer).count()
    except Exception:
        n_a = 0
    if n_a < FIND_FONT_INDEX_MIN:
        html = re.sub(r'(<meta name="robots" content=")[^"]*(")',
                      r"\g<1>noindex, follow\g<2>", html, count=1)
    return HTMLResponse(html)


# ── 폰트 조합 찾기 (/font-pair) ─────────────────────────────────────
#
# 상세페이지의 조합 모달을 대신하는 독립 페이지. 모달은 URL이 없어 공유도
# 색인도 안 됐다.
#
# 헤더 메뉴에는 아직 넣지 않는다 — 화면이 자리를 잡을 때까지 주소로만 들어간다.
# 사이트맵에도 그때 함께 넣는다(미완성 페이지를 검색엔진에 먼저 알릴 이유가 없다).

def _pair_guide_block(db: Session) -> str:
    """캔버스 아래 안내 글 — 화면에도 그대로 보이는 자리다.

    이 페이지는 화면을 전부 JS가 그려서, 크롤러가 읽는 본문이 메뉴 이름뿐이었다
    (실측 346자, 대부분 헤더·푸터). 광고가 붙은 페이지가 그 상태면 저가치
    콘텐츠로 읽힌다. 감춰 두고 크롤러에게만 보여주는 것은 위반이므로 사람이
    읽어도 쓸모 있는 글로 둔다.

    설명은 지어내지 않는다 — SHAPES 가 이미 계열마다 desc 를 갖고 있고, 화면 위
    칩은 고른 하나의 desc 만 보여준다. 나머지를 펼치는 것이 이 블록이 하는 일이다.
    """
    from ..pair_specimens import SHAPES
    from ..font_pair_engine import top_fonts_for

    cells = []
    for c in SHAPES:
        t = ""

        # 그 계열에서 제목으로 잘 맞는 폰트를 링크로 건다.
        #
        # 왜 넣나: 이 페이지는 조합 결과를 전부 JS가, 그것도 무작위로 그린다.
        # 그래서 서버가 내려주는 HTML 에는 폰트 이름도 /font/ 링크도 하나도
        # 없었다 — 조합을 추천하는 페이지인데 크롤러는 어떤 폰트를 추천하는지
        # 알 수 없었고, 상세페이지로 가는 길도 없었다.
        #
        # 무작위 조합을 그대로 심지 않는 이유는 두 가지다. 새로고침마다 내용이
        # 바뀌면 크롤러가 볼 때마다 다른 페이지가 되고, 화면과도 어긋난다.
        # top_fonts_for 는 점수순이라 같은 입력에 늘 같은 답을 준다.
        picks = top_fonts_for(db, c["key"], 5)
        links = ""
        if picks:
            links = ('<span class="fp-guide-picks">%s</span>'
                     % " · ".join('<a href="/font/%d">%s</a>' % (f.id, _esc(f.name))
                                  for f in picks))

        cells.append(
            '<div class="fp-guide-cell"><h3>%s</h3><p>%s</p>%s%s</div>'
            % (_esc(c["label"]), _esc(c["desc"]), t, links)
        )

    # 제목 바로 밑 광고 칸(2026-09-17 사용자가 정한 자리). 번호가 없으면 칸을 안 그린다.
    # 채우는 일은 공유 헤더의 ffpLazyAds 가 한다 (app/header.py).
    from ..header import AD_SLOTS
    ad = ('<div class="ffp-ad fp-guide-ad" data-ad-key="pair" data-ad-format="auto">'
          '<span class="ffp-ad-lbl">광고</span></div>') if AD_SLOTS.get("pair") else ""

    return (
        '<section class="fp-guide">'
        "<h1>폰트 조합 찾기 — 글자 모양부터 고르세요</h1>"
        + ad +
        '<p class="lead">글자의 <b>모양</b>부터 고르세요. 고딕을 고르면 고딕 제목에 '
        "어울리는 본문이 붙습니다. 붙는 폰트는 <b>둘</b>뿐입니다 — 제목과 본문의 "
        "관계만 보면 짝이 맞는지 바로 읽히기 때문입니다. 고딕·명조 제목에는 본문도 "
        "고딕·명조가 붙습니다. 손글씨·귀여운과 디스플레이 제목에는 또박또박 쓴 "
        "손글씨와 둥근 계열까지 본문 후보를 넓힙니다 — 개성 있는 제목을 고른 자리에 "
        "늘 같은 고딕만 붙는 것도 답은 아니기 때문입니다. 다만 흘려 쓴 캘리그라피와 "
        "장식체는 어느 자리에서도 문단에 깔지 않습니다. 작게 쌓으면 글자가 엉겨 "
        "읽히지 않습니다. 네 계열이 각각 어떤 글자인지 아래에 적었습니다.</p>"
        '<div class="fp-guide-grid">' + "".join(cells) + "</div>"
        '<div class="fp-guide-note">'
        "<h3>조합이 어긋나는 흔한 경우</h3>"
        "<ul>"
        "<li><b>제목과 본문의 굵기 차이가 모자랄 때.</b> 둘 다 700이면 어느 쪽을 "
        "먼저 읽어야 할지 알 수 없습니다. 제목을 올리기보다 본문을 400이나 300으로 "
        "내리는 편이 대개 낫습니다.</li>"
        "<li><b>개성이 강한 서체를 둘 이상 쓸 때.</b> 손글씨나 장식체는 한 자리에만 "
        "두고 나머지는 받쳐 주는 역할로 두세요.</li>"
        "<li><b>본문에 제목용 서체를 쓸 때.</b> 획이 굵고 자간이 좁은 서체는 크게 쓸 때 "
        "좋지만, 작게 여러 줄을 쌓으면 글자가 서로 붙어 읽기 어렵습니다.</li>"
        "<li><b>영문 폰트에 한글을 얹을 때.</b> 한글 글리프가 없으면 대체 서체로 "
        "떨어져서, 고른 폰트와 전혀 다른 모양이 나옵니다.</li>"
        "</ul>"
        "</div>"
        "</section>"
    )


def _pair_ssr_block(db: Session) -> str:
    """오른쪽 칸 아래 사용팁 — 화면에도 그대로 보이는 자리다.

    통째로 없애지는 않는다. 이 페이지는 JS로 그려져서 이 블록이 빠지면 크롤러가
    읽는 본문이 메뉴·버튼 이름뿐이 된다. 감춰 두고 크롤러에게만 보여주는 것은
    위반이므로, 사람이 읽어도 쓸모 있는 문장으로 둔다.

    화면이 이미 말하고 있는 것("고른 자리의 틀에 조합을 앉힌다")은 적지
    않는다. 보면 아는 것을 글로 다시 설명하면 읽지 않게 된다. 눌러 보기 전에는
    모르는 것만 남긴다.
    """
    return (
        '<section class="fp-about">'
        "<h2>사용팁</h2>"
        "<ul>"
        "<li>마음에 드는 폰트는 <b>자물쇠</b>로 잠그세요. 새로고침해도 그대로 있습니다.</li>"
        "<li><b>문구</b>를 눌러 직접 고쳐 쓸 수 있습니다.</li>"
        "<li><b>폰트 이름</b>을 클릭하면 다운로드 및 라이선스를 확인할 수 있습니다.</li>"
        "<li><b>조합 점수</b>는 굵기 위계 · 글자 결 · 본문 읽기 세 가지를 실측값으로 "
        "잰 값입니다. 취향까지 재지는 못하니, 낮게 나와도 마음에 들면 그게 맞습니다.</li>"
        "</ul>"
        "</section>"
        # 사용팁 상자 밖에 둔다. 상자는 남는 자리만 차지하고 넘치면 잘라 내므로
        # 안에 넣으면 이 줄이 제일 먼저 잘려 나간다 — 실제로 그랬다.
        # 소개 글을 복사해 오면 같은 글이 두 주소에 앉아 중복 콘텐츠가 되므로
        # 링크만 걸어 크롤러에게 나가는 길을 주고, 사람에게는 다음 읽을거리를 준다.
        '<p class="fp-more">더 읽을거리 → '
        '<a href="/magazine">매거진</a></p>'

    )


@router.get("/font-pair", response_class=HTMLResponse)
def font_pair_page(request: Request, db: Session = Depends(get_db)):
    # 어드민 통계용. 상세페이지와 같은 규칙으로 세고(봇·새로고침 거르기),
    # 무슨 일이 있어도 페이지 렌더를 막지 않는다.
    try:
        from ..font_views import record_page
        record_page(request, "pair", "", db)
    except Exception:
        pass
    html = (STATIC_DIR / "font-pair.html").read_text(encoding="utf-8")
    html = inject_header(html, "fontpair")   # 헤더에서 이 메뉴에 활성 표시
    html = html.replace("{{FFP_PAIR_SSR}}", _pair_ssr_block(db), 1)
    html = html.replace("{{FFP_PAIR_GUIDE}}", _pair_guide_block(db), 1)

    # 칩 아래 설명 한 줄. JS가 카테고리를 바꿀 때마다 갈아끼우지만, 첫 줄은
    # 서버가 박아 넣는다 — 안 그러면 로드 직후 한 줄이 비었다가 채워지고,
    # 크롤러에게는 끝내 안 보인다. 주소의 cat= 을 그대로 따른다.
    from ..pair_specimens import get_shape
    html = html.replace(
        "{{FFP_PAIR_DESC}}",
        get_shape(request.query_params.get("shape")
                  or request.query_params.get("cat"))["desc"], 1)

    title = "폰트 조합 찾기 - 제목·본문 폰트 짝 맞추기 | 폰트픽"
    desc = ("고딕·명조·손글씨·디스플레이 중 글자 모양을 고르면 제목에 어울리는 "
            "본문 폰트를 붙여 보여드립니다. 무료 한글 폰트 두 벌을 한 화면에서 "
            "맞춰 보고, 마음에 드는 쪽은 잠그거나 위아래를 바꿔 볼 수 있습니다.")
    url = f"{BASE_URL}/font-pair"

    html = re.sub(r"<title>.*?</title>", f"<title>{title}</title>",
                  html, count=1, flags=re.S)
    html = re.sub(r'(<meta name="description" content=")[^"]*(")',
                  rf"\g<1>{desc}\g<2>", html, count=1)
    html = re.sub(r'(<link rel="canonical" href=")[^"]*(")',
                  rf"\g<1>{url}\g<2>", html, count=1)
    html = re.sub(r'(<meta property="og:title" content=")[^"]*(")',
                  rf"\g<1>{title}\g<2>", html, count=1)
    html = re.sub(r'(<meta property="og:description" content=")[^"]*(")',
                  rf"\g<1>{desc}\g<2>", html, count=1)
    html = re.sub(r'(<meta property="og:url" content=")[^"]*(")',
                  rf"\g<1>{url}\g<2>", html, count=1)
    # 트위터 카드도 같은 값을 쓴다. og 태그를 이름으로 하나씩 찾아 바꾸는
    # 방식이라, 여기 안 적으면 마커가 그대로 남는다 — 실제로 남아 있었다.
    html = re.sub(r'(<meta name="twitter:title" content=")[^"]*(")',
                  rf"\g<1>{title}\g<2>", html, count=1)
    html = re.sub(r'(<meta name="twitter:description" content=")[^"]*(")',
                  rf"\g<1>{desc}\g<2>", html, count=1)

    # 구조화 데이터. 다른 세 페이지 유형(홈·상세·허브)에는 다 있는데 여기만
    # 없었다. 계열마다 추천 폰트를 묶은 목록이므로 CollectionPage + ItemList 로
    # 낸다 — 허브(/use/*)와 같은 모양이다.
    from ..pair_specimens import SHAPES
    from ..font_pair_engine import top_fonts_for
    items = []
    for c in SHAPES:
        picks = top_fonts_for(db, c["key"], 5)
        if not picks:
            continue
        items.append({
            "@type": "ListItem",
            "position": len(items) + 1,
            "name": c["label"],
            "item": {
                "@type": "ItemList",
                "name": f'{c["label"]} 추천 폰트',
                "itemListElement": [
                    {"@type": "ListItem", "position": i + 1, "name": f.name,
                     "url": f"{BASE_URL}/font/{f.id}"}
                    for i, f in enumerate(picks)
                ],
            },
        })
    pair_ld = _json.dumps({
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": title,
        "description": desc,
        "url": url,
        "inLanguage": "ko",
        "isPartOf": {"@type": "WebSite", "name": "폰트픽", "url": BASE_URL},
        "mainEntity": {"@type": "ItemList", "itemListElement": items},
    }, ensure_ascii=False)
    html = html.replace(
        "{{FFP_PAIR_JSONLD}}",
        f'<script type="application/ld+json">{pair_ld}</script>', 1)
    return HTMLResponse(html)
