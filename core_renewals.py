import base64
import datetime
import html as html_lib
import io
import json
import re
import urllib.parse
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
# 2. 이미지 자동 리사이징(가로 800px 이하 JPEG) & Base64 인코딩/디코딩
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


def encode_uploaded_files(uploaded_files: List[Any]) -> Tuple[str, str, List[str]]:
    """업로드된 파일(PDF/JPG/PNG)을 압축·Base64 JSON으로 직렬화합니다."""
    if not uploaded_files:
        return "", "", []
    if not isinstance(uploaded_files, list):
        uploaded_files = [uploaded_files]

    valid_files = [f for f in uploaded_files if f is not None]
    if not valid_files:
        return "", "", []

    # 구글 시트 단일 셀 50,000자 제한 내에 다중 이미지도 안전하게 들어가도록 파일별 예산 배분
    total_budget = 44000
    per_file_budget = max(7500, (total_budget - 400 * len(valid_files)) // len(valid_files))

    items: List[Dict[str, Any]] = []
    names: List[str] = []
    warnings: List[str] = []

    for uf in valid_files:
        raw_name = str(getattr(uf, "name", "attachment") or "attachment").strip()
        raw_bytes = uf.getvalue()
        lower_name = raw_name.lower()
        is_pdf = lower_name.endswith(".pdf") or getattr(uf, "type", "") == "application/pdf"

        if is_pdf:
            b64_raw = base64.b64encode(raw_bytes).decode("ascii")
            if len(b64_raw) <= per_file_budget:
                items.append({"name": raw_name, "mime": "application/pdf", "b64": b64_raw})
            else:
                comp = zlib.compress(raw_bytes, level=9)
                b64_z = base64.b64encode(comp).decode("ascii")
                if len(b64_z) <= 45000:
                    items.append({"name": raw_name, "mime": "application/pdf", "enc": "zlib+b64", "b64": b64_z})
                else:
                    # 로컬 DB에는 원본 보관, 시트 전송 시에만 50,000자 한도 보호 작동
                    items.append({"name": raw_name, "mime": "application/pdf", "enc": "zlib+b64", "b64": b64_z})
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


# ==============================================================================
# 3. 만기임박(D-90 ~ 만기초과) 목록 계산
# ==============================================================================
def get_expiring_units_90d(
    units: List[Dict[str, Any]],
    latest_status_map: Optional[Dict[Tuple[str, str], Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    status_map = latest_status_map if latest_status_map is not None else db.get_latest_renewal_status_map()
    result: List[Dict[str, Any]] = []
    for u in units:
        if u.get("is_vacant"):
            continue
        days = u.get("expiry_days")
        if days is None or days > 90:
            continue
        key = (str(u.get("dong") or "").strip(), str(u.get("room") or "").replace("호", "").strip())
        latest = status_map.get(key) or {}
        prog = str(latest.get("progress_status") or "만기임박(협의전)").strip()
        if prog not in db.RENEWAL_STATUS_OPTIONS:
            prog = "만기임박(협의전)"
        item = dict(u)
        item["renewal_status"] = prog
        item["latest_renewal"] = latest
        result.append(item)

    # 90일 이내 만기 예정(D-0 ~ D-90)을 가장 임박한 순으로 먼저 보여주고,
    # 이어서 최근 만기 초과 호실부터 D-Day 순으로 정렬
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


def _suggest_next_dates(prev_expiry_str: str) -> Tuple[str, str]:
    today = datetime.date.today()
    prev_dt = db.parse_date_safe(prev_expiry_str)
    if prev_dt:
        start_dt = prev_dt + datetime.timedelta(days=1)
    else:
        start_dt = today
    try:
        end_dt = start_dt.replace(year=start_dt.year + 2) - datetime.timedelta(days=1)
    except ValueError:
        end_dt = start_dt + datetime.timedelta(days=729)
    return start_dt.isoformat(), end_dt.isoformat()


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
@st.dialog("🔔 재계약 일정 · 진행현황", width="large")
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
                st.markdown(
                    f'<div style="padding-top:4px; line-height:1.35;">'
                    f'<b style="color:#0f172a; font-size:0.95rem;">{html_lib.escape(u["room_label"])}</b> '
                    f'<span style="color:#334155; font-weight:700;">{html_lib.escape(u["tenant_name"])}</span><br/>'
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
                    st.session_state["sidebar_view"] = "renewal"
                    st.session_state["fullscreen_ref"] = None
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
                        if clear_caches_fn:
                            clear_caches_fn()
                        st.success(f"{len(saved_recs)}건 상태 저장 및 구글 시트 반영 완료!")
                    else:
                        st.warning(f"앱에는 저장되었으나 시트 반영 주의: {msg_s}")
                else:
                    st.success(f"{len(saved_recs)}건 진행상태가 저장되었습니다.")
                st.session_state["open_renewal_dialog"] = False
                st.rerun()
    with act_r:
        if st.button("🔄 재계약·연장 관리로 이동", use_container_width=True, key="dlg_go_renewal"):
            st.session_state["sidebar_view"] = "renewal"
            st.session_state["fullscreen_ref"] = None
            st.session_state["open_renewal_dialog"] = False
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
    latest_map = db.get_latest_renewal_status_map()
    expiring_90 = get_expiring_units_90d(units, latest_map)

    st.markdown(
        '<div class="view-banner">'
        '<div>'
        '<div class="view-banner-title">🔄 호실별 재계약 · 연장 누적 관리</div>'
        '<div class="view-banner-sub">'
        '동·호실별 과거~현재 재계약서(PDF·사진)와 약식 문자·카톡 연장 합의를 한곳에 누적 저장하고 구글 시트 [재계약이력] 탭과 자동 동기화합니다.'
        '</div>'
        '</div>'
        '</div>',
        unsafe_allow_html=True,
    )

    nav_c1, nav_c2, nav_c3 = st.columns([1.0, 1.35, 1.05])
    with nav_c1:
        if st.button("← 기본 대시보드로", use_container_width=True, key="back_from_renewal"):
            st.session_state["sidebar_view"] = "main"
            st.rerun()
    with nav_c2:
        if st.button(
            f"🔔 재계약 일정·진행현황 (만기임박 {len(expiring_90)}건)",
            type="primary",
            use_container_width=True,
            key="open_dlg_from_renewal",
        ):
            st.session_state["open_renewal_dialog"] = True
            st.rerun()
    with nav_c3:
        if st.button("☁️ 시트 재계약이력 새로고침", use_container_width=True, key="sync_renewals_btn"):
            if not active_script_url:
                st.warning("구글 시트 Apps Script URL이 연결되어 있지 않습니다.")
            else:
                with st.spinner("구글 시트 [재계약이력] 불러오는 중..."):
                    ok_r, cnt_r, msg_r = sync_mod.fetch_renewals_from_sheet(active_script_url)
                if clear_caches_fn:
                    clear_caches_fn()
                if ok_r:
                    st.success(msg_r)
                    st.rerun()
                else:
                    st.error(msg_r)

    flash_msg = st.session_state.pop("rn_flash_msg", "")
    if flash_msg:
        st.success(flash_msg)

    # ------------------------------------------------------------------
    # ① A동·B동 연동 호실 드롭다운
    # ------------------------------------------------------------------
    dong_opts = get_dong_options(units)
    cur_dong = st.session_state.get("renewal_selected_dong", dong_opts[0])
    if cur_dong not in dong_opts:
        cur_dong = dong_opts[0]

    sel_c1, sel_c2 = st.columns([1.0, 2.0])
    with sel_c1:
        chosen_dong = st.selectbox(
            "🏢 동 선택",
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
            f"🚪 {chosen_dong} 호실 선택 (전체 {len(dong_units)}호실 · 오름차순)",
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

    # 선택 호실 현재 계약 요약 카드
    phone_str = str(selected_unit.get("phone") or "").strip()
    quick_contact_html = ""
    if phone_str:
        clean_p = "".join(ch for ch in phone_str if ch.isdigit() or ch == "+")
        sms_tmpl = (
            f"[회기동 임대차 연장 안내] {selected_unit['room_label']} {selected_unit['tenant_name']}님, "
            f"계약 만기({selected_unit['expiry_date'] or '예정'}) 관련 재계약/연장 조건 협의를 위해 연락드립니다."
        )
        quick_contact_html = (
            f'<div class="quick-link-row">'
            f'<a class="qlink qlink-call" href="tel:{clean_p}">📞 {html_lib.escape(phone_str)}</a>'
            f'<a class="qlink qlink-sms" href="sms:{clean_p}?body={urllib.parse.quote(sms_tmpl)}">💬 연장 협의 문자 보내기</a>'
            f'</div>'
        )

    exp_badge = selected_unit.get("expiry_badge") or "만기 미입력"
    exp_cls = "pill-exp-red" if selected_unit.get("expiry_state") in ("expired", "soon") else "pill-exp-ok"
    st.markdown(
        f'<div class="unit-card" style="--card-accent:#2563eb; background:#f8fbff;">'
        f'<div class="unit-head">'
        f'<div class="unit-title">{html_lib.escape(selected_unit["room_label"])}'
        f'<span class="unit-tenant">{html_lib.escape(selected_unit["tenant_name"])}</span></div>'
        f'<div class="pill-row">'
        f'{_status_pill_html(cur_prog)}'
        f'<span class="pill {exp_cls}">⏰ {html_lib.escape(exp_badge)}</span>'
        f'<span class="pill pill-rep-done">신고: {html_lib.escape(selected_unit["report_status"])}</span>'
        f'</div>'
        f'</div>'
        f'<div class="unit-meta-grid">'
        f'<div class="unit-meta-item"><span class="unit-meta-k">현재 보증금</span>'
        f'<span class="unit-meta-v">{db.format_manwon(selected_unit["deposit"])} ({db.format_won(selected_unit["deposit"])})</span></div>'
        f'<div class="unit-meta-item"><span class="unit-meta-k">현재 월세 / 관리비</span>'
        f'<span class="unit-meta-v">월 {db.format_manwon(selected_unit["rent"])} + 관 {db.format_manwon(selected_unit["maintenance_fee"])}</span></div>'
        f'<div class="unit-meta-item" style="grid-column: span 2;"><span class="unit-meta-k">현재 계약기간 (시작일 ~ 만기일)</span>'
        f'<span class="unit-meta-v">{html_lib.escape(selected_unit["start_date"] or "미입력")} ~ {html_lib.escape(selected_unit["expiry_date"] or "미입력")}</span></div>'
        f'</div>'
        f'{quick_contact_html}'
        f'</div>',
        unsafe_allow_html=True,
    )

    # ------------------------------------------------------------------
    # ② 과거 ~ 현재 누적 재계약 · 연장 이력 (최신순)
    # ------------------------------------------------------------------
    st.markdown(f"### 📋 {selected_unit['room_label']} 누적 재계약 · 연장 이력 ({len(room_history)}건)")
    if not room_history:
        st.info(
            f"아직 **{selected_unit['room_label']} ({selected_unit['tenant_name']})**의 누적 재계약·연장 이력이 없습니다. "
            "아래 등록 폼에서 정식 재계약서 또는 약식 문자·카톡 연장 합의를 등록해 보세요."
        )
    else:
        for idx, rec in enumerate(room_history):
            hid = str(rec.get("history_id") or "")
            ctype = str(rec.get("contract_type") or "정식재계약")
            is_sms_type = "약식" in ctype or "문자" in ctype
            type_badge = (
                '<span class="pill" style="background:#fef3c7; color:#92400e; border:1px solid #fcd34d;">💬 약식문자연장</span>'
                if is_sms_type
                else '<span class="pill" style="background:#dbeafe; color:#1e40af; border:1px solid #93c5fd;">📄 정식재계약</span>'
            )
            p_status = str(rec.get("progress_status") or "만기임박(협의전)")
            rep_s = str(rec.get("report_status") or "미완료")
            created_s = str(rec.get("created_at") or "")

            # 직전 이력(오래된 쪽 = idx+1)과 비교해 보증금/월세 변동 표시
            prev_rec = room_history[idx + 1] if idx + 1 < len(room_history) else None
            dep_diff = _format_diff_badge(rec["deposit"], prev_rec["deposit"]) if prev_rec else ""
            rent_diff = _format_diff_badge(rec["rent"], prev_rec["rent"]) if prev_rec else ""
            mfee_diff = _format_diff_badge(rec["maintenance_fee"], prev_rec["maintenance_fee"]) if prev_rec else ""

            sms_txt = str(rec.get("sms_content") or "").strip()
            sms_block = ""
            if sms_txt:
                escaped_sms = html_lib.escape(sms_txt).replace("\n", "<br/>")
                sms_block = (
                    '<div style="margin-top:8px; background:#f8fafc; border:1px solid #cbd5e1; '
                    'border-left:4px solid #3b82f6; border-radius:8px; padding:10px 12px; '
                    'font-size:0.86rem; color:#1e293b; line-height:1.55;">'
                    '<div style="font-size:0.75rem; font-weight:800; color:#1d4ed8; margin-bottom:4px;">💬 약식 문자 · 카톡 연장 합의 내용</div>'
                    f'{escaped_sms}'
                    '</div>'
                )

            st.markdown(
                f'<div class="unit-card" style="--card-accent:{"#d97706" if is_sms_type else "#2563eb"};">'
                f'<div class="unit-head">'
                f'<div class="unit-title" style="font-size:0.98rem;">#{len(room_history) - idx}차 기록 · {html_lib.escape(rec.get("tenant_name") or selected_unit["tenant_name"])}</div>'
                f'<div class="pill-row">{type_badge}{_status_pill_html(p_status)}'
                f'<span class="pill pill-rep-done">신고: {html_lib.escape(rep_s)}</span></div>'
                f'</div>'
                f'<div style="font-size:0.8rem; color:#64748b; margin-bottom:6px;">'
                f'등록일시: {html_lib.escape(created_s)} · 이력ID: <code>{html_lib.escape(hid)}</code>'
                f'</div>'
                f'<div class="unit-meta-grid">'
                f'<div class="unit-meta-item" style="grid-column: span 2;">'
                f'<span class="unit-meta-k">계약기간 변동</span>'
                f'<span class="unit-meta-v">이전만기 {html_lib.escape(rec.get("prev_expiry_date") or "-")} → '
                f'<b>{html_lib.escape(rec.get("new_start_date") or "-")} ~ {html_lib.escape(rec.get("new_expiry_date") or "-")}</b></span>'
                f'</div>'
                f'<div class="unit-meta-item"><span class="unit-meta-k">보증금</span>'
                f'<span class="unit-meta-v">{db.format_manwon(rec["deposit"])} {dep_diff}</span></div>'
                f'<div class="unit-meta-item"><span class="unit-meta-k">월세 / 관리비</span>'
                f'<span class="unit-meta-v">월 {db.format_manwon(rec["rent"])} {rent_diff} / 관 {db.format_manwon(rec["maintenance_fee"])} {mfee_diff}</span></div>'
                f'</div>'
                f'{sms_block}'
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
                    if clear_caches_fn:
                        clear_caches_fn()
                    st.success("진행상태가 업데이트되었습니다.")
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
    # ③ 새 재계약 · 연장 등록 폼 (선택된 호실 정보 자동 입력)
    # ------------------------------------------------------------------
    st.markdown(f"### ➕ {selected_unit['room_label']} 새 재계약 · 연장 등록")

    mode_choice = st.radio(
        "계약·연장 방식 선택",
        [
            "정식재계약",
            "약식문자연장",
        ],
        format_func=lambda m: (
            "📄 정식 재계약서 업로드 (PDF, JPG, PNG)"
            if m == "정식재계약"
            else "💬 약식 문자·카톡 연장 합의 (텍스트 붙여넣기 + 캡처 이미지 다중 업로드)"
        ),
        horizontal=True,
        key=f"rn_mode_{unit_key[0]}_{unit_key[1]}",
    )

    form_seq = int(st.session_state.get("rn_form_seq", 0))
    form_key = f"rn_new_form_{unit_key[0]}_{unit_key[1]}_{mode_choice}_{form_seq}"
    sug_start, sug_end = _suggest_next_dates(selected_unit.get("expiry_date", ""))
    default_prog_idx = (
        db.RENEWAL_STATUS_OPTIONS.index("계약서작성완료")
        if mode_choice == "정식재계약"
        else db.RENEWAL_STATUS_OPTIONS.index("문자합의완료")
    )
    rep_opts = ["미완료", "완료", "대상아님"]
    cur_rep_idx = rep_opts.index(selected_unit["report_status"]) if selected_unit["report_status"] in rep_opts else 0

    with st.form(form_key):
        st.markdown(
            f'<div style="background:#f1f5f9; border-radius:10px; padding:8px 12px; font-size:0.86rem; color:#1e293b; margin-bottom:10px;">'
            f'<b>자동 불러오기 완료:</b> {html_lib.escape(selected_unit["room_label"])} · '
            f'임차인 <b>{html_lib.escape(selected_unit["tenant_name"])}</b> · '
            f'연락처 <b>{html_lib.escape(phone_str or "미입력")}</b>'
            f'</div>',
            unsafe_allow_html=True,
        )

        st.markdown('<div class="form-sec-title">① 계약기간 · 조건 (현재 호실 정보 자동 채움)</div>', unsafe_allow_html=True)
        d1, d2, d3 = st.columns(3)
        with d1:
            f_prev_exp = st.text_input("이전 만기일", value=selected_unit.get("expiry_date", ""), placeholder="YYYY-MM-DD")
        with d2:
            f_new_start = st.text_input("새 계약 시작일", value=sug_start, placeholder="YYYY-MM-DD")
        with d3:
            f_new_exp = st.text_input("새 계약 만기일", value=sug_end, placeholder="YYYY-MM-DD")

        m1, m2, m3 = st.columns(3)
        with m1:
            f_dep = st.number_input("보증금 (원)", min_value=0, step=1000000, value=int(selected_unit["deposit"]))
        with m2:
            f_rent = st.number_input("월세 (원)", min_value=0, step=10000, value=int(selected_unit["rent"]))
        with m3:
            f_mfee = st.number_input("관리비 (원)", min_value=0, step=10000, value=int(selected_unit["maintenance_fee"]))

        s1, s2, s3 = st.columns(3)
        with s1:
            f_tenant = st.text_input("임차인명", value=selected_unit.get("tenant_name", ""))
        with s2:
            f_progress = st.selectbox("진행상태", db.RENEWAL_STATUS_OPTIONS, index=default_prog_idx)
        with s3:
            f_report = st.selectbox("주택임대차신고 여부", rep_opts, index=cur_rep_idx)

        st.markdown('<div class="form-sec-title">② 증빙 자료 (계약서 · 문자 내용 · 캡처 이미지)</div>', unsafe_allow_html=True)
        if mode_choice == "정식재계약":
            f_files = st.file_uploader(
                "📄 정식 재계약서 업로드 (PDF, JPG, PNG · 여러 장 선택 가능 · 이미지는 가로 800px 이하 자동 압축)",
                type=["pdf", "jpg", "jpeg", "png", "webp"],
                accept_multiple_files=True,
            )
            f_sms = st.text_area(
                "📝 특약 · 협의 메모 (선택)",
                height=85,
                placeholder="재계약 특약사항이나 중개사·임차인 협의 메모를 입력하세요...",
            )
        else:
            f_sms = st.text_area(
                "💬 약식 문자 · 카톡 연장 합의 내용 (전문 붙여넣기)",
                height=130,
                placeholder="임차인과 주고받은 문자·카카오톡 연장 합의 원문을 그대로 붙여넣어 주세요...",
            )
            f_files = st.file_uploader(
                "🖼️ 문자 · 카톡 캡처 이미지 다중 업로드 (JPG, PNG · 가로 800px 이하 JPEG 자동 압축)",
                type=["jpg", "jpeg", "png", "webp"],
                accept_multiple_files=True,
            )

        update_main = st.checkbox(
            "✅ 메인 39가구 시트의 현재 계약정보(만기일·보증금·월세·관리비·신고여부)도 함께 최신화",
            value=True,
        )

        submitted = st.form_submit_button(
            "💾 재계약 · 연장 이력 저장 및 구글 시트 동기화",
            type="primary",
            use_container_width=True,
        )

        if submitted:
            att_names, att_data, att_warns = encode_uploaded_files(f_files or [])
            eff_report = "완료" if f_progress == "임대차신고완료" else f_report
            saved_rec = db.upsert_renewal(
                {
                    "dong": selected_unit["dong"],
                    "room": unit_key[1],
                    "tenant_name": f_tenant.strip() or selected_unit["tenant_name"],
                    "contract_type": mode_choice,
                    "prev_expiry_date": f_prev_exp.strip(),
                    "new_start_date": f_new_start.strip(),
                    "new_expiry_date": f_new_exp.strip(),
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

            # 메인 39가구 contracts 최신화
            if update_main:
                db.upsert_contract(
                    {
                        **selected_unit,
                        "tenant_name": f_tenant.strip() or selected_unit["tenant_name"],
                        "deposit": int(f_dep),
                        "rent": int(f_rent),
                        "maintenance_fee": int(f_mfee),
                        "start_date": f_new_start.strip() or selected_unit.get("start_date", ""),
                        "expiry_date": f_new_exp.strip() or selected_unit.get("expiry_date", ""),
                        "report_status": eff_report,
                        "occupancy_status": "입주"
                        if (f_tenant.strip() and "공실" not in f_tenant)
                        else selected_unit.get("occupancy_status", "입주"),
                    },
                    contract_id=int(selected_unit["id"]),
                )

            # 구글 시트 동기화
            sync_msgs: List[str] = []
            if active_script_url:
                with st.spinner("구글 시트 동기화 중..."):
                    if update_main:
                        ok_all, msg_all = sync_mod.push_to_google_sheet(active_script_url, sel_year, sel_month)
                        sync_msgs.append(msg_all if ok_all else f"메인 시트 동기화 주의: {msg_all}")
                    else:
                        ok_rn, msg_rn = sync_mod.push_renewal_records_to_sheet(active_script_url, [saved_rec])
                        sync_msgs.append(msg_rn if ok_rn else f"재계약이력 시트 동기화 주의: {msg_rn}")

            for w in att_warns:
                st.warning(w)
            st.session_state["rn_form_seq"] = form_seq + 1
            if clear_caches_fn:
                clear_caches_fn()
            st.session_state["rn_flash_msg"] = (
                f"{selected_unit['room_label']} {mode_choice} 이력 저장 완료!"
                + (f" ({' / '.join(sync_msgs)})" if sync_msgs else "")
            )
            st.rerun()
