"""전용 소개 페이지가 있는 폰트 — 파일은 그 페이지의 '내려받기' 단추로만 받는다.

사용자님 2026-12-05: "이거 폰트픽에 올리고, 폰트픽 상세페이지에서 다운로드 버튼 클릭 시 이 페이지로 가게 해주고,
이 페이지의 다운로드 버튼으로만 파일을 다운로드 받을 수 있게 해줘" (폰트픽산스 #1026, /fontpicksans)

어떻게 막나
-----------
내려받는 주소는 예전 그대로 /api/fonts/{id}/download 하나다. 이 목록의 폰트는 주소에 **표(k)** 가 있어야
파일이 나간다. 표는 전용 페이지를 그릴 때 서버가 서명해 단추에 넣고, KEY_MAX_AGE 가 지나면 못 쓴다.
표가 없거나 낡았거나, 다른 사이트에 걸어 둔 링크(Sec-Fetch-Site: cross-site)로 오면 전용 페이지로 보낸다.
그래서 예전 링크(블로그 글, DB 의 배포처 주소)는 모두 전용 페이지에 닿는다.

Referer 로 가르지 않는 까닭: 지우는 브라우저에서는 '단추 → 전용 페이지 → 단추' 가 끝없이 돌아 받을 길이 없어진다.
Sec-Fetch-Site 도 cross-site 만 막는다 — 주소창 붙여넣기·받기 이어받기는 none 으로 오고, 막으면 받다 만 파일이 생긴다.

막지 못하는 것: 미리보기에 쓰는 웹폰트(/api/fonts/{id}/file/…)는 화면을 그려야 해서 열려 있다.
"""
import os
import secrets

from itsdangerous import BadData, TimestampSigner

# 폰트 번호 → 전용 페이지 주소
LANDING_PAGES = {1026: "/fontpicksans"}

# 표가 살아 있는 시간. 페이지를 열어 두고 한참 읽는 사람을 생각해 넉넉히 둔다.
KEY_MAX_AGE = 6 * 60 * 60

# SESSION_SECRET 이 없으면(로컬) 서버가 뜰 때마다 새로 만든다 — 그때는 다시 뜨면 옛 표가 못 쓰게 될 뿐이다.
_signer = TimestampSigner(os.getenv("SESSION_SECRET") or secrets.token_urlsafe(32),
                          salt="font-landing-download")


def page_of(font_id: int) -> str:
    """전용 페이지 주소. 없으면 빈 문자열."""
    return LANDING_PAGES.get(font_id, "")


def download_url(font_id: int) -> str:
    """전용 페이지의 단추에 넣는, 표가 붙은 내려받기 주소."""
    return f"/api/fonts/{font_id}/download?k={_signer.sign(str(font_id)).decode()}"


def key_allows(font_id: int, key: str, fetch_site: str = "") -> bool:
    """이 요청에 파일을 내줘도 되는가."""
    if not key or (fetch_site or "").lower() == "cross-site":
        return False
    try:
        value = _signer.unsign(key, max_age=KEY_MAX_AGE)
    except (BadData, ValueError, UnicodeError):
        return False
    return value == str(font_id).encode()
