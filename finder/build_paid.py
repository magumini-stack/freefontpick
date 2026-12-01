"""산돌구름 견본 캡처 → 폰트 찾기 '비슷한 유료 폰트' 칸 자료 (2026-11-30, 사용자님 "그 방식으로 진행해줘").

캡처 폴더(projects\\폰트픽\\산돌견본_2026-11-27: capture.jsonl·shots\\)에서
  paid_ko.npz  한글 문구 견본의 줄 벡터(사이트 눈 = eyeline.main 그대로, float16) + 순서 맞춘 gid
  paid.json    폰트마다 이름·브랜드·상세 주소·그림 크기
  img\\<gid>.webp  화면에 보여 줄 작게 자른 견본 그림(앞 몇 글자만)
을 만든다. **저장소에 넣지 않는다** — 서버 /data/paid 에 풀어 둔다(finder/service.py 가 있으면 읽고, 없으면 칸을 숨긴다).

    python build_paid.py <캡처 폴더> <내보낼 폴더> [--limit N]

고르는 법(사용자님 규칙)
  · 한글 견본 문구가 그 폰트로 그려진 것만(글꼴 로드 완료·대체 글꼴 의심 없음). 영문 견본은 아직 안 씀(검증 전).
  · 락폰트(사용자님 쪽 폰트 — 타닥타닥에서 판다)는 뺀다.
  · 산돌구름 '무료 폰트' 코너 자료는 어디에도 쓰지 않는다(11/30 사용자님 지시). 그 코너에 있는 폰트와 이름이 같은 것은
    유료 목록에서도 뺀다(capture_free.jsonl 은 이름 대조에만 읽는다).
이름이 우리 목록(폰트픽·타닥타닥·RixFont)과 같은 폰트는 서비스가 뜰 때 서버 목록으로 거른다(service.py _paid_load).
"""
import argparse
import json
import os
import re
import sys

import cv2
import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import engine_v0 as E
import eyeline

SENTENCE_KO = "초록빛"                       # 산돌구름 기본 견본 문구의 첫 낱말(한글 판)
OWN_BRANDS = ("락폰트",)                     # 우리 쪽 폰트로 이미 소개되는 브랜드
CROP_MAX_W = 760                             # 그림 가로(2배 해상도 픽셀) — 앞 12~14글자
PAD = 8


def norm(s):
    s = (s or "").lower()
    return re.sub(r"[\s\-_·.()\[\]'\"]+", "", s)


def read_rows(path):
    if not os.path.exists(path):
        return []
    out = []
    for l in open(path, encoding="utf-8"):
        if not l.strip():
            continue
        try:
            out.append(json.loads(l))
        except ValueError:                       # 캡처가 한창 쓰는 중인 마지막 줄이 반쯤 읽힐 수 있다 — 건너뛴다(다음에 다시 만들 때 들어온다)
            print("읽다 만 줄 건너뜀:", os.path.basename(path), flush=True)
    return out


def capture_gray(path):
    return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_GRAYSCALE)      # 한글 경로라 imread 는 못 연다


def capture_mask(gray):
    _, m = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    return m > 0


def embed_masks(masks, chunk=64):
    """캡처 마스크들 → (n, 128) 단위벡터(사이트 눈, 못 만든 줄은 0 벡터). 질의 줄과 똑같은 손질(_repr → line_input → 눈)."""
    out = np.zeros((len(masks), 128), np.float32)
    for a in range(0, len(masks), chunk):
        items, idx = [], []
        for k in range(a, min(len(masks), a + chunk)):
            arr, w = eyeline.main.line_input(eyeline._repr(masks[k], E))
            if arr is not None:
                items.append((arr, w)); idx.append(k)
        if items:
            out[idx] = eyeline.main._embed(items)
    return out


def crop_sample(gray, mask, max_w=CROP_MAX_W, pad=PAD):
    """잉크 둘레로 자르고, 너무 길면 글자 사이 빈 틈에서 자른다 → PIL 'L' 그림."""
    ys, xs = np.flatnonzero(mask.any(axis=1)), np.flatnonzero(mask.any(axis=0))
    y0, y1, x0, x1 = ys[0], ys[-1], xs[0], xs[-1]
    if x1 - x0 > max_w:
        lo, hi = x0 + int(max_w * 0.6), x0 + max_w
        gap = np.flatnonzero(~mask[y0:y1 + 1, lo:hi].any(axis=0))
        x1 = (lo + int(gap[-1])) if len(gap) else hi
    h, w = gray.shape
    box = (max(0, x0 - pad), max(0, y0 - pad), min(w, x1 + pad + 1), min(h, y1 + pad + 1))
    return Image.fromarray(gray[box[1]:box[3], box[0]:box[2]])

