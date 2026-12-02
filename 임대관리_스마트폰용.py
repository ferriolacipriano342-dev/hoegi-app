import datetime
import html as html_lib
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

import core_db as db
import core_law as law_mod
import core_sync as sync_mod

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
# 2. 데스크탑 와이드 · 스마트폰 간결화 · 핀치줌 허용 반응형 CSS
# ==============================================================================
FONT_SCALE_MAP = {"보통": 15, "크게": 16.5, "아주 크게": 18}
BASE_FONT_PX = FONT_SCALE_MAP.get(st.session_state["font_mode"], 16.5)

st.markdown(
    f"""
    <style>
        /* 핀치 줌(손가락 확대/축소) 및 확대 후 상하좌우 이동 완벽 허용 */
        html, body, [data-testid="stAppViewContainer"], [data-testid="stApp"], .main {{
            background-color: #f4f7fb !important;
            color: #0f172a !important;
            font-size: {BASE_FONT_PX}px;
            color-scheme: light !important;
            touch-action: pinch-zoom pan-x pan-y !important;
            -webkit-text-size-adjust: 100%;
            overflow-x: clip !important;
        }}
        .block-container {{
            max-width: 1380px !important;
            padding-top: 3.1rem !important;
            padding-bottom: 2.5rem !important;
            padding-left: 1.25rem !important;
            padding-right: 1.25rem !important;
            touch-action: pinch-zoom pan-x pan-y !important;
        }}
        @media (max-width: 768px) {{
            .block-container {{
                padding-top: 2.9rem !important;
                padding-left: 0.6rem !important;
                padding-right: 0.6rem !important;
            }}
        }}

        /* 상단 Streamlit 툴바 */
        header[data-testid="stHeader"] {{
            background: rgba(244, 247, 251, 0.94) !important;
            backdrop-filter: blur(8px);
            border-bottom: 1px solid #e2e8f0;
        }}
        header[data-testid="stHeader"] *,
        [data-testid="collapsedControl"] * {{
            color: #1e293b !important;
            fill: #1e293b !important;
        }}

        /* 사이드바 라이트 테마 강제 */
        section[data-testid="stSidebar"] {{
            background-color: #ffffff !important;
            border-right: 1px solid #e2e8f0 !important;
        }}
        section[data-testid="stSidebar"] * {{
            color: #0f172a !important;
        }}
        section[data-testid="stSidebar"] .stCaption p,
        section[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p {{
            color: #64748b !important;
        }}

        /* 다크모드 브라우저에서도 선명한 라이트 가독성 강제 */
        [data-testid="stMarkdownContainer"] p,
        [data-testid="stMarkdownContainer"] li,
        [data-testid="stMarkdownContainer"] strong,
        [data-testid="stMarkdownContainer"] h1,
        [data-testid="stMarkdownContainer"] h2,
        [data-testid="stMarkdownContainer"] h3,
        [data-testid="stMarkdownContainer"] h4,
        .stSubheader, label, [data-testid="stWidgetLabel"] p {{
            color: #0f172a !important;
        }}
        [data-testid="stCaptionContainer"] p, .stCaption {{
            color: #475569 !important;
        }}
        [data-testid="stMarkdownContainer"] code {{
            background: #e2e8f0 !important;
            color: #0f172a !important;
            padding: 2px 6px !important;
            border-radius: 6px !important;
            font-weight: 700 !important;
        }}

        /* 입력창·셀렉트박스: 모바일 손가락 확대 및 타이핑 최적화 (최소 16px) */
        .stSelectbox [data-baseweb="select"] > div,
        .stSelectbox [data-baseweb="select"] > div > div,
        [data-baseweb="select"] > div,
        [data-baseweb="input"] > div,
        [data-baseweb="textarea"] > div,
        .stTextInput input,
        .stNumberInput input,
        .stTextArea textarea,
        .stDateInput input {{
            background-color: #ffffff !important;
            color: #0f172a !important;
            border-color: #cbd5e1 !important;
            border-radius: 10px !important;
            font-size: max(16px, 0.96rem) !important;
            touch-action: pinch-zoom pan-x pan-y !important;
        }}
        .stSelectbox [data-baseweb="select"] span,
        .stSelectbox [data-baseweb="select"] div,
        [data-baseweb="select"] span,
        [data-baseweb="select"] svg {{
            color: #0f172a !important;
            fill: #0f172a !important;
        }}
        .stTextInput input::placeholder,
        .stTextArea textarea::placeholder {{
            color: #94a3b8 !important;
        }}

        /* 버튼 스타일 (라이트 카드형 · 높은 대비) */
        .stButton button, .stDownloadButton button {{
            min-height: 42px !important;
            border-radius: 10px !important;
            font-weight: 700 !important;
            transition: all 0.15s ease !important;
            touch-action: pinch-zoom pan-x pan-y !important;
        }}
        .stButton button[data-testid="stBaseButton-secondary"],
        .stButton button[kind="secondary"],
        .stDownloadButton button[data-testid="stBaseButton-secondary"],
        .stDownloadButton button[kind="secondary"] {{
            background-color: #ffffff !important;
            color: #1e293b !important;
            border: 1px solid #cbd5e1 !important;
            box-shadow: 0 1px 2px rgba(15, 23, 42, 0.05) !important;
        }}
        .stButton button[data-testid="stBaseButton-secondary"]:hover,
        .stDownloadButton button[data-testid="stBaseButton-secondary"]:hover {{
            background-color: #eff6ff !important;
            border-color: #93c5fd !important;
            color: #1d4ed8 !important;
        }}
        .stButton button[data-testid="stBaseButton-primary"],
        .stButton button[kind="primary"],
        .stDownloadButton button[data-testid="stBaseButton-primary"],
        .stDownloadButton button[kind="primary"] {{
            background-color: #1d4ed8 !important;
            color: #ffffff !important;
            border: 1px solid #1d4ed8 !important;
            box-shadow: 0 2px 6px rgba(29, 78, 216, 0.25) !important;
        }}
        .stButton button[data-testid="stBaseButton-primary"] p,
        .stButton button[kind="primary"] p,
        .stDownloadButton button[data-testid="stBaseButton-primary"] p,
        .stDownloadButton button[kind="primary"] p {{
            color: #ffffff !important;
        }}
        .stButton button[data-testid="stBaseButton-secondary"] p,
        .stButton button[kind="secondary"] p,
        .stDownloadButton button[data-testid="stBaseButton-secondary"] p,
        .stDownloadButton button[kind="secondary"] p {{
            color: #1e293b !important;
        }}

        /* 툴팁 가독성 보정 */
        [data-testid="stTooltipContent"] {{
            background-color: #1e293b !important;
            color: #ffffff !important;
        }}
        [data-testid="stTooltipContent"] * {{
            color: #ffffff !important;
        }}

        /* Expander 라이트 스타일 */
        [data-testid="stExpander"] {{
            background-color: #ffffff !important;
            border: 1px solid #e2e8f0 !important;
            border-radius: 12px !important;
            margin-bottom: 10px !important;
        }}
        [data-testid="stExpander"] summary,
        [data-testid="stExpander"] summary p {{
            color: #1e293b !important;
            font-weight: 700 !important;
        }}

        /* 알림창 라이트 가독성 */
        [data-testid="stAlert"] {{
            border-radius: 12px !important;
            border: 1px solid #cbd5e1 !important;
        }}
        [data-testid="stAlert"] > div {{
            background-color: #fffbeb !important;
            color: #78350f !important;
            border-radius: 12px !important;
        }}
        [data-testid="stAlert"] p,
        [data-testid="stAlert"] span,
        [data-testid="stAlert"] div {{
            color: #1e293b !important;
            font-weight: 600 !important;
        }}

        /* 초간결 상단 슬림 배너 */
        .app-hero {{
            background: linear-gradient(135deg, #0f172a 0%, #1d4ed8 100%);
            color: #ffffff;
            border-radius: 14px;
            padding: 11px 15px;
            margin-bottom: 10px;
            box-shadow: 0 4px 14px rgba(29, 78, 216, 0.16);
        }}
        .app-hero-top {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 8px;
            flex-wrap: wrap;
        }}
        .app-hero-title {{
            font-size: 1.08rem;
            font-weight: 800;
            letter-spacing: -0.02em;
            color: #ffffff !important;
            line-height: 1.25;
        }}
        .app-hero-sub {{
            font-size: 0.78rem;
            color: rgba(255,255,255,0.88) !important;
            margin-top: 3px;
        }}
        .sync-chip {{
            display: inline-block;
            padding: 2px 9px;
            border-radius: 999px;
            font-size: 0.72rem;
            font-weight: 700;
            background: rgba(255,255,255,0.2);
            color: #ffffff !important;
            border: 1px solid rgba(255,255,255,0.3);
            white-space: nowrap;
        }}

        /* 동별 요약 및 전체 합계(A동·B동·합계) 컴팩트 카드 */
        .subtotal-card {{
            background: #ffffff;
            border: 1px solid #cbd5e1;
            border-radius: 14px;
            padding: 11px 12px 9px 12px;
            margin: 6px 0 10px 0;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04);
        }}
        .subtotal-header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 6px;
            font-size: 0.9rem;
            font-weight: 800;
            color: #0f172a;
            margin-bottom: 8px;
            padding-bottom: 6px;
            border-bottom: 1px solid #e2e8f0;
        }}
        .fin-strip {{
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 6px;
            margin-bottom: 8px;
        }}
        @media (min-width: 720px) {{
            .fin-strip {{
                grid-template-columns: repeat(4, minmax(0, 1fr));
            }}
        }}
        .fin-box {{
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-left: 4px solid var(--fin-color, #1d4ed8);
            border-radius: 9px;
            padding: 6px 9px;
            min-width: 0;
        }}
        .fin-k {{
            font-size: 0.7rem;
            font-weight: 700;
            color: #64748b;
        }}
        .fin-v {{
            font-size: 0.98rem;
            font-weight: 900;
            color: #0f172a;
            margin-top: 1px;
            line-height: 1.2;
        }}
        .fin-sub {{
            font-size: 0.68rem;
            color: #64748b;
            margin-top: 1px;
        }}
        .subtotal-table {{
            width: 100%;
            border-collapse: collapse;
            table-layout: fixed;
            font-size: 0.75rem;
            color: #0f172a;
        }}
        @media (min-width: 900px) {{
            .subtotal-table {{
                font-size: 0.85rem;
            }}
        }}
        .subtotal-table th {{
            background: #f1f5f9;
            color: #334155;
            font-weight: 800;
            padding: 5px 2px;
            text-align: center;
            border-bottom: 2px solid #cbd5e1;
            line-height: 1.2;
        }}
        .subtotal-table td {{
            padding: 6px 2px;
            text-align: center;
            border-bottom: 1px solid #e2e8f0;
            vertical-align: middle;
            line-height: 1.25;
            word-break: break-word;
        }}
        .subtotal-table tr.tot-row td {{
            background: #eff6ff;
            border-top: 2px solid #93c5fd;
            border-bottom: none;
            font-weight: 800;
        }}
        .sub-cap {{
            display: block;
            font-size: 0.65rem;
            color: #64748b;
            font-weight: 600;
        }}

        /* 핵심 관리 요약 카드 4개: 모바일 2x2, 데스크탑 4x1 */
        .kpi-grid {{
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 8px;
            margin: 6px 0 10px 0;
        }}
        @media (min-width: 720px) {{
            .kpi-grid {{
                grid-template-columns: repeat(4, minmax(0, 1fr));
            }}
        }}
        .kpi-card {{
            background: #ffffff;
            border-radius: 12px;
            padding: 10px 11px;
            border: 1px solid #e2e8f0;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04);
            position: relative;
            overflow: hidden;
            min-width: 0;
        }}
        .kpi-card::before {{
            content: "";
            position: absolute;
            top: 0; left: 0; right: 0;
            height: 4px;
            background: var(--accent, #2563eb);
        }}
        .kpi-label {{
            font-size: 0.76rem;
            font-weight: 700;
            color: #475569;
            margin-bottom: 2px;
        }}
        .kpi-value {{
            font-size: 1.24rem;
            font-weight: 900;
            color: #0f172a;
            line-height: 1.2;
        }}
        .kpi-sub {{
            font-size: 0.71rem;
            color: #64748b;
            margin-top: 2px;
            line-height: 1.3;
        }}

        /* 호실 카드 */
        .unit-card {{
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-left: 5px solid var(--card-accent, #2563eb);
            border-radius: 13px;
            padding: 12px 13px;
            margin-bottom: 6px;
            box-shadow: 0 2px 5px rgba(15, 23, 42, 0.04);
        }}
        .unit-head {{
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            gap: 6px;
            flex-wrap: wrap;
            margin-bottom: 7px;
        }}
        .unit-title {{
            font-size: 1.02rem;
            font-weight: 800;
            color: #0f172a;
            line-height: 1.3;
        }}
        .unit-tenant {{
            font-weight: 700;
            color: #334155;
            margin-left: 4px;
        }}
        .pill-row {{
            display: flex;
            flex-wrap: wrap;
            gap: 4px;
        }}
        .pill {{
            display: inline-flex;
            align-items: center;
            padding: 2px 7px;
            border-radius: 999px;
            font-size: 0.72rem;
            font-weight: 700;
            line-height: 1.35;
            white-space: nowrap;
        }}
        .pill-paid {{ background: #dcfce7; color: #166534; }}
        .pill-unpaid {{ background: #fee2e2; color: #b91c1c; }}
        .pill-vacant {{ background: #e2e8f0; color: #475569; }}
        .pill-exp-red {{ background: #ffedd5; color: #c2410c; }}
        .pill-exp-ok {{ background: #f1f5f9; color: #475569; }}
        .pill-rep-done {{ background: #dbeafe; color: #1d4ed8; }}
        .pill-rep-miss {{ background: #fef3c7; color: #b45309; }}
        .pill-rep-na {{ background: #f1f5f9; color: #64748b; }}

        .unit-meta-grid {{
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 5px 8px;
            background: #f8fafc;
            border-radius: 9px;
            padding: 8px 9px;
            font-size: 0.82rem;
            color: #1e293b;
        }}
        .unit-meta-item {{
            min-width: 0;
            word-break: keep-all;
        }}
        .unit-meta-k {{
            font-size: 0.7rem;
            color: #64748b;
            display: block;
        }}
        .unit-meta-v {{
            font-weight: 700;
            color: #0f172a;
        }}
        .unit-note {{
            margin-top: 6px;
            padding: 6px 9px;
            background: #fffbeb;
            border: 1px solid #fde68a;
            border-radius: 8px;
            font-size: 0.78rem;
            color: #78350f;
            word-break: break-word;
        }}
        .quick-link-row {{
            display: flex;
            flex-wrap: wrap;
            gap: 6px;
            margin-top: 7px;
        }}
        .qlink {{
            display: inline-flex;
            align-items: center;
            gap: 4px;
            padding: 5px 10px;
            border-radius: 8px;
            font-size: 0.78rem;
            font-weight: 700;
            text-decoration: none !important;
            border: 1px solid #cbd5e1;
            background: #ffffff;
            color: #1e293b !important;
        }}
        .qlink-call {{ background: #eff6ff; border-color: #bfdbfe; color: #1d4ed8 !important; }}
        .qlink-sms {{ background: #f0fdf4; border-color: #bbf7d0; color: #15803d !important; }}

        /* 탭 바 */
        .stTabs [data-baseweb="tab-list"] {{
            gap: 3px;
            flex-wrap: wrap !important;
            background: #ffffff !important;
            padding: 4px;
            border-radius: 11px;
            border: 1px solid #cbd5e1;
        }}
        .stTabs [data-baseweb="tab"] {{
            border-radius: 8px !important;
            padding: 6px 10px !important;
            font-weight: 700 !important;
            font-size: 0.84rem !important;
            flex-grow: 1;
            justify-content: center;
            color: #475569 !important;
            background: transparent !important;
        }}
        .stTabs [data-baseweb="tab"] p {{
            color: #475569 !important;
            font-weight: 700 !important;
        }}
        .stTabs [data-baseweb="tab"][aria-selected="true"] {{
            background: #eff6ff !important;
            color: #1d4ed8 !important;
        }}
        .stTabs [data-baseweb="tab"][aria-selected="true"] p {{
            color: #1d4ed8 !important;
        }}
        .stTabs [data-baseweb="tab-highlight"] {{
            background-color: #1d4ed8 !important;
        }}

        /* 법령 상세 박스 */
        .law-detail-box {{
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 13px;
            font-size: 0.9rem;
            line-height: 1.65;
            overflow-wrap: break-word;
        }}
    </style>
    """,
    unsafe_allow_html=True,
)

