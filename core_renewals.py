import base64
import datetime
import html as html_lib
import io
import json
import re
import urllib.parse
import uuid
import zlib
from typing import Any, Callable, Dict, List, Optional, Tuple

import streamlit as st

import core_db as db
import core_sync as sync_mod

try:
    from PIL import Image, ImageOps
    HAS_PIL = True
except Exception:
    HAS_PIL = False

RENEWALS_VER = "9.0"

COMPLETED_RENEWAL_STATUSES = {
    "문자합의완료",
    "계약서작성완료",
    "임대차신고완료",
}

DATE_PICKER_MIN = datetime.date(2015, 1, 1)
DATE_PICKER_MAX = datetime.date(2050, 12, 31)

RENEWAL_STATUS_STYLES: Dict[str, Tuple[str, str, str]] = {
    "만기임박(협의전)": ("#fff7ed", "#c2410c", "#fed7aa"),
    "연장협의중": ("#eff6ff", "#1d4ed8", "#bfdbfe"),
    "문자합의완료": ("#f0fdf4", "#15803d", "#bbf7d0"),
    "계약서작성완료": ("#eef2ff", "#4338ca", "#c7d2fe"),
    "임대차신고완료": ("#ecfdf5", "#047857", "#6ee7b7"),
}


# ==============================================================================
# 1. A동·B동 연동 호실 드롭다운 헬퍼
# ==============================================================================
def _room_sort_key(u: Dict[str, Any]) -> Tuple[int, str]:
    room_str = str(u.get("room") or "").replace("호", "").strip()
    digits = re.sub(r"[^0-9]", "", room_str)
    return (int(digits) if digits else 99999, room_str)


def get_dong_options(units: List[Dict[str, Any]]) -> List[str]:
    found = sorted({str(u.get("dong") or "").strip() for u in units if str(u.get("dong") or "").strip()})
    ordered = [d for d in ("A동", "B동") if d in found]
    for d in found:
        if d not in ordered:
            ordered.append(d)
    return ordered or ["A동", "B동"]


def get_sorted_rooms_for_dong(units: List[Dict[str, Any]], dong: str) -> List[Dict[str, Any]]:
    matched = [u for u in units if str(u.get("dong") or "").strip() == str(dong or "").strip()]
    matched.sort(key=_room_sort_key)
    return matched


def format_room_option_label(u: Dict[str, Any]) -> str:
    rm = str(u.get("room") or "").replace("호", "").strip()
    if u.get("is_vacant") or not str(u.get("tenant_name") or "").strip() or "공실" in str(u.get("tenant_name") or ""):
        return f"{rm}호 (공실)"
    return f"{rm}호 ({str(u.get('tenant_name') or '').strip()})"


