"""DB 초기화 + 142개 폰트 시드 데이터 삽입

앱 시작 시 한 번 실행됨:
1. DB 테이블 생성 (없으면)
2. admin 계정이 없으면 기본 계정 생성 (admin / 임시비번 / must_change_password=True)
3. 카테고리/폰트가 비어있으면 seed_data.json에서 142개 일괄 삽입

폰트 파일은 static/fonts/ 폴더에 묶여있어 별도 복사 없이 그대로 서빙됨.
어드민에서 업로드하면 /app/user_data/fonts/ 에 저장되어 우선 적용됨.
"""
import json
import os
from pathlib import Path
from sqlalchemy.orm import Session

from .database import engine, SessionLocal, Base
from .models import Font, Tag, AdminUser, FontPairing, AppMeta
from .auth import hash_password


SEED_PATH = Path(__file__).resolve().parent.parent / "seed_data.json"
BUNDLED_FONTS_DIR = Path(__file__).resolve().parent.parent / "static" / "fonts"

DEFAULT_ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
# 첫 로그인용 임시 비밀번호 — must_change_password=True로 시작
DEFAULT_ADMIN_PASSWORD = os.getenv("ADMIN_INITIAL_PASSWORD", "freefontpick2026!")


def init_db():
    """테이블 생성 + 시드 데이터 (가벼움 — 폰트 파일 복사 없음)"""
    Base.metadata.create_all(bind=engine)
    _ensure_like_count_column()
    _ensure_pairing_weight_columns()
    _ensure_primary_weight_column()
    _ensure_webfont_columns()
    _ensure_is_pick_column()
    _ensure_tag_axis_column()
    _ensure_use_case_tips_column()
    _ensure_metric_columns()
    db = SessionLocal()
    try:
        _seed_admin(db)
        _seed_fonts_and_tags(db)
        _migrate_font_metrics(db)
        _migrate_tag_axes(db)
        _seed_pairings(db)
        _seed_use_cases(db)
        _migrate_impact_hub(db)
        _migrate_newfont_hub(db)
        _migrate_luxury_hub(db)
        _patch_luxury_hub_title(db)
        _migrate_impact_curated_only(db)
        _migrate_hub_reshape_2026_09(db)
        _migrate_tag_hubs_curated_only(db)
        _migrate_fancy_intros(db)
        _migrate_curator_intros(db)
        _migrate_summaries(db)
        _migrate_site_urls(db)
        _migrate_strip_webfont_fallbacks(db)
        _migrate_webfont_weights(db)
        _migrate_clean_css_urls(db)
        _migrate_arita_weights(db)
        _migrate_pairing_josa(db)
        _migrate_original_hub(db)
        _seed_gif_use_cases(db)
        _seed_gif_templates(db)
        # 11/10 까지 코드에 박혀 있던 타닥타닥 배너를 표로 옮긴다(한 번만) — 이제 관리자 '배너 관리' 탭이 정본
        from .routers.banners import seed_defaults
        seed_defaults(db)
        # 폰트 파일 이름 기반 해석 + has_file/stack 자가치유
        from .routers.files import build_font_resolution
        build_font_resolution(db)
    finally:
        db.close()


def _ensure_like_count_column():
    """기존 fonts 테이블에 like_count 컬럼이 없으면 추가 (마이그레이션 보조).

    SQLAlchemy create_all은 이미 있는 테이블에 컬럼을 추가하지 않는다.
    운영 환경에서 모델 변경 후 안전하게 컬럼을 추가하기 위한 보조 함수.
    """
    from sqlalchemy import text, inspect
    inspector = inspect(engine)
    if "fonts" not in inspector.get_table_names():
        return  # create_all이 이번에 만들었음
    columns = {col["name"] for col in inspector.get_columns("fonts")}
    if "like_count" in columns:
        return  # 이미 있음
    # MySQL/SQLite 둘 다 호환되는 ALTER 문
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE fonts ADD COLUMN like_count INTEGER NOT NULL DEFAULT 0"))
    print("[migrate] fonts.like_count 컬럼 추가 완료")


def _ensure_pairing_weight_columns():
    """font_pairings 테이블에 title_weight/body_weight 컬럼이 없으면 추가.

    v5 페어링에서 조합별 굵기 지정을 위해 도입.
    """
    from sqlalchemy import text, inspect
    inspector = inspect(engine)
    if "font_pairings" not in inspector.get_table_names():
        return  # create_all이 이번에 만들었음
    columns = {col["name"] for col in inspector.get_columns("font_pairings")}
    added = []
    with engine.begin() as conn:
        if "title_weight" not in columns:
            conn.execute(text("ALTER TABLE font_pairings ADD COLUMN title_weight INTEGER NOT NULL DEFAULT 700"))
            added.append("title_weight")
        if "body_weight" not in columns:
            conn.execute(text("ALTER TABLE font_pairings ADD COLUMN body_weight INTEGER NOT NULL DEFAULT 400"))
            added.append("body_weight")
    if added:
        print(f"[migrate] font_pairings 컬럼 추가 완료: {added}")


def _ensure_primary_weight_column():
    """fonts 테이블에 primary_weight 컬럼이 없으면 추가.

    어드민 굵기 등록 기능(대표 굵기 지정) 도입을 위해 필요.
    기본값 400(Regular)으로 채워 기존 데이터 호환성 유지.
    """
    from sqlalchemy import text, inspect
    inspector = inspect(engine)
    if "fonts" not in inspector.get_table_names():
        return  # create_all이 이번에 만들었음
    columns = {col["name"] for col in inspector.get_columns("fonts")}
    if "primary_weight" in columns:
        return  # 이미 있음
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE fonts ADD COLUMN primary_weight INTEGER NOT NULL DEFAULT 400"))
    print("[migrate] fonts.primary_weight 컬럼 추가 완료")


def _ensure_webfont_columns():
    """fonts 테이블에 webfont_family/webfont_css_url/webfont_weights 컬럼이 없으면 추가.

    Google Fonts 등 CDN 웹폰트를 파일 업로드 없이 등록하는 기능을 위해 필요.
    """
    from sqlalchemy import text, inspect
    inspector = inspect(engine)
    if "fonts" not in inspector.get_table_names():
        return  # create_all이 이번에 만들었음
    columns = {col["name"] for col in inspector.get_columns("fonts")}
    added = []
    with engine.begin() as conn:
        if "webfont_family" not in columns:
            conn.execute(text("ALTER TABLE fonts ADD COLUMN webfont_family VARCHAR(200) NULL"))
            added.append("webfont_family")
        if "webfont_css_url" not in columns:
            conn.execute(text("ALTER TABLE fonts ADD COLUMN webfont_css_url VARCHAR(500) NULL"))
            added.append("webfont_css_url")
        if "webfont_weights" not in columns:
            conn.execute(text("ALTER TABLE fonts ADD COLUMN webfont_weights VARCHAR(100) NULL"))
            added.append("webfont_weights")
    if added:
        print(f"[migrate] fonts 웹폰트 컬럼 추가 완료: {added}")


def _ensure_is_pick_column():
    """fonts 테이블에 is_pick 컬럼이 없으면 추가.

    메인 페이지 "큐레이터 픽" 섹션 — 어드민이 체크박스로 지정한 추천 폰트를 노출하기 위해 필요.
    (2026-08 홈 리디자인에서 화면 노출은 걷어냈지만, 컬럼과 어드민 체크박스는 유지한다.)
    """
    from sqlalchemy import text, inspect
    inspector = inspect(engine)
    if "fonts" not in inspector.get_table_names():
        return  # create_all이 이번에 만들었음
    columns = {col["name"] for col in inspector.get_columns("fonts")}
    if "is_pick" in columns:
        return  # 이미 있음
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE fonts ADD COLUMN is_pick BOOLEAN NOT NULL DEFAULT 0"))
    print("[migrate] fonts.is_pick 컬럼 추가 완료")


def _ensure_use_case_tips_column():
    """use_cases 테이블에 tips 컬럼이 없으면 추가.

    활용 방법을 한 문단에서 [라벨, 내용] 3단 구조로 바꾸기 위해 필요.
    """
    from sqlalchemy import text, inspect
    inspector = inspect(engine)
    if "use_cases" not in inspector.get_table_names():
        return  # create_all이 이번에 만들었음
    columns = {col["name"] for col in inspector.get_columns("use_cases")}
    if "tips" in columns:
        return
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE use_cases ADD COLUMN tips JSON NULL"))
    print("[migrate] use_cases.tips 컬럼 추가 완료")


def _ensure_tag_axis_column():
    """tags 테이블에 axis 컬럼('use'|'shape'|'mood')이 없으면 추가.

    태그 3축 분리(용도/모양/느낌)의 기반 — 레일 필터는 shape만, 용도 허브는 use만 쓰게 된다.
    """
    from sqlalchemy import text, inspect
    inspector = inspect(engine)
    if "tags" not in inspector.get_table_names():
        return  # create_all이 이번에 만들었음
    columns = {col["name"] for col in inspector.get_columns("tags")}
    if "axis" in columns:
        return  # 이미 있음
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE tags ADD COLUMN axis VARCHAR(10) NULL"))
    print("[migrate] tags.axis 컬럼 추가 완료")


def _ensure_metric_columns():
    """fonts 테이블에 조판 실측값 칸(metric_x · metric_w · metric_d)이 없으면 추가.

    실측값을 코드 표(app/font_metrics.py)에서 DB 로 옮기기 위해 필요하다.
    ⚠ ORM 이 Font 를 한 번이라도 읽기 전에 돌아야 한다 — 모델에 칸이 생겼는데
    테이블에 없으면 폰트 조회가 전부 실패한다. 그래서 init_db 의 세션보다 앞에 둔다.
    """
    from sqlalchemy import text, inspect
    inspector = inspect(engine)
    if "fonts" not in inspector.get_table_names():
        return  # create_all이 이번에 만들었음
    columns = {col["name"] for col in inspector.get_columns("fonts")}
    added = []
    with engine.begin() as conn:
        for name in ("metric_x", "metric_w", "metric_d"):
            if name not in columns:
                conn.execute(text(f"ALTER TABLE fonts ADD COLUMN {name} FLOAT NULL"))
                added.append(name)
    if added:
        print(f"[migrate] fonts 실측값 컬럼 추가 완료: {added}")


# ── 실측값을 코드 표에서 DB 로 (2026-09, 일회성) ─────────────────────
#
# 조합 점수의 실측값(x·w·d)은 app/font_metrics.py 의 표에 박혀 있었다. 폰트를
# 올릴 때마다 코드를 고쳐 배포해야 했고, 그 사이 새 폰트는 점수 없이 조합에
# 들어갔다 — 2026-09-21 에 56종을 올렸을 때 그대로 드러났다.
#
# 이제 값은 폰트 행에 산다. 표의 239종을 여기서 한 번 옮겨 담고, 그 뒤로는
# 어드민 API(POST /api/fonts/metrics)로 올린다.
#
# 원시 SQL 로 쓰는 이유: ORM 으로 고치면 updated_at 이 239종 전부 오늘로 바뀐다.
# 값을 옮겼을 뿐 폰트가 고쳐진 것은 아니다.
# 비어 있는 칸에만 넣는다 — 이미 DB 에 올라간 값(다시 잰 값)을 옛 표가 덮지 않게.
FONT_METRICS_KEY = "font_metrics_db_v1"


def _migrate_font_metrics(db: Session):
    done = db.query(AppMeta).filter(AppMeta.key == FONT_METRICS_KEY).first()
    if done and done.value == "1":
        return

    from sqlalchemy import text
    from .font_metrics import FONT_METRICS

    n = 0
    for fid, (x, w, d) in FONT_METRICS.items():
        r = db.execute(
            text("UPDATE fonts SET metric_x = :x, metric_w = :w, metric_d = :d "
                 "WHERE id = :id AND metric_x IS NULL"),
            {"id": fid, "x": x, "w": w, "d": d},
        )
        n += r.rowcount or 0

    if done is None:
        db.add(AppMeta(key=FONT_METRICS_KEY, value="1"))
    else:
        done.value = "1"
    db.commit()
    print("[migrate] 실측값을 DB 로 옮김: 표 %d종 중 %d종" % (len(FONT_METRICS), n))


