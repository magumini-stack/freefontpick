"""폰트 찾기 엔진 서비스 — 이미지 → 글자 줄 → 비슷한 폰트.

앱(freefontpick)과 따로 도는 작은 FastAPI. 앱이 /api/find/* 로 받은 요청을 여기(FINDER_URL)로 넘긴다.
브라우저가 이 서비스에 직접 닿지는 않는다(컨테이너 안 주소).

    POST /find/detect   multipart image → {image_id, width, height, lines:[{i, quad, text, conf}]}
    POST /find/match    {image_id, line, text?} → {text, results:[{fid, w, name, maker, source, link, why}], verdict}
    GET  /find/render   ?fid=&w=&text=   → 그 폰트로 글자를 그린 PNG (타닥타닥 유료 폰트 파일은 안 나간다)
    POST /find/feedback {image_id, line, kind, fid?, w?, on, act?} → 사용자가 누른 '비슷해요'·'비슷한 게 없어요'와
                        결과를 눌러 본 것(kind=click, act=open 폰트 보기·design 디자인하기·more 이 느낌으로 더 보기)을 남긴다
    GET  /find/similar  ?fid=&w=&text=&style=&image_id=&line= → 그 폰트와 닮은 폰트들('이 느낌으로 더 보기', 폰트끼리 비교)
    GET  /find/paid_img ?f=<gid>.webp → 유료 후보 견본 그림(/data/paid/img, 검색엔진 색인 막음)
match 에 style(고딕·명조·손글씨·디스플레이)을 주면 처음 찾은 결과(15분 기억)를 그 갈래로 걸러 다시 세운다(갈래 칩).
match 응답의 paid = '비슷한 유료 폰트'(산돌구름 견본, 2026-11-30) — 별도 칸이라 results·갈래·조이기와 섞이지 않는다. 파일이 폰트가 아니라
산돌구름이 기본으로 보여 주는 견본 문장 그림(폰트마다 굵기별 한 장 — 굵기별 견본이 없는 폰트는 기본 굵기 한 장)의 줄 벡터라서,
질의 줄 벡터와 코사인만 잰다(_paid_lane). 폰트 하나는 가장 닮은 굵기 하나로 세고 그 굵기 그림(굵기 이름 wl)을 보여 준다.
자료는 /data/paid(build_paid.py 가 만듦, 저장소에는 없음)가 있을 때만 켜지고, 없으면 paid 가 비어 화면이 칸을 숨긴다.
날짜별 사용 수는 /data/usage.json(한국 시각 날짜 → 항목별 수) — 숫자만, 이미지·글자·접속 주소는 남기지 않는다.
    GET  /find/health

실험실(Desktop\\projects\\fontfinder-lab)의 engine_v0.py·typo.py·finder.py 를 그대로 옮겨 쓴다.
폰트 목록(/data/catalog.json)·폰트 파일(/data/fonts)·글자 묶음 캐시(/data/stacks)는 build_catalog.py 가 만든다.
메모리: 서버가 2GB 라 폰트는 지연 로드, 글자 묶음은 FINDER_MAX_STACKS(기본 30)개만 들고 있는다(≈ 400~500MB).
"""
import hashlib
import io
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import cv2
import numpy as np
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from PIL import Image, ImageDraw, ImageOps
from pydantic import BaseModel

import engine_v0 as E
import finder as F

