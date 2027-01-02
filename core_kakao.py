import datetime
import html as html_lib
import io
import json
import os
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import pandas as pd
import streamlit as st

import core_db as db
import core_sync as sync_mod

try:
    from google import genai
    from google.genai import types as genai_types
    HAS_GENAI = True
except Exception:
    genai = None
    genai_types = None
    HAS_GENAI = False

try:
    from pypdf import PdfReader
    HAS_PYPDF = True
except Exception:
    PdfReader = None
    HAS_PYPDF = False

try:
    import docx as python_docx
    HAS_DOCX = True
except Exception:
    python_docx = None
    HAS_DOCX = False

try:
    from PIL import Image, ImageOps
    HAS_PIL = True
except Exception:
    Image = None
    ImageOps = None
    HAS_PIL = False

KAKAO_VER = "10.0"

GEMINI_MODEL_CANDIDATES = [
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
]

UNIT_CATEGORY_OPTIONS = [
    "공실",
    "퇴실예정",
    "조기퇴실희망",
    "재계약협의",
    "재계약확정",
    "신규계약진행",
    "중개의뢰중",
]

SETTLEMENT_OPTIONS = [
    "영수증대기",
    "정산예정",
    "정산완료",
]

UNIT_EDITOR_COLUMNS = [
    "반영",
    "동",
    "호수",
    "임차인명",
    "현재상태_구분",
    "계약서상_만기일",
    "퇴실_또는_이사희망일",
    "진행중_임대조건",
    "임차인_희망사항",
    "임대인_희망사항",
    "중개업소_조정내용",
    "실무판단_및_조치사항",
    "진행상태",
]

REPAIR_EDITOR_COLUMNS = [
    "반영",
    "대상",
    "발생일",
    "수리항목",
    "상세내용",
    "비용",
    "정산상태",
    "비고",
]


# ==============================================================================
# 1. Gemini API 키 안전 조회
# ==============================================================================
def get_gemini_api_key() -> str:
    try:
        val = st.secrets.get("GEMINI_API_KEY", "")
        if val and str(val).strip():
            return str(val).strip()
    except Exception:
        pass
    env_val = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_val:
        return env_val
    sess_val = str(st.session_state.get("temp_gemini_api_key") or "").strip()
    if sess_val:
        return sess_val
    saved = db.get_setting("gemini_api_key", "").strip()
    if saved:
        return saved
    return ""


# ==============================================================================
# 2. 다중 포맷 입력 파싱 (이미지 · PDF · TXT · DOCX · 직접 붙여넣기)
# ==============================================================================
def _prepare_image_bytes(raw_bytes: bytes, max_side: int = 1600) -> bytes:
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
        if max(img.width, img.height) > max_side:
            img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85, optimize=True)
        return buf.getvalue()
    except Exception:
        return raw_bytes