# ── 태그 정리 마이그레이션 데이터 (2026-08 태그 3축 분리) ─────────────────
# 구 태그명 → 신 태그명. 신 태그가 이미 있으면 병합(폰트 연결 이전 후 구 태그 삭제).
_TAG_RENAMES = {
    "또박또박 손글씨": "손글씨",
    # 아래 4건은 운영 DB에선 이미 어드민에서 이관 완료 — 신규 설치(seed) 경로 대비용
    "가독성 좋은 고딕": "제목-본문용 고딕",
    "꽉찬고딕": "네모틀 고딕",
    "부드러운 명조": "부드러운 바탕",
    "부드러운 굴림": "제목용 굴림",
}

# 태그명 → 축. 여기 없는 태그(향후 어드민 신규 생성 등)는 NULL 유지.
_TAG_AXIS = {
    # use: 용도 허브로 승격 예정
    "유튜브 썸네일 추천": "use", "브이로그 자막용": "use", "카드뉴스용": "use",
    "UI/UX/Web": "use", "로고디자인": "use", "시선을 끄는 제목용": "use",
    # shape: 레일 필터 유지
    "제목-본문용 고딕": "shape", "네모틀 고딕": "shape", "제목용 굴림": "shape",
    "부드러운 바탕": "shape", "독특한 세리프": "shape", "디스플레이": "shape",
    "장식": "shape", "손글씨": "shape", "캘리그라피": "shape", "펜시": "shape",
    "디자인 영어": "shape", "본문용 영어": "shape",
    # 실서버에서 '본문용 영어' → '디자이너 필수 영문'으로 개명된 상태 반영
    "디자이너 필수 영문": "shape",
    # mood: 추천 매칭 축
    "귀여운": "mood",
}

# 모양(shape) 태그가 하나도 없는 폰트 보완 — 2026-08 실서버 전수 확인분.
_SHAPE_BACKFILL = {
    "구름산스": "제목-본문용 고딕",
    "KoPub돋움": "제목-본문용 고딕",
    "메모먼트 꾹꾹체": "손글씨",
    "카페 24 빛나는별": "손글씨",
    "창원단감아삭체": "디스플레이",
    "넥슨 배찌체": "손글씨",
    "메이플스토리": "손글씨",
    "쿠키런": "제목용 굴림",
    "수박양체": "손글씨",
    "온글잎 박다현체": "손글씨",
    "카페24 고운밤": "손글씨",
    "핑크퐁 아기상어체": "손글씨",
    "카페24 슈퍼매직": "손글씨",
    "제주 돌담체": "손글씨",
}


TAG_AXIS_MIGRATION_KEY = "tag_axis_migrated"


# ═══════════════════════════════════════════════════════════
# 청첩장 허브 → '임팩트가 필요할 때!' 교체 (2026-08, 일회성)
# ═══════════════════════════════════════════════════════════
IMPACT_HUB_MIGRATION_KEY = "impact_hub_migration_v1"

# 상위픽은 썸네일 허브(여기어때 잘난체·검은고딕·열정도체·SB어그로체)와
# 일부러 겹치지 않게 골랐다. 상위 4종이 3개 이상 겹치면 사용자에게는
# 두 허브가 같은 페이지로 보인다 (use_case_data.py 상단 주석 참조).
_IMPACT_PICKS = [
    (71, "원스토어 모바일고딕 제목체",
     "네모틀을 꽉 채우는 제목체라 한 단어만 얹어도 화면을 장악합니다."),
    (76, "이사만루체",
     "획이 두껍고 각이 살아 있어 스포츠·이벤트처럼 기세가 필요한 자리에 맞습니다."),
    (96, "태나다체",
     "굵기에 개성이 얹혀 있어 비슷비슷한 굵은 제목들 사이에서 구분됩니다."),
    (41, "배달의민족 을지로체",
     "간판 글씨에서 온 서체라 레트로한 강조가 필요할 때 분위기까지 같이 잡힙니다."),
]

_IMPACT_PHRASES = [
    "지금 아니면 안 돼",
    "단 하루, 오늘만",
    "이건 진짜 봐야 합니다",
    "올해 마지막 기회입니다",
]

_IMPACT_TIPS = [
    ["크기·굵기", "본문의 2.5배 이상. 임팩트는 굵기가 아니라 '본문과의 차이'에서 나옵니다."],
    ["글자 수", "한 줄 8자 이내. 길어지면 강조가 아니라 그냥 큰 글씨가 됩니다."],
    ["주의", "한 화면에 강조는 하나만. 둘 이상이면 서로 힘을 깎아먹습니다."],
]


# ═══════════════════════════════════════════════════════════
# '신상폰트' 허브 추가 (2026-08, 일회성)
# ═══════════════════════════════════════════════════════════
NEWFONT_HUB_MIGRATION_KEY = "newfont_hub_migration_v1"

# tag_id를 붙이지 않는다 — '신상'은 폰트의 생김새가 아니라 등록 시점이라
# 태그로 관리하면 새 폰트가 들어올 때마다 옛 폰트에서 태그를 떼어내야 한다.
# 대신 추천 목록만 두고, 새 폰트가 쌓이면 어드민에서 이 목록만 갈아끼운다.
_NEWFONT_PICKS = [
    (215, "스텔라체"),
    (216, "페어큰부리새"),
    (217, "뒤틀림"),
    (218, "퍼즐체SUPER"),
    (195, "투혼경남체"),
    (190, "국민대학교 해옹 산스"),
    (189, "국민대학교 성곡 세리프"),
]

_NEWFONT_PHRASES = [
    "새로 나온 폰트 먼저 써보기",
    "이번 달 새로 들어온 서체",
    "아직 아무도 안 쓴 글씨",
    "가장 최근에 올라온 폰트",
]

_NEWFONT_TIPS = [
    ["먼저 확인", "배포처 라이선스를 꼭 보세요. 새 폰트일수록 조건이 바뀌는 일이 있습니다."],
    ["활용", "아직 흔하지 않아 남들과 겹치지 않습니다. 브랜드 첫인상을 만들 때 유리합니다."],
    ["주의", "설치 기반이 얕아 웹에서는 파일을 직접 얹어야 제대로 보입니다."],
]


def _migrate_newfont_hub(db: Session):
    """'신상폰트' 허브를 만든다 (감성 문구 다음 자리).

    ⚠ 시드 재실행이 아니라 이 허브 하나만 추가하는 일회성 작업이다.
    어드민에서 편집한 다른 허브는 건드리지 않는다.
    app_meta에 표시해 두 번 실행되지 않게 한다.
    """
    from .models import UseCase, UseCaseFont, UseCasePhrase

    done = db.query(AppMeta).filter(AppMeta.key == NEWFONT_HUB_MIGRATION_KEY).first()
    if done and done.value == "1":
        return

    uc = db.query(UseCase).filter(UseCase.slug == "new").first()
    if uc is None:
        # 감성 문구(quote, sort_order 80) 바로 다음 자리.
        # 기존 허브의 sort_order를 건드리지 않으려고 사이값(85)을 쓴다.
        quote = db.query(UseCase).filter(UseCase.slug == "quote").first()
        slot = (quote.sort_order + 5) if quote else 85
        uc = UseCase(slug="new", sort_order=slot)
        db.add(uc)
    uc.title = "신상폰트"
    uc.subtitle = "최근 폰트픽에 새로 올라온 서체"
    uc.tag_id = None          # 태그 없이 추천 목록만 노출
    uc.criteria = (
        "가장 최근에 등록된 폰트를 모았습니다. 아직 널리 쓰이지 않아 "
        "익숙한 서체들 사이에서 눈에 띄고, 남들과 겹치지 않는 인상을 만들 수 있습니다."
    )
    uc.howto = (
        "새 폰트일수록 배포처의 라이선스 조건을 먼저 확인하세요. "
        "웹에서 쓸 때는 파일을 직접 얹어야 제대로 보입니다."
    )
    uc.tips = _NEWFONT_TIPS
    uc.is_active = True
    db.flush()

    # 추천 폰트 — 없는 id는 그 줄만 건너뛰고 경고를 남긴다
    db.query(UseCaseFont).filter(UseCaseFont.use_case_id == uc.id).delete()
    rank = 0
    missing = []
    for font_id, name in _NEWFONT_PICKS:
        f = db.query(Font).filter(Font.id == font_id).first()
        if f is None:
            missing.append(f"id={font_id}({name})")
            continue
        if f.name != name:
            print(f"[migrate] 신상폰트 이름 불일치 id={font_id}: DB='{f.name}' 기대='{name}'")
        rank += 1
        db.add(UseCaseFont(use_case_id=uc.id, font_id=font_id, rank=rank, reason=""))
    if missing:
        print(f"[migrate] 신상폰트 미발견: {', '.join(missing)}")

    db.query(UseCasePhrase).filter(UseCasePhrase.use_case_id == uc.id).delete()
    for i, text_ in enumerate(_NEWFONT_PHRASES):
        db.add(UseCasePhrase(use_case_id=uc.id, text=text_, sort_order=(i + 1) * 10))

    if done is None:
        db.add(AppMeta(key=NEWFONT_HUB_MIGRATION_KEY, value="1"))
    else:
        done.value = "1"
    db.commit()
    print(f"[migrate] '신상폰트' 허브 생성 완료 (추천 {rank}종, sort_order={uc.sort_order})")


# ── '폰트픽 오리지널' 허브 (2026-12-02) ─────────────────────────────
# 사용자님 12/2: 메인 맨 위에 와이즈폰트가 단독 배포하는 폰트만 모은 허브, 폰트픽916 포함,
# 이름은 '폰트픽 오리지널'(916 은 OFL 이라 남도 다시 배포할 수 있어 '~에서만' 대신 '오리지널'),
# 폰트릭스 계열(다른 곳에서도 배포)은 뺀다, 폰트픽916 제작사는 와이즈폰트로.
# 대상 = /wisefont/{slug} 배포 페이지가 있는 폰트(app/routers/wisefont.py WISEFONTS, 12/2 꾸불체까지 17종) + 폰트픽916.
# 순서: 916 맨 앞, 다음은 12/2 인기 순위(/popular) 순 — 귀욤뭉이 18위·갬성명조 26·뚠뚠이 29·
# 사진관 32·서울로 34·와일드액션 38·푸들 94, 나머지는 순위 밖이라 새 것(에그타르트)부터.
ORIGINAL_HUB_MIGRATION_KEY = "original_hub_2026_12"
_WISEFONT_MAKER = "(주)와이즈폰트"

_ORIGINAL_PICKS = [
    (1009, "폰트픽916",
     "와이즈폰트가 나눔바른고딕을 68%로 좁혀 다듬은 장체 고딕이라, 세로 영상 자막처럼 좁은 자리에도 "
     "긴 문장이 한 줄에 담깁니다."),
    # 12/2 사용자님 "신상폰트로 등록해주고, 폰트픽 오리지널에도 올려줘" — 가장 새 오리지널이라 916 바로 다음
    (1022, "꾸불체",
     "가는 획이 물결처럼 꾸불꾸불 흔들리는 손글씨체라, 브이로그 자막이나 SNS 카드의 짧은 문구에 "
     "장난스럽고 여유로운 표정을 더합니다."),
    (153, "귀욤뭉이",
     "동글동글한 자형과 통통한 획으로 말랑한 느낌을 살린 귀여운 손글씨체라, 브이로그 자막과 굿즈에 "
     "두루 어울립니다."),
    (154, "갬성명조",
     "명조의 단정한 골격에 손글씨의 자연스러운 획을 더해, 감성 문구나 짧은 인용구에 차분한 손맛을 줍니다."),
    (143, "뚠뚠이",
     "동글동글하고 통통한 글자 형태라 스티커·굿즈·썸네일에서 멀리서 봐도 귀엽게 눈에 띕니다."),
    (151, "사진관", ""),
    (155, "서울로", ""),
    (501, "와일드액션", ""),
    (1010, "에그타르트", ""),
    (100, "푸들", ""),
    (175, "타닥타닥체", ""),
    (152, "바른생활", ""),
    (45, "별헤는밤", ""),
    (31, "러브미텐더", ""),
    (18, "고사리사랑", ""),
    (19, "구름가득", ""),
    (74, "음악의신", ""),
    (105, "힙합", ""),
]

_ORIGINAL_PHRASES = [
    "폰트픽에서 처음 공개한 글씨",
    "와이즈폰트가 직접 만든 서체",
    "오늘의 기분을 손글씨로",
    "여기서만 만나는 폰트",
]

