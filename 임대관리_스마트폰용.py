import datetime
import html as html_lib
import importlib
import os
import sys
import urllib.parse
from typing import Any, Dict, List

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import core_ai_qa as ai_qa_mod
import core_db as db
import core_kakao as kakao_mod
import core_law as law_mod
import core_print as print_mod
import core_refs as refs_mod
import core_renewals as renewals_mod
import core_sync as sync_mod

# Streamlit Cloud 핫리로드 시 이전 모듈 캐시로 인한 AttributeError 방지
if (
    getattr(sync_mod, "SYNC_VER", "") != "10.0"
    or getattr(renewals_mod, "RENEWALS_VER", "") != "9.0"
    or getattr(kakao_mod, "KAKAO_VER", "") != "10.0"
    or getattr(ai_qa_mod, "AI_QA_VER", "") != "2.3"
    or getattr(print_mod, "PRINT_VER", "") != "2.0"
):
    db = importlib.reload(db)
    sync_mod = importlib.reload(sync_mod)
    renewals_mod = importlib.reload(renewals_mod)
    kakao_mod = importlib.reload(kakao_mod)
    ai_qa_mod = importlib.reload(ai_qa_mod)
    print_mod = importlib.reload(print_mod)

DATE_PICKER_MIN = datetime.date(2015, 1, 1)
DATE_PICKER_MAX = datetime.date(2050, 12, 31)

# ==============================================================================
# 0. 페이지 설정 (데스크탑 와이드 자동 적응 · 모바일 사이드바 자동 접힘)
# ==============================================================================
st.set_page_config(
    page_title="회기동 39가구 임대관리 Pro",
    page_icon="🏢",
    layout="wide",
    initial_sidebar_state="auto",
)

db.init_tables()
today = datetime.date.today()

# 세션 상태 초기화
if "sel_year" not in st.session_state:
    st.session_state["sel_year"] = today.year
if "sel_month" not in st.session_state:
    st.session_state["sel_month"] = today.month
if "unit_filter" not in st.session_state:
    st.session_state["unit_filter"] = "전체"
if "dong_filter" not in st.session_state:
    st.session_state["dong_filter"] = "전체"
if "font_mode" not in st.session_state:
    st.session_state["font_mode"] = db.get_setting("font_scale", "크게")
if "law_query" not in st.session_state:
    st.session_state["law_query"] = "주택임대차"
if "law_target" not in st.session_state:
    st.session_state["law_target"] = "law"
if "current_page" not in st.session_state:
    st.session_state["current_page"] = "총괄 대시보드"
if st.session_state.get("current_page") == "dashboard":
    st.session_state["current_page"] = "총괄 대시보드"
if "sidebar_view" not in st.session_state:
    st.session_state["sidebar_view"] = "main"
if "fullscreen_ref" not in st.session_state:
    st.session_state["fullscreen_ref"] = None  # None | "brokerage_fee" | "small_tenant"
if "active_dialog" not in st.session_state:
    st.session_state["active_dialog"] = None
if "ongoing_kakao_auto_shown" not in st.session_state:
    st.session_state["ongoing_kakao_auto_shown"] = False


def get_secret_apps_script_url() -> str:
    try:
        if "APPS_SCRIPT_URL" in st.secrets:
            return str(st.secrets["APPS_SCRIPT_URL"]).strip()
        if "google_sheets" in st.secrets and "webapp_url" in st.secrets["google_sheets"]:
            return str(st.secrets["google_sheets"]["webapp_url"]).strip()
    except Exception:
        pass
    return ""


def get_active_apps_script_url() -> str:
    saved = db.get_setting("apps_script_url", "").strip()
    if saved:
        return saved
    return get_secret_apps_script_url()


@st.cache_data(ttl=60, show_spinner=False)
def load_primary_brokers_cached(script_url: str, cache_ver: str = "7.0") -> List[Dict[str, str]]:
    return sync_mod.fetch_primary_brokers(script_url)


@st.cache_resource(show_spinner=False)
def hydrate_sheet_once_per_boot(script_url: str, year: int, month: int, boot_ver: str = "7.3") -> Tuple[bool, str]:
    """Streamlit Cloud 컨테이너 기동/재부팅 시 1회 구글 시트 전체 탭(39가구·재계약이력 등)을 자동 복원합니다."""
    if not script_url:
        return False, ""
    try:
        return sync_mod.pull_from_google_sheet(script_url, year, month)
    except Exception as e:
        return False, str(e)


@st.cache_data(ttl=60, show_spinner=False)
def hydrate_renewals_cached(script_url: str, cache_ver: str = "7.3") -> Tuple[bool, int]:
    """구글 시트 '재계약이력' 탭 데이터를 최신 상태로 내장 DB에 동기화합니다."""
    if not script_url:
        return False, 0
    ok, cnt, _ = sync_mod.fetch_renewals_from_sheet(script_url)
    return ok, cnt


@st.cache_data(ttl=60, show_spinner=False)
def hydrate_ai_qa_cached(script_url: str, cache_ver: str = "1.0") -> Tuple[bool, int]:
    """구글 시트 'AI질의응답' 탭 데이터를 최신 상태로 내장 DB에 동기화합니다."""
    if not script_url:
        return False, 0
    ok, cnt, _ = sync_mod.fetch_ai_qa_from_sheet(script_url)
    return ok, cnt


def _clear_broker_form_state() -> None:
    load_primary_brokers_cached.clear()
    hydrate_renewals_cached.clear()
    hydrate_ai_qa_cached.clear()
    for _k in list(st.session_state.keys()):
        if str(_k).startswith("broker_url_input_"):
            st.session_state.pop(_k, None)


def make_gcal_url(dong: str, room: str, title: str, date_str: str, desc: str) -> str:
    if not date_str:
        return "https://calendar.google.com"
    clean = date_str.replace("-", "").replace(".", "").replace("/", "")
    if len(clean) == 8 and clean.isdigit():
        try:
            dt = datetime.datetime.strptime(clean, "%Y%m%d").date()
            next_dt = (dt + datetime.timedelta(days=1)).strftime("%Y%m%d")
            dates_param = f"{clean}/{next_dt}"
        except Exception:
            dates_param = f"{clean}/{clean}"
    else:
        dates_param = ""
    rm_disp = room if room in ("공통", "전체") or room.endswith("호") else f"{room}호"
    g_title = f"[회기동 {dong} {rm_disp}] {title}"
    params = {"action": "TEMPLATE", "text": g_title, "details": desc or ""}
    if dates_param:
        params["dates"] = dates_param
    return "https://calendar.google.com/calendar/render?" + urllib.parse.urlencode(params)


def make_sms_href(phone: str, body: str) -> str:
    clean_phone = "".join(ch for ch in (phone or "") if ch.isdigit() or ch == "+")
    if not clean_phone:
        return ""
    return f"sms:{clean_phone}?body={urllib.parse.quote(body)}"


def make_tel_href(phone: str) -> str:
    clean_phone = "".join(ch for ch in (phone or "") if ch.isdigit() or ch == "+")
    return f"tel:{clean_phone}" if clean_phone else ""


# ==============================================================================
# 1. 스마트폰 손가락 확대/축소(Pinch-to-Zoom) 강제 허용 스크립트
# ==============================================================================
components.html(
    """
    <script>
    (function enablePinchZoom() {
        var content = "width=device-width, initial-scale=1.0, minimum-scale=0.5, maximum-scale=5.0, user-scalable=yes";
        function applyMeta(doc) {
            try {
                if (!doc || !doc.head) return;
                var meta = doc.querySelector('meta[name="viewport"]');
                if (!meta) {
                    meta = doc.createElement('meta');
                    meta.name = 'viewport';
                    doc.head.appendChild(meta);
                }
                meta.setAttribute('content', content);
            } catch (e) {}
        }
        applyMeta(document);
        try { if (window.parent && window.parent.document) applyMeta(window.parent.document); } catch (e) {}
        try { if (window.top && window.top.document) applyMeta(window.top.document); } catch (e) {}
    })();
    </script>
    """,
    height=0,
    width=0,
)

# ==============================================================================
# 2. PropTech ERP 디자인 시스템 (Pretendard / Noto Sans KR · 슬림 헤더 · 화이트 카드)
# ==============================================================================
FONT_SCALE_MAP = {"보통": 14.5, "크게": 15.6, "아주 크게": 16.8}
BASE_FONT_PX = FONT_SCALE_MAP.get(st.session_state["font_mode"], 15.6)

