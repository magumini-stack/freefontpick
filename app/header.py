"""공유 헤더 — 사이트 전체가 이 파일 하나로만 헤더를 만든다.

헤더를 고칠 일이 있으면 이 파일과 static/header.css 두 곳만 고치면
index.html / about.html / faq.html / font.html / find-font 전 페이지에
동시에, 완전히 동일하게 반영된다. 페이지마다 헤더 마크업을 복사해서
관리하던 예전 방식(각자 조금씩 어긋나던 근본 원인)을 없애기 위함.

각 페이지의 static/*.html 파일에는 헤더가 있던 자리에
<!--FFP_HEADER--> 마커만 남아있고, 요청이 들어올 때 이 모듈의
render_header()가 만든 실제 HTML로 서버가 치환해서 응답한다.

푸터도 같은 방식이다(<!--FFP_FOOTER-->, render_footer). 2026-08 까지는
푸터가 index.html 안에만 있어서 상세페이지·조합 페이지에는 아예 없었다.

사이트 주소({{FFP_ORIGIN}})도 여기서 채운다 — inject_header 주석 참고.
"""
import json

from .logo_svg import LOGO_SVG
from .site import SITE_URL, ORIGIN_MARKER

# (내부 key, 링크, 표시 텍스트, 데스크톱용 id, 모바일용 id) — 순서가 곧 메뉴 노출 순서
# id는 index.html의 해시 라우팅(JS)이 #notice 뷰 전환 시
# 활성(active) 표시를 동적으로 토글하기 위해 특정 id를 필요로 해서 부여함.
# 다른 페이지(about/faq/font)에는 해당 JS가 없어 id가 있어도 그냥 무시됨 — 안전.
#
# 2026-09-22 메인 개편으로 메뉴를 다시 짰다.
#   전체 무료폰트 보기(/fonts) — 옛 홈 갤러리가 이 주소로 옮겨 갔다.
#   Apps — 글씨사진관·움짤공방 소개(tdtd.io/apps.html), 새 창.
#   About ▾ — 소개·공지사항·자주 묻는 질문·매거진을 한 묶음으로 접었다.
#     읽는 페이지 넷을 메뉴 한 줄에 늘어놓으면 '고르고 만드는' 항목이 묻힌다.
#
# 2026-10-16 사용자님 머리글 개편(시안 B): 맨 앞에 '추천폰트'(메인으로), '전체 무료폰트 보기'→'전체 무료폰트',
#   폰트 변환·GIF 생성기 자리 바꿈, [타닥타닥 구독] 단추는 뺐다. About 묶음은 메뉴줄에서 빼서
#   오른쪽 달(야간모드) 단추 옆 ☰ 더보기로 옮겼다(render_header 의 more-dd). 메뉴 아이콘은 header.css.
#   메인 라우트가 inject_header(html, "home") 로 부르므로 메인에서는 '추천폰트'에 활성 표시가 붙는다.
NAV_ITEMS = [
    ("home", "/", "추천폰트", None, None),
    ("fonts", "/fonts", "전체 무료폰트", None, None),
    # '폰트 찾기'는 별도 페이지다(static/find-font.html, 2026-09-22 index.html 에서
    # 떼어 냄). 어느 페이지에서든 평범한 링크로 /find-font 를 연다.
    ("findfont", "/find-font", "폰트 찾기", "findFontMenuLink", "mFindFontMenuLink"),
    ("fontpair", "/font-pair", "폰트 조합 찾기", None, None),
    # 추천 폰트 자판기(/font-vending, 2026-10-16) — 10/21 사용자님 "폰트 도구에서 꺼내 헤더에, 폰트 자판기로"
    ("vending", "/font-vending", "폰트 자판기", None, None),
    # '폰트 도구' 묶음 자리 — 펼침 안의 목록은 아래 TOOL_ITEMS (_tools_menu 가 그린다)
    ("tools", "", "폰트 도구", None, None),
    ("apps", "https://tdtd.io/apps.html", "Apps", None, None),
]

# '폰트 도구' 묶음 (2026-10-21) — 사용자님 "글자로 노는 앱을 제외하고 '폰트 도구' 메뉴를 만들어 그 안으로,
# GIF 생성기도 여기에" → "폰트 찾기·폰트 조합 찾기는 밖으로" → "추천 폰트 자판기도 꺼내 헤더에".
# 데스크톱은 마우스를 올리면 펼쳐지는 칸(아이콘·이름·한 줄 설명 — 메인 기능 칸과 같은 모양), 휴대폰은 소제목 아래 늘어놓는다.
# (키, 주소, 이름, 한 줄 설명, 아이콘 svg 속, NEW 표시)
# 키는 각 라우터가 inject_header(html, 키)로 넘기는 것과 같아야 활성 표시가 붙는다(gif·convert·tdesign).
TOOL_ITEMS = [
    ("tdesign", "/text-design", "텍스트 디자인", "썸네일·자막·스티커 글씨 바로 만들기",
     '<path d="M5 7V5h14v2"/><path d="M12 5v14"/><path d="M9 19h6"/>', True),
    # 폰트 변환(2026-10-06) — 파일을 브라우저 안에서 바꾸는 도구.
    ("convert", "/font-convert", "폰트 변환", "웹폰트 만들기 · OTF↔TTF",
     '<path d="M7 10h14l-4-4"/><path d="M17 14H3l4 4"/>', False),
    # 2026-08: 템플릿 목록(/gif/templates) 대신 편집기(/gif)로 바로 보낸다.
    ("gif", "/gif", "GIF 생성기", "움직이는 글씨 GIF·영상 만들기",
     '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M10 9.5v5l4.5-2.5z"/>', False),
]
TOOL_KEYS = {k for k, *_ in TOOL_ITEMS}