_ORIGINAL_TIPS = [
    ["라이선스", "와이즈폰트 무료 라이선스 폰트는 인쇄·웹·영상·BI/CI 모두 무료이고, 수정·재배포는 안 됩니다. "
                 "폰트픽916은 OFL 입니다."],
    ["내려받기", "와이즈폰트 폰트는 폰트픽 배포 페이지에서만 받을 수 있습니다. 상세페이지의 내려받기 단추가 그리로 이어집니다."],
    ["쓰임", "손글씨·디스플레이 서체가 많아 브이로그 자막, 굿즈, SNS 카드처럼 표정이 필요한 곳에 잘 맞습니다."],
]


def _migrate_original_hub(db: Session):
    """'폰트픽 오리지널' 허브를 메인 맨 위 자리에 만들고, 폰트픽916 제작사를 와이즈폰트로 바꾼다.

    한 번만 돈다(app_meta). 다른 허브의 sort_order 는 건드리지 않고 지금 가장 앞보다 10 작은 값을 쓴다.
    그 뒤 관리자 화면에서 고친 순서·문구는 다시 덮지 않는다.
    """
    from .models import UseCase, UseCaseFont, UseCasePhrase

    done = db.query(AppMeta).filter(AppMeta.key == ORIGINAL_HUB_MIGRATION_KEY).first()
    if done and done.value == "1":
        return

    # 폰트픽916 제작사 — 아직 '폰트픽'일 때만 바꾼다(관리자가 이미 고쳤으면 그대로)
    f916 = db.query(Font).filter(Font.id == 1009).first()
    if f916 is not None and (f916.maker or "") == "폰트픽":
        f916.maker = _WISEFONT_MAKER

    uc = db.query(UseCase).filter(UseCase.slug == "original").first()
    if uc is None:
        first = db.query(UseCase).order_by(UseCase.sort_order).first()
        slot = (first.sort_order - 10) if first else 0
        uc = UseCase(slug="original", sort_order=slot)
        db.add(uc)
    uc.title = "폰트픽 오리지널"
    uc.subtitle = "와이즈폰트가 만들어 폰트픽에서만 받을 수 있는 무료 폰트"
    uc.tag_id = None          # 태그 없이 고른 목록만
    uc.criteria = (
        "와이즈폰트가 직접 만들어 폰트픽에서 처음 공개한 무료 폰트입니다. 손글씨와 디스플레이 서체가 많아 "
        "흔한 폰트 사이에서 겹치지 않는 표정을 낼 수 있습니다. 와이즈폰트 무료 라이선스 폰트는 "
        "폰트픽 배포 페이지에서만 내려받을 수 있습니다."
    )
    uc.howto = (
        "상세페이지의 내려받기 단추를 누르면 폰트픽 배포 페이지로 이어집니다. "
        "쓰기 전에 각 폰트의 라이선스 표를 한 번 확인하세요."
    )
    uc.tips = _ORIGINAL_TIPS
    uc.is_active = True
    db.flush()

    db.query(UseCaseFont).filter(UseCaseFont.use_case_id == uc.id).delete()
    rank = 0
    missing = []
    for font_id, name, reason in _ORIGINAL_PICKS:
        f = db.query(Font).filter(Font.id == font_id).first()
        if f is None:
            missing.append(f"id={font_id}({name})")
            continue
        if f.name != name:
            print(f"[migrate] 오리지널 이름 불일치 id={font_id}: DB='{f.name}' 기대='{name}'")
        rank += 1
        db.add(UseCaseFont(use_case_id=uc.id, font_id=font_id, rank=rank, reason=reason))
    if missing:
        print(f"[migrate] 오리지널 미발견: {', '.join(missing)}")

    db.query(UseCasePhrase).filter(UseCasePhrase.use_case_id == uc.id).delete()
    for i, text_ in enumerate(_ORIGINAL_PHRASES):
        db.add(UseCasePhrase(use_case_id=uc.id, text=text_, sort_order=(i + 1) * 10))

    if done is None:
        db.add(AppMeta(key=ORIGINAL_HUB_MIGRATION_KEY, value="1"))
    else:
        done.value = "1"
    db.commit()
    print(f"[migrate] '폰트픽 오리지널' 허브 생성 완료 (추천 {rank}종, sort_order={uc.sort_order})")


def _migrate_impact_hub(db: Session):
    """청첩장 허브를 감추고 '임팩트가 필요할 때!' 허브를 그 자리에 만든다.

    ⚠ 시드 재실행이 아니라 해당 행만 손대는 일회성 작업이다.
    어드민에서 편집한 다른 허브는 건드리지 않는다 (use_case_admin_edited
    플래그 때문에 시드는 이미 통째로 건너뛰는 상태다).

    app_meta에 표시해 두 번 실행되지 않게 한다. 되돌리려면 그 행을 지우고
    새로 만든 impact 허브를 삭제하면 된다.
    """
    from .models import UseCase, UseCaseFont, UseCasePhrase, Tag

    done = db.query(AppMeta).filter(AppMeta.key == IMPACT_HUB_MIGRATION_KEY).first()
    if done and done.value == "1":
        return

    tag = db.query(Tag).filter(Tag.name == "시선을 끄는 제목용").first()
    if tag is None:
        # 태그 이름이 바뀌었다면 함부로 만들지 않는다 — 같은 뜻의 태그가
        # 두 개 생기면 폰트가 양쪽으로 갈린다. 표시도 남기지 않고 다음 기동에 재시도.
        print("[migrate] 임팩트 허브 건너뜀 — '시선을 끄는 제목용' 태그를 찾지 못했습니다")
        return

    # ① 청첩장 허브 숨기기 (삭제하지 않는다 — 되돌릴 수 있어야 한다)
    wedding = db.query(UseCase).filter(UseCase.slug == "wedding").first()
    slot = wedding.sort_order if wedding else 0
    if wedding is not None and wedding.is_active:
        wedding.is_active = False
        print("[migrate] 청첩장 허브 비활성화 (데이터는 보존)")

    # ② 임팩트 허브 생성 — 청첩장이 있던 자리(sort_order)를 그대로 물려받아
    #    그리드 10칸이 유지된다.
    uc = db.query(UseCase).filter(UseCase.slug == "impact").first()
    if uc is None:
        uc = UseCase(slug="impact", sort_order=slot)
        db.add(uc)
    uc.title = "임팩트가 필요할 때!"
    uc.subtitle = "한 단어로 시선을 붙잡는 강한 제목용"
    uc.tag_id = tag.id
    uc.criteria = (
        "강조는 굵기만으로 만들어지지 않습니다. 획이 굵어도 글자통이 작으면 "
        "옆의 본문에 묻힙니다. 네모틀을 꽉 채우거나 형태에 개성이 있어 "
        "짧은 문구 하나로 화면을 잡아채는 서체만 골랐습니다."
    )
    uc.howto = (
        "본문의 2.5배 이상 크기로, 한 줄 8자 이내로 씁니다. "
        "한 화면에 강조는 하나만 두세요."
    )
    uc.tips = _IMPACT_TIPS
    uc.is_active = True
    db.flush()

    # ③ 상위픽 4종 — 폰트가 없으면 그 줄만 건너뛴다 (경고만 남긴다)
    db.query(UseCaseFont).filter(UseCaseFont.use_case_id == uc.id).delete()
    rank = 0
    missing = []
    for font_id, name, reason in _IMPACT_PICKS:
        f = db.query(Font).filter(Font.id == font_id).first()
        if f is None:
            missing.append(f"id={font_id}({name})")
            continue
        if f.name != name:
            print(f"[migrate] 임팩트 허브 폰트명 불일치 id={font_id}: DB='{f.name}' 기대='{name}'")
        rank += 1
        db.add(UseCaseFont(use_case_id=uc.id, font_id=font_id, rank=rank, reason=reason))
    if missing:
        print(f"[migrate] 임팩트 허브 폰트 미발견: {', '.join(missing)}")

    # ④ 문구 칩
    db.query(UseCasePhrase).filter(UseCasePhrase.use_case_id == uc.id).delete()
    for i, text_ in enumerate(_IMPACT_PHRASES):
        db.add(UseCasePhrase(use_case_id=uc.id, text=text_, sort_order=(i + 1) * 10))

    if done is None:
        db.add(AppMeta(key=IMPACT_HUB_MIGRATION_KEY, value="1"))
    else:
        done.value = "1"
    db.commit()
    print(f"[migrate] '임팩트가 필요할 때!' 허브 생성 완료 (상위픽 {rank}종, 태그 '{tag.name}')")


# ═══════════════════════════════════════════════════════════
# 굿즈·스티커 허브 → '브랜딩' 교체 (2026-08, 일회성)
# ═══════════════════════════════════════════════════════════
# v3 — 고딕을 3종으로 줄이고 다시 골랐다. 굵기가 많은 것을 우선하지 않았다.
# 브랜드 본문에 굵기가 여럿 필요하다는 앞의 판단은 취소했다 — 이 허브가
# 파는 것은 '가족의 깊이'가 아니라 '자형의 절제'다.
# 키를 올리면 이 함수가 통째로 다시 도는데, 제목·부제·기준·활용법·문구는
# 지금 운영에 올라간 값과 같은 내용이라 실제로 바뀌는 것은 폰트 목록뿐이다.
LUXURY_HUB_MIGRATION_KEY = "luxury_hub_migration_v3"

# 제목만 '고급 브랜드' → '브랜딩'으로 고치는 별도 패치의 표시.
# 위 키를 올리지 않는 이유: _migrate_luxury_hub는 폰트·문구를 지우고 다시
# 넣으므로, 키를 올리면 제목 하나 바꾸자고 허브 내용 전체를 덮어쓰게 된다.
LUXURY_TITLE_PATCH_KEY = "luxury_hub_title_patch_v1"

# 브랜드 인상은 획의 대비와 여백에서 나온다. 부리(명조) 계열을 중심으로 골랐고,
# 둥근 굴림·손글씨·장식체는 뺐다 — 친근해 보이는 자형은 격과 반대 방향으로 간다.
# 명조만으로는 웹·앱·안내문이 안 굴러가므로 고딕을 3종만 섞었다. 고르는 기준은
# 굵기 수가 아니라 자형의 절제다 — 잡티 없는 기하학, 임팩트를 노리지 않는 획.
#
# 상위 4종은 wedding 허브와 고운바탕·아리따 부리 2종이 겹친다. 3개 이상이면
# 두 허브가 같은 페이지로 보이지만(use_case_data.py 상단 주석) 2종이라 넘지
# 않고, wedding은 지금 비활성 상태다.
_LUXURY_PICKS = [
    (156, "고운바탕",
     "획이 과하지 않고 정갈해서 브랜드 이름을 크게 올려도 튀지 않고, 오래 봐도 물리지 않습니다."),
    (84, "조선일보명조체",
     "삐침과 꼭짓점이 살아 있어 크게 키울수록 좋아집니다. 표지 제목에 어울립니다."),
    (59, "아리따 부리",
     "뷰티 브랜드가 자기 이름으로 만든 명조라, 여백과 함께 놓았을 때의 절제가 몸에 배어 있습니다."),
    (128, "LibreBodoni",
     "굵은 획과 가는 획의 차이가 큰 디도네 계열로, 로마자를 병기하는 순간 인상이 올라갑니다."),
]

# 5위 이후는 이름·미리보기만 나가므로 이유를 달지 않는다 (다른 허브와 같은 규칙).
# 태그가 없는 큐레이션 허브라 이 목록이 페이지의 전부다.
#
# 고딕 3종을 고른 이유
#   · 아리따 돋움 — '절제'가 설계 의도인 서체다. 화장품 브랜드가 자기 이름으로
#     만들었고, 획에 힘을 주지 않아 명조 옆에 놓아도 목소리가 겹치지 않는다.
#   · 나눔스퀘어  — 곡선까지 직선으로 처리해 잡티가 없다. 자간을 벌려 놓으면
#     로마자 대문자처럼 정돈돼 보인다.
#   · KoPub돋움   — 바로 위 KoPub바탕과 같은 집안이다. 제목은 명조, 본문은 고딕으로
#     가되 한 집안으로 묶고 싶을 때 이만한 짝이 없다.
# 임팩트를 노리는 제목용 고딕(더잠실체·원스토어 제목체 등)은 뺐다 — 힘을 주는
# 자형은 여백으로 만드는 격과 반대로 간다.
_LUXURY_MORE = [
    (33, "마루부리"),
    (58, "아리따 돋움"),            # 고딕
    (72, "을유1945"),
    (194, "ZEN SERIF"),
    (23, "나눔스퀘어"),             # 고딕
    (8, "KoPub바탕"),
    (7, "KoPub돋움"),              # 고딕 — 바로 위 KoPub바탕과 같은 집안
    (182, "함렛"),
    (46, "부크크 명조"),
    (82, "제주명조"),
    (192, "리디바탕"),
    (178, "전주공예명조체"),
    (120, "CinzelDecorative"),
    (139, "Playfair Display"),
]