st.markdown(
    f"""
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link rel="stylesheet" as="style" crossorigin href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css" />
    <link href="https://fonts.googleapis.com/css2?family=Noto+Sans+KR:wght@500;600;700;800&display=swap" rel="stylesheet">
    <style>
        /* 전역 ERP 타이포그래피 & 선명도·명암비 강화 */
        html, body, [data-testid="stAppViewContainer"], [data-testid="stApp"], .main {{
            background-color: #F4F6F9 !important;
            color: #0F172A !important;
            font-family: 'Pretendard Variable', 'Pretendard', 'Noto Sans KR', -apple-system, BlinkMacSystemFont, 'Malgun Gothic', sans-serif !important;
            font-size: {BASE_FONT_PX}px;
            font-weight: 500;
            line-height: 1.55;
            color-scheme: light !important;
            touch-action: pinch-zoom pan-x pan-y !important;
            -webkit-font-smoothing: antialiased !important;
            -moz-osx-font-smoothing: grayscale !important;
            text-rendering: optimizeLegibility !important;
            -webkit-text-size-adjust: 100%;
            overflow-x: clip !important;
        }}
        button, input, textarea, select, table, th, td, p, li, span, div {{
            font-family: 'Pretendard Variable', 'Pretendard', 'Noto Sans KR', -apple-system, BlinkMacSystemFont, 'Malgun Gothic', sans-serif;
            -webkit-font-smoothing: antialiased;
            -moz-osx-font-smoothing: grayscale;
            text-rendering: optimizeLegibility;
        }}
        .block-container {{
            max-width: 1360px !important;
            padding-top: 2.8rem !important;
            padding-bottom: 2.5rem !important;
            padding-left: 1.35rem !important;
            padding-right: 1.35rem !important;
            touch-action: pinch-zoom pan-x pan-y !important;
        }}
        @media (max-width: 768px) {{
            .block-container {{
                padding-top: 2.6rem !important;
                padding-left: 0.7rem !important;
                padding-right: 0.7rem !important;
            }}
            [data-testid="stMarkdownContainer"] p,
            [data-testid="stMarkdownContainer"] li {{
                font-size: max(14.5px, 0.96rem) !important;
                line-height: 1.6 !important;
                font-weight: 500 !important;
            }}
            [data-testid="stCaptionContainer"] p,
            .stCaption {{
                font-size: max(13px, 0.85rem) !important;
                line-height: 1.5 !important;
            }}
        }}

        /* 상단 Streamlit 툴바 (슬림·투명감) */
        header[data-testid="stHeader"] {{
            background: rgba(244, 246, 249, 0.92) !important;
            backdrop-filter: blur(8px);
            border-bottom: 1px solid #E2E8F0;
            height: 2.6rem !important;
        }}
        header[data-testid="stHeader"] *,
        [data-testid="collapsedControl"] * {{
            color: #0F172A !important;
            fill: #0F172A !important;
        }}

        /* 사이드바: 클린 ERP 네비게이션 + 대형 파스텔 헤더 */
        section[data-testid="stSidebar"] {{
            background-color: #FFFFFF !important;
            border-right: 1px solid #E2E8F0 !important;
        }}
        section[data-testid="stSidebar"] * {{
            color: #0F172A !important;
        }}
        .sb-brand-card {{
            background: linear-gradient(135deg, #EFF6FF 0%, #F5F3FF 100%) !important;
            border: 1px solid #DBEAFE !important;
            border-radius: 12px !important;
            padding: 14px 16px !important;
            margin-bottom: 12px !important;
            box-shadow: 0 2px 8px rgba(59, 130, 246, 0.08) !important;
        }}
        section[data-testid="stSidebar"] .sb-brand-eyebrow {{
            font-size: 0.75rem !important;
            font-weight: 700 !important;
            letter-spacing: 0.12em !important;
            color: #3B82F6 !important;
            line-height: 1.25 !important;
            margin-bottom: 4px !important;
        }}
        section[data-testid="stSidebar"] .sb-brand-title {{
            font-size: 1.3rem !important;
            font-weight: 800 !important;
            color: #0F172A !important;
            letter-spacing: -0.02em !important;
            line-height: 1.25 !important;
        }}
        section[data-testid="stSidebar"] .stCaption p,
        section[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p {{
            color: #334155 !important;
            font-weight: 600 !important;
            font-size: 0.82rem !important;
            line-height: 1.45 !important;
        }}
        section[data-testid="stSidebar"] .stButton button,
        section[data-testid="stSidebar"] .stLinkButton a {{
            padding-left: 8px !important;
            padding-right: 8px !important;
            min-height: 39px !important;
            height: 39px !important;
            font-size: 0.86rem !important;
            font-weight: 600 !important;
            white-space: nowrap !important;
            border-radius: 8px !important;
        }}
        section[data-testid="stSidebar"] .stButton button p,
        section[data-testid="stSidebar"] .stLinkButton a p {{
            font-size: 0.86rem !important;
            font-weight: 600 !important;
            white-space: nowrap !important;
            overflow: visible !important;
            text-overflow: clip !important;
        }}
        /* 사이드바 Primary 버튼(활성 메뉴): 딥 에메랄드 네이비 + 샴페인 골드 포인트 */
        section[data-testid="stSidebar"] .stButton button[data-testid="stBaseButton-primary"],
        section[data-testid="stSidebar"] .stButton button[kind="primary"] {{
            background: linear-gradient(135deg, #0F2942 0%, #163A5F 100%) !important;
            border: 1px solid #0F2942 !important;
            border-left: 3.5px solid #D4AF37 !important;
            color: #FFFFFF !important;
            box-shadow: 0 2px 6px rgba(15, 41, 66, 0.18) !important;
        }}
        section[data-testid="stSidebar"] .stButton button[data-testid="stBaseButton-primary"] *,
        section[data-testid="stSidebar"] .stButton button[kind="primary"] * {{
            color: #FFFFFF !important;
            font-weight: 700 !important;
        }}
        /* 사이드바 대형 멀티컬러 버튼: ✦ 제미나이 AI 질의응답 (로열블루→바이올렛→딥틸 + 대형 컬러 스파클 아이콘) */
        section[data-testid="stSidebar"] .st-key-sb_btn_gemini_qa {{
            margin: 6px 0 10px 0 !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_btn_gemini_qa .stButton button,
        section[data-testid="stSidebar"] .st-key-sb_btn_gemini_qa .stButton button[data-testid="stBaseButton-primary"],
        section[data-testid="stSidebar"] .st-key-sb_btn_gemini_qa .stButton button[data-testid="stBaseButton-secondary"],
        section[data-testid="stSidebar"] .st-key-sb_btn_gemini_qa .stButton button[kind="primary"],
        section[data-testid="stSidebar"] .st-key-sb_btn_gemini_qa .stButton button[kind="secondary"] {{
            background: linear-gradient(135deg, #2563EB 0%, #7C3AED 54%, #0D9488 100%) !important;
            border: 1.5px solid rgba(255, 255, 255, 0.28) !important;
            border-radius: 14px !important;
            color: #FFFFFF !important;
            min-height: 56px !important;
            height: 56px !important;
            padding: 0 14px !important;
            gap: 9px !important;
            box-shadow: 0 6px 16px rgba(37, 99, 235, 0.28), inset 0 1px 0 rgba(255, 255, 255, 0.28) !important;
            position: relative !important;
            overflow: hidden !important;
            transition: transform 0.2s ease, box-shadow 0.22s ease, filter 0.2s ease !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_btn_gemini_qa .stButton button::before {{
            content: "" !important;
            display: inline-block !important;
            width: 28px !important;
            height: 28px !important;
            min-width: 28px !important;
            border-radius: 999px !important;
            background-color: rgba(255, 255, 255, 0.18) !important;
            background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 28 28'%3E%3Cdefs%3E%3ClinearGradient id='g' x1='0%25' y1='0%25' x2='100%25' y2='100%25'%3E%3Cstop offset='0%25' stop-color='%23FEF08A'/%3E%3Cstop offset='48%25' stop-color='%23FFFFFF'/%3E%3Cstop offset='100%25' stop-color='%2367E8F9'/%3E%3C/linearGradient%3E%3C/defs%3E%3Cpath fill='url(%23g)' d='M14 2.5C15.1 9.1 18.9 12.9 25.5 14C18.9 15.1 15.1 18.9 14 25.5C12.9 18.9 9.1 15.1 2.5 14C9.1 12.9 12.9 9.1 14 2.5Z'/%3E%3C/svg%3E") !important;
            background-repeat: no-repeat !important;
            background-position: center !important;
            background-size: 20px 20px !important;
            box-shadow: 0 0 10px rgba(254, 240, 138, 0.45) !important;
            flex-shrink: 0 !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_btn_gemini_qa .stButton button::after {{
            content: "" !important;
            position: absolute !important;
            top: 0 !important;
            left: -75% !important;
            width: 50% !important;
            height: 100% !important;
            background: linear-gradient(120deg, rgba(255,255,255,0) 0%, rgba(255,255,255,0.32) 50%, rgba(255,255,255,0) 100%) !important;
            transform: skewX(-20deg) !important;
            transition: left 0.48s ease !important;
            pointer-events: none !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_btn_gemini_qa .stButton button:hover {{
            filter: brightness(1.07) !important;
            box-shadow: 0 10px 22px rgba(124, 58, 237, 0.34), 0 0 0 2px rgba(255, 255, 255, 0.35), inset 0 1px 0 rgba(255, 255, 255, 0.36) !important;
            transform: translateY(-2px) !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_btn_gemini_qa .stButton button:hover::after {{
            left: 130% !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_btn_gemini_qa .stButton button *,
        section[data-testid="stSidebar"] .st-key-sb_btn_gemini_qa .stButton button p {{
            color: #FFFFFF !important;
            font-size: 1.06rem !important;
            font-weight: 800 !important;
            letter-spacing: -0.02em !important;
            text-shadow: 0 1px 2px rgba(15, 23, 42, 0.22) !important;
        }}
        section[data-testid="stSidebar"] [data-testid="stExpander"] {{
            background-color: #F8FAFC !important;
            border: 1px solid #E2E8F0 !important;
            border-radius: 8px !important;
            margin-bottom: 6px !important;
            box-shadow: none !important;
        }}
        section[data-testid="stSidebar"] [data-testid="stExpander"] summary {{
            padding: 6px 10px !important;
        }}
        section[data-testid="stSidebar"] [data-testid="stExpander"] summary p {{
            font-size: 0.88rem !important;
            font-weight: 800 !important;
            color: #0F2942 !important;
        }}

        /* 모던 사이드바 3그룹 전용 스타일 (중개업소 · 매물 조회 · 임대 실무 기준표) */
        .sb-sub-label {{
            font-size: 12px !important;
            font-weight: 700 !important;
            color: #334155 !important;
            letter-spacing: -0.01em !important;
            margin: 10px 0 6px 2px !important;
            line-height: 1.35 !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_grp_brokers .stLinkButton a {{
            background-color: #FFFFFF !important;
            border: 1px solid #E2E8F0 !important;
            border-left: 3px solid #2563EB !important;
            border-radius: 8px !important;
            box-shadow: 0 1px 2px rgba(15, 23, 42, 0.05) !important;
            color: #0F172A !important;
            justify-content: center !important;
            transition: all 0.15s ease !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_grp_brokers .stLinkButton a p {{
            color: #0F172A !important;
            font-weight: 700 !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_grp_brokers .stLinkButton a:hover {{
            background-color: #EFF6FF !important;
            border-color: #BFDBFE !important;
            border-left-color: #2563EB !important;
            color: #1D4ED8 !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_grp_brokers .stLinkButton a:hover p {{
            color: #1D4ED8 !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_grp_naver .stLinkButton a {{
            background-color: #F0FDF4 !important;
            border: 1px solid #86EFAC !important;
            border-radius: 8px !important;
            box-shadow: 0 1px 2px rgba(22, 101, 52, 0.05) !important;
            color: #166534 !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_grp_naver .stLinkButton a p {{
            color: #166534 !important;
            font-weight: 700 !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_grp_naver .stLinkButton a:hover {{
            background-color: #DCFCE7 !important;
            border-color: #4ADE80 !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_grp_seoul .stLinkButton a {{
            background-color: #EFF6FF !important;
            border: 1px solid #93C5FD !important;
            border-radius: 8px !important;
            box-shadow: 0 1px 2px rgba(30, 58, 138, 0.05) !important;
            color: #1E3A8A !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_grp_seoul .stLinkButton a p {{
            color: #1E3A8A !important;
            font-weight: 700 !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_grp_seoul .stLinkButton a:hover {{
            background-color: #DBEAFE !important;
            border-color: #60A5FA !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_ref_brokerage button[data-testid="stBaseButton-secondary"],
        section[data-testid="stSidebar"] .st-key-sb_ref_brokerage button[kind="secondary"],
        section[data-testid="stSidebar"] .st-key-sb_ref_small_tenant button[data-testid="stBaseButton-secondary"],
        section[data-testid="stSidebar"] .st-key-sb_ref_small_tenant button[kind="secondary"] {{
            background-color: #F8FAFC !important;
            border: 1px solid #CBD5E1 !important;
            border-radius: 8px !important;
            color: #334155 !important;
            box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04) !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_ref_brokerage button[data-testid="stBaseButton-secondary"] p,
        section[data-testid="stSidebar"] .st-key-sb_ref_small_tenant button[data-testid="stBaseButton-secondary"] p {{
            color: #334155 !important;
            font-weight: 700 !important;
        }}
        section[data-testid="stSidebar"] .st-key-sb_ref_brokerage button[data-testid="stBaseButton-secondary"]:hover,
        section[data-testid="stSidebar"] .st-key-sb_ref_small_tenant button[data-testid="stBaseButton-secondary"]:hover {{
            background-color: #F1F5F9 !important;
            border-color: #94A3B8 !important;
        }}

        /* 전역 컴팩트 타이포그래피 & 고대비·고선명 */
        [data-testid="stMarkdownContainer"] h1 {{ font-size: 1.38rem !important; font-weight: 800 !important; letter-spacing: -0.02em; line-height: 1.35 !important; }}
        [data-testid="stMarkdownContainer"] h2 {{ font-size: 1.18rem !important; font-weight: 800 !important; letter-spacing: -0.02em; line-height: 1.38 !important; }}
        [data-testid="stMarkdownContainer"] h3 {{ font-size: 1.04rem !important; font-weight: 800 !important; letter-spacing: -0.015em; margin-top: 0.45rem !important; margin-bottom: 0.45rem !important; line-height: 1.4 !important; }}
        [data-testid="stMarkdownContainer"] h4 {{ font-size: 0.94rem !important; font-weight: 700 !important; letter-spacing: -0.01em; line-height: 1.42 !important; }}
        [data-testid="stMarkdownContainer"] p,
        [data-testid="stMarkdownContainer"] li {{
            color: #0F172A !important;
            font-weight: 500 !important;
            line-height: 1.58 !important;
        }}
        [data-testid="stMarkdownContainer"] strong,
        [data-testid="stMarkdownContainer"] h1,
        [data-testid="stMarkdownContainer"] h2,
        [data-testid="stMarkdownContainer"] h3,
        [data-testid="stMarkdownContainer"] h4,
        .stSubheader, label {{
            color: #0F172A !important;
        }}
        [data-testid="stMarkdownContainer"] table {{
            font-weight: 500 !important;
            color: #0F172A !important;
        }}
        [data-testid="stMarkdownContainer"] th {{
            font-weight: 700 !important;
            color: #0F172A !important;
            background-color: #F1F5F9 !important;
        }}
        [data-testid="stWidgetLabel"] p {{
            font-size: 0.86rem !important;
            font-weight: 700 !important;
            color: #1E293B !important;
        }}
        [data-testid="stCaptionContainer"] p, .stCaption {{
            color: #334155 !important;
            font-weight: 500 !important;
            font-size: 0.84rem !important;
            line-height: 1.5 !important;
        }}
        [data-testid="stMarkdownContainer"] code {{
            background: #F1F5F9 !important;
            color: #1E293B !important;
            padding: 1px 5px !important;
            border-radius: 5px !important;
            font-size: 0.82em !important;
            font-weight: 600 !important;
        }}

        /* 입력창·셀렉트박스: 깔끔한 ERP 슬레이트 테두리 · 고가독성 */
        .stSelectbox [data-baseweb="select"] > div,
        .stSelectbox [data-baseweb="select"] > div > div,
        [data-baseweb="select"] > div,
        [data-baseweb="input"] > div,
        [data-baseweb="textarea"] > div,
        .stTextInput input,
        .stNumberInput input,
        .stTextArea textarea,
        .stDateInput input {{
            background-color: #FFFFFF !important;
            color: #0F172A !important;
            border-color: #CBD5E1 !important;
            border-radius: 8px !important;
            font-size: max(15px, 0.92rem) !important;
            font-weight: 500 !important;
            line-height: 1.5 !important;
            touch-action: pinch-zoom pan-x pan-y !important;
        }}
        .stSelectbox [data-baseweb="select"] span,
        .stSelectbox [data-baseweb="select"] div,
        [data-baseweb="select"] span,
        [data-baseweb="select"] svg {{
            color: #0F172A !important;
            fill: #0F172A !important;
            font-weight: 600 !important;
        }}
        .stTextInput input::placeholder,
        .stTextArea textarea::placeholder {{
            color: #475569 !important;
            font-weight: 500 !important;
        }}

        /* 고급 ERP 버튼 시스템 (주요 액션: #1E293B + 흰색 / 보조: 화이트 + #CBD5E1 · 40px) */
        .stButton button, .stDownloadButton button, .stLinkButton a {{
            min-height: 40px !important;
            height: 40px !important;
            border-radius: 8px !important;
            font-weight: 700 !important;
            font-size: 0.86rem !important;
            letter-spacing: -0.01em !important;
            transition: all 0.16s ease !important;
            touch-action: pinch-zoom pan-x pan-y !important;
        }}
        .stLinkButton a {{
            background-color: #FFFFFF !important;
            color: #0F172A !important;
            border: 1px solid #CBD5E1 !important;
            text-decoration: none !important;
        }}
        .stLinkButton a:hover {{
            background-color: #F8FAFC !important;
            border-color: #94A3B8 !important;
            box-shadow: 0 2px 5px rgba(15, 23, 42, 0.08) !important;
        }}
        .stLinkButton a p {{
            color: #0F172A !important;
            font-weight: 700 !important;
        }}
        .stButton button[data-testid="stBaseButton-secondary"],
        .stButton button[kind="secondary"],
        .stDownloadButton button[data-testid="stBaseButton-secondary"],
        .stDownloadButton button[kind="secondary"] {{
            background-color: #FFFFFF !important;
            color: #0F172A !important;
            border: 1px solid #CBD5E1 !important;
            box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04) !important;
        }}
        .stButton button[data-testid="stBaseButton-secondary"]:hover,
        .stDownloadButton button[data-testid="stBaseButton-secondary"]:hover {{
            background-color: #F8FAFC !important;
            border-color: #64748B !important;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.08) !important;
        }}
        .stButton button[data-testid="stBaseButton-primary"],
        .stButton button[kind="primary"],
        .stDownloadButton button[data-testid="stBaseButton-primary"],
        .stDownloadButton button[kind="primary"],
        button[data-testid="stBaseButton-primaryFormSubmit"] {{
            background-color: #1E293B !important;
            color: #FFFFFF !important;
            border: 1px solid #0F172A !important;
            box-shadow: 0 1px 3px rgba(15, 23, 42, 0.16) !important;
        }}
        .stButton button[data-testid="stBaseButton-primary"]:hover,
        .stDownloadButton button[data-testid="stBaseButton-primary"]:hover,
        button[data-testid="stBaseButton-primaryFormSubmit"]:hover {{
            background-color: #0F172A !important;
            border-color: #020617 !important;
            box-shadow: 0 4px 10px rgba(15, 23, 42, 0.22) !important;
        }}
        .stButton button[data-testid="stBaseButton-primary"] *,
        .stButton button[kind="primary"] *,
        .stDownloadButton button[data-testid="stBaseButton-primary"] *,
        .stDownloadButton button[kind="primary"] *,
        button[data-testid="stBaseButton-primaryFormSubmit"] * {{
            color: #FFFFFF !important;
            font-weight: 700 !important;
        }}
        .stButton button[data-testid="stBaseButton-secondary"] p,
        .stButton button[kind="secondary"] p,
        .stDownloadButton button[data-testid="stBaseButton-secondary"] p,
        .stDownloadButton button[kind="secondary"] p {{
            color: #0F172A !important;
            font-weight: 600 !important;
        }}

        /* 메인화면 전용 구글 캘린더 바로가기 버튼 */
        .st-key-home_gcal_btn_wrap .stButton button,
        .st-key-home_gcal_btn_wrap .stButton button[data-testid="stBaseButton-secondary"],
        .st-key-home_gcal_btn_wrap .stButton button[kind="secondary"] {{
            background: linear-gradient(135deg, #1D4ED8 0%, #0EA5E9 100%) !important;
            border: 1px solid #1E40AF !important;
            color: #FFFFFF !important;
            box-shadow: 0 3px 10px rgba(29, 78, 216, 0.22) !important;
            font-weight: 800 !important;
        }}
        .st-key-home_gcal_btn_wrap .stButton button:hover {{
            filter: brightness(1.07) !important;
            transform: translateY(-1px) !important;
            box-shadow: 0 6px 14px rgba(14, 165, 233, 0.3) !important;
        }}
        .st-key-home_gcal_btn_wrap .stButton button *,
        .st-key-home_gcal_btn_wrap .stButton button p {{
            color: #FFFFFF !important;
            font-weight: 800 !important;
        }}
        /* 상단 액션 바 전용 🖨️ A4 인쇄 미리보기 버튼 */
        .st-key-a4_print_btn_wrap .stButton button,
        .st-key-a4_print_btn_wrap .stButton button[data-testid="stBaseButton-secondary"],
        .st-key-a4_print_btn_wrap .stButton button[kind="secondary"] {{
            background: linear-gradient(135deg, #F8FAFC 0%, #EEF2FF 100%) !important;
            border: 1.5px solid #4F46E5 !important;
            color: #1E1B4B !important;
            box-shadow: 0 2px 6px rgba(79, 70, 229, 0.14) !important;
            font-weight: 800 !important;
        }}
        .st-key-a4_print_btn_wrap .stButton button:hover {{
            background: linear-gradient(135deg, #EEF2FF 0%, #E0E7FF 100%) !important;
            border-color: #3730A3 !important;
            transform: translateY(-1px) !important;
            box-shadow: 0 4px 12px rgba(79, 70, 229, 0.22) !important;
        }}
        .st-key-a4_print_btn_wrap .stButton button *,
        .st-key-a4_print_btn_wrap .stButton button p {{
            color: #1E1B4B !important;
            font-weight: 800 !important;
        }}

        /* 툴팁 & 모달 다이얼로그 가독성 */
        [data-testid="stTooltipContent"] {{
            background-color: #0F172A !important;
            color: #FFFFFF !important;
        }}
        [data-testid="stTooltipContent"] * {{
            color: #FFFFFF !important;
        }}
        [data-testid="stDialog"] [role="dialog"] {{
            background-color: #FFFFFF !important;
            border-radius: 12px !important;
            border: 1px solid #E2E8F0 !important;
            box-shadow: 0 16px 40px rgba(15, 23, 42, 0.18) !important;
        }}

        /* Expander */
        [data-testid="stExpander"] {{
            background-color: #FFFFFF !important;
            border: 1px solid #E2E8F0 !important;
            border-radius: 10px !important;
            box-shadow: 0 1px 2px rgba(0, 0, 0, 0.04) !important;
            margin-bottom: 8px !important;
        }}
        [data-testid="stExpander"] summary,
        [data-testid="stExpander"] summary p {{
            color: #0F172A !important;
            font-weight: 700 !important;
            font-size: 0.88rem !important;
        }}

        /* 알림창 */
        [data-testid="stAlert"] {{
            border-radius: 10px !important;
            border: 1px solid #E2E8F0 !important;
        }}
        [data-testid="stAlert"] > div {{
            background-color: #FFFBEB !important;
            color: #0F172A !important;
            border-radius: 10px !important;
        }}
        [data-testid="stAlert"] p,
        [data-testid="stAlert"] span,
        [data-testid="stAlert"] div {{
            color: #0F172A !important;
            font-weight: 600 !important;
        }}

        /* ==============================================================
           중앙 정렬 모던·럭셔리 헤더 배너 (딥 에메랄드 네이비 + 샴페인 골드 #D4AF37)
           ============================================================== */
        .luxury-hero-banner {{
            background: linear-gradient(135deg, #0F2942 0%, #163A5F 100%);
            color: #FFFFFF;
            border-radius: 14px;
            padding: 18px 20px 16px 20px;
            margin-bottom: 14px;
            text-align: center;
            border: 1px solid rgba(212, 175, 55, 0.35);
            border-bottom: 2.5px solid #D4AF37;
            box-shadow: 0 6px 20px rgba(15, 41, 66, 0.16);
            position: relative;
            overflow: hidden;
        }}
        .luxury-hero-eyebrow {{
            font-size: 0.68rem !important;
            font-weight: 700 !important;
            letter-spacing: 0.18em !important;
            color: #D4AF37 !important;
            text-transform: uppercase;
            margin-bottom: 4px;
            line-height: 1.3;
        }}
        .luxury-hero-title {{
            font-size: clamp(1.22rem, 3.2vw, 1.68rem) !important;
            font-weight: 800 !important;
            letter-spacing: -0.025em !important;
            color: #FFFFFF !important;
            line-height: 1.25 !important;
            margin: 0 0 10px 0 !important;
        }}
        .luxury-hero-capsule {{
            display: inline-flex;
            align-items: center;
            justify-content: center;
            flex-wrap: wrap;
            gap: 6px;
            background: rgba(255, 255, 255, 0.10);
            border: 1px solid rgba(255, 255, 255, 0.22);
            backdrop-filter: blur(8px);
            -webkit-backdrop-filter: blur(8px);
            border-radius: 999px;
            padding: 5px 16px;
            font-size: clamp(0.73rem, 2vw, 0.82rem) !important;
            font-weight: 600 !important;
            color: #E2E8F0 !important;
            font-variant-numeric: tabular-nums;
        }}
        .luxury-hero-capsule .cap-gold {{
            color: #F3D98B !important;
            font-weight: 800 !important;
        }}
        .luxury-hero-capsule .cap-sep {{
            color: rgba(212, 175, 55, 0.65) !important;
            margin: 0 2px;
        }}
        @media (max-width: 640px) {{
            .luxury-hero-banner {{
                padding: 14px 12px 13px 12px;
            }}
            .luxury-hero-capsule {{
                border-radius: 12px;
                padding: 5px 11px;
            }}
        }}

        /* 경영·자산관리 총괄 대시보드 KPI 및 재무제표형 테이블 */
        .exec-sec-label {{
            font-size: 0.82rem;
            font-weight: 800;
            color: #334155;
            letter-spacing: 0.01em;
            margin: 4px 0 7px 2px;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }}
        .exec-kpi4 {{
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 10px;
            margin-bottom: 12px;
        }}
        @media (min-width: 760px) {{
            .exec-kpi4 {{
                grid-template-columns: repeat(4, minmax(0, 1fr));
            }}
        }}
        .exec-card {{
            background: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-top: 3px solid var(--card-top, #0F2942);
            border-radius: 10px;
            padding: 13px 15px;
            box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06);
            min-width: 0;
        }}
        .exec-card-k {{
            font-size: 0.8rem;
            font-weight: 700;
            color: #334155;
            margin-bottom: 5px;
        }}
        .exec-card-v {{
            font-size: 1.34rem;
            font-weight: 800;
            color: #0F172A;
            line-height: 1.2;
            font-variant-numeric: tabular-nums;
            letter-spacing: -0.02em;
        }}
        .exec-card-sub {{
            font-size: 0.78rem;
            font-weight: 600;
            color: #334155;
            margin-top: 4px;
            font-variant-numeric: tabular-nums;
        }}
        .exec-table-card {{
            background: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 10px;
            padding: 14px 16px;
            margin: 6px 0 12px 0;
            box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06);
            overflow-x: auto;
        }}
        .exec-dong-table {{
            width: 100%;
            border-collapse: collapse;
            font-size: 0.85rem;
            font-variant-numeric: tabular-nums;
        }}
        .exec-dong-table th {{
            background: #F8FAFC;
            color: #475569;
            font-weight: 700;
            font-size: 0.77rem;
            padding: 9px 10px;
            border-top: 1.5px solid #0F2942;
            border-bottom: 1px solid #CBD5E1;
            text-align: right;
            white-space: nowrap;
        }}
        .exec-dong-table th:first-child {{
            text-align: left;
        }}
        .exec-dong-table td {{
            padding: 10px 10px;
            border-bottom: 1px solid #F1F5F9;
            text-align: right;
            color: #0F172A;
            font-weight: 600;
            white-space: nowrap;
        }}
        .exec-dong-table td:first-child {{
            text-align: left;
            font-weight: 800;
        }}
        .exec-dong-table tr.exec-tot td {{
            background: #F8FAFC;
            border-top: 1.5px solid #CBD5E1;
            border-bottom: 1.5px solid #0F2942;
            font-weight: 800;
            color: #0F2942;
        }}
        .exec-sub-num {{
            display: block;
            font-size: 0.75rem;
            color: #334155;
            font-weight: 600;
            margin-top: 1px;
        }}
        .page-sec-bar {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            flex-wrap: wrap;
            gap: 8px;
            padding: 6px 2px 10px 2px;
            margin-bottom: 8px;
            border-bottom: 1px solid #E2E8F0;
        }}
        .page-sec-title {{
            font-size: 1.1rem;
            font-weight: 800;
            color: #0F2942;
            letter-spacing: -0.02em;
        }}
        .page-sec-sub {{
            font-size: 0.82rem;
            color: #334155;
            font-weight: 600;
        }}

        /* 4단 가로형 호실 KPI 바 (재계약·연장 관리 요약 카드) */
        .erp-unit-shell {{
            background: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-left: 3px solid #1E293B;
            border-radius: 10px;
            padding: 12px 16px;
            margin: 8px 0 14px 0;
            box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06);
        }}
        .erp-unit-shell-top {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            flex-wrap: wrap;
            gap: 8px;
            padding-bottom: 10px;
            margin-bottom: 10px;
            border-bottom: 1px solid #F1F5F9;
        }}
        .erp-unit-shell-title {{
            font-size: 1.02rem;
            font-weight: 800;
            color: #0F172A;
            letter-spacing: -0.02em;
        }}
        .erp-unit-shell-tenant {{
            font-weight: 600;
            color: #475569;
            margin-left: 6px;
        }}
        .erp-kpi4 {{
            display: grid;
            grid-template-columns: repeat(4, minmax(0, 1fr));
            gap: 10px;
        }}
        @media (max-width: 760px) {{
            .erp-kpi4 {{
                grid-template-columns: repeat(2, minmax(0, 1fr));
            }}
        }}
        .erp-kpi4-cell {{
            background: #F8FAFC;
            border: 1px solid #E2E8F0;
            border-radius: 8px;
            padding: 9px 11px;
            min-width: 0;
        }}
        .erp-kpi4-k {{
            font-size: 0.76rem;
            font-weight: 700;
            color: #334155;
            margin-bottom: 3px;
            letter-spacing: -0.01em;
        }}
        .erp-kpi4-v {{
            font-size: 0.95rem;
            font-weight: 800;
            color: #0F172A;
            line-height: 1.3;
            font-variant-numeric: tabular-nums;
            word-break: keep-all;
        }}
        .erp-kpi4-sub {{
            font-size: 0.77rem;
            font-weight: 600;
            color: #334155;
            margin-top: 2px;
        }}

        /* 누적 이력 정돈 카드 (얇은 3px 라인 + 우측 하단 연한 이력ID) */
        .erp-hist-card {{
            background: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-left: 3px solid var(--hist-accent, #2563EB);
            border-radius: 10px;
            padding: 13px 15px 10px 15px;
            margin-bottom: 8px;
            box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06);
        }}
        .erp-hist-foot {{
            margin-top: 8px;
            padding-top: 6px;
            border-top: 1px dashed #E2E8F0;
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 6px;
            font-size: 0.75rem;
            font-weight: 600;
            color: #475569;
        }}

        /* ==============================================================
           클린 ERP 탭 바
           ============================================================== */
        div[data-baseweb="tab-list"],
        [role="tablist"] {{
            display: flex !important;
            gap: 6px !important;
            flex-wrap: wrap !important;
            justify-content: center !important;
            background: #E9EEF5 !important;
            padding: 5px !important;
            border-radius: 10px !important;
            border: 1px solid #E2E8F0 !important;
            margin-bottom: 12px !important;
            box-shadow: none !important;
        }}
        [role="tab"],
        [data-testid="stTab"] {{
            border-radius: 8px !important;
            padding: 7px 14px !important;
            min-height: 38px !important;
            height: auto !important;
            font-weight: 700 !important;
            font-size: 0.88rem !important;
            flex: 1 1 120px !important;
            display: flex !important;
            align-items: center !important;
            justify-content: center !important;
            color: #334155 !important;
            background: transparent !important;
            border: 1px solid transparent !important;
            box-shadow: none !important;
            transition: all 0.16s ease !important;
            cursor: pointer !important;
        }}
        [role="tab"] p,
        [role="tab"] div,
        [role="tab"] span,
        [data-testid="stTab"] p {{
            color: #334155 !important;
            font-weight: 700 !important;
            font-size: 0.88rem !important;
            margin: 0 !important;
        }}
        [role="tab"]:hover,
        [data-testid="stTab"]:hover {{
            background: #FFFFFF !important;
            border-color: #CBD5E1 !important;
        }}
        [role="tab"][aria-selected="true"],
        [data-testid="stTab"][aria-selected="true"],
        [data-testid="stTab"][data-selected="true"] {{
            background: #FFFFFF !important;
            color: #0F172A !important;
            border: 1px solid #CBD5E1 !important;
            box-shadow: 0 1px 3px rgba(15, 23, 42, 0.08) !important;
        }}
        [role="tab"][aria-selected="true"] p,
        [role="tab"][aria-selected="true"] div,
        [role="tab"][aria-selected="true"] span,
        [data-testid="stTab"][aria-selected="true"] p,
        [data-testid="stTab"][data-selected="true"] p {{
            color: #0F172A !important;
            font-weight: 800 !important;
        }}
        div[data-baseweb="tab-highlight"],
        div[data-baseweb="tab-border"],
        [data-testid="stTab"] .react-aria-SelectionIndicator,
        .react-aria-SelectionIndicator {{
            display: none !important;
        }}
        @media (max-width: 640px) {{
            [role="tab"],
            [data-testid="stTab"] {{
                flex: 1 1 44% !important;
                padding: 9px 10px !important;
                font-size: 0.88rem !important;
            }}
            [role="tab"] p,
            [data-testid="stTab"] p {{
                font-size: 0.88rem !important;
            }}
        }}

        /* ==============================================================
           동별 요약 및 전체 합계 (연한 파스텔 4톤: 페리윙클·샌드·민트틸·세이지)
           ============================================================== */
        .subtotal-card {{
            background: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 10px;
            padding: 14px 16px 12px 16px;
            margin: 4px 0 14px 0;
            box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06);
        }}
        .subtotal-header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 8px;
            font-size: 0.96rem;
            font-weight: 800;
            color: #0F172A;
            margin-bottom: 10px;
            padding-bottom: 8px;
            border-bottom: 1px solid #E2E8F0;
        }}
        .fin-strip {{
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 10px;
            margin-bottom: 14px;
        }}
        @media (min-width: 720px) {{
            .fin-strip {{
                grid-template-columns: repeat(4, minmax(0, 1fr));
            }}
        }}
        .fin-box {{
            background: var(--fin-bg, #f4f6fb);
            border: 1px solid var(--fin-bd, #dbe2ef);
            border-top: 3.5px solid var(--fin-top, #6366f1);
            border-radius: 12px;
            padding: 10px 12px;
            min-width: 0;
        }}
        .fin-k {{
            font-size: 0.81rem;
            font-weight: 700;
            color: #334155;
        }}
        .fin-v {{
            font-size: 1.2rem;
            font-weight: 900;
            color: #111827;
            margin-top: 3px;
            line-height: 1.2;
        }}
        .fin-sub {{
            font-size: 0.77rem;
            font-weight: 600;
            color: #334155;
            margin-top: 3px;
        }}
        .subtotal-table {{
            width: 100%;
            border-collapse: collapse;
            table-layout: fixed;
            font-size: 0.82rem;
            color: #111827;
        }}
        @media (min-width: 900px) {{
            .subtotal-table {{
                font-size: 0.92rem;
            }}
        }}
        .subtotal-table th {{
            background: #e9eff7;
            color: #1e293b;
            font-weight: 800;
            padding: 9px 4px;
            text-align: center;
            border-bottom: 2px solid #c7d4e6;
            line-height: 1.25;
        }}
        .subtotal-table th:first-child {{ border-radius: 9px 0 0 0; }}
        .subtotal-table th:last-child {{ border-radius: 0 9px 0 0; }}
        .subtotal-table td {{
            padding: 9px 4px;
            text-align: center;
            border-bottom: 1px solid #e2e8f0;
            vertical-align: middle;
            line-height: 1.35;
            font-weight: 700;
            color: #111827;
            word-break: break-word;
        }}
        .subtotal-table tr.tot-row td {{
            background: #faf6ed;
            border-top: 1.5px solid #dfc896;
            border-bottom: none;
            font-weight: 900;
        }}
        .sub-cap {{
            display: block;
            font-size: 0.74rem;
            color: #334155;
            font-weight: 600;
            margin-top: 1px;
        }}

        /* ==============================================================
           핵심 관리 요약 카드 4개 (산뜻한 연파스텔 4컬러 하모니)
           ============================================================== */
        .kpi-grid {{
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 10px;
            margin: 6px 0 16px 0;
        }}
        @media (min-width: 720px) {{
            .kpi-grid {{
                grid-template-columns: repeat(4, minmax(0, 1fr));
            }}
        }}
        .kpi-card {{
            background: #FFFFFF;
            border-radius: 10px;
            padding: 12px 14px;
            border: 1px solid #E2E8F0;
            border-left: 3px solid var(--accent, #1E293B);
            box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06);
            min-width: 0;
        }}
        .kpi-label {{
            font-size: 0.8rem;
            font-weight: 700;
            color: #334155;
            margin-bottom: 3px;
        }}
        .kpi-value {{
            font-size: 1.3rem;
            font-weight: 800;
            color: #0F172A;
            line-height: 1.2;
        }}
        .kpi-sub {{
            font-size: 0.77rem;
            font-weight: 600;
            color: #334155;
            margin-top: 3px;
            line-height: 1.35;
        }}

        /* ==============================================================
           호실 카드 (선명한 잉크 대비 · 정돈된 여백)
           ============================================================== */
        .unit-card {{
            background: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-left: 3px solid var(--card-accent, #1E293B);
            border-radius: 10px;
            padding: 13px 15px;
            margin-bottom: 8px;
            box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06);
        }}
        .unit-head {{
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            gap: 8px;
            flex-wrap: wrap;
            margin-bottom: 9px;
        }}
        .unit-title {{
            font-size: 1.1rem;
            font-weight: 900;
            color: #0b1220;
            line-height: 1.3;
        }}
        .unit-tenant {{
            font-weight: 700;
            color: #1e293b;
            margin-left: 5px;
        }}
        .pill-row {{
            display: flex;
            flex-wrap: wrap;
            gap: 5px;
        }}
        .pill {{
            display: inline-flex;
            align-items: center;
            padding: 3px 9px;
            border-radius: 999px;
            font-size: 0.76rem;
            font-weight: 800;
            line-height: 1.35;
            white-space: nowrap;
        }}
        .pill-paid {{ background: #dcfce7; color: #065f46; border: 1px solid #86efac; }}
        .pill-unpaid {{ background: #fee2e2; color: #991b1b; border: 1px solid #fca5a5; }}
        .pill-vacant {{ background: #e2e8f0; color: #1e293b; border: 1px solid #cbd5e1; }}
        .pill-exp-red {{ background: #ffedd5; color: #9a3412; border: 1px solid #fdba74; }}
        .pill-exp-ext {{ background: #ecfdf5; color: #047857; border: 1px solid #6ee7b7; }}
        .pill-exp-ok {{ background: #f1f5f9; color: #1e293b; border: 1px solid #cbd5e1; }}
        .pill-check {{ background: #fef2f2; color: #b91c1c; border: 1px solid #fca5a5; }}
        .pill-rep-done {{ background: #dbeafe; color: #1e3a8a; border: 1px solid #93c5fd; }}
        .pill-rep-miss {{ background: #fef3c7; color: #92400e; border: 1px solid #fcd34d; }}
        .pill-rep-na {{ background: #f1f5f9; color: #334155; border: 1px solid #cbd5e1; }}

        .unit-meta-grid {{
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 7px 10px;
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-radius: 10px;
            padding: 10px 11px;
            font-size: 0.88rem;
            color: #0b1220;
        }}
        .unit-meta-item {{
            min-width: 0;
            word-break: keep-all;
        }}
        .unit-meta-k {{
            font-size: 0.76rem;
            font-weight: 700;
            color: #334155;
            display: block;
            margin-bottom: 1px;
        }}
        .unit-meta-v {{
            font-weight: 800;
            color: #0b1220;
        }}
        .unit-note {{
            margin-top: 8px;
            padding: 7px 10px;
            background: #fffbeb;
            border: 1px solid #f59e0b;
            border-radius: 8px;
            font-size: 0.82rem;
            font-weight: 600;
            color: #78350f;
            word-break: break-word;
        }}
        .quick-link-row {{
            display: flex;
            flex-wrap: wrap;
            gap: 7px;
            margin-top: 9px;
        }}
        .qlink {{
            display: inline-flex;
            align-items: center;
            gap: 4px;
            padding: 6px 12px;
            border-radius: 9px;
            font-size: 0.84rem;
            font-weight: 800;
            text-decoration: none !important;
            border: 1.5px solid #94a3b8;
            background: #ffffff;
            color: #0b1220 !important;
        }}
        .qlink-call {{ background: #eff6ff; border-color: #60a5fa; color: #1e3a8a !important; }}
        .qlink-sms {{ background: #ecfdf5; border-color: #34d399; color: #065f46 !important; }}

        /* 법령 상세 박스 */
        .law-detail-box {{
            background: #ffffff;
            border: 1.5px solid #cbd5e1;
            border-radius: 12px;
            padding: 15px;
            font-size: 0.94rem;
            line-height: 1.7;
            color: #0b1220;
            overflow-wrap: break-word;
        }}

        /* ==============================================================
           전용 풀폭 뷰 (전체 39가구 통합표 · 새 호실 계약 추가)
           ============================================================== */
        .view-banner {{
            background: linear-gradient(135deg, #f2f5ff 0%, #eef9f8 100%);
            border: 1.5px solid #c7d6f5;
            border-radius: 16px;
            padding: 15px 18px;
            margin-bottom: 14px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 10px;
        }}
        .view-banner-title {{
            font-size: 1.18rem;
            font-weight: 900;
            color: #111827;
            margin: 0;
        }}
        .view-banner-sub {{
            font-size: 0.84rem;
            font-weight: 600;
            color: #334155;
            margin-top: 2px;
        }}
        .full-table-wrap {{
            background: #ffffff;
            border: 1.5px solid #d8dee9;
            border-radius: 16px;
            padding: 10px;
            box-shadow: 0 4px 14px rgba(15, 23, 42, 0.05);
            overflow-x: auto;
            -webkit-overflow-scrolling: touch;
            touch-action: pinch-zoom pan-x pan-y !important;
        }}
        .luxury-table {{
            width: 100%;
            min-width: 860px;
            border-collapse: collapse;
            font-size: 0.86rem;
            color: #111827;
        }}
        .luxury-table th {{
            background: #e9eff7;
            color: #1e293b;
            font-weight: 800;
            padding: 10px 8px;
            text-align: center;
            border-bottom: 2px solid #c7d4e6;
            white-space: nowrap;
            position: sticky;
            top: 0;
            z-index: 2;
        }}
        .luxury-table td {{
            padding: 9px 8px;
            border-bottom: 1px solid #e5e9f0;
            text-align: center;
            font-weight: 600;
            color: #111827;
            white-space: nowrap;
        }}
        .luxury-table tbody tr:nth-child(even) {{
            background: #f9fafc;
        }}
        .luxury-table tbody tr:hover {{
            background: #f1f5ff;
        }}
        .luxury-table td.num {{
            text-align: right;
            font-variant-numeric: tabular-nums;
            font-weight: 700;
        }}
        .luxury-table td.note-col {{
            text-align: left;
            white-space: normal;
            min-width: 150px;
            max-width: 240px;
            font-size: 0.8rem;
            color: #334155;
        }}
        .luxury-table tfoot td {{
            background: #faf6ed;
            border-top: 2px solid #dfc896;
            font-weight: 900;
            padding: 10px 8px;
            color: #111827;
        }}
        .form-card-shell {{
            background: #ffffff;
            border: 1.5px solid #d8dee9;
            border-radius: 16px;
            padding: 18px 20px;
            box-shadow: 0 4px 16px rgba(15, 23, 42, 0.05);
        }}
        .form-sec-title {{
            font-size: 0.86rem;
            font-weight: 800;
            color: #0F172A;
            background: #F8FAFC;
            border: 1px solid #E2E8F0;
            border-left: 3px solid #1E293B;
            padding: 6px 11px;
            border-radius: 6px;
            margin: 10px 0 8px 0;
        }}
    </style>
    """,
    unsafe_allow_html=True,
)