DATA = os.environ.get("FINDER_DATA", "/data")
CATALOG = os.environ.get("FINDER_CATALOG", os.path.join(DATA, "catalog.json"))   # 로컬 시험은 실험실 목록을 가리킬 수 있다
os.environ.setdefault("FINDER_MODELS", os.path.join(DATA, "models"))              # OCR 모델 파일 3개(finder.py) — 데이터와 같이 올린다
MAX_UPLOAD = 8 * 1024 * 1024        # 8MB
MAX_SIDE = 1600                     # 이보다 크면 줄여서 본다(OCR 은 어차피 줄여 본다)
IMAGE_TTL = 15 * 60                 # 올린 이미지는 15분만 들고 있는다(줄을 고르는 동안)
MAX_IMAGES = 20                     # JPEG 로 눌러 두므로 한 장 0.3~1MB — 40장 그대로 두면 RGB 배열로 300MB 였다
RENDER_CACHE = 300
LATIN_KO = 3                        # 영문 줄에서 영어 폰트 뒤에 보여 줄 '영문이 비슷한 한글 폰트' 수
RIX_SHOW = 3                        # 무료·타닥타닥 뒤에 붙일 '비슷한 RixFont' 수(완전 같은 RixFont 는 맨 위 — 엔진 rix_exact)
# 너무 안 비슷한 후보 빼기(2026-10-14 사용자님 "너무 안 비슷한 것들까지 올라오고 있어, 조금 타이트하게") — _tighten
TIGHT_GAP = float(os.environ.get("TIGHT_GAP", "0.20"))
TIGHT_MIN = 3
TDTD_ABOUT = "https://tdtd.io/fonts/about"   # 타닥타닥 폰트정보(폰트보기) 페이지 — #f=<해시> 로 폰트 하나를 짚는다
# '비슷해요' 기록(2026-09-23 사용자님 4번) — 순위를 실제 질문으로 다시 가르칠 자료. 이미지·읽은 글자는 남기지 않고
# 숫자만: 글자 모양의 느낌 수치 128개 + 후보 30개의 모양 점수·느낌 코사인 + 누른 폰트. 한 줄에 JSON 하나.
FEEDBACK = os.environ.get("FINDER_FEEDBACK", os.path.join(DATA, "feedback", "feedback.jsonl"))
# 날짜별 사용 수(2026-09-28 사용자님) — 에그호스팅 연결로 이 파일을 읽어 본다. 날짜는 한국 시각(서머타임 없어 +9 고정).
#   detect 이미지 올림 · detect_nolines 그중 글자 줄을 못 찾음 · detect_sec 올림 처리 초 합
#   match 줄 찾기 · match_sec 줄 찾기 초 합(앞 요청 기다린 시간 포함) · match_latin 영문 줄 · match_loose 똑같은 폰트 없이
#   느낌이 비슷한 것만 · match_edit 읽은 글자를 고쳐서 다시 찾음 · similar/none '비슷해요'/'비슷한 게 없어요'(…_off 는 취소)
#   match_style 갈래 칩(10/22 화면에서 뺌) · more '이 느낌으로 더 보기'(more_sec 초 합, more_style 그 화면에서 갈래 칩)
#   match_chunked 긴 줄(10자 넘게)을 7~9자 조각으로 쪼개 찾은 수(엔진 rank_line, 10/22)
#   match_hand 손글씨 사진으로 보고 사진 글자와 나란히 보여 준 수 · click_open/click_design/click_more 결과를 눌러 본 수(11/3)
#   match_paid 비슷한 유료 폰트(산돌구름 견본) 칸이 나간 수 · click_paid 그 칸의 '산돌구름에서 보기'를 누른 수(11/30)
USAGE = os.environ.get("FINDER_USAGE", os.path.join(DATA, "usage.json"))
# 손글씨 사진(2026-11-03 사용자님 2번 "손글씨는 고르기 쉽게") — 결과 위 5개 중 갈래를 아는 폰트의 60% 이상이 손글씨·캘리면
# 화면이 후보마다 사진 글자와 나란히 크게 보여 준다(_is_hand). 순서는 그대로 — 위 5개를 결이 겹치지 않게 섞는 것도
# 실험실에서 재 봤지만(판단 손글씨 33줄) 위 3개·5개 안에 비슷한 게 드는 비율이 85%·91% 그대로였다.
HAND = {"손글씨", "캘리"}
# 결과를 눌러 본 것(2026-11-03 사용자님 1번 "방문자들의 선택으로 배우기") — '비슷해요'와 같은 기록 파일에 kind=click 으로
CLICK_ACTS = ("open", "design", "more", "paid")
# 비슷한 유료 폰트(2026-11-30 사용자님 "그 방식으로 진행해줘") — 산돌구름 견본 문장 그림(폰트마다 하나)을 같은 눈(eyeline.main)으로 잰 줄 벡터와
# 사진 줄 벡터의 코사인. 실제 사진 111줄에서 후보 그림을 눈으로 보고 정한 바닥값: 0.60 이상이면 결이 닮은 후보가 대부분이었고,
# 0.55 아래는 그냥 굵은 고딕이라서 나온 것이 늘었다. 바닥을 넘는 질의는 54%(평균 1.2개). 1위보다 PAID_GAP 넘게 낮은 후보는 뺀다.
# 산돌구름 무료 폰트 코너 자료는 쓰지 않는다(사용자님 지시) — build_paid.py 가 이미 뺐다.
PAID_DIR = os.environ.get("FINDER_PAID", os.path.join(DATA, "paid"))
PAID_SHOW = 3
PAID_FLOOR = float(os.environ.get("PAID_FLOOR", "0.60"))
PAID_GAP = 0.10
KST = timezone(timedelta(hours=9))

app = FastAPI(title="freefontpick finder")
_db = None
_tf = None
_lock = threading.Lock()            # 무거운 일은 한 번에 하나(2코어 서버)
_images = {}                        # image_id → dict(img, lines, t)
_renders = {}                       # (fid, w, text) → png bytes
_fb_lock = threading.Lock()
_usage_lock = threading.Lock()
_usage = None                       # 날짜 → {항목: 수} (usage.json 을 처음 셀 때 읽어 온다)


def _count(**inc):
    """오늘(한국 시각) 항목별 수를 더하고 usage.json 에 바로 쓴다. 세다가 실패해도 찾기는 그대로 돈다."""
    global _usage
    try:
        day = datetime.now(KST).strftime("%Y-%m-%d")
        with _usage_lock:
            if _usage is None:
                try:
                    _usage = json.load(open(USAGE, encoding="utf-8"))
                except Exception:
                    _usage = {}
            d = _usage.setdefault(day, {})
            for k, v in inc.items():
                d[k] = round(d.get(k, 0) + v, 1) if isinstance(v, float) else d.get(k, 0) + v
            tmp = USAGE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(_usage, f, ensure_ascii=False, indent=1, sort_keys=True)
            os.replace(tmp, USAGE)
    except Exception as e:
        print("사용 수 못 셈:", e, flush=True)