# About 묶음 — 데스크톱은 마우스를 올리면 펼쳐지는 메뉴, 모바일은 그냥 늘어놓는다.
# 이 안의 어느 페이지가 활성이면 'About' 글자에 활성 표시가 붙는다.
ABOUT_ITEMS = [
    ("about", "/about", "소개", None, None),
    ("notice", "/#notice", "공지사항", "noticeMenuLink", "mNoticeMenuLink"),
    ("faq", "/faq.html", "자주 묻는 질문", None, None),
    ("magazine", "/magazine", "매거진", None, None),
]
ABOUT_KEYS = {k for k, *_ in ABOUT_ITEMS}

# 새 창으로 여는 항목. GIF 생성기와 조합 찾기는 화면에서 뭔가를 맞춰 가는
# 자리라, 보던 페이지를 덮으면 뒤로 가기로 돌아왔을 때 맞춰 두었던 것이
# 사라진다. Apps 는 다른 사이트(tdtd.io)다.
_NEW_WINDOW = {"gif", "fontpair", "convert", "apps"}   # 폰트 변환도 파일을 올려 두고 작업하는 자리라 같다

# 메뉴 클릭 핸들러.
#
# closeMobileNav 는 index.html 에만 정의돼 있다. 다른 페이지에는 없어서
# 그냥 호출하면 오류가 나고 브라우저에 따라 링크 이동까지 막혀 죽은 메뉴가
# 된다 (공지사항 모바일 메뉴에 이미 있던 문제다). typeof 검사로 감싼다.
#
# '폰트 찾기'는 2026-09-17 부터 홈에서도 평범한 링크로 이동한다. 예전에는
# 홈에서만 페이지를 다시 읽지 않고 화면만 바꿨는데(navFindFont), 그러면
# 전면 광고(VIGNETTE_PATHS)가 뜰 기회가 없다 — 구글은 페이지를 옮길 때만 띄운다.
_JS_CLOSE = "if(typeof closeMobileNav==='function')closeMobileNav()"


def _nav_link(item, active: str, indent: str, mobile: bool, extra_cls=()) -> str:
    key, href, label, id_d, id_m = item
    # 클래스는 여러 개가 붙을 수 있으므로 목록으로 모아 한 번에 쓴다.
    classes = list(extra_cls)
    if key == active:
        classes.append("active")
    if key == "gif":
        # GIF 생성기는 메뉴에서 유일하게 '만드는' 기능이다. 실제 강조는
        # header.css의 .nav-gif가 담당한다.
        classes.append("nav-gif")
    cls = f' class="{" ".join(classes)}"' if classes else ""
    elid = id_m if mobile else id_d
    id_attr = f' id="{elid}"' if elid else ""
    # noopener 는 새 창이 window.opener로 원래 탭을 건드리지 못하게 막고,
    # 브라우저가 두 탭을 다른 프로세스로 띄우게 한다. noreferrer 는 뺐다 —
    # 같은 사이트 안이라 감출 것이 없고, 구글 전면 광고는 '같은 사이트의
    # 페이지를 새 탭으로 열었을 때'도 띄우는데 출처를 지우면 그걸 못 알아본다.
    target = ' target="_blank" rel="noopener"' if key in _NEW_WINDOW else ""
    onclick = ""
    if mobile and key == "notice":
        onclick = f' onclick="{_JS_CLOSE}"'
    return f'{indent}<a href="{href}"{id_attr}{cls}{target}{onclick}>{label}</a>'


def _tools_menu(active: str, indent: str) -> str:
    """데스크톱 '폰트 도구' 펼침 (header.css .tools-dd — :focus-within 이라 스크립트가 없다)."""
    rows = []
    for key, href, label, desc, ico, new in TOOL_ITEMS:
        cls = f"tm-{key}" + (" active" if key == active else "")
        target = ' target="_blank" rel="noopener"' if key in _NEW_WINDOW else ""
        badge = ' <span class="tm-new">NEW</span>' if new else ""
        rows.append(f'<a class="{cls}" href="{href}"{target}><span class="tm-ico" aria-hidden="true"><svg viewBox="0 0 24 24">{ico}</svg></span>'
                    f'<span class="tm-txt"><span class="tm-t">{label}{badge}</span><span class="tm-d">{desc}</span></span></a>')
    on = " active" if active in TOOL_KEYS else ""
    return (f'{indent}<div class="tools-dd"><button type="button" class="tools-btn{on}" aria-haspopup="true">폰트 도구'
            '<svg class="tb-car" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg></button>'
            f'<div class="tools-menu">{"".join(rows)}</div></div>')


def _tools_mobile(active: str, indent: str) -> str:
    """휴대폰 펼침 메뉴의 '폰트 도구' — 소제목 아래 한 칸 들여 늘어놓는다(GIF 생성기는 무지개 글씨 그대로)."""
    lines = [f'{indent}<div class="m-group">폰트 도구</div>']
    for key, href, label, *_ in TOOL_ITEMS:
        lines.append(_nav_link((key, href, label, None, None), active, indent, True, extra_cls=("m-sub",)))
    return "\n".join(lines)


def _nav_links(active: str, indent: str, mobile: bool) -> str:
    lines = []
    for it in NAV_ITEMS:
        if it[0] == "tools":
            lines.append(_tools_mobile(active, indent) if mobile else _tools_menu(active, indent))
        else:
            lines.append(_nav_link(it, active, indent, mobile))
    if mobile:
        # 모바일은 접을 자리가 없다 — About 안의 것도 같은 높이로 늘어놓는다.
        lines += [_nav_link(it, active, indent, True) for it in ABOUT_ITEMS]
    # 데스크톱 About 묶음은 메뉴줄에 두지 않는다 — 오른쪽 ☰ 더보기(_more_menu)로 옮겼다(2026-10-16).
    return "\n".join(lines)