# ==============================================================================
# 3. 좌측 사이드바 (단일 일원화 네비게이션 · 주메뉴 드롭다운 · 2020~2045+ 장기 기준연월)
# ==============================================================================
sel_year = int(st.session_state["sel_year"])
sel_month = int(st.session_state["sel_month"])
active_script_url = get_active_apps_script_url()
last_sync_at = db.get_setting("last_sync_at", "")
last_sync_dir = db.get_setting("last_sync_dir", "")

# 하위 호환: 이전 sidebar_view로 넘어온 경우 current_page 동기화
if st.session_state.get("sidebar_view") == "renewal" and st.session_state.get("current_page") != "renewal":
    st.session_state["current_page"] = "renewal"
    st.session_state["sidebar_view"] = "main"

cur_page = st.session_state.get("current_page", "총괄 대시보드")
if cur_page == "dashboard":
    cur_page = "총괄 대시보드"
    st.session_state["current_page"] = "총괄 대시보드"
cur_fs = st.session_state.get("fullscreen_ref")


def _go_page(page_key: str) -> None:
    prev_page = st.session_state.get("current_page", "총괄 대시보드")
    target = "총괄 대시보드" if page_key in ("dashboard", "총괄 대시보드") else page_key
    if target == "제미나이 AI 질의응답" and prev_page != "제미나이 AI 질의응답":
        st.session_state["ai_qa_pending_select"] = "__NEW_QA__"
        st.session_state.pop("ai_qa_last_error", None)
    st.session_state["fullscreen_ref"] = None
    st.session_state["active_dialog"] = None
    st.session_state["current_page"] = target
    st.session_state["sidebar_view"] = target if target in ("table", "add", "renewal") else "main"
    st.rerun()