# ==============================================================================
# 3. 사이드바 메뉴 (기준 연/월 · 구글 시트 저장/불러오기 · 글씨 크기 · CSV 백업)
# ==============================================================================
sel_year = int(st.session_state["sel_year"])
sel_month = int(st.session_state["sel_month"])
active_script_url = get_active_apps_script_url()
last_sync_at = db.get_setting("last_sync_at", "")
last_sync_dir = db.get_setting("last_sync_dir", "")

with st.sidebar:
    st.markdown("### 🏢 회기동 관리 메뉴")
    st.caption("스마트폰에서는 좌측 상단 `>` 버튼으로 열고 닫을 수 있습니다.")

    st.markdown("#### 📅 기준 연 · 월")
    sb_y, sb_m = st.columns(2)
    with sb_y:
        year_opts = [2024, 2025, 2026, 2027, 2028]
        if sel_year not in year_opts:
            year_opts.append(sel_year)
            year_opts.sort()
        new_year = st.selectbox("연도", year_opts, index=year_opts.index(sel_year), label_visibility="collapsed")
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
        if st.button("◀ 이전 달", use_container_width=True):
            ny, nm = (sel_year - 1, 12) if sel_month == 1 else (sel_year, sel_month - 1)
            st.session_state["sel_year"] = ny
            st.session_state["sel_month"] = nm
            st.rerun()
    with mv_r:
        if st.button("다음 달 ▶", use_container_width=True):
            ny, nm = (sel_year + 1, 1) if sel_month == 12 else (sel_year, sel_month + 1)
            st.session_state["sel_year"] = ny
            st.session_state["sel_month"] = nm
            st.rerun()

    st.divider()

    st.markdown("#### ☁️ 구글 시트 동기화")
    if active_script_url and last_sync_at:
        st.caption(f"최근: {last_sync_at[5:16]} ({last_sync_dir})")
    elif active_script_url:
        st.caption("연결 상태: 구글 시트 URL 연결됨")
    else:
        st.caption("연결 상태: 내장 DB 사용중")

    if st.button("⬆️ 구글 시트로 저장", type="primary", use_container_width=True, key="sb_push"):
        if not active_script_url:
            st.warning("먼저 [⚙️ 설정/연동 안내] 탭에서 웹앱 URL을 연결해 주세요.")
        else:
            with st.spinner("구글 시트 저장 중..."):
                ok, msg = sync_mod.push_to_google_sheet(active_script_url, sel_year, sel_month)
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)

    if st.button("⬇️ 구글 시트에서 불러오기", use_container_width=True, key="sb_pull"):
        if not active_script_url:
            st.warning("먼저 [⚙️ 설정/연동 안내] 탭에서 웹앱 URL을 연결해 주세요.")
        else:
            with st.spinner("구글 시트 불러오는 중..."):
                ok, msg = sync_mod.pull_from_google_sheet(active_script_url, sel_year, sel_month)
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)

    st.divider()

    st.markdown("#### 🔍 화면 글씨 크기")
    f_opts = ["보통", "크게", "아주 크게"]
    cur_f = st.session_state["font_mode"] if st.session_state["font_mode"] in f_opts else "크게"
    new_f = st.radio("글씨 크기", f_opts, index=f_opts.index(cur_f), horizontal=True, label_visibility="collapsed")
    if new_f != st.session_state["font_mode"]:
        st.session_state["font_mode"] = new_f
        db.set_setting("font_scale", new_f)
        st.rerun()
    st.caption("💡 스마트폰에서는 두 손가락으로 화면을 자유롭게 확대·축소할 수 있습니다.")

