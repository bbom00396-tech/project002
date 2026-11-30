import calendar
from concurrent.futures import ThreadPoolExecutor
import copy
from datetime import datetime
import os
import random
import re
from collections import Counter
from urllib.parse import urljoin
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
import matplotlib.pyplot as plt
from matplotlib import font_manager
import pandas as pd
import requests
import streamlit as st
import urllib3
from wordcloud import WordCloud

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

API_URL = "http://db.cyberseodang.or.kr/front/openapi/sabu.do"
TABS = ["논어 내 빈출 단어 수집 프로그램", "한자 암기 도우미^^", "시험 기록 캘린더"]
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

# 숫자 한자 및 차례·목차·서지 형식용 불용 한자 제외 목록
STOP_HANJA = set(
    "一二三四五六七八九十百千萬億兆零〇壹貳參肆伍陸柒捌玖拾廿卅卌"
    "第篇章節卷部冊册編目錄序跋註注集解譯疏傳本上下中前後首末條項號頁論語"
)


def init_state():
    """Streamlit 세션 상태 초기화"""
    defaults = {
        "df": pd.DataFrame(),
        "raw_xml": "",
        "top50": {},
        "active_tab": TABS[0],
        "quiz_started": False,
        "quiz_finished": False,
        "questions": [],
        "score": 0,
        "wrongs": [],
        "show_wrong": False,
        "logs": [],
        "clicks": 0,
        "run_id": 0,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


def set_korean_font():
    """운영체제 내 한글 및 한자 지원 폰트 탐색 후 matplotlib 적용"""
    paths = [
        "C:/Windows/Fonts/malgun.ttf",
        "C:/Windows/Fonts/batang.ttc",
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        "/System/Library/Fonts/Supplemental/AppleMyungjo.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    ]
    for p in paths:
        if os.path.exists(p):
            plt.rcParams["font.family"] = font_manager.FontProperties(fname=p).get_name()
            plt.rcParams["axes.unicode_minus"] = False
            return p
    return None


def fetch_sabu_xml(api_key, page=1, ipp=20, use_bookname=True):
    """사이버서당 API를 호출하여 XML 문자열 반환 (논어 서명 검색 우선)"""
    params = {"query": "논어", "page": page, "ipp": ipp}
    if use_bookname:
        params["bookName"] = "논어"
    if api_key.strip():
        params["key"] = api_key.strip()

    try:
        res = requests.get(API_URL, params=params, headers=HEADERS, timeout=10)
        res.raise_for_status()
        xml_text = res.content.decode("utf-8", errors="replace").strip()
        ET.fromstring(xml_text)
        return xml_text
    except requests.RequestException as e:
        raise ConnectionError(f"네트워크/API 요청 오류: {e}") from e
    except ET.ParseError as e:
        raise ValueError("유효하지 않은 XML 응답입니다. 인증키 또는 URL을 확인하세요.") from e


def normalize_url(raw_url):
    """상대경로 또는 엔티티가 포함된 서비스 URL을 완전한 HTTP URL로 정규화"""
    u = (raw_url or "").strip().replace("&amp;", "&")
    if not u:
        return ""
    if u.startswith("/"):
        return urljoin(API_URL, u)
    if not u.startswith("http"):
        return "http://" + u.lstrip("/")
    return u


def fetch_original_text(detail_url):
    """문헌 서비스 URL에서 메뉴·목차·한글 번역문을 제거하고 순수 한문 원문만 추출"""
    url = normalize_url(detail_url)
    if not url:
        return ""

    try:
        res = requests.get(url, headers=HEADERS, timeout=7)
    except requests.exceptions.SSLError:
        res = requests.get(url, headers=HEADERS, timeout=7, verify=False)
    except requests.RequestException:
        return ""

    try:
        html = res.content.decode("utf-8")
    except UnicodeDecodeError:
        html = res.content.decode("cp949", errors="ignore")

    soup = BeautifulSoup(html, "html.parser")
    iframes = soup.find_all("iframe", src=True)

    # 문서 헤더, 스크립트, 네비게이션 태그 제거
    for tag in soup(["head", "script", "style", "noscript", "nav", "header", "footer", "aside", "form", "select", "button"]):
        tag.decompose()

    # 1순위: 원문 전용 영역(org, ori, original, wonmun 클래스/ID) 탐색
    org_pat = re.compile(r"(^|[_-])(org|ori|original|wonmun)([_-]|$)", re.I)
    org_texts = [
        el.get_text(" ", strip=True)
        for el in soup.find_all(True)
        if getattr(el, "attrs", None) and org_pat.search(f"{el.get('id', '')} {' '.join(el.get('class', []))}")
    ]
    joined_org = " ".join(t for t in org_texts if re.search(r"[\u4e00-\u9fff]", t))
    if joined_org:
        return joined_org

    # 2순위: 메뉴·목차·장절 이동 하이퍼링크 제거 후 한자 비중이 높은 원문 줄만 추출
    nav_pat = re.compile(r"(^|[_-])(gnb|lnb|snb|menu|tree|navi|location|paging)([_-]|$)", re.I)
    for el in list(soup.find_all(True)):
        if getattr(el, "decomposed", False) or not getattr(el, "attrs", None):
            continue
        if nav_pat.search(f"{el.get('id', '')} {' '.join(el.get('class', []))}"):
            el.decompose()

    for a_tag in list(soup.find_all("a")):
        href = a_tag.get("href", "")
        if any(k in href for k in [".do", "List", "View", "Main", "page=", "javascript:"]):
            a_tag.decompose()

    lines = []
    for line in soup.get_text("\n").splitlines():
        line = line.strip()
        hanja_cnt = len(re.findall(r"[\u4e00-\u9fff]", line))
        hangul_cnt = len(re.findall(r"[가-힣]", line))
        if hanja_cnt >= 2 and hanja_cnt >= hangul_cnt:
            lines.append(line)

    if lines:
        return " ".join(lines)

    # 3순위: 본문이 내부 iframe에 위치한 페이지 처리
    for ifr in iframes[:1]:
        sub_url = urljoin(url, ifr["src"])
        if sub_url != url:
            return fetch_original_text(sub_url)

    return ""


def filter_valid_hanja(text):
    """목차 구절 및 숫자·서지 형식 한자를 제외하고 실질 본문 한자만 추출"""
    cleaned = re.sub(r"第[一二三四五六七八九十百千0-9]+[篇章節卷部號]?", " ", text or "")
    return [ch for ch in re.findall(r"[\u4e00-\u9fff]", cleaned) if ch not in STOP_HANJA]


def parse_xml_and_originals(xml_text):
    """XML 요소를 파싱하고 각 항목의 서비스 URL에서 한문 원문을 병렬 수집하여 데이터프레임 생성"""
    root = ET.fromstring(xml_text)
    items = root.findall(".//items/item") or root.findall(".//row")
    if not items:
        return pd.DataFrame(), 1

    page_cnt_el = root.find(".//info/pageCnt")
    page_cnt = int(page_cnt_el.text) if (page_cnt_el is not None and (page_cnt_el.text or "").isdigit()) else 1

    raw_rows = [{c.tag.strip(): (c.text or "").strip() for c in it} for it in items]
    urls = [r.get("url", "") for r in raw_rows]

    # XML에 원문 태그가 없으면 서비스 URL에서 병렬로 원문 텍스트 수집
    with ThreadPoolExecutor(max_workers=8) as pool:
        fetched_texts = list(pool.map(fetch_original_text, urls))

    records = []
    for r, fetched in zip(raw_rows, fetched_texts):
        orig = r.get("original") or fetched
        records.append({
            "문헌ID": r.get("id", ""),
            "자료명": r.get("title", ""),
            "원문": orig,
            "페이지": r.get("page", ""),
            "서비스URL": normalize_url(r.get("url", "")),
        })

    return pd.DataFrame(records), page_cnt


def collect_top50_data(api_key):
    """논어 원문에서 빈출 한자 50개가 확보될 때까지 페이지를 요청하고 즉시 중단"""
    counter = Counter()
    dfs = []
    page = 1
    use_bookname = True

    while True:
        xml_text = fetch_sabu_xml(api_key, page=page, ipp=20, use_bookname=use_bookname)
        if page == 1:
            st.session_state.raw_xml = xml_text

        page_df, total_pages = parse_xml_and_originals(xml_text)
        # bookName 조건 결과가 비어 있을 경우 일반 query 검색으로 자동 전환
        if page_df.empty and page == 1 and use_bookname:
            use_bookname = False
            continue
        if page_df.empty:
            break

        dfs.append(page_df)
        for _, row in page_df.iterrows():
            src_text = row["원문"] if row["원문"] else row["자료명"]
            counter.update(filter_valid_hanja(src_text))
            if len(counter) >= 50:
                break

        if len(counter) >= 50 or page >= total_pages or page >= 25:
            break
        page += 1

    if not dfs:
        raise ValueError("조회된 논어 데이터가 없습니다.")

    merged = pd.concat(dfs, ignore_index=True).drop_duplicates(subset=["문헌ID", "자료명"])
    merged.columns = [str(c).strip() for c in merged.columns]
    st.session_state.df = merged
    st.session_state.top50 = dict(counter.most_common(50))


@st.cache_data(show_spinner=False)
def fetch_hanja_grade_huneum(char):
    """사전 웹페이지 및 위키낱말사전 API를 통해 한자의 대표 훈음과 급수만 조회"""
    huneum, grade, candidates = "미상", "급수외", []
    grade_pat = re.compile(r"(준?특급(?:II|2)?|준?[1-8]급(?:II|2)?)")

    # 1차: 다음 한자사전 정적 HTML 파싱
    try:
        res = requests.get("https://dic.daum.net/search.do", params={"q": char, "dic": "hanja"}, headers=HEADERS, timeout=5)
        soup = BeautifulSoup(res.text, "html.parser")
        for box in soup.select("div.cleanword_type, div.search_cleanword, div.card_word"):
            head = box.select_one("span.txt_emph1, a.txt_cleansch")
            if head and head.get_text(strip=True) == char:
                means = [re.sub(r"^\d+\.\s*", "", s.get_text(" ", strip=True)) for s in box.select("span.txt_search")]
                means = [m.strip() for m in means if m.strip()]
                if means:
                    huneum = means[0].split(",")[0].strip()
                    candidates = [c.strip() for m in means for c in m.split(",") if c.strip()]
                m_g = grade_pat.search(box.get_text(" "))
                if m_g:
                    grade = m_g.group(1)
                break
    except requests.RequestException:
        pass

    # 2차 폴백: 한국어 위키낱말사전 Open API
    if huneum == "미상":
        try:
            w_res = requests.get(
                "https://ko.wiktionary.org/w/api.php",
                params={"action": "parse", "page": char, "prop": "wikitext", "format": "json"},
                headers=HEADERS,
                timeout=5,
            )
            w_txt = w_res.json().get("parse", {}).get("wikitext", {}).get("*", "")
            m_h = re.search(r"훈음['\"]*\s*[:=]\s*\[\[([^\]]+)\]\]|훈\s*=\s*([^|}\n]+).*?음\s*=\s*([^|}\n]+)", w_txt)
            if m_h:
                huneum = m_h.group(1).strip() if m_h.group(1) else f"{m_h.group(2).strip()} {m_h.group(3).strip()}"
                candidates = [huneum]
            m_g = grade_pat.search(w_txt)
            if m_g and grade == "급수외":
                grade = m_g.group(1)
        except Exception:
            pass

    return {"한자": char, "훈음": huneum, "급수": grade, "정답목록": candidates or [huneum]}


def start_quiz():
    """첫 번째 탭에서 확보한 50개 한자 중 무작위 10개를 추출해 시험 시작"""
    pool = list(st.session_state.top50.keys())
    if not pool and not st.session_state.df.empty:
        all_chars = filter_valid_hanja(" ".join(st.session_state.df["원문"].astype(str)))
        pool = [k for k, _ in Counter(all_chars).most_common(50)]

    if not pool:
        st.warning("먼저 첫 번째 탭에서 논어 데이터를 수집해주세요.")
        return

    picked = random.sample(pool, min(10, len(pool)))
    with st.spinner("출제 한자 10개의 훈음과 급수를 불러오는 중입니다..."):
        with ThreadPoolExecutor(max_workers=10) as ex:
            st.session_state.questions = list(ex.map(fetch_hanja_grade_huneum, picked))

    st.session_state.quiz_started = True
    st.session_state.quiz_finished = False
    st.session_state.show_wrong = False
    st.session_state.run_id += 1


def finish_quiz():
    """사용자 답안을 채점하고 시험 결과를 내부 로그에 저장"""
    score, wrongs = 0, []
    rid = st.session_state.run_id

    for i, q in enumerate(st.session_state.questions):
        ans = st.session_state.get(f"q_{rid}_{i}", "").strip()
        valid_set = {v.replace(" ", "") for v in q.get("정답목록", [q["훈음"]]) if v != "미상"}
        if ans and ans.replace(" ", "") in valid_set:
            score += 1
        else:
            wrongs.append({
                "한자": q["한자"],
                "급수": q["급수"],
                "훈음": q["훈음"],
                "내답안": ans or "(미입력)",
            })

    st.session_state.score = score
    st.session_state.wrongs = wrongs
    st.session_state.quiz_finished = True
    st.session_state.logs.append({
        "time": datetime.now(),
        "questions": copy.deepcopy(st.session_state.questions),
    })


def on_exam_day_click():
    """캘린더의 '시험 친 날' 2회 클릭 시 과거 로그 문제로 두 번째 탭 강제 전환"""
    st.session_state.clicks += 1
    if st.session_state.clicks >= 2 and st.session_state.logs:
        st.session_state.clicks = 0
        st.session_state.questions = copy.deepcopy(st.session_state.logs[-1]["questions"])
        st.session_state.quiz_started = True
        st.session_state.quiz_finished = False
        st.session_state.show_wrong = False
        st.session_state.run_id += 1
        st.session_state.active_tab = TABS[1]


def render_tab1(font_path):
    """첫 번째 탭: 인증키 입력, 논어 원문 수집, XML 확인, 표 출력 및 빈출 한자 시각화"""
    st.subheader("논어 내 빈출 단어 수집 프로그램")
    st.caption(f"기본 설정 URL: {API_URL}")
    api_key = st.text_input("OPEN API 인증키 입력", type="password")

    if st.button("OPEN API 데이터 수집 및 분석"):
        try:
            with st.spinner("논어 원문에서 빈출 한자 50개 확보 시까지 데이터를 수집 중입니다..."):
                collect_top50_data(api_key)
            st.success(f"수집 완료: 빈출 한자 {len(st.session_state.top50)}개 확보")
        except (ConnectionError, ValueError) as e:
            st.error(str(e))

    if st.session_state.raw_xml:
        with st.expander("원본 XML 구조 확인 (처음 50줄)"):
            st.code("\n".join(st.session_state.raw_xml.splitlines()[:50]), language="xml")

    if not st.session_state.df.empty:
        df = st.session_state.df
        st.write(f"총 데이터 건수: **{len(df)}건** | 컬럼 목록: **{', '.join(df.columns)}**")
        pages = ["전체"] + sorted(df["페이지"].unique().tolist())
        sel_page = st.selectbox("페이지별 자동 조회", pages)
        view_df = df if sel_page == "전체" else df[df["페이지"] == sel_page]
        st.dataframe(view_df, use_container_width=True)

    if st.session_state.top50:
        items = sorted(st.session_state.top50.items(), key=lambda x: x[1])
        fig1, ax1 = plt.subplots(figsize=(9, 10))
        ax1.barh([k for k, _ in items], [v for _, v in items], color="#3b6998")
        ax1.set_xlabel("출현 빈도")
        ax1.set_ylabel("한자명")
        ax1.set_title("논어 빈출 한자 상위 50개")
        plt.tight_layout()
        st.pyplot(fig1)
        plt.close(fig1)

        wc = WordCloud(font_path=font_path, width=800, height=400, background_color="white")
        wc.generate_from_frequencies(st.session_state.top50)
        fig2, ax2 = plt.subplots(figsize=(9, 4.5))
        ax2.imshow(wc, interpolation="bilinear")
        ax2.axis("off")
        plt.tight_layout()
        st.pyplot(fig2)
        plt.close(fig2)


def render_tab2():
    """두 번째 탭: 10문제 훈음 시험, 채점, 오답(급수·훈음) 확인 및 급수별 막대그래프"""
    st.subheader("한자 암기 도우미^^")

    if st.button("문제 풀기"):
        start_quiz()

    if st.session_state.quiz_started and st.session_state.questions:
        st.divider()
        rid = st.session_state.run_id
        for i, q in enumerate(st.session_state.questions):
            st.text_input(
                f"{i + 1}. [{q['한자']}] 의 훈음 입력 (예: 배울 학)",
                key=f"q_{rid}_{i}",
                disabled=st.session_state.quiz_finished,
            )

        if not st.session_state.quiz_finished and st.button("시험 종료"):
            finish_quiz()
            st.rerun()

        if st.session_state.quiz_finished:
            total_q = len(st.session_state.questions)
            st.write(f"**채점 결과: {total_q}점 만점에 {st.session_state.score}점**")

            if st.button("다시하기"):
                start_quiz()
                st.rerun()

            if st.button("틀린 거 확인"):
                st.session_state.show_wrong = True

            if st.session_state.show_wrong:
                if not st.session_state.wrongs:
                    st.write("틀린 한자가 없습니다.")
                else:
                    w_df = pd.DataFrame(st.session_state.wrongs)
                    grades = ["전체"] + sorted(w_df["급수"].unique().tolist())
                    sel_grade = st.selectbox("급수별 오답 조회", grades)
                    show_df = w_df if sel_grade == "전체" else w_df[w_df["급수"] == sel_grade]
                    st.dataframe(show_df[["한자", "급수", "훈음", "내답안"]], use_container_width=True)

                    # 가로축: 급수, 세로축: 틀린 개수 막대그래프
                    counts = w_df["급수"].value_counts()
                    fig, ax = plt.subplots(figsize=(6, 4))
                    ax.bar(counts.index.astype(str), counts.values, color="#c94c4c")
                    ax.set_xlabel("급수")
                    ax.set_ylabel("틀린 개수")
                    ax.set_title("급수별 틀린 한자 수")
                    ax.yaxis.get_major_locator().set_params(integer=True)
                    plt.tight_layout()
                    st.pyplot(fig)
                    plt.close(fig)


def render_tab3():
    """세 번째 탭: 현재 실행 시점 달력 표시, 시험 친 날 표기 및 2회 클릭 시 재시험 이동"""
    st.subheader("시험 기록 캘린더")
    now = datetime.now()
    c1, c2 = st.columns(2)
    yr = c1.selectbox("연도", range(now.year - 2, now.year + 3), index=2)
    mo = c2.selectbox("월", range(1, 13), index=now.month - 1)

    last_date = st.session_state.logs[-1]["time"].date() if st.session_state.logs else None
    if st.session_state.clicks == 1:
        st.info("'시험 친 날'을 한 번 더 누르면 과거 로그 문제로 시험을 시작합니다.")

    cols = st.columns(7)
    for idx, d_name in enumerate(["월", "화", "수", "목", "금", "토", "일"]):
        cols[idx].markdown(f"**{d_name}**")

    for w_idx, week in enumerate(calendar.Calendar(0).monthdayscalendar(yr, mo)):
        w_cols = st.columns(7)
        for d_idx, day in enumerate(week):
            if day == 0:
                w_cols[d_idx].write("")
            elif last_date and (yr, mo, day) == (last_date.year, last_date.month, last_date.day):
                w_cols[d_idx].button(
                    f"{day}일 [시험 친 날]",
                    key=f"d_{yr}_{mo}_{day}_{w_idx}",
                    on_click=on_exam_day_click,
                )
            else:
                w_cols[d_idx].write(f"{day}일")


def main():
    """앱 초기 설정 및 상단 탭형 인터페이스 라우팅"""
    st.set_page_config(page_title="논어 한자 학습", layout="wide")
    init_state()
    font_path = set_korean_font()

    st.markdown(
        "<style>div[role='radiogroup']>label>div:first-child{display:none;}"
        "div[role='radiogroup']>label{padding:8px 16px;border:1px solid #ccc;border-radius:6px 6px 0 0;}"
        "div[role='radiogroup']>label:has(input:checked){font-weight:bold;border-bottom:2px solid #000;}</style>",
        unsafe_allow_html=True,
    )
    tab = st.radio("탭 선택", TABS, horizontal=True, label_visibility="collapsed", key="active_tab")

    if tab == TABS[0]:
        render_tab1(font_path)
    elif tab == TABS[1]:
        render_tab2()
    else:
        render_tab3()


if __name__ == "__main__":
    main()