def _more_menu(active: str, indent: str) -> str:
    """오른쪽 달(야간모드) 단추 옆 ☰ 더보기 — About 묶음(소개·공지사항·자주 묻는 질문·매거진).

    2026-10-16 사용자님 "About 메뉴를 야간모드 달 모양 옆에 햄버거 메뉴로". 누르거나(초점) 마우스를
    올리면 펼쳐진다(header.css .more-dd — :focus-within 이라 스크립트가 없다). 1024px 이하는
    원래 ☰(휴대폰 펼침 메뉴)에 전부 들어 있으므로 숨긴다. 공지사항 링크의 id(noticeMenuLink)는
    index.html 의 해시 라우팅이 활성 표시를 켜고 끄는 데 쓰므로 그대로 단다."""
    on = " on" if active in ABOUT_KEYS else ""
    sub = "".join(_nav_link(it, active, "", False) for it in ABOUT_ITEMS)
    return (f'{indent}<div class="more-dd">'
            f'<button type="button" class="more-btn{on}" aria-label="더보기 메뉴 (소개·공지사항·자주 묻는 질문·매거진)" aria-haspopup="true">'
            '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
            'width="21" height="21" aria-hidden="true"><line x1="4" y1="7" x2="20" y2="7"/>'
            '<line x1="4" y1="12" x2="20" y2="12"/><line x1="4" y1="17" x2="20" y2="17"/></svg></button>'
            f'<div class="more-menu">{sub}</div></div>')


# 구글 애널리틱스(GA4) + 구글 애즈 태그.
#
# 예전에는 index.html과 font.html에만 스니펫을 복사해 넣어서, /gif · /gif/templates ·
# /use/{slug} · /about · /faq · /wisefont 는 조회수가 통째로 안 잡혔다. 페이지를
# 새로 만들 때마다 사람이 기억해서 붙여야 하는 구조라 반드시 또 빠진다.
# 헤더와 같은 이유로 여기 한 곳에만 둔다 — 헤더가 들어가는 페이지는 자동으로 측정된다.
#
# 어드민(admin.html / admin-gif.html)에는 <!--FFP_HEADER--> 마커가 없어서
# 그대로 제외된다. 운영자 트래픽이 통계에 섞이지 않는 게 맞다.
# 2026-09-02: 도메인을 옮기면서 애널리틱스 속성을 새로 연결했다.
# 옛 속성(G-WK73M3QQVP)의 자료는 그쪽에 그대로 남는다 — 옮겨오지는 못한다.
GA_MEASUREMENT_ID = "G-1QCTP3ENL6"   # 애널리틱스

# 구글 애즈 전환 태그(AW-18302402783)는 2026-09 에 뺐다.
#
# 광고를 돌리지 않는 동안에는 값을 못 하면서 방문마다 요청을 네댓 개 더
# 만든다 — 실측으로 rmkt/1p-user-list/ccm 이 375~509ms 씩 붙었다. 광고를
# 다시 돌릴 때 이 줄과 아래 _analytics 의 config 한 줄을 되살리면 된다.


def _search_script() -> str:
    """헤더 검색창의 Enter 처리.

    입력창은 헤더가 만드는데 동작은 페이지마다 따로 붙이고 있었다. 그래서
    /use/{slug} · /wisefont/{slug} · /gif · /gif/templates 에서는 검색창이
    보이기만 하고 아무 반응이 없었다. 헤더가 만든 것은 헤더가 책임진다 —
    새 페이지를 만들 때마다 사람이 기억해서 붙여야 하는 구조는 반드시 또 빠진다.

    경로는 반드시 절대경로여야 한다. 예전 about/faq는 'index.html#search/'를
    썼는데, 그건 /about.html에서만 우연히 맞고 /use/thumbnail 같은 하위 경로에서는
    /use/index.html 로 풀려 깨진다.
    """
    return '''<script>
(function(){
  var el = document.getElementById('globalSearch');
  if(!el) return;
  el.addEventListener('keydown', function(e){
    if(e.key !== 'Enter') return;
    // 전체 폰트 페이지(/fonts)는 페이지 안에서 바로 걸러내는 자체 구현(applySearch)이
    // 있다. 그쪽이 있으면 넘긴다 — 여기서 또 이동시키면 화면이 두 번 움직인다.
    // 나머지 페이지에서는 /fonts 로 옮겨 가서 거른다(2026-09-22, 갤러리가 홈에서
    // /fonts 로 이사).
    if(typeof window.applySearch === 'function') return;
    var q = (el.value || '').trim();
    if(!q) return;
    e.preventDefault();
    location.href = '/fonts#search/' + encodeURIComponent(q);
  });
})();

/* 야간·주간 전환도 헤더가 책임진다.

   헤더가 onclick="toggleTheme()" 버튼을 내보내는데 함수는 페이지마다
   복사해 두고 있었다. 그래서 새로 만든 /font-pair 와 /use 에서는 눌러도
   아무 일이 없었다 — 검색창 Enter 가 겪은 것과 똑같은 일이 또 났다.

   이미 함수를 가진 페이지는 이 뒤에 자기 것을 다시 정의하므로 그쪽이
   이긴다. 하는 일이 같아서 어느 쪽이 이기든 결과는 같다. */
(function(){
  function icons(){
    var root = document.documentElement;
    var isDark = root.getAttribute('data-theme') === 'dark'
      || (!root.hasAttribute('data-theme')
          && window.matchMedia('(prefers-color-scheme: dark)').matches);
    var moon = document.getElementById('mThemeIconMoon');
    var sun  = document.getElementById('mThemeIconSun');
    var lab  = document.getElementById('mThemeLabel');
    if(moon) moon.style.display = isDark ? 'none' : '';
    if(sun)  sun.style.display  = isDark ? '' : 'none';
    if(lab)  lab.textContent    = isDark ? '주간모드' : '야간모드';
  }
  window.ffpApplyThemeIcons = icons;
  window.toggleTheme = function(){
    var root = document.documentElement;
    var cur = root.getAttribute('data-theme')
      || (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
    var next = cur === 'dark' ? 'light' : 'dark';
    root.setAttribute('data-theme', next);
    try{ localStorage.setItem('ffp-theme', next); }catch(e){}
    icons();
  };
  icons();
  if(window.matchMedia){
    var mq = window.matchMedia('(prefers-color-scheme: dark)');
    if(mq.addEventListener) mq.addEventListener('change', icons);
  }
})();
</script>
'''