# 데이터 로드 (사이드바 연/월 반영)
sel_year = int(st.session_state["sel_year"])
sel_month = int(st.session_state["sel_month"])
units = db.get_contracts_with_status(sel_year, sel_month)
metrics = db.compute_dashboard_metrics(units)

with st.sidebar:
    st.divider()
    csv_bytes_sb = sync_mod.export_units_to_csv_bytes(units, sel_year, sel_month)
    st.download_button(
        "📥 전체 39가구 CSV 백업",
        data=csv_bytes_sb,
        file_name=f"회기동_임대관리_{sel_year}{sel_month:02d}_{today.strftime('%Y%m%d')}.csv",
        mime="text/csv",
        use_container_width=True,
    )

# ==============================================================================
# 4. 간결한 메인 상단 헤더 (연/월·시트 버튼은 사이드바로 이동해 모바일 초간결화)
# ==============================================================================
sync_badge_txt = (
    f"☁️ 시트 연동 · {last_sync_at[5:16]}" if (active_script_url and last_sync_at)
    else ("☁️ 시트 연결됨" if active_script_url else "💾 내장 DB")
)

st.markdown(
    f'<div class="app-hero">'
    f'<div class="app-hero-top">'
    f'<div class="app-hero-title">🏢 회기동 39가구 임대관리 · {sel_year}년 {sel_month}월</div>'
    f'<span class="sync-chip">{html_lib.escape(sync_badge_txt)}</span>'
    f'</div>'
    f'<div class="app-hero-sub">'
    f'총 보증금 {db.format_eok(metrics["total_deposit"])} · '
    f'완납 {metrics["paid_count"]}/{metrics["occupied_count"]}호 ({db.format_manwon(metrics["paid_total"])} / {db.format_manwon(metrics["expected_total"])}) · '
    f'좌측 상단(>) 메뉴에서 월변경·시트저장'
    f'</div>'
    f'</div>',
    unsafe_allow_html=True,
)