def _engine():
    global _db, _tf
    if _db is None:
        with _lock:
            if _db is None:
                if not os.path.exists(CATALOG):        # 배포 직후 build_catalog.py 를 아직 안 돌린 상태
                    raise FileNotFoundError("폰트 목록이 없습니다: %s — build_catalog.py 를 돌리세요" % CATALOG)
                os.environ.setdefault("FINDER_MAX_STACKS", "30")
                db = E.FontDB(CATALOG)                 # 목록부터 — 실패하면 OCR 모델을 헛되이 올리지 않는다
                _tf = F.TextFinder()
                _db = db
    return _db, _tf


def _ready():
    """엔진을 올린다. 목록이 없거나 못 열면 503 — 화면은 '지금은 자동 찾기를 쓸 수 없어요'로 보여 준다."""
    try:
        return _engine()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(503, "자동 찾기를 준비하는 중입니다: %s" % e)


def _gc_images():
    now = time.time()
    for k in [k for k, v in _images.items() if now - v["t"] > IMAGE_TTL]:
        _images.pop(k, None)
    while len(_images) > MAX_IMAGES:
        _images.pop(next(iter(_images)), None)


@app.on_event("startup")
def _warm():
    """컨테이너가 뜨면 바로 엔진(폰트 목록·글자표·OCR 모델)을 올려 둔다 — 첫 요청이 기다리지 않게.
    목록이 아직 없으면(배포 직후) 조용히 넘어가고, 첫 요청 때 다시 해 본다."""
    def go():
        try:
            db, _ = _engine()
        except Exception as e:
            print("엔진 미리 올리기 건너뜀:", e, flush=True)
            return
        # 느낌 벡터(2단계, feel.py): 굵기마다 기준 벡터를 뒤에서 만든다(처음 한 번 몇 분, 다음부터는 /data 캐시에서 1초).
        # 다 될 때까지 엔진은 느낌 점수 없이 돈다(FEEL_REFS_BG=1).
        if E.FEEL_ON:
            try:
                import feel
                if feel.available():
                    for script in ("ko", "lat"):              # 한글 기준 → 영문 기준(영문만 있는 줄에 쓴다)
                        t0 = time.time()
                        feel.refs(db, log=lambda m: print(m, flush=True), script=script)
                        print("느낌 기준 벡터(%s) 준비 끝: %d개 (%.0fs)" % (script, len(db.items), time.time() - t0), flush=True)
            except Exception as e:
                print("느낌 기준 벡터 못 만듦:", e, flush=True)
        # 새 눈 기준 벡터('이 느낌으로 더 보기' — 폰트끼리 견줌, 2026-10-21): 처음 한 번 10분 남짓, 다음부터 /data 캐시.
        # 2026-11-02 부터 '더 보기'는 새 눈 3(eyeline.sim) — 모델이 바뀌면 처음부터 다시 만든다(그동안 '더 보기'는 느낌만으로).
        if E.EYE_ON:
            try:
                import eyeline
                if eyeline.sim.available():
                    for script in ("ko", "lat"):
                        t0 = time.time()
                        eyeline.refs(db, E, script=script, log=lambda m: print(m, flush=True))
                        print("새 눈 기준 벡터(%s) 준비 끝: %d개 (%.0fs)" % (script, len(db.items), time.time() - t0), flush=True)
            except Exception as e:
                print("새 눈 기준 벡터 못 만듦:", e, flush=True)
    threading.Thread(target=go, daemon=True).start()


def _eye_ok():
    try:
        import eyeline
        return eyeline.available()
    except Exception:
        return False


# ── 비슷한 유료 폰트(산돌구름 견본) ─────────────────────────────────────────
_paid = None                        # None = 아직 안 읽음 · False = 자료 없음/못 씀(1분 뒤 다시 본다) · dict = 읽음
_paid_t = 0.0


def _pnorm(s):
    return re.sub(r"[\s\-_·.()\[\]'\"]+", "", (s or "").lower())


_PSTOP = ("regular", "bold", "light", "medium", "thin", "black", "big", "small", "basic", "outline", "체", "고딕", "굵기", "vf", "variable")


def _pcore(s):
    s = _pnorm(s)
    for w in _PSTOP:
        s = s.replace(w, "")
    return s