def _is_active(page_key: str) -> bool:
    target = "총괄 대시보드" if page_key in ("dashboard", "총괄 대시보드") else page_key
    return (not cur_fs) and (cur_page == target)


with st.sidebar:
    st.markdown(
        '<div class="sb-brand-card">'
        '<div class="sb-brand-eyebrow">HOEGI ASSET ERP</div>'
        '<div class="sb-brand-title">회기동 자산관리 메뉴</div>'
        '</div>',
        unsafe_allow_html=True,
    )

    # 1) 최상단 배치: 기준 연·월 및 시트 연동 (2020년 ~ max(2045, 현재연도+20) 동적 확장)
    st.markdown('<div class="sb-sub-label" style="margin-top:2px !important;">기준 연·월 및 시트 연동</div>', unsafe_allow_html=True)
    max_dyn_year = max(2045, today.year + 20)
    year_opts = list(range(2020, max_dyn_year + 1))
    if sel_year not in year_opts:
        year_opts.append(sel_year)
        year_opts.sort()

    sb_y, sb_m = st.columns(2)
    with sb_y:
        new_year = st.selectbox(
            "연도",
            year_opts,
            index=year_opts.index(sel_year),
            format_func=lambda y: f"{y}년",
            label_visibility="collapsed",
        )
        if new_year != sel_year:
            st.session_state["sel_year"] = int(new_year)
            st.rerun()
    with sb_m:
        month_opts = list(range(1, 13))
        new_month = st.selectbox(
            "월",
            month_opts,
            index=month_opts.index(sel_month),
            format_func=lambda m: f"{m}월",
            label_visibility="collapsed",
        )
        if new_month != sel_month:
            st.session_state["sel_month"] = int(new_month)
            st.rerun()

    mv_l, mv_r = st.columns(2)
    with mv_l:
        if st.button("◀ 이전 달", use_container_width=True, key="sb_prev_m"):
            ny, nm = (sel_year - 1, 12) if sel_month == 1 else (sel_year, sel_month - 1)
            if ny >= 2020:
                st.session_state["sel_year"] = ny
                st.session_state["sel_month"] = nm
                st.rerun()
    with mv_r:
        if st.button("다음 달 ▶", use_container_width=True, key="sb_next_m"):
            ny, nm = (sel_year + 1, 1) if sel_month == 12 else (sel_year, sel_month + 1)
            if ny <= max_dyn_year:
                st.session_state["sel_year"] = ny
                st.session_state["sel_month"] = nm
                st.rerun()

    if active_script_url and last_sync_at:
        st.caption(f"시트 연동: {last_sync_at[5:16]} ({last_sync_dir})")
    elif active_script_url:
        st.caption("시트 연결됨 (동기화 대기)")
    else:
        st.caption("내장 DB 사용중")

    if st.button("구글 시트 저장", type="primary", use_container_width=True, key="sb_push"):
        if not active_script_url:
            st.warning("먼저 [설정·연동]에서 웹앱 URL을 연결해 주세요.")
        else:
            with st.spinner("구글 시트 저장 중..."):
                ok, msg = sync_mod.push_to_google_sheet(active_script_url, sel_year, sel_month)
            st.cache_data.clear()
            if ok:
                st.session_state["main_flash_msg"] = msg
                st.rerun()
            else:
                st.error(msg)

    sy_l, sy_r = st.columns(2)
    with sy_l:
        if st.button("새로고침", use_container_width=True, key="sb_pull"):
            if not active_script_url:
                st.warning("먼저 [설정·연동]에서 웹앱 URL을 연결해 주세요.")
            else:
                with st.spinner("불러오는 중..."):
                    ok, msg = sync_mod.pull_from_google_sheet(active_script_url, sel_year, sel_month)
                st.cache_data.clear()
                _clear_broker_form_state()
                if ok:
                    st.session_state["main_flash_msg"] = msg
                    st.rerun()
                else:
                    st.error(msg)
    with sy_r:
        if st.button(
            "설정·연동",
            type="primary" if _is_active("settings") else "secondary",
            use_container_width=True,
            key="nav_pg_settings",
        ):
            _go_page("settings")

    st.divider()

    # 2) 총괄 대시보드 (단독 버튼)
    if st.button(
        "총괄 대시보드",
        type="primary" if _is_active("총괄 대시보드") else "secondary",
        use_container_width=True,
        key="nav_pg_dashboard",
    ):
        _go_page("총괄 대시보드")

    # 2-1) 대형 멀티컬러 메뉴 버튼: 제미나이 AI 질의응답 (좌측 컬러 스파클 아이콘은 CSS ::before 적용)
    with st.container(key="sb_btn_gemini_qa"):
        if st.button(
            "제미나이 AI 질의응답",
            type="primary" if _is_active("제미나이 AI 질의응답") else "secondary",
            use_container_width=True,
            key="nav_pg_ai_qa",
        ):
            _go_page("제미나이 AI 질의응답")

    # 3) 주메뉴 드롭다운: 임대·계약 관리
    lease_pages = {"table", "units", "renewal", "add", "recent_contracts"}
    with st.expander("임대·계약 관리", expanded=(cur_page in lease_pages or cur_page == "총괄 대시보드")):
        for pk, plbl in [
            ("table", "전체 39가구 통합 표"),
            ("units", "호실·수납 상세 관리"),
            ("renewal", "재계약·연장 누적 관리"),
            ("add", "새 호실·계약 추가"),
            ("recent_contracts", "최근 재계약 / 신규계약 조회"),
        ]:
            if st.button(
                plbl,
                type="primary" if _is_active(pk) else "secondary",
                use_container_width=True,
                key=f"nav_pg_{pk}",
            ):
                _go_page(pk)

    # 4) 주메뉴 드롭다운: 카톡방·현장 관리
    field_pages = {"kakao_progress", "kakao_upload", "repairs"}
    with st.expander("카톡방·현장 관리", expanded=(cur_page in field_pages)):
        for pk, plbl in [
            ("kakao_progress", "카톡방 진행·완료 현황"),
            ("kakao_upload", "카톡방 대화 업로드 (AI 연계)"),
            ("repairs", "수리·보수 및 정산 내역"),
        ]:
            if st.button(
                plbl,
                type="primary" if _is_active(pk) else "secondary",
                use_container_width=True,
                key=f"nav_pg_{pk}",
            ):
                _go_page(pk)

    # 5) 주메뉴 드롭다운: 일정·법령 지원
    support_pages = {"google_calendar", "calendar", "law"}
    with st.expander("일정·법령 지원", expanded=(cur_page in support_pages)):
        for pk, plbl in [
            ("google_calendar", "📅 구글 캘린더 전체화면"),
            ("calendar", "만기·재계약 일정 캘린더"),
            ("law", "임대차 법령·판례 조회"),
        ]:
            if st.button(
                plbl,
                type="primary" if _is_active(pk) else "secondary",
                use_container_width=True,
                key=f"nav_pg_{pk}",
            ):
                _go_page(pk)

    # 6) 기존 중개업소 · 매물 바로가기 & 실무 기준표 (100% 유지)
    with st.expander("중개업소 · 매물 · 기준표", expanded=False):
        primary_brokers = load_primary_brokers_cached(active_script_url)

        def _broker_help(b: Dict[str, str]) -> str:
            parts = [p for p in [b.get("name"), b.get("manager"), b.get("phone"), b.get("note")] if p]
            return " · ".join(parts) if parts else ""

        st.markdown('<div class="sb-sub-label">주력 중개업소 · 네이버 매물</div>', unsafe_allow_html=True)
        with st.container(key="sb_grp_brokers"):
            b_r1_l, b_r1_r = st.columns(2)
            with b_r1_l:
                b0 = primary_brokers[0]
                st.link_button(b0["label"], b0["url"], help=_broker_help(b0) or None, use_container_width=True)
            with b_r1_r:
                b1 = primary_brokers[1]
                st.link_button(b1["label"], b1["url"], help=_broker_help(b1) or None, use_container_width=True)

            b_r2_l, b_r2_r = st.columns(2)
            with b_r2_l:
                b2 = primary_brokers[2]
                st.link_button(b2["label"], b2["url"], help=_broker_help(b2) or None, use_container_width=True)
            with b_r2_r:
                b3 = primary_brokers[3]
                st.link_button(b3["label"], b3["url"], help=_broker_help(b3) or None, use_container_width=True)

        st.markdown('<div class="sb-sub-label">매물 · 실거래 조회</div>', unsafe_allow_html=True)
        with st.container(key="sb_grp_naver"):
            st.link_button(
                "네이버 부동산 (회기동 매물)",
                "https://new.land.naver.com/houses?ms=2AN6rz,3zkJzL,17&a=VL:DDDGG:JWJT:SGJT:HOJT&b=B1:B2&e=RETAIL",
                use_container_width=True,
            )
        with st.container(key="sb_grp_seoul"):
            st.link_button(
                "서울시부동산정보광장",
                "https://land.seoul.go.kr/land/broker/brokerInfo.do",
                use_container_width=True,
            )

        st.markdown('<div class="sb-sub-label">임대 실무 기준표</div>', unsafe_allow_html=True)
        ref_c1, ref_c2 = st.columns(2)
        with ref_c1:
            if st.button(
                "요율표",
                type="primary" if st.session_state.get("fullscreen_ref") == "brokerage_fee" else "secondary",
                use_container_width=True,
                key="sb_ref_brokerage",
            ):
                st.session_state["fullscreen_ref"] = "brokerage_fee"
                st.rerun()
        with ref_c2:
            if st.button(
                "소액임차인",
                type="primary" if st.session_state.get("fullscreen_ref") == "small_tenant" else "secondary",
                use_container_width=True,
                key="sb_ref_small_tenant",
            ):
                st.session_state["fullscreen_ref"] = "small_tenant"
                st.rerun()

    st.markdown('<div class="sb-sub-label">화면 글씨 크기</div>', unsafe_allow_html=True)
    f_opts = ["보통", "크게", "아주 크게"]
    cur_f = st.session_state["font_mode"] if st.session_state["font_mode"] in f_opts else "크게"
    new_f = st.radio("글씨 크기", f_opts, index=f_opts.index(cur_f), horizontal=True, label_visibility="collapsed")
    if new_f != st.session_state["font_mode"]:
        st.session_state["font_mode"] = new_f
        db.set_setting("font_scale", new_f)
        st.rerun()

# 데이터 로드 (사이드바 연/월 반영 · 장기 운영 캐시 유지)
sel_year = int(st.session_state["sel_year"])
sel_month = int(st.session_state["sel_month"])
if active_script_url:
    hydrate_sheet_once_per_boot(active_script_url, sel_year, sel_month)
    hydrate_renewals_cached(active_script_url)
    hydrate_ai_qa_cached(active_script_url)
units = db.get_contracts_with_status(sel_year, sel_month)
metrics = db.compute_dashboard_metrics(units)
expiring_90_units = renewals_mod.get_expiring_units_90d(units)
kakao_progress_groups = kakao_mod.get_kakao_progress_room_groups(units)
kp_ongoing_cnt = sum(1 for g in kakao_progress_groups if not g["is_done"])
kp_done_cnt = sum(1 for g in kakao_progress_groups if g["is_done"])
common_unsettled_repairs = db.list_common_or_unsettled_repairs()
unsettled_repairs_cnt = sum(
    1 for r in common_unsettled_repairs if str(r.get("settlement_status") or "정산완료") in ("영수증대기", "정산예정")
)
ongoing_kakao_items = kakao_mod.get_ongoing_kakao_items(units)

with st.sidebar:
    csv_bytes_sb = sync_mod.export_units_to_csv_bytes(units, sel_year, sel_month)
    st.download_button(
        "전체 39가구 CSV 백업",
        data=csv_bytes_sb,
        file_name=f"회기동_임대관리_{sel_year}{sel_month:02d}_{today.strftime('%Y%m%d')}.csv",
        mime="text/csv",
        use_container_width=True,
    )
    st.caption("스마트폰은 두 손가락 확대·축소 지원")

# ==============================================================================
# 4. 중앙 정렬 모던·럭셔리 메인 타이틀 배너 (본문 중복 메뉴 완전 제거)
# ==============================================================================
fullscreen_ref = st.session_state.get("fullscreen_ref")
current_page = st.session_state.get("current_page", "총괄 대시보드")
if current_page == "dashboard":
    current_page = "총괄 대시보드"

if active_script_url and last_sync_at:
    sync_capsule_txt = f"구글 시트 연동완료 ({last_sync_at[5:16]})"
elif active_script_url:
    sync_capsule_txt = "구글 시트 연결됨"
else:
    sync_capsule_txt = "내장 DB 운영중"

st.markdown(
    f'<div class="luxury-hero-banner">'
    f'<div class="luxury-hero-eyebrow">HOEGI ASSET MANAGEMENT · 39 UNITS</div>'
    f'<div class="luxury-hero-title">회기동 39가구 임대관리</div>'
    f'<div class="luxury-hero-capsule">'
    f'<span class="cap-gold">{sel_year}년 {sel_month}월 기준</span>'
    f'<span class="cap-sep">·</span>보증금 <span class="cap-gold">{db.format_eok(metrics["total_deposit"])}</span>'
    f'<span class="cap-sep">·</span>{html_lib.escape(sync_capsule_txt)}'
    f'</div>'
    f'</div>',
    unsafe_allow_html=True,
)

# ==============================================================================
# 5. 전체화면 참고 안내 · 상시 '진행 중 현황 팝업' · 하위화면 고정 복귀 바
# ==============================================================================
if fullscreen_ref == "brokerage_fee":
    refs_mod.render_brokerage_fee_fullscreen()
    st.stop()
elif fullscreen_ref == "small_tenant":
    refs_mod.render_small_tenant_fullscreen()
    st.stop()

# 첫 접속 시 진행 중인 카톡방 연계 건이 1건 이상 있으면 세션당 1회 자동 팝업
if (
    ongoing_kakao_items
    and not st.session_state.get("ongoing_kakao_auto_shown", False)
    and st.session_state.get("active_dialog") is None
):
    st.session_state["ongoing_kakao_auto_shown"] = True
    st.session_state["active_dialog"] = "ongoing_kakao"

# 메인 헤더 바로 아래 상시 유틸리티 바:
# - 주요 5개 화면(총괄 대시보드·통합표·재계약·카톡현황·수리보수): [🖨️ A4 인쇄 미리보기] 포함
# - 하위 화면: [← 처음화면(총괄 대시보드)으로 돌아가기] + (해당 시 A4 인쇄) + [🔔 진행 중 현황 팝업 (N건)]
# - 총괄 대시보드: [📅 구글 캘린더 일정관리] + [🖨️ A4 인쇄 미리보기] + [🔔 진행 중 현황 팝업 (N건)]
is_printable_page = current_page in print_mod.PRINTABLE_PAGES

if current_page != "총괄 대시보드":
    if is_printable_page:
        ub_l, ub_m, ub_r = st.columns([1.35, 0.9, 0.95])
    else:
        ub_l, ub_r = st.columns([1.45, 1.0])
        ub_m = None

    with ub_l:
        if st.button(
            "← 처음화면(총괄 대시보드)으로 돌아가기",
            type="secondary",
            use_container_width=True,
            key="fixed_back_home_btn",
        ):
            st.session_state["current_page"] = "총괄 대시보드"
            st.session_state["sidebar_view"] = "main"
            st.session_state["fullscreen_ref"] = None
            st.rerun()
    if ub_m is not None:
        with ub_m:
            with st.container(key="a4_print_btn_wrap"):
                if st.button(
                    "🖨️ A4 인쇄 미리보기",
                    type="secondary",
                    use_container_width=True,
                    key=f"open_a4_preview_{current_page}",
                ):
                    st.session_state["active_dialog"] = "a4_print_preview"
                    st.rerun()
    with ub_r:
        if st.button(
            f"🔔 진행 중 현황 팝업 ({len(ongoing_kakao_items)}건)",
            type="primary" if ongoing_kakao_items else "secondary",
            use_container_width=True,
            key="sub_open_ongoing_dlg",
        ):
            st.session_state["active_dialog"] = "ongoing_kakao"
            st.rerun()
else:
    all_scheds_cnt = len(db.list_schedules())
    st.caption(
        f"진행 중 현장·카톡 {len(ongoing_kakao_items)}건 · 등록 일정 {all_scheds_cnt}건 · "
        "아래 버튼으로 구글 캘린더·A4 인쇄·진행 현황 팝업을 바로 열 수 있습니다."
    )
    dh_l, dh_m, dh_r = st.columns([1.0, 1.0, 1.0])
    with dh_l:
        with st.container(key="home_gcal_btn_wrap"):
            if st.button(
                "📅 구글 캘린더 일정관리",
                type="secondary",
                use_container_width=True,
                key="home_open_gcal_btn",
            ):
                _go_page("google_calendar")
    with dh_m:
        with st.container(key="a4_print_btn_wrap"):
            if st.button(
                "🖨️ A4 인쇄 미리보기",
                type="secondary",
                use_container_width=True,
                key="open_a4_preview_dashboard",
            ):
                st.session_state["active_dialog"] = "a4_print_preview"
                st.rerun()
    with dh_r:
        if st.button(
            f"🔔 진행 중 현황 팝업 ({len(ongoing_kakao_items)}건)",
            type="primary" if ongoing_kakao_items else "secondary",
            use_container_width=True,
            key="home_open_ongoing_dlg",
        ):
            st.session_state["active_dialog"] = "ongoing_kakao"
            st.rerun()

# 단일 모달 디스패치
if st.session_state.get("active_dialog") == "ongoing_kakao":
    st.session_state["active_dialog"] = None
    kakao_mod.show_ongoing_kakao_popup(
        units=units,
        active_script_url=active_script_url,
        clear_caches_fn=_clear_broker_form_state,
    )