def _analytics() -> str:
    """측정 태그. inject_header 가 <head> 끝에 끼워 넣는다.

    예전에는 render_header 앞에 붙여서 <body> 로 나갔다. 구글은 이 태그를
    <head> 안에 두라고 하고, 실제로 두 가지가 걸린다 —

      · 스크립트가 늦게 떠서 첫 화면에서 빠져나간 방문이 일부 집계에 안 잡힌다
      · 서치콘솔·서치어드바이저의 '애널리틱스로 소유확인'을 못 쓴다
        (그쪽이 <head> 안을 요구한다)
    """
    return f'''<!-- Google tag (gtag.js) -->
<script async src="https://www.googletagmanager.com/gtag/js?id={GA_MEASUREMENT_ID}"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){{dataLayer.push(arguments);}}
  gtag('js', new Date());
  gtag('config', '{GA_MEASUREMENT_ID}');
</script>
'''


# ── 애드센스 ─────────────────────────────────────────────────
# tdtd.io 로 승인받은 계정이다(2026-09). freefontpick.tdtd.io 는 그 하위 도메인이라
# 따로 승인받지 않고, ads.txt 도 루트(tdtd.io/ads.txt)의 것이 적용된다 — 구글은
# 루트 도메인의 ads.txt 로 하위 도메인까지 판단한다(게시자가 같을 때).
#
# 게시자 ID 가 한때 셋 섞여 있었다(3337…, 4036…, 6258…). 쓰는 것은 이 하나다.
# tdtd.io 본 사이트의 <head> 와 tdtd.io/ads.txt 가 같은 값을 쓴다 — 바꿀 때는
# 셋을 함께 본다.
ADSENSE_CLIENT = "ca-pub-4036975940442022"

# ── 광고 배치 (2026-09-17 사용자가 정한 자리) ──
#
# 오버레이(하단 앵커·전면 광고)는 광고 단위로는 못 만들고 자동 광고에만 있다.
# 그런데 자동 광고 설정은 사이트(tdtd.io) 단위라 켜면 tdtd.io 본 사이트(유료 폰트
# 판매)에도 뜬다. 그래서 켜기 전에 tdtd.io 의 <head>(/inc/common.php)에서
# 애드센스 스크립트를 빼 둔다 — 스크립트가 없는 페이지에는 자동 광고가 못 붙는다.
# 소유 확인 meta 는 거기에 남긴다.
#
# 자동 광고 설정: 페이지 내 광고 끔 · 앵커 끔 · 전면 광고(비네트) 켬 · 사이드 레일 끔.
# 앵커는 설정에서 꺼 두고 홈·상세페이지에서만 코드로 켠다(inject_header 의 anchor).
#
#   홈 갤러리 첫 칸                      광고 단위 "gallery"  (static/index.html)
#   홈·상세페이지 하단 앵커              자동 광고, 코드로 켬    (anchor=True)
#   조합 찾기·GIF 생성기·폰트 찾기 진입  자동 광고 전면 광고     (VIGNETTE_PATHS)
#   조합 찾기 아래 안내 제목 밑          광고 단위 "pair"     (routers/design.py)
#   폰트 변환 안내 아래 → 결과 아래      직사각형 "convert_bottom" (static/font-convert.html, 12/28 설정 칸 높이에 맞춰 키움)
#   (메인 맨 아래 home_bottom·폰트 찾기 find_bottom 칸은 2026-12-28 에 뺐다가 12/30 사용자님 지시로 새 크기로 되살림)
#   메인 '전체 폰트 보기' 아래            가로 "home_bottom"  — 폭은 카드 4칸 줄, 높이는 카드 한 줄(240px)  (static/index.html)
#   메인 유튜브 썸네일 ↔ 브이로그 자막 사이  가로 "home_mid"  — 맨 아래 광고와 같은 크기  (app/routers/design.py render_home_sections)
#   폰트 찾기 이미지 올리는 칸 바로 아래  가로 띠 "find_bottom"  (static/find-font.html)
#   폰트 조합 찾기 오른쪽 빈 곳(1430px 이상) 160×600 "pair_side"  (static/font-pair.html)
#   폰트 상세 '굵기별 보기'와 '큐레이터 코멘트' 사이 가로 "detail_mid"  (static/font.html)
#   전체 무료폰트 첫 칸·이후 5줄마다 첫 칸  "gallery"  (static/fonts.html, 카드 크기 그대로 꽉 채움)
#
# 갤러리에는 처음에 폰트 8개마다 한 칸씩 더 넣었다가 같은 날 뺐다 — 사용자 판단으로
# "너무 지저분하다".
#
# 상세 '무료 다운로드'와 GIF 'mp4·gif로 받기'를 누를 때 오버레이를 띄우는 것은
# 못 한다. 전면 광고는 구글이 페이지를 옮길 때만 띄우고, 버튼을 누를 때 띄우라고
# 시킬 방법이 없다. 직접 만든 창에 광고 단위를 넣는 것은 정책에 걸린다
# (사용자가 부르지 않은 창 금지, 다운로드 버튼 가까이 광고 금지).