_LUXURY_PHRASES = [
    "여백",
    "그 이상을 담다",
    "장인의 시간이 남긴 것",
    "서두르지 않아야 닿는 것들이 있습니다",
]

_LUXURY_TIPS = [
    ["자간", "로마자 워드마크는 대문자에 자간 +10~20%. 한글 명조 제목은 +5% 안쪽 — 더 벌리면 획 대비가 끊어집니다."],
    ["굵기", "가는 굵기는 24px 이상에서만. 그 아래로는 고급이 아니라 흐릿해 보입니다. 한 화면에 굵기는 두 개까지."],
    ["주의", "둥근 굴림·손글씨·장식체는 뺐습니다. 고급 인상은 더하는 게 아니라 덜어내는 데서 나옵니다. 로고·상표 등록은 배포처 라이선스 원문에서 CI/BI 조항을 꼭 확인하세요."],
]


def _migrate_luxury_hub(db: Session):
    """굿즈·스티커 허브를 감추고 '고급 브랜드' 허브를 그 자리에 만든다.

    ⚠ 시드 재실행이 아니라 해당 행만 손대는 일회성 작업이다.
    어드민에서 편집한 다른 허브는 건드리지 않는다 (use_case_admin_edited
    플래그 때문에 시드는 이미 통째로 건너뛰는 상태다).

    굿즈 허브는 지우지 않고 is_active만 내린다 — 폰트·문구가 그대로 남아 있어
    되돌릴 수 있다. 되돌리려면 app_meta의 luxury_hub_migration_v1 행을 지우고
    goods를 다시 활성화한 뒤 luxury 허브를 삭제하면 된다.

    _migrate_impact_hub와 같은 구조다. 다른 점은 태그가 없다는 것 —
    태그 없는 큐레이션 허브라 여기 적은 20종이 페이지의 전부다.
    """
    from .models import UseCase, UseCaseFont, UseCasePhrase

    done = db.query(AppMeta).filter(AppMeta.key == LUXURY_HUB_MIGRATION_KEY).first()
    if done and done.value == "1":
        return

    # ① 굿즈·스티커 허브 숨기기 (삭제하지 않는다 — 되돌릴 수 있어야 한다)
    goods = db.query(UseCase).filter(UseCase.slug == "goods").first()
    slot = goods.sort_order if goods else 0
    if goods is not None and goods.is_active:
        goods.is_active = False
        print("[migrate] 굿즈·스티커 허브 비활성화 (데이터는 보존)")

    # ② 고급 브랜드 허브 생성 — 굿즈가 있던 자리(sort_order)를 물려받아
    #    그리드 10칸이 유지된다.
    uc = db.query(UseCase).filter(UseCase.slug == "luxury").first()
    if uc is None:
        uc = UseCase(slug="luxury", sort_order=slot)
        db.add(uc)
    uc.title = "브랜딩"
    uc.subtitle = "획의 대비와 여백으로 격을 만드는 서체"
    uc.tag_id = None          # 태그 없는 큐레이션 허브
    uc.criteria = (
        "고급스러움은 획의 대비와 여백에서 나옵니다. 굵은 획과 가는 획의 차이가 "
        "뚜렷한 부리(명조) 계열을 중심으로 골랐고, 둥근 굴림·손글씨·장식체는 "
        "뺐습니다 — 친근해 보이는 자형은 고급과 반대 방향으로 갑니다. "
        "로마자를 함께 쓰는 브랜드를 위해 획 대비가 큰 세리프도 넣었습니다."
    )
    uc.howto = (
        "제목은 크게, 본문은 작게 두고 그 사이를 여백으로 채웁니다. 표지 제목 "
        "96~140px에 본문 15~16px이면 대비가 충분합니다. 로마자 워드마크는 "
        "대문자로 쓰고 자간을 10~20% 벌리세요 — 대문자와 넓은 자간이 격식을 "
        "만듭니다. 다만 한글 명조는 자간을 5% 넘게 벌리면 획의 굵기 대비가 "
        "끊어져 오히려 싸 보입니다. 가는 굵기는 24px 이상에서만 쓰고, "
        "한 화면에 굵기는 두 개까지만 씁니다."
    )
    uc.tips = _LUXURY_TIPS
    uc.is_active = True
    db.flush()

    # ③ 폰트 20종 — 없는 폰트는 그 줄만 건너뛴다 (경고만 남긴다)
    db.query(UseCaseFont).filter(UseCaseFont.use_case_id == uc.id).delete()
    rank = 0
    missing = []
    rows = _LUXURY_PICKS + [(fid, name, "") for fid, name in _LUXURY_MORE]
    for font_id, name, reason in rows:
        f = db.query(Font).filter(Font.id == font_id).first()
        if f is None:
            missing.append(f"id={font_id}({name})")
            continue
        if f.name != name:
            print(f"[migrate] 고급 브랜드 허브 폰트명 불일치 id={font_id}: DB='{f.name}' 기대='{name}'")
        rank += 1
        db.add(UseCaseFont(use_case_id=uc.id, font_id=font_id, rank=rank, reason=reason))
    if missing:
        print(f"[migrate] 고급 브랜드 허브 폰트 미발견: {', '.join(missing)}")

    # ④ 문구 칩
    db.query(UseCasePhrase).filter(UseCasePhrase.use_case_id == uc.id).delete()
    for i, text_ in enumerate(_LUXURY_PHRASES):
        db.add(UseCasePhrase(use_case_id=uc.id, text=text_, sort_order=(i + 1) * 10))

    if done is None:
        db.add(AppMeta(key=LUXURY_HUB_MIGRATION_KEY, value="1"))
    else:
        done.value = "1"
    db.commit()
    print(f"[migrate] '브랜딩' 허브 생성 완료 (폰트 {rank}종)")


IMPACT_CURATED_ONLY_KEY = "impact_hub_curated_only_v1"


def _migrate_impact_curated_only(db: Session):
    """임팩트 허브에서 태그 자동 목록을 떼고, 고른 폰트만 보이게 한다.

    이 허브는 '시선을 끄는 제목용' 태그가 붙은 폰트를 전부 뒤에 이어 붙였다.
    9월에 폰트를 200종 가까이 들이면서 그 태그가 50종을 넘어, 허브가 67종이
    됐다(2026-09-28 사용자님: "너무 많다, 30종 이내로"). 큐레이션 30종만 남긴다.

    태그 자체는 그대로 둔다 — 전체 폰트 보기의 필터로 계속 쓰인다.
    허브의 폰트 목록은 어드민에서 30종으로 채운다(이 함수는 목록을 건드리지 않는다).
    """
    from .models import UseCase

    done = db.query(AppMeta).filter(AppMeta.key == IMPACT_CURATED_ONLY_KEY).first()
    if done and done.value == "1":
        return
    uc = db.query(UseCase).filter(UseCase.slug == "impact").first()
    if uc is not None and uc.tag_id is not None:
        uc.tag_id = None
        print("[migrate] 임팩트 허브: 태그 자동 목록을 뗐습니다 (큐레이션만 노출)")
    if done is None:
        db.add(AppMeta(key=IMPACT_CURATED_ONLY_KEY, value="1"))
    else:
        done.value = "1"
    db.commit()


TAG_HUBS_CURATED_ONLY_KEY = "tag_hubs_curated_only_20261022"


def _migrate_tag_hubs_curated_only(db: Session):
    """유튜브 썸네일·브이로그 자막·카드뉴스 허브에서도 태그 자동 목록을 떼고, 고른 30종만 보이게 한다.

    2026-10-22 사용자님: "모든 용도 허브에 폰트를 50종씩" → "30종으로 맞추자, 2번 방식으로"(모자라면 채우고 넘으면 점수 낮은 것부터 뺀다).
    이 세 허브는 태그 폰트가 뒤에 저절로 붙어 40종이 넘었다. 같은 날 어드민에서 허브마다 30종(1~4위 그대로, 점수 낮은 것부터 뺌)을
    직접 고른 목록으로 넣었고(Desktop/projects/폰트픽/허브순위_2026-10-15/fill30.py), 여기서 태그 자동 목록만 뗀다.
    9/28 강렬한 제목 허브(_migrate_impact_curated_only)와 같은 방식 — 태그 자체는 전체 폰트 보기의 필터로 그대로 쓴다.
    """
    from .models import UseCase

    done = db.query(AppMeta).filter(AppMeta.key == TAG_HUBS_CURATED_ONLY_KEY).first()
    if done and done.value == "1":
        return
    for uc in db.query(UseCase).filter(UseCase.slug.in_(["thumbnail", "vlog", "card"])).all():
        if uc.tag_id is not None:
            uc.tag_id = None
            print(f"[migrate] {uc.slug} 허브: 태그 자동 목록을 뗐습니다 (고른 목록만 노출)")
    if done is None:
        db.add(AppMeta(key=TAG_HUBS_CURATED_ONLY_KEY, value="1"))
    else:
        done.value = "1"
    db.commit()


HUB_RESHAPE_KEY = "hub_reshape_2026_09_v1"


def _migrate_hub_reshape_2026_09(db: Session):
    """용도 허브 개편을 한 번만 적용한다. 무엇을 왜 바꾸는지는 app/use_case_reshape.py.

    어드민에서 고친 뒤라 시드(_seed_use_cases)는 손대지 않으므로 여기서 직접 고친다.
    한 번 돈 뒤에는 어드민에서 다시 고쳐도 되돌리지 않는다.
    """
    from .models import UseCase, UseCaseFont, UseCasePhrase
    from . import use_case_reshape as R

    done = db.query(AppMeta).filter(AppMeta.key == HUB_RESHAPE_KEY).first()
    if done and done.value == "1":
        return

    by_slug = {u.slug: u for u in db.query(UseCase).all()}
    fonts = {f.id: f for f in db.query(Font).all()}

    def set_picks(uc, picks):
        db.query(UseCaseFont).filter(UseCaseFont.use_case_id == uc.id).delete()
        rank = 0
        for font_id, name, reason in picks:
            f = fonts.get(font_id)
            if f is None:
                print(f"[migrate] 허브 개편: {uc.slug} 폰트 없음 id={font_id}({name})")
                continue
            if f.name != name:
                print(f"[migrate] 허브 개편: 이름 불일치 id={font_id} DB='{f.name}' 기대='{name}'")
            rank += 1
            db.add(UseCaseFont(use_case_id=uc.id, font_id=font_id, rank=rank, reason=reason))

    def set_phrases(uc, texts):
        db.query(UseCasePhrase).filter(UseCasePhrase.use_case_id == uc.id).delete()
        for i, t in enumerate(texts):
            db.add(UseCasePhrase(use_case_id=uc.id, text=t, sort_order=(i + 1) * 10))

    # ① UI 를 보고서에 합친다 — report 가 남고 ui 는 끈다(주소는 301).
    rep, ui = by_slug.get("report"), by_slug.get("ui")
    if rep is not None:
        h = R.BODY_HUB
        rep.title, rep.subtitle = h["title"], h["subtitle"]
        rep.criteria, rep.howto, rep.tips = h["criteria"], h["howto"], h["tips"]
        rep.tag_id = None
        db.flush()
        set_picks(rep, R.BODY_PICKS)
        set_phrases(rep, h["phrases"])
    if ui is not None:
        ui.is_active = False

    # ② 상세페이지 — 이름·기준을 바꾸고 커머스 헤드카피 중심으로 다시 고른다.
    prod = by_slug.get("product")
    if prod is not None:
        h = R.PRODUCT_HUB
        prod.title, prod.subtitle, prod.criteria = h["title"], h["subtitle"], h["criteria"]
        db.flush()
        set_picks(prod, R.PRODUCT_PICKS)

    # ③ 새 칸 '영문 폰트'
    h = R.ENGLISH_HUB
    eng = by_slug.get(h["slug"])
    if eng is None:
        eng = UseCase(slug=h["slug"], sort_order=0)
        db.add(eng)
        by_slug[h["slug"]] = eng
    eng.title, eng.subtitle = h["title"], h["subtitle"]
    eng.criteria, eng.howto, eng.tips = h["criteria"], h["howto"], h["tips"]
    eng.tag_id = None
    eng.is_active = True
    db.flush()
    set_picks(eng, R.ENGLISH_PICKS)
    set_phrases(eng, h["phrases"])

    # ④ 이름
    for slug, title in R.RENAMES.items():
        if slug in by_slug:
            by_slug[slug].title = title

    # ⑤ 순서 — 목록에 없는 허브는 맨 뒤로
    for i, slug in enumerate(R.ORDER):
        if slug in by_slug:
            by_slug[slug].sort_order = (i + 1) * 10
    tail = (len(R.ORDER) + 1) * 10
    for slug, uc in by_slug.items():
        if slug not in R.ORDER:
            uc.sort_order = tail
            tail += 10

    if done is None:
        db.add(AppMeta(key=HUB_RESHAPE_KEY, value="1"))
    else:
        done.value = "1"
    db.commit()
    print("[migrate] 용도 허브 개편 완료 (ui→report 합침, english 추가, 이름·순서)")