def _paid_load(db):
    """/data/paid 의 유료 후보를 읽는다(처음 한 번). 자료가 없거나 눈 모델이 다르면 None — 칸이 없는 것처럼 돈다.
    우리 목록(폰트픽·타닥타닥·RixFont)과 이름이 같은 산돌 폰트는 뺀다(같은 폰트가 유료로 또 나오지 않게)."""
    global _paid, _paid_t
    if _paid and isinstance(_paid, dict):
        return _paid
    if _paid is False and time.time() - _paid_t < 60:        # 자료를 나중에 올려도 재시작 없이 1분 안에 켜진다
        return None
    _paid_t = time.time()
    try:
        meta = json.load(open(os.path.join(PAID_DIR, "paid.json"), encoding="utf-8"))
        import eyeline
        want = meta.get("model_md5")
        if want and want != hashlib.md5(open(eyeline.main.path, "rb").read()).hexdigest():
            raise RuntimeError("벡터를 만든 눈 모델과 지금 눈 모델이 다릅니다 — build_paid.py 를 다시 돌리세요")
        V = np.load(os.path.join(PAID_DIR, "paid_ko.npz"))["vecs"].astype(np.float32)
        items = meta["items"]
        if len(V) != len(items):
            raise RuntimeError("paid.json 과 paid_ko.npz 개수가 다릅니다")
        ours = set()
        for info in db.info.values():
            ours.add(_pnorm(info["name"]))
            c = _pcore(info["name"])
            if len(c) >= 3:
                ours.add(c)
        keep = []
        for k, it in enumerate(items):
            names = [_pnorm(it["n"]), _pnorm(it["e"])]
            cores = [c for c in (_pcore(it["n"]), _pcore(it["e"])) if len(c) >= 3]
            if any(n and n in ours for n in names) or any(c in ours for c in cores):
                continue
            keep.append(k)
        kept = [items[k] for k in keep]
        _paid = dict(items=kept, V=V[keep], g=np.array([it["g"] for it in kept], np.int64), base=meta.get("base", "https://www.sandollcloud.com"),
                     sentence=meta.get("sentence", ""))
        nfam = len({it["g"] for it in kept})
        print("유료 후보(산돌구름 견본) 폰트 %d개·그림 %d장 읽음 (우리 목록과 이름이 같은 그림 %d장 뺌)" % (nfam, len(kept), len(items) - len(keep)), flush=True)
    except FileNotFoundError:
        _paid = False
    except Exception as e:
        print("유료 후보 자료를 못 씀:", e, flush=True)
        _paid = False
    return _paid or None


def _paid_lane(db, r):
    """사진 줄 → 비슷한 유료 폰트 (items 목록, 기록용 dict). 영문 줄·눈이 꺼졌거나 자료가 없으면 ([], None).
    기록용 dict = {best: 가장 높은 코사인, shown: [[그림 파일, 코사인]]} — 바닥값을 나중에 다시 맞추려고 '비슷해요' 기록에 같이 남긴다."""
    P = _paid_load(db)
    if P is None or r.get("latin"):
        return [], None
    ctx = E._eye_ctx(dict(glyphs=r.get("glyphs") or [], text=r.get("text")))
    if ctx is None:
        return [], None
    sims = P["V"] @ ctx[0]
    # 폰트 하나에 굵기별 그림이 여럿일 수 있다(2026-12-01) — 폰트마다 가장 닮은 굵기 하나만 세고, 그 굵기 그림을 보여 준다.
    order, seen, pick = np.argsort(-sims), set(), []
    for k in order:
        g = int(P["g"][k])
        if g in seen:
            continue
        seen.add(g)
        pick.append(int(k))
        if len(pick) >= PAID_SHOW:
            break
    best = float(sims[pick[0]])
    keep = [k for k in pick if sims[k] >= max(PAID_FLOOR, best - PAID_GAP)]
    out = []
    for k in keep:
        it = P["items"][k]
        out.append(dict(key=it["img"], name=it["n"] or it["e"], brand=it["b"], img=it["img"], w=it["w"], h=it["h"], wl=it.get("wl", ""),
                        link="%s/font/%d/%s" % (P["base"], it["g"], quote(it["slug"], safe=""))))
    return out, dict(best=round(best, 3), shown=[[it["key"], round(float(sims[k]), 3)] for it, k in zip(out, keep)])


def _eye_sim():
    """'더 보기'·꼭지 머리를 맡은 눈의 크기 판(새 눈 3 = 'g128'), 따로 없으면 False."""
    try:
        import eyeline
        return eyeline.sim.geom if eyeline.sim is not eyeline.main else False
    except Exception:
        return False


@app.get("/find/health")
def health():
    try:
        db, _ = _engine()
        return {"ok": True, "faces": len(db.items), "images": len(_images),
                "feel": getattr(db, "_feel_refs", None) is not None,
                "feel_lat": getattr(db, "_feel_refs_lat", None) is not None,
                "eye": bool(E.EYE_ON and _eye_ok()),
                "eye_sim": _eye_sim(),
                "eye_refs": getattr(db, "_eye_refs", None) is not None,
                "paid": len({it["g"] for it in (_paid_load(db) or {}).get("items", [])}),            # 유료 후보 폰트 수
                "paid_imgs": len((_paid_load(db) or {}).get("items", []))}                         # 그림(굵기별 견본 포함) 수
    except Exception as e:                                        # 목록이 아직 없으면
        return JSONResponse({"ok": False, "error": str(e)}, status_code=503)