# 광고 단위(슬롯) 번호 — 애드센스 → 광고 → 광고 단위 기준 → 디스플레이 광고(반응형)
# 에서 만든 코드의 data-ad-slot 값이다. 비어 있는 자리는 그리지 않는다 — 번호 없이
# 배포해도 빈 광고 상자가 나가지 않는다.
AD_SLOTS = {
    "gallery": "8661560354",   # 홈 갤러리        (애드센스 이름: 갤러리용)
    "pair": "4496927948",      # 폰트 조합 찾기 아래 (애드센스 이름: 조합하단용)
    # 가로형 세 칸(2026-10-07). 전용 단위를 아직 안 만들어 '조합하단용' 번호를 같이 쓴다.
    # 애드센스에서 가로형 단위를 만들면 번호만 바꾼다 — 그러면 자리별 수익이 따로 잡힌다.
    "home_bottom": "4496927948",     # 메인 '전체 폰트 보기' 아래 (2026-12-30 되살림, 카드 4칸 줄 크기)
    "home_mid": "4496927948",        # 메인 유튜브 썸네일 ↔ 브이로그 자막 사이, 맨 아래와 같은 크기 (2026-12-30)
    "find_bottom": "4496927948",     # 폰트 찾기 이미지 올리는 칸 아래 가로 띠 (2026-12-30 되살림)
    "detail_mid": "4496927948",      # 폰트 상세 굵기별 보기 ↔ 큐레이터 코멘트 사이 (2026-12-30)
    "pair_side": "2981139057",       # 폰트 조합 찾기 오른쪽 세로 160×600 — 상세 스카이(font_side)와 같은 단위 (2026-12-30)
    "convert_bottom": "4496927948",  # 폰트 변환 안내·결과 아래
    "vending_result": "4496927948",  # 추천 폰트 자판기 '오늘의 추천 폰트' 위 (2026-10-16, 전용 단위 만들면 번호만 바꾼다)
    "text_design": "4496927948",     # 텍스트 디자인 저장 단추 아래 (2026-10-21, 전용 단위 만들면 번호만 바꾼다)
    "popular_top": "4496927948",     # 인기 TOP 100 순위 목록 첫 줄 (2026-10-27, 전용 단위 만들면 번호만 바꾼다)
    "font_side": "2981139057",       # 폰트 상세페이지 오른쪽 세로 칸 160×600 (2026-10-21, 애드센스 이름: 상세페이지 스카이)
}

# 전면 광고(비네트)를 띄워도 되는 목적지. 비네트는 페이지마다 켜고 끌 수 없고,
# 사이트 안 링크를 누르면 구글이 알아서 띄운다. 그래서 반대로 막는다 — 이 목록
# 밖으로 가는 링크에는 누르는 순간 data-google-vignette="false" 를 붙인다
# (구글이 안내하는 방법). 뒤로 가기에서 뜨는 것은 막을 수 없다.
VIGNETTE_PATHS = ("/font-pair", "/gif", "/find-font")


# 광고 단위 채우기 · 전면 광고 목적지 제한. 모든 광고 페이지에 들어간다.
_ADS_JS = r"""<script>
/* 광고 칸 하나를 채운다. box 는 .ffp-ad 요소, key 는 FFP_ADS.slots 의 이름.
   번호가 없으면 아무것도 하지 않는다. */
window.ffpHasAd = function(key){
  return !!(window.FFP_ADS && FFP_ADS.slots && FFP_ADS.slots[key]);
};
window.ffpFillAd = function(box, key){
  if(!box || box.hasAttribute('data-ad-filled') || !ffpHasAd(key)) return;
  box.setAttribute('data-ad-filled', '');
  var ins = document.createElement('ins');
  ins.className = 'adsbygoogle';
  ins.style.display = 'block';
  ins.setAttribute('data-ad-client', FFP_ADS.client);
  ins.setAttribute('data-ad-slot', FFP_ADS.slots[key]);
  /* data-ad-format 이 있으면 구글 기본 반응형(높이를 구글이 정한다),
     없으면 페이지 CSS 가 정한 상자 크기 그대로 받는다. */
  var fmt = box.getAttribute('data-ad-format');
  if(fmt){
    ins.setAttribute('data-ad-format', fmt);
    ins.setAttribute('data-full-width-responsive', 'true');
  }
  box.appendChild(ins);
  try { (window.adsbygoogle = window.adsbygoogle || []).push({}); } catch(e) {}
};

/* 화면에 가까워진 광고 칸만 채운다. 조합 찾기 광고처럼 맨 아래 있는 칸을 처음부터
   부르면, 거기까지 내려가지 않는 사람에게도 광고를 요청하게 된다.
   reset 은 목록을 통째로 다시 그리는 쪽(갤러리)이 넘긴다. 떨어져 나간 옛 칸을
   계속 지켜보지 않게 한다. */
(function(){
  var io = null;
  function onSeen(entries, obs){
    entries.forEach(function(en){
      if(!en.isIntersecting) return;
      obs.unobserve(en.target);
      if(en.target.isConnected) ffpFillAd(en.target, en.target.getAttribute('data-ad-key'));
    });
  }
  window.ffpLazyAds = function(scope, reset){
    if(reset && io){ io.disconnect(); io = null; }
    var boxes = (scope || document).querySelectorAll('.ffp-ad[data-ad-key]:not([data-ad-filled])');
    /* 페이지에 박아 둔 칸인데 번호가 비었으면(AD_SLOTS) '광고' 이름표만 남지 않게 걷어 낸다 */
    boxes = Array.prototype.filter.call(boxes, function(b){
      if(ffpHasAd(b.getAttribute('data-ad-key'))) return true;
      b.remove();
      return false;
    });
    if(!boxes.length) return;
    if(!('IntersectionObserver' in window)){
      Array.prototype.forEach.call(boxes, function(b){ ffpFillAd(b, b.getAttribute('data-ad-key')); });
      return;
    }
    if(!io) io = new IntersectionObserver(onSeen, {rootMargin: '600px 0px'});
    Array.prototype.forEach.call(boxes, function(b){ io.observe(b); });
  };
  if(document.readyState === 'loading')
    document.addEventListener('DOMContentLoaded', function(){ ffpLazyAds(document); });
  else ffpLazyAds(document);
})();

/* 전면 광고는 정해 둔 목적지로 갈 때만 — header.py VIGNETTE_PATHS 주석 참고.
   구글이 링크를 읽기 전에 붙여야 하므로 캡처 단계에서 본다. 누르기 시작할 때와
   클릭 때 두 번, 휠 클릭(auxclick, 새 탭)까지. 같은 페이지 안 이동도 막는다. */
(function(){
  var allow = (window.FFP_ADS && FFP_ADS.vignette) || [];
  function mark(e){
    var t = e.target;
    var a = t && t.closest ? t.closest('a[href]') : null;
    if(!a || a.hasAttribute('data-google-vignette')) return;
    var u;
    try { u = new URL(a.getAttribute('href'), location.href); } catch(_) { return; }
    if(u.origin !== location.origin) return;
    var path = u.pathname.replace(/\/+$/, '') || '/';
    var samePage = u.pathname === location.pathname && u.search === location.search;
    if(samePage || allow.indexOf(path) < 0) a.setAttribute('data-google-vignette', 'false');
  }
  ['pointerdown', 'click', 'auxclick'].forEach(function(type){
    window.addEventListener(type, mark, true);
  });
})();
</script>
"""