def _patch_luxury_hub_title(db: Session):
    """이미 만들어진 브랜딩 허브의 제목만 고친다.

    '고급 브랜드'로 먼저 배포한 뒤 제목만 '브랜딩'으로 바꾸기로 했다.
    _migrate_luxury_hub의 키를 올리면 폰트·문구·기준까지 전부 다시 쓰이므로,
    제목 한 줄만 건드리는 패치를 따로 둔다. 부제·기준·활용법·폰트·문구는
    손대지 않는다.
    """
    from .models import UseCase

    done = db.query(AppMeta).filter(AppMeta.key == LUXURY_TITLE_PATCH_KEY).first()
    if done and done.value == "1":
        return

    uc = db.query(UseCase).filter(UseCase.slug == "luxury").first()
    if uc is not None and uc.title != "브랜딩":
        print(f"[migrate] 브랜딩 허브 제목 변경: '{uc.title}' → '브랜딩'")
        uc.title = "브랜딩"

    if done is None:
        db.add(AppMeta(key=LUXURY_TITLE_PATCH_KEY, value="1"))
    else:
        done.value = "1"
    db.commit()


# ═══════════════════════════════════════════════════════════
# 펜시 7종 큐레이터 코멘트 (2026-08, 일회성)
# ═══════════════════════════════════════════════════════════
# 216종 중 이 7종만 meta.intro가 비어 있어, 상세페이지 본문이 라이선스
# 권한표 하나로 끝났다. 조합도 허브 소속도 없어 다른 페이지보다 눈에 띄게
# 얇다.
#
# 전부 ㈜와이즈폰트의 '펜시' 계열이고, 제작 배경을 알 수 있는 자료는 웹에서
# 찾지 못했다. 그래서 지어내지 않고, 폰트 파일을 직접 조판해 본 인상과
# 쓰는 자리만 적었다. 아래 서술은 fontTools로 글리프를 뽑아 확인한 것이다.
FANCY_INTRO_KEY = "fancy_intro_migration_v1"

# (id, 이름, 코멘트) — 이름은 엉뚱한 폰트에 쓰이지 않게 확인만 하는 용도다.
_FANCY_INTROS = [
    (18, "고사리사랑",
     "획 끝이 새순처럼 안쪽으로 동그랗게 말려 드는 손글씨체입니다. 획이 통통해 "
     "작은 크기에서도 형태가 또렷하고, 어린이 콘텐츠 제목이나 영상 자막 한 줄에 "
     "쓰기 좋습니다. 다만 말린 획이 서로 가까워 문장이 길어지면 답답해지니 "
     "두세 어절에서 끊는 편이 낫습니다."),
    (19, "구름가득",
     "이름처럼 획 끝이 뭉게구름 모양으로 부풀어 오르고, 몇몇 글자에는 작은 구름이 "
     "얹혀 있습니다. 같은 펜시 계열 중에서는 장식이 가장 절제돼 있어 두세 줄 "
     "정도는 무리 없이 읽힙니다. 그래도 본문용으로 설계된 글꼴은 아니니 카드 뉴스 "
     "한 장 분량까지가 알맞습니다."),
    (31, "러브미텐더",
     "자음과 모음 사이사이에 하트가 들어가 있어, 글자를 쓰는 것만으로 장식이 끝나는 "
     "서체입니다. 획이 이 계열에서 가장 굵어 존재감이 큰 대신 문장이 길어지면 "
     "하트끼리 부딪혀 읽기 어려워집니다. 고백 카드나 기념일 배너처럼 한 문장짜리 "
     "자리에 쓰세요."),
    (45, "별헤는밤",
     "모음 옆에 작은 별이 하나씩 떠 있는 손글씨체입니다. 획이 가늘고 사이가 넉넉해 "
     "인상이 차분한 편이라 밤·꿈·계절처럼 감성적인 낱말과 잘 붙습니다. 별 장식은 "
     "반복되면 금세 지루해지니 제목 한 줄에만 쓰고 본문은 다른 서체에 맡기는 편이 "
     "낫습니다."),
    (74, "음악의신",
     "획을 직선으로 각지게 꺾고 그 사이에 음표를 끼워 넣은 서체입니다. 한글뿐 아니라 "
     "영문과 숫자까지 같은 방식으로 변형돼 있어 읽는 부담이 이 계열에서 가장 큽니다. "
     "공연 포스터나 플레이리스트 표지의 제목 한 단어처럼, 읽기보다 보는 자리에 "
     "두는 것이 맞습니다."),
    (100, "푸들",
     "획이 가늘고 글자 사이가 넓어 이 계열에서 가장 가벼운 인상을 냅니다. 군데군데 "
     "발바닥 자국이 찍혀 있어 반려동물 계정 이름이나 산책·분양 안내처럼 소재가 맞는 "
     "자리에서 힘을 냅니다. 획이 얇은 만큼 배경이 복잡하면 묻히니 여백을 넉넉히 두고 "
     "쓰세요."),
    (105, "힙합",
     "한글은 굵고 네모틀에 가깝게 정리돼 있어 이 계열 중에서는 가장 단정하게 읽히고, "
     "영문과 숫자는 획을 각지게 깎아 인상이 확 달라집니다. 그래서 한글 제목에 쓰면 "
     "무난하고 로마자를 섞으면 거친 느낌이 살아납니다. 어느 쪽이든 한두 어절짜리 "
     "제목용입니다."),
]


def _migrate_fancy_intros(db: Session):
    """코멘트가 비어 있는 펜시 7종에만 큐레이터 코멘트를 넣는다.

    ⚠ 이미 값이 있으면 건너뛴다. 어드민에서 나중에 고쳐 쓴 글을 배포가
    되돌리는 일이 없어야 한다. app_meta 표시로 두 번 돌지도 않는다.

    meta는 JSON 컬럼이라 딕셔너리를 제자리에서 고치면 SQLAlchemy가 변경을
    알아채지 못한다. 새 딕셔너리로 통째로 갈아끼운다.
    """
    done = db.query(AppMeta).filter(AppMeta.key == FANCY_INTRO_KEY).first()
    if done and done.value == "1":
        return

    filled, skipped, missing = 0, [], []
    for font_id, name, intro in _FANCY_INTROS:
        f = db.query(Font).filter(Font.id == font_id).first()
        if f is None:
            missing.append(f"id={font_id}({name})")
            continue
        if f.name != name:
            # 이름이 다르면 다른 폰트에 남의 글을 붙이는 것이라 손대지 않는다.
            print(f"[migrate] 펜시 코멘트 폰트명 불일치 id={font_id}: DB='{f.name}' 기대='{name}' — 건너뜀")
            continue
        meta = dict(f.meta or {})
        if (meta.get("intro") or "").strip():
            skipped.append(f.name)
            continue
        meta["intro"] = intro
        f.meta = meta
        filled += 1

    if done is None:
        db.add(AppMeta(key=FANCY_INTRO_KEY, value="1"))
    else:
        done.value = "1"
    db.commit()
    msg = f"[migrate] 펜시 큐레이터 코멘트 {filled}종 추가"
    if skipped:
        msg += f" (이미 있어 건너뜀: {', '.join(skipped)})"
    if missing:
        msg += f" (미발견: {', '.join(missing)})"
    print(msg)


def _migrate_summaries(db: Session):
    """짧은 소개(meta.summary)를 넓혀 쓴 문장으로 교체한다 (app/summary_expand.py).

    _migrate_curator_intros 와 같은 규칙이다. **현재 값이 표의 old 와 정확히
    같을 때만** 손댄다. 어드민에서 사람이 고쳐 쓴 문장은 old 와 달라지므로
    그대로 남는다 — 배포가 사람 손을 되돌리는 일은 없어야 한다.

    meta 는 JSON 컬럼이라 딕셔너리를 제자리에서 고치면 SQLAlchemy 가 변경을
    알아채지 못한다. 새 딕셔너리로 통째로 갈아끼운다.
    """
    from .summary_expand import EXPANDED_SUMMARIES, SUMMARY_KEY

    if not EXPANDED_SUMMARIES:
        return

    done = db.query(AppMeta).filter(AppMeta.key == SUMMARY_KEY).first()
    if done and done.value == "1":
        return

    replaced, edited, missing, mismatched = 0, [], [], []
    for item in EXPANDED_SUMMARIES:
        font_id, name = item["id"], item["name"]
        f = db.query(Font).filter(Font.id == font_id).first()
        if f is None:
            missing.append(f"id={font_id}({name})")
            continue
        if f.name != name:
            # 이름이 다르면 다른 폰트에 남의 글을 붙이는 것이라 손대지 않는다.
            mismatched.append(f"id={font_id}: DB='{f.name}' 기대='{name}'")
            continue
        meta = dict(f.meta or {})
        if (meta.get("summary") or "").strip() != item["old"].strip():
            edited.append(f.name)
            continue
        meta["summary"] = item["new"].strip()
        f.meta = meta
        replaced += 1

    if done is None:
        db.add(AppMeta(key=SUMMARY_KEY, value="1"))
    else:
        done.value = "1"
    db.commit()

    msg = f"[migrate] 짧은 소개 확장 {replaced}종 교체"
    if edited:
        msg += f" (사람이 고쳐 둔 글이라 건너뜀: {len(edited)}종)"
    if missing:
        msg += f" (미발견: {', '.join(missing)})"
    if mismatched:
        msg += f" (이름 불일치: {'; '.join(mismatched)})"
    print(msg, flush=True)


def _migrate_curator_intros(db: Session):
    """큐레이터 코멘트를 조사한 확장본으로 교체한다 (app/curator_intros.py).

    ⚠ 이 마이그레이션만 유일하게 **기존 값을 덮어쓴다**. 그래서 표에 적힌
    old(교체 전 원문)와 DB의 현재 값이 정확히 같을 때만 손댄다. 어드민에서
    사람이 고쳐 쓴 글은 old와 달라지므로 그대로 남는다 — 배포가 사람 손을
    되돌리는 일은 없어야 한다.

    meta는 JSON 컬럼이라 딕셔너리를 제자리에서 고치면 SQLAlchemy가 변경을
    알아채지 못한다. 새 딕셔너리로 통째로 갈아끼운다.
    """
    from .curator_intros import CURATOR_INTRO_KEY, EXPANDED_INTROS

    if not EXPANDED_INTROS:
        return

    done = db.query(AppMeta).filter(AppMeta.key == CURATOR_INTRO_KEY).first()
    if done and done.value == "1":
        return

    replaced, edited, missing, mismatched = 0, [], [], []
    for item in EXPANDED_INTROS:
        font_id, name = item["id"], item["name"]
        f = db.query(Font).filter(Font.id == font_id).first()
        if f is None:
            missing.append(f"id={font_id}({name})")
            continue
        if f.name != name:
            # 이름이 다르면 다른 폰트에 남의 글을 붙이는 것이라 손대지 않는다.
            mismatched.append(f"id={font_id}: DB='{f.name}' 기대='{name}'")
            continue
        meta = dict(f.meta or {})
        current = (meta.get("intro") or "").strip()
        if current != item["old"].strip():
            # 어드민에서 고쳐 쓴 글 — 덮어쓰지 않는다.
            edited.append(f.name)
            continue
        meta["intro"] = item["new"].strip()
        f.meta = meta
        replaced += 1

    if done is None:
        db.add(AppMeta(key=CURATOR_INTRO_KEY, value="1"))
    else:
        done.value = "1"
    db.commit()

    msg = f"[migrate] 큐레이터 코멘트 확장 {replaced}종 교체"
    if edited:
        msg += f" (어드민 수정본이라 보존: {', '.join(edited)})"
    if missing:
        msg += f" (미발견: {', '.join(missing)})"
    if mismatched:
        msg += f" (폰트명 불일치: {'; '.join(mismatched)})"
    print(msg)