elif st.session_state.get("active_dialog") == "a4_print_preview":
    st.session_state["active_dialog"] = None
    print_mod.show_a4_print_preview_dialog(
        page_key=current_page,
        units=units,
        metrics=metrics,
        sel_year=sel_year,
        sel_month=sel_month,
    )

_m_flash = st.session_state.pop("main_flash_msg", "")
if _m_flash:
    st.success(_m_flash)

# ==============================================================================
# 6. 전용 전체화면 라우터 (current_page 기반 단일 페이지 전환)
# ==============================================================================
if current_page == "제미나이 AI 질의응답":
    ai_qa_mod.render_ai_qa_page(
        units=units,
        metrics=metrics,
        sel_year=sel_year,
        sel_month=sel_month,
        active_script_url=active_script_url,
        clear_caches_fn=_clear_broker_form_state,
    )
    st.stop()

elif current_page == "renewal":
    renewals_mod.render_renewal_management_view(
        units=units,
        sel_year=sel_year,
        sel_month=sel_month,
        active_script_url=active_script_url,
        clear_caches_fn=_clear_broker_form_state,
    )
    st.stop()

elif current_page == "recent_contracts":
    renewals_mod.render_recent_contracts_page(units, active_script_url)
    st.stop()

elif current_page == "kakao_progress":
    kakao_mod.render_kakao_progress_page(
        units=units,
        active_script_url=active_script_url,
        clear_caches_fn=_clear_broker_form_state,
        in_dialog=False,
    )
    st.stop()

elif current_page == "kakao_upload":
    kakao_mod.render_kakao_upload_page(
        units=units,
        sel_year=sel_year,
        sel_month=sel_month,
        active_script_url=active_script_url,
        clear_caches_fn=_clear_broker_form_state,
        in_dialog=False,
    )
    st.stop()

elif current_page == "table":
    st.markdown(
        f'<div class="page-sec-bar">'
        f'<span class="page-sec-title">전체 39가구 통합 표</span>'
        f'<span class="page-sec-sub">{sel_year}년 {sel_month}월 기준 · 좌우 스크롤 및 CSV 내려받기 지원</span>'
        f'</div>',
        unsafe_allow_html=True,
    )
    tb_c1, tb_c2, tb_c3 = st.columns([0.9, 1.0, 1.8])
    with tb_c1:
        t_dong = st.selectbox("동 선택", ["전체", "A동", "B동"], label_visibility="collapsed", key="tbl_dong_flt")
    with tb_c2:
        t_stat = st.selectbox(
            "상태 선택",
            ["전체", "완납", "미납", "2개월 만기", "신고 미완료"],
            label_visibility="collapsed",
            key="tbl_stat_flt",
        )
    with tb_c3:
        t_q = st.text_input("표 내 검색", placeholder="호실, 임차인명, 연락처, 비고 검색...", label_visibility="collapsed", key="tbl_q").strip()

    t_rows = []
    for u in units:
        if t_dong != "전체" and u["dong"] != t_dong:
            continue
        if t_stat == "완납" and not u["is_paid"]:
            continue
        elif t_stat == "미납" and not u["is_unpaid"]:
            continue
        elif t_stat == "2개월 만기" and not u["is_expiring_2m"]:
            continue
        elif t_stat == "신고 미완료" and not u["is_unreported"]:
            continue
        if t_q:
            hay = f"{u['room_label']} {u['tenant_name']} {u['phone']} {u['note']} {u['expiry_date']}".lower()
            if t_q.lower() not in hay:
                continue
        t_rows.append(u)

    dl_l, dl_r = st.columns([2.2, 1])
    with dl_l:
        st.caption(f"조회 결과: **{len(t_rows)}호실** (전체 {len(units)}호실 중)")
    with dl_r:
        st.download_button(
            "📥 엑셀(CSV) 내려받기",
            data=sync_mod.export_units_to_csv_bytes(t_rows or units, sel_year, sel_month),
            file_name=f"회기동_통합현황표_{sel_year}{sel_month:02d}_{today.strftime('%Y%m%d')}.csv",
            mime="text/csv",
            type="primary",
            use_container_width=True,
            key="tbl_dl_csv",
        )

    tot_dep = sum(db.parse_int_safe(u["deposit"]) for u in t_rows)
    tot_rent = sum(db.parse_int_safe(u["rent"]) for u in t_rows)
    tot_mfee = sum(db.parse_int_safe(u["maintenance_fee"]) for u in t_rows)
    tot_bill = sum(db.parse_int_safe(u["total_bill"]) for u in t_rows)
    tot_paid = sum(db.parse_int_safe(u["paid_amount"]) for u in t_rows if u["is_paid"])

    tr_list = []
    for u in t_rows:
        if u["is_vacant"]:
            st_pill = '<span class="pill pill-vacant">공실</span>'
        elif u["is_paid"]:
            st_pill = '<span class="pill pill-paid">완납</span>'
        else:
            st_pill = '<span class="pill pill-unpaid">미납</span>'

        if u["report_status"] == "완료":
            rp_pill = '<span class="pill pill-rep-done">완료</span>'
        elif u["report_status"] == "대상아님":
            rp_pill = '<span class="pill pill-rep-na">제외</span>'
        else:
            rp_pill = '<span class="pill pill-rep-miss">미완료</span>'

        exp_cls = ' style="color:#c2410c; font-weight:800;"' if u["is_expiring_2m"] else ""
        paid_disp = f"{u['paid_amount']:,}" if u["is_paid"] else "-"
        tr_list.append(
            "<tr>"
            f"<td><b>{html_lib.escape(u['room_label'])}</b></td>"
            f"<td>{html_lib.escape(u['occupancy_status'])}</td>"
            f"<td><b>{html_lib.escape(u['tenant_name'])}</b></td>"
            f"<td>{html_lib.escape(u['phone'] or '-')}</td>"
            f"<td class='num'>{u['deposit']:,}</td>"
            f"<td class='num'>{u['rent']:,}</td>"
            f"<td class='num'>{u['maintenance_fee']:,}</td>"
            f"<td class='num' style='color:#1e3a8a;'>{u['total_bill']:,}</td>"
            f"<td>{st_pill}</td>"
            f"<td class='num' style='color:#065f46;'>{paid_disp}</td>"
            f"<td>{html_lib.escape(u['start_date'] or '-')}</td>"
            f"<td{exp_cls}>{html_lib.escape(u['expiry_date'] or '-')}</td>"
            f"<td>{rp_pill}</td>"
            f"<td class='note-col'>{html_lib.escape(u['note'] or '-')}</td>"
            "</tr>"
        )

    table_html = (
        '<div class="full-table-wrap">'
        '<table class="luxury-table">'
        '<thead><tr>'
        '<th>호실</th><th>입주</th><th>임차인명</th><th>연락처</th>'
        '<th>보증금</th><th>월세</th><th>관리비</th><th>월 합계</th>'
        f'<th>{sel_month}월 수납</th><th>실수납액</th>'
        '<th>계약시작일</th><th>계약만기일</th><th>임대차신고</th><th>비고(민원·수선)</th>'
        '</tr></thead>'
        f'<tbody>{"".join(tr_list) if tr_list else "<tr><td colspan=14>조회된 호실이 없습니다.</td></tr>"}</tbody>'
        '<tfoot><tr>'
        f'<td colspan="4">합계 ({len(t_rows)}호실)</td>'
        f'<td class="num">{tot_dep:,}</td>'
        f'<td class="num">{tot_rent:,}</td>'
        f'<td class="num">{tot_mfee:,}</td>'
        f'<td class="num">{tot_bill:,}</td>'
        f'<td>완납 {sum(1 for u in t_rows if u["is_paid"])}호</td>'
        f'<td class="num" style="color:#065f46;">{tot_paid:,}</td>'
        '<td colspan="4">단위: 원</td>'
        '</tr></tfoot>'
        '</table>'
        '</div>'
    )
    st.markdown(table_html, unsafe_allow_html=True)
    st.stop()

elif current_page == "add":
    st.markdown(
        '<div class="page-sec-bar">'
        '<span class="page-sec-title">새 호실 · 임대차 계약 추가</span>'
        '<span class="page-sec-sub">신규 호실 또는 기존 호실의 새 계약을 등록하고 구글 시트에 즉시 반영합니다.</span>'
        '</div>',
        unsafe_allow_html=True,
    )
    pad_l, form_mid, pad_r = st.columns([0.2, 3.6, 0.2])
    with form_mid:
        with st.form("add_new_contract_full"):
            st.markdown('<div class="form-sec-title">① 호실 · 임차인 기본 정보</div>', unsafe_allow_html=True)
            a1, a2, a3 = st.columns(3)
            with a1:
                n_dong = st.selectbox("동 선택", ["A동", "B동", "기타"])
            with a2:
                n_room = st.text_input("호수", placeholder="예: 505")
            with a3:
                n_occ = st.selectbox("입주상태", ["입주", "공실"])

            a4, a5 = st.columns(2)
            with a4:
                n_tenant = st.text_input("임차인명", placeholder="홍길동 (공실이면 공실 입력)")
            with a5:
                n_phone = st.text_input("연락처", placeholder="010-0000-0000")

            st.markdown('<div class="form-sec-title">② 보증금 · 월세 · 관리비 (원 단위)</div>', unsafe_allow_html=True)
            b1, b2, b3 = st.columns(3)
            with b1:
                n_dep = st.number_input("보증금 (원)", min_value=0, step=1000000, value=10000000)
            with b2:
                n_rent = st.number_input("월세 (원)", min_value=0, step=10000, value=450000)
            with b3:
                n_mfee = st.number_input("관리비 (원)", min_value=0, step=10000, value=80000)

            st.markdown('<div class="form-sec-title">③ 계약기간 (달력 선택 2015~2050) · 주택임대차신고 · 비고</div>', unsafe_allow_html=True)
            c1, c2, c3 = st.columns(3)
            with c1:
                n_start_dt = st.date_input(
                    "계약시작일",
                    value=today,
                    min_value=DATE_PICKER_MIN,
                    max_value=DATE_PICKER_MAX,
                    format="YYYY-MM-DD",
                )
            with c2:
                try:
                    def_exp_dt = today.replace(year=today.year + 2) - datetime.timedelta(days=1)
                except ValueError:
                    def_exp_dt = today + datetime.timedelta(days=729)
                n_exp_dt = st.date_input(
                    "계약만기일",
                    value=def_exp_dt,
                    min_value=DATE_PICKER_MIN,
                    max_value=DATE_PICKER_MAX,
                    format="YYYY-MM-DD",
                )
            with c3:
                n_rep = st.selectbox("주택임대차신고여부", ["미완료", "완료", "대상아님"])

            n_note = st.text_area("비고 (특약 · 민원 · 수선이력)", height=85, placeholder="특약사항이나 메모를 입력하세요...")

            sub_c1, sub_c2 = st.columns([2, 1])
            with sub_c1:
                submitted = st.form_submit_button("신규 호실 계약 저장", type="primary", use_container_width=True)
            with sub_c2:
                auto_sync = st.checkbox("저장 시 구글 시트에도 자동 백업", value=bool(active_script_url))

            if submitted:
                if not n_room.strip():
                    st.error("호수를 입력해 주세요.")
                else:
                    eff_occ = "공실" if (n_occ == "공실" or not n_tenant.strip() or "공실" in n_tenant) else "입주"
                    db.upsert_contract(
                        {
                            "dong": n_dong,
                            "room": n_room.strip(),
                            "tenant_name": n_tenant.strip() or "공실",
                            "phone": n_phone.strip(),
                            "deposit": int(n_dep),
                            "rent": int(n_rent),
                            "maintenance_fee": int(n_mfee),
                            "start_date": n_start_dt.isoformat(),
                            "expiry_date": n_exp_dt.isoformat(),
                            "report_status": n_rep,
                            "occupancy_status": eff_occ,
                            "note": n_note.strip(),
                        }
                    )
                    if auto_sync and active_script_url:
                        ok_s, msg_s = sync_mod.push_to_google_sheet(active_script_url, sel_year, sel_month)
                        if ok_s:
                            st.session_state["main_flash_msg"] = f"{n_dong} {n_room.strip()}호 계약 저장 및 구글 시트 즉시 반영 완료!"
                        else:
                            st.session_state["main_flash_msg"] = f"{n_dong} {n_room.strip()}호 저장 완료 (시트 백업 주의: {msg_s})"
                    else:
                        st.session_state["main_flash_msg"] = f"{n_dong} {n_room.strip()}호 계약이 등록·갱신되었습니다!"
                    st.cache_data.clear()
                    _go_page("dashboard")
    st.stop()


def render_unit_card(u: Dict[str, Any]) -> None:
    cid = u["id"]
    if u["is_vacant"]:
        card_accent = "#94a3b8"
        pay_pill = '<span class="pill pill-vacant">공실</span>'
    elif u["is_paid"]:
        card_accent = "#16a34a"
        pdate_txt = f" ({u['payment_date'][5:]})" if u["payment_date"] else ""
        pay_pill = f'<span class="pill pill-paid">✅ 완납{html_lib.escape(pdate_txt)}</span>'
    else:
        card_accent = "#dc2626"
        pay_pill = '<span class="pill pill-unpaid">🔴 당월 미납</span>'

    if u["expiry_state"] == "extended" and not u["is_vacant"]:
        exp_pill = f'<span class="pill pill-exp-ext">{html_lib.escape(u["expiry_badge"])}</span>'
    elif u["expiry_state"] in ("expired", "soon") and not u["is_vacant"]:
        exp_pill = f'<span class="pill pill-exp-red">⏰ {html_lib.escape(u["expiry_badge"])}</span>'
    else:
        exp_pill = f'<span class="pill pill-exp-ok">📅 {html_lib.escape(u["expiry_badge"])}</span>'

    if u["report_status"] == "완료":
        rep_pill = '<span class="pill pill-rep-done">신고완료</span>'
    elif u["report_status"] == "대상아님":
        rep_pill = '<span class="pill pill-rep-na">신고제외</span>'
    else:
        rep_pill = '<span class="pill pill-rep-miss">신고미완료</span>'

    chk_pill = ""
    if u.get("needs_check"):
        chk_pill = f'<span class="pill pill-check" title="{html_lib.escape(str(u.get("needs_check_text") or ""))}">확인필요</span>'

    period_str = f"{u['start_date'] or '미입력'} ~ {u['expiry_date'] or '미입력'}"
    rent_str = (
        f"월 {db.format_manwon(u['rent'])} + 관 {db.format_manwon(u['maintenance_fee'])}"
        if u["rent"] > 0
        else f"전세 + 관 {db.format_manwon(u['maintenance_fee'])}"
    )
    note_html = ""
    note_parts = []
    if u.get("needs_check_text"):
        note_parts.append(f"[확인필요] {u['needs_check_text']}")
    if u["note"]:
        note_parts.append(f"메모: {u['note']}")
    if u["repair_count"] > 0:
        unsettled_txt = f" · 미정산 {u['unsettled_repair_count']}건" if u.get("unsettled_repair_count", 0) > 0 else ""
        note_parts.append(f"수리 {u['repair_count']}건{unsettled_txt} ({u['repair_summary']})")
    if note_parts:
        note_html = f'<div class="unit-note">{html_lib.escape(" | ".join(note_parts))}</div>'

    links_html = ""
    if u["phone"]:
        tel_href = make_tel_href(u["phone"])
        sms_body = (
            f"[회기동 관리안내] {u['room_label']} {u['tenant_name']}님, "
            f"{sel_year}년 {sel_month}월 임대료/관리비 합계 {db.format_won(u['total_bill'])} "
            f"납부 확인 부탁드립니다. 감사합니다."
        )
        sms_href = make_sms_href(u["phone"], sms_body)
        links_html = (
            f'<div class="quick-link-row">'
            f'<a class="qlink qlink-call" href="{tel_href}">📞 {html_lib.escape(u["phone"])}</a>'
            f'<a class="qlink qlink-sms" href="{sms_href}">💬 납부안내 문자</a>'
            f"</div>"
        )

    card_html = (
        f'<div class="unit-card" style="--card-accent:{card_accent};">'
        f'<div class="unit-head">'
        f'<div class="unit-title">{html_lib.escape(u["room_label"])}'
        f'<span class="unit-tenant">{html_lib.escape(u["tenant_name"])}</span></div>'
        f'<div class="pill-row">{pay_pill}{exp_pill}{rep_pill}{chk_pill}</div>'
        f'</div>'
        f'<div class="unit-meta-grid">'
        f'<div class="unit-meta-item"><span class="unit-meta-k">보증금</span>'
        f'<span class="unit-meta-v">{db.format_manwon(u["deposit"])}</span></div>'
        f'<div class="unit-meta-item"><span class="unit-meta-k">월 합계 ({db.format_won(u["total_bill"])})</span>'
        f'<span class="unit-meta-v">{html_lib.escape(rent_str)}</span></div>'
        f'<div class="unit-meta-item" style="grid-column: span 2;">'
        f'<span class="unit-meta-k">계약기간 (시작일 ~ 만기일)</span>'
        f'<span class="unit-meta-v">{html_lib.escape(period_str)}</span></div>'
        f'</div>'
        f'{note_html}'
        f'{links_html}'
        f'</div>'
    )
    st.markdown(card_html, unsafe_allow_html=True)

    act_c1, act_c2 = st.columns(2)
    with act_c1:
        if not u["is_vacant"]:
            if u["is_paid"]:
                if st.button("↩️ 미납으로", key=f"unpay_{cid}_{sel_year}_{sel_month}", use_container_width=True):
                    db.set_payment_status(cid, sel_year, sel_month, False)
                    st.rerun()
            else:
                if st.button("✅ 완납 처리", key=f"pay_{cid}_{sel_year}_{sel_month}", type="primary", use_container_width=True):
                    db.set_payment_status(cid, sel_year, sel_month, True)
                    st.rerun()
        else:
            st.button("공실 상태", key=f"vac_{cid}", disabled=True, use_container_width=True)

    with act_c2:
        if not u["is_vacant"] and u["report_status"] != "완료":
            if st.button("📋 신고 완료", key=f"rep_done_{cid}", use_container_width=True):
                db.upsert_contract({**u, "report_status": "완료"}, contract_id=cid)
                st.rerun()
        elif not u["is_vacant"]:
            if st.button("📋 신고 미완료", key=f"rep_undo_{cid}", use_container_width=True):
                db.upsert_contract({**u, "report_status": "미완료"}, contract_id=cid)
                st.rerun()
        else:
            st.button("신고 해당없음", key=f"rep_vac_{cid}", disabled=True, use_container_width=True)

    with st.expander(f"✏️ {u['room_label']} 상세 수정"):
        with st.form(f"edit_contract_{cid}"):
            ec1, ec2 = st.columns(2)
            with ec1:
                e_dong = st.text_input("동", value=u["dong"])
                e_tenant = st.text_input("임차인명", value=u["tenant_name"])
                e_occ = st.selectbox("입주상태", ["입주", "공실"], index=0 if u["occupancy_status"] == "입주" else 1)
                e_dep = st.number_input("보증금 (원)", min_value=0, step=1000000, value=int(u["deposit"]))
                e_start = st.text_input("계약시작일", value=u["start_date"], placeholder="YYYY-MM-DD")
            with ec2:
                e_room = st.text_input("호수", value=u["room"])
                e_phone = st.text_input("연락처", value=u["phone"], placeholder="010-0000-0000")
                e_rep_opts = ["미완료", "완료", "대상아님"]
                e_rep = st.selectbox(
                    "임대차신고여부",
                    e_rep_opts,
                    index=e_rep_opts.index(u["report_status"]) if u["report_status"] in e_rep_opts else 0,
                )
                e_rent = st.number_input("월세 (원)", min_value=0, step=10000, value=int(u["rent"]))
                e_exp = st.text_input("계약만기일", value=u["expiry_date"], placeholder="YYYY-MM-DD")

            e_mfee = st.number_input("관리비 (원)", min_value=0, step=10000, value=int(u["maintenance_fee"]))
            e_note = st.text_area("비고 (민원·수선이력·특약)", value=u["note"], height=75)
            e_sync_sheet = st.checkbox("저장 시 구글 시트에도 즉시 반영", value=bool(active_script_url))

            if st.form_submit_button("💾 변경사항 저장", type="primary", use_container_width=True):
                db.upsert_contract(
                    {
                        "dong": e_dong,
                        "room": e_room,
                        "tenant_name": e_tenant,
                        "phone": e_phone,
                        "deposit": int(e_dep),
                        "rent": int(e_rent),
                        "maintenance_fee": int(e_mfee),
                        "start_date": e_start.strip(),
                        "expiry_date": e_exp.strip(),
                        "report_status": e_rep,
                        "occupancy_status": e_occ,
                        "note": e_note.strip(),
                    },
                    contract_id=cid,
                )
                if e_sync_sheet and active_script_url:
                    ok_e, msg_e = sync_mod.push_to_google_sheet(active_script_url, sel_year, sel_month)
                    st.session_state["main_flash_msg"] = (
                        f"{e_dong} {e_room}호 수정 및 구글 시트 반영 완료!"
                        if ok_e
                        else f"{e_dong} {e_room}호 저장 완료 (시트 주의: {msg_e})"
                    )
                else:
                    st.session_state["main_flash_msg"] = f"{e_dong} {e_room}호 저장 완료!"
                st.cache_data.clear()
                st.rerun()

        if st.button(f"🔄 {u['room_label']} 재계약·연장 이력/등록 바로가기", key=f"go_rn_card_{cid}", use_container_width=True):
            st.session_state["renewal_selected_dong"] = u["dong"]
            st.session_state["renewal_selected_room"] = u["room"]
            st.session_state["current_page"] = "renewal"
            st.session_state["sidebar_view"] = "renewal"
            st.session_state["fullscreen_ref"] = None
            st.rerun()

        if st.button(f"🗑️ {u['room_label']} 삭제", key=f"del_c_{cid}"):
            st.session_state[f"confirm_del_{cid}"] = True
        if st.session_state.get(f"confirm_del_{cid}"):
            st.warning(f"정말 `{u['room_label']} ({u['tenant_name']})` 데이터를 삭제할까요?")
            dc1, dc2 = st.columns(2)
            with dc1:
                if st.button("예, 삭제", key=f"yes_del_{cid}", type="primary", use_container_width=True):
                    db.delete_contract(cid)
                    st.session_state.pop(f"confirm_del_{cid}", None)
                    st.rerun()
            with dc2:
                if st.button("취소", key=f"no_del_{cid}", use_container_width=True):
                    st.session_state.pop(f"confirm_del_{cid}", None)
                    st.rerun()