# 하단 앵커가 떠 있는 동안 그 높이를 --ffp-anchor-h 로 알린다. 앵커가 켜진 페이지만.
#
# 앵커는 구글이 화면 맨 아래에 고정하고 맨 위에 올린다. 그 자리에 우리 버튼
# (맨 위로, 텍스트 디자인의 저장, 알림 토스트)이 있으면 광고에 덮여 광고를 잘못
# 누르게 된다 — 애드센스 정책이 조심하라는 바로 그 배치다. 그래서 바닥에 붙는
# 우리 요소는 이 값만큼 올라간다(각 페이지 CSS 가 var(--ffp-anchor-h, 0px) 를 쓴다).
#
# 앵커 요소는 구글이 만드는 ins.adsbygoogle-noablate 다. 같은 클래스를 전면 광고도
# 쓰므로, 화면 바닥에 붙은 띠(화면 높이의 60% 미만)만 앵커로 친다.
_ANCHOR_JS = r"""<script>
(function(){
  var root = document.documentElement, seen = [], timer = 0;
  function measure(){
    var vh = window.innerHeight, h = 0;
    for(var i = 0; i < seen.length; i++){
      var el = seen[i];
      if(!el.isConnected) continue;
      var cs = getComputedStyle(el);
      if(cs.position !== 'fixed' || cs.display === 'none' || cs.visibility === 'hidden') continue;
      var r = el.getBoundingClientRect();
      if(r.height <= 0 || r.height > vh * 0.6 || r.bottom < vh - 4 || r.top >= vh) continue;
      h = Math.max(h, Math.round(vh - r.top));
    }
    root.style.setProperty('--ffp-anchor-h', h + 'px');
  }
  /* 앵커는 미끄러져 올라오고 접히기도 한다. 움직임이 끝난 뒤에 한 번 더 잰다. */
  function update(){ measure(); clearTimeout(timer); timer = setTimeout(measure, 500); }
  function track(el){
    if(seen.indexOf(el) >= 0) return;
    seen.push(el);
    new MutationObserver(update).observe(el, {attributes: true});
    if(window.ResizeObserver) new ResizeObserver(update).observe(el);
    update();
  }
  function isAd(n){ return n.nodeType === 1 && n.tagName === 'INS' && n.classList.contains('adsbygoogle-noablate'); }
  /* 구글은 앵커를 <body> 가 아니라 <html> 바로 아래에 붙인다(2026-12-05 운영 확인) — 문서 전체를 지켜본다 */
  new MutationObserver(function(list){
    for(var i = 0; i < list.length; i++){
      var nodes = list[i].addedNodes;
      for(var j = 0; j < nodes.length; j++) if(isAd(nodes[j])) track(nodes[j]);
    }
  }).observe(root, {childList: true, subtree: true});
  Array.prototype.forEach.call(document.querySelectorAll('ins.adsbygoogle-noablate'), track);
  window.addEventListener('resize', update, {passive: true});
})();
</script>
"""