def _migrate_tag_axes(db: Session):
    """태그 3축 분리 마이그레이션 — DB당 딱 한 번만 실행된다.

    ① 태그 개명/병합(_TAG_RENAMES) ② axis 부여(_TAG_AXIS)
    ③ 모양 태그 고아 폰트 보완(_SHAPE_BACKFILL — 이미 모양 태그가 있으면 건너뜀)

    ⚠ 예전엔 부팅할 때마다 돌았다. 위 세 표가 전부 '태그 이름' 기준이라,
    어드민에서 카테고리 이름을 바꾸면 다음 배포에서 이 함수가 되돌려 놨다:
      · 바꾼 이름이 _TAG_RENAMES의 구 이름이면 ①이 그대로 개명해 버리고,
      · 모양 태그(손글씨·디스플레이 등)를 바꾸면 ③이 그 이름을 못 찾아
        같은 이름의 태그를 새로 만들어 붙였다 — 지운 이름이 매번 되살아났다.
    한 번 적용되면 끝인 일회성 정리 작업이므로 app_meta에 표시하고 다시는
    손대지 않는다. 운영 DB에서 강제로 다시 돌리려면 그 행을 지우면 된다.
    """
    from sqlalchemy import text as _sql_text
    from .models import Tag, Font

    done = db.query(AppMeta).filter(AppMeta.key == TAG_AXIS_MIGRATION_KEY).first()
    if done and done.value == "1":
        return

    # 이미 적용된 DB(= axis가 하나라도 채워져 있음)라면 표시만 남기고 건너뛴다.
    # 여기서 한 번 더 돌리면 지금 어드민에 걸려 있는 이름 변경을 마지막으로
    # 한 번 되돌리게 된다 — 그럴 이유가 없다.
    already = db.execute(
        _sql_text("SELECT COUNT(*) FROM tags WHERE axis IS NOT NULL")
    ).scalar() or 0
    if already:
        db.add(AppMeta(key=TAG_AXIS_MIGRATION_KEY, value="1"))
        db.commit()
        print("[migrate] 태그 3축 분리 — 이미 적용된 DB로 판단, 이후 실행하지 않음")
        return

    # ① 개명 또는 병합
    for old, new in _TAG_RENAMES.items():
        old_tag = db.query(Tag).filter(Tag.name == old).first()
        if not old_tag:
            continue
        new_tag = db.query(Tag).filter(Tag.name == new).first()
        if new_tag is None:
            old_tag.name = new
            print(f"[migrate] 태그 개명: {old} → {new}")
        else:
            for f in list(old_tag.fonts):
                if new_tag not in f.tags:
                    f.tags.append(new_tag)
                f.tags.remove(old_tag)
            db.delete(old_tag)
            print(f"[migrate] 태그 병합: {old} → {new}")
    db.flush()

    # ② axis 부여 — raw SQL 사용.
    # (모델에 axis 속성이 아직 배포되지 않은 중간 상태에서도 동작해야 하므로
    #  ORM 속성 접근 대신 UPDATE 문으로 처리. 단일 파일 순차 배포 안전성.)
    from sqlalchemy import text
    changed = 0
    for tag_name, axis in _TAG_AXIS.items():
        result = db.execute(
            text("UPDATE tags SET axis = :axis WHERE name = :name AND (axis IS NULL OR axis != :axis)"),
            {"axis": axis, "name": tag_name},
        )
        changed += result.rowcount or 0
    if changed:
        print(f"[migrate] tags.axis 부여: {changed}건")

    # ③ 모양 고아 보완 (ORM은 name/fonts 관계만 사용 — axis는 SQL로 후처리)
    shape_names = {n for n, a in _TAG_AXIS.items() if a == "shape"}
    tag_by_name = {t.name: t for t in db.query(Tag).all()}
    fixed = 0
    for font_name, shape_name in _SHAPE_BACKFILL.items():
        font = db.query(Font).filter(Font.name == font_name).first()
        if not font:
            continue
        if {t.name for t in font.tags} & shape_names:
            continue  # 이미 모양 태그 보유
        shape_tag = tag_by_name.get(shape_name)
        if shape_tag is None:
            shape_tag = Tag(name=shape_name)
            db.add(shape_tag)
            db.flush()
            db.execute(
                text("UPDATE tags SET axis = 'shape' WHERE name = :name"),
                {"name": shape_name},
            )
            tag_by_name[shape_name] = shape_tag
        font.tags.append(shape_tag)
        fixed += 1
    if fixed:
        print(f"[migrate] 모양 고아 보완: {fixed}건")

    db.add(AppMeta(key=TAG_AXIS_MIGRATION_KEY, value="1"))
    db.commit()


def _seed_admin(db: Session):
    if db.query(AdminUser).count() > 0:
        return
    admin = AdminUser(
        username=DEFAULT_ADMIN_USERNAME,
        password_hash=hash_password(DEFAULT_ADMIN_PASSWORD),
        must_change_password=True,
    )
    db.add(admin)
    db.commit()
    print(f"[seed] 기본 관리자 생성: {DEFAULT_ADMIN_USERNAME}")


def _seed_fonts_and_tags(db: Session):
    if db.query(Font).count() > 0:
        return
    if not SEED_PATH.exists():
        print(f"[seed] seed_data.json 없음: {SEED_PATH}")
        return
    with open(SEED_PATH, encoding="utf-8") as f:
        data = json.load(f)

    # 카테고리 먼저
    tag_map = {}
    for i, name in enumerate(data["tags"]):
        tag = Tag(name=name, sort_order=(i + 1) * 10)
        db.add(tag)
        tag_map[name] = tag
    db.flush()

    # 폰트 — has_file은 static/fonts/ 안에 파일이 있는지로 판단
    for i, fdata in enumerate(data["fonts"]):
        font_id = fdata["id"]
        has_file = (BUNDLED_FONTS_DIR / f"font-{font_id:03d}.woff2").exists()
        font = Font(
            id=font_id,
            name=fdata["name"],
            maker=fdata["maker"],
            weights=fdata.get("weights", "1종"),
            url=fdata.get("url", ""),
            stack=fdata.get("stack", "'Nanum Gothic',sans-serif"),
            is_english=fdata.get("is_english", False),
            has_file=has_file,
            sort_order=(i + 1) * 10,
            meta=fdata.get("meta", {}),
        )
        for tname in fdata.get("tags", []):
            if tname in tag_map:
                font.tags.append(tag_map[tname])
        db.add(font)
    db.commit()
    print(f"[seed] 폰트 {len(data['fonts'])}개, 카테고리 {len(data['tags'])}개 삽입")


from .pairing_data import PAIRING_SEED, PAIRING_SEED_VERSION


def _norm_name(s: str) -> str:
    """폰트 이름 정규화 — 공백 제거 + 소문자 (시드/업로드 표기 차이 흡수)"""
    return "".join((s or "").split()).lower()


def _seed_pairings(db: Session):
    """페어링 시드 삽입 (이름 매칭, 버전 관리).

    - 저장된 pairing_seed_version과 현재 버전이 다르면 지우고 재삽입
    - 이름을 DB 폰트 이름과 정규화 매칭, 실패한 조합은 스킵 (사이트엔 자동으로 안 보임)
    - 어드민 페어링 관리 도입 후에는 버전을 올리지 말 것 (수동 데이터 보호)
    """
    meta = db.query(AppMeta).filter(AppMeta.key == "pairing_seed_version").first()
    if meta and meta.value == PAIRING_SEED_VERSION:
        return  # 최신 버전 시드 이미 적용됨
    # 버전이 다르면 기존 시드를 지우고 재삽입 (어드민 관리 도입 후엔 버전 올리지 말 것)
    db.query(FontPairing).delete()
    if meta is None:
        meta = AppMeta(key="pairing_seed_version", value=PAIRING_SEED_VERSION)
        db.add(meta)
    else:
        meta.value = PAIRING_SEED_VERSION
    items = PAIRING_SEED

    fonts_by_norm = {}
    for font in db.query(Font).all():
        fonts_by_norm.setdefault(_norm_name(font.name), font)

    inserted, skipped = 0, []
    for i, it in enumerate(items):
        tf = fonts_by_norm.get(_norm_name(it.get("title_font_name", "")))
        bf = fonts_by_norm.get(_norm_name(it.get("body_font_name", "")))
        if not tf or not bf:
            skipped.append(f"#{it.get('id', i)} {it.get('title_font_name')}+{it.get('body_font_name')}")
            continue
        db.add(FontPairing(
            theme=it.get("theme", ""),
            title_font_id=tf.id,
            body_font_id=bf.id,
            sample_title=it.get("sample_title", ""),
            sample_body=it.get("sample_body", ""),
            description=it.get("description", ""),
            title_weight=int(it.get("title_weight", 700)),
            body_weight=int(it.get("body_weight", 400)),
            sort_order=(i + 1) * 10,
        ))
        inserted += 1
    db.commit()
    print(f"[seed] 페어링 {inserted}개 삽입 (v{PAIRING_SEED_VERSION})" + (f", 매칭실패 {len(skipped)}건: {', '.join(skipped)}" if skipped else ""))


from .use_case_data import USE_CASE_SEED, USE_CASE_SEED_VERSION


def _seed_use_cases(db: Session):
    """용도 허브 시드 삽입 (버전 관리).

    - 저장된 use_case_seed_version과 현재 버전이 다르면 지우고 재삽입
    - 폰트는 font_id로 연결하고, 시드에 적힌 이름과 실제 DB 폰트명을 대조해
      다르면 경고를 남긴다 (연결은 id 기준이라 끊어지지 않는다)
    - 존재하지 않는 font_id는 건너뛰되 반드시 로그를 남긴다 — 조용히 비는 허브가
      생기면 원인 추적에 시간이 든다
    - 어드민에서 편집한 이력이 있으면 시드는 아예 손대지 않는다 (아래 가드)
    """
    from .models import UseCase, UseCaseFont, UseCasePhrase

    # 어드민에서 한 번이라도 편집했다면 시드는 절대 덮어쓰지 않는다.
    # 버전만 올리면 지우고 다시 넣는 구조라, 이 방어가 없으면 운영자가
    # 다듬어 놓은 문구가 배포 한 번에 통째로 사라진다.
    edited = db.query(AppMeta).filter(AppMeta.key == "use_case_admin_edited").first()
    if edited and edited.value == "1":
        meta = db.query(AppMeta).filter(AppMeta.key == "use_case_seed_version").first()
        if not meta or meta.value != USE_CASE_SEED_VERSION:
            print(
                "[seed] 용도 허브 시드 건너뜀 — 어드민에서 편집된 이력이 있어 덮어쓰지 않습니다. "
                "시드로 되돌리려면 app_meta의 use_case_admin_edited 행을 지우세요."
            )
        return

    meta = db.query(AppMeta).filter(AppMeta.key == "use_case_seed_version").first()
    if meta and meta.value == USE_CASE_SEED_VERSION:
        return  # 최신 버전 시드 이미 적용됨

    db.query(UseCasePhrase).delete()
    db.query(UseCaseFont).delete()
    db.query(UseCase).delete()
    if meta is None:
        meta = AppMeta(key="use_case_seed_version", value=USE_CASE_SEED_VERSION)
        db.add(meta)
    else:
        meta.value = USE_CASE_SEED_VERSION

    tags_by_name = {t.name: t for t in db.query(Tag).all()}
    fonts_by_id = {f.id: f for f in db.query(Font).all()}

    inserted = 0
    missing_fonts = []
    renamed_fonts = []
    missing_tags = []

    for i, uc in enumerate(USE_CASE_SEED):
        tag_id = None
        if uc["tag_name"]:
            tag = tags_by_name.get(uc["tag_name"])
            if tag is None:
                missing_tags.append(f"{uc['slug']}←{uc['tag_name']}")
            else:
                tag_id = tag.id

        row = UseCase(
            slug=uc["slug"],
            title=uc["title"],
            subtitle=uc.get("subtitle", ""),
            tag_id=tag_id,
            criteria=uc.get("criteria", ""),
            howto=uc.get("howto", ""),
            tips=uc.get("tips", []),
            is_active=True,
            sort_order=(i + 1) * 10,
        )
        db.add(row)
        db.flush()

        for rank, (font_id, expected_name, reason) in enumerate(uc.get("fonts", []), start=1):
            font = fonts_by_id.get(font_id)
            if font is None:
                missing_fonts.append(f"{uc['slug']}#{rank} id={font_id}({expected_name})")
                continue
            if font.name != expected_name:
                renamed_fonts.append(f"id={font_id} 시드'{expected_name}' vs DB'{font.name}'")
            db.add(UseCaseFont(
                use_case_id=row.id,
                font_id=font_id,
                rank=rank,
                reason=reason,
            ))

        for j, text_ in enumerate(uc.get("phrases", [])):
            db.add(UseCasePhrase(
                use_case_id=row.id,
                text=text_,
                sort_order=(j + 1) * 10,
            ))
        inserted += 1

    db.commit()

    print(f"[seed] 용도 허브 {inserted}개 삽입 (v{USE_CASE_SEED_VERSION})")
    if missing_tags:
        print(f"[seed] ⚠ 용도 허브 태그 미발견 {len(missing_tags)}건: {', '.join(missing_tags)}")
    if missing_fonts:
        print(f"[seed] ⚠ 용도 허브 폰트 미발견 {len(missing_fonts)}건: {', '.join(missing_fonts)}")
    if renamed_fonts:
        print(f"[seed] ℹ 폰트명 변경 감지 {len(renamed_fonts)}건 (id 연결이라 정상 동작): {', '.join(renamed_fonts)}")