# ------------------------------------------------------------------------------
# PAGE 1: 총괄 대시보드 (전문가용 4단 압축 리디자인 — 핵심 재무 · 리스크 · 동별 총괄 · 현장 알림)
# ------------------------------------------------------------------------------
if current_page == "총괄 대시보드":
    # 1단: 핵심 재무 KPI 카드 (4열)
    st.markdown(
        f'<div class="exec-sec-label"><span>01 · 핵심 재무 총괄</span><span>{sel_year}년 {sel_month}월 기준</span></div>'
        '<div class="exec-kpi4">'
        '<div class="exec-card" style="--card-top:#0F2942;">'
        '<div class="exec-card-k">총 보증금 합계</div>'
        f'<div class="exec-card-v" style="color:#0F2942;">{db.format_eok(metrics["total_deposit"])}</div>'
        f'<div class="exec-card-sub">{db.format_won(metrics["total_deposit"])}</div>'
        '</div>'
        '<div class="exec-card" style="--card-top:#B45309;">'
        '<div class="exec-card-k">월 임대료(월세) 합계</div>'
        f'<div class="exec-card-v" style="color:#92400E;">{db.format_manwon(metrics["total_rent"])}</div>'
        f'<div class="exec-card-sub">{db.format_won(metrics["total_rent"])}</div>'
        '</div>'
        '<div class="exec-card" style="--card-top:#0F766E;">'
        '<div class="exec-card-k">월 관리비 합계</div>'
        f'<div class="exec-card-v" style="color:#115E59;">{db.format_manwon(metrics["total_maint"])}</div>'
        f'<div class="exec-card-sub">월 청구 합계 {db.format_manwon(metrics["expected_total"])}</div>'
        '</div>'
        '<div class="exec-card" style="--card-top:#047857;">'
        f'<div class="exec-card-k">{sel_month}월 수납 완료</div>'
        f'<div class="exec-card-v" style="color:#047857;">{db.format_manwon(metrics["paid_total"])}</div>'
        f'<div class="exec-card-sub">수납률 {metrics["collection_rate"]}% ({metrics["paid_count"]}/{metrics["occupied_count"]}호)</div>'
        '</div>'
        '</div>',
        unsafe_allow_html=True,
    )

    # 2단: 운영 리스크 지표 카드 (4열) + 각 전체화면 바로가기
    st.markdown('<div class="exec-sec-label"><span>02 · 운영 리스크 현황</span><span>항목 클릭 시 상세 전체화면 이동</span></div>', unsafe_allow_html=True)
    rk1, rk2, rk3, rk4 = st.columns(4)
    unp_color = "#DC2626" if metrics["unpaid_count"] > 0 else "#047857"
    with rk1:
        st.markdown(
            '<div class="exec-card" style="--card-top:#1D4ED8; margin-bottom:6px;">'
            '<div class="exec-card-k">입주 현황</div>'
            f'<div class="exec-card-v" style="color:#1E3A8A;">{metrics["occupied_count"]} / {metrics["total_count"]}호</div>'
            f'<div class="exec-card-sub">입주율 {metrics["occupancy_rate"]}% · 공실 {metrics["vacant_count"]}호</div>'
            '</div>',
            unsafe_allow_html=True,
        )
        if st.button("호실·수납 상세 →", key="dash_go_occ", use_container_width=True):
            st.session_state["unit_filter"] = "전체"
            _go_page("units")
    with rk2:
        st.markdown(
            f'<div class="exec-card" style="--card-top:{unp_color}; margin-bottom:6px;">'
            '<div class="exec-card-k">당월 미납 호실</div>'
            f'<div class="exec-card-v" style="color:{unp_color};">{metrics["unpaid_count"]}호</div>'
            f'<div class="exec-card-sub">미납 {db.format_manwon(metrics["unpaid_total"])} · 완납 {metrics["paid_count"]}호</div>'
            '</div>',
            unsafe_allow_html=True,
        )
        if st.button("미납 호실 보기 →", key="dash_go_unpaid", use_container_width=True):
            st.session_state["unit_filter"] = "당월 미납"
            _go_page("units")
    with rk3:
        st.markdown(
            '<div class="exec-card" style="--card-top:#D97706; margin-bottom:6px;">'
            '<div class="exec-card-k">2개월 이내 만기</div>'
            f'<div class="exec-card-v" style="color:#B45309;">{metrics["expiring_2m_count"]}호</div>'
            f'<div class="exec-card-sub">60일 내 · 만료경과 {metrics["expired_count"]}호</div>'
            '</div>',
            unsafe_allow_html=True,
        )
        if st.button("만기·재계약 일정 →", key="dash_go_exp", use_container_width=True):
            _go_page("calendar")
    with rk4:
        st.markdown(
            '<div class="exec-card" style="--card-top:#6D28D9; margin-bottom:6px;">'
            '<div class="exec-card-k">임대차신고 미완료</div>'
            f'<div class="exec-card-v" style="color:#5B21B6;">{metrics["unreported_count"]}호</div>'
            f'<div class="exec-card-sub">입주 {metrics["occupied_count"]}호 중 미신고</div>'
            '</div>',
            unsafe_allow_html=True,
        )
        if st.button("미신고 호실 보기 →", key="dash_go_rep", use_container_width=True):
            st.session_state["unit_filter"] = "임대차신고 미완료"
            _go_page("units")

    # 3단: 동별 총괄 요약표 (재무제표 서식 · 아이콘 절제 · 우측 정렬 숫자)
    st.markdown('<div class="exec-sec-label" style="margin-top:10px;"><span>03 · 동별 총괄 요약표 (A동 · B동 · 합계)</span><span>단위: 원</span></div>', unsafe_allow_html=True)
    dong_rows = db.compute_dong_subtotals(units)
    tr_html_parts = []
    for dr in dong_rows:
        row_cls = ' class="exec-tot"' if dr["is_total"] else ""
        clean_lbl = dr["label"].replace("🏠 ", "").replace("🏢 ", "").replace("⭐ ", "").strip()
        if dr["is_total"]:
            clean_lbl = "전체 합계"
        unp_c = "#DC2626" if dr["total_unpaid"] > 0 else "#475569"
        tr_html_parts.append(
            f"<tr{row_cls}>"
            f"<td>{html_lib.escape(clean_lbl)} <span style='color:#64748B; font-weight:500; font-size:0.76rem;'>({dr['total_count']}호)</span></td>"
            f"<td><b>{db.format_eok(dr['deposit'])}</b><span class='exec-sub-num'>{dr['deposit']:,}</span></td>"
            f"<td>{dr['rent']:,}<span class='exec-sub-num'>관리비 {dr['maint']:,}</span></td>"
            f"<td><b>{dr['total_target']:,}</b></td>"
            f"<td style='color:#047857; font-weight:800;'>{dr['total_collected']:,}</td>"
            f"<td style='color:{unp_c}; font-weight:800;'>{dr['total_unpaid']:,}</td>"
            f"<td>{dr['unpaid_count']} / {dr['total_count']}</td>"
            f"<td><b>{dr['rate']}%</b></td>"
            f"</tr>"
        )
    st.markdown(
        '<div class="exec-table-card">'
        '<table class="exec-dong-table">'
        '<thead><tr>'
        '<th>구분</th><th>총 보증금</th><th>월세 / 관리비</th><th>당월 청구 합계</th>'
        '<th>수납액</th><th>미납액</th><th>미납 호수</th><th>수납률</th>'
        '</tr></thead>'
        f'<tbody>{"".join(tr_html_parts)}</tbody>'
        '</table>'
        '</div>',
        unsafe_allow_html=True,
    )

    # 4단: 주요 현장 알림 요약 바 (하단 1줄 · 클릭 시 각 전체화면 즉시 이동)
    st.markdown('<div class="exec-sec-label"><span>04 · 주요 현장 알림</span><span>클릭 시 상세 화면으로 바로 이동</span></div>', unsafe_allow_html=True)
    al1, al2 = st.columns(2)
    with al1:
        kk_btn_txt = f"카톡방 진행 중 {kp_ongoing_cnt}건 · 완료 {kp_done_cnt}건  →  상세 보기"
        if st.button(
            kk_btn_txt,
            type="primary" if kp_ongoing_cnt > 0 else "secondary",
            use_container_width=True,
            key="dash_alert_kakao",
        ):
            _go_page("kakao_progress")
    with al2:
        rp_btn_txt = f"공용부 수리 · 미정산 {unsettled_repairs_cnt}건 (누적 {len(common_unsettled_repairs)}건)  →  내역 보기"
        if st.button(
            rp_btn_txt,
            type="secondary",
            use_container_width=True,
            key="dash_alert_repairs",
        ):
            _go_page("repairs")

# ------------------------------------------------------------------------------
# PAGE 2: 호실·수납 상세 관리 (검색 · 필터 · 2열 호실 카드 전체화면)
# ------------------------------------------------------------------------------
elif current_page == "units":
    st.markdown(
        f'<div class="page-sec-bar">'
        f'<span class="page-sec-title">호실·수납 상세 관리</span>'
        f'<span class="page-sec-sub">{sel_year}년 {sel_month}월 기준 · 완납 {metrics["paid_count"]}/{metrics["occupied_count"]}호 · 미납 {metrics["unpaid_count"]}호</span>'
        f'</div>',
        unsafe_allow_html=True,
    )

    filter_choices = [
        ("전체", f"전체 ({metrics['total_count']}호)"),
        ("당월 미납", f"당월 미납 ({metrics['unpaid_count']}호)"),
        ("2개월 이내 만기", f"2개월 이내 만기 ({metrics['expiring_2m_count']}호)"),
        ("임대차신고 미완료", f"임대차신고 미완료 ({metrics['unreported_count']}호)"),
        ("입주중", f"입주중 ({metrics['occupied_count']}호)"),
        ("공실", f"공실 ({metrics['vacant_count']}호)"),
    ]
    filter_keys = [k for k, _ in filter_choices]
    filter_labels = dict(filter_choices)

    dong_counts = {"전체": len(units)}
    for u in units:
        dong_counts[u["dong"]] = dong_counts.get(u["dong"], 0) + 1
    dong_opts = ["전체"] + sorted({u["dong"] for u in units})
    if st.session_state["dong_filter"] not in dong_opts:
        st.session_state["dong_filter"] = "전체"

    fc1, fc2, fc3 = st.columns([1.2, 0.9, 1.4])
    with fc1:
        sel_flt = st.selectbox(
            "상태 필터",
            filter_keys,
            index=filter_keys.index(st.session_state["unit_filter"]) if st.session_state["unit_filter"] in filter_keys else 0,
            format_func=lambda k: filter_labels[k],
            label_visibility="collapsed",
        )
        if sel_flt != st.session_state["unit_filter"]:
            st.session_state["unit_filter"] = sel_flt
            st.rerun()
    with fc2:
        sel_dong = st.selectbox(
            "동 필터",
            dong_opts,
            index=dong_opts.index(st.session_state["dong_filter"]),
            format_func=lambda d: f"{d} ({dong_counts.get(d, 0)}호)",
            label_visibility="collapsed",
        )
        if sel_dong != st.session_state["dong_filter"]:
            st.session_state["dong_filter"] = sel_dong
            st.rerun()
    with fc3:
        search_q = st.text_input(
            "검색",
            placeholder="호실(201), 임차인, 연락처, 비고 검색...",
            label_visibility="collapsed",
        ).strip()

    filtered_units: List[Dict[str, Any]] = []
    active_flt = st.session_state["unit_filter"]
    active_dong = st.session_state["dong_filter"]

    for u in units:
        if active_dong != "전체" and u["dong"] != active_dong:
            continue
        if active_flt == "당월 미납" and not u["is_unpaid"]:
            continue
        elif active_flt == "2개월 이내 만기" and not u["is_expiring_2m"]:
            continue
        elif active_flt == "임대차신고 미완료" and not u["is_unreported"]:
            continue
        elif active_flt == "입주중" and u["is_vacant"]:
            continue
        elif active_flt == "공실" and not u["is_vacant"]:
            continue
        if search_q:
            hay = f"{u['room_label']} {u['tenant_name']} {u['phone']} {u['note']} {u['expiry_date']}".lower()
            if search_q.lower() not in hay:
                continue
        filtered_units.append(u)

    st.caption(f"표시 중: {filter_labels.get(active_flt, active_flt)} · {active_dong} · 총 {len(filtered_units)}호실")

    if not filtered_units:
        st.info("선택한 조건에 해당하는 호실이 없습니다.")
    else:
        for i in range(0, len(filtered_units), 2):
            row_cols = st.columns(2)
            with row_cols[0]:
                render_unit_card(filtered_units[i])
            if i + 1 < len(filtered_units):
                with row_cols[1]:
                    render_unit_card(filtered_units[i + 1])