def _adsense(anchor: bool = False, watch: bool = False) -> str:
    """애드센스 공통 스크립트. inject_header 가 <head> 끝에 끼워 넣는다.

    자동 광고는 이것만으로 붙고, 광고 단위(<ins class="adsbygoogle">)를 둘 때도
    이 스크립트가 있어야 한다. 단위 쪽의 adsbygoogle.push({}) 는 스크립트가
    늦게 떠도 줄을 서 있다가 처리된다.

    스크립트를 바로 붙이지 않고 페이지 load 뒤에 붙인다. 애드센스가 첫 화면의
    웹폰트·이미지와 회선을 다투면 갤러리가 늦게 뜬다 — 걷어냈던 2026-09 실측에서
    애드센스 몫이 요청 13개·241KB 였다. load 가 늦게 오는 페이지(웹폰트가 많은
    홈)는 3초에서 끊는다. 그때쯤이면 첫 화면은 이미 그려져 있다.

    anchor=True 면 스크립트에 data-overlays="bottom" 을 단다. 구글 안내대로
    자동 광고 설정에서 앵커를 꺼 두어도 이 페이지에는 하단 앵커가 켜진다.

    소유 확인용 meta 는 곧바로 둔다. 확인 크롤러는 스크립트를 기다리지 않는다.
    """
    cfg = json.dumps({"client": ADSENSE_CLIENT, "slots": AD_SLOTS,
                      "vignette": list(VIGNETTE_PATHS)})
    overlays = "s.setAttribute('data-overlays', 'bottom');\n    " if anchor else ""
    return f'''<meta name="google-adsense-account" content="{ADSENSE_CLIENT}">
<script>
window.FFP_ADS = {cfg};
(function(){{
  var done = false;
  function load(){{
    if (done) return; done = true;
    var s = document.createElement('script');
    s.async = true;
    s.crossOrigin = 'anonymous';
    {overlays}s.src = 'https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={ADSENSE_CLIENT}';
    document.head.appendChild(s);
  }}
  if (document.readyState === 'complete') load();
  else {{ window.addEventListener('load', load, {{once: true}}); setTimeout(load, 3000); }}
}})();
</script>
''' + _ADS_JS + (_ANCHOR_JS if (anchor or watch) else "")


def render_header(active: str = "") -> str:
    """active: 'about' | 'notice' | 'faq' | 'findfont' | 'gif' | '' (해당 없음)

    '폰트 찾기'(/find-font)는 별도 페이지(static/find-font.html)라 어디서든
    평범한 링크 이동으로 열린다."""
    nav_desktop = _nav_links(active, "      ", mobile=False)
    nav_mobile = _nav_links(active, "    ", mobile=True)

    return f'''<header class="header">
  <div class="header-inner">
    <a href="/" class="logo" id="ffpLogoLink" aria-label="폰트픽 홈으로">{LOGO_SVG}</a>
    <nav>
{nav_desktop}
    </nav>
    <div class="search-wrap" id="searchWrap">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="10.5" cy="10.5" r="7"/><line x1="21" y1="21" x2="15.5" y2="15.5"/></svg>
      <input type="text" id="globalSearch" placeholder="폰트명 또는 분위기/용도로 추천" aria-label="폰트 검색 및 추천">
    </div>
    <div class="header-right">
      <button type="button" class="theme-toggle" onclick="toggleTheme()" aria-label="야간모드 전환">
        <svg class="ti-moon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" width="19" height="19" aria-hidden="true"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9z"/></svg>
        <svg class="ti-sun" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" width="19" height="19" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4 12H2M22 12h-2M19.07 4.93l-1.41 1.41M6.34 17.66l-1.41 1.41M19.07 19.07l-1.41-1.41M6.34 6.34 4.93 4.93"/></svg>
      </button>
{_more_menu(active, "      ")}
      <button type="button" class="hamburger-btn" onclick="var n=document.getElementById('mnav');n.hidden=!n.hidden;n.classList.toggle('open')" aria-label="메뉴 열기">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" width="22" height="22"><line x1="4" y1="7" x2="20" y2="7"/><line x1="4" y1="12" x2="20" y2="12"/><line x1="4" y1="17" x2="20" y2="17"/></svg>
      </button>
    </div>
  </div>
  <nav class="mobile-nav" id="mnav" hidden>
{nav_mobile}
    <button type="button" onclick="toggleTheme()" style="width:100%;text-align:left;border:none;background:transparent;font-family:inherit;font-size:inherit;color:inherit;padding:inherit;cursor:pointer">
      <svg class="ti-moon" id="mThemeIconMoon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" width="19" height="19" aria-hidden="true"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9z"/></svg><svg class="ti-sun" id="mThemeIconSun" style="display:none" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" width="19" height="19" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4 12H2M22 12h-2M19.07 4.93l-1.41 1.41M6.34 17.66l-1.41 1.41M19.07 19.07l-1.41-1.41M6.34 6.34 4.93 4.93"/></svg> <span id="mThemeLabel">야간모드</span>
    </button>
  </nav>
</header>
{_search_script()}'''


# ── 공유 푸터 ────────────────────────────────────────────────────
# 헤더와 같은 이유로 여기 둔다. 예전에는 index.html 안에만 있었고
# 상세페이지·조합 페이지에는 아예 없었다. 사업자등록번호·주소·통신판매업
# 신고번호가 들어가는 자리라 복사해 두면 한쪽만 고쳐지는 일이 반드시 생긴다.
#
# 모양은 static/header.css 의 footer* 가 맡는다.
FOOTER_HTML = """<footer>
  <div class="footer-links">
    <a href="/policy.html" target="_blank" rel="noopener noreferrer">이용약관</a><a href="/privacy.html" target="_blank" rel="noopener noreferrer">개인정보처리방침</a><a href="mailto:help@tdtd.io?subject=%ED%8F%B0%ED%8A%B8%EC%A0%9C%EB%B3%B4">폰트제보</a><a href="mailto:help@tdtd.io?subject=%EB%AC%B8%EC%9D%98%ED%95%98%EA%B8%B0">문의하기</a>
  </div>
  <div class="footer-divider"></div>
  <div class="footer-company-name">(주)와이즈폰트</div>
  <div class="footer-company-info">
    <span>사업자등록번호 589-87-00921</span>
    <span>대표 박종열</span>
    <span>주소 서울시 영등포구 당산로16길 9-7 3층</span>
    <span>통신판매업신고 제 2024-서울영등포-3037호</span>
    <span>제휴문의 <a href="mailto:biz@wisefont.co.kr">biz@wisefont.co.kr</a></span>
  </div>
  <p class="footer-about">
    폰트픽은 <b>상업적 이용이 가능한 무료폰트</b>를 용도별로 골라 소개하고,
    제목·본문에 어울리는 폰트 조합까지 한 화면에서 찾아 드립니다.
    폰트마다 허용 범위(인쇄물·웹사이트·영상·포장지·BI/CI)가 다르니,
    내려받기 전에 각 폰트의 라이선스를 확인해 주세요.
  </p>
  <p class="footer-lic-note">모든 폰트의 저작권은 각 폰트의 저작권자에게 있습니다. 폰트 사용에 대한 라이선스 문의는 저작권자에게 문의해 주세요.</p>
  <div class="footer-copyright">COPYRIGHT © (주)와이즈폰트 CO., LTD. ALL RIGHTS RESERVED.</div>
</footer>"""