def _seed_gif_use_cases(db: Session):
    """GIF 생성기 용도 5종 + 용도별 폰트.

    어드민이 폰트를 하나라도 넣거나 뺐으면 그 뒤로는 손대지 않는다.
    이 용도 목록은 '운영자가 계속 다듬는 것'이 전제라 시드가 덮어쓰면
    작업이 통째로 사라진다 — 템플릿 시드와 같은 방어다.
    """
    from .models import GifUseCase, GifUseCaseFont
    from .gif_use_case_data import GIF_USE_CASES, GIF_USE_CASE_SEED_VERSION

    edited = db.query(AppMeta).filter(AppMeta.key == "gif_use_case_admin_edited").first()
    if edited and edited.value == "1":
        return

    meta = db.query(AppMeta).filter(AppMeta.key == "gif_use_case_seed_version").first()
    if meta and meta.value == GIF_USE_CASE_SEED_VERSION:
        return

    db.query(GifUseCaseFont).delete()
    db.query(GifUseCase).delete()
    if meta is None:
        db.add(AppMeta(key="gif_use_case_seed_version", value=GIF_USE_CASE_SEED_VERSION))
    else:
        meta.value = GIF_USE_CASE_SEED_VERSION

    font_ids = {f.id for f in db.query(Font.id).all()}
    missing = []
    for i, uc in enumerate(GIF_USE_CASES):
        row = GifUseCase(
            slug=uc["slug"], title=uc["title"], subtitle=uc.get("subtitle", ""),
            is_active=True, sort_order=i * 10,
        )
        db.add(row)
        db.flush()          # id가 있어야 폰트 줄을 붙인다
        rank = 0
        for fid in uc["fonts"]:
            if fid not in font_ids:
                missing.append(f"{uc['slug']}←폰트{fid}")
                continue
            db.add(GifUseCaseFont(gif_use_case_id=row.id, font_id=fid, rank=rank))
            rank += 1
    db.commit()
    print(f"[seed] GIF 용도 {len(GIF_USE_CASES)}종 삽입 (v{GIF_USE_CASE_SEED_VERSION})")
    if missing:
        print(f"[seed] ⚠ GIF 용도 폰트 미발견 {len(missing)}건: {', '.join(missing)}")


def _seed_gif_templates(db: Session):
    """GIF 생성기 템플릿 시드 48종.

    운영자가 어드민(/admin/gif)에서 하나라도 저장·삭제하면 그 뒤로는
    시드가 절대 손대지 않는다. 이 방어가 없으면 다듬어 놓은 템플릿이
    배포 한 번에 통째로 되돌아간다 — 용도 허브 시드와 같은 이유다.

    없는 폰트 id는 건너뛰지 않고 font_id=None으로 넣는다. 건너뛰면
    번호가 비어 조용히 47종이 되고, 왜 하나가 없는지 나중에 못 찾는다.
    어드민 목록에서 폰트 없는 템플릿으로 보이는 편이 낫다.
    """
    from .models import GifTemplate
    from .gif_template_data import GIF_TEMPLATES, GIF_TEMPLATE_SEED_VERSION

    edited = db.query(AppMeta).filter(AppMeta.key == "gif_template_admin_edited").first()
    if edited and edited.value == "1":
        return

    meta = db.query(AppMeta).filter(AppMeta.key == "gif_template_seed_version").first()
    if meta and meta.value == GIF_TEMPLATE_SEED_VERSION:
        return  # 최신 버전 시드 이미 적용됨

    db.query(GifTemplate).delete()
    if meta is None:
        db.add(AppMeta(key="gif_template_seed_version", value=GIF_TEMPLATE_SEED_VERSION))
    else:
        meta.value = GIF_TEMPLATE_SEED_VERSION

    font_ids = {f.id for f in db.query(Font.id).all()}
    missing = []
    for t in GIF_TEMPLATES:
        fid = t["font_id"]
        if fid not in font_ids:
            missing.append(f"{t['number']}←폰트{fid}")
            fid = None
        db.add(GifTemplate(
            number=t["number"], title=t["title"], hub_slug=t["hub_slug"],
            anim=t["anim"], anim_category=t["anim_category"], effect=t["effect"],
            ratio=t["ratio"], gif_rating=t["gif_rating"],
            font_id=fid, font_weight=t["font_weight"],
            sample_text=t["sample_text"], config=t["config"],
            is_active=t["is_active"], sort_order=t["sort_order"],
        ))
    db.commit()
    print(f"[seed] GIF 템플릿 {len(GIF_TEMPLATES)}종 삽입 (v{GIF_TEMPLATE_SEED_VERSION})")
    if missing:
        print(f"[seed] ⚠ GIF 템플릿 폰트 미발견 {len(missing)}건: {', '.join(missing)}")


# ── 웹폰트 굵기를 DB에 채운다 (2026-08) ─────────────────────────
#
# 화면에서는 웹폰트인데 DB는 그걸 몰랐다.
#
# static/ffp-fontface.js 의 WEBFONT_MAP 이 이 폰트들을 CDN에서 불러온다.
# 그래서 브라우저는 나눔스퀘어를 700·800으로도 그릴 수 있다. 그런데 DB의
# webfont_family/webfont_weights 가 비어 있어서, 서버의 _merged_weights 는
# 대표 파일 하나(400)만 보고 "이 폰트는 400뿐"이라고 답했다.
#
# 그 결과 조합 엔진이 타이틀 굵기를 700으로 고르려 해도 400밖에 없다고 보고
# 400을 내보냈다. 나눔스퀘어가 제목으로 나올 때 얇게 나오던 이유다.
#
# 값은 WEBFONT_MAP 에서 그대로 옮겼다. 이미 그 CSS로 화면을 그리고 있으므로
# 없는 굵기를 지어내는 것이 아니다. Raleway·Noto Sans KR 은 이미 이렇게
# 등록돼 있고 정상으로 동작한다 — 그 둘과 같은 상태로 맞추는 것이다.
WEBFONT_WEIGHT_KEY = "webfont_weight_fill_v1"

# (id, 폰트명, 웹폰트 family, CSS 주소, 굵기)
_WEBFONT_FILL = [
    (101, '프리텐다드', 'Pretendard Variable',
     'https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css',
     '100,200,300,400,500,600,700,800,900'),
    (157, '수트', 'SUIT Variable',
     'https://cdn.jsdelivr.net/gh/sun-typeface/SUIT@2/fonts/variable/woff2/SUIT-Variable.css',
     '100,200,300,400,500,600,700,800,900'),
    (33, '마루부리', 'MaruBuri',
     'https://hangeul.pstatic.net/hangeul_static/css/maru-buri.css',
     '300,400,600,700'),
    (23, '나눔스퀘어', 'NanumSquare',
     'https://cdn.jsdelivr.net/gh/moonspam/NanumSquare@master/nanumsquare.css',
     '300,400,700,800'),
    (135, 'Montserrat', 'Montserrat',
     'https://fonts.googleapis.com/css2?family=Montserrat:wght@100..900&display=swap',
     '100,200,300,400,500,600,700,800,900'),
    (136, 'OpenSans', 'Open Sans',
     'https://fonts.googleapis.com/css2?family=Open+Sans:wght@300..800&display=swap',
     '300,400,500,600,700,800'),
    (142, 'Roboto', 'Roboto',
     'https://fonts.googleapis.com/css2?family=Roboto:wght@100;300;400;500;700;900&display=swap',
     '100,300,400,500,700,900'),
    (138, 'Petrona', 'Petrona',
     'https://fonts.googleapis.com/css2?family=Petrona:wght@100..900&display=swap',
     '100,200,300,400,500,600,700,800,900'),
    (139, 'Playfair Display', 'Playfair Display',
     'https://fonts.googleapis.com/css2?family=Playfair+Display:wght@400..900&display=swap',
     '400,500,600,700,800,900'),
    (128, 'LibreBodoni', 'Libre Bodoni',
     'https://fonts.googleapis.com/css2?family=Libre+Bodoni:wght@400..700&display=swap',
     '400,500,600,700'),
    (121, 'DancingScript', 'Dancing Script',
     'https://fonts.googleapis.com/css2?family=Dancing+Script:wght@400..700&display=swap',
     '400,500,600,700'),
    (120, 'CinzelDecorative', 'Cinzel Decorative',
     'https://fonts.googleapis.com/css2?family=Cinzel+Decorative:wght@400;700;900&display=swap',
     '400,700,900'),
    (115, 'BonaNova', 'Bona Nova',
     'https://fonts.googleapis.com/css2?family=Bona+Nova:wght@400;700&display=swap',
     '400,700'),
]


def _migrate_webfont_weights(db: Session):
    """CDN 웹폰트로 그려지는 폰트에 굵기 정보를 채운다.

    ⚠ 이미 webfont_family 가 있으면 건너뛴다. 어드민이 손으로 등록해 둔 것을
    배포가 덮어쓰면 안 된다. app_meta 표시로 두 번 돌지도 않는다.

    폰트명이 다르면 손대지 않는다 — id 가 밀렸을 때 남의 폰트에 엉뚱한 CDN을
    붙이는 것이 가장 나쁘다.
    """
    done = db.query(AppMeta).filter(AppMeta.key == WEBFONT_WEIGHT_KEY).first()
    if done and done.value == "1":
        return

    filled, skipped, missing = 0, [], []
    for font_id, name, family, css_url, weights in _WEBFONT_FILL:
        f = db.query(Font).filter(Font.id == font_id).first()
        if f is None:
            missing.append("id=%d(%s)" % (font_id, name))
            continue
        if f.name != name:
            print("[migrate] 웹폰트 굵기 폰트명 불일치 id=%d: DB='%s' 기대='%s' — 건너뜀"
                  % (font_id, f.name, name))
            continue
        if f.webfont_family:
            skipped.append(f.name)
            continue
        f.webfont_family = family
        f.webfont_css_url = css_url
        f.webfont_weights = weights
        f.weights = "%d종" % len(weights.split(","))
        filled += 1

    if done is None:
        db.add(AppMeta(key=WEBFONT_WEIGHT_KEY, value="1"))
    else:
        done.value = "1"
    db.commit()
    print("[migrate] 웹폰트 굵기 채움: %d종 · 이미 있어 건너뜀 %d종%s"
          % (filled, len(skipped), (" · 없는 id " + ", ".join(missing)) if missing else ""))


# ── 지저분하게 저장된 웹폰트 CSS 주소 정리 (2026-08) ────────────
#
# <link> 태그에서 **따옴표 안쪽부터 끝까지** 긁어 붙이면 이런 값이 저장됐다.
#
#     https://fonts.googleapis.com/css2?family=Nanum+Brush+Script&display=swap" rel="stylesheet
#
# 이 값으로 <link>를 만들면 브라우저가 주소를 못 읽어 폰트가 통째로 안 뜬다.
# 조용히 실패해서 "등록은 했는데 화면에 안 나온다"로만 보인다. 나눔손글씨붓을
# 새로 올렸을 때 드러났고, 같은 값이 Noto Sans CJK KR·Noto Serif KR 에도 있었다.
#
# 저장할 때 걸러내도록 normalize_css_url 을 고쳤다(app/webfont_check.py).
# 이건 이미 들어가 있는 값을 한 번 훑어 고치는 쪽이다.
CSS_URL_CLEAN_KEY = "webfont_css_url_clean_v1"