# ==============================================================================
# 5. 메인 5개 탭
# ==============================================================================
tab_main, tab_repairs, tab_cal, tab_law, tab_settings = st.tabs(
    ["🏠 호실·수납", "🔧 수리·보수", "📅 일정·캘린더", "⚖️ 법령·판례", "⚙️ 설정/연동"]
)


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

    if u["expiry_state"] in ("expired", "soon") and not u["is_vacant"]:
        exp_pill = f'<span class="pill pill-exp-red">⏰ {html_lib.escape(u["expiry_badge"])}</span>'
    else:
        exp_pill = f'<span class="pill pill-exp-ok">📅 {html_lib.escape(u["expiry_badge"])}</span>'

    if u["report_status"] == "완료":
        rep_pill = '<span class="pill pill-rep-done">신고완료</span>'
    elif u["report_status"] == "대상아님":
        rep_pill = '<span class="pill pill-rep-na">신고제외</span>'
    else:
        rep_pill = '<span class="pill pill-rep-miss">신고미완료</span>'

    period_str = f"{u['start_date'] or '미입력'} ~ {u['expiry_date'] or '미입력'}"
    rent_str = (
        f"월 {db.format_manwon(u['rent'])} + 관 {db.format_manwon(u['maintenance_fee'])}"
        if u["rent"] > 0
        else f"전세 + 관 {db.format_manwon(u['maintenance_fee'])}"
    )
    note_html = ""
    note_parts = []
    if u["note"]:
        note_parts.append(f"📝 {u['note']}")
    if u["repair_count"] > 0:
        note_parts.append(f"🔧 수리 {u['repair_count']}건 ({u['repair_summary']})")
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
        f'<div class="pill-row">{pay_pill}{exp_pill}{rep_pill}</div>'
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
                st.success(f"{e_dong} {e_room}호 저장 완료!")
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
# TAB 1: 호실·수납 (동별 합계 + 핵심 4카드 + 간결 1줄 필터 + 반응형 2열/1열 호실 카드)
# ------------------------------------------------------------------------------
with tab_main:
    # 1) 원래 화면 복원: A동·B동·전체 보증금/월세/관리비/수납 합계
    dong_rows = db.compute_dong_subtotals(units)
    tr_html_parts = []
    for dr in dong_rows:
        row_cls = ' class="tot-row"' if dr["is_total"] else ""
        dep_color = "#0a58ca" if dr["is_total"] else "#1d4ed8"
        unp_color = "#dc2626" if dr["total_unpaid"] > 0 else "#334155"
        tr_html_parts.append(
            f"<tr{row_cls}>"
            f"<td><b>{html_lib.escape(dr['label'])}</b><span class='sub-cap'>({dr['total_count']}호)</span></td>"
            f"<td><b style='color:{dep_color};'>{db.format_eok(dr['deposit'])}</b><span class='sub-cap'>{db.format_won(dr['deposit'])}</span></td>"
            f"<td><b>{db.format_man_short(dr['total_target'])}</b><span class='sub-cap'>월{db.format_man_short(dr['rent'])}/관{db.format_man_short(dr['maint'])}</span></td>"
            f"<td style='color:#15803d; font-weight:800;'>{db.format_man_short(dr['total_collected'])}</td>"
            f"<td style='color:{unp_color}; font-weight:800;'>{db.format_man_short(dr['total_unpaid'])}</td>"
            f"<td><b>{dr['unpaid_count']}/{dr['total_count']}</b></td>"
            f"<td><b>{dr['rate']}%</b></td>"
            f"</tr>"
        )
    subtotal_html = (
        '<div class="subtotal-card">'
        f'<div class="subtotal-header">'
        f'<span>📊 동별 요약 · 전체 합계 (A동 · B동 · 합계)</span>'
        f'<span style="font-size:0.76rem; color:#1d4ed8;">{sel_year}년 {sel_month}월</span>'
        f'</div>'
        '<div class="fin-strip">'
        f'<div class="fin-box" style="--fin-color:#1d4ed8;">'
        f'<div class="fin-k">💰 총 보증금</div>'
        f'<div class="fin-v" style="color:#1d4ed8;">{db.format_eok(metrics["total_deposit"])}</div>'
        f'<div class="fin-sub">{db.format_won(metrics["total_deposit"])}</div>'
        f'</div>'
        f'<div class="fin-box" style="--fin-color:#7c3aed;">'
        f'<div class="fin-k">🏢 월 임대료(월세)</div>'
        f'<div class="fin-v">{db.format_manwon(metrics["total_rent"])}</div>'
        f'<div class="fin-sub">{db.format_won(metrics["total_rent"])}</div>'
        f'</div>'
        f'<div class="fin-box" style="--fin-color:#0284c7;">'
        f'<div class="fin-k">🧾 월 관리비</div>'
        f'<div class="fin-v">{db.format_manwon(metrics["total_maint"])}</div>'
        f'<div class="fin-sub">합계 {db.format_manwon(metrics["expected_total"])}</div>'
        f'</div>'
        f'<div class="fin-box" style="--fin-color:#16a34a;">'
        f'<div class="fin-k">✅ {sel_month}월 수납</div>'
        f'<div class="fin-v" style="color:#15803d;">{db.format_manwon(metrics["paid_total"])}</div>'
        f'<div class="fin-sub">수납율 {metrics["collection_rate"]}% ({metrics["paid_count"]}/{metrics["occupied_count"]}호)</div>'
        f'</div>'
        '</div>'
        '<table class="subtotal-table">'
        '<colgroup>'
        '<col style="width:15%;" /><col style="width:23%;" /><col style="width:20%;" />'
        '<col style="width:11%;" /><col style="width:11%;" /><col style="width:10%;" /><col style="width:10%;" />'
        '</colgroup>'
        '<thead><tr>'
        '<th>구분</th><th>총 보증금</th><th>대상액<br/>(월세/관리비)</th>'
        '<th>수납액</th><th>미납액</th><th>미납</th><th>수납율</th>'
        '</tr></thead>'
        f'<tbody>{"".join(tr_html_parts)}</tbody>'
        '</table>'
        '</div>'
    )
    st.markdown(subtotal_html, unsafe_allow_html=True)

    # 2) 핵심 관리 요약 카드 4개 (모바일 2x2 · 데스크탑 4x1)
    unpaid_accent = "#dc2626" if metrics["unpaid_count"] > 0 else "#16a34a"
    exp_accent = "#ea580c" if metrics["expiring_2m_count"] > 0 else "#0284c7"
    rep_accent = "#d97706" if metrics["unreported_count"] > 0 else "#16a34a"

    kpi_html = (
        '<div class="kpi-grid">'
        '<div class="kpi-card" style="--accent:#2563eb;">'
        '<div class="kpi-label">🏠 입주 현황</div>'
        f'<div class="kpi-value">{metrics["occupied_count"]} / {metrics["total_count"]}호</div>'
        f'<div class="kpi-sub">입주율 {metrics["occupancy_rate"]}% · 공실 {metrics["vacant_count"]}호</div>'
        '</div>'
        f'<div class="kpi-card" style="--accent:{unpaid_accent};">'
        '<div class="kpi-label">💳 당월 미납 호실</div>'
        f'<div class="kpi-value" style="color:{unpaid_accent};">{metrics["unpaid_count"]}호</div>'
        f'<div class="kpi-sub">미납 {db.format_manwon(metrics["unpaid_total"])} · 완납 {metrics["paid_count"]}호</div>'
        '</div>'
        f'<div class="kpi-card" style="--accent:{exp_accent};">'
        '<div class="kpi-label">⏰ 2개월 이내 만기</div>'
        f'<div class="kpi-value" style="color:{exp_accent};">{metrics["expiring_2m_count"]}호</div>'
        f'<div class="kpi-sub">60일 내 · 경과 {metrics["expired_count"]}호</div>'
        '</div>'
        f'<div class="kpi-card" style="--accent:{rep_accent};">'
        '<div class="kpi-label">📋 임대차신고 미완료</div>'
        f'<div class="kpi-value" style="color:{rep_accent};">{metrics["unreported_count"]}호</div>'
        f'<div class="kpi-sub">입주 {metrics["occupied_count"]}호 중</div>'
        '</div>'
        '</div>'
    )
    st.markdown(kpi_html, unsafe_allow_html=True)

    # 3) 간결한 1줄 통합 필터바 (데스크탑 3열 나란히 · 모바일 깔끔하게 압축)
    filter_choices = [
        ("전체", f"전체 ({metrics['total_count']}호)"),
        ("당월 미납", f"🔴 당월 미납 ({metrics['unpaid_count']}호)"),
        ("2개월 이내 만기", f"⏰ 2개월 이내 만기 ({metrics['expiring_2m_count']}호)"),
        ("임대차신고 미완료", f"📋 임대차신고 미완료 ({metrics['unreported_count']}호)"),
        ("입주중", f"🏠 입주중 ({metrics['occupied_count']}호)"),
        ("공실", f"⬜ 공실 ({metrics['vacant_count']}호)"),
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
            format_func=lambda d: f"{'🏘️ ' if d == '전체' else ('🏠 ' if d == 'A동' else '🏢 ')}{d} ({dong_counts.get(d, 0)}호)",
            label_visibility="collapsed",
        )
        if sel_dong != st.session_state["dong_filter"]:
            st.session_state["dong_filter"] = sel_dong
            st.rerun()
    with fc3:
        search_q = st.text_input(
            "검색",
            placeholder="🔍 호실(201), 임차인, 연락처, 비고 검색...",
            label_visibility="collapsed",
        ).strip()

    # 필터 적용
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

    st.caption(f"표시 중: **{filter_labels.get(active_flt, active_flt)}** · **{active_dong}** · 총 **{len(filtered_units)}호실**")

    # 4) 호실 카드 리스트 (데스크탑 2열 그리드 · 스마트폰 자동 1열 풀폭!)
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

    st.divider()

    # 5) 새 호실 추가 & 전체 표 보기
    b_c1, b_c2 = st.columns(2)
    with b_c1:
        with st.expander("➕ 새 호실 / 계약 추가"):
            with st.form("add_new_contract"):
                nc1, nc2 = st.columns(2)
                with nc1:
                    n_dong = st.selectbox("동", ["A동", "B동", "기타"])
                    n_tenant = st.text_input("임차인명", placeholder="홍길동 (공실이면 공실)")
                    n_dep = st.number_input("보증금 (원)", min_value=0, step=1000000, value=10000000)
                    n_start = st.text_input("계약시작일", value=today.isoformat())
                with nc2:
                    n_room = st.text_input("호수", placeholder="예: 501")
                    n_phone = st.text_input("연락처", placeholder="010-0000-0000")
                    n_rent = st.number_input("월세 (원)", min_value=0, step=10000, value=450000)
                    n_exp = st.text_input("계약만기일", value=(today + datetime.timedelta(days=730)).isoformat())
                nc3, nc4 = st.columns(2)
                with nc3:
                    n_mfee = st.number_input("관리비 (원)", min_value=0, step=10000, value=80000)
                with nc4:
                    n_rep = st.selectbox("주택임대차신고여부", ["미완료", "완료", "대상아님"])
                n_note = st.text_area("비고 (민원·수선이력)", height=70)
                if st.form_submit_button("✅ 호실 추가", type="primary", use_container_width=True):
                    if not n_room.strip():
                        st.error("호수를 입력해 주세요.")
                    else:
                        db.upsert_contract(
                            {
                                "dong": n_dong,
                                "room": n_room.strip(),
                                "tenant_name": n_tenant.strip() or "공실",
                                "phone": n_phone.strip(),
                                "deposit": int(n_dep),
                                "rent": int(n_rent),
                                "maintenance_fee": int(n_mfee),
                                "start_date": n_start.strip(),
                                "expiry_date": n_exp.strip(),
                                "report_status": n_rep,
                                "occupancy_status": "공실" if not n_tenant.strip() or "공실" in n_tenant else "입주",
                                "note": n_note.strip(),
                            }
                        )
                        st.success(f"{n_dong} {n_room}호가 추가되었습니다.")
                        st.rerun()
    with b_c2:
        with st.expander("📊 전체 39가구 통합 표 보기 (PC용)"):
            df_all = sync_mod.build_export_dataframe(units, sel_year, sel_month)
            display_cols = [
                "호실", "입주상태", "임차인명", "연락처", "보증금", "월세", "관리비",
                "계약시작일", "계약만기일", "주택임대차신고여부", "당월수납상태", "비고(민원·수선이력)",
            ]
            st.dataframe(df_all[display_cols], width="stretch", hide_index=True)