@app.post("/find/detect")
async def detect(image: UploadFile = File(...)):
    t0 = time.time()
    raw = await image.read()
    if not raw or len(raw) > MAX_UPLOAD:
        raise HTTPException(413, "이미지는 8MB 까지만 받습니다")
    try:
        im = Image.open(io.BytesIO(raw))
        im = ImageOps.exif_transpose(im).convert("RGB")
    except Exception:
        raise HTTPException(415, "이미지 파일이 아닙니다(JPG·PNG·WEBP)")
    if max(im.size) > MAX_SIDE:
        s = MAX_SIDE / max(im.size)
        im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)
    img = np.asarray(im)
    db, tf = _ready()
    with _lock:
        lines = tf.find_lines(img)
    lines = [ln for ln in lines if ln["conf"] >= 0.3 and len([c for c in ln["chars"] if E.usable(c[0])]) >= 2]
    image_id = secrets.token_urlsafe(12)
    _gc_images()
    # RGB 배열(최대 1600² × 3 = 7.7MB)로 들고 있지 않고 JPEG 로 눌러 둔다 — 700MB 울타리에서 여러 사람이 올리면 위험했다
    ok, jpg = cv2.imencode(".jpg", img[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 95])
    _images[image_id] = dict(jpg=jpg.tobytes(), lines=lines, t=time.time())
    _count(detect=1, detect_sec=round(time.time() - t0, 1), **({} if lines else {"detect_nolines": 1}))
    return {
        "image_id": image_id, "width": int(img.shape[1]), "height": int(img.shape[0]),
        "lines": [dict(i=i, quad=[[float(x), float(y)] for x, y in ln["quad"]], text=ln["text"], conf=round(float(ln["conf"]), 3))
                  for i, ln in enumerate(lines)],
    }


class MatchReq(BaseModel):
    image_id: str
    line: int
    text: str | None = None          # 사용자가 고친 글자(있으면 이 글자로 자르고 그린다)
    top: int = 8
    style: str | None = None         # 갈래 칩(고딕·명조·손글씨·디스플레이) — 처음 찾은 결과를 그 갈래로 걸러 다시 세운다


# 갈래 칩을 누를 때 엔진(글자 견주기)을 다시 돌리지 않도록 찾은 결과를 이미지 기록 옆에 둔다(이미지와 함께 15분 뒤 지워진다).
# 다시 세우는 데 필요한 것만 — 글자 마스크·모든 굵기 순위·읽은 글자 등(줄 하나 0.5MB 안팎).
RUN_KEYS = ("res_all", "shown", "glyphs", "text", "rix_exact", "latin", "verdict", "explain", "chunks")


@app.post("/find/match")
def match(req: MatchReq):
    t0 = time.time()
    rec = _images.get(req.image_id)
    if rec is None:
        raise HTTPException(410, "이미지가 지워졌습니다. 다시 올려 주세요")
    if not (0 <= req.line < len(rec["lines"])):
        raise HTTPException(400, "없는 줄입니다")
    ln = rec["lines"][req.line]
    db, tf = _ready()
    chars = [(c[0], c[2]) for c in ln["chars"]]
    base_conf = float(ln["conf"])
    text_override = (req.text or "").strip()[:40] or None
    if text_override:
        chars = _chars_for_text(ln, text_override)
        base_conf = 1.0                                   # 사람이 고친 글자는 다시 읽은 것보다 믿는다
    style = req.style if req.style in E.STYLE_CHIPS else None
    runs = rec.setdefault("runs", {})
    key = (req.line, text_override or "")
    with _lock:
        r = runs.get(key)
        fresh = r is None
        if fresh:
            img = cv2.imdecode(np.frombuffer(rec["jpg"], np.uint8), cv2.IMREAD_COLOR)[:, :, ::-1]
            r = E.rank_line(db, img, ln["quad"], chars, top=max(3, min(12, req.top)),
                                ocr=tf.recognize, base_conf=base_conf)
            r = {k: r.get(k) for k in RUN_KEYS}
            runs[key] = r
        if "paid" not in r:                                   # 비슷한 유료 폰트(산돌구름 견본) — 줄마다 한 번만 재서 기억
            r["paid"], r["paid_ctx"] = _paid_lane(db, r)
        shown = E.relist(db, r, style) if style else (r.get("shown") or [])
        feel = _feel_of(db, r)
        ctx = _fb_context(db, r, feel)
        ctx["paid"] = r.get("paid_ctx")
        out, cut = _results(db, r, shown, req.top, feel)
        ctx["eye"] = _eye_scores(db, r, [_face_index(db, x["fid"], x["w"]) for x in out])
    text = text_override or r.get("text") or ln["text"]
    hand = not r.get("latin") and _is_hand(db, out)
    ctx["shown"] = [[x["fid"], x["w"]] for x in out]
    ctx["style"] = style
    ctx["hand"] = hand
    rec.setdefault("fb", {})[req.line] = ctx
    inc = dict(match=1, match_sec=round(time.time() - t0, 1)) if fresh else dict(match_style=1)
    if fresh and r.get("latin"):
        inc["match_latin"] = 1
    if fresh and r.get("verdict") == "loose":
        inc["match_loose"] = 1
    if fresh and text_override:
        inc["match_edit"] = 1
    if fresh and (r.get("chunks") or 1) > 1:
        inc["match_chunked"] = 1                          # 긴 줄을 7~9자 조각으로 쪼개 찾은 수(10/22)
    if cut:
        inc["tight_cut"] = cut                            # 느낌이 너무 멀어 뺀 후보 수(하루 합)
    if fresh and hand:
        inc["match_hand"] = 1
    if fresh and r.get("paid"):
        inc["match_paid"] = 1                             # 비슷한 유료 폰트 칸이 나간 수(11/30)
    _count(**inc)
    return {"text": text, "read": ln["text"], "verdict": r.get("verdict"), "style": style, "results": out, "hand": hand,
            "paid": r.get("paid") or []}