# ------------------------------------------------------------------------------
# PAGE 3: 수리·보수 및 정산 내역 (전용 전체화면 · 연도 필터 + 2015~2050 달력)
# ------------------------------------------------------------------------------
elif current_page == "repairs":
    st.markdown(
        '<div class="page-sec-bar">'
        '<span class="page-sec-title">수리·보수 및 정산 내역</span>'
        '<span class="page-sec-sub">호실·공용부 유지보수 이력, 영수증 정산 관리 및 구글 시트 [수리내역] 동기화</span>'
        '</div>',
        unsafe_allow_html=True,
    )
    repairs = db.list_repairs()
    total_repair_cost = sum(db.parse_int_safe(r.get("cost", 0)) for r in repairs)

    st.markdown(
        '<div class="exec-kpi4">'
        '<div class="exec-card" style="--card-top:#0F2942;">'
        '<div class="exec-card-k">누적 수리 건수</div>'
        f'<div class="exec-card-v">{len(repairs)}건</div>'
        '<div class="exec-card-sub">회기동 A·B동 및 공용부</div>'
        '</div>'
        '<div class="exec-card" style="--card-top:#B45309;">'
        '<div class="exec-card-k">누적 수리 비용</div>'
        f'<div class="exec-card-v">{db.format_manwon(total_repair_cost)}</div>'
        f'<div class="exec-card-sub">{db.format_won(total_repair_cost)}</div>'
        '</div>'
        '<div class="exec-card" style="--card-top:#DC2626;">'
        '<div class="exec-card-k">미정산 (영수증대기·정산예정)</div>'
        f'<div class="exec-card-v" style="color:{"#DC2626" if unsettled_repairs_cnt else "#047857"};">{unsettled_repairs_cnt}건</div>'
        '<div class="exec-card-sub">아래에서 원클릭 정산완료</div>'
        '</div>'
        '<div class="exec-card" style="--card-top:#0F766E;">'
        '<div class="exec-card-k">공용부 · 전체 수리</div>'
        f'<div class="exec-card-v">{len(common_unsettled_repairs)}건</div>'
        '<div class="exec-card-sub">미정산 및 공용부 합계</div>'
        '</div>'
        '</div>',
        unsafe_allow_html=True,
    )

    if common_unsettled_repairs:
        with st.expander(
            f"공용부 수리 · 미정산 빠른 처리 ({len(common_unsettled_repairs)}건 · 미정산 {unsettled_repairs_cnt}건)",
            expanded=(unsettled_repairs_cnt > 0),
        ):
            for r in common_unsettled_repairs:
                s_st = str(r.get("settlement_status") or "정산완료")
                s_bg = "#FEF2F2" if s_st == "영수증대기" else ("#FEF3C7" if s_st == "정산예정" else "#ECFDF5")
                s_fg = "#B91C1C" if s_st == "영수증대기" else ("#92400E" if s_st == "정산예정" else "#047857")
                rm_s = str(r.get("room") or "공용부")
                rm_disp = rm_s if rm_s in ("공통", "전체", "공용부") or rm_s.endswith("호") else f"{rm_s}호"
                cost_s = db.format_won(r.get("cost", 0)) if db.parse_int_safe(r.get("cost", 0)) > 0 else "비용 미확인"
                rc_info, rc_act = st.columns([4.4, 1.0])
                with rc_info:
                    st.markdown(
                        f'<div style="background:#FFFFFF; border:1px solid #E2E8F0; border-left:3px solid {s_fg}; '
                        f'border-radius:8px; padding:8px 12px; font-size:0.82rem; color:#0F172A; margin-bottom:4px;">'
                        f'<b>{html_lib.escape(str(r.get("dong") or "공통"))} {html_lib.escape(rm_disp)}</b> · '
                        f'<b>{html_lib.escape(str(r.get("title") or ""))}</b> '
                        f'<span style="background:{s_bg}; color:{s_fg}; padding:1px 7px; border-radius:999px; font-size:0.72rem; font-weight:700;">{html_lib.escape(s_st)}</span> '
                        f'<span style="color:#475569; margin-left:6px;">{html_lib.escape(str(r.get("repair_date") or ""))} · {html_lib.escape(cost_s)}</span>'
                        + (f'<div style="color:#64748B; font-size:0.76rem; margin-top:2px;">{html_lib.escape(str(r.get("description") or ""))}</div>' if r.get("description") else "")
                        + '</div>',
                        unsafe_allow_html=True,
                    )
                with rc_act:
                    if s_st != "정산완료":
                        if st.button("정산완료", key=f"rep_pg_settle_{r['id']}", type="primary", use_container_width=True):
                            upd_r = db.update_repair_settlement(int(r["id"]), "정산완료")
                            if upd_r and active_script_url:
                                sync_mod.push_repair_ledger_to_sheet(active_script_url, [upd_r])
                            st.cache_data.clear()
                            st.rerun()
                    else:
                        st.button("완료됨", key=f"rep_pg_settled_{r['id']}", disabled=True, use_container_width=True)

    with st.expander("새 수리·보수 내역 등록", expanded=False):
        r_dong_opts = renewals_mod.get_dong_options(units) + ["공통"]
        r_dong = st.selectbox("동 선택 (선택 시 해당 동 호실 자동 연동)", r_dong_opts, key="rep_dong_linked")
        if r_dong == "공통":
            r_room_codes = ["공용부"]
            r_room_lbls = {"공용부": "공용부 (건물 전체)"}
        else:
            r_dong_units = renewals_mod.get_sorted_rooms_for_dong(units, r_dong)
            r_room_codes = ["공용부"] + [str(u["room"]).replace("호", "").strip() for u in r_dong_units]
            r_room_lbls = {"공용부": f"{r_dong} 공용부"}
            for u in r_dong_units:
                rc = str(u["room"]).replace("호", "").strip()
                r_room_lbls[rc] = renewals_mod.format_room_option_label(u)

        with st.form(f"add_repair_form_{r_dong}"):
            rc1, rc2 = st.columns(2)
            with rc1:
                r_room = st.selectbox(
                    "호실 선택",
                    r_room_codes,
                    format_func=lambda x: r_room_lbls.get(x, f"{x}호"),
                )
                r_date = st.date_input(
                    "수리일자",
                    value=today,
                    min_value=DATE_PICKER_MIN,
                    max_value=DATE_PICKER_MAX,
                    format="YYYY-MM-DD",
                )
                r_cat = st.selectbox("분류", ["보수공사/수리", "배관/누수", "전기/조명", "도배/장판", "가전/보일러", "기타"])
            with rc2:
                r_cost = st.number_input("비용 (원)", min_value=0, step=10000, value=0)
                r_settle = st.selectbox("정산상태", ["영수증대기", "정산예정", "정산완료"], index=2)
                r_title = st.text_input("제목", placeholder="예: 싱크대 수전 교체")
            r_desc = st.text_area("상세 내역 및 업체 연락처", height=75)
            up_photo = st.file_uploader("수리 현장 사진 (선택)", type=["jpg", "jpeg", "png", "webp"])
            up_receipt = st.file_uploader("영수증 사진 (선택)", type=["jpg", "jpeg", "png", "webp"])
            also_sched = st.checkbox("일정·캘린더에도 자동 기록", value=True)
            if st.form_submit_button("수리 내역 저장", type="primary", use_container_width=True):
                photo_fn = db.save_uploaded_repair_image(up_photo, "repair")
                receipt_fn = db.save_uploaded_repair_image(up_receipt, "receipt")
                rid_new = db.add_repair(
                    dong=r_dong,
                    room=r_room.strip() or "공용부",
                    repair_date=r_date.isoformat(),
                    category=r_cat,
                    title=r_title.strip() or r_cat,
                    description=r_desc.strip(),
                    cost=int(r_cost),
                    photo_path=photo_fn,
                    receipt_path=receipt_fn,
                    also_add_schedule=also_sched,
                    settlement_status=r_settle,
                )
                if active_script_url:
                    newest = next((x for x in db.list_repairs() if x["id"] == rid_new), None)
                    if newest:
                        sync_mod.push_repair_ledger_to_sheet(active_script_url, [newest])
                st.cache_data.clear()
                st.session_state["main_flash_msg"] = "수리·보수 내역이 등록되었습니다."
                st.rerun()

    rep_years = sorted({str(r.get("repair_date") or "")[:4] for r in repairs if len(str(r.get("repair_date") or "")) >= 4}, reverse=True)
    ry_c1, ry_c2 = st.columns([1.0, 2.5])
    with ry_c1:
        rep_yr_flt = st.selectbox("수리 연도 필터", ["전체"] + rep_years, key="rep_yr_flt")
    shown_repairs = [r for r in repairs if rep_yr_flt == "전체" or str(r.get("repair_date") or "").startswith(rep_yr_flt)]

    if not shown_repairs:
        st.info("등록된 수리·보수 이력이 없습니다.")
    else:
        for r in shown_repairs:
            rm_disp = r["room"] if r["room"] in ("공통", "전체", "공용부") or str(r["room"]).endswith("호") else f"{r['room']}호"
            s_st = str(r.get("settlement_status") or "정산완료")
            glink = make_gcal_url(
                r["dong"] or "공통",
                rm_disp,
                f"[{r['category']}] {r['title']} ({db.format_won(r['cost'])})",
                r["repair_date"] or "",
                r["description"] or "",
            )
            desc_part = (" · " + html_lib.escape(str(r["description"]))) if r.get("description") else ""
            st.markdown(
                f'<div class="unit-card" style="--card-accent:#0284c7;">'
                f'<div class="unit-head">'
                f'<div class="unit-title">{html_lib.escape(str(r["dong"]))} {html_lib.escape(rm_disp)} · {html_lib.escape(str(r["title"]))}</div>'
                f'<div class="pill-row"><span class="pill pill-rep-done">{html_lib.escape(str(r["category"]))}</span>'
                f'<span class="pill pill-exp-ok">{html_lib.escape(s_st)}</span>'
                f'<span class="pill pill-exp-red">{db.format_won(r["cost"])}</span></div>'
                f'</div>'
                f'<div style="font-size:0.84rem; color:#475569;">{html_lib.escape(str(r["repair_date"]))}{desc_part}</div>'
                f'<div class="quick-link-row"><a class="qlink qlink-call" href="{glink}" target="_blank">구글 캘린더 등록</a></div>'
                f'</div>',
                unsafe_allow_html=True,
            )
            p_path = db.resolve_repair_image_path(r.get("photo_path", ""))
            rec_path = db.resolve_repair_image_path(r.get("receipt_path", ""))
            if p_path or rec_path:
                img_c1, img_c2 = st.columns(2)
                if p_path:
                    with img_c1:
                        st.image(p_path, caption="수리 현장 사진", width="stretch")
                if rec_path:
                    with img_c2:
                        st.image(rec_path, caption="영수증 사진", width="stretch")
            if st.button("삭제", key=f"del_rep_{r['id']}"):
                db.delete_repair(int(r["id"]))
                st.rerun()

