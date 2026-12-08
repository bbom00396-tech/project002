import calendar
from collections import Counter
from datetime import datetime
import html
import os
import platform
import random
import re
import unicodedata
from urllib.parse import urljoin
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
import matplotlib.pyplot as plt
from matplotlib import font_manager, rcParams
import pandas as pd
import requests
import streamlit as st
from wordcloud import WordCloud

st.set_page_config(page_title="논어집람 - 논어 빈출 한자 및 강학록", layout="wide")

# ==============================================================================
# 0. 핵심 상수 정의
# ==============================================================================
BASE_API_URL = "http://db.cyberseodang.or.kr/front/openapi/sabu.do"
BASE_SITE_URL = "http://db.cyberseodang.or.kr"

TAB_1 = "논어 내 빈출 단어 수집 프로그램"
TAB_2 = "한자 암기 도우미^^"
TAB_3 = "시험 기록 캘린더"
TABS = [TAB_1, TAB_2, TAB_3]
DF_COLS = ["문헌ID", "자료명", "원문", "페이지", "서비스URL"]

# 수집 제외 한자 (숫자·갖은자 + 차례·서지 불용 한자 + 論語 + 子·曰)
EXCLUDED_HANJA = set(
    "一二三四五六七八九十百千萬億兆零〇壹貳參肆伍陸柒捌玖拾佰仟万廿卅卌"
    "第篇章節卷部冊册編目錄序跋註注集解譯疏傳本上下中前後首末條項號頁論語子曰"
)
TOC_PATTERN = re.compile(
    r"論\s*語|第\s*[一二三四五六七八九十百千零〇0-9]+\s*[篇章節卷部冊册編條項號頁]?"
)

# 두음법칙 및 채점용 핵심 유의어 그룹
DUEUM_MAP = {
    "례": "예", "래": "내", "로": "노", "락": "낙", "란": "난", "량": "양",
    "력": "역", "련": "연", "렬": "열", "령": "영", "록": "녹", "론": "논",
    "류": "유", "륙": "육", "륜": "윤", "률": "율", "릉": "능", "리": "이",
    "린": "인", "림": "임", "립": "입", "녀": "여", "년": "연", "념": "염",
}
SYNONYM_GROUPS = [
    {"가로", "말", "말하", "말씀", "이르", "고하"},
    {"배우", "배울", "익히", "공부", "학문"},
    {"어질", "인자", "착하"},
    {"길", "도리", "이치"},
    {"알", "깨달", "지혜"},
    {"아닐", "아니", "없"},
    {"말이을", "어조사", "잇기", "이을"},
    {"갈", "가", "어조사", "이"},
    {"할", "하", "행하", "될", "위하"},
    {"즐겁", "즐거우", "기쁘", "즐기", "풍류"},
    {"예도", "예절", "예의"},
    {"벗", "친구", "동무"},
    {"나라", "국가"},
    {"임금", "군주", "왕"},
    {"바르", "정사", "정치", "다스리"},
]