# ------------------------------------------------------------------------------
# TAB 2: 수리·보수 이력 관리
# ------------------------------------------------------------------------------
with tab_repairs:
    repairs = db.list_repairs()
    total_repair_cost = sum(db.parse_int_safe(r.get("cost", 0)) for r in repairs)

    st.markdown(
        '<div class="kpi-grid">'
        '<div class="kpi-card" style="--accent:#0284c7;">'
        '<div class="kpi-label">🔧 누적 수리 건수</div>'
        f'<div class="kpi-value">{len(repairs)}건</div>'
        '<div class="kpi-sub">회기동 A·B동 전체</div>'
        '</div>'
        '<div class="kpi-card" style="--accent:#ea580c;">'
        '<div class="kpi-label">💰 누적 수리 비용</div>'
        f'<div class="kpi-value">{db.format_manwon(total_repair_cost)}</div>'
        f'<div class="kpi-sub">{db.format_won(total_repair_cost)}</div>'
        '</div>'
        '</div>',
        unsafe_allow_html=True,
    )

    with st.expander("➕ 새 수리·보수 내역 등록", expanded=False):
        with st.form("add_repair_form"):
            rc1, rc2 = st.columns(2)
            with rc1:
                r_dong = st.selectbox("동", ["A동", "B동", "공통"])
                r_date = st.date_input("수리일자", value=today)
                r_cat = st.selectbox("분류", ["보수공사/수리", "배관/누수", "전기/조명", "도배/장판", "가전/보일러", "기타"])
            with rc2:
                r_room = st.text_input("호수", value="공통", placeholder="예: 201 또는 공통")
                r_cost = st.number_input("비용 (원)", min_value=0, step=10000, value=0)
                r_title = st.text_input("제목", placeholder="예: 싱크대 수전 교체")
            r_desc = st.text_area("상세 내역 및 업체 연락처", height=75)
            up_photo = st.file_uploader("📷 수리 현장 사진 (선택)", type=["jpg", "jpeg", "png", "webp"])
            up_receipt = st.file_uploader("🧾 영수증 사진 (선택)", type=["jpg", "jpeg", "png", "webp"])
            also_sched = st.checkbox("📅 일정·캘린더에도 자동 기록", value=True)
            if st.form_submit_button("💾 수리 내역 저장", type="primary", use_container_width=True):
                photo_fn = db.save_uploaded_repair_image(up_photo, "repair")
                receipt_fn = db.save_uploaded_repair_image(up_receipt, "receipt")
                db.add_repair(
                    dong=r_dong,
                    room=r_room.strip() or "공통",
                    repair_date=r_date.isoformat(),
                    category=r_cat,
                    title=r_title.strip() or r_cat,
                    description=r_desc.strip(),
                    cost=int(r_cost),
                    photo_path=photo_fn,
                    receipt_path=receipt_fn,
                    also_add_schedule=also_sched,
                )
                st.success("수리·보수 내역이 등록되었습니다.")
                st.rerun()

    if not repairs:
        st.info("등록된 수리·보수 이력이 없습니다.")
    else:
        for r in repairs:
            rm_disp = r["room"] if r["room"] in ("공통", "전체") or str(r["room"]).endswith("호") else f"{r['room']}호"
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
                f'<span class="pill pill-exp-red">{db.format_won(r["cost"])}</span></div>'
                f'</div>'
                f'<div style="font-size:0.84rem; color:#475569;">📅 {html_lib.escape(str(r["repair_date"]))}{desc_part}</div>'
                f'<div class="quick-link-row"><a class="qlink qlink-call" href="{glink}" target="_blank">📅 구글 캘린더 등록</a></div>'
                f'</div>',
                unsafe_allow_html=True,
            )
            p_path = db.resolve_repair_image_path(r.get("photo_path", ""))
            rec_path = db.resolve_repair_image_path(r.get("receipt_path", ""))
            if p_path or rec_path:
                img_c1, img_c2 = st.columns(2)
                if p_path:
                    with img_c1:
                        st.image(p_path, caption="📷 수리 현장 사진", width="stretch")
                if rec_path:
                    with img_c2:
                        st.image(rec_path, caption="🧾 영수증 사진", width="stretch")
            if st.button("🗑️ 삭제", key=f"del_rep_{r['id']}"):
                db.delete_repair(int(r["id"]))
                st.rerun()