def _face_index(db, fid, w):
    """화면 결과의 (폰트 id 글자, 굵기) → 목록 굵기 번호 또는 None."""
    m = getattr(db, "_face_i", None)
    if m is None:
        m = db._face_i = {(it["fid"], it["weight"]): i for i, it in enumerate(db.items)}
    return m.get((_fid_of(db, fid), int(w)))


def _is_hand(db, out):
    """손글씨 사진인가 — 결과 위 5개(RixFont·영문 묶음 빼고) 중 갈래를 아는 폰트가 둘 이상이고 그 60% 이상이 손글씨·캘리.
    갈래 표가 없는 타닥타닥·RixFont 는 세지 않는다. 실험실 판단 113줄(정답 갈래를 앎)에서 손글씨 사진 33장 중 19장을 잡고
    손글씨가 아닌 80장 중 3장을 잘못 잡았다 — 틀려도 화면 모양만 달라진다."""
    top = [x for x in out if x.get("group") is None][:5]
    known = [c for c in (db.cats.get(_fid_of(db, x["fid"]), set()) for x in top) if c]
    return len(known) >= 2 and sum(bool(c & HAND) for c in known) / len(known) >= 0.6


def _eye_scores(db, r, faces):
    """보여 준 후보마다 사진 결과에 쓰는 눈(새 눈 2)의 코사인 — 눌러 본 기록으로 나중에 느낌·눈 섞는 무게를 맞추려고.
    엔진이 방금 같은 글자로 그린 후보 벡터가 캐시에 있어 질의 벡터 한 번 값이다. 못 재면 None."""
    try:
        ctx = E._eye_ctx(dict(glyphs=r.get("glyphs") or [], text=r.get("text")))
        if ctx is None:
            return None
        import eyeline
        q, text = ctx
        V = eyeline.cand_vecs(db, [i for i in faces if i is not None], text, E)
        return [None if i is None or i not in V else round(float(V[i] @ q), 4) for i in faces]
    except Exception:
        return None


def _fid_of(db, fid):
    """문자열 폰트 id → 목록의 id(폰트픽은 숫자, 타닥타닥·RixFont 는 글자)."""
    m = getattr(db, "_fid_str", None)
    if m is None:
        m = db._fid_str = {str(k): k for k in db.info}
    return m.get(str(fid))


def _results(db, r, shown, top, feel):
    """엔진 목록 → 화면 결과 [{fid, w, name, maker, source, link, why, group}], 조이기로 뺀 수.
    RixFont(2026-10-14 사용자님): 완전 같은 것만 앞에(엔진이 맨 위에 둠), 비슷한 것은 무료·타닥타닥 뒤 'rix' 묶음으로."""
    face_of = {(it["fid"], it["weight"]): it for it in db.items}
    rix_exact = set(r.get("rix_exact") or [])
    is_rix = lambda x: db.info[x[1]]["source"] == "rix" and x[1] not in rix_exact
    main = [x for x in shown if not is_rix(x)]
    rix = [x for x in shown if is_rix(x)][:RIX_SHOW]
    latin = bool(r.get("latin"))
    if latin:
        # 영문 줄(2026-09-26 사용자님): 영어 폰트 중에서 먼저, 그다음 한글 폰트에 든 영문 — 화면은 두 묶음으로
        en = [x for x in main if db.info[x[1]]["is_english"]][:top]
        ko = [x for x in main if not db.info[x[1]]["is_english"]][:LATIN_KO]
        picked = [(x, "en") for x in en] + [(x, "ko") for x in ko]
    else:
        picked = [(x, None) for x in main[:top]]
    picked += [(x, "rix") for x in rix]
    n_all = len(picked)
    if not latin:
        # 영문 줄은 판단 자료가 없어 그대로 둔다 — 0.2 로 자르면 Pacifico 줄에서 Dancing Script·Lobster 같은 필기체까지 빠졌다
        picked = _tighten(picked, feel)
    out = []
    for (score, fid, w, name), group in picked:
        info = db.info[fid]
        link = info["link"]
        it = face_of.get((fid, int(w)))
        if info["source"] == "tdtd" and it and it.get("h"):
            # 타닥타닥 폰트정보 페이지(tdtd.io/fonts/about)의 그 폰트 카드로 바로 스크롤 — fontview.js 가 #f= 을 읽는다
            link = TDTD_ABOUT + "#f=" + it["h"]
        out.append(dict(fid=str(fid), w=int(w), name=name, maker=info["maker"], source=info["source"],
                        link=link, why=E.explain_text((r.get("explain") or {}).get(fid)), group=group))
    return out, n_all - len(picked)