def _migrate_site_urls(db: Session):
    """DB 에 절대주소로 박힌 '우리 사이트' 링크를 현재 도메인으로 맞춘다.

    어디에 있나
    ----------
    와이즈폰트 자사 폰트 14종이 배포처를 폰트픽 안(/wisefont/{slug})에 두고
    있어서, 두 자리에 우리 도메인이 절대주소로 들어가 있다.

        Font.url               배포처 링크
        Font.meta.license.url  "저작권자 원문" — 화면에 주소가 그대로 보인다

    상대경로로 바꾸지 않는 이유가 두 번째다. 화면에 "/wisefont/tadaktadak"
    라고 뜨면 사람이 주소로 읽지 못한다.

    언제 도나
    --------
    **시작할 때마다 돈다.** 폰트 239종을 한 번 훑는 일이라 가볍고, 현재
    주소로 시작하는 값은 건드리지 않으므로 몇 번을 돌아도 결과가 같다.
    바뀐 것이 있을 때만 커밋한다.

    예전에는 목적지 호스트를 키로 "한 번만" 돌렸다. 그런데 그러면 **옛
    도메인으로 되돌아갈 때 안 돈다.** co.kr → tdtd.io 로 옮기기 전, 코드만
    먼저 배포된 시점에 site_urls:freefontpick.co.kr 가 이미 '완료'로 찍혀
    있어서, tdtd.io → co.kr 로 되돌리자 와이즈폰트 14종의 링크가 tdtd.io 에
    그대로 남을 뻔했다. 한 방향으로만 옮긴다는 가정이 틀렸던 것이다.

    무엇을 바꾸나
    ------------
    우리 옛 주소로 **시작하는** 값만 그 앞부분을 갈아끼운다. 제작사 사이트
    같은 남의 주소는 건드리지 않는다.
    """
    from .site import SITE_URL

    # 우리 사이트를 가리키던 절대주소들. 옛 도메인은 코드에 남겨 둔다 —
    # 환경변수를 안 넘긴 서버에서도 이 마이그레이션은 돌아야 한다.
    hosts = ["freefontpick.co.kr", "www.freefontpick.co.kr", "freefontpick.tdtd.io"]
    hosts += [h.strip().lower()
              for h in (os.getenv("LEGACY_HOSTS") or "").split(",") if h.strip()]
    origins = [s + "://" + h for h in dict.fromkeys(hosts) for s in ("https", "http")]
    origins = [o for o in origins if o != SITE_URL]

    def _swap(v):
        """우리 옛 주소면 새 주소로 바꾼 값을, 아니면 None 을 돌려준다."""
        if not isinstance(v, str):
            return None
        for o in origins:
            if v.startswith(o):
                return SITE_URL + v[len(o):]
        return None

    changed = []
    for f in db.query(Font).all():
        hit = False
        new_url = _swap(f.url)
        if new_url:
            f.url = new_url
            hit = True
        meta = dict(f.meta or {})
        lic = meta.get("license")
        if isinstance(lic, dict):
            new_lic = _swap(lic.get("url"))
            if new_lic:
                lic = dict(lic)
                lic["url"] = new_lic
                meta["license"] = lic
                # JSON 컬럼은 제자리에서 고치면 SQLAlchemy 가 못 알아챈다.
                f.meta = meta
                hit = True
        if hit:
            changed.append(f.name)

    if not changed:
        return
    db.commit()
    print("[migrate] 사이트 절대주소 → %s: %d종%s"
          % (SITE_URL, len(changed),
             (" — " + ", ".join(changed)) if changed else ""), flush=True)


# 폰트 미리보기 stack 에서 걷어낼 구글 폰트들.
# font.html / index.html 의 <head> 가 한 줄로 불러오던 24종 그대로다.
WEBFONT_FALLBACKS = {
    "Nanum Gothic", "Nanum Pen Script", "Nanum Square", "Nanum Myeongjo",
    "Nanum Brush Script", "Black Han Sans", "Do Hyeon", "Jua", "Gugi",
    "Hi Melody", "Noto Sans KR", "Anton", "Bangers", "Lobster", "Monoton",
    "Raleway", "Press Start 2P", "Dancing Script", "Kaushan Script",
    "Cinzel Decorative", "Bona Nova", "Bungee", "Petrona", "Pavanam",
}
STACK_FALLBACK_KEY = "strip_webfont_fallbacks_v1"


def _migrate_strip_webfont_fallbacks(db: Session):
    """폰트 stack 에서 구글 폰트 대체 서체를 걷어낸다.

    무엇이 문제였나
    --------------
    폰트마다 stack 이 이렇게 저장돼 있었다.

        'FFP-068','Nanum Pen Script',cursive

    앞은 우리가 올린 폰트 파일이고, 가운데 구글 폰트는 **우리 폰트가
    받아지는 동안 잠깐 보여줄 대체 서체**다. 그런데 브라우저는 그 잠깐을
    위해 구글 폰트를 진짜로 내려받는다. 폰트 하나 보여주려고 두 개를
    받는 셈이다.

    상세페이지 한 장에서 실측한 값이다.

        구글 폰트 2,487 KB 중 화면에 실제로 쓰인 것 1,121 KB
        나머지 1,365 KB 는 대체 서체로만 받고 버려진다

    대체 서체는 시스템 한글 폰트(sans-serif → 맑은 고딕 / Apple SD
    고딕네오)로 충분하다. 0바이트에 즉시 보인다.

    안전한가
    -------
    stack 은 대체 서체 목록일 뿐이다. 실제로 그릴 폰트는 클라이언트가
    앞에 붙인다 — 파일이 있으면 FFP-NNN, 웹폰트면 webfont_family
    (static/ffp-fontface.js 의 getEffectiveStack 참고). 그래서 구글 폰트
    이름을 빼도 폰트가 바뀌어 보이지 않는다.

    다만 파일도 웹폰트 주소도 없는 폰트라면 stack 이 유일한 단서일 수
    있으므로 그런 행은 건너뛴다.
    """
    done = db.query(AppMeta).filter(AppMeta.key == STACK_FALLBACK_KEY).first()
    if done and done.value == "1":
        return

    def _strip(stack: str) -> str:
        # 패밀리 이름에는 콤마가 없으므로 콤마로 잘라도 안전하다.
        parts = [p.strip() for p in stack.split(",") if p.strip()]
        kept = [p for p in parts if p.strip("'\"") not in WEBFONT_FALLBACKS]
        return ",".join(kept)

    changed, skipped = [], []
    for f in db.query(Font).all():
        raw = (f.stack or "").strip()
        if not raw:
            continue
        new = _strip(raw)
        if new == raw:
            continue
        # 그릴 폰트를 클라이언트가 못 붙여 주는 경우에만 원본을 남긴다.
        if not f.has_file and not f.webfont_css_url:
            skipped.append(f.name)
            continue
        f.stack = new
        changed.append(f.name)

    if done is None:
        db.add(AppMeta(key=STACK_FALLBACK_KEY, value="1"))
    else:
        done.value = "1"
    db.commit()

    msg = "[migrate] stack 대체 서체 정리: %d종" % len(changed)
    if skipped:
        msg += " (파일·웹폰트 주소가 없어 건너뜀: %s)" % ", ".join(skipped)
    print(msg, flush=True)


def _migrate_clean_css_urls(db: Session):
    """주소에 따옴표·꺾쇠·공백이 섞인 행만 골라 정리한다.

    멀쩡한 주소는 건드리지 않는다 — normalize_css_url 을 통과시켜 값이
    달라지는 것만 바꾼다.
    """
    done = db.query(AppMeta).filter(AppMeta.key == CSS_URL_CLEAN_KEY).first()
    if done and done.value == "1":
        return

    from .webfont_check import normalize_css_url

    fixed = []
    rows = db.query(Font).filter(Font.webfont_css_url.isnot(None)).all()
    for f in rows:
        raw = f.webfont_css_url or ""
        clean = normalize_css_url(raw)
        if clean and clean != raw:
            f.webfont_css_url = clean
            fixed.append(f.name)

    if done is None:
        db.add(AppMeta(key=CSS_URL_CLEAN_KEY, value="1"))
    else:
        done.value = "1"
    db.commit()
    print("[migrate] 웹폰트 주소 정리: %d종%s"
          % (len(fixed), (" — " + ", ".join(fixed)) if fixed else ""))


# ── 아리따 굵기 표기 맞추기 (2026-08) ───────────────────────────
#
# 아리따 부리·돋움에 굵기 5종씩(100·300·500·600·700)을 fonts/weights/ 에 넣고
# manifest.json 으로 이어 붙였다. 그런데 카드와 상세페이지에 찍히는 "1종/5종"
# 글자는 그 파일들과 다른 값이다 — DB 의 Font.weights 필드다.
#
# 파일만 넣으면 '굵기별 보기'는 5줄이 되는데 표기는 1종으로 남아 어긋난다.
# manifest 에 든 다른 45종은 파일 수와 표기가 모두 맞아 있다.
#
# ⚠ 대표 굵기(primary_weight)는 건드리지 않는다. 둘 다 400인데 400짜리 파일은
#   없다. 어드민이 올려 둔 대표 파일이 따로 있어 화면은 그것으로 그려지므로,
#   여기서 400을 300이나 500으로 바꾸면 폰트 이름의 인상이 말없이 달라진다.
#   바꿀지는 눈으로 보고 정할 일이라 어드민에 맡긴다.
ARITA_WEIGHTS_KEY = "arita_weights_v1"

# (폰트명, 굵기 표기) — 폰트명이 다르면 손대지 않는다
_ARITA = [("아리따 부리", "5종"), ("아리따 돋움", "5종")]


def _migrate_arita_weights(db: Session):
    done = db.query(AppMeta).filter(AppMeta.key == ARITA_WEIGHTS_KEY).first()
    if done and done.value == "1":
        return

    changed = []
    for name, label in _ARITA:
        f = db.query(Font).filter(Font.name == name).first()
        if f is None:
            print("[migrate] 아리따 굵기: '%s' 를 못 찾음 — 건너뜀" % name)
            continue
        if f.weights == label:
            continue
        changed.append("%s %s→%s" % (name, f.weights, label))
        f.weights = label

    if done is None:
        db.add(AppMeta(key=ARITA_WEIGHTS_KEY, value="1"))
    else:
        done.value = "1"
    db.commit()
    print("[migrate] 아리따 굵기 표기: %d종%s"
          % (len(changed), (" — " + ", ".join(changed)) if changed else ""))


# ─── 조합 설명의 주격 조사 (2026-10-07) ─────────────────────────────
# 자동으로 만든 조합 설명(app/routers/pairings.py _describe)이 이름 뒤에 늘 '가'를 붙였다.
# 그래서 '에스코어드림가 본문을'·'…제목용 고딕가 제목을' 처럼 틀린 문장이 3,060개 중 794개였다.
# 생성기는 고쳤고(app/josa.py), 이미 저장된 설명은 여기서 조사만 다시 고른다.
#
# 시작할 때마다 돈다. 틀에 맞는 설명만 손대고, 이미 맞으면 그대로라 몇 번을 돌아도 결과가 같다.
# 어드민이 손으로 고친 설명은 틀에 안 맞으면 건드리지 않는다. 바뀐 것이 있을 때만 커밋한다.
# 실패해도 뒤의 시드(build_font_resolution 등)는 돌아야 하므로 예외를 삼킨다.
def _migrate_pairing_josa(db: Session):
    try:
        from .routers.pairings import fix_description_josa
        rows = (db.query(FontPairing.id, FontPairing.description)
                .filter(FontPairing.description.like("%제목을 잡고%")).all())
        n = 0
        for pid, desc in rows:
            new = fix_description_josa(desc)
            if new != desc:
                db.query(FontPairing).filter(FontPairing.id == pid).update(
                    {"description": new}, synchronize_session=False)
                n += 1
        if n:
            db.commit()
            print("[migrate] 조합 설명 조사: %d건 고침" % n, flush=True)
    except Exception as e:
        db.rollback()
        print("[migrate] 조합 설명 조사 실패 (건너뜀): %s" % e, flush=True)
