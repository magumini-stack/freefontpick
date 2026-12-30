"""손글씨 폰트 만들기 — 만든 폰트를 서버에 모은다 (2026-12-30 사용자님 지시).

    GET  /handwriting-font       만들기 화면 (app/pages/handwriting-font.html)
    POST /api/handfonts          multipart: font(TTF), license(동의한 라이선스 판), way(write·paper)
    GET  /admin/handfonts        모은 폰트 목록 화면 (관리자)
    GET  /api/handfonts/{id}     폰트 파일 받기 (관리자)
    POST /api/handfonts/{id}/delete  지우기 (관리자)

- 화면과 이 파일의 원본은 projects\\폰트제작\\손글씨폰트_웹도구_2026-12-24 (시안\\template.html · 서버\\handfonts.py).
  거기서 고치고 시안\\publish.py 로 옮긴다. 이 저장소에서 바로 고치면 다음에 덮인다.
- OPEN 이 False 인 동안은 관리자로 로그인한 사람만 화면을 열고 저장할 수 있다(다른 사람에게는 없는 주소).
  개인정보처리방침이 바뀌면 시행 7일 전부터 공지하기로 되어 있어, 공지와 시행일이 지난 뒤 True 로 바꾼다.
- 라이선스에 동의하고 [폰트 받기]를 누를 때만 온다. 글씨 획과 사진은 받지 않는다.
- 폰트 이름과 제작자는 파일 안 이름표에서 읽는다. IP 는 도배 막기에만 잠깐 쓰고 저장하지 않는다.
- <HANDFONTS_DIR>/<id>.ttf 와 <id>.json. DB 는 건드리지 않는다.
"""
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fontTools.ttLib import TTFont
from sqlalchemy.orm import Session

from ..auth import get_optional_admin, require_password_changed
from ..database import get_db
from ..header import ORIGIN_MARKER, _analytics
from ..site import SITE_URL

router = APIRouter(tags=["handfonts"])
OPEN = False
TEMPLATE = Path(__file__).resolve().parent.parent / "pages" / "handwriting-font.html"
DIR = Path(os.getenv("HANDFONTS_DIR", "/app/user_data/handfonts"))
MAX_FILE = 30 * 1024 * 1024
MAX_ALL = 5 * 1024 ** 3        # 모은 폰트 전체
MIN_FREE = 3 * 1024 ** 3       # 디스크에 늘 남겨 둘 자리 (10/30 디스크가 차서 사이트가 멈춘 적이 있다)
PER_HOUR = 20                  # 한 곳에서 한 시간에
KST = timezone(timedelta(hours=9))
ID = re.compile(r"^\d{8}-[0-9a-f]{12}$")
_lock = threading.Lock()
_hits: dict[str, list[float]] = {}


def _opened(admin=Depends(get_optional_admin)):
    if not OPEN and not admin:
        raise HTTPException(404)


@router.get("/handwriting-font", response_class=HTMLResponse, dependencies=[Depends(_opened)])
def make_page(request: Request, db: Session = Depends(get_db)):
    try:
        from ..font_views import record_page
        record_page(request, "handfont", "", db)
    except Exception:
        pass
    html = TEMPLATE.read_text(encoding="utf-8").replace(ORIGIN_MARKER, SITE_URL)
    html = html.replace("</head>", ("" if OPEN else '<meta name="robots" content="noindex">') + _analytics() + "</head>", 1)
    return HTMLResponse(html, headers={"Cache-Control": "no-cache" if OPEN else "private, no-store"})


def _same_site(request: Request):
    if request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
        raise HTTPException(403, "이 화면에서만 할 수 있습니다")


def _limit(request: Request):
    ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "?")
    now = time.time()
    with _lock:
        for k in [k for k, v in _hits.items() if now - v[-1] > 3600]:
            del _hits[k]
        h = [t for t in _hits.get(ip, []) if now - t < 3600]
        if len(h) >= PER_HOUR:
            raise HTTPException(429, "잠시 뒤 다시 해 주세요")
        _hits[ip] = h + [now]


def _read(raw: bytes) -> tuple[str, str]:
    """TTF 가 맞는지 보고 이름과 제작자를 읽는다"""
    try:
        if raw[:4] != b"\x00\x01\x00\x00":
            raise ValueError
        f = TTFont(io.BytesIO(raw), lazy=True)
        n = f["name"]
        if "glyf" not in f or "cmap" not in f or f["maxp"].numGlyphs < 2:
            raise ValueError
        name, who = n.getDebugName(1) or "", n.getDebugName(9) or ""
    except Exception:
        raise HTTPException(415, "폰트 파일이 아닙니다")
    clean = lambda s, k: re.sub(r"[\x00-\x1f\x7f]", " ", s).strip()[:k]
    return clean(name, 60) or "이름 없음", clean(who, 60)


def _rows() -> list[dict]:
    out = []
    for p in DIR.glob("*.json") if DIR.is_dir() else []:
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return sorted(out, key=lambda r: r["at"], reverse=True)