def _decode_text_bytes(raw_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp949", "euc-kr"):
        try:
            return raw_bytes.decode(enc)
        except Exception:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _extract_pdf_text(raw_bytes: bytes) -> str:
    if not HAS_PYPDF:
        return ""
    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
        chunks = []
        for idx, page in enumerate(reader.pages):
            txt = (page.extract_text() or "").strip()
            if txt:
                chunks.append(f"[PDF p.{idx + 1}]\n{txt}")
        return "\n\n".join(chunks)
    except Exception:
        return ""


def _extract_docx_text(raw_bytes: bytes) -> str:
    if not HAS_DOCX:
        return ""
    try:
        doc = python_docx.Document(io.BytesIO(raw_bytes))
        lines: List[str] = []
        for p in doc.paragraphs:
            t = (p.text or "").strip()
            if t:
                lines.append(t)
        for tbl in doc.tables:
            for row in tbl.rows:
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                if any(cells):
                    lines.append(" | ".join(cells))
        return "\n".join(lines)
    except Exception:
        return ""


def build_multimodal_inputs(
    uploaded_files: List[Any],
    pasted_text: str,
) -> Tuple[List[str], List[Tuple[str, bytes, str]], List[str]]:
    """업로드 파일과 텍스트를 (텍스트 조각 목록, 바이너리 파트 목록(name, bytes, mime), 파일명 목록)으로 정리합니다."""
    text_blocks: List[str] = []
    binary_parts: List[Tuple[str, bytes, str]] = []
    file_names: List[str] = []

    if pasted_text and pasted_text.strip():
        text_blocks.append("[직접 붙여넣은 카톡 대화 내용]\n" + pasted_text.strip())

    for uf in uploaded_files or []:
        if uf is None:
            continue
        fname = str(getattr(uf, "name", "file") or "file").strip()
        raw_b = uf.getvalue()
        if not raw_b:
            continue
        file_names.append(fname)
        low = fname.lower()

        if low.endswith((".png", ".jpg", ".jpeg", ".webp")):
            img_b = _prepare_image_bytes(raw_b)
            binary_parts.append((fname, img_b, "image/jpeg"))
        elif low.endswith(".pdf"):
            pdf_txt = _extract_pdf_text(raw_b)
            if pdf_txt:
                text_blocks.append(f"[PDF 문서: {fname}]\n{pdf_txt}")
            # 텍스트가 거의 없는 스캔/이미지 PDF인 경우에만 원본 바이너리를 함께 전달해 응답 속도·안정성 향상
            if len(pdf_txt.strip()) < 120 and len(raw_b) <= 12 * 1024 * 1024:
                binary_parts.append((fname, raw_b, "application/pdf"))
        elif low.endswith(".txt"):
            txt_s = _decode_text_bytes(raw_b).strip()
            if txt_s:
                text_blocks.append(f"[카톡 대화 텍스트 파일: {fname}]\n{txt_s}")
        elif low.endswith(".docx"):
            docx_s = _extract_docx_text(raw_b).strip()
            if docx_s:
                text_blocks.append(f"[워드 문서: {fname}]\n{docx_s}")
        else:
            txt_s = _decode_text_bytes(raw_b).strip()
            if txt_s:
                text_blocks.append(f"[첨부 텍스트: {fname}]\n{txt_s}")

    return text_blocks, binary_parts, file_names


# ==============================================================================
# 3. Gemini 2.5 Flash 구조화 JSON 추출
# ==============================================================================
def _strip_json_fences(raw_text: str) -> str:
    txt = str(raw_text or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```[a-zA-Z]*\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    return txt.strip()


def _normalize_dong(raw_dong: Any) -> str:
    s = str(raw_dong or "").strip().upper()
    if "A" in s:
        return "A동"
    if "B" in s:
        return "B동"
    return str(raw_dong or "").strip() or "A동"


def _normalize_room(raw_room: Any) -> str:
    return str(raw_room or "").replace("호", "").strip()


def _map_progress_status(구분: str, raw_status: str) -> str:
    s = str(raw_status or "").strip()
    if s in db.RENEWAL_STATUS_OPTIONS:
        return s
    if s == "완료" or "최종완료" in s:
        return "완료"
    if "신고완료" in s or "신고 완료" in s:
        return "임대차신고완료"
    if "계약서" in s or "확정" in 구분 or "재계약확정" in 구분:
        return "계약서작성완료"
    if "문자합의" in s or "합의완료" in s:
        return "문자합의완료"
    if "퇴실" in s or "중개" in s or 구분 in ("공실", "퇴실예정", "조기퇴실희망", "중개의뢰중", "신규계약진행"):
        return "퇴실·중개진행중"
    if "협의" in s or "협의" in 구분:
        return "연장협의중"
    return "만기임박(협의전)"


def _normalize_category(raw_cat: Any) -> str:
    cat = str(raw_cat or "").strip()
    if cat in UNIT_CATEGORY_OPTIONS:
        return cat
    if "신규" in cat:
        return "신규계약진행"
    if "확정" in cat:
        return "재계약확정"
    if "조기" in cat:
        return "조기퇴실희망"
    if "퇴실" in cat or "퇴거" in cat:
        return "퇴실예정"
    if "공실" in cat:
        return "공실"
    if "중개" in cat or "의뢰" in cat:
        return "중개의뢰중"
    return "재계약협의"


def _merge_text_unique(old_s: str, new_s: str) -> str:
    a = str(old_s or "").strip()
    b = str(new_s or "").strip()
    if not b or b == "-":
        return a
    if not a or a == "-":
        return b
    if b in a:
        return a
    if a in b:
        return b
    return f"{a} / {b}"


def normalize_ai_result(raw_obj: Dict[str, Any], units: List[Dict[str, Any]]) -> Dict[str, Any]:
    """AI JSON 응답을 실무 정밀 분류 규격(data_editor)에 맞게 안전 정규화하고, 동일 호실 중복 항목은 1건으로 통합합니다."""
    today_iso = datetime.date.today().isoformat()
    unit_lookup = {
        (str(u["dong"]).strip(), str(u["room"]).replace("호", "").strip()): u
        for u in units
    }

    merged_by_room: Dict[Tuple[str, str], Dict[str, Any]] = {}
    ordered_keys: List[Tuple[str, str]] = []

    for item in raw_obj.get("unit_updates") or []:
        if not isinstance(item, dict):
            continue
        dong = _normalize_dong(item.get("동") or item.get("dong"))
        room = _normalize_room(item.get("호수") or item.get("room"))
        if not room:
            continue
        matched = unit_lookup.get((dong, room)) or {}
        tname = str(item.get("임차인명") or item.get("tenant_name") or "").strip()
        if not tname and matched:
            tname = str(matched.get("tenant_name") or "")

        cat = _normalize_category(item.get("현재상태_구분") or item.get("구분"))
        prog = _map_progress_status(cat, str(item.get("진행상태") or "").strip())

        contract_exp = str(item.get("계약서상_만기일") or "").strip()
        if not contract_exp or contract_exp in ("-", "미기재", "미확인"):
            contract_exp = str(matched.get("expiry_date") or "").strip()

        desired_mv = str(
            item.get("퇴실_또는_이사희망일")
            or item.get("퇴실희망일")
            or item.get("퇴실_또는_만기일")
            or ""
        ).strip()
        if not desired_mv:
            desired_mv = "-"

        ongoing_cond = str(
            item.get("진행중_임대조건") or item.get("보증금_조건메모") or ""
        ).strip()
        tenant_wish = str(
            item.get("임차인_희망사항") or item.get("요약내용") or ""
        ).strip()
        landlord_wish = str(item.get("임대인_희망사항") or "").strip()
        broker_adj = str(
            item.get("중개업소_조정내용") or item.get("의뢰부동산") or ""
        ).strip()
        action_plan = str(
            item.get("실무판단_및_조치사항") or item.get("확인필요사항") or ""
        ).strip()

        key = (dong, room)
        if key not in merged_by_room:
            ordered_keys.append(key)
            merged_by_room[key] = {
                "반영": True,
                "동": dong,
                "호수": room,
                "임차인명": tname,
                "현재상태_구분": cat,
                "계약서상_만기일": contract_exp,
                "퇴실_또는_이사희망일": desired_mv,
                "진행중_임대조건": ongoing_cond,
                "임차인_희망사항": tenant_wish,
                "임대인_희망사항": landlord_wish,
                "중개업소_조정내용": broker_adj,
                "실무판단_및_조치사항": action_plan,
                "진행상태": prog,
            }
        else:
            prev = merged_by_room[key]
            prev["현재상태_구분"] = cat or prev["현재상태_구분"]
            prev["계약서상_만기일"] = contract_exp or prev["계약서상_만기일"]
            if desired_mv and desired_mv != "-":
                prev["퇴실_또는_이사희망일"] = desired_mv
            prev["진행중_임대조건"] = _merge_text_unique(prev["진행중_임대조건"], ongoing_cond)
            prev["임차인_희망사항"] = _merge_text_unique(prev["임차인_희망사항"], tenant_wish)
            prev["임대인_희망사항"] = _merge_text_unique(prev["임대인_희망사항"], landlord_wish)
            prev["중개업소_조정내용"] = _merge_text_unique(prev["중개업소_조정내용"], broker_adj)
            prev["실무판단_및_조치사항"] = _merge_text_unique(prev["실무판단_및_조치사항"], action_plan)
            prev["진행상태"] = prog or prev["진행상태"]

    unit_rows = [merged_by_room[k] for k in ordered_keys]

    repair_rows: List[Dict[str, Any]] = []
    for item in raw_obj.get("repair_updates") or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("수리항목") or item.get("title") or "").strip()
        if not title:
            continue
        s_stat = str(item.get("정산상태") or "영수증대기").strip()
        if s_stat not in SETTLEMENT_OPTIONS:
            if "완료" in s_stat:
                s_stat = "정산완료"
            elif "예정" in s_stat:
                s_stat = "정산예정"
            else:
                s_stat = "영수증대기"
        rdate = str(item.get("발생일") or "").strip() or today_iso
        repair_rows.append(
            {
                "반영": True,
                "대상": str(item.get("대상") or "전체 공용부").strip(),
                "발생일": rdate,
                "수리항목": title,
                "상세내용": str(item.get("상세내용") or "").strip(),
                "비용": db.parse_int_safe(item.get("비용", 0)),
                "정산상태": s_stat,
                "비고": str(item.get("비고") or "").strip(),
            }
        )

    raw_notes = raw_obj.get("general_notes") or []
    if isinstance(raw_notes, list):
        notes_text = "\n".join(f"- {str(n).strip()}" for n in raw_notes if str(n).strip())
    else:
        notes_text = str(raw_notes or "").strip()

    overall_summary = str(raw_obj.get("overall_summary") or "").strip()
    if not overall_summary:
        overall_summary = f"호실 실무 분류 {len(unit_rows)}건 · 수리/정산 {len(repair_rows)}건 추출"

    return {
        "unit_updates": unit_rows,
        "repair_updates": repair_rows,
        "general_notes": notes_text,
        "overall_summary": overall_summary,
    }


def analyze_kakao_with_gemini(
    api_key: str,
    uploaded_files: List[Any],
    pasted_text: str,
    units: List[Dict[str, Any]],
) -> Tuple[bool, Dict[str, Any], str]:
    if not HAS_GENAI:
        return False, {}, "`google-genai` 패키지가 설치되어 있지 않습니다. `requirements.txt`를 확인해 주세요."
    if not api_key:
        return False, {}, "GEMINI_API_KEY가 설정되어 있지 않습니다."

    text_blocks, binary_parts, file_names = build_multimodal_inputs(uploaded_files, pasted_text)
    if not text_blocks and not binary_parts:
        return False, {}, "분석할 파일 또는 붙여넣은 대화 내용이 없습니다."

    roster_lines = [
        f"{u['dong']} {u['room']}호: {u['tenant_name']} (상태 {u['occupancy_status']} / 보증금 {db.format_man_short(u['deposit'])} / 월세 {db.format_man_short(u['rent'])} / 관리비 {db.format_man_short(u['maintenance_fee'])} / 계약만기 {u['expiry_date'] or '미입력'})"
        for u in units
    ]
    today_iso = datetime.date.today().isoformat()

    prompt = f"""당신은 서울 동대문구 회기동 다가구주택(A동·B동 39가구) 임대인의 전담 부동산 자산관리 실무 분석 AI입니다.
오늘 날짜는 {today_iso}입니다.

첨부된 자료는 여러 화자(임대인, 관리인, 부동산 중개업소 등)가 여러 날짜에 걸쳐 주고받은 **정리되지 않은 카카오톡 원본 대화**(TXT, 캡처 이미지, PDF, 복사 붙여넣기 등)입니다.
일상 인사·안부·잡담·이모티콘은 모두 제외하고, **동·호실별(및 공용부 수리별)로 흩어진 대화 맥락을 하나의 완결된 실무 판단 데이터로 통합**하여 아래 JSON 스키마만 정확히 반환하세요.

[현재 39가구 기준 현황표 (계약서상 만기일·보증금·월세 자동 매칭 기준)]
{chr(10).join(roster_lines)}

반드시 아래 JSON 스키마만 정확히 반환하세요 (추가 설명 텍스트·코드펜스 금지):
{{
  "overall_summary": "이번 카톡방 원본 대화 핵심 요약 1~2문장",
  "unit_updates": [
    {{
      "동": "A동 또는 B동",
      "호수": "숫자만 예: 203, 403, 406",
      "임차인명": "대화 또는 기준 현황표 기준 임차인명 (공실이면 기존/공실 표기)",
      "현재상태_구분": "공실 | 퇴실예정 | 조기퇴실희망 | 재계약협의 | 재계약확정 | 신규계약진행 | 중개의뢰중 중 택1",
      "계약서상_만기일": "기존 계약 공식 만기일 YYYY-MM-DD (대화에 없으면 기준 현황표의 계약만기 자동 매칭)",
      "퇴실_또는_이사희망일": "임차인이 통보한 실제 퇴실일·이사 희망일 YYYY-MM-DD 또는 YYYY-MM (없으면 '-')",
      "진행중_임대조건": "현재 협의·중개 중인 보증금/월세/관리비 예: '보 5,000만 / 월 30만 / 관 10만 (반전세)', '보 3,000만 / 월 35만 / 관 8만 (동결)' (미언급 시 빈 문자열)",
      "임차인_희망사항": "임차인의 요구·사정 요약 예: '지방 이동으로 2월 조기퇴실 희망', '1년 연장 희망 후 부모님 상의 중'",
      "임대인_희망사항": "임대인의 기준·방침 요약 예: '기존 보증금 유지 우선, 최대 1~2천만 인하 허용', '월세 전환 불가', '잔금 퇴실 하루 전 입금'",
      "중개업소_조정내용": "부동산별 제안·조정·의뢰 내역 예: '경희대부동산: 5000/30/10 반전세 문의 / 이레부동산 추가 의뢰'",
      "실무판단_및_조치사항": "임대관리 실무 관점의 핵심 리스크와 즉시 확인할 조치사항 예: '원 만기(5/14) 전 조기퇴실이므로 중개보수 임차인 부담 안내 필요', '반환 보증금 7,850만 vs 8,000만 차액 확인 필수'",
      "진행상태": "만기임박(협의전) | 연장협의중 | 퇴실·중개진행중 | 문자합의완료 | 계약서작성완료 | 임대차신고완료 | 완료 중 택1"
    }}
  ],
  "repair_updates": [
    {{
      "대상": "예: A동 203호, A동 공용부, B동 공용부, 전체",
      "발생일": "YYYY-MM-DD 형식 (언급 없으면 {today_iso})",
      "수리항목": "짧은 수리 제목 예: 주차장 센서등 교체, 보일러 수리",
      "상세내용": "구체적 고장/조치 내용 및 업체 정보",
      "비용": 0,
      "정산상태": "영수증대기 | 정산예정 | 정산완료 중 택1",
      "비고": "추가 메모"
    }}
  ],
  "general_notes": [
    "부동산 연락처, 보증금 조정 공통 가이드라인, 임대인 전체 지침 등 단톡방 공통 메모"
  ]
}}

정밀 분석 규칙:
1. 같은 호실이 여러 날짜·메시지에 흩어져 언급되어도 반드시 **호실당 1개 객체로 통합 요약**하세요.
2. 계약서상 만기일보다 임차인의 퇴실/이사 희망일이 빠르면 `현재상태_구분`을 `조기퇴실희망`으로 분류하고, `실무판단_및_조치사항`에 조기퇴실에 따른 중개보수 부담 주체·다음 세입자 확보 여부 등 실무 포인트를 반드시 짚어 주세요.
3. 동이 생략된 호실은 [현재 39가구 기준 현황표]의 임차인명·보증금으로 동을 정확히 추론하세요.
4. 단톡방 전체에 적용되는 임대인 방침(예: 보증금 조정 한도, 월세 전환 기준)이 특정 호실 협의에도 해당하면 `임대인_희망사항`에 자연스럽게 반영하세요.
5. 비용은 반드시 정수(원 단위 숫자, 미확인 시 0)로 출력하고, 대화에 없는 사실을 지어내지 마세요.
"""

    contents: List[Any] = [prompt]
    if text_blocks:
        contents.append("\n\n".join(text_blocks))
    for fname, raw_b, mime in binary_parts:
        contents.append(f"[첨부파일: {fname}]")
        contents.append(genai_types.Part.from_bytes(data=raw_b, mime_type=mime))

    try:
        client = genai.Client(api_key=api_key)
        resp = None
        used_model = ""
        last_err = None
        for idx_m, model_name in enumerate(GEMINI_MODEL_CANDIDATES):
            max_tries = 2 if idx_m == 0 else 1
            for attempt in range(max_tries):
                try:
                    resp = client.models.generate_content(
                        model=model_name,
                        contents=contents,
                        config=genai_types.GenerateContentConfig(
                            response_mime_type="application/json",
                            temperature=0.1,
                        ),
                    )
                    used_model = model_name
                    break
                except Exception as me:
                    last_err = me
                    err_s = str(me)
                    is_transient = any(
                        tok in err_s
                        for tok in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED", "overloaded", "DEADLINE_EXCEEDED")
                    )
                    is_not_found = ("404" in err_s or "NOT_FOUND" in err_s)
                    if is_transient and attempt + 1 < max_tries:
                        time.sleep(1.5)
                        continue
                    if is_not_found or is_transient:
                        break
                    raise
            if resp is not None:
                break
        if resp is None:
            err_msg = str(last_err or "")
            if any(tok in err_msg for tok in ("503", "UNAVAILABLE", "429", "overloaded")):
                return (
                    False,
                    {},
                    "구글 AI 서버가 잠시 혼잡합니다(503). 5~10초 후 [AI 자동 분석 실행] 버튼을 한 번 더 눌러 주세요.",
                )
            raise last_err or RuntimeError("사용 가능한 Gemini 모델을 찾지 못했습니다.")
        raw_txt = _strip_json_fences(getattr(resp, "text", "") or "")
        parsed = json.loads(raw_txt)
        if not isinstance(parsed, dict):
            return False, {}, "AI 응답이 올바른 JSON 객체 형식이 아닙니다."
        normalized = normalize_ai_result(parsed, units)
        normalized["file_names"] = file_names
        normalized["raw_excerpt"] = ("\n\n".join(text_blocks))[:2800]
        return True, normalized, f"AI 분석이 완료되었습니다. ({used_model})"
    except Exception as e:
        return False, {}, f"Gemini AI 분석 중 오류가 발생했습니다: {e}"


# ==============================================================================
# 4. 검토된 데이터 원클릭 일괄 연계 & 4개 시트 동시 동기화
# ==============================================================================
def _parse_repair_target(target_str: str) -> Tuple[str, str]:
    t = str(target_str or "").strip()
    if not t or "전체" in t:
        return "공통", "공용부"
    if "공용" in t or "공통" in t or "주차장" in t or "계단" in t or "옥상" in t or "현관" in t:
        dong = "A동" if "A" in t.upper() else ("B동" if "B" in t.upper() else "공통")
        return dong, "공용부"
    d, r = db.parse_room_label(t)
    if not r or r == "0":
        return d or "공통", "공용부"
    return d, r


def apply_kakao_linked_updates(
    unit_df: pd.DataFrame,
    repair_df: pd.DataFrame,
    general_notes: str,
    overall_summary: str,
    file_names: List[str],
    raw_excerpt: str,
    units: List[Dict[str, Any]],
    update_main_sheet: bool,
    sel_year: int,
    sel_month: int,
    active_script_url: str,
) -> Tuple[bool, str]:
    today_iso = datetime.date.today().isoformat()
    unit_lookup = {
        (str(u["dong"]).strip(), str(u["room"]).replace("호", "").strip()): u
        for u in units
    }

    saved_renewals: List[Dict[str, Any]] = []
    main_updated_cnt = 0
    saved_repairs: List[Dict[str, Any]] = []

    # 1) 호실별 연계 -> 재계약이력(유형: 카톡진행기록) + (옵션) 메인 39가구 최신화
    if unit_df is not None and not unit_df.empty:
        for row in unit_df.to_dict(orient="records"):
            if not bool(row.get("반영", True)):
                continue
            dong = _normalize_dong(row.get("동"))
            room = _normalize_room(row.get("호수"))
            if not room:
                continue

            matched = unit_lookup.get((dong, room))
            tname = str(row.get("임차인명") or "").strip() or (matched["tenant_name"] if matched else "")
            cat = _normalize_category(row.get("현재상태_구분") or row.get("구분") or "재계약협의")
            raw_prog = str(row.get("진행상태") or "").strip()
            mapped_prog = _map_progress_status(cat, raw_prog)

            contract_exp = str(row.get("계약서상_만기일") or "").strip()
            if not contract_exp or contract_exp == "-":
                contract_exp = (matched.get("expiry_date", "") if matched else "")
            desired_mv = str(
                row.get("퇴실_또는_이사희망일") or row.get("퇴실_또는_만기일") or ""
            ).strip()
            if desired_mv == "-":
                desired_mv = ""

            cond_memo = str(
                row.get("진행중_임대조건") or row.get("보증금_조건메모") or ""
            ).strip()
            tenant_wish = str(
                row.get("임차인_희망사항") or row.get("요약내용") or ""
            ).strip()
            landlord_wish = str(row.get("임대인_희망사항") or "").strip()
            broker_adj = str(
                row.get("중개업소_조정내용") or row.get("의뢰부동산") or ""
            ).strip()
            action_plan = str(
                row.get("실무판단_및_조치사항") or row.get("확인필요사항") or ""
            ).strip()

            # 약식문자내용에도 구조화 텍스트 함께 보관 (구버전 호환성 100% 유지)
            memo_lines = [f"[구분] {cat}" + (f" ({raw_prog})" if raw_prog and raw_prog != mapped_prog else "")]
            if contract_exp:
                memo_lines.append(f"[계약만기일] {contract_exp}")
            if desired_mv:
                memo_lines.append(f"[퇴실/만기일] {desired_mv}")
            elif contract_exp:
                memo_lines.append(f"[퇴실/만기일] {contract_exp}")
            if cond_memo:
                memo_lines.append(f"[보증금·조건] {cond_memo}")
            if tenant_wish:
                memo_lines.append(f"[임차인희망] {tenant_wish}")
            if landlord_wish:
                memo_lines.append(f"[임대인방침] {landlord_wish}")
            if broker_adj:
                memo_lines.append(f"[중개조정] {broker_adj}")
            if action_plan:
                memo_lines.append(f"[실무판단·조치사항] {action_plan}")

            prev_exp = contract_exp or (matched.get("expiry_date", "") if matched else "")
            new_start = matched.get("start_date", "") if matched else ""
            dt_for_new = desired_mv or contract_exp
            new_exp = dt_for_new if (cat == "재계약확정" and db.parse_date_safe(dt_for_new)) else prev_exp

            rec = db.upsert_renewal(
                {
                    "dong": dong,
                    "room": room,
                    "tenant_name": tname,
                    "contract_type": "카톡진행기록",
                    "prev_expiry_date": prev_exp,
                    "new_start_date": new_start,
                    "new_expiry_date": new_exp,
                    "deposit": matched["deposit"] if matched else 0,
                    "rent": matched["rent"] if matched else 0,
                    "maintenance_fee": matched["maintenance_fee"] if matched else 0,
                    "progress_status": mapped_prog,
                    "sms_content": "\n".join(memo_lines),
                    "attachment_names": "; ".join(file_names),
                    "attachment_data": "",
                    "report_status": matched["report_status"] if matched else "미완료",
                    "check_required": action_plan,
                    "contract_expiry_date": contract_exp,
                    "desired_moveout_date": desired_mv,
                    "tenant_wish": tenant_wish,
                    "landlord_wish": landlord_wish,
                    "broker_adjustment": broker_adj,
                    "action_plan": action_plan,
                }
            )
            saved_renewals.append(rec)

            # 메인 39가구 상태·비고 반영 (옵션 체크 시)
            if update_main_sheet and matched:
                upd_c = dict(matched)
                if cat == "공실":
                    upd_c["occupancy_status"] = "공실"
                    if not tname or "공실" in tname:
                        upd_c["tenant_name"] = "공실"
                if cat == "재계약확정" and db.parse_date_safe(dt_for_new):
                    upd_c["expiry_date"] = db.parse_date_safe(dt_for_new).isoformat()

                note_tag_parts = [f"[카톡 {today_iso[5:]} · {cat}]"]
                if desired_mv:
                    note_tag_parts.append(f"퇴실희망:{desired_mv}")
                elif contract_exp:
                    note_tag_parts.append(contract_exp)
                if broker_adj:
                    note_tag_parts.append(f"중개:{broker_adj[:40]}")
                if action_plan:
                    note_tag_parts.append(f"조치:{action_plan[:60]}")
                elif tenant_wish:
                    note_tag_parts.append(tenant_wish[:60])
                new_note_line = " ".join(note_tag_parts)
                old_note = str(matched.get("note") or "").strip()
                if new_note_line not in old_note:
                    upd_c["note"] = f"{new_note_line} | {old_note}" if old_note else new_note_line

                db.upsert_contract(upd_c, contract_id=int(matched["id"]))
                main_updated_cnt += 1

    # 2) 수리·유지보수 및 정산 내역 연계 -> SQLite repairs + 구글 시트 '수리내역'
    if repair_df is not None and not repair_df.empty:
        for row in repair_df.to_dict(orient="records"):
            if not bool(row.get("반영", True)):
                continue
            title = str(row.get("수리항목") or "").strip()
            if not title:
                continue
            target_str = str(row.get("대상") or "전체 공용부").strip()
            dong, room = _parse_repair_target(target_str)
            rdate = str(row.get("발생일") or "").strip() or today_iso
            desc = str(row.get("상세내용") or "").strip()
            cost = db.parse_int_safe(row.get("비용", 0))
            s_stat = str(row.get("정산상태") or "영수증대기").strip()
            note = str(row.get("비고") or "").strip()
            lid = f"RP-{datetime.datetime.now().strftime('%Y%m%d%H%M%S%f')[:17]}"
            rid = db.add_repair(
                dong=dong,
                room=room,
                repair_date=rdate,
                category="보수공사/수리",
                title=title,
                description=desc,
                cost=cost,
                also_add_schedule=False,
                settlement_status=s_stat,
                note=note,
                ledger_id=lid,
            )
            saved_repairs.append(
                {
                    "id": rid,
                    "ledger_id": lid,
                    "dong": dong,
                    "room": room,
                    "repair_date": rdate,
                    "title": title,
                    "description": desc,
                    "cost": cost,
                    "settlement_status": s_stat,
                    "note": note,
                    "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }
            )

    # 3) 카톡대화기록 원본 이력 보관
    log_summary = (overall_summary or "").strip() or f"호실 {len(saved_renewals)}건 · 수리 {len(saved_repairs)}건 연계"
    log_rec = db.upsert_kakao_log(
        {
            "file_names": "; ".join(file_names) if file_names else "직접 붙여넣기/수동입력",
            "summary_text": log_summary,
            "unit_count": len(saved_renewals),
            "repair_count": len(saved_repairs),
            "general_notes": str(general_notes or "").strip(),
            "raw_excerpt": str(raw_excerpt or "").strip(),
        }
    )

    # 4) 구글 시트 자동 동기화
    sync_notes: List[str] = []
    if active_script_url:
        if update_main_sheet and main_updated_cnt > 0:
            ok_all, msg_all = sync_mod.push_to_google_sheet(active_script_url, sel_year, sel_month)
            sync_notes.append("구글 시트 전체 동기화 완료" if ok_all else f"전체 시트 주의: {msg_all}")
        else:
            if saved_renewals:
                ok_rn, msg_rn = sync_mod.push_renewal_records_to_sheet(active_script_url, saved_renewals)
                sync_notes.append("재계약이력 반영" if ok_rn else f"재계약이력 주의: {msg_rn}")
            if saved_repairs:
                ok_rp, msg_rp = sync_mod.push_repair_ledger_to_sheet(active_script_url, saved_repairs)
                sync_notes.append("수리내역 반영" if ok_rp else f"수리내역 주의: {msg_rp}")
            ok_kl, msg_kl = sync_mod.push_kakao_log_to_sheet(active_script_url, log_rec)
            sync_notes.append("카톡대화기록 보관" if ok_kl else f"카톡기록 주의: {msg_kl}")

    msg = (
        f"카톡방 대화 일괄 연계 완료! "
        f"(호실 진행 {len(saved_renewals)}건 · 메인반영 {main_updated_cnt}건 · 수리/정산 {len(saved_repairs)}건)"
        + (f" — {' / '.join(sync_notes)}" if sync_notes else "")
    )
    return True, msg


# ==============================================================================
# 5. 카톡방 대화내용 자동 연계 (전용 전체화면 + 모달 공용 렌더러)
# ==============================================================================
def render_kakao_upload_page(
    units: List[Dict[str, Any]],
    sel_year: int,
    sel_month: int,
    active_script_url: str,
    clear_caches_fn: Optional[Callable[[], None]] = None,
    in_dialog: bool = False,
) -> None:
    if not in_dialog:
        st.markdown("### 카톡방 대화 업로드 (AI 자동 연계)")
    api_key = get_gemini_api_key()

    st.caption(
        "카톡 단톡방 캡처 이미지(PNG·JPG), 요약 문서(PDF·DOCX), 대화 내보내기(TXT) 또는 텍스트 붙여넣기를 "
        "Gemini AI가 자동 분석해 호실별 진행현황·수리내역·공통메모로 구조화합니다."
    )

    if not api_key:
        st.info(
            "GEMINI_API_KEY가 아직 Streamlit Secrets 또는 환경변수에 등록되지 않았습니다. "
            "아래에 임시 키를 입력해 AI 분석을 실행하거나, [수동 입력 표 열기]로 직접 입력·저장할 수 있습니다."
        )
        with st.expander("Gemini API 키 임시 입력 / 저장 (선택)", expanded=False):
            in_key = st.text_input(
                "GEMINI_API_KEY",
                type="password",
                placeholder="AIza...",
                key="kk_inline_api_key",
            )
            kc1, kc2 = st.columns(2)
            with kc1:
                if st.button("이번 세션에 적용", use_container_width=True, key="kk_apply_sess_key"):
                    if in_key.strip():
                        st.session_state["temp_gemini_api_key"] = in_key.strip()
                        st.rerun()
            with kc2:
                if st.button("앱 설정에 저장", use_container_width=True, key="kk_save_db_key"):
                    if in_key.strip():
                        db.set_setting("gemini_api_key", in_key.strip())
                        st.session_state["temp_gemini_api_key"] = in_key.strip()
                        st.rerun()

    # 1) 업로드 + 텍스트 붙여넣기 영역
    up_files = st.file_uploader(
        "카톡 캡처 · PDF · TXT · DOCX 다중 업로드",
        type=["png", "jpg", "jpeg", "webp", "pdf", "txt", "docx"],
        accept_multiple_files=True,
        key="kk_file_uploader",
    )
    pasted_txt = st.text_area(
        "대화 텍스트 직접 붙여넣기 (선택)",
        height=105,
        placeholder="단톡방 대화 내용이나 브리핑 요약 텍스트를 그대로 붙여넣으세요...",
        key="kk_pasted_text",
    )

    act_c1, act_c2 = st.columns([1.8, 1.0])
    with act_c1:
        if st.button(
            "AI 자동 분석 실행",
            type="primary",
            use_container_width=True,
            disabled=(not bool(api_key)),
            key="kk_run_ai_btn",
        ):
            with st.spinner("Gemini AI로 카톡 대화·첨부파일을 분석 중입니다..."):
                ok_ai, result, msg_ai = analyze_kakao_with_gemini(
                    api_key=api_key,
                    uploaded_files=up_files or [],
                    pasted_text=pasted_txt,
                    units=units,
                )
            if ok_ai:
                st.session_state["kk_draft"] = result
                st.session_state["kk_draft_ver"] = int(st.session_state.get("kk_draft_ver", 0)) + 1
                st.success(f"{msg_ai} ({result['overall_summary']})")
            else:
                st.error(msg_ai)
    with act_c2:
        if st.button("수동 입력 표 열기", use_container_width=True, key="kk_open_manual_btn"):
            st.session_state["kk_draft"] = {
                "unit_updates": [
                    {
                        "반영": True, "동": "A동", "호수": "", "임차인명": "", "현재상태_구분": "재계약협의",
                        "계약서상_만기일": "", "퇴실_또는_이사희망일": "-", "진행중_임대조건": "",
                        "임차인_희망사항": "", "임대인_희망사항": "", "중개업소_조정내용": "",
                        "실무판단_및_조치사항": "", "진행상태": "연장협의중",
                    }
                ],
                "repair_updates": [
                    {
                        "반영": True, "대상": "A동 공용부", "발생일": datetime.date.today().isoformat(),
                        "수리항목": "", "상세내용": "", "비용": 0, "정산상태": "영수증대기", "비고": "",
                    }
                ],
                "general_notes": "",
                "overall_summary": "수동 입력 카톡방 정리",
                "file_names": [getattr(f, "name", "") for f in (up_files or []) if f],
                "raw_excerpt": (pasted_txt or "")[:2800],
            }
            st.session_state["kk_draft_ver"] = int(st.session_state.get("kk_draft_ver", 0)) + 1

    # 2) 실무 판단 요약 미리보기 카드 + 편집 가능한 표 (st.data_editor)
    draft = st.session_state.get("kk_draft")
    if isinstance(draft, dict):
        dver = int(st.session_state.get("kk_draft_ver", 0))
        st.divider()
        st.markdown(f"**분석 요약:** {draft.get('overall_summary', '')}")
        st.caption("아래 호실별 실무 판단 카드를 먼저 확인하고, 수정이 필요한 항목만 표에서 클릭해 고친 뒤 저장하세요.")

        draft_units_raw = draft.get("unit_updates") or []
        if draft_units_raw:
            unit_lookup_prev = {
                (str(u["dong"]).strip(), str(u["room"]).replace("호", "").strip()): u
                for u in units
            }
            with st.expander(f"📋 호실별 실무 판단 미리보기 카드 ({len(draft_units_raw)}호)", expanded=True):
                for u_row in draft_units_raw:
                    d_p = _normalize_dong(u_row.get("동"))
                    r_p = _normalize_room(u_row.get("호수"))
                    if not r_p:
                        continue
                    m_u = unit_lookup_prev.get((d_p, r_p)) or {}
                    cat_p = _normalize_category(u_row.get("현재상태_구분") or u_row.get("구분"))
                    c_exp_p = str(u_row.get("계약서상_만기일") or m_u.get("expiry_date") or "-")
                    d_mv_p = str(u_row.get("퇴실_또는_이사희망일") or "-")
                    cond_p = str(u_row.get("진행중_임대조건") or "")
                    fake_rec = {
                        "contract_type": "카톡진행기록",
                        "sms_content": f"[보증금·조건] {cond_p}" if cond_p else "",
                    }
                    lc_p = build_lease_comparison(m_u, fake_rec)
                    st.markdown(
                        _build_practical_card_html(
                            room_label=f"{d_p} {r_p}호",
                            tenant_name=str(u_row.get("임차인명") or m_u.get("tenant_name") or ""),
                            cat_label=cat_p,
                            prog_status=str(u_row.get("진행상태") or ""),
                            is_done=(str(u_row.get("진행상태") or "") in COMPLETED_PROGRESS_SET),
                            contract_exp=c_exp_p,
                            desired_mv=d_mv_p,
                            upload_date="저장 전 미리보기",
                            lease_cmp=lc_p,
                            tenant_wish=str(u_row.get("임차인_희망사항") or ""),
                            landlord_wish=str(u_row.get("임대인_희망사항") or ""),
                            broker_adj=str(u_row.get("중개업소_조정내용") or ""),
                            action_plan=str(u_row.get("실무판단_및_조치사항") or ""),
                        ),
                        unsafe_allow_html=True,
                    )

        st.markdown("#### ① 호실별 실무 분류 · 편집 표 (클릭해 바로 수정 가능)")
        u_df_init = pd.DataFrame(draft_units_raw, columns=UNIT_EDITOR_COLUMNS)
        if u_df_init.empty:
            u_df_init = pd.DataFrame(columns=UNIT_EDITOR_COLUMNS)
            u_df_init["반영"] = u_df_init["반영"].astype(bool)

        edited_units = st.data_editor(
            u_df_init,
            num_rows="dynamic",
            use_container_width=True,
            hide_index=True,
            column_config={
                "반영": st.column_config.CheckboxColumn("반영", default=True, width="small"),
                "동": st.column_config.SelectboxColumn("동", options=["A동", "B동"], default="A동", width="small"),
                "호수": st.column_config.TextColumn("호수", width="small"),
                "임차인명": st.column_config.TextColumn("임차인명", width="small"),
                "현재상태_구분": st.column_config.SelectboxColumn("상태구분", options=UNIT_CATEGORY_OPTIONS, default="재계약협의"),
                "계약서상_만기일": st.column_config.TextColumn("계약만기일"),
                "퇴실_또는_이사희망일": st.column_config.TextColumn("퇴실·이사희망일"),
                "진행중_임대조건": st.column_config.TextColumn("진행중 임대조건", width="medium"),
                "임차인_희망사항": st.column_config.TextColumn("임차인 희망사항", width="medium"),
                "임대인_희망사항": st.column_config.TextColumn("임대인 희망·방침", width="medium"),
                "중개업소_조정내용": st.column_config.TextColumn("중개업소 조정내용", width="medium"),
                "실무판단_및_조치사항": st.column_config.TextColumn("실무판단 및 조치사항", width="large"),
                "진행상태": st.column_config.SelectboxColumn("진행상태", options=db.RENEWAL_STATUS_OPTIONS, default="연장협의중"),
            },
            key=f"kk_unit_editor_{dver}",
        )

        st.markdown("#### ② 수리 · 유지보수 및 정산 연계 목록")
        r_df_init = pd.DataFrame(draft.get("repair_updates") or [], columns=REPAIR_EDITOR_COLUMNS)
        if r_df_init.empty:
            r_df_init = pd.DataFrame(columns=REPAIR_EDITOR_COLUMNS)
            r_df_init["반영"] = r_df_init["반영"].astype(bool)
            r_df_init["비용"] = r_df_init["비용"].astype(int)

        edited_repairs = st.data_editor(
            r_df_init,
            num_rows="dynamic",
            use_container_width=True,
            hide_index=True,
            column_config={
                "반영": st.column_config.CheckboxColumn("반영", default=True, width="small"),
                "대상": st.column_config.TextColumn("대상 (호실/공용부)"),
                "발생일": st.column_config.TextColumn("발생일"),
                "수리항목": st.column_config.TextColumn("수리항목"),
                "상세내용": st.column_config.TextColumn("상세내용", width="large"),
                "비용": st.column_config.NumberColumn("비용 (원)", min_value=0, step=10000, format="%d"),
                "정산상태": st.column_config.SelectboxColumn("정산상태", options=SETTLEMENT_OPTIONS, default="영수증대기"),
                "비고": st.column_config.TextColumn("비고"),
            },
            key=f"kk_repair_editor_{dver}",
        )

        st.markdown("#### ③ 공통 중개 · 행정 메모")
        edited_notes = st.text_area(
            "공통 메모",
            value=str(draft.get("general_notes") or ""),
            height=80,
            label_visibility="collapsed",
            key=f"kk_notes_editor_{dver}",
        )

        sync_main_opt = st.checkbox(
            "공실/퇴실예정 등 상태 변경을 메인 39가구 시트에도 반영",
            value=True,
            key=f"kk_sync_main_opt_{dver}",
        )

        if st.button(
            "선택 항목 일괄 연계 및 구글 시트 저장",
            type="primary",
            use_container_width=True,
            key=f"kk_commit_btn_{dver}",
        ):
            with st.spinner("호실 이력 · 수리내역 · 카톡기록을 일괄 저장하고 구글 시트에 동기화 중..."):
                ok_c, msg_c = apply_kakao_linked_updates(
                    unit_df=edited_units,
                    repair_df=edited_repairs,
                    general_notes=edited_notes,
                    overall_summary=str(draft.get("overall_summary") or ""),
                    file_names=list(draft.get("file_names") or []),
                    raw_excerpt=str(draft.get("raw_excerpt") or ""),
                    units=units,
                    update_main_sheet=bool(sync_main_opt),
                    sel_year=sel_year,
                    sel_month=sel_month,
                    active_script_url=active_script_url,
                )
            st.session_state.pop("kk_draft", None)
            st.session_state["active_dialog"] = None
            st.cache_data.clear()
            if clear_caches_fn:
                clear_caches_fn()
            st.session_state["main_flash_msg"] = msg_c
            st.rerun()

    # 3) 과거 카톡방 업로드 기록 조회 (최신순)
    st.divider()
    past_logs = db.list_kakao_logs()
    st.markdown(f"#### 과거 카톡방 업로드 기록 ({len(past_logs)}건)")
    if not past_logs:
        st.caption("아직 저장된 카톡방 업로드 기록이 없습니다. 위에서 대화 내용을 분석·저장하면 여기에 최신순으로 보관됩니다.")
    else:
        log_box = st.container(height=210) if in_dialog else st.container()
        with log_box:
            for lg in past_logs[:30]:
                up_t = str(lg.get("uploaded_at") or "")
                fnames = str(lg.get("file_names") or "-")
                summ = str(lg.get("summary_text") or "")
                u_cnt = db.parse_int_safe(lg.get("unit_count", 0))
                r_cnt = db.parse_int_safe(lg.get("repair_count", 0))
                g_note = str(lg.get("general_notes") or "").strip()
                g_html = (
                    f'<div style="margin-top:4px; color:#475569; font-size:0.76rem;">'
                    f'{html_lib.escape(g_note).replace(chr(10), "<br/>")}</div>'
                    if g_note
                    else ""
                )
                st.markdown(
                    f'<div style="background:#FFFFFF; border:1px solid #E2E8F0; border-left:3px solid #0F2942; '
                    f'border-radius:8px; padding:9px 12px; margin-bottom:6px; font-size:0.82rem; color:#0F172A; '
                    f'box-shadow:0 1px 2px rgba(0,0,0,0.04);">'
                    f'<div style="display:flex; justify-content:space-between; flex-wrap:wrap; gap:6px; margin-bottom:3px;">'
                    f'<b>{html_lib.escape(up_t)}</b>'
                    f'<span style="color:#1D4ED8; font-weight:700;">호실 {u_cnt}건 · 수리 {r_cnt}건 연계</span>'
                    f'</div>'
                    f'<div style="color:#334155; font-weight:600;">{html_lib.escape(summ)}</div>'
                    f'<div style="color:#64748B; font-size:0.74rem; margin-top:2px;">파일: {html_lib.escape(fnames)}</div>'
                    f'{g_html}'
                    f'</div>',
                    unsafe_allow_html=True,
                )


@st.dialog("카톡방 대화내용 자동 연계", width="large")
def show_kakao_sync_dialog(
    units: List[Dict[str, Any]],
    sel_year: int,
    sel_month: int,
    active_script_url: str,
    clear_caches_fn: Optional[Callable[[], None]] = None,
) -> None:
    render_kakao_upload_page(
        units=units,
        sel_year=sel_year,
        sel_month=sel_month,
        active_script_url=active_script_url,
        clear_caches_fn=clear_caches_fn,
        in_dialog=True,
    )


# ==============================================================================
# 6. 카톡방 진행 · 완료 현황 전용 모달 (호별 상세 진행내용 · 최근일 순)
# ==============================================================================
COMPLETED_PROGRESS_SET = {"문자합의완료", "계약서작성완료", "임대차신고완료", "완료"}


def extract_practical_fields(rec: Dict[str, Any], matched_unit: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """신규 실무 컬럼과 구버전 sms_content 태그를 모두 통합해 4칸 실무 구조 데이터를 반환합니다."""
    matched = matched_unit or {}
    sms = str(rec.get("sms_content") or "")

    def _tag(pat: str) -> str:
        m = re.search(pat, sms)
        return m.group(1).strip() if m else ""

    c_exp = (
        str(rec.get("contract_expiry_date") or "").strip()
        or _tag(r"\[계약만기일\]\s*([^\n]+)")
        or str(rec.get("prev_expiry_date") or "").strip()
        or str(matched.get("expiry_date") or "").strip()
        or "-"
    )
    d_mv = (
        str(rec.get("desired_moveout_date") or "").strip()
        or _tag(r"\[(?:퇴실희망일|퇴실/만기일|만기/퇴실일)\]\s*([^\n]+)")
        or "-"
    )
    if d_mv == c_exp:
        # 계약만기일과 동일한 날짜만 적힌 재계약 협의 등은 별도 퇴실희망일로 구분하지 않음(단 퇴실/조기퇴실이면 표시)
        cat_tmp = _tag(r"\[구분\]\s*([^\n]+)")
        if "퇴실" not in cat_tmp and "공실" not in cat_tmp:
            d_mv = "-"

    t_wish = (
        str(rec.get("tenant_wish") or "").strip()
        or _tag(r"\[임차인희망\]\s*([^\n]+)")
        or _tag(r"\[요약\]\s*([^\n]+)")
    )
    if not t_wish and str(rec.get("contract_type") or "") != "카톡진행기록":
        period_s = f"{rec.get('new_start_date') or '-'} ~ {rec.get('new_expiry_date') or '-'}"
        t_wish = f"{rec.get('contract_type') or '연장'} ({period_s})"

    l_wish = (
        str(rec.get("landlord_wish") or "").strip()
        or _tag(r"\[임대인방침\]\s*([^\n]+)")
    )
    b_adj = (
        str(rec.get("broker_adjustment") or "").strip()
        or _tag(r"\[중개조정\]\s*([^\n]+)")
        or _tag(r"\[의뢰부동산\]\s*([^\n]+)")
    )
    a_plan = (
        str(rec.get("action_plan") or "").strip()
        or _tag(r"\[실무판단[·/\s]*조치사항\]\s*([^\n]+)")
        or str(rec.get("check_required") or "").strip()
        or _tag(r"\[확인필요\]\s*([^\n]+)")
    )

    is_early = False
    c_dt = db.parse_date_safe(c_exp)
    mv_dt = db.parse_date_safe(d_mv)
    if c_dt and mv_dt and mv_dt < c_dt:
        is_early = True

    return {
        "contract_expiry": c_exp or "-",
        "desired_moveout": d_mv or "-",
        "is_early_moveout": is_early,
        "tenant_wish": t_wish or "-",
        "landlord_wish": l_wish or "-",
        "broker_adjustment": b_adj or "-",
        "action_plan": a_plan or "-",
    }


def _build_practical_card_html(
    room_label: str,
    tenant_name: str,
    cat_label: str,
    prog_status: str,
    is_done: bool,
    contract_exp: str,
    desired_mv: str,
    upload_date: str,
    lease_cmp: Dict[str, Any],
    tenant_wish: str,
    landlord_wish: str,
    broker_adj: str,
    action_plan: str,
    extra_history_html: str = "",
) -> str:
    """앱 화면(업로드 미리보기 & 카톡 진행·완료 현황) 공용 4칸 실무 판단 카드 HTML을 생성합니다."""
    has_action = bool(action_plan and action_plan.strip() not in ("", "-", "없음"))
    accent = "#047857" if is_done else ("#DC2626" if has_action else "#2563EB")

    cat_bg, cat_fg, cat_bd = "#EFF6FF", "#1D4ED8", "#93C5FD"
    if "공실" in cat_label or "조기" in cat_label:
        cat_bg, cat_fg, cat_bd = "#FEF2F2", "#B91C1C", "#FCA5A5"
    elif "퇴실" in cat_label or "중개" in cat_label:
        cat_bg, cat_fg, cat_bd = "#FFFBEB", "#92400E", "#FCD34D"
    elif "확정" in cat_label or is_done:
        cat_bg, cat_fg, cat_bd = "#ECFDF5", "#047857", "#6EE7B7"

    phase_badge = (
        '<span style="background:#ECFDF5;color:#047857;border:1px solid #6EE7B7;'
        'padding:2px 8px;border-radius:999px;font-size:0.72rem;font-weight:800;">완료</span>'
        if is_done
        else '<span style="background:#EFF6FF;color:#1D4ED8;border:1px solid #93C5FD;'
        'padding:2px 8px;border-radius:999px;font-size:0.72rem;font-weight:800;">진행중</span>'
    )
    cat_badge = (
        f'<span style="background:{cat_bg};color:{cat_fg};border:1px solid {cat_bd};'
        f'padding:2px 8px;border-radius:999px;font-size:0.72rem;font-weight:800;">{html_lib.escape(cat_label)}</span>'
    )

    dt_parts = [f"계약만기 <b>{html_lib.escape(contract_exp or '-')}</b>"]
    if desired_mv and desired_mv != "-":
        dt_parts.append(f"퇴실·이사희망 <b style='color:#B91C1C;'>{html_lib.escape(desired_mv)}</b>")
    date_strip = " &nbsp;|&nbsp; ".join(dt_parts)

    diff_tone = lease_cmp.get("diff_tone", "missing")
    if diff_tone == "changed":
        d_bg, d_fg, d_bd = "#EFF6FF", "#1D4ED8", "#93C5FD"
    elif diff_tone == "freeze":
        d_bg, d_fg, d_bd = "#ECFDF5", "#047857", "#6EE7B7"
    else:
        d_bg, d_fg, d_bd = "#F1F5F9", "#475569", "#CBD5E1"

    cmp_bar = (
        '<div style="display:grid;grid-template-columns:minmax(0,1fr) auto minmax(0,1fr);'
        'align-items:center;gap:8px;background:#F8FAFC;border:1px solid #E2E8F0;'
        'border-radius:8px;padding:7px 11px;margin-bottom:8px;">'
        '<div>'
        '<div style="font-size:0.7rem;font-weight:700;color:#475569;">현 임차인 조건</div>'
        f'<div style="font-size:0.83rem;font-weight:800;color:#0F172A;margin-top:1px;">{html_lib.escape(lease_cmp.get("current_full", "-"))}</div>'
        '</div>'
        '<div style="text-align:center;">'
        '<div style="font-size:0.88rem;font-weight:800;color:#64748B;line-height:1;">→</div>'
        f'<span style="display:inline-block;margin-top:2px;background:{d_bg};color:{d_fg};'
        f'border:1px solid {d_bd};border-radius:999px;padding:1px 8px;font-size:0.7rem;font-weight:800;white-space:nowrap;">'
        f'{html_lib.escape(lease_cmp.get("diff_badge", "미기재"))}</span>'
        '</div>'
        '<div style="text-align:right;">'
        '<div style="font-size:0.7rem;font-weight:700;color:#1D4ED8;">진행 중 조건</div>'
        f'<div style="font-size:0.83rem;font-weight:800;color:#1E3A8A;margin-top:1px;">{html_lib.escape(lease_cmp.get("ongoing_full", "진행조건 미기재"))}</div>'
        '</div>'
        '</div>'
    )

    action_bg = "#FEF2F2" if has_action else "#F8FAFC"
    action_bd = "#FCA5A5" if has_action else "#E2E8F0"
    action_k = "#B91C1C" if has_action else "#334155"

    grid_4 = (
        '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:7px;">'
        '<div style="background:#FFFFFF;border:1px solid #E2E8F0;border-radius:7px;padding:7px 10px;">'
        '<div style="font-size:0.72rem;font-weight:800;color:#1E3A8A;margin-bottom:2px;">임차인 희망사항</div>'
        f'<div style="font-size:0.82rem;color:#0F172A;line-height:1.45;font-weight:500;">{html_lib.escape(tenant_wish or "-")}</div>'
        '</div>'
        '<div style="background:#FFFFFF;border:1px solid #E2E8F0;border-radius:7px;padding:7px 10px;">'
        '<div style="font-size:0.72rem;font-weight:800;color:#0F766E;margin-bottom:2px;">임대인 희망·방침</div>'
        f'<div style="font-size:0.82rem;color:#0F172A;line-height:1.45;font-weight:500;">{html_lib.escape(landlord_wish or "-")}</div>'
        '</div>'
        '<div style="background:#FFFFFF;border:1px solid #E2E8F0;border-radius:7px;padding:7px 10px;">'
        '<div style="font-size:0.72rem;font-weight:800;color:#6D28D9;margin-bottom:2px;">중개업소 조정·의뢰내용</div>'
        f'<div style="font-size:0.82rem;color:#0F172A;line-height:1.45;font-weight:500;">{html_lib.escape(broker_adj or "-")}</div>'
        '</div>'
        f'<div style="background:{action_bg};border:1px solid {action_bd};border-radius:7px;padding:7px 10px;">'
        f'<div style="font-size:0.72rem;font-weight:800;color:{action_k};margin-bottom:2px;">실무 판단 및 즉시 조치사항</div>'
        f'<div style="font-size:0.82rem;color:#0F172A;line-height:1.45;font-weight:700;">{html_lib.escape(action_plan or "-")}</div>'
        '</div>'
        '</div>'
    )

    return (
        f'<div style="background:#FFFFFF;border:1px solid #E2E8F0;border-left:3.5px solid {accent};'
        f'border-radius:10px;padding:12px 14px;margin-bottom:7px;box-shadow:0 1px 3px rgba(0,0,0,0.05);">'
        f'<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;'
        f'padding-bottom:7px;margin-bottom:8px;border-bottom:1px solid #F1F5F9;">'
        f'<div><b style="font-size:0.97rem;color:#0F172A;">{html_lib.escape(room_label)}</b> '
        f'<span style="font-weight:700;color:#334155;font-size:0.9rem;">{html_lib.escape(tenant_name)}</span> '
        f'<span style="margin-left:4px;">{cat_badge}</span>'
        f'<div style="font-size:0.77rem;color:#334155;margin-top:3px;">{date_strip}</div></div>'
        f'<div style="display:flex;align-items:center;gap:5px;flex-wrap:wrap;">'
        f'{phase_badge}'
        f'<span style="font-size:0.74rem;font-weight:700;color:#334155;">{html_lib.escape(prog_status)}</span>'
        f'<span style="font-size:0.73rem;color:#475569;">· {html_lib.escape(upload_date)}</span>'
        f'</div></div>'
        f'{cmp_bar}'
        f'{grid_4}'
        f'{extra_history_html}'
        f'</div>'
    )


def _fmt_man_short(won: int) -> str:
    """원 단위 금액을 간결한 만원/억 표기로 변환합니다 (예: 80000000 -> '8,000만', 110000000 -> '1억 1,000만')."""
    v = db.parse_int_safe(won)
    if v <= 0:
        return "0"
    man = v / 10000.0
    if man >= 10000:
        eok = int(man // 10000)
        rem = int(round(man - eok * 10000))
        return f"{eok}억 {rem:,}만" if rem > 0 else f"{eok}억"
    if abs(man - round(man)) < 1e-6:
        return f"{int(round(man)):,}만"
    return f"{man:,.1f}만"


def _fmt_man_num(won: int) -> str:
    """슬래시 표기용 숫자만 반환합니다 (예: 30000000 -> '3,000', 350000 -> '35')."""
    v = db.parse_int_safe(won)
    if v <= 0:
        return "0"
    man = v / 10000.0
    if abs(man - round(man)) < 1e-6:
        return f"{int(round(man)):,}"
    return f"{man:,.1f}"


def _fmt_lease_display(
    dep: Optional[int],
    rent: Optional[int],
    mfee: Optional[int],
    compact: bool = False,
) -> str:
    """보증금·월세·관리비를 가독성 높게 포맷합니다."""
    if dep is None and rent is None and mfee is None:
        return "진행조건 미기재"
    d = db.parse_int_safe(dep or 0)
    r = db.parse_int_safe(rent or 0)
    m = db.parse_int_safe(mfee or 0) if mfee is not None else None

    if r == 0 and d > 0:
        base = f"전세 {_fmt_man_short(d)}"
        if m and m > 0:
            return f"{base} (관{_fmt_man_num(m)})" if compact else f"{base} / 관 {_fmt_man_short(m)}"
        return base

    if compact:
        parts = [_fmt_man_num(d), _fmt_man_num(r)]
        if m is not None and m > 0:
            parts.append(f"관{_fmt_man_num(m)}")
        return " / ".join(parts)

    parts_full = [f"보 {_fmt_man_short(d)}", f"월 {_fmt_man_short(r)}"]
    if m is not None and m > 0:
        parts_full.append(f"관 {_fmt_man_short(m)}")
    return " / ".join(parts_full)


def _parse_korean_won(expr: str) -> Optional[int]:
    """'1억 1,000만', '5천만', '7,850만', '5000' 같은 한국어 금액 표현을 원 단위로 변환합니다."""
    s = str(expr or "").replace(",", "").replace(" ", "").replace("원", "").strip()
    if not s:
        return None
    total = 0.0
    matched_any = False

    m_eok = re.search(r"(\d+(?:\.\d+)?)억", s)
    if m_eok:
        total += float(m_eok.group(1)) * 100_000_000
        s = s[m_eok.end():]
        matched_any = True

    m_cheon = re.search(r"(\d+(?:\.\d+)?)천만?", s)
    if m_cheon:
        total += float(m_cheon.group(1)) * 10_000_000
        s = s[m_cheon.end():]
        matched_any = True

    m_man = re.search(r"(\d+(?:\.\d+)?)만", s)
    if m_man:
        total += float(m_man.group(1)) * 10_000
        matched_any = True
    elif not matched_any:
        m_num = re.match(r"^(\d+(?:\.\d+)?)$", s)
        if m_num:
            val = float(m_num.group(1))
            total = val if val >= 100_000 else val * 10_000
            matched_any = True

    return int(round(total)) if matched_any and total > 0 else None


def _extract_ongoing_lease_terms(latest_rec: Dict[str, Any]) -> Dict[str, Any]:
    """최신 카톡 진행기록 또는 재계약 레코드에서 진행 중인 보증금/월세/관리비 조건을 추출합니다."""
    ctype = str(latest_rec.get("contract_type") or "").strip()
    sms_raw = str(latest_rec.get("sms_content") or "")

    # 1) 정식재계약 / 약식문자연장 레코드는 구조화된 숫자 컬럼 우선 사용
    if ctype != "카톡진행기록":
        dep = db.parse_int_safe(latest_rec.get("deposit", 0))
        rent = db.parse_int_safe(latest_rec.get("rent", 0))
        mfee = db.parse_int_safe(latest_rec.get("maintenance_fee", 0))
        if dep > 0 or rent > 0 or mfee > 0:
            return {
                "has_terms": True,
                "dep": dep,
                "rent": rent,
                "mfee": mfee,
                "raw_memo": "",
                "is_banjeonse_hint": False,
            }

    # 2) 카톡진행기록은 [보증금·조건] 태그 우선 파싱 (없으면 전체 요약 텍스트 보조 검색)
    m_cond = re.search(r"\[(?:보증금[·/\s]*조건|조건)\]\s*([^\n]+)", sms_raw)
    cond_txt = m_cond.group(1).strip() if m_cond else ""
    if not cond_txt:
        return {"has_terms": False, "dep": None, "rent": None, "mfee": None, "raw_memo": "", "is_banjeonse_hint": False}

    # 괄호 안 부연/과거 메모 제거 후 핵심 수치 파싱 (예: '(4월 대출 연장 시 8,000만 원 기재)' 오인식 방지)
    core_txt = re.sub(r"\([^)]*\)", " ", cond_txt).strip()
    if any(k in core_txt for k in ("미기재", "미정", "미확인")) and not re.search(r"\d", core_txt):
        return {"has_terms": False, "dep": None, "rent": None, "mfee": None, "raw_memo": cond_txt, "is_banjeonse_hint": False}

    is_banjeonse_hint = "반전세" in cond_txt
    dep: Optional[int] = None
    rent: Optional[int] = None
    mfee: Optional[int] = None

    # 패턴 A: '5000/30/10' 또는 '5,000 / 30 / 10' 숫자 슬래시 축약형
    m_slash3 = re.search(r"(?<!\d)(\d[\d,]{1,5})\s*/\s*(\d[\d,]{0,3})\s*/\s*(\d[\d,]{0,2})(?!\d)", core_txt)
    if m_slash3:
        dep = _parse_korean_won(m_slash3.group(1))
        rent = _parse_korean_won(m_slash3.group(2))
        mfee = _parse_korean_won(m_slash3.group(3))
    else:
        # 패턴 B: 항목 라벨형 ('보증금 5,000만 / 월 30만 / 관리비 10만', '전세 7,500만 원', '7,850만 원')
        m_dep = re.search(
            r"(?:보증금|전세|보)\s*([0-9,]+\s*억(?:\s*[0-9,]+\s*천?\s*만?)?|[0-9,]+(?:\.[0-9]+)?\s*천\s*만?|[0-9,]+(?:\.[0-9]+)?\s*만?)",
            core_txt,
        )
        if m_dep:
            dep = _parse_korean_won(m_dep.group(1))
        else:
            m_lead = re.match(
                r"^\s*([0-9,]+\s*억(?:\s*[0-9,]+\s*천?\s*만?)?|[0-9,]+(?:\.[0-9]+)?\s*천\s*만?|[0-9,]+(?:\.[0-9]+)?\s*만)",
                core_txt,
            )
            if m_lead:
                dep = _parse_korean_won(m_lead.group(1))

        m_rent = re.search(r"(?:월세|월)\s*([0-9,]+(?:\.[0-9]+)?)\s*만?", core_txt)
        if m_rent:
            rent = _parse_korean_won(m_rent.group(1))
        elif "전세" in core_txt and "반전세" not in core_txt:
            rent = 0

        m_mfee = re.search(r"(?:관리비|관)\s*([0-9,]+(?:\.[0-9]+)?)\s*만?", core_txt)
        if m_mfee:
            mfee = _parse_korean_won(m_mfee.group(1))

        # 패턴 C: '5000/30' 2단 축약형 (보증금/월세)
        if dep is None and rent is None:
            m_slash2 = re.search(r"(?<!\d)(\d[\d,]{1,5})\s*/\s*(\d[\d,]{0,3})(?!\d)", core_txt)
            if m_slash2:
                dep = _parse_korean_won(m_slash2.group(1))
                rent = _parse_korean_won(m_slash2.group(2))

    has_terms = (dep is not None) or (rent is not None) or (mfee is not None)
    return {
        "has_terms": has_terms,
        "dep": dep,
        "rent": rent,
        "mfee": mfee,
        "raw_memo": cond_txt,
        "is_banjeonse_hint": is_banjeonse_hint,
    }


def build_lease_comparison(unit: Dict[str, Any], latest_rec: Dict[str, Any]) -> Dict[str, Any]:
    """현 임차인 계약 조건(메인 39가구)과 진행 중 조건(카톡/재계약)을 매칭해 비교·증감 결과를 반환합니다."""
    cur_dep = db.parse_int_safe(unit.get("deposit", 0))
    cur_rent = db.parse_int_safe(unit.get("rent", 0))
    cur_mfee = db.parse_int_safe(unit.get("maintenance_fee", 0))

    cur_full = _fmt_lease_display(cur_dep, cur_rent, cur_mfee, compact=False) if (cur_dep or cur_rent or cur_mfee) else "현 계약 미등록"
    cur_short = _fmt_lease_display(cur_dep, cur_rent, cur_mfee, compact=True) if (cur_dep or cur_rent or cur_mfee) else "-"

    parsed = _extract_ongoing_lease_terms(latest_rec)
    if not parsed["has_terms"]:
        return {
            "current_full": cur_full,
            "current_short": cur_short,
            "ongoing_full": "진행조건 미기재",
            "ongoing_short": "진행조건 미기재",
            "diff_badge": "미기재",
            "diff_full": "진행조건 미기재",
            "diff_tone": "missing",  # missing | freeze | changed
            "raw_memo": parsed.get("raw_memo", ""),
        }

    new_dep = parsed["dep"] if parsed["dep"] is not None else cur_dep
    new_rent = parsed["rent"] if parsed["rent"] is not None else (0 if cur_rent == 0 else cur_rent)
    new_mfee_explicit = parsed["mfee"]
    new_mfee_disp = new_mfee_explicit if new_mfee_explicit is not None else (cur_mfee if new_rent == cur_rent and new_dep == cur_dep else None)

    ong_full = _fmt_lease_display(new_dep, new_rent, new_mfee_disp, compact=False)
    ong_short = _fmt_lease_display(new_dep, new_rent, new_mfee_disp, compact=True)
    if parsed.get("is_banjeonse_hint") and "반전세" not in ong_full:
        ong_full += " (반전세)"

    dep_diff = new_dep - cur_dep
    rent_diff = new_rent - cur_rent
    mfee_diff = (new_mfee_explicit - cur_mfee) if new_mfee_explicit is not None else 0

    conv_label = ""
    if cur_rent == 0 and new_rent > 0:
        conv_label = "반전세 전환" if (parsed.get("is_banjeonse_hint") or new_dep >= 30_000_000) else "월세 전환"
    elif cur_rent > 0 and new_rent == 0 and new_dep > cur_dep:
        conv_label = "전세 전환"

    full_parts: List[str] = []
    short_parts: List[str] = []
    if dep_diff != 0:
        sign = "+" if dep_diff > 0 else "-"
        arrow = "▲" if dep_diff > 0 else "▼"
        full_parts.append(f"보증금 {sign}{_fmt_man_short(abs(dep_diff))}")
        short_parts.append(f"{arrow}{_fmt_man_short(abs(dep_diff))}")
    if conv_label:
        full_parts.append(conv_label)
        short_parts.append(conv_label.replace(" 전환", ""))
    elif rent_diff != 0:
        sign = "+" if rent_diff > 0 else "-"
        arrow = "▲" if rent_diff > 0 else "▼"
        full_parts.append(f"월세 {sign}{_fmt_man_short(abs(rent_diff))}")
        short_parts.append(f"월{arrow}{_fmt_man_short(abs(rent_diff))}")
    if mfee_diff != 0 and not conv_label:
        sign = "+" if mfee_diff > 0 else "-"
        full_parts.append(f"관리비 {sign}{_fmt_man_short(abs(mfee_diff))}")
        if not short_parts:
            arrow = "▲" if mfee_diff > 0 else "▼"
            short_parts.append(f"관{arrow}{_fmt_man_short(abs(mfee_diff))}")

    if not full_parts:
        diff_badge = "동결"
        diff_full = "동결 (현 조건 유지)"
        diff_tone = "freeze"
    else:
        diff_badge = "·".join(short_parts[:2])
        diff_full = " · ".join(full_parts)
        diff_tone = "changed"

    return {
        "current_full": cur_full,
        "current_short": cur_short,
        "ongoing_full": ong_full,
        "ongoing_short": ong_short,
        "diff_badge": diff_badge,
        "diff_full": diff_full,
        "diff_tone": diff_tone,
        "raw_memo": parsed.get("raw_memo", ""),
    }


def _extract_target_date_and_sort_key(latest_rec: Dict[str, Any], matched_unit: Dict[str, Any]) -> Tuple[str, str]:
    """만기·퇴실일 표시 문자열과 오름차순 정렬키('YYYY-MM-DD')를 반환합니다."""
    sms_raw = str(latest_rec.get("sms_content") or "")
    m_dt = re.search(r"\[(?:퇴실/만기일|만기/퇴실일|만기일|퇴실일)\]\s*([^\n]+)", sms_raw)
    raw = (
        (m_dt.group(1).strip() if m_dt else "")
        or str(latest_rec.get("new_expiry_date") or "").strip()
        or str(latest_rec.get("prev_expiry_date") or "").strip()
        or str(matched_unit.get("expiry_date") or "").strip()
    )
    if not raw or raw in ("-", "미기재", "미정"):
        return "-", "9999-99-99"
    # '2027-02-00' 처럼 일자가 00인 경우 표시 및 정렬 보정
    m_ym0 = re.match(r"^(\d{4})-(\d{2})-00$", raw)
    if m_ym0:
        return f"{m_ym0.group(1)}-{m_ym0.group(2)} (일 미정)", f"{m_ym0.group(1)}-{m_ym0.group(2)}-15"
    dt = db.parse_date_safe(raw)
    if dt:
        iso = dt.isoformat()
        return iso, iso
    return raw[:14], "9999-99-98"


def get_kakao_progress_room_groups(units: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """카톡방·재계약 진행중 또는 완료 이력이 있는 호실만 추출해 만기·퇴실일 빠른 순(및 최신일 보조)으로 반환합니다."""
    all_rows = db.list_renewals()
    if not all_rows:
        return []

    unit_lookup = {
        (str(u["dong"]).strip(), str(u["room"]).replace("호", "").strip()): u
        for u in units
    }

    # 전체 레코드를 최신일시 순으로 정렬
    all_rows.sort(
        key=lambda r: (
            str(r.get("created_at") or ""),
            str(r.get("new_start_date") or ""),
            int(r.get("id") or 0),
        ),
        reverse=True,
    )

    grouped: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for r in all_rows:
        dong = str(r.get("dong") or "").strip()
        room = str(r.get("room") or "").replace("호", "").strip()
        if not dong or not room:
            continue
        grouped.setdefault((dong, room), []).append(r)

    result: List[Dict[str, Any]] = []
    for (dong, room), recs in grouped.items():
        latest = recs[0]
        matched = unit_lookup.get((dong, room)) or {}
        prog = str(latest.get("progress_status") or "만기임박(협의전)").strip()
        is_done = prog in COMPLETED_PROGRESS_SET
        chk_txt = db.extract_needs_check(latest)
        latest_dt = str(latest.get("created_at") or "")[:10] or "-"
        tname = str(latest.get("tenant_name") or matched.get("tenant_name") or "").strip()

        # [구분] 태그 파싱 (카톡진행기록용)
        sms_raw = str(latest.get("sms_content") or "")
        m_cat = re.search(r"\[구분\]\s*([^\n]+)", sms_raw)
        cat_label = m_cat.group(1).strip() if m_cat else str(latest.get("contract_type") or "진행기록")

        target_date_disp, target_date_sort = _extract_target_date_and_sort_key(latest, matched)
        lease_cmp = build_lease_comparison(matched, latest)
        practical = extract_practical_fields(latest, matched)

        result.append(
            {
                "dong": dong,
                "room": room,
                "room_label": f"{dong} {room}호",
                "tenant_name": tname,
                "latest_date": latest_dt,
                "target_date": target_date_disp,
                "target_date_sort": target_date_sort,
                "latest_sort_key": (str(latest.get("created_at") or ""), int(latest.get("id") or 0)),
                "progress_status": prog,
                "is_done": is_done,
                "category_label": cat_label,
                "needs_check_text": chk_txt,
                "lease_cmp": lease_cmp,
                "practical": practical,
                "records": recs,
                "unit": matched,
            }
        )

    # 만기·퇴실일 빠른 순(오름차순) 정렬 (동일 시 최신 업로드일 우선)
    result.sort(key=lambda x: (x["target_date_sort"], x["dong"], x["room"]))
    return result


def _format_detail_lines_html(rec: Dict[str, Any]) -> str:
    sms = str(rec.get("sms_content") or "").strip()
    lines_html: List[str] = []
    if sms:
        for raw_line in sms.splitlines():
            ln = raw_line.strip()
            if not ln:
                continue
            m = re.match(r"^\[([^\]]+)\]\s*(.+)$", ln)
            if m:
                k, v = m.group(1).strip(), m.group(2).strip()
                k_color = "#B91C1C" if "확인필요" in k else "#334155"
                lines_html.append(
                    f'<div style="font-size:0.8rem; line-height:1.45; margin-top:2px;">'
                    f'<span style="font-weight:800; color:{k_color};">[{html_lib.escape(k)}]</span> '
                    f'<span style="color:#0F172A;">{html_lib.escape(v)}</span></div>'
                )
            else:
                lines_html.append(
                    f'<div style="font-size:0.8rem; color:#0F172A; line-height:1.45; margin-top:2px;">'
                    f'{html_lib.escape(ln)}</div>'
                )
    else:
        period_s = f"{rec.get('new_start_date') or '-'} ~ {rec.get('new_expiry_date') or '-'}"
        fin_s = (
            f"보증금 {db.format_manwon(rec.get('deposit', 0))} / "
            f"월세 {db.format_manwon(rec.get('rent', 0))} / "
            f"관리비 {db.format_manwon(rec.get('maintenance_fee', 0))}"
        )
        lines_html.append(
            f'<div style="font-size:0.8rem; color:#0F172A; line-height:1.45;">'
            f'<b>계약기간:</b> {html_lib.escape(period_s)} · <b>조건:</b> {html_lib.escape(fin_s)}</div>'
        )
    return "".join(lines_html)


def render_kakao_progress_page(
    units: List[Dict[str, Any]],
    active_script_url: str,
    clear_caches_fn: Optional[Callable[[], None]] = None,
    in_dialog: bool = False,
) -> None:
    if not in_dialog:
        st.markdown("### 카톡방 진행 · 완료 현황 (호별 최신순)")
    groups = get_kakao_progress_room_groups(units)
    ongoing_cnt = sum(1 for g in groups if not g["is_done"])
    done_cnt = sum(1 for g in groups if g["is_done"])
    chk_cnt = sum(1 for g in groups if g["needs_check_text"])

    st.markdown(
        f'<div style="display:grid; grid-template-columns:repeat(3, minmax(0,1fr)); gap:8px; margin-bottom:10px;">'
        f'<div style="background:#FFFFFF; border:1px solid #E2E8F0; border-top:3px solid #0F2942; border-radius:8px; padding:10px 12px; text-align:center;">'
        f'<div style="font-size:0.74rem; color:#64748B; font-weight:700;">전체 호실</div>'
        f'<div style="font-size:1.18rem; color:#0F172A; font-weight:800;">{len(groups)}호</div></div>'
        f'<div style="background:#FFFFFF; border:1px solid #E2E8F0; border-top:3px solid #2563EB; border-radius:8px; padding:10px 12px; text-align:center;">'
        f'<div style="font-size:0.74rem; color:#1E40AF; font-weight:700;">진행중</div>'
        f'<div style="font-size:1.18rem; color:#1D4ED8; font-weight:800;">{ongoing_cnt}호</div></div>'
        f'<div style="background:#FFFFFF; border:1px solid #E2E8F0; border-top:3px solid #047857; border-radius:8px; padding:10px 12px; text-align:center;">'
        f'<div style="font-size:0.74rem; color:#065F46; font-weight:700;">완료</div>'
        f'<div style="font-size:1.18rem; color:#047857; font-weight:800;">{done_cnt}호</div></div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    if not groups:
        st.info("아직 카톡방이나 재계약 관리에 등록된 진행·완료 내역이 없습니다.")
        if st.button("카톡방 대화 업로드 (AI 연계) 열기", type="primary", use_container_width=True, key="kp_empty_open"):
            st.session_state["current_page"] = "kakao_upload"
            st.session_state["active_dialog"] = None
            st.rerun()
        return

    flt_opts = [
        f"전체 ({len(groups)}호)",
        f"진행중 ({ongoing_cnt}호)",
        f"완료 ({done_cnt}호)",
        f"확인필요 ({chk_cnt}호)",
    ]
    sel_flt = st.radio(
        "상태 필터",
        flt_opts,
        horizontal=True,
        label_visibility="collapsed",
        key="kp_dlg_filter",
    )

    shown = []
    for g in groups:
        if sel_flt.startswith("진행중") and g["is_done"]:
            continue
        if sel_flt.startswith("완료") and not g["is_done"]:
            continue
        if sel_flt.startswith("확인필요") and not g["needs_check_text"]:
            continue
        shown.append(g)

    list_container = st.container(height=440) if in_dialog else st.container()
    with list_container:
        if not shown:
            st.info("선택한 조건에 해당하는 호실이 없습니다.")
        for g in shown:
            dong = g["dong"]
            room = g["room"]
            is_done = g["is_done"]
            accent = "#047857" if is_done else ("#DC2626" if g["needs_check_text"] else "#2563EB")
            phase_badge = (
                '<span style="background:#ECFDF5; color:#047857; border:1px solid #6EE7B7; '
                'padding:2px 8px; border-radius:999px; font-size:0.72rem; font-weight:800;">완료</span>'
                if is_done
                else '<span style="background:#EFF6FF; color:#1D4ED8; border:1px solid #93C5FD; '
                'padding:2px 8px; border-radius:999px; font-size:0.72rem; font-weight:800;">진행중</span>'
            )
            chk_badge = (
                '<span style="background:#FEF2F2; color:#B91C1C; border:1px solid #FCA5A5; '
                'padding:2px 8px; border-radius:999px; font-size:0.72rem; font-weight:800;">확인필요</span>'
                if g["needs_check_text"]
                else ""
            )

            extra_hist_parts: List[str] = []
            if len(g["records"]) > 1:
                for prev_rec in g["records"][1:]:
                    p_dt = str(prev_rec.get("created_at") or "")[:10] or "-"
                    p_pf = extract_practical_fields(prev_rec, g.get("unit"))
                    p_sum = p_pf["tenant_wish"] if p_pf["tenant_wish"] != "-" else p_pf["action_plan"]
                    extra_hist_parts.append(
                        f'<div style="font-size:0.76rem;color:#334155;margin-top:4px;padding-top:4px;'
                        f'border-top:1px dashed #E2E8F0;">'
                        f'<b>이전 기록 ({html_lib.escape(p_dt)})</b> · {html_lib.escape(str(prev_rec.get("progress_status") or ""))} — '
                        f'{html_lib.escape(p_sum)}</div>'
                    )

            pf = g.get("practical") or extract_practical_fields(g["records"][0], g.get("unit"))
            st.markdown(
                _build_practical_card_html(
                    room_label=g["room_label"],
                    tenant_name=g["tenant_name"],
                    cat_label=g["category_label"],
                    prog_status=g["progress_status"],
                    is_done=is_done,
                    contract_exp=pf["contract_expiry"],
                    desired_mv=pf["desired_moveout"],
                    upload_date=f"업로드 {g['latest_date']}",
                    lease_cmp=g.get("lease_cmp") or {},
                    tenant_wish=pf["tenant_wish"],
                    landlord_wish=pf["landlord_wish"],
                    broker_adj=pf["broker_adjustment"],
                    action_plan=pf["action_plan"],
                    extra_history_html="".join(extra_hist_parts),
                ),
                unsafe_allow_html=True,
            )

            ac1, ac2, ac3 = st.columns([1.8, 0.9, 1.1])
            cur_p = g["progress_status"] if g["progress_status"] in db.RENEWAL_STATUS_OPTIONS else db.RENEWAL_STATUS_OPTIONS[0]
            with ac1:
                new_p = st.selectbox(
                    "진행상태",
                    db.RENEWAL_STATUS_OPTIONS,
                    index=db.RENEWAL_STATUS_OPTIONS.index(cur_p),
                    key=f"kp_st_{dong}_{room}",
                    label_visibility="collapsed",
                )
            with ac2:
                if st.button("상태 저장", key=f"kp_save_{dong}_{room}", use_container_width=True):
                    latest_rec = dict(g["records"][0])
                    latest_rec["progress_status"] = new_p
                    saved = db.upsert_renewal(latest_rec)
                    if active_script_url:
                        sync_mod.push_renewal_records_to_sheet(active_script_url, [saved])
                    st.cache_data.clear()
                    if clear_caches_fn:
                        clear_caches_fn()
                    st.session_state["main_flash_msg"] = f"{g['room_label']} 상태가 [{new_p}](으)로 변경되었습니다."
                    st.rerun()
            with ac3:
                if st.button("호실 상세 이동", key=f"kp_jump_{dong}_{room}", type="primary", use_container_width=True):
                    st.session_state["renewal_selected_dong"] = dong
                    st.session_state["renewal_selected_room"] = room
                    st.session_state["current_page"] = "renewal"
                    st.session_state["sidebar_view"] = "renewal"
                    st.session_state["fullscreen_ref"] = None
                    st.session_state["active_dialog"] = None
                    st.rerun()


@st.dialog("카톡방 진행 · 완료 현황 (호별 최신순)", width="large")
def show_kakao_progress_by_room_dialog(
    units: List[Dict[str, Any]],
    active_script_url: str,
    clear_caches_fn: Optional[Callable[[], None]] = None,
) -> None:
    render_kakao_progress_page(
        units=units,
        active_script_url=active_script_url,
        clear_caches_fn=clear_caches_fn,
        in_dialog=True,
    )


# ==============================================================================
# 7. 카톡방 진행 중 현황 전용 상시 팝업 (완료 제외 · 최신일 순 · 원클릭 완료처리/상세이동)
# ==============================================================================
ONGOING_EXCLUDED_STATUSES = {
    "완료",
    "정산완료",
    "문자합의완료",
    "계약서작성완료",
    "임대차신고완료",
}


def _extract_concise_summary(rec: Dict[str, Any]) -> str:
    sms = str(rec.get("sms_content") or "").strip()
    if not sms:
        return f"{rec.get('new_start_date') or '-'} ~ {rec.get('new_expiry_date') or '-'}"
    parts: List[str] = []
    for tag in ("요약", "확인필요", "보증금·조건", "의뢰부동산", "퇴실/만기일"):
        m = re.search(rf"\[{re.escape(tag)}\]\s*([^\n]+)", sms)
        if m:
            val = m.group(1).strip()
            if val and val not in ("없음", "-", "해당없음"):
                if tag == "확인필요":
                    parts.append(f"[확인필요] {val}")
                elif tag == "요약":
                    parts.append(val)
                else:
                    parts.append(f"{tag}: {val}")
    if parts:
        return " · ".join(parts[:3])
    return sms.replace("\n", " ")[:140]


def get_ongoing_kakao_items(units: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """카톡 연계 항목 중 완료/정산완료/신고완료 등을 모두 제외하고 '진행 중' 건만 최신일 순으로 추출합니다."""
    items: List[Dict[str, Any]] = []

    # 1) 호실별 진행 중 건 (재계약협의 / 퇴실예정 / 조기퇴실 / 공실 / 중개의뢰 / 확인필요 등)
    groups = get_kakao_progress_room_groups(units)
    for g in groups:
        prog = str(g.get("progress_status") or "").strip()
        if prog in ONGOING_EXCLUDED_STATUSES:
            continue
        latest = g["records"][0]
        date_s = str(latest.get("created_at") or "")[:10] or str(latest.get("prev_expiry_date") or "")[:10] or "-"
        sort_dt = str(latest.get("created_at") or date_s)
        cat_lbl = str(g.get("category_label") or "재계약협의").strip()
        # 괄호 중복 정리
        cat_short = re.sub(r"\s*\([^)]*\)$", "", cat_lbl).strip() or cat_lbl
        items.append(
            {
                "kind": "unit",
                "uid": f"u_{g['dong']}_{g['room']}_{latest.get('history_id', '')}",
                "date": date_s,
                "sort_key": (date_s, sort_dt, int(latest.get("id") or 0)),
                "category": cat_short,
                "target": f"{g['room_label']} ({g['tenant_name']})",
                "dong": g["dong"],
                "room": g["room"],
                "status": prog,
                "needs_check": g.get("needs_check_text", ""),
                "summary": _extract_concise_summary(latest),
                "raw_rec": latest,
            }
        )

    # 2) 수리 · 정산 미완료 건 (영수증대기 / 정산예정만 포함, 정산완료 제외)
    for r in db.list_repairs():
        s_stat = str(r.get("settlement_status") or "정산완료").strip()
        if s_stat in ONGOING_EXCLUDED_STATUSES:
            continue
        rdate = str(r.get("repair_date") or "")[:10] or str(r.get("created_at") or "")[:10] or "-"
        dong_s = str(r.get("dong") or "공통").strip()
        room_s = str(r.get("room") or "공용부").replace("호", "").strip()
        rm_disp = room_s if room_s in ("공통", "전체", "공용부") else f"{room_s}호"
        cost_v = db.parse_int_safe(r.get("cost", 0))
        cost_txt = f" ({db.format_won(cost_v)})" if cost_v > 0 else ""
        desc_s = str(r.get("description") or "").strip()
        summ_txt = f"{str(r.get('title') or '').strip()}{cost_txt}" + (f" · {desc_s}" if desc_s else "")
        items.append(
            {
                "kind": "repair",
                "uid": f"r_{r.get('id', '')}",
                "date": rdate,
                "sort_key": (rdate, str(r.get("created_at") or ""), int(r.get("id") or 0)),
                "category": "수리·정산",
                "target": f"{dong_s} {rm_disp}",
                "dong": dong_s,
                "room": room_s,
                "status": s_stat,
                "needs_check": "",
                "summary": summ_txt,
                "raw_rec": r,
            }
        )

    # 등록일/발생일 기준 내림차순 (가장 최근일 순)
    items.sort(key=lambda x: x["sort_key"], reverse=True)
    return items


@st.dialog("카톡방 진행 중 현황 (최신일 순)", width="large")
def show_ongoing_kakao_popup(
    units: List[Dict[str, Any]],
    active_script_url: str,
    clear_caches_fn: Optional[Callable[[], None]] = None,
) -> None:
    items = get_ongoing_kakao_items(units)
    unit_cnt = sum(1 for x in items if x["kind"] == "unit")
    repair_cnt = sum(1 for x in items if x["kind"] == "repair")

    st.markdown(
        f'<div style="display:grid; grid-template-columns:repeat(3, minmax(0,1fr)); gap:8px; margin-bottom:10px;">'
        f'<div style="background:#F8FAFC; border:1px solid #E2E8F0; border-top:3px solid #0F2942; border-radius:8px; padding:8px 10px; text-align:center;">'
        f'<div style="font-size:0.73rem; color:#64748B; font-weight:700;">전체 진행 중</div>'
        f'<div style="font-size:1.15rem; color:#0F2942; font-weight:800;">{len(items)}건</div></div>'
        f'<div style="background:#F8FAFC; border:1px solid #E2E8F0; border-top:3px solid #2563EB; border-radius:8px; padding:8px 10px; text-align:center;">'
        f'<div style="font-size:0.73rem; color:#1E40AF; font-weight:700;">호실 · 계약 진행</div>'
        f'<div style="font-size:1.15rem; color:#1D4ED8; font-weight:800;">{unit_cnt}건</div></div>'
        f'<div style="background:#F8FAFC; border:1px solid #E2E8F0; border-top:3px solid #D97706; border-radius:8px; padding:8px 10px; text-align:center;">'
        f'<div style="font-size:0.73rem; color:#92400E; font-weight:700;">수리 · 미정산</div>'
        f'<div style="font-size:1.15rem; color:#B45309; font-weight:800;">{repair_cnt}건</div></div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    if not items:
        st.success("현재 진행 중이거나 미정산된 카톡방 연계 건이 없습니다. (모든 건 처리 완료)")
        return

    flt = st.radio(
        "진행 중 필터",
        [f"전체 ({len(items)})", f"호실·계약 ({unit_cnt})", f"수리·정산 ({repair_cnt})"],
        horizontal=True,
        label_visibility="collapsed",
        key="ong_dlg_flt",
    )
    shown = []
    for it in items:
        if flt.startswith("호실") and it["kind"] != "unit":
            continue
        if flt.startswith("수리") and it["kind"] != "repair":
            continue
        shown.append(it)

    st.caption("완료된 항목은 자동 제외됩니다. [완료 처리] 시 구글 시트에 즉시 반영되어 목록에서 사라집니다.")

    with st.container(height=420):
        if not shown:
            st.info("선택한 분류에 진행 중인 항목이 없습니다.")
        for idx, it in enumerate(shown):
            is_rep = it["kind"] == "repair"
            accent = "#D97706" if is_rep else ("#DC2626" if it["needs_check"] else "#2563EB")
            cat_bg = "#FEF3C7" if is_rep else "#EFF6FF"
            cat_fg = "#92400E" if is_rep else "#1E40AF"
            st_bg = "#FEF2F2" if (it["status"] == "영수증대기" or it["needs_check"]) else "#F1F5F9"
            st_fg = "#B91C1C" if (it["status"] == "영수증대기" or it["needs_check"]) else "#334155"
            chk_tag = (
                ' <span style="background:#FEF2F2; color:#B91C1C; border:1px solid #FCA5A5; '
                'padding:1px 6px; border-radius:999px; font-size:0.7rem; font-weight:800;">확인필요</span>'
                if it["needs_check"]
                else ""
            )

            c_card, c_done, c_go = st.columns([4.4, 0.95, 0.95])
            with c_card:
                st.markdown(
                    f'<div style="background:#FFFFFF; border:1px solid #E2E8F0; border-left:3px solid {accent}; '
                    f'border-radius:8px; padding:8px 11px; margin-bottom:4px; line-height:1.4;">'
                    f'<div style="display:flex; flex-wrap:wrap; align-items:center; gap:5px; margin-bottom:3px; font-size:0.78rem;">'
                    f'<span style="color:#64748B; font-weight:700; font-variant-numeric:tabular-nums;">{html_lib.escape(it["date"])}</span>'
                    f'<span style="color:#CBD5E1;">|</span>'
                    f'<span style="background:{cat_bg}; color:{cat_fg}; padding:1px 7px; border-radius:999px; font-size:0.72rem; font-weight:700;">{html_lib.escape(it["category"])}</span>'
                    f'<b style="color:#0F172A; font-size:0.86rem;">{html_lib.escape(it["target"])}</b>'
                    f'<span style="background:{st_bg}; color:{st_fg}; padding:1px 7px; border-radius:999px; font-size:0.72rem; font-weight:700;">{html_lib.escape(it["status"])}</span>'
                    f'{chk_tag}'
                    f'</div>'
                    f'<div style="font-size:0.79rem; color:#334155;">{html_lib.escape(it["summary"])}</div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            with c_done:
                if st.button("완료 처리", key=f"ong_done_{idx}_{it['uid']}", use_container_width=True):
                    if it["kind"] == "repair":
                        upd_r = db.update_repair_settlement(int(it["raw_rec"]["id"]), "정산완료")
                        if upd_r and active_script_url:
                            sync_mod.push_repair_ledger_to_sheet(active_script_url, [upd_r])
                    else:
                        rec_copy = dict(it["raw_rec"])
                        done_st = "계약서작성완료" if "정식" in str(rec_copy.get("contract_type") or "") else "문자합의완료"
                        rec_copy["progress_status"] = done_st
                        rec_copy["check_required"] = ""
                        saved_rn = db.upsert_renewal(rec_copy)
                        if active_script_url:
                            sync_mod.push_renewal_records_to_sheet(active_script_url, [saved_rn])
                    st.cache_data.clear()
                    if clear_caches_fn:
                        clear_caches_fn()
                    st.session_state["active_dialog"] = "ongoing_kakao"
                    st.rerun()
            with c_go:
                if st.button("상세 이동", key=f"ong_go_{idx}_{it['uid']}", type="primary", use_container_width=True):
                    st.session_state["active_dialog"] = None
                    st.session_state["fullscreen_ref"] = None
                    if it["kind"] == "repair":
                        st.session_state["current_page"] = "repairs"
                    else:
                        st.session_state["renewal_selected_dong"] = it["dong"]
                        st.session_state["renewal_selected_room"] = it["room"]
                        st.session_state["current_page"] = "renewal"
                        st.session_state["sidebar_view"] = "renewal"
                    st.rerun()