@app.get("/find/similar")
def similar(fid: str, w: int, text: str, style: str | None = None, image_id: str | None = None,
            line: int | None = None, top: int = 5):
    """'이 느낌으로 더 보기'(2026-10-21 사용자님 3번) — 사진이 아니라 고른 폰트와 닮은 폰트들. 무료·타닥타닥은 섞어 닮은 순,
    RixFont 는 뒤 묶음(match 와 같은 모양). 새 눈 기준 벡터를 만드는 중(서버 뜬 직후)이면 느낌 기준만으로 잰다."""
    t0 = time.time()
    db, _ = _ready()
    f = _fid_of(db, fid)
    if f is None:
        raise HTTPException(404, "없는 폰트입니다")
    text = (text or "").strip()[:40]
    style = style if style in E.STYLE_CHIPS else None
    with _lock:
        shown = E.similar(db, f, int(w), text, style=style)
    out, _ = _results(db, dict(latin=E.is_latin_text(text)), shown, max(3, min(12, top)), (None, None, None))
    # 이 화면에서 누른 '비슷해요'도 남길 수 있게 — 사진 줄 기록(fb)에 '더 보기'로 보여 준 폰트를 붙여 둔다
    if image_id and line is not None:
        ctx = (_images.get(image_id) or {}).get("fb", {}).get(int(line))
        if ctx is not None:
            more = ctx.setdefault("more", [])
            for x in out:
                if [x["fid"], x["w"]] not in more:
                    more.append([x["fid"], x["w"]])
    it = next((x for x in db.items if x["fid"] == f and x["weight"] == int(w)), None)
    _count(more=1, more_sec=round(time.time() - t0, 1), **({"more_style": 1} if style else {}))
    return {"anchor": dict(fid=str(f), w=int(w), name=it["name"] if it else db.info[f]["name"],
                           source=db.info[f]["source"], maker=db.info[f]["maker"]),
            "style": style, "results": out, "eye_refs": getattr(db, "_eye_refs", None) is not None}


def _feel_of(db, r):
    """질의 글자의 느낌 — (질의 벡터, 굵기별 코사인, {(fid, 굵기): 번호}). 못 재면(기준 벡터를 만드는 중 등) 셋 다 None."""
    try:
        return E._feel_sims(db, r.get("glyphs") or [])
    except Exception:
        return None, None, None


def _tighten(picked, feel):
    """너무 안 비슷한 후보를 뺀다 — picked: [((점수, fid, 굵기, 이름), 묶음)] 화면 순서 그대로.

    느낌 코사인이 앞 묶음(무료·타닥타닥) 상위 3개 중 가장 높은 값보다 TIGHT_GAP 넘게 낮으면 뺀다.
    RixFont 묶음도 같은 잣대로 거른다. 앞 묶음 1위는 늘 남기고, 앞 묶음은 3개까지는 채운다. 지금은 한글 줄에만 쓴다(match).
    고른 근거(실험실 tight_eval.py, 9/23 사용자님 판단 23줄 — 정답 폰트를 뺀 대체 폰트 찾기):
      · 기준보다 0.2 넘게 낮은 후보는 '아님' 16 · '비슷함' 1. 모양 점수 배수로는 '아님'·'비슷함'이 갈리지 않았다.
      · 0.20 이면 '아님' 91개 중 16개가 빠지고 '비슷함' 75개는 하나도 안 빠진다(0.18 은 19개 빠지고 2개 잃음).
      · 정답 폰트가 목록에 있을 때(같은 23줄)는 정답이 잘린 줄이 없고, 앞 묶음 8 → 평균 6.7개, RixFont 3 → 1.8개.
    느낌을 못 쟀으면 그대로 둔다."""
    _, sims, face_i = feel
    if sims is None or not face_i or TIGHT_GAP <= 0 or not picked:
        return picked

    def cos(p):
        i = face_i.get((p[0][1], p[0][2]))
        return None if i is None else float(sims[i])

    lead = picked[0][1]
    head = [p for p in picked if p[1] == lead]
    cs = [c for c in (cos(p) for p in head[:3]) if c is not None]
    if not cs:
        return picked
    floor = max(cs) - TIGHT_GAP
    kept = [p for i, p in enumerate(picked) if i == 0 or (cos(p) is not None and cos(p) >= floor)]
    short = TIGHT_MIN - sum(1 for p in kept if p[1] == lead)
    if short > 0:
        add = [p for p in head if p not in kept][:short]
        kept = sorted(kept + add, key=picked.index)
    return kept


def _fb_context(db, r, feel=None):
    """'비슷해요'를 누르면 남길 숫자들 — 질의 느낌 벡터와 후보 30개(폰트마다 가장 나은 굵기)의 모양 점수·느낌 코사인."""
    qv, sims, face_i = feel if feel is not None else _feel_of(db, r)
    seen, cands = set(), []
    for sc, fid, w, _ in r.get("res_all") or r.get("res") or []:     # res 는 보여 줄 개수로 잘려 있다
        if fid in seen:
            continue
        seen.add(fid)
        i = face_i.get((fid, w)) if face_i else None
        cands.append([str(fid), int(w), round(float(sc), 3),
                      None if i is None or sims is None else round(float(sims[i]), 4)])
        if len(cands) >= 30:
            break
    return dict(qid=secrets.token_hex(6), q=None if qv is None else [round(float(x), 4) for x in qv],
                cands=cands, verdict=r.get("verdict"), n=len(r.get("glyphs") or []))