# ==============================================================================
# 1. 상태 초기화 및 공통 유틸리티
# ==============================================================================
def init_state():
    """세션 상태를 간결하게 초기화한다."""
    defaults = {
        "df": pd.DataFrame(columns=DF_COLS),
        "xml_preview": "",
        "top50": [],
        "active_tab": TAB_1,
        "exam_questions": [],
        "exam_results": [],
        "exam_submitted": False,
        "show_wrong": False,
        "round_id": 0,
        "exam_note": "",
        "exam_logs": [],
        "dict_cache": {},
        "exam_click": (None, 0),
        "norm_click": (None, 0),
        "edit_date": None,
        "schedules": {},
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


def set_tab(tab_name: str):
    """상단 탭 클릭 및 강제 화면 전환을 처리한다."""
    st.session_state.active_tab = tab_name


@st.cache_resource
def get_font_path():
    """OS별 한글·한자 호환 폰트 경로를 반환한다."""
    sys_name = platform.system()
    paths = {
        "Windows": [r"C:\Windows\Fonts\batang.ttc", r"C:\Windows\Fonts\malgun.ttf"],
        "Darwin": ["/System/Library/Fonts/Supplemental/AppleMyungjo.ttf", "/System/Library/Fonts/AppleSDGothicNeo.ttc"],
    }.get(sys_name, [
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        "/usr/share/fonts/truetype/unfonts-core/UnBatang.ttf",
        "/usr/share/fonts/truetype/nanum/NanumMyeongjo.ttf",
    ])
    for p in paths:
        if os.path.exists(p):
            return p
    for f in font_manager.findSystemFonts():
        if any(k in os.path.basename(f).lower() for k in ("batang", "myungjo", "notoserifcjk", "malgun")):
            return f
    return None


def set_mpl_font():
    """Matplotlib 차트에 한글·한자 폰트를 적용한다."""
    fpath = get_font_path()
    rcParams["axes.unicode_minus"] = False
    if fpath:
        font_manager.fontManager.addfont(fpath)
        prop = font_manager.FontProperties(fname=fpath)
        rcParams["font.family"] = prop.get_name()
        return prop
    return None


# ==============================================================================
# 2. 세련된 동양 고서적 UI 스타일 및 상단 헤더
# ==============================================================================
def apply_oriental_style():
    """가볍고 세련된 한지·비단 표제·낙관 테마 CSS를 적용한다."""
    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Gowun+Batang:wght@400;700&family=Noto+Serif+KR:wght@400;600;700&display=swap');
        html, body, [class*="css"], .stApp {
            font-family: 'Gowun Batang', 'Noto Serif KR', serif !important;
            color: #2B221C;
        }
        .stApp {
            background: radial-gradient(circle at 15% 15%, #FAF5EB 0%, #EFE7D6 100%);
        }
        .block-container { max-width: 1140px !important; padding-top: 2rem !important; }
        .hero-banner {
            background: linear-gradient(135deg, #1E1916 0%, #30241D 60%, #1B1512 100%);
            border: 1px solid #C9A45C; border-radius: 14px; padding: 28px 36px;
            margin-bottom: 20px; display: flex; justify-content: space-between; align-items: center;
            box-shadow: 0 12px 28px rgba(30, 20, 12, 0.16);
        }
        .hero-title { color: #FAF4E8; font-size: 2.1rem; font-weight: 700; letter-spacing: 0.12em; margin: 4px 0; }
        .hero-sub { color: #C9A45C; font-size: 0.85rem; letter-spacing: 0.25em; }
        .seal-box {
            width: 58px; height: 58px; background: #A62B21; border: 2px solid #D9534F;
            color: #FFF8EE; border-radius: 8px; display: grid; place-items: center;
            font-weight: 700; line-height: 1.2; letter-spacing: 0.12em; text-align: center;
        }
        .quiz-card {
            background: #FFFDF9; border: 1px solid #D8C7AE; border-left: 4px solid #8A241C;
            border-radius: 10px; padding: 12px 16px; margin-bottom: 6px;
            display: flex; justify-content: space-between; align-items: center;
        }
        .hanja-char { font-size: 2.2rem; font-weight: 700; color: #1E1611; }
        .grade-tag {
            background: #2C221C; color: #EAD4A6; padding: 3px 10px;
            border-radius: 99px; font-size: 0.78rem;
        }
        div.stButton > button {
            border-radius: 10px !important; font-weight: 600 !important;
            border: 1px solid #C7B293 !important; background: #FFFDF8 !important;
            color: #382B22 !important; white-space: pre-line !important;
        }
        div.stButton > button[kind="primary"] {
            background: linear-gradient(135deg, #8A241C, #A33025) !important;
            color: #FFF9F0 !important; border: 1px solid #D4AF37 !important;
        }
        .cal-head {
            background: #2C221C; color: #EFE0BF; text-align: center;
            padding: 7px; border-radius: 8px; margin-bottom: 6px; font-size: 0.86rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_header():
    """상단 서책 배너와 3개 탭 네비게이션 버튼을 렌더링한다."""
    st.markdown(
        """
        <div class="hero-banner">
            <div>
                <div class="hero-sub">ORIENTAL CLASSICS ARCHIVE</div>
                <div class="hero-title">論語集覽 · 논어집람</div>
                <div style="color:#CFC2AE; font-size:0.94rem;">논어 원문 빈출 한자 수집 · 신뢰 자전 교차 검증 강학 · 책력 기록</div>
            </div>
            <div class="seal-box">溫故<br>知新</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    cols = st.columns(3)
    for i, t in enumerate(TABS):
        cols[i].button(
            t,
            key=f"nav_{i}",
            type="primary" if st.session_state.active_tab == t else "secondary",
            use_container_width=True,
            on_click=set_tab,
            args=(t,),
        )
    st.divider()


# ==============================================================================
# 3. 첫 번째 탭: 논어 원문 수집 및 빈출 한자 50선 시각화
# ==============================================================================
def decode_bytes(resp: requests.Response) -> str:
    """UTF-8 / CP949 응답을 안전하게 디코딩한다."""
    try:
        return resp.content.decode("utf-8")
    except UnicodeDecodeError:
        return resp.content.decode("cp949", errors="replace")


def fetch_xml_page(session: requests.Session, page: int, ipp: int = 3):
    """명세(query=논어, bookName=논어 우선, 폴백 key)에 따라 XML을 호출한다."""
    param_list = [
        {"query": "논어", "bookName": "논어", "page": page, "ipp": ipp},
        {"key": "논어", "bookName": "논어", "page": page, "ipp": ipp},
        {"key": "논어", "page": page, "ipp": ipp},
    ]
    last_err = ""
    for params in param_list:
        try:
            r = session.get(BASE_API_URL, params=params, timeout=10)
            r.raise_for_status()
            txt = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", decode_bytes(r).strip())
            root = ET.fromstring(txt)
            items = root.findall(".//items/item") or root.findall(".//item") or root.findall(".//row")
            if items:
                return txt, items, None
        except Exception as e:
            last_err = str(e)
    return "", [], last_err


def scrape_origin_text(session: requests.Session, url: str, fallback: str) -> str:
    """서비스 URL에서 한문 원문을 추출한다."""
    if url:
        try:
            r = session.get(url, timeout=8)
            r.raise_for_status()
            soup = BeautifulSoup(decode_bytes(r), "html.parser")
            for s in soup.select("script, style, header, footer, nav, .gnb, .lnb"):
                s.decompose()
            for sel in (".org_txt", ".ori_txt", ".txt_org", ".original", ".view_org", "dd.ori", "div.ori"):
                texts = [unicodedata.normalize("NFC", n.get_text(" ", strip=True)) for n in soup.select(sel)]
                texts = [t for t in texts if sum(0x4E00 <= ord(c) <= 0x9FFF for c in t) >= 2]
                if texts:
                    return " ".join(dict.fromkeys(texts))
            # 셀렉터 미매칭 시 한자 밀도 기반 추출
            blocks = []
            for n in soup.find_all(["p", "dd", "div", "td"]):
                if n.find(["div", "table", "ul"]):
                    continue
                t = unicodedata.normalize("NFC", n.get_text(" ", strip=True))
                ns = [c for c in t if not c.isspace()]
                if ns and sum(0x4E00 <= ord(c) <= 0x9FFF for c in ns) / len(ns) >= 0.45:
                    blocks.append(t)
            if blocks:
                return " ".join(dict.fromkeys(blocks))
        except Exception:
            pass
    return unicodedata.normalize("NFC", fallback)


def collect_top50_hanja():
    """빈출 한자 50개가 확보될 때까지 페이지를 순차 요청하고 즉시 중단한다."""
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0"})
    rows, counter = [], Counter()
    bar = st.progress(0.0, text="논어 원문 수집 중...")

    page = 1
    while len(counter) < 50 and page <= 35:
        xml_txt, items, err = fetch_xml_page(session, page=page, ipp=3)
        if page == 1 and xml_txt:
            lines = [ln for ln in re.sub(r">\s*<", ">\n<", xml_txt).splitlines() if ln.strip()]
            st.session_state.xml_preview = "\n".join(lines[:50])
        if not items:
            if err:
                st.error(f"API 요청 오류: {err}")
            break

        for idx, item in enumerate(items, 1):
            tags = {c.tag.split("}")[-1].lower(): html.unescape((c.text or "").strip()) for c in item if (c.text or "").strip()}
            doc_id = tags.get("id") or tags.get("docid") or tags.get("dataid") or f"SABU-{page}-{idx}"
            title = BeautifulSoup(tags.get("title") or tags.get("bookname") or "논어", "html.parser").get_text(strip=True)
            raw_url = tags.get("url") or tags.get("serviceurl") or tags.get("link") or ""
            if not raw_url:
                raw_url = next((v for v in tags.values() if v.startswith(("http", "/front/"))), "")
            full_url = urljoin(BASE_SITE_URL, raw_url) if raw_url else ""
            fb = BeautifulSoup(tags.get("org") or tags.get("content") or tags.get("description") or "", "html.parser").get_text(" ", strip=True)

            origin = scrape_origin_text(session, full_url, fb)
            cleaned = TOC_PATTERN.sub(" ", origin)
            valid_chars = [
                c for c in cleaned
                if ((0x4E00 <= ord(c) <= 0x9FFF) or (0x3400 <= ord(c) <= 0x4DBF)) and c not in EXCLUDED_HANJA
            ]
            counter.update(valid_chars)
            rows.append({"문헌ID": doc_id, "자료명": title, "원문": origin or "(원문 없음)", "페이지": page, "서비스URL": full_url})
            bar.progress(min(len(counter) / 50.0, 1.0), text=f"{page}페이지 수집 중 ({min(len(counter), 50)}/50자 확보)")

            if len(counter) >= 50:
                break
        page += 1

    bar.empty()
    st.session_state.df = pd.DataFrame(rows, columns=DF_COLS)
    st.session_state.top50 = counter.most_common(50)


def render_tab1():
    """첫 번째 탭 화면을 렌더링한다."""
    c_info, c_btn = st.columns([3.2, 1.0])
    c_info.markdown(f"**연동 API:** `{BASE_API_URL}` (인증키 불필요 · 불용 한자 제외 후 50자 확보 즉시 중단)")
    if c_btn.button("원문 및 빈출 한자 수집", type="primary", use_container_width=True):
        collect_top50_hanja()

    with st.expander("원본 XML 처음 50줄 확인"):
        st.code(st.session_state.xml_preview or "수집 버튼을 누르면 XML 상위 50줄이 표시됩니다.", language="xml")

    df = st.session_state.df
    if df.empty:
        st.info("상단의 [원문 및 빈출 한자 수집] 버튼을 눌러 데이터를 수집해 주십시오.")
        return

    m1, m2, m3 = st.columns([1, 1, 2.2])
    m1.metric("총 데이터 건수", f"{len(df)}건")
    m2.metric("확보된 빈출 한자", f"{len(st.session_state.top50)}자")
    m3.markdown(f"**컬럼 목록:** `{list(df.columns)}`")

    # 필터링 버튼 없이 selectbox 변경만으로 즉시 업데이트
    pages = ["전체"] + [str(p) for p in sorted(df["페이지"].unique())]
    sel = st.selectbox("페이지별 조회 (선택 시 자동 갱신)", pages)
    view_df = df if sel == "전체" else df[df["페이지"] == int(sel)]
    st.dataframe(view_df, use_container_width=True, hide_index=True)

    if st.session_state.top50:
        prop = set_mpl_font()
        col_bar, col_wc = st.columns([1.05, 1.0])

        with col_bar:
            st.subheader("빈출 한자 50선 출현 빈도")
            chars = [c for c, _ in st.session_state.top50][::-1]
            freqs = [f for _, f in st.session_state.top50][::-1]
            fig, ax = plt.subplots(figsize=(8, 11))
            fig.patch.set_facecolor("#FAF5EB")
            ax.set_facecolor("#FFFDF9")
            ax.barh(chars, freqs, color="#8A241C", height=0.68)
            if prop:
                ax.set_yticklabels(chars, fontproperties=prop, fontsize=11)
                ax.set_xlabel("출현 빈도", fontproperties=prop)
                ax.set_ylabel("한자명", fontproperties=prop)
            plt.tight_layout()
            st.pyplot(fig)
            plt.close(fig)

        with col_wc:
            st.subheader("빈출 한자 워드클라우드")
            wc = WordCloud(
                font_path=get_font_path(), width=760, height=680,
                background_color="#FFFDF9", colormap="copper",
            ).generate_from_frequencies(dict(st.session_state.top50))
            fig2, ax2 = plt.subplots(figsize=(7.6, 6.8))
            fig2.patch.set_facecolor("#FAF5EB")
            ax2.imshow(wc, interpolation="bilinear")
            ax2.axis("off")
            st.pyplot(fig2)
            plt.close(fig2)


# ==============================================================================
# 4. 두 번째 탭: 신뢰 자전 훈·음 교차 검증 및 분리 입력 시험
# ==============================================================================
def parse_head_pair(text: str):
    """'배울 학' 형태의 엄격한 표제 훈음만 추출하고, '~하다/~다' 서술형 본문 뜻풀이는 차단한다."""
    clean = re.sub(r"\([^)]*\)|\[[^\]]*\]|^\d+[.)]\s*", "", text).strip()
    m = re.match(r"^([가-힣]{1,5}(?:\s[가-힣]{1,4})?)\s+([가-힣])$", clean)
    if not m:
        return None
    hun, eum = m.group(1).strip(), m.group(2).strip()
    if len(hun) >= 2 and hun.endswith(("하다", "되다", "시키다", "여기다", "다")):
        return None
    return hun, eum


def normalize_hun_stem(hun: str) -> set:
    """품사 어미(배울/배우다/배움, 말할/말하다 등)를 제거해 공통 어간 집합으로 변환한다."""
    w = hun.replace(" ", "").strip()
    if not w:
        return set()
    cands = {w}
    for suf in ("하다", "되다", "할", "한", "함", "다", "음", "기", "을", "은", "는"):
        if len(w) > len(suf) and w.endswith(suf):
            cands.add(w[: -len(suf)])
    # 마지막 글자 받침 ㄹ/ㄴ/ㅁ(종성 4, 8, 16) 제거 (예: 배울/배움 -> 배우, 어질/어진 -> 어지/어질)
    for c in list(cands):
        code = ord(c[-1]) - 0xAC00
        if 0 <= code <= 11171 and (code % 28) in (4, 8, 16):
            base = code - (code % 28)
            cands.add(c[:-1] + chr(0xAC00 + base))
            cands.add(c[:-1] + chr(0xAC00 + base + 8))
    return cands


def normalize_eum(eum: str) -> set:
    """두음법칙 양방향 허용 음절 집합을 반환한다."""
    s = {eum}
    for k, v in DUEUM_MAP.items():
        if eum in (k, v):
            s.update((k, v))
    return s


def fetch_verified_hanja(char: str) -> dict:
    """네이버 한자사전과 다음 한자사전 두 신뢰 자전에서 훈과 음을 각각 교차 검증해 가져온다."""
    if char in st.session_state.dict_cache:
        return st.session_state.dict_cache[char]

    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0"})
    naver_pairs, daum_pairs, grades = [], [], []

    # 1) 네이버 한자사전 표제 대표 훈음 조회
    try:
        r = session.get(
            "https://hanja.dict.naver.com/api3/ccko/search",
            params={"query": char, "m": "pc", "range": "letter"},
            headers={"Referer": "https://hanja.dict.naver.com/"},
            timeout=5,
        )
        items = r.json().get("searchResultMap", {}).get("searchResultListMap", {}).get("LETTER", {}).get("items", [])
        for it in items:
            entry = unicodedata.normalize("NFC", BeautifulSoup(it.get("expEntry", ""), "html.parser").get_text(strip=True))
            if entry == char:
                raw_pron = BeautifulSoup(str(it.get("expKoreanPron", "")), "html.parser").get_text(" ", strip=True)
                for p in re.split(r"[,;/·|]", raw_pron):
                    pair = parse_head_pair(p.strip())
                    if pair and pair not in naver_pairs:
                        naver_pairs.append(pair)
                if not naver_pairs:
                    for mc in it.get("meansCollector", []):
                        for m in mc.get("means", [])[:1]:
                            pair = parse_head_pair(BeautifulSoup(m.get("value", ""), "html.parser").get_text(" ", strip=True))
                            if pair:
                                naver_pairs.append(pair)
                gm = re.search(r"(준?특급|준?[1-8]급)", str(it))
                if gm:
                    grades.append(gm.group(1))
                break
    except Exception:
        pass

    # 2) 다음 한자사전 상단 표제 대표 훈음 조회
    try:
        r2 = session.get("https://dic.daum.net/search.do", params={"q": char, "dic": "hanja"}, timeout=5)
        soup = BeautifulSoup(r2.text, "html.parser")
        for card in soup.select("div.cleanword_type, div.card_word, div.search_box"):
            tnode = card.select_one("span.txt_cleanword, strong.tit_word, a.txt_cleansch, span.txt_emph1")
            if not tnode or char not in unicodedata.normalize("NFC", tnode.get_text(strip=True)):
                continue
            for node in card.select("span.txt_search, strong.txt_search"):
                for p in re.split(r"[,;/·]", node.get_text(" ", strip=True)):
                    pair = parse_head_pair(p.strip())
                    if pair and pair not in daum_pairs:
                        daum_pairs.append(pair)
            gm = re.search(r"(준?특급|준?[1-8]급)", card.get_text(" ", strip=True))
            if gm:
                grades.append(gm.group(1))
            if daum_pairs:
                break
    except Exception:
        pass

    # 3) 훈과 음 분리 교차 검증
    all_pairs = list(dict.fromkeys(naver_pairs + daum_pairs))
    if not all_pairs:
        info = {"hanja": char, "hun": "미상", "eum": "미상", "huneum": "미상", "grade": "급수외", "pairs": [], "verified": "확인불가"}
        st.session_state.dict_cache[char] = info
        return info

    n_eums = {e for _, raw_e in naver_pairs for e in normalize_eum(raw_e)}
    d_eums = {e for _, raw_e in daum_pairs for e in normalize_eum(raw_e)}
    common_eums = n_eums & d_eums

    n_huns = {s for raw_h, _ in naver_pairs for s in normalize_hun_stem(raw_h)}
    d_huns = {s for raw_h, _ in daum_pairs for s in normalize_hun_stem(raw_h)}
    common_huns = n_huns & d_huns

    # 교차 검증에 부합하는 1순위 대표 표제 훈음 선택
    chosen = all_pairs[0]
    for h, e in all_pairs:
        e_match = bool(normalize_eum(e) & common_eums) if common_eums else True
        h_match = bool(normalize_hun_stem(h) & common_huns) if common_huns else True
        if e_match and h_match:
            chosen = (h, e)
            break

    status = "훈·음 교차검증 완료" if (common_eums and common_huns) else ("음 교차검증 완료" if common_eums else "단일 자전 확인")
    grade = Counter(grades).most_common(1)[0][0] if grades else "급수외"

    info = {
        "hanja": char,
        "hun": chosen[0],
        "eum": chosen[1],
        "huneum": f"{chosen[0]} {chosen[1]}",
        "grade": grade,
        "pairs": all_pairs,
        "verified": status,
    }
    st.session_state.dict_cache[char] = info
    return info


def check_answer(u_hun: str, u_eum: str, q: dict) -> bool:
    """분리 입력된 훈과 음이 뜻이 통하는 범위(품사 무관·유의어 포함) 내에서 맞는지 판정한다."""
    uh = re.sub(r"[^가-힣\s]", "", u_hun).strip()
    ue = re.sub(r"[^가-힣]", "", u_eum).strip()
    if not uh or not ue:
        return False

    u_stems = normalize_hun_stem(uh)
    for grp in SYNONYM_GROUPS:
        if u_stems & grp:
            u_stems |= grp

    for vh, ve in (q.get("pairs") or [(q["hun"], q["eum"])]):
        if ue in normalize_eum(ve):
            v_stems = normalize_hun_stem(vh)
            for grp in SYNONYM_GROUPS:
                if v_stems & grp:
                    v_stems |= grp
            if u_stems & v_stems:
                return True
    return False


def start_new_quiz(questions=None, note="빈출 50자 중 무작위 10문항"):
    """새 무작위 시험 또는 과거 로그 복습 시험을 시작한다."""
    if questions is None:
        pool = [c for c, _ in st.session_state.top50]
        sampled = random.sample(pool, min(10, len(pool)))
        with st.spinner("신뢰 자전(네이버·다음)에서 훈과 음을 교차 검증하여 문제를 출제 중입니다..."):
            questions = [fetch_verified_hanja(c) for c in sampled]

    st.session_state.exam_questions = questions
    st.session_state.exam_results = []
    st.session_state.exam_submitted = False
    st.session_state.show_wrong = False
    st.session_state.round_id += 1
    st.session_state.exam_note = note


def render_tab2():
    """두 번째 탭(한자 암기 도우미^^) 화면을 렌더링한다."""
    st.markdown("공인 자전(네이버·다음)에서 **훈과 음을 분리 교차 검증**합니다. 뜻이 통하는 품사 변형(`배울`/`배우다`/`배움`)과 유의 훈(`가로`/`말할`)을 모두 정답 인정합니다.")

    if not st.session_state.top50 and not st.session_state.exam_questions:
        st.warning("먼저 첫 번째 탭에서 빈출 한자 50개를 수집해 주십시오.")
        return

    if st.session_state.top50 and st.button("문제 풀기", type="primary"):
        start_new_quiz()

    qs = st.session_state.exam_questions
    if not qs:
        return

    st.subheader(f"훈음 시험 ({st.session_state.exam_note})")
    rid = st.session_state.round_id
    inputs = []
    cols = st.columns(2)

    for i, q in enumerate(qs):
        with cols[i % 2]:
            st.markdown(
                f'<div class="quiz-card"><div><small style="color:#7A6248;">문항 {i+1} · {q.get("verified","")}</small>'
                f'<div class="hanja-char">{q["hanja"]}</div></div><span class="grade-tag">{q["grade"]}</span></div>',
                unsafe_allow_html=True,
            )
            hc, ec = st.columns([1.8, 1.0])
            uh = hc.text_input("훈(뜻)", key=f"h_{rid}_{i}", placeholder="예: 배울", disabled=st.session_state.exam_submitted)
            ue = ec.text_input("음(소리)", key=f"e_{rid}_{i}", placeholder="예: 학", max_chars=2, disabled=st.session_state.exam_submitted)
            inputs.append((uh, ue))

    if not st.session_state.exam_submitted:
        if st.button("시험 종료", type="primary", use_container_width=True):
            res, score = [], 0
            for q, (uh, ue) in zip(qs, inputs):
                ok = check_answer(uh, ue, q)
                score += int(ok)
                res.append({
                    "한자": q["hanja"], "급수": q["grade"], "훈음": q["huneum"],
                    "입력 훈": uh.strip() or "-", "입력 음": ue.strip() or "-",
                    "결과": "정답" if ok else "오답", "ok": ok,
                })
            now = datetime.now()
            st.session_state.exam_results = res
            st.session_state.exam_submitted = True
            st.session_state.exam_logs.append({
                "timestamp": now.strftime("%Y-%m-%d %H:%M:%S"),
                "date": now.strftime("%Y-%m-%d"),
                "score": score,
                "questions": qs,
            })
            st.rerun()
    else:
        results = st.session_state.exam_results
        score = sum(1 for r in results if r["ok"])
        st.success(f"채점 점수: {score} / {len(qs)} 점")
        st.dataframe(pd.DataFrame(results).drop(columns=["ok"]), use_container_width=True, hide_index=True)

        if st.session_state.top50 and st.button("다시하기", type="primary", use_container_width=True):
            start_new_quiz()
            st.rerun()

        if st.button("틀린 거 확인", use_container_width=True):
            st.session_state.show_wrong = not st.session_state.show_wrong

        if st.session_state.show_wrong:
            wrong_df = pd.DataFrame([{"한자": r["한자"], "급수": r["급수"], "훈음": r["훈음"]} for r in results if not r["ok"]])
            if wrong_df.empty:
                st.info("틀린 한자가 없습니다.")
            else:
                wc1, wc2 = st.columns([1, 1.1])
                wc1.dataframe(wrong_df, use_container_width=True, hide_index=True)
                with wc2:
                    prop = set_mpl_font()
                    cnts = wrong_df["급수"].value_counts()
                    fig, ax = plt.subplots(figsize=(5.5, 3.5))
                    fig.patch.set_facecolor("#FAF5EB")
                    ax.bar(cnts.index, cnts.values, color="#8A241C", width=0.45)
                    if prop:
                        ax.set_xticklabels(cnts.index, fontproperties=prop)
                        ax.set_title("급수별 틀린 개수", fontproperties=prop)
                    ax.yaxis.get_major_locator().set_params(integer=True)
                    plt.tight_layout()
                    st.pyplot(fig)
                    plt.close(fig)


# ==============================================================================
# 5. 세 번째 탭: 시험 기록 캘린더 (더블클릭 복습 전환 & 개인 일정 저장)
# ==============================================================================
def click_exam_day(d_str: str, log_item: dict):
    """'시험 친 날'을 두 번 누르면 탭 2로 강제 전환해 저장된 기출 문제로 재시험을 친다."""
    prev_d, cnt = st.session_state.exam_click
    cnt = cnt + 1 if prev_d == d_str else 1
    if cnt >= 2:
        st.session_state.exam_click = (None, 0)
        start_new_quiz(questions=log_item["questions"], note=f"{log_item['timestamp']} 기출 복습")
        st.session_state.active_tab = TAB_2
    else:
        st.session_state.exam_click = (d_str, cnt)


def click_normal_day(d_str: str):
    """일반 날짜를 두 번 누르면 개인 일정 입력 패널을 연다."""
    prev_d, cnt = st.session_state.norm_click
    cnt = cnt + 1 if prev_d == d_str else 1
    if cnt >= 2:
        st.session_state.norm_click = (None, 0)
        st.session_state.edit_date = d_str
    else:
        st.session_state.norm_click = (d_str, cnt)


def render_tab3():
    """현재 연·월 기준 달력과 시험일 표시·개인 일정 관리를 렌더링한다."""
    now = datetime.now()
    yr, mo = now.year, now.month
    st.subheader(f"{yr}년 {mo}월 시험 기록 및 일정 캘린더")

    logs = st.session_state.exam_logs
    log_map = {lg["date"]: lg for lg in logs}
    sched_map = st.session_state.schedules

    if logs:
        st.caption(f"마지막 시험 로그: {logs[-1]['timestamp']} ({logs[-1]['score']}점) | '시험 친 날' 2회 클릭: 복습 시험 이동 / 일반 날짜 2회 클릭: 개인 일정 저장")
    else:
        st.caption("시험 종료 후 '시험 친 날'이 표시됩니다. 일반 날짜를 두 번 클릭하면 개인 일정을 저장할 수 있습니다.")

    if st.session_state.exam_click[1] == 1:
        st.warning(f"[{st.session_state.exam_click[0]} 시험 친 날] 한 번 더 누르면 두 번째 탭으로 이동해 재시험을 시작합니다.")
    if st.session_state.norm_click[1] == 1:
        st.info(f"[{st.session_state.norm_click[0]}] 한 번 더 누르면 개인 일정 입력창이 열립니다.")

    h_cols = st.columns(7)
    for i, w in enumerate(["일", "월", "화", "수", "목", "금", "토"]):
        h_cols[i].markdown(f'<div class="cal-head">{w}</div>', unsafe_allow_html=True)

    for week in calendar.Calendar(firstweekday=6).monthdayscalendar(yr, mo):
        cols = st.columns(7)
        for i, day in enumerate(week):
            if day == 0:
                cols[i].write("")
                continue
            d_str = f"{yr:04d}-{mo:02d}-{day:02d}"
            if d_str in log_map:
                cols[i].button(
                    f"{day}일\n시험 친 날", key=f"ex_{d_str}", type="primary",
                    use_container_width=True, on_click=click_exam_day, args=(d_str, log_map[d_str]),
                )
            else:
                memos = sched_map.get(d_str, [])
                tag = f"\n[{memos[0][:6]}]" if memos else ""
                cols[i].button(
                    f"{day}일{tag}", key=f"nm_{d_str}",
                    use_container_width=True, on_click=click_normal_day, args=(d_str,),
                )

    # 더블클릭으로 선택된 일반 날짜의 개인 일정 저장 영역
    ed = st.session_state.edit_date
    if ed:
        st.divider()
        st.markdown(f"#### `{ed}` 개인 일정 관리")
        for idx, item in enumerate(sched_map.get(ed, [])):
            c1, c2 = st.columns([5, 1])
            c1.write(f"- {item}")
            if c2.button("삭제", key=f"del_{ed}_{idx}"):
                sched_map[ed].pop(idx)
                st.rerun()

        ic1, ic2, ic3 = st.columns([4, 1, 1])
        memo = ic1.text_input("일정 입력", key=f"in_{ed}", placeholder="저장할 일정을 입력하세요", label_visibility="collapsed")
        if ic2.button("저장", type="primary", use_container_width=True) and memo.strip():
            sched_map.setdefault(ed, []).append(memo.strip())
            st.rerun()
        if ic3.button("닫기", use_container_width=True):
            st.session_state.edit_date = None
            st.rerun()


# ==============================================================================
# 6. 메인 엔트리포인트
# ==============================================================================
def main():
    init_state()
    apply_oriental_style()
    render_header()

    if st.session_state.active_tab == TAB_1:
        render_tab1()
    elif st.session_state.active_tab == TAB_2:
        render_tab2()
    else:
        render_tab3()


if __name__ == "__main__":
    main()