# ------------------------------------------------------------------------------
# PAGE 4-0: 📅 구글 캘린더 전체화면 일정관리 (100% 풀폭 임베드 + 일정 등록·관리·만기 연동)
# ------------------------------------------------------------------------------
elif current_page == "google_calendar":
    pro_email = db.get_setting("pro_google_email", db.DEFAULT_PRO_GOOGLE_EMAIL)
    st.markdown(
        f'<div class="page-sec-bar">'
        f'<span class="page-sec-title">📅 구글 캘린더 전체 일정관리</span>'
        f'<span class="page-sec-sub">연동 계정: {html_lib.escape(pro_email)} · 월간·주간·일정표 전환 및 실시간 일정 등록</span>'
        f'</div>',
        unsafe_allow_html=True,
    )

    gc_mode_map = {"월간 보기": "MONTH", "주간 보기": "WEEK", "일정 목록": "AGENDA"}
    if st.session_state.get("gcal_view_mode") not in gc_mode_map:
        st.session_state["gcal_view_mode"] = "월간 보기"

    gc_top1, gc_top2, gc_top3 = st.columns([1.45, 1.0, 1.0])
    with gc_top1:
        picked_mode = st.radio(
            "캘린더 보기 방식",
            list(gc_mode_map.keys()),
            index=list(gc_mode_map.keys()).index(st.session_state["gcal_view_mode"]),
            horizontal=True,
            label_visibility="collapsed",
            key="gcal_mode_radio",
        )
        if picked_mode != st.session_state["gcal_view_mode"]:
            st.session_state["gcal_view_mode"] = picked_mode
            st.rerun()
    with gc_top2:
        st.link_button(
            "➕ 구글 캘린더에 바로 등록 ↗",
            "https://calendar.google.com/calendar/render?action=TEMPLATE",
            use_container_width=True,
        )
    with gc_top3:
        st.link_button(
            "🌐 구글 캘린더 새 창 열기 ↗",
            "https://calendar.google.com/calendar/u/0/r",
            use_container_width=True,
        )

    embed_mode = gc_mode_map[st.session_state["gcal_view_mode"]]
    gcal_embed_url = (
        f"https://calendar.google.com/calendar/embed"
        f"?src={urllib.parse.quote(pro_email)}"
        f"&src=ko.south_korea%23holiday%40group.v.calendar.google.com"
        f"&ctz=Asia%2FSeoul"
        f"&mode={embed_mode}"
        f"&showTitle=0&showNav=1&showDate=1&showPrint=1&showTabs=1&showCalendars=1&showTz=0"
    )
    with st.container(border=True):
        if hasattr(st, "iframe"):
            st.iframe(gcal_embed_url, height=680)
        else:
            components.iframe(gcal_embed_url, height=680, scrolling=True)

    with st.expander("⚙️ 연동 구글 캘린더 계정 변경 / 화면이 안 보일 때 안내", expanded=False):
        st.caption(
            "구글 캘린더가 로그인 화면으로 보이거나 비어 있다면, 현재 브라우저에서 해당 구글 계정에 로그인되어 있는지 확인하거나 "
            "우측 상단 [🌐 구글 캘린더 새 창 열기 ↗]를 이용해 주세요."
        )
        em_c1, em_c2 = st.columns([2.2, 1.0])
        with em_c1:
            new_gcal_email = st.text_input(
                "연동할 구글 캘린더 이메일",
                value=pro_email,
                key="gcal_page_email_inp",
            )
        with em_c2:
            st.markdown("<div style='height:26px;'></div>", unsafe_allow_html=True)
            if st.button("계정 저장", type="primary", use_container_width=True, key="gcal_page_email_save"):
                clean_em = new_gcal_email.strip() or db.DEFAULT_PRO_GOOGLE_EMAIL
                db.set_setting("pro_google_email", clean_em)
                st.session_state["main_flash_msg"] = f"구글 캘린더 연동 계정을 '{clean_em}'(으)로 저장했습니다."
                st.rerun()

    # 전체 일정 통합 관리 3탭 (새 일정 등록 · 등록 일정 관리 · 만기 임박 캘린더 연동)
    gcal_schedules = db.list_schedules()
    gtab1, gtab2, gtab3 = st.tabs(
        [
            "➕ 새 일정 등록 & 구글 캘린더 추가",
            f"📋 등록된 일정 관리 ({len(gcal_schedules)}건)",
            f"⏰ 만기 임박 일정 연동 ({len(expiring_90_units)}건)",
        ]
    )

    with gtab1:
        g_dong_opts = ["공통"] + renewals_mod.get_dong_options(units)
        g_dong = st.selectbox("동 선택 (선택 시 해당 동 호실 자동 연동)", g_dong_opts, key="gcal_dong_linked")
        if g_dong == "공통":
            g_room_codes = ["공통"]
            g_room_lbls = {"공통": "공통 (건물 전체)"}
        else:
            g_dong_units = renewals_mod.get_sorted_rooms_for_dong(units, g_dong)
            g_room_codes = ["공통"] + [str(u["room"]).replace("호", "").strip() for u in g_dong_units]
            g_room_lbls = {"공통": f"{g_dong} 공통"}
            for u in g_dong_units:
                rc = str(u["room"]).replace("호", "").strip()
                g_room_lbls[rc] = renewals_mod.format_room_option_label(u)

        with st.form(f"gcal_add_sched_form_{g_dong}"):
            gs1, gs2 = st.columns(2)
            with gs1:
                g_room = st.selectbox(
                    "호실 선택",
                    g_room_codes,
                    format_func=lambda x: g_room_lbls.get(x, f"{x}호"),
                )
                g_date = st.date_input(
                    "일정 날짜",
                    value=today,
                    min_value=DATE_PICKER_MIN,
                    max_value=DATE_PICKER_MAX,
                    format="YYYY-MM-DD",
                )
            with gs2:
                g_title = st.text_input("일정 제목", placeholder="예: B동 401호 신규계약 / A동 203호 퇴실 점검")
            g_desc = st.text_area("상세 메모 (부동산 담당자, 연락처, 준비사항 등)", height=75)
            g_sync_now = st.checkbox("저장 시 구글 시트 [일정관리] 탭에도 즉시 반영", value=bool(active_script_url))
            if st.form_submit_button("💾 일정 저장하기", type="primary", use_container_width=True):
                if not g_title.strip():
                    st.error("일정 제목을 입력해 주세요.")
                else:
                    rm_save = g_room.strip() or "공통"
                    db.add_schedule(g_dong, rm_save, g_title.strip(), g_date.isoformat(), g_desc.strip())
                    if g_sync_now and active_script_url:
                        sync_mod.push_to_google_sheet(active_script_url, sel_year, sel_month)
                    st.session_state["last_created_gcal_url"] = make_gcal_url(
                        g_dong, rm_save, g_title.strip(), g_date.isoformat(), g_desc.strip()
                    )
                    st.session_state["last_created_gcal_title"] = f"{g_date.isoformat()} · {g_title.strip()}"
                    st.cache_data.clear()
                    st.rerun()

        last_gc_url = st.session_state.get("last_created_gcal_url", "")
        last_gc_ttl = st.session_state.get("last_created_gcal_title", "")
        if last_gc_url:
            st.success(f"일정 저장 완료: **{last_gc_ttl}** — 아래 버튼으로 구글 캘린더에도 바로 추가하세요.")
            st.link_button(
                f"📅 '{last_gc_ttl}' 구글 캘린더에 추가하기 ↗",
                last_gc_url,
                type="primary",
                use_container_width=True,
            )

    with gtab2:
        g_years = sorted(
            {str(s.get("event_date") or "")[:4] for s in gcal_schedules if len(str(s.get("event_date") or "")) >= 4},
            reverse=True,
        )
        g_yr_flt = st.selectbox("일정 연도 필터", ["전체"] + g_years, key="gcal_sched_yr_flt") if g_years else "전체"
        g_shown = [
            s for s in gcal_schedules
            if g_yr_flt == "전체" or str(s.get("event_date") or "").startswith(g_yr_flt)
        ]
        if not g_shown:
            st.info("등록된 일정이 없습니다. 왼쪽 탭에서 새 일정을 등록해 보세요.")
        else:
            for s in g_shown:
                glink = make_gcal_url(
                    s["dong"] or "공통",
                    s["room"] or "공통",
                    s["title"] or "",
                    s["event_date"] or "",
                    s["description"] or "",
                )
                desc_part = (" · " + html_lib.escape(str(s["description"]))) if s.get("description") else ""
                sc_info, sc_del = st.columns([4.6, 0.9])
                with sc_info:
                    st.markdown(
                        f'<div class="unit-card" style="--card-accent:#1D4ED8; margin-bottom:6px;">'
                        f'<div class="unit-head">'
                        f'<div class="unit-title">{html_lib.escape(str(s["title"]))}</div>'
                        f'<span class="pill pill-rep-done">{html_lib.escape(str(s["event_date"]))}</span>'
                        f'</div>'
                        f'<div style="font-size:0.86rem; color:#334155;">{html_lib.escape(str(s["dong"]))} {html_lib.escape(str(s["room"]))}{desc_part}</div>'
                        f'<div class="quick-link-row"><a class="qlink qlink-call" href="{glink}" target="_blank">📅 구글 캘린더에 추가 ↗</a></div>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )
                with sc_del:
                    st.markdown("<div style='height:18px;'></div>", unsafe_allow_html=True)
                    if st.button("삭제", key=f"gcal_del_sc_{s['id']}", use_container_width=True):
                        db.delete_schedule(int(s["id"]))
                        st.rerun()

    with gtab3:
        if not expiring_90_units:
            st.success("현재 90일 이내 만기 임박 호실이 없습니다.")
        else:
            st.caption("만기 임박 호실의 계약 만기일을 클릭 한 번으로 구글 캘린더 일정에 등록할 수 있습니다.")
            for u in expiring_90_units:
                exp_d = str(u.get("expiry_date") or "")
                glink_exp = make_gcal_url(
                    u["dong"],
                    u["room"],
                    f"계약 만기 ({u['tenant_name']})",
                    exp_d,
                    f"임차인: {u['tenant_name']} | 연락처: {u.get('phone', '')} | 보증금: {db.format_won(u['deposit'])} | 월세: {db.format_won(u['rent'])}",
                )
                ec_l, ec_r = st.columns([3.8, 1.3])
                with ec_l:
                    st.markdown(
                        f'<div class="unit-card" style="--card-accent:#D97706; margin-bottom:6px;">'
                        f'<div class="unit-head">'
                        f'<div class="unit-title">{html_lib.escape(u["room_label"])} <span class="unit-tenant">{html_lib.escape(u["tenant_name"])}</span></div>'
                        f'<span class="pill pill-exp-red">만기 {html_lib.escape(exp_d)}</span>'
                        f'</div>'
                        f'<div class="quick-link-row"><a class="qlink qlink-call" href="{glink_exp}" target="_blank">📅 만기일 구글 캘린더 등록 ↗</a></div>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )
                with ec_r:
                    st.markdown("<div style='height:18px;'></div>", unsafe_allow_html=True)
                    if st.button("재계약 관리 →", key=f"gcal_go_rn_{u['id']}", use_container_width=True):
                        st.session_state["renewal_selected_dong"] = u["dong"]
                        st.session_state["renewal_selected_room"] = u["room"]
                        _go_page("renewal")

# ------------------------------------------------------------------------------
# PAGE 4: 만기·재계약 일정 캘린더 (만기임박 관리 + 일정 등록 2015~2050 + 구글 캘린더)
# ------------------------------------------------------------------------------
elif current_page == "calendar":
    st.markdown(
        '<div class="page-sec-bar">'
        '<span class="page-sec-title">만기·재계약 일정 캘린더</span>'
        '<span class="page-sec-sub">D-90 만기 임박 호실 상태 관리, 일정 등록 및 구글 캘린더 연동</span>'
        '</div>',
        unsafe_allow_html=True,
    )
    if st.button("📅 구글 캘린더 전체화면으로 크게 보기 →", type="primary", use_container_width=True, key="cal_go_gcal_fs"):
        _go_page("google_calendar")
    renewals_mod.render_expiring_schedule_section(
        units=units,
        active_script_url=active_script_url,
        clear_caches_fn=_clear_broker_form_state,
    )
    st.divider()

    pro_email = db.get_setting("pro_google_email", db.DEFAULT_PRO_GOOGLE_EMAIL)
    st.caption(f"연동 구글 캘린더 계정: {pro_email}")

    with st.expander("새 일정 등록", expanded=False):
        s_dong_opts = ["공통"] + renewals_mod.get_dong_options(units)
        s_dong = st.selectbox("동 선택 (선택 시 해당 동 호실 자동 연동)", s_dong_opts, key="sched_dong_linked")
        if s_dong == "공통":
            s_room_codes = ["공통"]
            s_room_lbls = {"공통": "공통 (건물 전체)"}
        else:
            s_dong_units = renewals_mod.get_sorted_rooms_for_dong(units, s_dong)
            s_room_codes = ["공통"] + [str(u["room"]).replace("호", "").strip() for u in s_dong_units]
            s_room_lbls = {"공통": f"{s_dong} 공통"}
            for u in s_dong_units:
                rc = str(u["room"]).replace("호", "").strip()
                s_room_lbls[rc] = renewals_mod.format_room_option_label(u)

        with st.form(f"add_sched_form_{s_dong}"):
            sc1, sc2 = st.columns(2)
            with sc1:
                s_room = st.selectbox(
                    "호실 선택",
                    s_room_codes,
                    format_func=lambda x: s_room_lbls.get(x, f"{x}호"),
                )
                s_date = st.date_input(
                    "일정 날짜",
                    value=today,
                    min_value=DATE_PICKER_MIN,
                    max_value=DATE_PICKER_MAX,
                    format="YYYY-MM-DD",
                )
            with sc2:
                s_title = st.text_input("일정 제목", placeholder="예: A동 203호 재계약 미팅")
            s_desc = st.text_area("상세 메모", height=70)
            if st.form_submit_button("일정 저장", type="primary", use_container_width=True):
                if not s_title.strip():
                    st.error("일정 제목을 입력해 주세요.")
                else:
                    db.add_schedule(s_dong, s_room.strip() or "공통", s_title.strip(), s_date.isoformat(), s_desc.strip())
                    st.success("일정이 저장되었습니다.")
                    st.rerun()

    schedules = db.list_schedules()
    sc_years = sorted({str(s.get("event_date") or "")[:4] for s in schedules if len(str(s.get("event_date") or "")) >= 4}, reverse=True)
    if sc_years:
        sc_yr_flt = st.selectbox("일정 연도 필터", ["전체"] + sc_years, key="sched_yr_flt")
    else:
        sc_yr_flt = "전체"
    shown_schedules = [s for s in schedules if sc_yr_flt == "전체" or str(s.get("event_date") or "").startswith(sc_yr_flt)]

    if shown_schedules:
        st.markdown(f"**등록된 일정 ({len(shown_schedules)}건)**")
        for s in shown_schedules:
            glink = make_gcal_url(
                s["dong"] or "공통",
                s["room"] or "공통",
                s["title"] or "",
                s["event_date"] or "",
                s["description"] or "",
            )
            desc_part = (" · " + html_lib.escape(str(s["description"]))) if s.get("description") else ""
            st.markdown(
                f'<div class="unit-card" style="--card-accent:#4f46e5;">'
                f'<div class="unit-head">'
                f'<div class="unit-title">{html_lib.escape(str(s["title"]))}</div>'
                f'<span class="pill pill-rep-done">{html_lib.escape(str(s["event_date"]))}</span>'
                f'</div>'
                f'<div style="font-size:0.84rem; color:#475569;">{html_lib.escape(str(s["dong"]))} {html_lib.escape(str(s["room"]))}{desc_part}</div>'
                f'<div class="quick-link-row"><a class="qlink qlink-call" href="{glink}" target="_blank">구글 캘린더에 추가</a></div>'
                f'</div>',
                unsafe_allow_html=True,
            )
            if st.button("일정 삭제", key=f"del_sc_{s['id']}"):
                db.delete_schedule(int(s["id"]))
                st.rerun()
    else:
        st.info("등록된 일정이 없습니다.")

    with st.expander("구글 캘린더 보기", expanded=False):
        embed_url = (
            f"https://calendar.google.com/calendar/embed?src={urllib.parse.quote(pro_email)}"
            "&src=ko.south_korea%23holiday%40group.v.calendar.google.com&ctz=Asia%2FSeoul"
        )
        if hasattr(st, "iframe"):
            st.iframe(embed_url, height=500)
        else:
            components.iframe(embed_url, height=500, scrolling=True)

# ------------------------------------------------------------------------------
# PAGE 5: 임대차 법령·판례 조회 (전용 전체화면)
# ------------------------------------------------------------------------------
elif current_page == "law":
    st.markdown(
        '<div class="page-sec-bar">'
        '<span class="page-sec-title">임대차 법령·판례 조회</span>'
        '<span class="page-sec-sub">국가법령정보센터 실시간 검색 및 주요 임대차 판례 열람</span>'
        '</div>',
        unsafe_allow_html=True,
    )
    q_cols = st.columns(4)
    for i, topic in enumerate(law_mod.QUICK_LAW_TOPICS):
        with q_cols[i % 4]:
            if st.button(topic, key=f"law_q_{topic}", use_container_width=True):
                st.session_state["law_query"] = topic
                st.rerun()

    lc1, lc2 = st.columns([2, 1])
    with lc1:
        q_input = st.text_input("검색어", value=st.session_state["law_query"], label_visibility="collapsed")
    with lc2:
        t_choice = st.selectbox(
            "구분",
            ["법령", "판례"],
            index=0 if st.session_state["law_target"] == "law" else 1,
            label_visibility="collapsed",
        )
    st.session_state["law_query"] = q_input
    st.session_state["law_target"] = "law" if t_choice == "법령" else "prec"

    oc_id = db.get_setting("law_oc_id", db.DEFAULT_LAW_OC_ID)
    items, law_status = law_mod.search_law_items(
        st.session_state["law_query"], st.session_state["law_target"], oc_id
    )
    ext_law_url = f"https://www.law.go.kr/lsSc.do?menuId=1&query={urllib.parse.quote(st.session_state['law_query'] or '주택임대차보호법')}"
    st.caption(f"{law_status} · [국가법령정보센터에서 직접 보기 ↗]({ext_law_url})")

    for it in items[:15]:
        title = it.get("title", "제목 없음")
        sub = it.get("sub", "")
        with st.expander(f"{title}"):
            if sub:
                st.caption(sub)
            detail = law_mod.get_law_detail(str(it.get("id", "")), st.session_state["law_target"], oc_id)
            if detail:
                st.markdown(f"**{detail.get('title', '')}**")
                if detail.get("meta"):
                    st.caption(detail["meta"])
                st.markdown(
                    f'<div class="law-detail-box">{detail.get("html", "")}</div>',
                    unsafe_allow_html=True,
                )
            else:
                st.info("상세 본문을 불러오지 못했습니다. 위 국가법령정보센터 바로가기를 이용해 주세요.")

# ------------------------------------------------------------------------------
# PAGE 6: 설정 / 구글 시트 연동 / CSV 백업·복원 / 중개업소 URL 관리 (전용 전체화면)
# ------------------------------------------------------------------------------
elif current_page == "settings":
    st.markdown(
        '<div class="page-sec-bar">'
        '<span class="page-sec-title">설정 · 구글 시트 연동</span>'
        '<span class="page-sec-sub">양방향 동기화, CSV 백업·복원, 계정 및 주력 중개업소 URL 관리</span>'
        '</div>',
        unsafe_allow_html=True,
    )
    st.subheader("☁️ 프로 계정 구글 시트 양방향 연동")
    st.markdown(
        "Google Apps Script 웹앱 URL로 내 구글 드라이브 스프레드시트와 안전하게 양방향 동기화합니다."
    )

    secret_url = get_secret_apps_script_url()
    db_url = db.get_setting("apps_script_url", "")
    if secret_url and not db_url:
        st.info("🔐 현재 `st.secrets`에 등록된 웹앱 URL을 자동으로 사용 중입니다.")
    if last_sync_at:
        st.caption(f"최근 동기화: **{last_sync_at}** ({last_sync_dir})")

    url_input = st.text_input(
        "Google Apps Script 웹앱 URL",
        value=db_url or secret_url,
        placeholder="https://script.google.com/macros/s/AKfycb.../exec",
    )

    u_c1, u_c2 = st.columns(2)
    with u_c1:
        if st.button("💾 웹앱 URL 저장", type="primary", use_container_width=True):
            db.set_setting("apps_script_url", url_input.strip())
            st.success("Apps Script 웹앱 URL이 저장되었습니다.")
            st.rerun()
    with u_c2:
        if st.button("🔍 연결 테스트", use_container_width=True):
            with st.spinner("연결 확인 중..."):
                ok, msg = sync_mod.ping_apps_script(url_input.strip())
            if ok:
                st.success(msg)
            else:
                st.error(msg)

    sync_c1, sync_c2 = st.columns(2)
    with sync_c1:
        if st.button("⬆️ 구글 시트로 저장 (전체 백업)", type="primary", use_container_width=True, key="set_push"):
            target_url = url_input.strip() or active_script_url
            with st.spinner("39가구 및 전체 이력을 구글 시트로 저장 중..."):
                ok, msg = sync_mod.push_to_google_sheet(target_url, sel_year, sel_month)
            if ok:
                if url_input.strip():
                    db.set_setting("apps_script_url", url_input.strip())
                st.success(msg)
            else:
                st.error(msg)
    with sync_c2:
        if st.button("⬇️ 구글 시트에서 불러오기 (복원)", use_container_width=True, key="set_pull"):
            target_url = url_input.strip() or active_script_url
            with st.spinner("구글 시트에서 최신 데이터를 불러오는 중..."):
                ok, msg = sync_mod.pull_from_google_sheet(target_url, sel_year, sel_month)
            if ok:
                if url_input.strip():
                    db.set_setting("apps_script_url", url_input.strip())
                _clear_broker_form_state()
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)

    with st.expander("📖 구글 시트 3단계 연결 안내 & Apps Script 서버 코드 (그대로 복사)", expanded=not bool(active_script_url)):
        st.markdown(
            """
            ### ✅ 3단계 초간단 연결 방법
            1. 새 구글 스프레드시트 생성 → 상단 **`[확장 프로그램] → [Apps Script]`** 클릭 → 아래 코드를 붙여넣고 저장(💾)
            2. 우측 상단 **`[배포] → [새 배포]`** → 유형 **`[웹 앱]`** → 실행 주체 **`나`**, 액세스 권한 **`모든 사용자`** 선택 후 **`[배포]`**
            3. 발급된 **`https://script.google.com/macros/s/.../exec`** URL을 위 입력칸(또는 Streamlit Secrets)에 저장
            """
        )
        st.code('APPS_SCRIPT_URL = "https://script.google.com/macros/s/여기에_복사한_URL_붙여넣기/exec"', language="toml")
        st.code(sync_mod.APPS_SCRIPT_CODE, language="javascript")

    st.divider()

    st.subheader("💾 CSV 백업 / 복원 (엑셀 호환 UTF-8 BOM)")
    csv_bytes = sync_mod.export_units_to_csv_bytes(units, sel_year, sel_month)
    st.download_button(
        "📥 [CSV 백업] 전체 39가구 내려받기 (UTF-8 BOM)",
        data=csv_bytes,
        file_name=f"회기동_임대관리_39가구_{sel_year}{sel_month:02d}_{today.strftime('%Y%m%d')}.csv",
        mime="text/csv",
        type="primary",
        use_container_width=True,
    )

    uploaded_csv = st.file_uploader("📤 [CSV 가져오기] 백업한 CSV 파일로 복원/일괄 반영", type=["csv"])
    if uploaded_csv is not None:
        df_up, parse_msg = sync_mod.parse_uploaded_csv(uploaded_csv.getvalue())
        if df_up is None:
            st.error(parse_msg)
        else:
            st.success(f"파일 확인 완료: {parse_msg}")
            st.dataframe(df_up.head(10), width="stretch", hide_index=True)
            if st.button("✅ 이 CSV 데이터로 DB 복원/반영하기", type="primary", use_container_width=True):
                res = db.restore_contracts_and_optional_tables(
                    contract_rows=df_up.to_dict(orient="records"),
                    year=sel_year,
                    month=sel_month,
                )
                st.success(
                    f"CSV 복원 완료! (업데이트 {res['updated']}가구 · 신규 {res['inserted']}가구 · 수납반영 {res['payments_synced']}건)"
                )
                st.rerun()

    st.divider()

    st.subheader("🎨 계정 설정 & 바로가기")
    with st.form("account_settings_form"):
        cur_email = db.get_setting("pro_google_email", db.DEFAULT_PRO_GOOGLE_EMAIL)
        cur_oc = db.get_setting("law_oc_id", db.DEFAULT_LAW_OC_ID)
        new_email = st.text_input("구글 캘린더 연동 이메일 (프로 계정)", value=cur_email)
        new_oc = st.text_input("국가법령정보센터 Open API OC 아이디", value=cur_oc)
        if st.form_submit_button("💾 계정 설정 저장", use_container_width=True):
            db.set_setting("pro_google_email", new_email.strip() or db.DEFAULT_PRO_GOOGLE_EMAIL)
            db.set_setting("law_oc_id", new_oc.strip() or db.DEFAULT_LAW_OC_ID)
            st.success("계정 설정이 저장되었습니다.")
            st.rerun()

    with st.expander("📱 스마트폰 바로가기 QR코드"):
        qr_url = (
            "https://api.qrserver.com/v1/create-qr-code/?size=160x160&data="
            + urllib.parse.quote(db.APP_PUBLIC_URL, safe="")
        )
        st.markdown(
            f'<div style="text-align:center; padding:8px;">'
            f'<img src="{qr_url}" width="150" height="150" style="border-radius:10px; border:1px solid #cbd5e1; padding:6px; background:#fff;" />'
            f'<div style="margin-top:6px; font-size:0.84rem; color:#475569;">'
            f'<a href="{db.APP_PUBLIC_URL}" target="_blank">{db.APP_PUBLIC_URL}</a>'
            f'</div></div>',
            unsafe_allow_html=True,
        )

    st.divider()

    st.subheader("🤝 주력 중개업소 매물목록 URL 관리")
    st.caption(
        "네이버 부동산에서 각 중개업소의 개별 매물목록 주소를 복사해 붙여넣고 저장하면, "
        "구글 시트 '중개업소' 탭과 사이드바 4개 버튼이 즉시 업데이트됩니다."
    )
    cur_brokers = load_primary_brokers_cached(active_script_url)
    with st.form("edit_primary_brokers_form"):
        broker_inputs = []
        for idx, b in enumerate(cur_brokers):
            short_n = b["short_name"]
            meta_extra = " · ".join(p for p in [b.get("manager"), b.get("phone")] if p)
            field_lbl = f"{short_n} 바로가기URL" + (f" ({meta_extra})" if meta_extra else "")
            val = st.text_input(
                field_lbl,
                value=b.get("raw_url") or b.get("url") or "",
                placeholder="https://new.land.naver.com/... (비워두면 회기동 매물 기본 링크 사용)",
                key=f"broker_url_input_{idx}",
            )
            broker_inputs.append({"short_name": short_n, "url": val.strip()})

        if st.form_submit_button("💾 매물목록 URL 저장", type="primary", use_container_width=True):
            target_url = active_script_url
            with st.spinner("구글 시트 '중개업소' 탭에 저장 중..."):
                ok_b, msg_b = sync_mod.save_primary_broker_urls_to_sheet(target_url, broker_inputs)
            _clear_broker_form_state()
            if ok_b:
                st.success(msg_b)
                st.rerun()
            else:
                st.error(msg_b)