def render_footer() -> str:
    return FOOTER_HTML


def inject_header(html: str, active: str = "", ads: bool = True,
                  anchor: bool = False, anchor_watch: bool = False) -> str:
    """html 안의 <!--FFP_HEADER--> / <!--FFP_FOOTER--> 마커를 실제 마크업으로
    치환한다.

    이름은 헤더지만 푸터도 함께 넣는다. 라우터 열두 곳이 이 함수 하나만
    부르고 있어서, 푸터를 따로 부르게 만들면 새 페이지를 붙일 때 한쪽을
    빠뜨리게 된다 — 지금 상세페이지에 푸터가 없는 것이 바로 그 결과다.
    마커가 없는 페이지는 아무 일도 일어나지 않는다.

    사이트 주소도 여기서 채운다. static/*.html 은 파이썬이 아니라 환경변수를
    못 읽으므로 canonical·og:url·JSON-LD 에 {{FFP_ORIGIN}} 마커를 박아 두고
    이 자리에서 app/site.py 의 SITE_URL 로 바꾼다. 페이지를 내보내는 라우터가
    전부 이 함수를 지나므로, 도메인을 옮길 때 채워야 할 곳은 여기 하나다.

    측정 태그는 </head> 바로 앞에 끼워 넣는다(_analytics 주석 참고).
    **헤더 마커가 있는 페이지에만** 넣는다 — 예전에 render_header 앞에
    붙어 있어서 결과적으로 그 페이지들만 측정되고 있었다. 어드민(admin.html,
    admin-gif.html)에는 마커가 없어 측정에서 빠져 있고, 그 상태를 그대로 둔다.
    자리를 옮기는 김에 측정 대상까지 넓히면 통계가 어제와 오늘 사이에서
    끊긴 것처럼 보인다.

    애드센스(_adsense)도 같은 자리, 같은 대상이다. 어드민은 마커가 없어 빠진다.
    ads=False 로 부르면 광고만 뺀다 — 404 같은 오류 화면에 광고를 두는 것은
    애드센스 정책 위반이라 not_found_page 가 그렇게 부른다.
    anchor=True 는 하단 앵커 광고를 켠다 — 홈과 상세페이지만 (_adsense 참고).
    anchor_watch=True 는 앵커를 켜지 않고 높이만 잰다 — 편집기 페이지(GIF·텍스트 디자인)는 애드센스 설정 때문에
    앵커가 뜨면 그 높이만큼 줄어들어야 한다(static/ed-shell.css).
    """
    html = html.replace(ORIGIN_MARKER, SITE_URL)
    if "<!--FFP_HEADER-->" in html:
        head = ""
        if "googletagmanager.com/gtag/js" not in html:
            head += _analytics()
        if ads and "google-adsense-account" not in html:
            head += _adsense(anchor, anchor_watch)
        if ads:   # 우측 하단 폰트 추천 챗봇(11/24) — 오류 화면(ads=False)엔 넣지 않는다. 파일 설명은 static/chatbot.js 맨 위
            head += '<script defer src="/static/chatbot.js?v=6"></script>'
        i = html.lower().find("</head>")
        if head and i >= 0:
            html = html[:i] + head + html[i:]
    html = html.replace("<!--FFP_HEADER-->", render_header(active))
    return html.replace("<!--FFP_FOOTER-->", render_footer())


# [제거 2026-09-22] 폰트 조합 찾기 띠(_pair_band). 메인 개편으로 기능 입구가
# 홈 본문에 들어가면서 역할이 겹쳐 전 페이지에서 걷어냈다. 모양(header.css
# .pair-band*)과 높이 동기화 스크립트(--band-h)도 함께 지웠다.


# ── 404 페이지 ──────────────────────────────────────────────────
# 없는 폰트·허브를 홈으로 302 하던 자리를 대신한다.
#
# 예전 주석은 홈 리다이렉트가 soft 404 를 막는다고 적혀 있었는데 사실은
# 반대다. 검색엔진은 "없는 주소가 200 이나 3xx 로 응답하고 내용이 엉뚱함"을
# soft 404 로 판정한다. 홈으로 보내는 것이 바로 그 형태였고, 실제로
# Search Console 에 /use/* 가 soft 404 로 잡혔다. 상태 코드 404 를 제대로
# 주는 것이 색인에도, 사람이 보기에도 낫다.
from pathlib import Path as _Path

from fastapi.responses import HTMLResponse as _HTMLResponse

_NOT_FOUND_PATH = _Path(__file__).resolve().parent.parent / "static" / "404.html"


def not_found_page() -> _HTMLResponse:
    """브랜드 404 페이지를 상태 코드 404 와 함께 돌려준다."""
    try:
        html = inject_header(_NOT_FOUND_PATH.read_text(encoding="utf-8"), "", ads=False)
    except Exception:
        # 파일이 없어도 404 자체는 정확히 내보낸다 — 상태 코드가 본질이다.
        html = "<!DOCTYPE html><html lang=ko><meta charset=utf-8>"                "<title>404 — 폰트픽</title><p>페이지를 찾을 수 없습니다. "                "<a href=\"/\">폰트픽 홈</a></p>"
    return _HTMLResponse(html, status_code=404)