@router.post("/api/handfonts", status_code=201, dependencies=[Depends(_opened)])
def save(request: Request, font: UploadFile = File(...), license: str = Form(..., min_length=8, max_length=20),
         way: str = Form("", max_length=10)):
    _same_site(request)
    _limit(request)
    raw = font.file.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        raise HTTPException(413, "파일이 너무 큽니다")
    name, who = _read(raw)
    sha = hashlib.sha256(raw).hexdigest()
    with _lock:
        DIR.mkdir(parents=True, exist_ok=True)
        rows = _rows()
        if any(r["sha256"] == sha for r in rows):
            return {"ok": True}
        if sum(r["bytes"] for r in rows) + len(raw) > MAX_ALL or shutil.disk_usage(DIR).free - len(raw) < MIN_FREE:
            raise HTTPException(507, "저장 공간이 모자랍니다")
        now = datetime.now(KST)
        key = f"{now:%Y%m%d}-{secrets.token_hex(6)}"
        meta = {"id": key, "name": name, "maker": who, "license": license, "at": now.isoformat(timespec="seconds"),
                "way": way if way in ("write", "paper") else "", "bytes": len(raw), "sha256": sha}
        # 폰트를 다 쓴 뒤에 .json 을 만든다 — 목록에 있으면 파일도 있다
        for ext, data in ((".ttf", raw), (".json", json.dumps(meta, ensure_ascii=False).encode())):
            tmp = DIR / (key + ext + ".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, DIR / (key + ext))
    return {"ok": True}


def _path(key: str) -> Path:
    p = DIR / (key + ".ttf")
    if not ID.match(key) or not p.is_file():
        raise HTTPException(404, "폰트가 없습니다")
    return p


@router.get("/api/handfonts/{key}")
def download(key: str, _admin=Depends(require_password_changed)):
    p = _path(key)
    try:
        name = json.loads((DIR / (key + ".json")).read_text(encoding="utf-8"))["name"]
    except (OSError, ValueError, KeyError):
        name = key
    name = re.sub(r'[\\/:*?"<>|]', "", name) or key
    return FileResponse(p, media_type="font/ttf", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}.ttf",
                                                          "Cache-Control": "private, no-store"})


@router.post("/api/handfonts/{key}/delete")
def delete(key: str, request: Request, _admin=Depends(require_password_changed)):
    _same_site(request)
    p = _path(key)
    with _lock:
        (DIR / (key + ".json")).unlink(missing_ok=True)
        p.unlink(missing_ok=True)
    return {"ok": True}


PAGE = """<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><meta name="robots" content="noindex">
<title>손글씨 폰트 모음</title><style>body{font:15px/1.6 Pretendard,system-ui,sans-serif;background:#f5f5f7;color:#1d1d1f;max-width:1000px;margin:40px auto;padding:0 20px;word-break:keep-all}
h1{font-size:24px}li{list-style:none;background:#fff;border-radius:14px;padding:16px 20px;margin:0 0 10px}ul{padding:0}b{font-size:17px}small{color:#6e6e73;display:block}
p{font-size:30px;line-height:1.4;margin:10px 0}button,a{font:inherit;font-size:14px;color:#12318b;background:#eceef5;border:0;border-radius:99px;padding:7px 14px;margin:8px 4px 0 0;display:inline-block;text-decoration:none;cursor:pointer}</style>
<h1>손글씨 폰트 모음</h1><ul>%s</ul><script>
document.onclick=async e=>{const b=e.target.closest('button');if(!b)return;const li=b.closest('li'),u='/api/handfonts/'+li.id;
if(b.dataset.v){b.disabled=true;try{const f=new FontFace('h'+li.id,`url(${u})`);await f.load();document.fonts.add(f);const p=li.querySelector('p');p.hidden=false;p.style.fontFamily=`"h${li.id}"`;b.remove()}catch{b.disabled=false;alert('폰트를 불러오지 못했습니다.')}}
else if(confirm('이 폰트를 서버에서 지울까요? 되돌릴 수 없습니다.')){const r=await fetch(u+'/delete',{method:'POST'});r.ok?li.remove():alert('지우지 못했습니다.')}}
</script></html>"""


@router.get("/admin/handfonts", response_class=HTMLResponse)
def page(admin=Depends(get_optional_admin)):
    if not admin or admin.must_change_password:
        return RedirectResponse("/admin.html", 302)
    way = {"write": "화면에 바로 쓰기", "paper": "종이에 써서 찍기"}
    li = "".join(
        f'<li id="{escape(r["id"])}"><b>{escape(r["name"])}</b><small>'
        + escape(" / ".join(x for x in (r["maker"] or "제작자 이름 없음", r["at"][:16].replace("T", " "), way.get(r["way"], ""),
                                        f'{r["bytes"] / 1048576:.1f}MB', "라이선스 " + r["license"]) if x))
        + '</small><p hidden>오늘 아침엔 비가 내렸다. 우산을 깜빡하고 뛰어갔다.</p>'
        f'<button data-v="1">글씨 보기</button><a href="/api/handfonts/{escape(r["id"])}">폰트 받기</a><button>지우기</button></li>'
        for r in _rows())
    return HTMLResponse(PAGE % (li or "<li>아직 모인 폰트가 없습니다.</li>"), headers={"Cache-Control": "private, no-store"})