# ==============================================================================
# 2. 이미지 자동 리사이징(가로 800px 이하 JPEG) & 다중 누적 Base64 인코딩/디코딩
# ==============================================================================
def compress_image_to_jpeg_bytes(
    raw_bytes: bytes, max_width: int = 800, max_b64_chars: int = 44000
) -> bytes:
    """업로드 이미지를 가로 800px 이하 JPEG로 자동 압축하여 구글 시트 단일 셀 한도(50,000자) 내에 맞춥니다."""
    if not HAS_PIL:
        return raw_bytes
    try:
        img = Image.open(io.BytesIO(raw_bytes))
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode == "P":
                img = img.convert("RGBA")
            bg.paste(img, mask=img.split()[-1] if "A" in img.getbands() else None)
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")

        steps = [
            (min(max_width, 800), 75),
            (min(max_width, 800), 62),
            (min(max_width, 720), 54),
            (min(max_width, 640), 46),
            (min(max_width, 540), 40),
            (min(max_width, 440), 34),
            (min(max_width, 360), 28),
            (min(max_width, 280), 24),
        ]
        best_bytes = raw_bytes
        for target_w, q in steps:
            work = img.copy()
            if work.width > target_w:
                ratio = target_w / float(work.width)
                new_h = max(1, int(round(work.height * ratio)))
                work = work.resize((target_w, new_h), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            work.save(buf, format="JPEG", quality=q, optimize=True)
            out = buf.getvalue()
            best_bytes = out
            if ((len(out) + 2) // 3) * 4 <= max_b64_chars:
                return out
        return best_bytes
    except Exception:
        return raw_bytes


def encode_file_dicts(file_dicts: List[Dict[str, Any]]) -> Tuple[str, str, List[str]]:
    """[{'name': str, 'mime': str, 'bytes': bytes}, ...] 목록을 압축·Base64 JSON으로 직렬화합니다."""
    valid_files = [f for f in (file_dicts or []) if f and f.get("bytes")]
    if not valid_files:
        return "", "", []

    # 구글 시트 단일 셀 50,000자 제한 내에 여러 장의 누적 첨부도 안전하게 들어가도록 예산 배분
    total_budget = 44000
    per_file_budget = max(5000, (total_budget - 350 * len(valid_files)) // len(valid_files))

    items: List[Dict[str, Any]] = []
    names: List[str] = []
    warnings: List[str] = []

    for f in valid_files:
        raw_name = str(f.get("name") or "attachment").strip()
        raw_bytes = bytes(f.get("bytes") or b"")
        mime_hint = str(f.get("mime") or "").strip().lower()
        lower_name = raw_name.lower()
        is_pdf = lower_name.endswith(".pdf") or mime_hint == "application/pdf"

        if is_pdf:
            b64_raw = base64.b64encode(raw_bytes).decode("ascii")
            if len(b64_raw) <= per_file_budget:
                items.append({"name": raw_name, "mime": "application/pdf", "b64": b64_raw})
            else:
                comp = zlib.compress(raw_bytes, level=9)
                b64_z = base64.b64encode(comp).decode("ascii")
                items.append({"name": raw_name, "mime": "application/pdf", "enc": "zlib+b64", "b64": b64_z})
                if len(b64_z) > 45000:
                    warnings.append(
                        f"'{raw_name}' PDF 용량이 커서 앱 내장 DB에 원본 저장되며, 구글 시트에는 파일명만 기록됩니다. "
                        "(구글 시트까지 완전 보관하려면 사진/캡처 이미지(JPG·PNG) 업로드를 권장합니다.)"
                    )
            names.append(raw_name)
        else:
            jpg_bytes = compress_image_to_jpeg_bytes(raw_bytes, max_width=800, max_b64_chars=per_file_budget)
            base_stem = re.sub(r"\.[^.]+$", "", raw_name)
            jpg_name = f"{base_stem}.jpg"
            b64_jpg = base64.b64encode(jpg_bytes).decode("ascii")
            items.append({"name": jpg_name, "mime": "image/jpeg", "b64": b64_jpg})
            names.append(jpg_name)

    att_names = "; ".join(names)
    att_json = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
    return att_names, att_json, warnings


def encode_uploaded_files(uploaded_files: List[Any]) -> Tuple[str, str, List[str]]:
    """Streamlit UploadedFile 목록을 encode_file_dicts로 전달합니다."""
    if not uploaded_files:
        return "", "", []
    if not isinstance(uploaded_files, list):
        uploaded_files = [uploaded_files]
    converted = []
    for uf in uploaded_files:
        if uf is None:
            continue
        converted.append(
            {
                "name": str(getattr(uf, "name", "attachment") or "attachment").strip(),
                "mime": str(getattr(uf, "type", "") or "").strip(),
                "bytes": uf.getvalue(),
            }
        )
    return encode_file_dicts(converted)


def decode_attachments(att_data_str: str, att_names_str: str = "") -> List[Dict[str, Any]]:
    raw = str(att_data_str or "").strip()
    if not raw:
        return []
    parsed_items: List[Dict[str, Any]] = []
    if raw.startswith("[") or raw.startswith("{"):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                obj = [obj]
            if isinstance(obj, list):
                for it in obj:
                    if not isinstance(it, dict):
                        continue
                    name = str(it.get("name") or att_names_str or "첨부파일").strip()
                    mime = str(it.get("mime") or "application/octet-stream").strip()
                    if it.get("oversized"):
                        parsed_items.append({"name": name, "mime": mime, "bytes": b"", "oversized": True})
                        continue
                    b64_s = str(it.get("b64") or "").strip()
                    if not b64_s:
                        continue
                    try:
                        raw_b = base64.b64decode(b64_s)
                        if it.get("enc") == "zlib+b64":
                            raw_b = zlib.decompress(raw_b)
                        parsed_items.append({"name": name, "mime": mime, "bytes": raw_b, "oversized": False})
                    except Exception:
                        continue
                return parsed_items
        except Exception:
            pass

    # 순수 Base64 문자열 폴백 처리
    try:
        raw_b = base64.b64decode(raw)
        fn = (att_names_str or "attachment.jpg").split(";")[0].strip()
        mime = "application/pdf" if fn.lower().endswith(".pdf") else "image/jpeg"
        return [{"name": fn, "mime": mime, "bytes": raw_b, "oversized": False}]
    except Exception:
        return []


def merge_and_encode_attachments(
    existing_att_data: str,
    existing_att_names: str,
    new_file_dicts: List[Dict[str, Any]],
) -> Tuple[str, str, int, List[str]]:
    """기존 첨부파일 목록을 보존한 채 새 파일들을 뒤에 누적 추가해 재인코딩합니다."""
    existing_decoded = decode_attachments(existing_att_data, existing_att_names)
    kept_files: List[Dict[str, Any]] = []
    oversized_names: List[str] = []
    for item in existing_decoded:
        if item.get("oversized") or not item.get("bytes"):
            if item.get("name"):
                oversized_names.append(str(item["name"]))
            continue
        kept_files.append(
            {
                "name": item["name"],
                "mime": item["mime"],
                "bytes": item["bytes"],
            }
        )

    combined = kept_files + [f for f in (new_file_dicts or []) if f and f.get("bytes")]
    merged_names, merged_json, warns = encode_file_dicts(combined)
    if oversized_names:
        prefix = "; ".join(oversized_names)
        merged_names = f"{prefix}; {merged_names}" if merged_names else prefix
    return merged_names, merged_json, len(combined), warns


def _render_cumulative_uploader(
    queue_key: str,
    ver_key: str,
    label: str,
    allowed_types: List[str],
    help_text: str = "",
) -> List[Dict[str, Any]]:
    """여러 번 나눠서 파일을 올려도 기존 첨부가 유지되고 개별 삭제(✕)가 가능한 누적 업로더."""
    if queue_key not in st.session_state:
        st.session_state[queue_key] = []
    if ver_key not in st.session_state:
        st.session_state[ver_key] = 0

    up_ver = int(st.session_state[ver_key])
    picked = st.file_uploader(
        label,
        type=allowed_types,
        accept_multiple_files=True,
        help=help_text or None,
        key=f"{queue_key}_u_{up_ver}",
    )

    if picked:
        queue: List[Dict[str, Any]] = list(st.session_state[queue_key])
        existing_sigs = {(it["name"], it["size"]) for it in queue}
        added_any = False
        for uf in picked:
            raw_b = uf.getvalue()
            nm = str(getattr(uf, "name", "attachment") or "attachment").strip()
            sig = (nm, len(raw_b))
            if sig in existing_sigs:
                continue
            queue.append(
                {
                    "id": uuid.uuid4().hex[:8],
                    "name": nm,
                    "mime": str(getattr(uf, "type", "") or "").strip(),
                    "bytes": raw_b,
                    "size": len(raw_b),
                }
            )
            existing_sigs.add(sig)
            added_any = True
        st.session_state[queue_key] = queue
        st.session_state[ver_key] = up_ver + 1
        if added_any:
            st.rerun()

    staged: List[Dict[str, Any]] = list(st.session_state.get(queue_key) or [])
    if staged:
        st.markdown(
            f'<div style="font-size:0.84rem; font-weight:800; color:#1e40af; margin:6px 0 4px 0;">'
            f'📎 누적 첨부 대기 목록 ({len(staged)}개) — 다른 폴더/갤러리에서 추가로 더 올릴 수 있습니다</div>',
            unsafe_allow_html=True,
        )
        for idx, it in enumerate(staged):
            size_kb = max(1, (int(it.get("size", 0)) + 1023) // 1024)
            is_pdf = str(it["name"]).lower().endswith(".pdf") or str(it.get("mime", "")).lower() == "application/pdf"
            icon = "📄" if is_pdf else "🖼️"
            fc_l, fc_r = st.columns([4.2, 0.9])
            with fc_l:
                st.markdown(
                    f'<div style="background:#f8fafc; border:1px solid #cbd5e1; border-radius:8px; '
                    f'padding:6px 10px; font-size:0.84rem; color:#0f172a; display:flex; '
                    f'justify-content:space-between; align-items:center;">'
                    f'<span>{icon} <b>{idx + 1}. {html_lib.escape(it["name"])}</b></span>'
                    f'<span style="color:#64748b; font-size:0.78rem;">{size_kb:,} KB</span>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            with fc_r:
                if st.button("✕ 삭제", key=f"{queue_key}_rm_{it['id']}", use_container_width=True):
                    st.session_state[queue_key] = [x for x in staged if x["id"] != it["id"]]
                    st.rerun()
    return staged


# ==============================================================================
# 3. 만기임박(D-90 ~ 만기초과) 목록 계산 및 날짜 기본값 제안
# ==============================================================================
def get_expiring_units_90d(
    units: List[Dict[str, Any]],
    latest_status_map: Optional[Dict[Tuple[str, str], Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """만기 90일 이내(D-90 ~ 만기초과)이면서 아직 연장·재계약이 완료되지 않은 호실만 반환합니다."""
    status_map = latest_status_map if latest_status_map is not None else db.get_latest_renewal_status_map()
    today = datetime.date.today()
    result: List[Dict[str, Any]] = []
    for u in units:
        if u.get("is_vacant"):
            continue
        days = u.get("expiry_days")
        if days is None or days > 90:
            continue

        # 새 계약 시작일이 아직 도래하지 않은 사전 연장 확정 호실은 만기임박에서 제외
        start_dt = db.parse_date_safe(u.get("start_date", ""))
        if start_dt and start_dt > today and days >= 0:
            continue

        key = (str(u.get("dong") or "").strip(), str(u.get("room") or "").replace("호", "").strip())
        latest = status_map.get(key) or {}
        prog = str(latest.get("progress_status") or "만기임박(협의전)").strip()
        if prog not in db.RENEWAL_STATUS_OPTIONS:
            prog = "만기임박(협의전)"

        # 문자합의완료 / 계약서작성완료 / 임대차신고완료 상태는 만기임박 카운트 및 팝업에서 즉시 제외
        if prog in COMPLETED_RENEWAL_STATUSES:
            continue

        # 최근 누적 이력의 새 만기일이 이미 90일 이후로 연장된 경우도 즉시 제외
        rn_new_exp = db.parse_date_safe(latest.get("new_expiry_date", ""))
        if rn_new_exp and (rn_new_exp - today).days > 90:
            continue

        item = dict(u)
        item["renewal_status"] = prog
        item["latest_renewal"] = latest
        result.append(item)

    result.sort(
        key=lambda x: (
            0 if int(x["expiry_days"]) >= 0 else 1,
            int(x["expiry_days"]) if int(x["expiry_days"]) >= 0 else -int(x["expiry_days"]),
            x["dong"],
            _room_sort_key(x),
        )
    )
    return result


def _status_pill_html(status: str) -> str:
    bg, fg, bd = RENEWAL_STATUS_STYLES.get(status, ("#f1f5f9", "#334155", "#cbd5e1"))
    return (
        f'<span style="display:inline-block; padding:3px 9px; border-radius:999px; '
        f'font-size:0.78rem; font-weight:800; background:{bg}; color:{fg}; border:1px solid {bd};">'
        f'{html_lib.escape(status)}</span>'
    )


def _clamp_picker_date(dt: datetime.date) -> datetime.date:
    if dt < DATE_PICKER_MIN:
        return DATE_PICKER_MIN
    if dt > DATE_PICKER_MAX:
        return DATE_PICKER_MAX
    return dt


def suggest_next_date_objects(
    prev_expiry_str: str, prev_start_str: str = ""
) -> Tuple[datetime.date, datetime.date]:
    """기존 만기일 다음 날을 새 시작일로, 기존 계약기간(1년/2년) 또는 기본 2년 뒤를 새 만기일로 안전 계산합니다."""
    today = datetime.date.today()
    prev_exp = db.parse_date_safe(prev_expiry_str)
    prev_start = db.parse_date_safe(prev_start_str)

    if prev_exp:
        start_dt = prev_exp + datetime.timedelta(days=1)
    else:
        start_dt = today

    # 기존 계약기간이 명확한 1년(약 350~380일) 계약이면 1년 연장, 그 외에는 기본 2년 연장 제안
    years_add = 2
    if prev_exp and prev_start and prev_exp > prev_start:
        orig_days = (prev_exp - prev_start).days
        if 350 <= orig_days <= 380:
            years_add = 1

    try:
        end_dt = start_dt.replace(year=start_dt.year + years_add) - datetime.timedelta(days=1)
    except ValueError:
        # 2월 29일 윤년 예외 처리
        end_dt = start_dt + datetime.timedelta(days=365 * years_add - 1)

    return _clamp_picker_date(start_dt), _clamp_picker_date(end_dt)


def _format_diff_badge(new_val: int, prev_val: int) -> str:
    diff = int(new_val) - int(prev_val)
    if diff == 0:
        return '<span style="color:#64748b; font-size:0.78rem;">(동결)</span>'
    sign = "+" if diff > 0 else "-"
    color = "#dc2626" if diff > 0 else "#16a34a"
    return f'<span style="color:{color}; font-weight:800; font-size:0.78rem;">({sign}{db.format_manwon(abs(diff))})</span>'


# ==============================================================================
# 4. 재계약 일정 및 진행현황 팝업 (@st.dialog)
# ==============================================================================
@st.dialog("재계약 일정 · 진행현황 (만기임박)", width="large")
def show_renewal_status_dialog(
    units: List[Dict[str, Any]],
    active_script_url: str,
    clear_caches_fn: Optional[Callable[[], None]] = None,
) -> None:
    latest_map = db.get_latest_renewal_status_map()
    expiring = get_expiring_units_90d(units, latest_map)

    upcoming_cnt = sum(1 for x in expiring if int(x["expiry_days"]) >= 0)
    overdue_cnt = sum(1 for x in expiring if int(x["expiry_days"]) < 0)
    in_prog_cnt = sum(1 for x in expiring if x["renewal_status"] != "만기임박(협의전)")

    st.markdown(
        f'<div style="display:grid; grid-template-columns:repeat(3, minmax(0,1fr)); gap:8px; margin-bottom:10px;">'
        f'<div style="background:#fff7ed; border:1px solid #fed7aa; border-radius:12px; padding:10px 12px; text-align:center;">'
        f'<div style="font-size:0.76rem; color:#9a3412; font-weight:700;">90일 이내 예정</div>'
        f'<div style="font-size:1.25rem; color:#c2410c; font-weight:900;">{upcoming_cnt}호</div>'
        f'</div>'
        f'<div style="background:#fef2f2; border:1px solid #fecaca; border-radius:12px; padding:10px 12px; text-align:center;">'
        f'<div style="font-size:0.76rem; color:#991b1b; font-weight:700;">만기 초과 · 확인필요</div>'
        f'<div style="font-size:1.25rem; color:#dc2626; font-weight:900;">{overdue_cnt}호</div>'
        f'</div>'
        f'<div style="background:#eff6ff; border:1px solid #bfdbfe; border-radius:12px; padding:10px 12px; text-align:center;">'
        f'<div style="font-size:0.76rem; color:#1e40af; font-weight:700;">협의·완료 진행중</div>'
        f'<div style="font-size:1.25rem; color:#1d4ed8; font-weight:900;">{in_prog_cnt}/{len(expiring)}호</div>'
        f'</div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    if not expiring:
        st.success("현재 90일 이내 만기 예정이거나 만기 초과된 호실이 없습니다.")
        if st.button("🔄 재계약·연장 관리 화면 열기", type="primary", use_container_width=True, key="dlg_go_empty"):
            st.session_state["sidebar_view"] = "renewal"
            st.session_state["fullscreen_ref"] = None
            st.session_state["open_renewal_dialog"] = False
            st.rerun()
        return

    flt_opts = [
        f"전체 ({len(expiring)})",
        f"90일 이내 예정 ({upcoming_cnt})",
        f"만기 초과 ({overdue_cnt})",
        "협의·진행중만",
    ]
    sel_flt = st.radio(
        "필터",
        flt_opts,
        horizontal=True,
        label_visibility="collapsed",
        key="dlg_renewal_filter",
    )

    shown: List[Dict[str, Any]] = []
    for x in expiring:
        if sel_flt.startswith("90일") and int(x["expiry_days"]) < 0:
            continue
        if sel_flt.startswith("만기 초과") and int(x["expiry_days"]) >= 0:
            continue
        if sel_flt.startswith("협의") and x["renewal_status"] == "만기임박(협의전)":
            continue
        shown.append(x)

    st.caption("각 호실의 진행상태를 바로 변경한 뒤 하단 [변경된 진행상태 저장]을 누르거나, [이력/문자 등록]으로 바로 이동하세요.")

    changed_items: List[Tuple[Dict[str, Any], str]] = []
    with st.container(height=380):
        if not shown:
            st.info("선택한 조건에 해당하는 호실이 없습니다.")
        for u in shown:
            d_val = int(u["expiry_days"])
            if d_val >= 0:
                dday_badge = (
                    f'<span style="background:#ffedd5; color:#c2410c; border:1px solid #fdba74; '
                    f'padding:2px 7px; border-radius:999px; font-size:0.75rem; font-weight:800;">D-{d_val}</span>'
                )
            else:
                dday_badge = (
                    f'<span style="background:#fee2e2; color:#b91c1c; border:1px solid #fca5a5; '
                    f'padding:2px 7px; border-radius:999px; font-size:0.75rem; font-weight:800;">만기 +{abs(d_val)}일</span>'
                )

            c_info, c_stat, c_btn = st.columns([1.55, 1.35, 1.05])
            with c_info:
                chk_txt = str(u.get("needs_check_text") or "").strip()
                chk_badge = (
                    f' <span style="background:#FEF2F2; color:#B91C1C; border:1px solid #FCA5A5; '
                    f'padding:2px 7px; border-radius:999px; font-size:0.72rem; font-weight:800;" '
                    f'title="{html_lib.escape(chk_txt)}">확인필요</span>'
                    if chk_txt
                    else ""
                )
                st.markdown(
                    f'<div style="padding-top:4px; line-height:1.35;">'
                    f'<b style="color:#0f172a; font-size:0.95rem;">{html_lib.escape(u["room_label"])}</b> '
                    f'<span style="color:#334155; font-weight:700;">{html_lib.escape(u["tenant_name"])}</span>{chk_badge}<br/>'
                    f'<span style="color:#64748b; font-size:0.8rem;">만기 {html_lib.escape(u["expiry_date"])}</span> '
                    f'{dday_badge}'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            with c_stat:
                cur_st = u["renewal_status"]
                new_st = st.selectbox(
                    "진행상태",
                    db.RENEWAL_STATUS_OPTIONS,
                    index=db.RENEWAL_STATUS_OPTIONS.index(cur_st),
                    key=f"dlg_st_{u['dong']}_{u['room']}",
                    label_visibility="collapsed",
                )
                if new_st != cur_st:
                    changed_items.append((u, new_st))
            with c_btn:
                if st.button(
                    "📝 이력/문자 등록",
                    key=f"dlg_jump_{u['dong']}_{u['room']}",
                    use_container_width=True,
                ):
                    st.session_state["renewal_selected_dong"] = u["dong"]
                    st.session_state["renewal_selected_room"] = u["room"]
                    st.session_state["current_page"] = "renewal"
                    st.session_state["sidebar_view"] = "renewal"
                    st.session_state["fullscreen_ref"] = None
                    st.session_state["active_dialog"] = None
                    st.session_state["open_renewal_dialog"] = False
                    st.rerun()
            st.markdown('<hr style="margin:6px 0; border:none; border-top:1px solid #e2e8f0;" />', unsafe_allow_html=True)

    act_l, act_r = st.columns([1.4, 1.0])
    with act_l:
        save_label = (
            f"💾 변경된 진행상태 저장 ({len(changed_items)}건)"
            if changed_items
            else "💾 변경된 진행상태 저장"
        )
        if st.button(save_label, type="primary", use_container_width=True, key="dlg_save_statuses"):
            if not changed_items:
                st.info("변경된 진행상태가 없습니다. 드롭다운에서 상태를 바꾼 뒤 저장해 주세요.")
            else:
                saved_recs = []
                for unit_obj, st_val in changed_items:
                    saved_recs.append(db.update_room_renewal_status(unit_obj, st_val))
                if active_script_url:
                    ok_s, msg_s = sync_mod.push_renewal_records_to_sheet(active_script_url, saved_recs)
                    if ok_s:
                        st.success(f"{len(saved_recs)}건 상태 저장 및 구글 시트 반영 완료!")
                    else:
                        st.warning(f"앱에는 저장되었으나 시트 반영 주의: {msg_s}")
                else:
                    st.success(f"{len(saved_recs)}건 진행상태가 저장되었습니다.")
                st.cache_data.clear()
                if clear_caches_fn:
                    clear_caches_fn()
                st.session_state["active_dialog"] = None
                st.session_state["open_renewal_dialog"] = False
                st.rerun()
    with act_r:
        if st.button("재계약·연장 관리로 이동", use_container_width=True, key="dlg_go_renewal"):
            st.session_state["current_page"] = "renewal"
            st.session_state["sidebar_view"] = "renewal"
            st.session_state["fullscreen_ref"] = None
            st.session_state["active_dialog"] = None
            st.session_state["open_renewal_dialog"] = False
            st.rerun()


def render_expiring_schedule_section(
    units: List[Dict[str, Any]],
    active_script_url: str,
    clear_caches_fn: Optional[Callable[[], None]] = None,
) -> None:
    """만기·재계약 일정 캘린더 전체화면 상단용 만기임박(D-90~만기초과) 관리 패널."""
    latest_map = db.get_latest_renewal_status_map()
    expiring = get_expiring_units_90d(units, latest_map)
    upcoming_cnt = sum(1 for x in expiring if int(x["expiry_days"]) >= 0)
    overdue_cnt = sum(1 for x in expiring if int(x["expiry_days"]) < 0)
    in_prog_cnt = sum(1 for x in expiring if x["renewal_status"] != "만기임박(협의전)")

    st.markdown(
        f'<div class="erp-kpi4" style="margin-bottom:10px;">'
        f'<div class="erp-kpi4-cell"><div class="erp-kpi4-k">만기 관리 대상</div>'
        f'<div class="erp-kpi4-v">{len(expiring)}호</div><div class="erp-kpi4-sub">D-90 ~ 만기초과</div></div>'
        f'<div class="erp-kpi4-cell"><div class="erp-kpi4-k">90일 이내 예정</div>'
        f'<div class="erp-kpi4-v" style="color:#C2410C;">{upcoming_cnt}호</div><div class="erp-kpi4-sub">사전 협의 권장</div></div>'
        f'<div class="erp-kpi4-cell"><div class="erp-kpi4-k">만기 초과 확인필요</div>'
        f'<div class="erp-kpi4-v" style="color:#DC2626;">{overdue_cnt}호</div><div class="erp-kpi4-sub">연장·퇴실 확인</div></div>'
        f'<div class="erp-kpi4-cell"><div class="erp-kpi4-k">협의 진행 중</div>'
        f'<div class="erp-kpi4-v" style="color:#1D4ED8;">{in_prog_cnt}호</div><div class="erp-kpi4-sub">완료 호실 자동 제외</div></div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    if not expiring:
        st.success("현재 90일 이내 만기 예정이거나 만기 초과된 미처리 호실이 없습니다.")
        return

    with st.expander(f"만기 임박 · 초과 호실 목록 펼쳐보기 ({len(expiring)}호)", expanded=True):
        flt_opts = [
            f"전체 ({len(expiring)})",
            f"90일 이내 예정 ({upcoming_cnt})",
            f"만기 초과 ({overdue_cnt})",
            "협의 진행중만",
        ]
        sel_flt = st.radio("만기 필터", flt_opts, horizontal=True, label_visibility="collapsed", key="page_exp_flt")
        shown = []
        for x in expiring:
            if sel_flt.startswith("90일") and int(x["expiry_days"]) < 0:
                continue
            if sel_flt.startswith("만기 초과") and int(x["expiry_days"]) >= 0:
                continue
            if sel_flt.startswith("협의") and x["renewal_status"] == "만기임박(협의전)":
                continue
            shown.append(x)

        changed_items: List[Tuple[Dict[str, Any], str]] = []
        with st.container(height=360):
            for u in shown:
                d_val = int(u["expiry_days"])
                dday_badge = (
                    f'<span style="background:#FFEDD5; color:#C2410C; border:1px solid #FDBA74; padding:1px 7px; border-radius:999px; font-size:0.74rem; font-weight:700;">D-{d_val}</span>'
                    if d_val >= 0
                    else f'<span style="background:#FEE2E2; color:#B91C1C; border:1px solid #FCA5A5; padding:1px 7px; border-radius:999px; font-size:0.74rem; font-weight:700;">만기 +{abs(d_val)}일</span>'
                )
                chk_txt = str(u.get("needs_check_text") or "").strip()
                chk_badge = ' <span class="pill pill-check">확인필요</span>' if chk_txt else ""
                c1, c2, c3 = st.columns([1.8, 1.3, 1.0])
                with c1:
                    st.markdown(
                        f'<div style="padding-top:4px; line-height:1.35;">'
                        f'<b style="color:#0F172A;">{html_lib.escape(u["room_label"])}</b> '
                        f'<span style="color:#334155; font-weight:600;">{html_lib.escape(u["tenant_name"])}</span>{chk_badge}<br/>'
                        f'<span style="color:#64748B; font-size:0.78rem;">만기 {html_lib.escape(u["expiry_date"])}</span> {dday_badge}'
                        f'</div>',
                        unsafe_allow_html=True,
                    )
                with c2:
                    cur_st = u["renewal_status"]
                    new_st = st.selectbox(
                        "진행상태",
                        db.RENEWAL_STATUS_OPTIONS,
                        index=db.RENEWAL_STATUS_OPTIONS.index(cur_st),
                        key=f"page_exp_st_{u['dong']}_{u['room']}",
                        label_visibility="collapsed",
                    )
                    if new_st != cur_st:
                        changed_items.append((u, new_st))
                with c3:
                    if st.button("재계약 등록", key=f"page_exp_go_{u['dong']}_{u['room']}", use_container_width=True):
                        st.session_state["renewal_selected_dong"] = u["dong"]
                        st.session_state["renewal_selected_room"] = u["room"]
                        st.session_state["current_page"] = "renewal"
                        st.session_state["sidebar_view"] = "renewal"
                        st.rerun()
                st.markdown('<hr style="margin:5px 0; border:none; border-top:1px solid #F1F5F9;" />', unsafe_allow_html=True)

        if st.button(
            f"변경된 진행상태 일괄 저장 ({len(changed_items)}건)" if changed_items else "변경된 진행상태 일괄 저장",
            type="primary",
            use_container_width=True,
            key="page_exp_save_all",
        ):
            if not changed_items:
                st.info("변경된 상태가 없습니다.")
            else:
                saved_recs = [db.update_room_renewal_status(uo, sv) for uo, sv in changed_items]
                if active_script_url:
                    sync_mod.push_renewal_records_to_sheet(active_script_url, saved_recs)
                st.cache_data.clear()
                if clear_caches_fn:
                    clear_caches_fn()
                st.success(f"{len(saved_recs)}건 진행상태가 저장되었습니다.")
                st.rerun()


def render_recent_contracts_page(units: List[Dict[str, Any]], active_script_url: str = "") -> None:
    """최근 재계약 / 신규계약 조회 전용 전체화면 (연도 필터 포함)."""
    st.markdown("### 최근 재계약 · 신규계약 통합 조회")
    mode = st.radio(
        "조회 탭",
        ["최근 재계약 · 연장 내역", "최근 신규계약 현황"],
        horizontal=True,
        label_visibility="collapsed",
        key="rc_page_mode",
    )

    if mode == "최근 재계약 · 연장 내역":
        all_rows = db.list_renewals()
        all_rows.sort(
            key=lambda r: (str(r.get("created_at") or ""), str(r.get("new_start_date") or ""), int(r.get("id") or 0)),
            reverse=True,
        )
        years_found = sorted(
            {str(r.get("created_at") or "")[:4] for r in all_rows if len(str(r.get("created_at") or "")) >= 4},
            reverse=True,
        )
        f1, f2 = st.columns([1.0, 2.2])
        with f1:
            yr_flt = st.selectbox("등록 연도", ["전체"] + years_found, key="rc_rn_year_flt")
        with f2:
            type_flt = st.radio(
                "유형",
                ["전체", "정식재계약", "약식문자연장", "카톡진행기록", "신고 미완료"],
                horizontal=True,
                label_visibility="collapsed",
                key="rc_rn_type_flt",
            )

        filtered = []
        for r in all_rows:
            if yr_flt != "전체" and not str(r.get("created_at") or "").startswith(yr_flt):
                continue
            ct = str(r.get("contract_type") or "")
            if type_flt == "정식재계약" and "정식" not in ct:
                continue
            if type_flt == "약식문자연장" and ("약식" not in ct and "문자" not in ct):
                continue
            if type_flt == "카톡진행기록" and "카톡" not in ct:
                continue
            if type_flt == "신고 미완료" and str(r.get("report_status") or "미완료") != "미완료":
                continue
            filtered.append(r)

        st.caption(f"조회 결과: 총 {len(filtered)}건 (전체 누적 {len(all_rows)}건)")
        if not filtered:
            st.info("조건에 해당하는 재계약·연장 이력이 없습니다.")
            return

        for idx, r in enumerate(filtered):
            reg_d = str(r.get("created_at") or "")[:10] or "-"
            dong_s = str(r.get("dong") or "").strip()
            room_s = str(r.get("room") or "").replace("호", "").strip()
            tname_s = str(r.get("tenant_name") or "").strip()
            ct_raw = str(r.get("contract_type") or "정식재계약")
            period_s = f"{r.get('new_start_date') or '-'} ~ {r.get('new_expiry_date') or '-'}"
            fin_s = f"{db.format_man_short(r.get('deposit', 0))} / 월 {db.format_man_short(r.get('rent', 0))}"
            prog_s = str(r.get("progress_status") or "만기임박(협의전)")
            rep_s = str(r.get("report_status") or "미완료")
            col_row, col_btn = st.columns([6.4, 0.9])
            with col_row:
                st.markdown(
                    f'<div style="display:grid; grid-template-columns:0.85fr 1.15fr 0.85fr 1.55fr 1.15fr 1.25fr; '
                    f'gap:6px; align-items:center; padding:8px 10px; background:#FFFFFF; '
                    f'border:1px solid #E2E8F0; border-radius:8px; font-size:0.82rem; color:#0F172A; margin-bottom:4px;">'
                    f'<span style="color:#475569; font-variant-numeric:tabular-nums;">{html_lib.escape(reg_d)}</span>'
                    f'<span><b>{html_lib.escape(dong_s)} {html_lib.escape(room_s)}호</b> <span style="color:#475569;">{html_lib.escape(tname_s)}</span></span>'
                    f'<span style="font-weight:700; color:#1E40AF;">{html_lib.escape(ct_raw)}</span>'
                    f'<span style="font-variant-numeric:tabular-nums;">{html_lib.escape(period_s)}</span>'
                    f'<span style="font-variant-numeric:tabular-nums;">{html_lib.escape(fin_s)}</span>'
                    f'<span>{_status_pill_html(prog_s)} <span style="font-size:0.72rem; color:#475569;">({html_lib.escape(rep_s)})</span></span>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            with col_btn:
                if st.button("이동", key=f"rc_page_rr_go_{idx}_{r.get('history_id', idx)}", use_container_width=True):
                    st.session_state["renewal_selected_dong"] = dong_s
                    st.session_state["renewal_selected_room"] = room_s
                    st.session_state["current_page"] = "renewal"
                    st.session_state["sidebar_view"] = "renewal"
                    st.rerun()
    else:
        renewal_map = db.get_latest_renewal_status_map()
        occupied = [u for u in units if not u.get("is_vacant")]
        enriched_rows = []
        for u in occupied:
            rk = (str(u.get("dong") or "").strip(), str(u.get("room") or "").replace("호", "").strip())
            enriched_rows.append(
                {**u, "is_pure_new": rk not in renewal_map, "start_dt_obj": db.parse_date_safe(u.get("start_date", ""))}
            )
        enriched_rows.sort(
            key=lambda x: (
                0 if x["start_dt_obj"] is not None else 1,
                -(x["start_dt_obj"].toordinal()) if x["start_dt_obj"] is not None else 0,
                x["dong"],
                _room_sort_key(x),
            )
        )
        flt_mode = st.radio(
            "신규계약 필터",
            ["전체 최신 계약순", "순수 신규계약만"],
            horizontal=True,
            label_visibility="collapsed",
            key="rc_page_new_flt",
        )
        shown = [x for x in enriched_rows if (flt_mode == "전체 최신 계약순" or x["is_pure_new"])]
        st.caption(f"조회 결과: {len(shown)}호실")
        for u in shown:
            st_date_s = str(u.get("start_date") or "").strip() or "미입력"
            exp_date_s = str(u.get("expiry_date") or "").strip() or "미입력"
            kind_tag = (
                '<span style="background:#EFF6FF; color:#1D4ED8; padding:1px 6px; border-radius:999px; font-size:0.7rem; font-weight:700; margin-left:4px; white-space:nowrap;">신규</span>'
                if u["is_pure_new"]
                else '<span style="background:#F1F5F9; color:#475569; padding:1px 6px; border-radius:999px; font-size:0.7rem; font-weight:700; margin-left:4px; white-space:nowrap;">연장</span>'
            )
            fin_s = f"{db.format_man_short(u['deposit'])} / 월 {db.format_man_short(u['rent'])} / 관 {db.format_man_short(u['maintenance_fee'])}"
            rep_s = str(u.get("report_status") or "미완료")
            col_row, col_btn = st.columns([6.0, 0.9])
            with col_row:
                st.markdown(
                    f'<div style="display:grid; grid-template-columns:1.1fr 1.15fr 0.95fr 1.6fr 0.9fr; '
                    f'gap:6px; align-items:center; padding:8px 10px; background:#FFFFFF; '
                    f'border:1px solid #E2E8F0; border-radius:8px; font-size:0.82rem; color:#0F172A; margin-bottom:4px;">'
                    f'<span style="font-weight:700; font-variant-numeric:tabular-nums;">{html_lib.escape(st_date_s)}{kind_tag}</span>'
                    f'<span><b>{html_lib.escape(u["room_label"])}</b> <span style="color:#475569;">{html_lib.escape(u["tenant_name"])}</span></span>'
                    f'<span style="color:#475569; font-variant-numeric:tabular-nums;">{html_lib.escape(exp_date_s)}</span>'
                    f'<span style="font-variant-numeric:tabular-nums;">{html_lib.escape(fin_s)}</span>'
                    f'<span style="font-weight:700; color:#334155;">신고 {html_lib.escape(rep_s)}</span>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            with col_btn:
                if st.button("이동", key=f"rc_page_new_go_{u['dong']}_{u['room']}", use_container_width=True):
                    st.session_state["renewal_selected_dong"] = u["dong"]
                    st.session_state["renewal_selected_room"] = u["room"]
                    st.session_state["current_page"] = "renewal"
                    st.session_state["sidebar_view"] = "renewal"
                    st.rerun()


# ==============================================================================
# 4-B. 최근 재계약 · 연장 전용 조회 팝업 (@st.dialog, 최신일 순)
# ==============================================================================
@st.dialog("최근 재계약 · 연장 내역", width="large")
def show_recent_renewals_dialog(
    units: List[Dict[str, Any]],
    active_script_url: str = "",
) -> None:
    all_rows = db.list_renewals()
    # 최근 등록일시(동일 시 새 계약 시작일) 기준 내림차순 정렬
    all_rows.sort(
        key=lambda r: (
            str(r.get("created_at") or ""),
            str(r.get("new_start_date") or ""),
            int(r.get("id") or 0),
        ),
        reverse=True,
    )

    formal_cnt = sum(1 for r in all_rows if "정식" in str(r.get("contract_type") or ""))
    sms_cnt = len(all_rows) - formal_cnt
    rep_done_cnt = sum(1 for r in all_rows if str(r.get("report_status") or "") == "완료")

    st.markdown(
        f'<div style="display:grid; grid-template-columns:repeat(4, minmax(0,1fr)); gap:8px; margin-bottom:10px;">'
        f'<div style="background:#F8FAFC; border:1px solid #E2E8F0; border-radius:8px; padding:8px 10px; text-align:center;">'
        f'<div style="font-size:0.72rem; color:#64748B; font-weight:700;">전체 누적</div>'
        f'<div style="font-size:1.1rem; color:#0F172A; font-weight:800;">{len(all_rows)}건</div></div>'
        f'<div style="background:#F8FAFC; border:1px solid #E2E8F0; border-radius:8px; padding:8px 10px; text-align:center;">'
        f'<div style="font-size:0.72rem; color:#64748B; font-weight:700;">정식 재계약</div>'
        f'<div style="font-size:1.1rem; color:#1D4ED8; font-weight:800;">{formal_cnt}건</div></div>'
        f'<div style="background:#F8FAFC; border:1px solid #E2E8F0; border-radius:8px; padding:8px 10px; text-align:center;">'
        f'<div style="font-size:0.72rem; color:#64748B; font-weight:700;">약식 문자연장</div>'
        f'<div style="font-size:1.1rem; color:#B45309; font-weight:800;">{sms_cnt}건</div></div>'
        f'<div style="background:#F8FAFC; border:1px solid #E2E8F0; border-radius:8px; padding:8px 10px; text-align:center;">'
        f'<div style="font-size:0.72rem; color:#64748B; font-weight:700;">임대차신고 완료</div>'
        f'<div style="font-size:1.1rem; color:#047857; font-weight:800;">{rep_done_cnt}건</div></div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    if not all_rows:
        st.info("아직 등록된 재계약·연장 이력이 없습니다. [재계약·연장 관리] 화면에서 첫 이력을 등록해 보세요.")
        if st.button("재계약·연장 관리 화면 열기", type="primary", use_container_width=True, key="rr_empty_go"):
            st.session_state["sidebar_view"] = "renewal"
            st.session_state["active_dialog"] = None
            st.rerun()
        return

    flt = st.radio(
        "유형 필터",
        ["전체", "정식재계약", "약식문자연장", "신고 미완료"],
        horizontal=True,
        label_visibility="collapsed",
        key="dlg_rr_filter",
    )
    filtered = []
    for r in all_rows:
        ct = str(r.get("contract_type") or "")
        if flt == "정식재계약" and "정식" not in ct:
            continue
        if flt == "약식문자연장" and ("약식" not in ct and "문자" not in ct):
            continue
        if flt == "신고 미완료" and str(r.get("report_status") or "미완료") != "미완료":
            continue
        filtered.append(r)

    st.markdown(
        '<div style="display:grid; grid-template-columns:0.85fr 1.15fr 0.7fr 1.6fr 1.15fr 1.25fr 0.6fr; '
        'gap:6px; padding:6px 10px; background:#F1F5F9; border:1px solid #E2E8F0; border-radius:6px; '
        'font-size:0.75rem; font-weight:700; color:#475569; margin-bottom:4px;">'
        '<span>등록일</span><span>동·호수 / 임차인</span><span>유형</span>'
        '<span>변경 계약기간</span><span>보증금 / 월세</span><span>진행상태 · 신고</span><span style="text-align:center;">이동</span>'
        '</div>',
        unsafe_allow_html=True,
    )

    with st.container(height=400):
        if not filtered:
            st.info("선택한 조건에 해당하는 재계약 이력이 없습니다.")
        for idx, r in enumerate(filtered):
            reg_d = str(r.get("created_at") or "")[:10] or "-"
            dong_s = str(r.get("dong") or "").strip()
            room_s = str(r.get("room") or "").replace("호", "").strip()
            tname_s = str(r.get("tenant_name") or "").strip()
            ct_raw = str(r.get("contract_type") or "정식재계약")
            ct_short = "약식" if ("약식" in ct_raw or "문자" in ct_raw) else "정식"
            ct_bg = "#FEF3C7" if ct_short == "약식" else "#EFF6FF"
            ct_fg = "#92400E" if ct_short == "약식" else "#1E40AF"
            period_s = f"{r.get('new_start_date') or '-'} ~ {r.get('new_expiry_date') or '-'}"
            fin_s = f"{db.format_man_short(r.get('deposit', 0))} / 월 {db.format_man_short(r.get('rent', 0))}"
            prog_s = str(r.get("progress_status") or "만기임박(협의전)")
            rep_s = str(r.get("report_status") or "미완료")
            rep_fg = "#047857" if rep_s == "완료" else "#B45309"

            col_row, col_btn = st.columns([6.4, 0.9])
            with col_row:
                st.markdown(
                    f'<div style="display:grid; grid-template-columns:0.85fr 1.15fr 0.7fr 1.6fr 1.15fr 1.25fr; '
                    f'gap:6px; align-items:center; padding:7px 8px; background:#FFFFFF; '
                    f'border:1px solid #E2E8F0; border-radius:8px; font-size:0.8rem; color:#0F172A;">'
                    f'<span style="color:#475569; font-variant-numeric:tabular-nums;">{html_lib.escape(reg_d)}</span>'
                    f'<span><b>{html_lib.escape(dong_s)} {html_lib.escape(room_s)}호</b> '
                    f'<span style="color:#475569;">{html_lib.escape(tname_s)}</span></span>'
                    f'<span><span style="background:{ct_bg}; color:{ct_fg}; padding:2px 7px; border-radius:999px; font-size:0.72rem; font-weight:700;">{ct_short}</span></span>'
                    f'<span style="font-variant-numeric:tabular-nums; font-weight:600;">{html_lib.escape(period_s)}</span>'
                    f'<span style="font-variant-numeric:tabular-nums;">{html_lib.escape(fin_s)}</span>'
                    f'<span>{_status_pill_html(prog_s)} '
                    f'<span style="font-size:0.72rem; font-weight:700; color:{rep_fg};">({html_lib.escape(rep_s)})</span></span>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            with col_btn:
                if st.button("이동", key=f"rr_go_{idx}_{r.get('history_id', idx)}", use_container_width=True):
                    st.session_state["renewal_selected_dong"] = dong_s
                    st.session_state["renewal_selected_room"] = room_s
                    st.session_state["sidebar_view"] = "renewal"
                    st.session_state["fullscreen_ref"] = None
                    st.session_state["active_dialog"] = None
                    st.rerun()


# ==============================================================================
# 4-C. 최근 신규계약 전용 조회 팝업 (@st.dialog, 계약시작일 최신순)
# ==============================================================================
@st.dialog("최근 신규계약 현황", width="large")
def show_recent_new_contracts_dialog(units: List[Dict[str, Any]]) -> None:
    renewal_map = db.get_latest_renewal_status_map()
    occupied = [u for u in units if not u.get("is_vacant")]

    enriched_rows = []
    for u in occupied:
        rk = (str(u.get("dong") or "").strip(), str(u.get("room") or "").replace("호", "").strip())
        has_rn = rk in renewal_map
        start_dt = db.parse_date_safe(u.get("start_date", ""))
        enriched_rows.append(
            {
                **u,
                "is_pure_new": not has_rn,
                "start_dt_obj": start_dt,
            }
        )

    # 계약시작일 내림차순 (시작일 있는 최신 계약 우선, 미입력은 하단)
    enriched_rows.sort(
        key=lambda x: (
            0 if x["start_dt_obj"] is not None else 1,
            -(x["start_dt_obj"].toordinal()) if x["start_dt_obj"] is not None else 0,
            x["dong"],
            _room_sort_key(x),
        )
    )

    pure_cnt = sum(1 for x in enriched_rows if x["is_pure_new"])
    with_date_cnt = sum(1 for x in enriched_rows if x["start_dt_obj"] is not None)

    st.markdown(
        f'<div style="display:grid; grid-template-columns:repeat(3, minmax(0,1fr)); gap:8px; margin-bottom:10px;">'
        f'<div style="background:#F8FAFC; border:1px solid #E2E8F0; border-radius:8px; padding:8px 10px; text-align:center;">'
        f'<div style="font-size:0.72rem; color:#64748B; font-weight:700;">입주 계약 전체</div>'
        f'<div style="font-size:1.1rem; color:#0F172A; font-weight:800;">{len(enriched_rows)}호</div></div>'
        f'<div style="background:#F8FAFC; border:1px solid #E2E8F0; border-radius:8px; padding:8px 10px; text-align:center;">'
        f'<div style="font-size:0.72rem; color:#64748B; font-weight:700;">순수 신규계약</div>'
        f'<div style="font-size:1.1rem; color:#1D4ED8; font-weight:800;">{pure_cnt}호</div></div>'
        f'<div style="background:#F8FAFC; border:1px solid #E2E8F0; border-radius:8px; padding:8px 10px; text-align:center;">'
        f'<div style="font-size:0.72rem; color:#64748B; font-weight:700;">시작일 등록 호실</div>'
        f'<div style="font-size:1.1rem; color:#047857; font-weight:800;">{with_date_cnt}호</div></div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    flt_mode = st.radio(
        "조회 기준",
        ["전체 최신 계약순", "순수 신규계약만"],
        horizontal=True,
        label_visibility="collapsed",
        key="dlg_new_filter",
    )
    shown = [x for x in enriched_rows if (flt_mode == "전체 최신 계약순" or x["is_pure_new"])]

    st.markdown(
        '<div style="display:grid; grid-template-columns:1.05fr 1.15fr 0.95fr 1.55fr 0.95fr 0.6fr; '
        'gap:6px; padding:6px 10px; background:#F1F5F9; border:1px solid #E2E8F0; border-radius:6px; '
        'font-size:0.75rem; font-weight:700; color:#475569; margin-bottom:4px;">'
        '<span>계약시작일</span><span>동·호수 / 임차인</span><span>계약만기일</span>'
        '<span>보증금 / 월세 / 관리비</span><span>임대차신고</span><span style="text-align:center;">이동</span>'
        '</div>',
        unsafe_allow_html=True,
    )

    with st.container(height=400):
        if not shown:
            st.info("표시할 계약 내역이 없습니다.")
        for u in shown:
            st_date_s = str(u.get("start_date") or "").strip() or "미입력"
            exp_date_s = str(u.get("expiry_date") or "").strip() or "미입력"
            kind_tag = (
                '<span style="background:#EFF6FF; color:#1D4ED8; padding:1px 6px; border-radius:999px; font-size:0.68rem; font-weight:700; margin-left:4px;">신규</span>'
                if u["is_pure_new"]
                else '<span style="background:#F1F5F9; color:#475569; padding:1px 6px; border-radius:999px; font-size:0.68rem; font-weight:700; margin-left:4px;">연장</span>'
            )
            fin_s = (
                f"{db.format_man_short(u['deposit'])} / "
                f"월 {db.format_man_short(u['rent'])} / "
                f"관 {db.format_man_short(u['maintenance_fee'])}"
            )
            rep_s = str(u.get("report_status") or "미완료")
            rep_bg = "#ECFDF5" if rep_s == "완료" else ("#F1F5F9" if rep_s == "대상아님" else "#FEF3C7")
            rep_fg = "#047857" if rep_s == "완료" else ("#475569" if rep_s == "대상아님" else "#92400E")

            col_row, col_btn = st.columns([5.9, 0.85])
            with col_row:
                st.markdown(
                    f'<div style="display:grid; grid-template-columns:1.05fr 1.15fr 0.95fr 1.55fr 0.95fr; '
                    f'gap:6px; align-items:center; padding:7px 8px; background:#FFFFFF; '
                    f'border:1px solid #E2E8F0; border-radius:8px; font-size:0.8rem; color:#0F172A;">'
                    f'<span style="font-variant-numeric:tabular-nums; font-weight:700;">{html_lib.escape(st_date_s)}{kind_tag}</span>'
                    f'<span><b>{html_lib.escape(u["room_label"])}</b> '
                    f'<span style="color:#475569;">{html_lib.escape(u["tenant_name"])}</span></span>'
                    f'<span style="color:#475569; font-variant-numeric:tabular-nums;">{html_lib.escape(exp_date_s)}</span>'
                    f'<span style="font-variant-numeric:tabular-nums;">{html_lib.escape(fin_s)}</span>'
                    f'<span><span style="background:{rep_bg}; color:{rep_fg}; padding:2px 8px; border-radius:999px; font-size:0.72rem; font-weight:700;">{html_lib.escape(rep_s)}</span></span>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            with col_btn:
                if st.button("이동", key=f"new_go_{u['dong']}_{u['room']}", use_container_width=True):
                    st.session_state["renewal_selected_dong"] = u["dong"]
                    st.session_state["renewal_selected_room"] = u["room"]
                    st.session_state["sidebar_view"] = "renewal"
                    st.session_state["fullscreen_ref"] = None
                    st.session_state["active_dialog"] = None
                    st.rerun()


# ==============================================================================
# 5. 호실별 재계약 · 연장 누적 관리 화면
# ==============================================================================
def render_renewal_management_view(
    units: List[Dict[str, Any]],
    sel_year: int,
    sel_month: int,
    active_script_url: str,
    clear_caches_fn: Optional[Callable[[], None]] = None,
) -> None:
    flash_msg = st.session_state.pop("rn_flash_msg", "")
    if flash_msg:
        st.success(flash_msg)
    for w_msg in st.session_state.pop("rn_flash_warns", []):
        st.warning(w_msg)

    # ------------------------------------------------------------------
    # ① A동·B동 연동 호실 드롭다운
    # ------------------------------------------------------------------
    dong_opts = get_dong_options(units)
    cur_dong = st.session_state.get("renewal_selected_dong", dong_opts[0])
    if cur_dong not in dong_opts:
        cur_dong = dong_opts[0]

    sel_c1, sel_c2 = st.columns([1.0, 2.2])
    with sel_c1:
        chosen_dong = st.selectbox(
            "동 선택",
            dong_opts,
            index=dong_opts.index(cur_dong),
            key="rn_dong_select",
        )
    st.session_state["renewal_selected_dong"] = chosen_dong

    dong_units = get_sorted_rooms_for_dong(units, chosen_dong)
    if not dong_units:
        st.warning(f"{chosen_dong}에 등록된 호실이 없습니다.")
        return

    room_codes = [str(u["room"]).replace("호", "").strip() for u in dong_units]
    room_label_map = {str(u["room"]).replace("호", "").strip(): format_room_option_label(u) for u in dong_units}
    cur_room = str(st.session_state.get("renewal_selected_room", room_codes[0])).replace("호", "").strip()
    if cur_room not in room_codes:
        cur_room = room_codes[0]

    with sel_c2:
        chosen_room = st.selectbox(
            f"{chosen_dong} 호실 선택 (전체 {len(dong_units)}호실 · 오름차순)",
            room_codes,
            index=room_codes.index(cur_room),
            format_func=lambda r: room_label_map.get(r, f"{r}호"),
            key=f"rn_room_select_{chosen_dong}",
        )
    st.session_state["renewal_selected_room"] = chosen_room

    selected_unit = next(
        (u for u in dong_units if str(u["room"]).replace("호", "").strip() == chosen_room),
        dong_units[0],
    )
    unit_key = (selected_unit["dong"], str(selected_unit["room"]).replace("호", "").strip())
    room_history = db.list_renewals(unit_key[0], unit_key[1])
    cur_prog = (
        str(room_history[0].get("progress_status") or "만기임박(협의전)")
        if room_history
        else "만기임박(협의전)"
    )

    # 선택 호실 컴팩트 4단 가로형 KPI 바 ([보증금] | [월세·관리비] | [현재 계약기간] | [진행상태·신고여부])
    phone_str = str(selected_unit.get("phone") or "").strip()
    quick_contact_html = ""
    if phone_str:
        clean_p = "".join(ch for ch in phone_str if ch.isdigit() or ch == "+")
        sms_tmpl = (
            f"[회기동 임대차 연장 안내] {selected_unit['room_label']} {selected_unit['tenant_name']}님, "
            f"계약 만기({selected_unit['expiry_date'] or '예정'}) 관련 재계약/연장 조건 협의를 위해 연락드립니다."
        )
        quick_contact_html = (
            f'<div style="display:flex; gap:6px; flex-wrap:wrap;">'
            f'<a class="qlink qlink-call" href="tel:{clean_p}">전화 {html_lib.escape(phone_str)}</a>'
            f'<a class="qlink qlink-sms" href="sms:{clean_p}?body={urllib.parse.quote(sms_tmpl)}">연장 협의 문자</a>'
            f'</div>'
        )

    exp_badge = selected_unit.get("expiry_badge") or "만기 미입력"
    exp_state = selected_unit.get("expiry_state") or "normal"
    if exp_state == "extended":
        exp_pill_html = f'<span class="pill pill-exp-ext">{html_lib.escape(exp_badge)}</span>'
    elif exp_state in ("expired", "soon"):
        exp_pill_html = f'<span class="pill pill-exp-red">{html_lib.escape(exp_badge)}</span>'
    else:
        exp_pill_html = f'<span class="pill pill-exp-ok">{html_lib.escape(exp_badge)}</span>'

    rep_st = selected_unit["report_status"]
    rep_pill_cls = "pill-rep-done" if rep_st == "완료" else ("pill-rep-na" if rep_st == "대상아님" else "pill-rep-miss")
    chk_txt_u = str(selected_unit.get("needs_check_text") or "").strip()
    chk_pill_u = (
        f'<span class="pill pill-check" title="{html_lib.escape(chk_txt_u)}">확인필요: {html_lib.escape(chk_txt_u[:28])}</span>'
        if chk_txt_u
        else ""
    )

    st.markdown(
        f'<div class="erp-unit-shell">'
        f'<div class="erp-unit-shell-top">'
        f'<div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">'
        f'<span class="erp-unit-shell-title">{html_lib.escape(selected_unit["room_label"])}'
        f'<span class="erp-unit-shell-tenant">{html_lib.escape(selected_unit["tenant_name"])}</span></span>'
        f'{exp_pill_html}{chk_pill_u}'
        f'</div>'
        f'{quick_contact_html}'
        f'</div>'
        f'<div class="erp-kpi4">'
        f'<div class="erp-kpi4-cell">'
        f'<div class="erp-kpi4-k">보증금</div>'
        f'<div class="erp-kpi4-v">{db.format_manwon(selected_unit["deposit"])}</div>'
        f'<div class="erp-kpi4-sub">{db.format_won(selected_unit["deposit"])}</div>'
        f'</div>'
        f'<div class="erp-kpi4-cell">'
        f'<div class="erp-kpi4-k">월세 · 관리비</div>'
        f'<div class="erp-kpi4-v">월 {db.format_manwon(selected_unit["rent"])} · 관 {db.format_manwon(selected_unit["maintenance_fee"])}</div>'
        f'<div class="erp-kpi4-sub">월 합계 {db.format_won(selected_unit["total_bill"])}</div>'
        f'</div>'
        f'<div class="erp-kpi4-cell">'
        f'<div class="erp-kpi4-k">현재 계약기간</div>'
        f'<div class="erp-kpi4-v">{html_lib.escape(selected_unit["start_date"] or "미입력")} ~ {html_lib.escape(selected_unit["expiry_date"] or "미입력")}</div>'
        f'<div class="erp-kpi4-sub">누적 이력 {len(room_history)}건</div>'
        f'</div>'
        f'<div class="erp-kpi4-cell">'
        f'<div class="erp-kpi4-k">진행상태 · 신고여부</div>'
        f'<div style="display:flex; flex-wrap:wrap; gap:4px; margin-top:3px;">'
        f'{_status_pill_html(cur_prog)}'
        f'<span class="pill {rep_pill_cls}">신고 {html_lib.escape(rep_st)}</span>'
        f'</div>'
        f'</div>'
        f'</div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    # ------------------------------------------------------------------
    # ② 과거 ~ 현재 누적 재계약 · 연장 이력 (최신순 · 3px 얇은 포인트 라인 + 우측 하단 연한 이력ID)
    # ------------------------------------------------------------------
    st.markdown(f"### {selected_unit['room_label']} 누적 재계약 · 연장 이력 ({len(room_history)}건)")
    if not room_history:
        st.info(
            f"아직 {selected_unit['room_label']} ({selected_unit['tenant_name']})의 누적 재계약·연장 이력이 없습니다. "
            "아래 등록 폼에서 정식 재계약서 또는 약식 문자·카톡 연장 합의를 등록해 보세요."
        )
    else:
        for idx, rec in enumerate(room_history):
            hid = str(rec.get("history_id") or "")
            ctype = str(rec.get("contract_type") or "정식재계약")
            is_kakao_type = "카톡" in ctype
            is_sms_type = "약식" in ctype or "문자" in ctype
            if is_kakao_type:
                type_badge = '<span class="pill" style="background:#F0FDFA; color:#0F766E; border:1px solid #99F6E4;">카톡진행기록</span>'
                hist_accent = "#0F766E"
            elif is_sms_type:
                type_badge = '<span class="pill" style="background:#FEF3C7; color:#92400E; border:1px solid #FCD34D;">약식문자연장</span>'
                hist_accent = "#D97706"
            else:
                type_badge = '<span class="pill" style="background:#EFF6FF; color:#1E40AF; border:1px solid #BFDBFE;">정식재계약</span>'
                hist_accent = "#2563EB"
            p_status = str(rec.get("progress_status") or "만기임박(협의전)")
            rep_s = str(rec.get("report_status") or "미완료")
            created_s = str(rec.get("created_at") or "")
            rec_chk = db.extract_needs_check(rec)
            rec_chk_pill = (
                f'<span class="pill pill-check" title="{html_lib.escape(rec_chk)}">확인필요</span>'
                if rec_chk
                else ""
            )

            prev_rec = room_history[idx + 1] if idx + 1 < len(room_history) else None
            dep_diff = _format_diff_badge(rec["deposit"], prev_rec["deposit"]) if prev_rec else ""
            rent_diff = _format_diff_badge(rec["rent"], prev_rec["rent"]) if prev_rec else ""
            mfee_diff = _format_diff_badge(rec["maintenance_fee"], prev_rec["maintenance_fee"]) if prev_rec else ""

            sms_txt = str(rec.get("sms_content") or "").strip()
            sms_block = ""
            if sms_txt:
                escaped_sms = html_lib.escape(sms_txt).replace("\n", "<br/>")
                memo_title = "카톡방 진행 · 협의 내용" if is_kakao_type else "약식 문자 · 카톡 연장 합의 내용"
                sms_block = (
                    '<div style="margin-top:8px; background:#F8FAFC; border:1px solid #E2E8F0; '
                    f'border-left:3px solid {hist_accent}; border-radius:6px; padding:9px 11px; '
                    'font-size:0.84rem; color:#1E293B; line-height:1.5;">'
                    f'<div style="font-size:0.73rem; font-weight:700; color:#475569; margin-bottom:3px;">{memo_title}</div>'
                    f'{escaped_sms}'
                    '</div>'
                )

            st.markdown(
                f'<div class="erp-hist-card" style="--hist-accent:{hist_accent};">'
                f'<div class="unit-head" style="margin-bottom:8px;">'
                f'<div class="unit-title" style="font-size:0.94rem;">{len(room_history) - idx}차 기록 · {html_lib.escape(rec.get("tenant_name") or selected_unit["tenant_name"])}</div>'
                f'<div class="pill-row">{type_badge}{_status_pill_html(p_status)}{rec_chk_pill}'
                f'<span class="pill pill-rep-done">신고 {html_lib.escape(rep_s)}</span></div>'
                f'</div>'
                f'<div class="unit-meta-grid">'
                f'<div class="unit-meta-item" style="grid-column: span 2;">'
                f'<span class="unit-meta-k">계약기간 변동</span>'
                f'<span class="unit-meta-v">이전만기 {html_lib.escape(rec.get("prev_expiry_date") or "-")} → '
                f'<b>{html_lib.escape(rec.get("new_start_date") or "-")} ~ {html_lib.escape(rec.get("new_expiry_date") or "-")}</b></span>'
                f'</div>'
                f'<div class="unit-meta-item"><span class="unit-meta-k">보증금</span>'
                f'<span class="unit-meta-v">{db.format_manwon(rec["deposit"])} {dep_diff}</span></div>'
                f'<div class="unit-meta-item"><span class="unit-meta-k">월세 · 관리비</span>'
                f'<span class="unit-meta-v">월 {db.format_manwon(rec["rent"])} {rent_diff} / 관 {db.format_manwon(rec["maintenance_fee"])} {mfee_diff}</span></div>'
                f'</div>'
                f'{sms_block}'
                f'<div class="erp-hist-foot">'
                f'<span>등록일시 {html_lib.escape(created_s)}</span>'
                f'<span style="color:#94A3B8; font-family:monospace;">{html_lib.escape(hid)}</span>'
                f'</div>'
                f'</div>',
                unsafe_allow_html=True,
            )

            # 첨부파일 미리보기 & 다운로드
            attachments = decode_attachments(rec.get("attachment_data", ""), rec.get("attachment_names", ""))
            if attachments:
                att_cols = st.columns(min(len(attachments), 3))
                for a_i, att in enumerate(attachments):
                    with att_cols[a_i % min(len(attachments), 3)]:
                        if att.get("oversized"):
                            st.warning(f"📎 {att['name']} (용량 초과로 시트에는 파일명만 보관됨)")
                            continue
                        if str(att["mime"]).startswith("image/"):
                            st.image(att["bytes"], caption=att["name"], width="stretch")
                        else:
                            st.info(f"📄 {att['name']}")
                        st.download_button(
                            f"📥 {att['name']} 다운로드",
                            data=att["bytes"],
                            file_name=att["name"],
                            mime=att["mime"],
                            key=f"dl_att_{hid}_{a_i}",
                            use_container_width=True,
                        )
            elif str(rec.get("attachment_names") or "").strip():
                st.caption(f"📎 첨부파일명: {rec['attachment_names']}")

            # 기존 저장된 이력에 증빙자료 추가 누적 업로드 (덮어쓰기 없음)
            with st.expander(f"📎 증빙자료 추가 업로드 (기존 {len(attachments)}개 유지 · 누적 추가)", expanded=False):
                st.caption(
                    "기존에 저장된 문자 캡처·계약서를 그대로 유지하면서, 나중에 받은 정식 재계약서나 "
                    "주택임대차신고 필증 등을 추가로 누적 첨부해 구글 시트 [재계약이력]에 바로 반영합니다."
                )
                app_q_key = f"rn_append_q_{hid}"
                app_v_key = f"rn_append_v_{hid}"
                staged_append = _render_cumulative_uploader(
                    queue_key=app_q_key,
                    ver_key=app_v_key,
                    label="추가할 증빙자료 선택 (PDF, JPG, PNG · 여러 번 나눠서 선택 가능)",
                    allowed_types=["pdf", "jpg", "jpeg", "png", "webp"],
                )
                if st.button(
                    f"📎 증빙자료 누적 저장 및 시트 동기화 ({len(staged_append)}개 추가)",
                    type="primary",
                    use_container_width=True,
                    disabled=(len(staged_append) == 0),
                    key=f"btn_append_save_{hid}",
                ):
                    merged_names, merged_json, tot_cnt, merge_warns = merge_and_encode_attachments(
                        rec.get("attachment_data", ""),
                        rec.get("attachment_names", ""),
                        staged_append,
                    )
                    updated_rec = db.upsert_renewal(
                        {
                            **rec,
                            "attachment_names": merged_names,
                            "attachment_data": merged_json,
                        }
                    )
                    sync_note = ""
                    if active_script_url:
                        with st.spinner("구글 시트 [재계약이력]에 증빙자료 반영 중..."):
                            ok_ap, msg_ap = sync_mod.push_renewal_records_to_sheet(active_script_url, [updated_rec])
                        sync_note = f" ({msg_ap})" if ok_ap else f" (시트 반영 주의: {msg_ap})"
                    st.session_state[app_q_key] = []
                    st.session_state[app_v_key] = int(st.session_state.get(app_v_key, 0)) + 1
                    if clear_caches_fn:
                        clear_caches_fn()
                    st.session_state["rn_flash_msg"] = (
                        f"증빙자료 {len(staged_append)}개 누적 추가 완료! (총 {tot_cnt}개 보관){sync_note}"
                    )
                    if merge_warns:
                        st.session_state["rn_flash_warns"] = merge_warns
                    st.rerun()

            # 이력별 빠른 상태 수정 및 삭제
            hc1, hc2, hc3 = st.columns([1.8, 1.0, 0.8])
            with hc1:
                upd_st = st.selectbox(
                    "진행상태 변경",
                    db.RENEWAL_STATUS_OPTIONS,
                    index=db.RENEWAL_STATUS_OPTIONS.index(p_status) if p_status in db.RENEWAL_STATUS_OPTIONS else 0,
                    key=f"hist_st_{hid}",
                    label_visibility="collapsed",
                )
            with hc2:
                if st.button("💾 상태 반영", key=f"hist_save_{hid}", use_container_width=True):
                    updated_rec = db.upsert_renewal({**rec, "progress_status": upd_st})
                    if active_script_url:
                        ok_u, msg_u = sync_mod.push_renewal_records_to_sheet(active_script_url, [updated_rec])
                        if not ok_u:
                            st.warning(msg_u)
                    st.cache_data.clear()
                    if clear_caches_fn:
                        clear_caches_fn()
                    st.session_state["rn_flash_msg"] = f"진행상태가 [{upd_st}](으)로 업데이트되었습니다."
                    st.rerun()
            with hc3:
                if st.button("🗑️ 삭제", key=f"hist_del_{hid}", use_container_width=True):
                    st.session_state[f"confirm_del_rn_{hid}"] = True

            if st.session_state.get(f"confirm_del_rn_{hid}"):
                st.warning(f"이 재계약 이력(`{hid}`)을 삭제할까요?")
                dc1, dc2 = st.columns(2)
                with dc1:
                    if st.button("예, 삭제", key=f"yes_del_rn_{hid}", type="primary", use_container_width=True):
                        db.delete_renewal(hid)
                        if active_script_url:
                            sync_mod.delete_renewal_from_sheet(active_script_url, hid)
                        st.session_state.pop(f"confirm_del_rn_{hid}", None)
                        if clear_caches_fn:
                            clear_caches_fn()
                        st.rerun()
                with dc2:
                    if st.button("취소", key=f"no_del_rn_{hid}", use_container_width=True):
                        st.session_state.pop(f"confirm_del_rn_{hid}", None)
                        st.rerun()

    st.divider()

    # ------------------------------------------------------------------
    # ③ 새 재계약 · 연장 등록 (달력 Date Picker + 여러 번 나눠 누적 업로드 지원)
    # ------------------------------------------------------------------
    st.markdown(f"### {selected_unit['room_label']} 새 재계약 · 연장 등록")

    mode_choice = st.radio(
        "계약·연장 방식 선택",
        ["정식재계약", "약식문자연장"],
        format_func=lambda m: (
            "정식 재계약서 업로드 (PDF, JPG, PNG)"
            if m == "정식재계약"
            else "약식 문자·카톡 연장 합의 (텍스트 붙여넣기 + 캡처 다중 업로드)"
        ),
        horizontal=True,
        key=f"rn_mode_{unit_key[0]}_{unit_key[1]}",
    )

    form_seq = int(st.session_state.get("rn_form_seq", 0))
    # 기존 계약기간(이전 만기일): 누적 이력이 있다면 가장 최근 이력의 새 만기일 우선, 없으면 메인 시트 만기일 사용
    latest_rn_exp = str(room_history[0].get("new_expiry_date") or "").strip() if room_history else ""
    latest_rn_start = str(room_history[0].get("new_start_date") or "").strip() if room_history else ""
    effective_prev_exp = latest_rn_exp or str(selected_unit.get("expiry_date") or "").strip()
    effective_prev_start = latest_rn_start or str(selected_unit.get("start_date") or "").strip()

    field_ns = f"rn_f_{unit_key[0]}_{unit_key[1]}_{effective_prev_exp}_{form_seq}"
    sug_start_dt, sug_end_dt = suggest_next_date_objects(
        effective_prev_exp,
        effective_prev_start,
    )
    default_prog_idx = (
        db.RENEWAL_STATUS_OPTIONS.index("계약서작성완료")
        if mode_choice == "정식재계약"
        else db.RENEWAL_STATUS_OPTIONS.index("문자합의완료")
    )
    rep_opts = ["미완료", "완료", "대상아님"]
    cur_rep_idx = rep_opts.index(selected_unit["report_status"]) if selected_unit["report_status"] in rep_opts else 0

    with st.container(border=True):
        st.markdown(
            f'<div style="background:#f1f5f9; border-radius:10px; padding:8px 12px; font-size:0.86rem; color:#1e293b; margin-bottom:10px;">'
            f'<b>자동 불러오기 완료:</b> {html_lib.escape(selected_unit["room_label"])} · '
            f'임차인 <b>{html_lib.escape(selected_unit["tenant_name"])}</b> · '
            f'연락처 <b>{html_lib.escape(phone_str or "미입력")}</b> · '
            f'기준 만기일 <b>{html_lib.escape(effective_prev_exp or "미입력")}</b>'
            f'</div>',
            unsafe_allow_html=True,
        )

        st.markdown('<div class="form-sec-title">① 계약기간 · 조건 (달력 선택 · 현재 호실 정보 자동 채움)</div>', unsafe_allow_html=True)
        d1, d2, d3 = st.columns(3)
        with d1:
            f_prev_exp = st.text_input(
                "이전 만기일",
                value=effective_prev_exp,
                placeholder="YYYY-MM-DD",
                key=f"{field_ns}_prev_exp",
            )
        with d2:
            f_new_start_dt = st.date_input(
                "새 계약 시작일 (달력 선택)",
                value=sug_start_dt,
                min_value=DATE_PICKER_MIN,
                max_value=DATE_PICKER_MAX,
                format="YYYY-MM-DD",
                key=f"{field_ns}_new_start",
            )
        with d3:
            f_new_exp_dt = st.date_input(
                "새 계약 만기일 (달력 선택)",
                value=sug_end_dt,
                min_value=DATE_PICKER_MIN,
                max_value=DATE_PICKER_MAX,
                format="YYYY-MM-DD",
                key=f"{field_ns}_new_exp",
            )

        m1, m2, m3 = st.columns(3)
        with m1:
            f_dep = st.number_input(
                "보증금 (원)",
                min_value=0,
                step=1000000,
                value=int(selected_unit["deposit"]),
                key=f"{field_ns}_dep",
            )
        with m2:
            f_rent = st.number_input(
                "월세 (원)",
                min_value=0,
                step=10000,
                value=int(selected_unit["rent"]),
                key=f"{field_ns}_rent",
            )
        with m3:
            f_mfee = st.number_input(
                "관리비 (원)",
                min_value=0,
                step=10000,
                value=int(selected_unit["maintenance_fee"]),
                key=f"{field_ns}_mfee",
            )

        s1, s2, s3 = st.columns(3)
        with s1:
            f_tenant = st.text_input(
                "임차인명",
                value=selected_unit.get("tenant_name", ""),
                key=f"{field_ns}_tenant",
            )
        with s2:
            f_progress = st.selectbox(
                "진행상태",
                db.RENEWAL_STATUS_OPTIONS,
                index=default_prog_idx,
                key=f"{field_ns}_prog_{mode_choice}",
            )
        with s3:
            f_report = st.selectbox(
                "주택임대차신고 여부",
                rep_opts,
                index=cur_rep_idx,
                key=f"{field_ns}_rep",
            )

        st.markdown('<div class="form-sec-title">② 증빙 자료 (여러 번 나눠서 누적 업로드 가능)</div>', unsafe_allow_html=True)
        staged_q_key = f"rn_new_staged_{unit_key[0]}_{unit_key[1]}"
        staged_v_key = f"rn_new_staged_v_{unit_key[0]}_{unit_key[1]}"

        if mode_choice == "정식재계약":
            staged_files = _render_cumulative_uploader(
                queue_key=staged_q_key,
                ver_key=staged_v_key,
                label="📄 정식 재계약서 · 신고필증 업로드 (PDF, JPG, PNG · 여러 번 나눠 선택 시 자동 누적 · 이미지는 가로 800px 이하 자동 압축)",
                allowed_types=["pdf", "jpg", "jpeg", "png", "webp"],
            )
            f_sms = st.text_area(
                "📝 특약 · 협의 메모 (선택)",
                height=85,
                placeholder="재계약 특약사항이나 중개사·임차인 협의 메모를 입력하세요...",
                key=f"{field_ns}_sms",
            )
        else:
            f_sms = st.text_area(
                "💬 약식 문자 · 카톡 연장 합의 내용 (전문 붙여넣기)",
                height=130,
                placeholder="임차인과 주고받은 문자·카카오톡 연장 합의 원문을 그대로 붙여넣어 주세요...",
                key=f"{field_ns}_sms",
            )
            staged_files = _render_cumulative_uploader(
                queue_key=staged_q_key,
                ver_key=staged_v_key,
                label="🖼️ 문자 · 카톡 캡처 이미지 다중 업로드 (JPG, PNG · 다른 폴더/갤러리에서 여러 번 나눠 올려도 자동 누적 · 가로 800px 이하 JPEG 압축)",
                allowed_types=["jpg", "jpeg", "png", "webp", "pdf"],
            )

        update_main = st.checkbox(
            "✅ 메인 39가구 시트의 현재 계약정보(만기일·보증금·월세·관리비·신고여부)도 함께 최신화",
            value=True,
            key=f"{field_ns}_upd_main",
        )

        save_btn_label = (
            f"재계약 · 연장 이력 저장 및 시트 동기화 (첨부 {len(staged_files)}개)"
            if staged_files
            else "재계약 · 연장 이력 저장 및 시트 동기화"
        )
        if st.button(save_btn_label, type="primary", use_container_width=True, key=f"{field_ns}_submit"):
            new_start_iso = f_new_start_dt.isoformat() if isinstance(f_new_start_dt, datetime.date) else str(f_new_start_dt)
            new_exp_iso = f_new_exp_dt.isoformat() if isinstance(f_new_exp_dt, datetime.date) else str(f_new_exp_dt)
            if isinstance(f_new_start_dt, datetime.date) and isinstance(f_new_exp_dt, datetime.date) and f_new_exp_dt < f_new_start_dt:
                st.error("새 계약 만기일은 새 계약 시작일보다 이후 날짜여야 합니다.")
            else:
                att_names, att_data, att_warns = encode_file_dicts(staged_files)
                eff_report = "완료" if f_progress == "임대차신고완료" else f_report
                saved_rec = db.upsert_renewal(
                    {
                        "dong": selected_unit["dong"],
                        "room": unit_key[1],
                        "tenant_name": f_tenant.strip() or selected_unit["tenant_name"],
                        "contract_type": mode_choice,
                        "prev_expiry_date": f_prev_exp.strip(),
                        "new_start_date": new_start_iso,
                        "new_expiry_date": new_exp_iso,
                        "deposit": int(f_dep),
                        "rent": int(f_rent),
                        "maintenance_fee": int(f_mfee),
                        "progress_status": f_progress,
                        "sms_content": f_sms.strip(),
                        "attachment_names": att_names,
                        "attachment_data": att_data,
                        "report_status": eff_report,
                    }
                )

                if update_main:
                    db.upsert_contract(
                        {
                            **selected_unit,
                            "tenant_name": f_tenant.strip() or selected_unit["tenant_name"],
                            "deposit": int(f_dep),
                            "rent": int(f_rent),
                            "maintenance_fee": int(f_mfee),
                            "start_date": new_start_iso or selected_unit.get("start_date", ""),
                            "expiry_date": new_exp_iso or selected_unit.get("expiry_date", ""),
                            "report_status": eff_report,
                            "occupancy_status": "입주"
                            if (f_tenant.strip() and "공실" not in f_tenant)
                            else selected_unit.get("occupancy_status", "입주"),
                        },
                        contract_id=int(selected_unit["id"]),
                    )

                sync_msgs: List[str] = []
                if active_script_url:
                    with st.spinner("구글 시트 동기화 중..."):
                        if update_main:
                            ok_all, msg_all = sync_mod.push_to_google_sheet(active_script_url, sel_year, sel_month)
                            sync_msgs.append(msg_all if ok_all else f"메인 시트 동기화 주의: {msg_all}")
                        else:
                            ok_rn, msg_rn = sync_mod.push_renewal_records_to_sheet(active_script_url, [saved_rec])
                            sync_msgs.append(msg_rn if ok_rn else f"재계약이력 시트 동기화 주의: {msg_rn}")

                st.session_state[staged_q_key] = []
                st.session_state[staged_v_key] = int(st.session_state.get(staged_v_key, 0)) + 1
                st.session_state["rn_form_seq"] = form_seq + 1
                st.cache_data.clear()
                if clear_caches_fn:
                    clear_caches_fn()
                st.session_state["rn_flash_msg"] = (
                    f"{selected_unit['room_label']} {mode_choice} 이력 저장 및 최신 계약기간 연동 완료!"
                    + (f" (첨부 {len(staged_files)}개)" if staged_files else "")
                    + (f" ({' / '.join(sync_msgs)})" if sync_msgs else "")
                )
                if att_warns:
                    st.session_state["rn_flash_warns"] = att_warns
                st.rerun()