# 산돌구름 굵기 이름 약어(상세 쪽 굵기 목록 '05 Bd' 꼴) → 화면에 보일 이름. 모르는 것은 앞 번호만 떼고 그대로 쓴다.
LABELS = {"Th": "Thin", "Hl": "Hairline", "Ul": "Ultra Light", "Lt": "Light", "Rg": "Regular", "Md": "Medium", "Sb": "Semi Bold",
          "Bd": "Bold", "Eb": "Extra Bold", "Hv": "Heavy", "Bk": "Black"}


def clean_label(s):
    s = re.sub(r"^\s*\d+\s*", "", (s or "").strip())
    return LABELS.get(s, s)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    os.makedirs(os.path.join(a.out, "img"), exist_ok=True)

    paid_rows = read_rows(os.path.join(a.src, "capture.jsonl"))
    # 다시 찍은 것(recapture.py → capture_fix.jsonl)이 같은 gid 의 옛 줄을 덮는다. 12/1 에 알게 된 일: 11/27 캡처 21개 쪽(503개)은
    # 폰트별 글꼴이 걸리기 전에 찍혀 쪽 기본 글꼴 그림이 들어갔다(격동고딕2·네모니 포함, 180개가 한 벡터).
    fix = {r["gid"]: r for r in read_rows(os.path.join(a.src, "capture_fix.jsonl"))}
    paid_rows = [fix.get(r["gid"], r) for r in paid_rows]
    # 산돌구름 '무료 폰트' 코너(capture_free.jsonl)는 사용자님 지시(11/30 "산돌구름 무료폰트 데이터는 모든 조건에서 제외")로
    # 그림도 벡터도 쓰지 않는다. 이름만 '빼는 목록'으로 읽어, 무료인 폰트가 유료 목록에 섞여 들지 않게 한다.
    free_names = set()
    for r in read_rows(os.path.join(a.src, "capture_free.jsonl")):
        free_names.add(norm(r["ko"])); free_names.add(norm(r["en"]))
    free_names.discard("")

    def ok(r):
        # fam: 산돌구름이 폰트마다 입히는 글꼴 이름(SDFONT_<id>-<n>). 이게 아니면 쪽 기본 글꼴(SandollGothicNeo1Unicode)로 그려진
        # 가짜 견본이라 쓰지 않는다 — 글꼴 로드 검사만으로는 기본 글꼴도 '로드됨' 이라 걸러지지 않았다.
        return (r["text"].startswith(SENTENCE_KO) and not r["fallback_suspect"] and r.get("fonts_loaded")
                and (r.get("fam") or "").startswith("SDFONT_") and r["brand"] not in OWN_BRANDS)
    n_fake = sum(1 for r in paid_rows if not (r.get("fam") or "").startswith("SDFONT_"))
    if n_fake:
        print("폰트별 글꼴이 안 걸린 견본 %d개는 뺌 (recapture.py 로 다시 찍으면 들어옵니다)" % n_fake, flush=True)
    rows = [r for r in paid_rows if ok(r) and norm(r["ko"]) not in free_names and norm(r["en"]) not in free_names]
    if a.limit:
        rows = rows[:a.limit]
    print("한글 견본 쓸 수 있는 유료 폰트 %d개 (락폰트·산돌 무료 코너와 이름이 같은 것 뺌)" % len(rows), flush=True)

    # 굵기별 견본(capture_weights.py → capture_w.jsonl, 2026-12-01 사용자님 "굵기마다 견본을 받아서"): 폰트마다 기본 굵기 한 장뿐이면 굵기가 다른
    # 사진(격동고딕2 그림의 Thin·Regular·Bold)을 못 찾았다. 굵기 견본이 있는 폰트는 굵기마다 한 항목 — 목록 쪽 기본 견본은 그 굵기 중 하나라 대신 뺀다.
    # 쪽의 굵기 순서(order)가 겹치는 폰트가 있다(12/2 확인: 6곳 — 같은 order 두 줄이 같은 그림 파일 shots_w/<gid>_<order>.png 에 차례로 저장돼
    # 앞 줄 그림이 뒷 줄 것으로 덮였다). 같은 그림 파일을 가리키는 줄은 나중 줄만 남긴다 — 그림 이름 <gid>_<order>.webp 도 겹치지 않게.
    wrows = {}
    n_shared = 0
    for r in read_rows(os.path.join(a.src, "capture_w.jsonl")):
        if r.get("korean") and not r["fallback_suspect"] and (r.get("fam") or "").startswith("SDFONT_"):
            d = wrows.setdefault(r["gid"], {})
            n_shared += r["shot"] in d
            d[r["shot"]] = r
    wrows = {g: list(d.values()) for g, d in wrows.items()}
    if n_shared:
        print("같은 그림 파일을 가리키는 굵기 줄 %d개는 나중 줄만 씀" % n_shared, flush=True)
    ents = []                                    # 항목 하나 = (그림을 찍은 줄, 폰트 정보를 줄 목록 줄, 굵기 이름, 그림 파일 이름)
    n_wfam = 0
    for r in rows:
        ws = wrows.get(r["gid"])
        if ws:
            n_wfam += 1
            for w in sorted(ws, key=lambda x: x["order"]):
                ents.append(dict(shot=w["shot"], base=r, wl=clean_label(w["label"]), img="%d_%d.webp" % (r["gid"], w["order"])))
        else:
            ents.append(dict(shot=r["shot"], base=r, wl="", img="%d.webp" % r["gid"]))
    print("폰트 %d개 중 굵기별 견본이 있는 폰트 %d개 → 그림 %d장" % (len(rows), n_wfam, len(ents)), flush=True)

    grays = [capture_gray(os.path.join(a.src, e["shot"])) for e in ents]
    masks = [capture_mask(g) for g in grays]
    V = embed_masks(masks)
    good = [k for k in range(len(ents)) if np.linalg.norm(V[k]) > 0]
    print("벡터 %d / %d" % (len(good), len(ents)), flush=True)

    # 같은 벡터 덩어리 점검: 서로 다른 폰트 그림이 사실상 같은 벡터(코사인 > 0.9999)로 뭉치면 같은 가짜 그림이 섞인 것이다.
    # 진짜 쌍(예: 210-MGothic·MGothicdis 같은 변형 파일)은 몇 개 안 되니 서로 다른 폰트 5개를 넘는 덩어리가 있으면 멈춘다.
    # (한 폰트의 굵기끼리는 같은 폰트라 세지 않는다.)
    Vg = V[good]
    gid_of = np.array([ents[k]["base"]["gid"] for k in good])
    seen, worst = set(), []
    for a0 in range(0, len(good), 1000):
        blk = Vg[a0:a0 + 1000] @ Vg.T
        for i in range(blk.shape[0]):
            if a0 + i in seen:
                continue
            grp = np.flatnonzero(blk[i] > 0.9999)
            seen.update(grp.tolist())
            if len(set(gid_of[grp].tolist())) > 1:
                worst.append(grp)
    worst.sort(key=lambda g: len(set(gid_of[g].tolist())), reverse=True)
    if worst:
        print("같은 벡터 덩어리 %d개 (가장 큰 것 폰트 %d개)" % (len(worst), len(set(gid_of[worst[0]].tolist()))), flush=True)
    if worst and len(set(gid_of[worst[0]].tolist())) > 5:
        print("멈춤: 같은 벡터 덩어리가 너무 큽니다 —", [ents[good[i]]["base"]["slug"] for i in worst[0][:8]], flush=True)
        sys.exit(2)

    items, vecs = [], []
    for k in good:
        e = ents[k]
        r = e["base"]
        im = crop_sample(grays[k], masks[k])
        im.save(os.path.join(a.out, "img", e["img"]), "WEBP", quality=62, method=6)
        it = dict(g=r["gid"], slug=r["slug"], n=r["ko"], e=r["en"], b=r["brand"], img=e["img"], w=im.width, h=im.height, k=r.get("weights", ""))
        if e["wl"]:
            it["wl"] = e["wl"]                                   # 이 그림의 굵기 이름(굵기별 견본일 때만)
        items.append(it)
        vecs.append(V[k])
    np.savez(os.path.join(a.out, "paid_ko.npz"), vecs=np.stack(vecs).astype(np.float16), gids=np.array([i["g"] for i in items], np.int64))
    import hashlib
    with open(os.path.join(a.out, "paid.json"), "w", encoding="utf-8") as f:
        # model_md5: 벡터를 만든 눈 모델 — service.py 가 지금 모델과 다르면 칸을 숨긴다(눈을 바꾸면 이 자료를 다시 만들 것)
        json.dump(dict(sentence="초록빛 고래수염과 높이뛰는 황새다리건널목 신호등 아래 솜사탕우주맛집", base="https://www.sandollcloud.com",
                       model_md5=hashlib.md5(open(eyeline.MODEL, "rb").read()).hexdigest(), items=items), f, ensure_ascii=False, separators=(",", ":"))
    tot = sum(os.path.getsize(os.path.join(a.out, "img", i["img"])) for i in items)
    print("그림 %d장(폰트 %d개) · %.1fMB (평균 %.1fKB)" % (len(items), len({i["g"] for i in items}), tot / 1e6, tot / len(items) / 1e3), flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