# ------------------------------------------------------------------------------
# TAB 3: 일정 및 구글 캘린더 연동
# ------------------------------------------------------------------------------
with tab_cal:
    pro_email = db.get_setting("pro_google_email", db.DEFAULT_PRO_GOOGLE_EMAIL)
    st.caption(f"연동 구글 캘린더 계정: **{pro_email}**")

    with st.expander("➕ 새 일정 등록", expanded=False):
        with st.form("add_sched_form"):
            sc1, sc2 = st.columns(2)
            with sc1:
                s_dong = st.selectbox("동", ["공통", "A동", "B동"])
                s_date = st.date_input("일정 날짜", value=today)
            with sc2:
                s_room = st.text_input("호수", value="공통")
                s_title = st.text_input("일정 제목", placeholder="예: A동 203호 재계약 미팅")
            s_desc = st.text_area("상세 메모", height=70)
            if st.form_submit_button("💾 일정 저장", type="primary", use_container_width=True):
                if not s_title.strip():
                    st.error("일정 제목을 입력해 주세요.")
                else:
                    db.add_schedule(s_dong, s_room.strip() or "공통", s_title.strip(), s_date.isoformat(), s_desc.strip())
                    st.success("일정이 저장되었습니다.")
                    st.rerun()

    schedules = db.list_schedules()
    if schedules:
        st.markdown(f"**등록된 일정 ({len(schedules)}건)**")
        for s in schedules:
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
                f'<span class="pill pill-rep-done">📅 {html_lib.escape(str(s["event_date"]))}</span>'
                f'</div>'
                f'<div style="font-size:0.84rem; color:#475569;">🏠 {html_lib.escape(str(s["dong"]))} {html_lib.escape(str(s["room"]))}{desc_part}</div>'
                f'<div class="quick-link-row"><a class="qlink qlink-call" href="{glink}" target="_blank">📅 구글 캘린더에 추가</a></div>'
                f'</div>',
                unsafe_allow_html=True,
            )
            if st.button("🗑️ 일정 삭제", key=f"del_sc_{s['id']}"):
                db.delete_schedule(int(s["id"]))
                st.rerun()
    else:
        st.info("등록된 일정이 없습니다.")

    with st.expander("🗓️ 구글 캘린더 보기", expanded=False):
        embed_url = (
            f"https://calendar.google.com/calendar/embed?src={urllib.parse.quote(pro_email)}"
            "&src=ko.south_korea%23holiday%40group.v.calendar.google.com&ctz=Asia%2FSeoul"
        )
        if hasattr(st, "iframe"):
            st.iframe(embed_url, height=500)
        else:
            components.iframe(embed_url, height=500, scrolling=True)

# ------------------------------------------------------------------------------
# TAB 4: 임대차 법령·판례 검색
# ------------------------------------------------------------------------------
with tab_law:
    st.markdown("**⚖️ 임대차 관련 법령 · 판례 빠른 조회**")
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
        with st.expander(f"📄 {title}"):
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
# TAB 5: 설정 / 구글 시트 연동 안내 / CSV 백업·복원
# ------------------------------------------------------------------------------
with tab_settings:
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