class FeedbackReq(BaseModel):
    image_id: str
    line: int
    kind: str                        # "similar"(이 후보가 비슷해요) · "none"(비슷한 게 없어요) · "click"(결과를 눌러 봄)
    fid: str | None = None
    w: int | None = None
    on: bool = True                  # 다시 누르면 취소 — false 로 한 줄 더 남긴다
    act: str | None = None           # click 일 때 — open(폰트 보기) · design(이 폰트로 디자인하기) · more(이 느낌으로 더 보기)


@app.post("/find/feedback")
def feedback(req: FeedbackReq):
    rec = _images.get(req.image_id)
    ctx = (rec or {}).get("fb", {}).get(req.line)
    if ctx is None:
        raise HTTPException(410, "시간이 지나 남길 수 없어요")
    if req.kind not in ("similar", "none", "click"):
        raise HTTPException(400, "kind 는 similar·none·click")
    if req.kind == "click" and req.act not in CLICK_ACTS:
        raise HTTPException(400, "act 는 open·design·more")
    pos, via = None, None
    if req.kind == "click" and req.act == "paid":
        # 비슷한 유료 폰트 칸의 '산돌구름에서 보기' — fid 는 보여 준 그림 파일 이름(ctx["paid"]["shown"])
        pos = next((k for k, (key, _) in enumerate((ctx.get("paid") or {}).get("shown", [])) if key == req.fid), None)
        if pos is None:
            raise HTTPException(400, "보여 준 후보가 아닙니다")
        via = "paid"
    elif req.kind in ("similar", "click"):
        pos = next((k for k, (f, w) in enumerate(ctx["shown"]) if f == req.fid and w == req.w), None)
        if pos is None:
            if [req.fid, req.w] in ctx.get("more", []):
                via = "more"                                  # '이 느낌으로 더 보기'에서 누름
            else:
                raise HTTPException(400, "보여 준 후보가 아닙니다")
    row = dict(t=time.strftime("%Y-%m-%d"), kind=req.kind, on=bool(req.on), fid=req.fid, w=req.w, pos=pos, via=via,
               **({"act": req.act} if req.kind == "click" else {}), **{k: v for k, v in ctx.items() if k != "more"})
    line = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
    with _fb_lock:
        os.makedirs(os.path.dirname(FEEDBACK), exist_ok=True)
        with open(FEEDBACK, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    _count(**{("click_" + req.act) if req.kind == "click" else (req.kind + ("" if req.on else "_off")): 1})
    return {"ok": True}


def _chars_for_text(ln, text):
    """사용자가 고친 글자에 맞춘 글자 상자 — 글자 수가 같으면 읽은 상자 자리를 그대로, 아니면 줄 폭을 고르게 나눈다."""
    old = [c for c in ln["chars"] if not c[0].isspace()]
    new = [ch for ch in text if not ch.isspace()]
    if len(old) == len(new):
        return [(ch, c[2]) for ch, c in zip(new, old)]
    q = np.asarray(ln["quad"], float)
    left, right = q[0], q[1]
    lb, rb = q[3], q[2]
    n = max(1, len(new))
    boxes = []
    for k, ch in enumerate(new):
        a, b = k / n, (k + 1) / n
        p0, p1 = left + (right - left) * a, left + (right - left) * b
        p3, p2 = lb + (rb - lb) * a, lb + (rb - lb) * b
        boxes.append((ch, [p0.tolist(), p1.tolist(), p2.tolist(), p3.tolist()]))
    return boxes


@app.get("/find/paid_img")
def paid_img(f: str):
    """유료 후보 견본 그림 — /data/paid/img/<gid>.webp 또는 굵기별 <gid>_<순서>.webp. 파일 이름이 이 꼴인 것만, 검색엔진 색인은 막는다."""
    if not re.fullmatch(r"\d{1,12}(_\d{1,3})?\.webp", f):
        raise HTTPException(404, "없는 그림")
    p = os.path.join(PAID_DIR, "img", f)
    if not os.path.isfile(p):
        raise HTTPException(404, "없는 그림")
    return FileResponse(p, media_type="image/webp", headers={"Cache-Control": "public, max-age=86400", "X-Robots-Tag": "noindex, nofollow"})


@app.get("/find/render")
def render(fid: str, w: int, text: str, h: int = 56):
    db, _ = _ready()
    text = (text or "").strip()[:40] or "폰트"
    h = max(24, min(96, int(h)))
    key = (fid, int(w), text, h)
    png = _renders.get(key)
    if png is None:
        fid_key = int(fid) if fid.isdigit() else fid
        i = next((k for k, it in enumerate(db.items) if it["fid"] == fid_key and it["weight"] == int(w)), None)
        if i is None:
            raise HTTPException(404, "없는 폰트")
        font = db.font(i)
        if font is None:
            raise HTTPException(404, "폰트를 열 수 없습니다")
        f = font.font_variant(size=h)
        width = int(f.getlength(text)) + 24
        im = Image.new("RGBA", (max(48, width), int(h * 1.45)), (0, 0, 0, 0))
        ImageDraw.Draw(im).text((12, int(h * 1.12)), text, font=f, fill=(17, 17, 17, 255), anchor="ls")
        b = io.BytesIO()
        im.save(b, "PNG", optimize=True)
        png = b.getvalue()
        if len(_renders) >= RENDER_CACHE:
            _renders.pop(next(iter(_renders)))
        _renders[key] = png
    return Response(png, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})
