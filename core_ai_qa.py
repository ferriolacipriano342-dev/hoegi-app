import datetime
import html as html_lib
import json
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import streamlit as st
import streamlit.components.v1 as components

import core_db as db
import core_kakao as kakao_mod
import core_sync as sync_mod

try:
    from google import genai
    from google.genai import types as genai_types
    HAS_GENAI = True
except Exception:
    genai = None
    genai_types = None
    HAS_GENAI = False

AI_QA_VER = "2.3"
NEW_MODE_TOKEN = "__NEW_QA__"

# 최신 유효 모델 우선 순위 + 404/503/429 자동 폴백 (gemini-2.5-flash 포함)
QA_MODEL_CANDIDATES = [
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3-flash",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
]


# ==============================================================================
# 1. 회기동 39가구 현황 컨텍스트 빌더 (선택 시 프롬프트에 첨부)
# ==============================================================================
def build_hoegi_context_summary(
    units: List[Dict[str, Any]],
    metrics: Dict[str, Any],
    sel_year: int,
    sel_month: int,
) -> str:
    today_str = datetime.date.today().isoformat()
    lines: List[str] = [
        f"[회기동 39가구 임대관리 현재 현황 요약 — 기준일 {today_str}, 조회월 {sel_year}년 {sel_month}월]",
        f"- 총 호수: {metrics.get('total_units', len(units))}호 (입주 {metrics.get('occupied_units', 0)}호 / 공실 {metrics.get('vacant_units', 0)}호)",
        f"- 총 보증금: {db.format_won(metrics.get('total_deposit', 0))} ({db.format_eok(metrics.get('total_deposit', 0))})",
        f"- 월 임대료(월세) 합계: {db.format_won(metrics.get('total_rent', 0))} / 월 관리비 합계: {db.format_won(metrics.get('total_maint', 0))}",
        f"- 당월 수납 완료: {metrics.get('paid_count', 0)}호 / 미납: {metrics.get('unpaid_count', 0)}호 (수납률 {metrics.get('collection_rate', 0):.1f}%)",
        f"- 2개월 이내 만기(또는 만료경과): {metrics.get('expiring_count', 0)}호 / 임대차신고 미완료: {metrics.get('unreported_count', 0)}호",
        "",
        "[전체 호실 계약 목록]",
        "동/호수 | 임차인 | 상태 | 보증금(만) | 월세(만) | 관리비(만) | 계약시작일 | 계약만기일 | 신고여부 | 비고",
    ]
    for u in units:
        dep_m = round(db.parse_int_safe(u.get("deposit")) / 10000)
        rent_m = round(db.parse_int_safe(u.get("rent")) / 10000)
        maint_m = round(db.parse_int_safe(u.get("maintenance_fee")) / 10000)
        note_clean = str(u.get("note") or "").replace("\n", " ").strip()[:60]
        lines.append(
            f"{u.get('dong', '')} {u.get('room', '')}호 | {u.get('tenant_name', '')} | "
            f"{u.get('occupancy_status', '')} | {dep_m:,} | {rent_m:,} | {maint_m:,} | "
            f"{u.get('start_date', '')} | {u.get('expiry_date', '')} | "
            f"{u.get('report_status', '')} | {note_clean}"
        )

    # 최근 진행 중인 카톡/재계약 현황
    try:
        ongoing = kakao_mod.get_ongoing_kakao_items(units)
        if ongoing:
            lines.append("")
            lines.append(f"[현재 진행 중(미완료) 현장·재계약·수리 항목 ({len(ongoing)}건)]")
            for item in ongoing[:20]:
                lines.append(
                    f"- [{item.get('date_str', '')}] ({item.get('category', '')}) "
                    f"{item.get('target', '')} · {item.get('status', '')}: {item.get('summary', '')}"
                )
    except Exception:
        pass

    # 최근 수리·보수 이력 요약
    try:
        repairs = db.list_repairs()
        if repairs:
            lines.append("")
            lines.append(f"[최근 수리·보수 내역 (최근 {min(len(repairs), 12)}건)]")
            for r in repairs[:12]:
                rm_disp = r.get("room", "")
                if rm_disp and rm_disp not in ("공통", "전체", "공용부") and not str(rm_disp).endswith("호"):
                    rm_disp = f"{rm_disp}호"
                lines.append(
                    f"- [{r.get('repair_date', '')}] {r.get('dong', '')} {rm_disp} · "
                    f"{r.get('title', '')} ({db.format_won(r.get('cost', 0))}, {r.get('settlement_status', '정산완료')})"
                )
    except Exception:
        pass

    return "\n".join(lines)


# ==============================================================================
# 2. 제미나이 AI 호출 + 핵심 제목(15~25자) 자동 추천 파싱
# ==============================================================================
GENERAL_SYSTEM_INSTRUCTION = (
    "당신은 인문·사회·법률·경제·역사·과학·IT·건강·생활 등 모든 분야에 걸쳐 "
    "폭넓고 객관적이며 깊이 있는 답변을 제공하는 범용 AI 전문가입니다.\n"
    "답변 작성 규칙:\n"
    "1. 반드시 응답의 맨 첫 줄에 질문의 핵심을 담은 15~25자 내외의 한국어 제목을 "
    "`[[제목: 핵심 제목]]` 형식으로 한 줄만 작성하세요.\n"
    "2. 둘째 줄부터는 전문가 리포트 형식으로 마크다운 소제목(###), 글머리표, "
    "필요 시 비교 표(| ... |), 핵심 강조(**...**)를 활용해 체계적이고 읽기 쉽게 답변하세요.\n"
    "3. 사용자가 질문한 본래 주제에만 충실하게 객관적·정확하게 답변하며, "
    "질문과 무관한 외부 주제나 특정 분야를 임의로 연결하지 마세요.\n"
    "4. 불확실한 정보는 단정하거나 추측하지 말고, 최신 확인이 필요한 사항은 명확히 구분해 안내하세요."
)

HOEGI_SYSTEM_INSTRUCTION = (
    "당신은 대한민국 서울시 동대문구 회기동 다가구주택(A동·B동 총 39가구) 임대인의 전담 "
    "부동산 자산관리·주택임대차보호법·계약 실무·임대소득 세무·시설 보수 자문 AI 전문가입니다.\n"
    "답변 작성 규칙:\n"
    "1. 반드시 응답의 맨 첫 줄에 질문의 핵심을 담은 15~25자 내외의 한국어 제목을 "
    "`[[제목: 핵심 제목]]` 형식으로 한 줄만 작성하세요.\n"
    "2. 둘째 줄부터는 전문가 리포트 형식으로 마크다운 소제목(###), 글머리표, 비교 표(| ... |), "
    "핵심 강조(**...**)를 활용해 가독성 높고 실무에 바로 쓸 수 있게 답변하세요.\n"
    "3. 법령·세무·특약 관련 질문은 최신 대한민국 주택임대차보호법·민법·소득세법 실무 기준을 근거로 "
    "구체적인 조항·기준·주의사항과 함께 바로 복사해 쓸 수 있는 문구(필요 시)를 제시하세요.\n"
    "4. 함께 제공된 회기동 39가구 현황 데이터를 정확히 대조해 해당 호실의 실제 보증금·월세·만기일·비고를 "
    "반영한 맞춤형 분석을 제공하세요. 데이터에 없는 사실은 추측하지 마세요."
)


def _fallback_title(question: str) -> str:
    clean = re.sub(r"\s+", " ", str(question or "").strip())
    clean = re.sub(r"[?？!！.,]+$", "", clean).strip()
    if len(clean) <= 24:
        return clean or "제미나이 AI 질의응답"
    return clean[:23].rstrip() + "…"


def _parse_title_and_answer(raw_text: str, question: str) -> Tuple[str, str]:
    txt = str(raw_text or "").strip()
    if not txt:
        return _fallback_title(question), ""

    suggested_title = ""
    body = txt
    m = re.match(r"^\s*\[\[제목\s*:\s*([^\]]+)\]\]\s*\n?", txt)
    if m:
        suggested_title = m.group(1).strip()
        body = txt[m.end():].strip()
    else:
        m2 = re.match(r"^\s*제목\s*[:：]\s*(.+)\n+", txt)
        if m2 and len(m2.group(1).strip()) <= 45:
            suggested_title = m2.group(1).strip().strip('"').strip("'")
            body = txt[m2.end():].strip()

    if not suggested_title:
        suggested_title = _fallback_title(question)
    elif len(suggested_title) > 36:
        suggested_title = suggested_title[:35].rstrip() + "…"

    return suggested_title, body


def _extract_response_text(response: Any) -> str:
    """google-genai 응답에서 안전하게 텍스트를 추출합니다."""
    if response is None:
        return ""
    try:
        txt = getattr(response, "text", None)
        if txt and str(txt).strip():
            return str(txt).strip()
    except Exception:
        pass
    try:
        cands = getattr(response, "candidates", None) or []
        parts_out: List[str] = []
        for cand in cands:
            content = getattr(cand, "content", None)
            parts = getattr(content, "parts", None) or []
            for p in parts:
                pt = getattr(p, "text", None)
                if pt:
                    parts_out.append(str(pt))
        joined = "\n".join(parts_out).strip()
        if joined:
            return joined
    except Exception:
        pass
    return ""


def _call_gemini_with_fallback(
    api_key: str,
    contents: Any,
    system_instruction: Optional[str] = None,
    temperature: float = 0.3,
) -> Tuple[bool, str, str, str]:
    """Gemini 모델 후보군을 순회하며 404/503/429 자동 재시도·폴백 호출하고 오류 원인을 명확히 반환합니다."""
    if not HAS_GENAI:
        return (
            False,
            "",
            "",
            "`google-genai` 패키지가 설치되어 있지 않습니다. `requirements.txt`를 확인해 주세요.",
        )
    if not str(api_key or "").strip():
        return (
            False,
            "",
            "",
            "GEMINI_API_KEY가 설정되어 있지 않습니다. 상단 안내에 따라 API 키를 입력·저장해 주세요.",
        )
    try:
        try:
            http_opts = genai_types.HttpOptions(timeout=60000)
            client = genai.Client(api_key=api_key.strip(), http_options=http_opts)
        except Exception:
            client = genai.Client(api_key=api_key.strip())

        last_err: Optional[Exception] = None
        attempted_errors: List[str] = []
        response = None
        used_model = ""

        cfg_kwargs: Dict[str, Any] = {"temperature": temperature}
        if system_instruction:
            cfg_kwargs["system_instruction"] = system_instruction
        cfg = genai_types.GenerateContentConfig(**cfg_kwargs)

        for model_name in QA_MODEL_CANDIDATES:
            for attempt in range(2):
                try:
                    response = client.models.generate_content(
                        model=model_name,
                        contents=contents,
                        config=cfg,
                    )
                    used_model = model_name
                    break
                except Exception as model_err:
                    last_err = model_err
                    err_str = str(model_err)
                    err_low = err_str.lower()
                    if "api_key_invalid" in err_low or "401" in err_str or "403" in err_str or "permission_denied" in err_low:
                        return (
                            False,
                            "",
                            model_name,
                            f"GEMINI_API_KEY가 유효하지 않거나 권한이 부족합니다. API 키를 다시 확인해 주세요. (상세: {err_str[:220]})",
                        )
                    if "404" in err_str or "not_found" in err_low or "not found" in err_low:
                        attempted_errors.append(f"{model_name}: 모델 미지원(404)")
                        break
                    if (
                        "503" in err_str
                        or "unavailable" in err_low
                        or "429" in err_str
                        or "resource_exhausted" in err_low
                        or "quota" in err_low
                    ):
                        if attempt == 0:
                            time.sleep(1.2)
                            continue
                        attempted_errors.append(f"{model_name}: 혼잡/할당량({err_str[:80]})")
                        break
                    if "timeout" in err_low or "timed out" in err_low or "deadline" in err_low:
                        attempted_errors.append(f"{model_name}: 응답 시간 초과")
                        break
                    attempted_errors.append(f"{model_name}: {err_str[:120]}")
                    break
            if response is not None:
                break

        if response is None:
            err_txt = str(last_err or "알 수 없는 오류")
            err_low = err_txt.lower()
            if "429" in err_txt or "resource_exhausted" in err_low or "quota" in err_low:
                return (
                    False,
                    "",
                    "",
                    f"Gemini API 할당량(요청 한도)을 초과했습니다(429). 잠시 후 다시 시도하거나 API 키 할당량을 확인해 주세요. (상세: {err_txt[:220]})",
                )
            if "503" in err_txt or "unavailable" in err_low:
                return (
                    False,
                    "",
                    "",
                    f"Gemini AI 서버가 일시적으로 혼잡합니다(503). 10~20초 뒤 다시 시도해 주세요. (상세: {err_txt[:220]})",
                )
            if "404" in err_txt or "not_found" in err_low:
                return (
                    False,
                    "",
                    "",
                    f"사용 가능한 Gemini 모델을 찾을 수 없습니다(404). 모델명 또는 API 권한을 확인해 주세요. (시도 내역: {' / '.join(attempted_errors[:3])})",
                )
            if "timeout" in err_low or "timed out" in err_low or "deadline" in err_low:
                return (
                    False,
                    "",
                    "",
                    "네트워크 지연으로 Gemini AI 응답 시간이 초과되었습니다(60초). 잠시 후 다시 시도해 주세요.",
                )
            return False, "", "", f"Gemini AI 호출 오류: {err_txt[:300]}"

        raw_text = _extract_response_text(response)
        if not raw_text:
            return (
                False,
                "",
                used_model,
                f"Gemini AI({used_model}) 응답 텍스트가 비어 있습니다. 질문을 조금 다르게 표현하거나 다시 시도해 주세요.",
            )
        return True, raw_text, used_model, ""
    except Exception as e:
        return False, "", "", f"AI 호출 중 예기치 않은 오류가 발생했습니다: {e}"


def _render_realtime_voice_widget() -> None:
    """
    브라우저 내장 Web Speech API(SpeechRecognition / webkitSpeechRecognition) 기반
    0초 지연 실시간 음성인식 위젯.
    말하는 즉시 부모 문서의 Streamlit 질문 입력창(textarea)에 React native value setter + input 이벤트로 반영합니다.
    """
    components.html(
        """
<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8"/>
<style>
  html, body {
    margin: 0;
    padding: 0;
    background: transparent;
    font-family: 'Pretendard Variable', 'Pretendard', 'Noto Sans KR', -apple-system, BlinkMacSystemFont, 'Malgun Gothic', sans-serif;
    overflow: hidden;
  }
  * { box-sizing: border-box; }
  .voice-card {
    background: linear-gradient(180deg, #FFFFFF 0%, #F8FAFC 100%);
    border: 1.5px solid #CBD5E1;
    border-radius: 14px;
    padding: 11px 14px;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.05);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .voice-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }
  .voice-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    flex: 1 1 auto;
  }
  @keyframes micPulseCoral {
    0% {
      box-shadow: 0 0 0 0 rgba(239, 68, 68, 0.58), 0 4px 14px rgba(239, 68, 68, 0.34);
    }
    70% {
      box-shadow: 0 0 0 12px rgba(239, 68, 68, 0), 0 4px 14px rgba(239, 68, 68, 0.34);
    }
    100% {
      box-shadow: 0 0 0 0 rgba(239, 68, 68, 0), 0 4px 14px rgba(239, 68, 68, 0.34);
    }
  }
  .mic-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 9px;
    min-height: 46px;
    padding: 6px 18px;
    border-radius: 9999px;
    border: 1.5px solid rgba(212, 175, 55, 0.88);
    background: linear-gradient(135deg, #1E3A8A 0%, #0F766E 100%);
    color: #FFFFFF;
    font-size: 13.5px;
    font-weight: 800;
    letter-spacing: -0.015em;
    line-height: 1.3;
    cursor: pointer;
    box-shadow: 0 4px 12px rgba(30, 58, 138, 0.26), inset 0 1px 0 rgba(255, 255, 255, 0.24);
    transition: transform 0.16s ease, box-shadow 0.18s ease, filter 0.16s ease, background 0.2s ease;
    white-space: normal;
    word-break: keep-all;
    text-align: left;
  }
  .mic-btn:hover {
    transform: translateY(-1px) scale(1.015);
    filter: brightness(1.08);
    box-shadow: 0 6px 16px rgba(15, 118, 110, 0.34), 0 0 0 3px rgba(15, 118, 110, 0.14);
  }
  .mic-btn:active {
    transform: scale(0.985);
  }
  .mic-btn.listening {
    background: linear-gradient(135deg, #EF4444 0%, #DC2626 100%);
    border-color: #FCA5A5;
    animation: micPulseCoral 1.35s ease-out infinite;
  }
  .mic-btn.disabled {
    background: #94A3B8;
    border-color: #CBD5E1;
    cursor: not-allowed;
    box-shadow: none;
    transform: none;
  }
  .clear-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 4px;
    min-height: 44px;
    padding: 0 14px;
    border-radius: 9999px;
    border: 1.5px solid #CBD5E1;
    background: #FFFFFF;
    color: #475569;
    font-size: 13px;
    font-weight: 700;
    cursor: pointer;
    white-space: nowrap;
    transition: all 0.15s ease;
  }
  .clear-btn:hover {
    background: #F1F5F9;
    border-color: #94A3B8;
    color: #0F172A;
  }
  .clear-btn:active {
    transform: scale(0.97);
  }
  .mic-icon-wrap {
    width: 28px;
    height: 28px;
    border-radius: 9999px;
    background: rgba(255, 255, 255, 0.18);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }
  .mic-icon-wrap svg {
    width: 17px;
    height: 17px;
    fill: #FFFFFF;
  }
  .status-pill {
    font-size: 12px;
    font-weight: 700;
    padding: 4px 10px;
    border-radius: 9999px;
    background: #F1F5F9;
    color: #334155;
    border: 1px solid #CBD5E1;
    white-space: nowrap;
  }
  .status-pill.live {
    background: #FEF2F2;
    color: #DC2626;
    border-color: #FECACA;
  }
  .status-pill.done {
    background: #ECFDF5;
    color: #065F46;
    border-color: #A7F3D0;
  }
  .status-pill.warn {
    background: #FFFBEB;
    color: #92400E;
    border-color: #FDE68A;
  }
  .preview-bar {
    font-size: 13px;
    font-weight: 500;
    line-height: 1.55;
    color: #334155;
    background: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 9px;
    padding: 8px 11px;
    min-height: 36px;
    display: block;
    white-space: normal;
    word-break: keep-all;
    overflow-wrap: anywhere;
  }
  .preview-bar.done {
    background: #ECFDF5;
    border-color: #A7F3D0;
    color: #065F46;
    font-weight: 700;
  }
  .preview-bar.warn {
    background: #FFFBEB;
    border-color: #FDE68A;
    color: #92400E;
    font-weight: 600;
  }
  .preview-final { color: #0F172A; font-weight: 700; }
  .preview-interim { color: #2563EB; font-style: italic; font-weight: 600; }
</style>
</head>
<body>
  <div class="voice-card">
    <div class="voice-top">
      <div class="voice-actions">
        <button id="micToggleBtn" type="button" class="mic-btn">
          <span class="mic-icon-wrap" id="micIconWrap">
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 14a3 3 0 0 0 3-3V6a3 3 0 1 0-6 0v5a3 3 0 0 0 3 3zm5-3a1 1 0 1 1 2 0 7 7 0 0 1-6 6.92V20h3a1 1 0 1 1 0 2H8a1 1 0 1 1 0-2h3v-2.08A7 7 0 0 1 5 11a1 1 0 1 1 2 0 5 5 0 0 0 10 0z"/>
            </svg>
          </span>
          <span id="micBtnLabel">🎤 실시간 음성 입력 시작</span>
        </button>
        <button id="clearTextBtn" type="button" class="clear-btn" title="질문 입력창 비우기">✕ 지우기</button>
      </div>
      <span id="voiceStatusPill" class="status-pill">⚡ 0초 지연 · 브라우저 실시간 음성인식</span>
    </div>
    <div id="voicePreview" class="preview-bar">
      마이크 버튼을 누르고 말씀하시면 아래 [질문 입력] 창에 실시간으로 자동 입력됩니다. (기존 글 뒤에 이어 붙여집니다)
    </div>
  </div>

<script>
(function() {
  const btn = document.getElementById("micToggleBtn");
  const clearBtn = document.getElementById("clearTextBtn");
  const btnLabel = document.getElementById("micBtnLabel");
  const iconWrap = document.getElementById("micIconWrap");
  const statusPill = document.getElementById("voiceStatusPill");
  const preview = document.getElementById("voicePreview");

  const MIC_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 14a3 3 0 0 0 3-3V6a3 3 0 1 0-6 0v5a3 3 0 0 0 3 3zm5-3a1 1 0 1 1 2 0 7 7 0 0 1-6 6.92V20h3a1 1 0 1 1 0 2H8a1 1 0 1 1 0-2h3v-2.08A7 7 0 0 1 5 11a1 1 0 1 1 2 0 5 5 0 0 0 10 0z"/></svg>';
  const STOP_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2.5"/></svg>';

  let parentWin = null;
  try {
    if (window.parent && window.parent.document) {
      parentWin = window.parent;
    }
  } catch (e) {
    parentWin = null;
  }

  const uaStr = (
    (parentWin && parentWin.navigator && parentWin.navigator.userAgent) ||
    (navigator && navigator.userAgent) ||
    ""
  );
  const isMobile = /Android|iPhone|iPad|iPod|Mobile/i.test(uaStr);

  // 부모 창(Streamlit 앱) 컨텍스트의 SpeechRecognition 우선 사용 (iframe 마이크 권한 제약 회피)
  const SpeechRec =
    (parentWin && (parentWin.SpeechRecognition || parentWin.webkitSpeechRecognition)) ||
    window.SpeechRecognition ||
    window.webkitSpeechRecognition ||
    null;

  function findQuestionTextarea() {
    const doc = parentWin ? parentWin.document : document;
    if (!doc) return null;
    return (
      doc.querySelector('.st-key-ai_qa_question_input textarea') ||
      doc.querySelector('textarea[aria-label="질문 내용"]') ||
      doc.querySelector('textarea')
    );
  }

  function syncFrameHeight() {
    try {
      if (window.frameElement) {
        const card = document.querySelector(".voice-card");
        const h = Math.max(108, (card ? card.offsetHeight : document.body.scrollHeight) + 8);
        window.frameElement.style.height = h + "px";
      }
    } catch (e) {}
  }

  function setTextareaValue(ta, nextVal, commitBlur) {
    if (!ta) return false;
    const win = parentWin || window;
    const prevVal = ta.value;
    if (commitBlur) {
      try { ta.focus({ preventScroll: true }); } catch (e) {}
    }
    const proto = win.HTMLTextAreaElement ? win.HTMLTextAreaElement.prototype : HTMLTextAreaElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, "value");
    if (desc && desc.set) {
      desc.set.call(ta, nextVal);
    } else {
      ta.value = nextVal;
    }
    if (ta._valueTracker) {
      try { ta._valueTracker.setValue(prevVal); } catch (e) {}
    }
    ta.dispatchEvent(new win.Event("input", { bubbles: true }));
    ta.dispatchEvent(new win.Event("change", { bubbles: true }));
    if (commitBlur) {
      // React 18 상태 배칭 반영 후 blur를 발생시켜 Streamlit 백엔드 세션에 즉시 커밋
      setTimeout(function() {
        try {
          ta.setSelectionRange(nextVal.length, nextVal.length);
          ta.blur();
        } catch (e) {}
      }, 80);
    }
    return true;
  }

  function joinSpeech(base, spoken) {
    const b = (base || "").trimEnd();
    const s = (spoken || "").trim();
    if (!b) return s;
    if (!s) return b;
    return b + " " + s;
  }

  // 안드로이드/모바일 누적 접두사 중복 방지: event.results 전체를 0번부터 새로 조합
  function rebuildFromResults(results) {
    let fin = "";
    let lastFinSeg = "";
    let intr = "";
    for (let i = 0; i < results.length; i++) {
      const res = results[i];
      const seg = (res && res[0] && res[0].transcript) ? String(res[0].transcript).trim() : "";
      if (!seg) continue;
      if (res.isFinal) {
        if (!fin) {
          fin = seg;
        } else if (seg === lastFinSeg || fin === seg || fin.endsWith(" " + seg)) {
          // 동일 구간 중복 무시
        } else if (seg.startsWith(fin)) {
          // 안드로이드 크롬/네이버앱이 이전 확정 문장을 접두사로 포함한 누적 결과를 보낼 때 통째로 교체
          fin = seg;
        } else {
          fin = fin + " " + seg;
        }
        lastFinSeg = seg;
      } else {
        if (!intr) {
          intr = seg;
        } else if (seg.startsWith(intr)) {
          intr = seg;
        } else if (!intr.endsWith(seg)) {
          intr = intr + " " + seg;
        }
      }
    }
    // interim이 이미 final 전체를 접두사로 포함하고 있으면 중복 제거
    if (fin && intr) {
      if (intr === fin) {
        intr = "";
      } else if (intr.startsWith(fin)) {
        intr = intr.slice(fin.length).trim();
      }
    }
    return { finalText: fin.trim(), interimText: intr.trim() };
  }

  if (clearBtn) {
    clearBtn.addEventListener("click", function() {
      abortedByClear = true;
      if (recognition && isListening) {
        try { recognition.abort(); } catch (e) {}
        isListening = false;
      }
      baseText = "";
      latestFinal = "";
      latestInterim = "";
      const curTa = findQuestionTextarea();
      if (curTa) {
        setTextareaValue(curTa, "", true);
      }
      btn.classList.remove("listening");
      iconWrap.innerHTML = MIC_SVG;
      btnLabel.textContent = "🎤 실시간 음성 입력 시작";
      statusPill.textContent = "입력창 비움";
      statusPill.className = "status-pill";
      preview.className = "preview-bar";
      preview.textContent = "질문 입력창을 비웠습니다. 마이크를 눌러 새로 말씀하시거나 직접 입력해 주세요.";
      hadError = false;
      syncFrameHeight();
    });
  }

  if (!SpeechRec) {
    btn.classList.add("disabled");
    btn.disabled = true;
    btnLabel.textContent = "음성인식 미지원 브라우저";
    statusPill.textContent = "브라우저 안내";
    statusPill.className = "status-pill warn";
    preview.className = "preview-bar warn";
    preview.textContent = "현재 브라우저는 실시간 음성인식(Web Speech API)을 지원하지 않습니다. Chrome, Edge 또는 Android 브라우저를 이용하거나 아래 입력창에 직접 입력해 주세요.";
    syncFrameHeight();
    return;
  }

  let recognition = null;
  let isListening = false;
  let baseText = "";
  let latestFinal = "";
  let latestInterim = "";
  let hadError = false;
  let abortedByClear = false;

  function setIdleUI(doneMessage) {
    isListening = false;
    btn.classList.remove("listening");
    iconWrap.innerHTML = MIC_SVG;
    btnLabel.textContent = "🎤 실시간 음성 입력 시작";
    if (doneMessage) {
      statusPill.textContent = "✅ 입력창 반영 완료";
      statusPill.className = "status-pill done";
      preview.className = "preview-bar done";
      preview.textContent = doneMessage;
    } else if (!hadError) {
      statusPill.textContent = "⚡ 0초 지연 · 브라우저 실시간 음성인식";
      statusPill.className = "status-pill";
      preview.className = "preview-bar";
      preview.textContent = "마이크 버튼을 누르고 말씀하시면 아래 [질문 입력] 창에 실시간으로 자동 입력됩니다. (기존 글 뒤에 이어 붙여집니다)";
    }
    syncFrameHeight();
  }

  function setListeningUI() {
    isListening = true;
    hadError = false;
    abortedByClear = false;
    btn.classList.add("listening");
    iconWrap.innerHTML = STOP_SVG;
    btnLabel.textContent = "🔴 듣는 중... 말하는 즉시 입력됩니다 (클릭하여 중지)";
    statusPill.textContent = isMobile ? "● 모바일 실시간 인식 중" : "● 실시간 인식 중";
    statusPill.className = "status-pill live";
    preview.className = "preview-bar";
    preview.innerHTML = '<span class="preview-interim">말씀해 주세요... 음성이 실시간으로 인식됩니다.</span>';
    syncFrameHeight();
  }

  function startListening() {
    // 1) 음성인식 시작 시점에 기존 입력창 텍스트를 baseText에 1회만 저장
    const ta = findQuestionTextarea();
    baseText = ta ? ta.value.trimEnd() : "";
    latestFinal = "";
    latestInterim = "";
    abortedByClear = false;

    try {
      recognition = new SpeechRec();
      recognition.lang = "ko-KR";
      // 안드로이드/모바일 continuous 중복 버그 방지: 모바일은 continuous=false, 데스크톱은 true
      recognition.continuous = !isMobile;
      recognition.interimResults = true;
      recognition.maxAlternatives = 1;

      recognition.onstart = function() {
        setListeningUI();
      };

      recognition.onresult = function(event) {
        const rebuilt = rebuildFromResults(event.results);
        latestFinal = rebuilt.finalText;
        latestInterim = rebuilt.interimText;

        // 실시간 미리보기 영역 업데이트 (모바일·데스크톱 모두 0초 지연)
        preview.className = "preview-bar";
        preview.innerHTML = "";
        if (latestFinal) {
          const spF = document.createElement("span");
          spF.className = "preview-final";
          spF.textContent = latestFinal + (latestInterim ? " " : "");
          preview.appendChild(spF);
        }
        if (latestInterim) {
          const spI = document.createElement("span");
          spI.className = "preview-interim";
          spI.textContent = latestInterim;
          preview.appendChild(spI);
        }
        syncFrameHeight();

        // 항상 baseText + 조합된 음성텍스트로 통째로 덮어쓰기(Replace)하여 중복 원천 차단
        // 모바일에서는 확정(final) 시점 또는 종료 시점에 통째로 덮어써 중복 입력을 완전히 방지
        const spokenNow = isMobile
          ? latestFinal
          : [latestFinal, latestInterim].filter(Boolean).join(" ").trim();
        if (spokenNow) {
          const curTa = findQuestionTextarea();
          if (curTa) {
            setTextareaValue(curTa, joinSpeech(baseText, spokenNow), false);
          }
        }
      };

      recognition.onerror = function(event) {
        const code = event && event.error ? event.error : "unknown";
        if (code === "aborted") {
          abortedByClear = true;
          return;
        }
        hadError = true;
        let msg = "음성 인식 중 오류가 발생했습니다 (" + code + ").";
        if (code === "not-allowed" || code === "service-not-allowed") {
          msg = "마이크 사용 권한이 차단되었습니다. 브라우저 주소창 왼쪽의 마이크 권한을 '허용'으로 변경해 주세요.";
        } else if (code === "no-speech") {
          msg = "음성이 감지되지 않았습니다. 마이크 가까이에서 다시 말씀해 주세요.";
        } else if (code === "audio-capture") {
          msg = "마이크 장치를 찾을 수 없습니다. 마이크 연결 상태를 확인해 주세요.";
        }
        statusPill.textContent = "마이크 확인 필요";
        statusPill.className = "status-pill warn";
        preview.className = "preview-bar warn";
        preview.textContent = msg;
        syncFrameHeight();
      };

      recognition.onend = function() {
        if (abortedByClear) {
          abortedByClear = false;
          return;
        }
        const finalSpoken = [latestFinal, latestInterim].filter(Boolean).join(" ").trim();
        if (finalSpoken) {
          const curTa = findQuestionTextarea();
          if (curTa) {
            setTextareaValue(curTa, joinSpeech(baseText, finalSpoken), true);
          }
          setIdleUI("✅ 음성 입력 완료 — 아래 입력창을 확인·수정한 뒤 [✨ AI 답변 생성] 버튼을 눌러 전송하세요.");
        } else {
          setIdleUI("");
        }
      };

      recognition.start();
    } catch (err) {
      hadError = true;
      statusPill.textContent = "시작 실패";
      statusPill.className = "status-pill warn";
      preview.className = "preview-bar warn";
      preview.textContent = "실시간 음성인식을 시작할 수 없습니다. Chrome/Edge 브라우저에서 마이크 권한을 확인해 주세요.";
      setIdleUI("");
    }
  }

  function stopListening() {
    if (recognition && isListening) {
      try { recognition.stop(); } catch (e) {}
    }
  }

  btn.addEventListener("click", function() {
    if (isListening) {
      stopListening();
    } else {
      startListening();
    }
  });

  syncFrameHeight();
  window.addEventListener("resize", syncFrameHeight);
})();
</script>
</body>
</html>
        """,
        height=132,
    )


def ask_gemini_qa(
    question: str,
    api_key: str,
    context_text: str = "",
    use_hoegi_mode: Optional[bool] = None,
) -> Tuple[bool, str, str, str, str]:
    """
    질문을 Gemini AI에 전송하고 (ok, suggested_title, answer_markdown, used_model, error_msg)를 반환합니다.
    - use_hoegi_mode=False (기본 일반 모드): 순수 범용 시스템 프롬프트만 사용 (임대차·회기동 지시/데이터 완전 배제)
    - use_hoegi_mode=True (회기동 임대관리 연동 모드): 회기동 39가구 현황 데이터 + 전담 자산관리 시스템 프롬프트 사용
    """
    q = str(question or "").strip()
    if not q:
        return False, "", "", "", "질문 내용을 입력해 주세요."

    is_hoegi = bool(use_hoegi_mode) if use_hoegi_mode is not None else bool(str(context_text or "").strip())

    if is_hoegi and str(context_text or "").strip():
        system_instruction = HOEGI_SYSTEM_INSTRUCTION
        user_prompt = (
            f"{context_text}\n\n"
            "==================================================\n"
            f"[임대인 질문]\n{q}\n"
            "==================================================\n"
            "위 회기동 39가구 현황 데이터를 참고하여 정확하고 실무적인 전문가 리포트 형태로 답변해 주세요."
        )
    else:
        system_instruction = GENERAL_SYSTEM_INSTRUCTION
        user_prompt = f"[사용자 질문]\n{q}"

    ok, raw_text, used_model, err_msg = _call_gemini_with_fallback(
        api_key=api_key,
        contents=user_prompt,
        system_instruction=system_instruction,
        temperature=0.35 if not is_hoegi else 0.25,
    )
    if not ok:
        return False, "", "", used_model, err_msg

    suggested_title, answer_md = _parse_title_and_answer(raw_text, q)
    return True, suggested_title, answer_md, used_model, ""


# ==============================================================================
# 3. 복사 · A4 인쇄 · TXT/MD 다운로드 유틸리티
# ==============================================================================
def _build_export_text(
    title: str,
    saved_at: str,
    question: str,
    answer: str,
    used_data: str,
    as_markdown: bool = False,
) -> str:
    mode_label = "회기동 임대관리 연동" if used_data == "예" else "일반 AI 질의"
    if as_markdown:
        return (
            f"# {title}\n\n"
            f"- **작성/저장일시**: {saved_at}\n"
            f"- **질의 모드**: {mode_label}\n\n"
            f"## 질문 내용\n\n{question}\n\n"
            f"---\n\n"
            f"## 제미나이 AI 답변\n\n{answer}\n"
        )
    return (
        f"[제미나이 AI 질의응답 · {mode_label}]\n"
        f"제목: {title}\n"
        f"일시: {saved_at}\n"
        f"질의 모드: {mode_label}\n"
        f"{'=' * 60}\n"
        f"[질문 내용]\n{question}\n\n"
        f"{'-' * 60}\n"
        f"[제미나이 AI 답변]\n{answer}\n"
    )


def _markdown_to_simple_print_html(md_text: str) -> str:
    """A4 인쇄 팝업용 경량 마크다운 → HTML 변환기 (표·제목·목록·굵은글씨 지원)."""
    lines = str(md_text or "").splitlines()
    out: List[str] = []
    in_ul = False
    in_table = False

    def _inline(s: str) -> str:
        esc = html_lib.escape(s)
        esc = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc)
        esc = re.sub(r"`([^`]+)`", r"<code>\1</code>", esc)
        return esc

    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()

        # 마크다운 테이블 처리
        if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2:
            if in_ul:
                out.append("</ul>")
                in_ul = False
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            is_sep = all(re.match(r"^:?-{2,}:?$", c.replace(" ", "")) for c in cells if c != "")
            if not in_table:
                out.append("<table><thead><tr>" + "".join(f"<th>{_inline(c)}</th>" for c in cells) + "</tr></thead><tbody>")
                in_table = True
            elif not is_sep:
                out.append("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in cells) + "</tr>")
            i += 1
            continue
        elif in_table:
            out.append("</tbody></table>")
            in_table = False

        if not stripped:
            if in_ul:
                out.append("</ul>")
                in_ul = False
            i += 1
            continue

        if re.match(r"^-{3,}$", stripped):
            if in_ul:
                out.append("</ul>")
                in_ul = False
            out.append("<hr/>")
            i += 1
            continue

        hm = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if hm:
            if in_ul:
                out.append("</ul>")
                in_ul = False
            lvl = min(len(hm.group(1)) + 1, 4)
            out.append(f"<h{lvl}>{_inline(hm.group(2))}</h{lvl}>")
            i += 1
            continue

        lm = re.match(r"^[-*•]\s+(.+)$", stripped)
        if lm:
            if not in_ul:
                out.append("<ul>")
                in_ul = True
            out.append(f"<li>{_inline(lm.group(1))}</li>")
            i += 1
            continue

        if in_ul:
            out.append("</ul>")
            in_ul = False
        out.append(f"<p>{_inline(stripped)}</p>")
        i += 1

    if in_ul:
        out.append("</ul>")
    if in_table:
        out.append("</tbody></table>")
    return "\n".join(out)


def _render_copy_and_print_buttons(
    title: str,
    saved_at: str,
    question: str,
    answer: str,
    used_data: str,
    uid: str,
) -> None:
    plain_payload = _build_export_text(title, saved_at, question, answer, used_data, as_markdown=False)
    body_html = _markdown_to_simple_print_html(answer)
    mode_label = "회기동 임대관리 연동" if used_data == "예" else "일반 AI 질의"
    eyebrow_txt = (
        "HOEGI ASSET MANAGEMENT · GEMINI AI REPORT"
        if used_data == "예"
        else "GEMINI AI REPORT"
    )
    print_doc = f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8"/>
<title>{html_lib.escape(title)} - 제미나이 AI 리포트</title>
<style>
  @page {{ size: A4; margin: 16mm 15mm; }}
  body {{
    font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', 'Noto Sans KR', sans-serif;
    color: #0F172A; line-height: 1.65; font-size: 10.5pt; margin: 0; padding: 12px 18px;
  }}
  .doc-head {{
    border-bottom: 2px solid #0F2942; padding-bottom: 10px; margin-bottom: 14px;
  }}
  .eyebrow {{ font-size: 8.5pt; font-weight: 700; color: #B48A20; letter-spacing: 0.08em; }}
  h1 {{ font-size: 15pt; margin: 4px 0 6px 0; color: #0F2942; }}
  .meta {{ font-size: 9pt; color: #475569; }}
  .q-box {{
    background: #F8FAFC; border: 1px solid #CBD5E1; border-left: 3.5px solid #1E3A8A;
    border-radius: 6px; padding: 10px 12px; margin-bottom: 16px; white-space: pre-wrap;
  }}
  .q-lbl {{ font-size: 8.5pt; font-weight: 800; color: #1E3A8A; margin-bottom: 4px; }}
  h2, h3, h4 {{ color: #0F2942; margin: 12px 0 6px 0; }}
  p {{ margin: 5px 0; }}
  ul {{ margin: 5px 0 8px 18px; padding: 0; }}
  li {{ margin: 3px 0; }}
  table {{ width: 100%; border-collapse: collapse; margin: 10px 0; font-size: 9.5pt; }}
  th, td {{ border: 1px solid #CBD5E1; padding: 6px 8px; text-align: left; }}
  th {{ background: #EFF6FF; font-weight: 700; color: #0F2942; }}
  code {{ background: #F1F5F9; padding: 1px 4px; border-radius: 4px; font-size: 9.2pt; }}
  hr {{ border: none; border-top: 1px solid #E2E8F0; margin: 12px 0; }}
</style>
</head>
<body>
  <div class="doc-head">
    <div class="eyebrow">{eyebrow_txt}</div>
    <h1>{html_lib.escape(title)}</h1>
    <div class="meta">작성일시: {html_lib.escape(saved_at)} · 모드: {html_lib.escape(mode_label)}</div>
  </div>
  <div class="q-box"><div class="q-lbl">질문 내용</div>{html_lib.escape(question)}</div>
  <div class="ans-body">{body_html}</div>
</body>
</html>"""

    js_plain = json.dumps(plain_payload, ensure_ascii=False)
    js_print = json.dumps(print_doc, ensure_ascii=False)
    safe_uid = re.sub(r"[^A-Za-z0-9_]", "_", uid)

    components.html(
        f"""
        <style>
          html, body {{ margin: 0; padding: 0; background: transparent; overflow: hidden; }}
          * {{ box-sizing: border-box; }}
        </style>
        <div style="display:flex; gap:6px; justify-content:stretch; align-items:center; width:100%; padding:2px 1px; font-family:'Pretendard','Noto Sans KR',sans-serif;">
          <button id="cp_{safe_uid}" style="
            flex:1; min-width:0; height:36px; border-radius:8px; border:1px solid #CBD5E1; background:#FFFFFF;
            color:#1E293B; font-size:12px; font-weight:700; cursor:pointer; padding:0 6px;
            transition:all 0.15s ease; white-space:nowrap;">
            📋 복사
          </button>
          <button id="pr_{safe_uid}" style="
            flex:1.15; min-width:0; height:36px; border-radius:8px; border:1px solid #CBD5E1; background:#F8FAFC;
            color:#0F2942; font-size:12px; font-weight:700; cursor:pointer; padding:0 6px;
            transition:all 0.15s ease; white-space:nowrap;">
            🖨️ A4 인쇄
          </button>
        </div>
        <script>
          (function() {{
            const txt = {js_plain};
            const htmlDoc = {js_print};
            const cpBtn = document.getElementById("cp_{safe_uid}");
            const prBtn = document.getElementById("pr_{safe_uid}");
            if (cpBtn) {{
              cpBtn.addEventListener("click", async function() {{
                try {{
                  await navigator.clipboard.writeText(txt);
                  cpBtn.innerText = "✓ 복사됨";
                  cpBtn.style.background = "#ECFDF5";
                  cpBtn.style.borderColor = "#34D399";
                  cpBtn.style.color = "#065F46";
                }} catch (e) {{
                  const ta = document.createElement("textarea");
                  ta.value = txt;
                  document.body.appendChild(ta);
                  ta.select();
                  document.execCommand("copy");
                  document.body.removeChild(ta);
                  cpBtn.innerText = "✓ 복사됨";
                }}
                setTimeout(() => {{
                  cpBtn.innerText = "📋 복사";
                  cpBtn.style.background = "#FFFFFF";
                  cpBtn.style.borderColor = "#CBD5E1";
                  cpBtn.style.color = "#1E293B";
                }}, 1800);
              }});
            }}
            if (prBtn) {{
              prBtn.addEventListener("click", function() {{
                const w = window.open("", "_blank", "width=900,height=720");
                if (w) {{
                  w.document.open();
                  w.document.write(htmlDoc);
                  w.document.close();
                  w.focus();
                  setTimeout(() => {{ w.print(); }}, 250);
                }}
              }});
            }}
          }})();
        </script>
        """,
        height=44,
    )


def _render_report_card(
    title: str,
    saved_at: str,
    question: str,
    answer: str,
    used_data: str,
    uid: str,
    model_name: str = "",
) -> None:
    """전문가 리포트 전체 폭 카드 (마크다운 표·글머리표 완벽 렌더링 + 복사/인쇄/TXT/MD 버튼)."""
    safe_file = re.sub(r"[^0-9A-Za-z가-힣_\-]", "_", title)[:36] or "AI_질의응답"
    date_tag = (saved_at[:10] if saved_at else datetime.date.today().isoformat()).replace("-", "")
    txt_bytes = _build_export_text(title, saved_at, question, answer, used_data, as_markdown=False).encode("utf-8-sig")
    md_bytes = _build_export_text(title, saved_at, question, answer, used_data, as_markdown=True).encode("utf-8-sig")

    with st.container(border=True):
        top_l, top_r1, top_r2, top_r3 = st.columns([1.95, 1.55, 0.55, 0.55])
        with top_l:
            data_badge = (
                '<span style="background:#ECFDF5;color:#065F46;border:1px solid #6EE7B7;'
                'border-radius:999px;padding:2px 9px;font-size:0.74rem;font-weight:800;">회기동 임대관리 연동</span>'
                if used_data == "예"
                else '<span style="background:#EFF6FF;color:#1E3A8A;border:1px solid #BFDBFE;'
                'border-radius:999px;padding:2px 9px;font-size:0.74rem;font-weight:800;">일반 AI 질의</span>'
            )
            model_pill = (
                f'<span style="color:#334155;font-size:0.78rem;font-weight:600;margin-left:6px;">· {html_lib.escape(model_name)}</span>'
                if model_name
                else ""
            )
            st.markdown(
                f'<div style="padding:2px 0 4px 0;">'
                f'<div style="font-size:1.15rem;font-weight:800;color:#0F2942;line-height:1.35;margin-bottom:5px;">'
                f'{html_lib.escape(title)}</div>'
                f'<div style="display:flex;align-items:center;flex-wrap:wrap;gap:6px;">'
                f'{data_badge}'
                f'<span style="font-size:0.8rem;color:#334155;font-weight:600;">{html_lib.escape(saved_at)}</span>'
                f'{model_pill}'
                f'</div></div>',
                unsafe_allow_html=True,
            )
        with top_r1:
            _render_copy_and_print_buttons(title, saved_at, question, answer, used_data, uid)
        with top_r2:
            st.download_button(
                "TXT",
                data=txt_bytes,
                file_name=f"{date_tag}_{safe_file}.txt",
                mime="text/plain; charset=utf-8",
                use_container_width=True,
                key=f"dl_txt_{uid}",
            )
        with top_r3:
            st.download_button(
                "MD",
                data=md_bytes,
                file_name=f"{date_tag}_{safe_file}.md",
                mime="text/markdown; charset=utf-8",
                use_container_width=True,
                key=f"dl_md_{uid}",
            )

        st.markdown(
            f'<div style="background:#F8FAFC;border:1px solid #E2E8F0;border-left:3.5px solid #1E3A8A;'
            f'border-radius:8px;padding:10px 14px;margin:8px 0 14px 0;">'
            f'<div style="font-size:0.75rem;font-weight:800;color:#1E3A8A;margin-bottom:4px;">질문 내용</div>'
            f'<div style="font-size:0.93rem;font-weight:600;color:#0F172A;white-space:pre-wrap;line-height:1.55;">'
            f'{html_lib.escape(question)}</div></div>',
            unsafe_allow_html=True,
        )

        st.markdown(
            '<div style="font-size:0.78rem;font-weight:800;color:#0F766E;letter-spacing:0.04em;'
            'text-transform:uppercase;margin-bottom:6px;">GEMINI AI 전문가 답변</div>',
            unsafe_allow_html=True,
        )
        st.markdown(answer)


# ==============================================================================
# 4. 전체화면 '✨ 제미나이 AI 질의응답' 페이지 렌더러
# ==============================================================================
def render_ai_qa_page(
    units: List[Dict[str, Any]],
    metrics: Dict[str, Any],
    sel_year: int,
    sel_month: int,
    active_script_url: str,
    clear_caches_fn: Optional[Callable[[], None]] = None,
) -> None:
    st.markdown(
        '<div class="page-sec-bar">'
        '<span class="page-sec-title">✨ 제미나이 AI 질의응답</span>'
        '<span class="page-sec-sub">일반 AI 질의(법률·인문·건강·IT·시사) · 회기동 39가구 데이터 연동 · 마이크 음성 질문 · 구글 시트 누적 보관</span>'
        '</div>',
        unsafe_allow_html=True,
    )

    flash = st.session_state.pop("ai_qa_flash", "")
    if flash:
        st.success(flash)

    # API 키 상태 점검 (미설정 시에도 앱이 죽지 않고 즉시 임시/영구 입력 지원)
    api_key = kakao_mod.get_gemini_api_key()
    if not api_key:
        st.warning(
            "GEMINI_API_KEY가 아직 Streamlit Secrets 또는 앱 설정에 등록되지 않았습니다. "
            "아래에서 API 키를 입력·저장하면 즉시 AI 질의응답을 이용할 수 있습니다."
        )
        with st.expander("Gemini API 키 입력 / 저장", expanded=True):
            inp_key = st.text_input(
                "GEMINI_API_KEY",
                type="password",
                placeholder="AIza... 또는 AQ...",
                key="ai_qa_key_input",
            )
            kc1, kc2 = st.columns(2)
            with kc1:
                if st.button("이번 세션에 적용", use_container_width=True, key="ai_qa_key_sess"):
                    if inp_key.strip():
                        st.session_state["temp_gemini_api_key"] = inp_key.strip()
                        st.session_state["ai_qa_flash"] = "이번 세션에 Gemini API 키를 적용했습니다."
                        st.rerun()
            with kc2:
                if st.button("앱 설정에 저장", type="primary", use_container_width=True, key="ai_qa_key_save"):
                    if inp_key.strip():
                        db.set_setting("gemini_api_key", inp_key.strip())
                        st.session_state["temp_gemini_api_key"] = inp_key.strip()
                        st.session_state["ai_qa_flash"] = "Gemini API 키를 앱 설정에 저장했습니다."
                        st.rerun()

    # 누적 저장된 질의응답 목록 불러오기 (최신순)
    saved_records = db.list_ai_qa_records()
    rec_by_id: Dict[str, Dict[str, Any]] = {
        str(r.get("record_id") or ""): r for r in saved_records if r.get("record_id")
    }
    ordered_ids = [str(r.get("record_id") or "") for r in saved_records if r.get("record_id")]
    select_options = [NEW_MODE_TOKEN] + ordered_ids

    # 위젯 생성 전 세션 상태 선반영 (위젯 키 충돌 없이 드롭다운·입력창·저장제목 안전 초기화)
    pending_sel = st.session_state.pop("ai_qa_pending_select", None)
    if pending_sel is not None:
        st.session_state["ai_qa_history_select"] = (
            pending_sel if pending_sel in select_options else NEW_MODE_TOKEN
        )
    if (
        "ai_qa_history_select" not in st.session_state
        or st.session_state["ai_qa_history_select"] not in select_options
    ):
        st.session_state["ai_qa_history_select"] = NEW_MODE_TOKEN

    pending_q = st.session_state.pop("ai_qa_pending_question", None)
    if pending_q is not None:
        st.session_state["ai_qa_question_input"] = str(pending_q)
    elif "ai_qa_question_input" not in st.session_state:
        st.session_state["ai_qa_question_input"] = ""

    pending_save_title = st.session_state.pop("ai_qa_pending_save_title", None)
    if pending_save_title is not None:
        if pending_save_title == "__CLEAR__":
            st.session_state.pop("ai_qa_save_title_input", None)
        else:
            st.session_state["ai_qa_save_title_input"] = str(pending_save_title)

    # 콜백 함수 (on_click에서 실행되므로 위젯 키를 오류·무시 없이 즉시 초기화 가능)
    def _cb_reset_new_qa() -> None:
        st.session_state["ai_qa_history_select"] = NEW_MODE_TOKEN
        st.session_state["ai_qa_selected_id"] = NEW_MODE_TOKEN
        st.session_state["ai_qa_question_input"] = ""
        st.session_state.pop("ai_qa_draft", None)
        st.session_state.pop("ai_qa_save_title_input", None)
        st.session_state.pop("ai_qa_last_error", None)

    def _cb_apply_example(sample_q: str) -> None:
        st.session_state["ai_qa_question_input"] = sample_q
        st.session_state["ai_qa_history_select"] = NEW_MODE_TOKEN
        st.session_state["ai_qa_selected_id"] = NEW_MODE_TOKEN
        st.session_state.pop("ai_qa_last_error", None)

    def _cb_reask_saved(saved_q: str) -> None:
        st.session_state["ai_qa_question_input"] = saved_q
        st.session_state["ai_qa_history_select"] = NEW_MODE_TOKEN
        st.session_state["ai_qa_selected_id"] = NEW_MODE_TOKEN
        st.session_state.pop("ai_qa_draft", None)
        st.session_state.pop("ai_qa_last_error", None)

    def _cb_delete_selected_qa() -> None:
        target_id = str(st.session_state.get("ai_qa_history_select") or NEW_MODE_TOKEN)
        if target_id == NEW_MODE_TOKEN:
            return
        db.delete_ai_qa_record(target_id)
        sheet_msg = ""
        if active_script_url:
            ok_d, msg_d = sync_mod.delete_ai_qa_from_sheet(active_script_url, target_id)
            sheet_msg = f" ({msg_d})" if ok_d else f" (로컬 삭제 완료 · {msg_d})"
        st.cache_data.clear()
        if clear_caches_fn:
            clear_caches_fn()
        st.session_state["ai_qa_history_select"] = NEW_MODE_TOKEN
        st.session_state["ai_qa_selected_id"] = NEW_MODE_TOKEN
        st.session_state.pop("ai_qa_last_error", None)
        st.session_state["ai_qa_flash"] = f"선택한 질의응답 기록을 삭제했습니다.{sheet_msg}"

    def _fmt_option(opt_id: str) -> str:
        if opt_id == NEW_MODE_TOKEN:
            return f"— 새 질의응답 작성 — (누적 보관 {len(ordered_ids)}건)"
        r = rec_by_id.get(opt_id, {})
        dt_part = str(r.get("saved_at") or "")[:10] or "날짜없음"
        ttl = str(r.get("title") or "제목 없음").strip()
        return f"[{dt_part}] {ttl}"

    # 상단 누적 이력 드롭다운 바
    with st.container(border=True):
        st.markdown(
            '<div style="font-size:0.82rem;font-weight:800;color:#0F2942;margin-bottom:6px;">'
            '📚 저장된 질의응답 이력 (구글 시트 AI질의응답 탭 연동 · 최신순)</div>',
            unsafe_allow_html=True,
        )
        bar_c1, bar_c2, bar_c3 = st.columns([2.35, 1.15, 0.58])
        with bar_c1:
            cur_sel = st.selectbox(
                "저장된 질의응답 선택",
                options=select_options,
                format_func=_fmt_option,
                label_visibility="collapsed",
                key="ai_qa_history_select",
            )
            st.session_state["ai_qa_selected_id"] = cur_sel
        with bar_c2:
            st.button(
                "+ 새 질의응답",
                type="primary" if cur_sel != NEW_MODE_TOKEN else "secondary",
                use_container_width=True,
                key="ai_qa_new_btn",
                on_click=_cb_reset_new_qa,
            )
        with bar_c3:
            st.button(
                "삭제",
                disabled=(cur_sel == NEW_MODE_TOKEN),
                use_container_width=True,
                key="ai_qa_del_btn",
                on_click=_cb_delete_selected_qa,
            )

    # ==========================================================================
    # 상시 표시 영역: 질문 입력창 · 실시간 마이크 · ✨ AI 답변 생성 (과거 이력 선택 시에도 숨김 없음)
    # ==========================================================================
    with st.container(border=True):
        # 1) AI 모드 선택 (기본값 False = 순수 일반 모드, 체크 시 회기동 39가구 연동 모드)
        mode_c1, mode_c2 = st.columns([1.85, 1.0])
        with mode_c1:
            use_39_data = st.checkbox(
                "현재 회기동 39가구 데이터 참고하여 답변 (보증금·만기·진행현황·수리내역 연동)",
                value=False,
                key="ai_qa_use_data",
            )
        with mode_c2:
            if use_39_data:
                st.markdown(
                    '<div style="text-align:right;padding-top:4px;">'
                    '<span style="background:#ECFDF5;color:#065F46;border:1px solid #6EE7B7;'
                    'border-radius:999px;padding:3px 10px;font-size:0.76rem;font-weight:800;">'
                    '● 회기동 임대관리 연동 모드</span></div>',
                    unsafe_allow_html=True,
                )
            else:
                st.markdown(
                    '<div style="text-align:right;padding-top:4px;">'
                    '<span style="background:#EFF6FF;color:#1E3A8A;border:1px solid #BFDBFE;'
                    'border-radius:999px;padding:3px 10px;font-size:0.76rem;font-weight:800;">'
                    '● 일반 AI 질의 모드 (모든 주제 자유 질문)</span></div>',
                    unsafe_allow_html=True,
                )

        # 2) 브라우저 내장 Web Speech API 실시간 음성인식 (0초 지연 · 말하는 즉시 아래 입력창에 반영)
        st.markdown(
            '<div style="border-top:1px dashed #E2E8F0;margin:6px 0 8px 0;"></div>',
            unsafe_allow_html=True,
        )
        _render_realtime_voice_widget()

        st.markdown(
            '<div style="font-size:0.88rem;font-weight:800;color:#0F2942;margin:4px 0 6px 0;">'
            '질문 입력</div>',
            unsafe_allow_html=True,
        )

        # 모드별 빠른 예시 질문 칩 (on_click 콜백으로 즉시 채움 + 새 질의 모드로 전환)
        qp1, qp2, qp3 = st.columns(3)
        if use_39_data:
            with qp1:
                st.button(
                    "예시) 묵시적 갱신 vs 합의 연장",
                    use_container_width=True,
                    key="qa_ex_h1",
                    on_click=_cb_apply_example,
                    args=(
                        "주택임대차보호법상 묵시적 갱신과 약식 문자 합의 연장의 법적 차이점(해지 통보 효력, "
                        "계약갱신청구권 사용 여부, 임대차신고 의무)을 표로 정리하고 임대인 주의사항을 알려줘.",
                    ),
                )
            with qp2:
                st.button(
                    "예시) 만기 임박 호실 우선 대응",
                    use_container_width=True,
                    key="qa_ex_h2",
                    on_click=_cb_apply_example,
                    args=(
                        "현재 회기동 39가구 데이터를 기준으로 만기가 임박하거나 확인이 필요한 호실의 우선순위를 정리하고, "
                        "임차인에게 보낼 재계약 협의 안내 문자 초안을 작성해 줘.",
                    ),
                )
            with qp3:
                st.button(
                    "예시) 원상복구·퇴실 정산 특약",
                    use_container_width=True,
                    key="qa_ex_h3",
                    on_click=_cb_apply_example,
                    args=(
                        "다가구 원룸/투룸 임대차 계약서에 꼭 넣어야 할 퇴실 청소비, 원상복구 범위, 중도퇴실 중개보수, "
                        "반려동물·흡연 금지 특약 문구를 실무용으로 정리해 줘.",
                    ),
                )
            ph_text = (
                "회기동 39가구 현황과 연계해 질문하세요 (예: B동 406호 연장 조건 검토, "
                "임대차신고 미완료 호실 대응 방안, 수리비 세무 처리 기준 등)"
            )
        else:
            with qp1:
                st.button(
                    "예시) 헌법상 사유재산권과 한계",
                    use_container_width=True,
                    key="qa_ex_g1",
                    on_click=_cb_apply_example,
                    args=(
                        "대한민국 헌법 제23조 사유재산권의 보장과 공공복리에 의한 제한 요건, "
                        "정당한 보상의 원칙을 핵심 개념 중심으로 알기 쉽게 정리해 줘.",
                    ),
                )
            with qp2:
                st.button(
                    "예시) 중장년 건강·혈압 관리",
                    use_container_width=True,
                    key="qa_ex_g2",
                    on_click=_cb_apply_example,
                    args=(
                        "혈압과 혈당을 함께 안정적으로 관리하기 위한 식단·운동·수면 실천 수칙을 "
                        "하루 루틴 표로 알기 쉽게 정리해 줘.",
                    ),
                )
            with qp3:
                st.button(
                    "예시) 최신 AI 도구 활용법",
                    use_container_width=True,
                    key="qa_ex_g3",
                    on_click=_cb_apply_example,
                    args=(
                        "일상 업무에서 생성형 AI를 활용해 문서 요약, 일정 정리, 이메일 작성을 "
                        "효율적으로 자동화하는 핵심 팁을 알려줘.",
                    ),
                )
            ph_text = (
                "일반 Gemini처럼 무엇이든 자유롭게 질문하세요 (법률·역사·건강·IT·경제·생활 등 / "
                "위 체크박스를 선택하면 회기동 39가구 데이터와 연동해 답변합니다)"
            )

        question_text = st.text_area(
            "질문 내용",
            height=125,
            placeholder=ph_text,
            label_visibility="collapsed",
            key="ai_qa_question_input",
        )

        act_l, act_r = st.columns([1.8, 1.0])
        with act_l:
            st.caption(
                "회기동 39가구 데이터 연동이 켜져 있습니다."
                if use_39_data
                else "일반 AI 질의 모드입니다. 임대관리 데이터 없이 모든 주제에 객관적으로 답변합니다."
            )
        with act_r:
            ask_clicked = st.button(
                "✨ AI 답변 생성",
                type="primary",
                use_container_width=True,
                key="ai_qa_generate_btn",
            )

    if ask_clicked:
        st.session_state.pop("ai_qa_last_error", None)
        q_clean = str(question_text or "").strip()
        if not q_clean:
            st.warning("질문 내용을 먼저 입력해 주세요.")
        elif not api_key:
            err_no_key = "GEMINI_API_KEY가 설정되어 있지 않습니다. 상단에서 API 키를 입력·저장한 뒤 다시 시도해 주세요."
            st.session_state["ai_qa_last_error"] = err_no_key
            st.error(err_no_key)
        else:
            try:
                ctx = (
                    build_hoegi_context_summary(units, metrics, sel_year, sel_month)
                    if use_39_data
                    else ""
                )
                with st.spinner("제미나이 AI가 답변을 작성 중입니다..."):
                    ok, sug_title, ans_md, used_model, err_msg = ask_gemini_qa(
                        question=q_clean,
                        api_key=api_key,
                        context_text=ctx,
                        use_hoegi_mode=use_39_data,
                    )
            except Exception as call_exc:
                ok = False
                sug_title, ans_md, used_model = "", "", ""
                err_msg = f"제미나이 AI 호출 중 오류가 발생했습니다: {call_exc}"

            if not ok or not str(ans_md or "").strip():
                final_err = err_msg or "제미나이 AI 응답이 비어 있습니다. 잠시 후 다시 시도해 주세요."
                st.session_state["ai_qa_last_error"] = final_err
                st.error(final_err)
            else:
                now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                st.session_state["ai_qa_draft"] = {
                    "question": q_clean,
                    "answer": ans_md,
                    "suggested_title": sug_title,
                    "used_data": "예" if use_39_data else "아니오",
                    "generated_at": now_str,
                    "model_name": used_model,
                }
                st.session_state["ai_qa_pending_select"] = NEW_MODE_TOKEN
                st.session_state["ai_qa_pending_save_title"] = sug_title
                st.rerun()
    else:
        last_err_msg = st.session_state.get("ai_qa_last_error", "")
        if last_err_msg:
            st.error(last_err_msg)

    # ==========================================================================
    # 하단 출력 영역: (A) 드롭다운에서 선택한 과거 저장 기록 열람  OR  (B) 방금 생성된 AI 답변 + 저장 박스
    # ==========================================================================
    if cur_sel != NEW_MODE_TOKEN and cur_sel in rec_by_id:
        rec = rec_by_id[cur_sel]
        st.markdown(
            '<div style="display:flex;align-items:center;gap:8px;margin:4px 0 6px 2px;">'
            '<span style="background:#EFF6FF;color:#1E3A8A;border:1px solid #BFDBFE;'
            'border-radius:999px;padding:3px 11px;font-size:0.78rem;font-weight:800;">📚 저장된 질의응답 열람 중</span>'
            '<span style="font-size:0.82rem;color:#334155;font-weight:600;">위 입력창에서 바로 새 질문을 작성하거나 [+ 새 질의응답] 버튼으로 초기화할 수 있습니다.</span>'
            '</div>',
            unsafe_allow_html=True,
        )
        _render_report_card(
            title=str(rec.get("title") or "제목 없음"),
            saved_at=str(rec.get("saved_at") or ""),
            question=str(rec.get("question") or ""),
            answer=str(rec.get("answer") or ""),
            used_data=str(rec.get("used_data") or "아니오"),
            uid=f"saved_{cur_sel}",
        )

        # 저장된 기록 제목 수정 또는 이 질문으로 재질문하기 보조 바
        with st.expander("제목 수정 또는 이 질문으로 다시 물어보기", expanded=False):
            ed_c1, ed_c2, ed_c3 = st.columns([2.2, 0.9, 1.0])
            with ed_c1:
                edited_title = st.text_input(
                    "제목 수정",
                    value=str(rec.get("title") or ""),
                    key=f"ai_qa_edit_title_{cur_sel}",
                )
            with ed_c2:
                st.markdown("<div style='height:26px;'></div>", unsafe_allow_html=True)
                if st.button("제목 변경 저장", use_container_width=True, key=f"ai_qa_save_title_{cur_sel}"):
                    new_t = edited_title.strip() or "제목 없음"
                    updated_rec = db.upsert_ai_qa_record(
                        {
                            "record_id": cur_sel,
                            "saved_at": rec.get("saved_at", ""),
                            "title": new_t,
                            "question": rec.get("question", ""),
                            "answer": rec.get("answer", ""),
                            "used_data": rec.get("used_data", "아니오"),
                        }
                    )
                    if active_script_url:
                        sync_mod.push_ai_qa_records_to_sheet(active_script_url, [updated_rec])
                    st.cache_data.clear()
                    if clear_caches_fn:
                        clear_caches_fn()
                    st.session_state["ai_qa_flash"] = f"제목을 '{new_t}'(으)로 수정했습니다."
                    st.rerun()
            with ed_c3:
                st.markdown("<div style='height:26px;'></div>", unsafe_allow_html=True)
                st.button(
                    "이 질문으로 재질문",
                    use_container_width=True,
                    key=f"ai_qa_reask_{cur_sel}",
                    on_click=_cb_reask_saved,
                    args=(str(rec.get("question") or ""),),
                )

    else:
        # 생성된 AI 답변 리포트 + 제목 지정 누적 저장 영역
        draft = st.session_state.get("ai_qa_draft")
        if isinstance(draft, dict) and draft.get("answer"):
            _render_report_card(
                title=str(draft.get("suggested_title") or "AI 답변 결과"),
                saved_at=str(draft.get("generated_at") or ""),
                question=str(draft.get("question") or ""),
                answer=str(draft.get("answer") or ""),
                used_data=str(draft.get("used_data") or "아니오"),
                uid="draft_current",
                model_name=str(draft.get("model_name") or ""),
            )

            # 바로 아래 제목 지정 누적 저장 박스
            with st.container(border=True):
                st.markdown(
                    '<div style="font-size:0.9rem;font-weight:800;color:#0F2942;margin-bottom:6px;">'
                    '💾 제목 지정 누적 저장 (구글 시트 AI질의응답 탭 자동 동기화)</div>',
                    unsafe_allow_html=True,
                )
                sv_c1, sv_c2 = st.columns([2.3, 1.0])
                with sv_c1:
                    if "ai_qa_save_title_input" not in st.session_state:
                        st.session_state["ai_qa_save_title_input"] = str(draft.get("suggested_title") or "")
                    save_title = st.text_input(
                        "저장 제목 (AI 자동 추천 · 자유롭게 수정 가능)",
                        key="ai_qa_save_title_input",
                    )
                with sv_c2:
                    st.markdown("<div style='height:26px;'></div>", unsafe_allow_html=True)
                    if st.button(
                        "💾 이 제목으로 누적 저장",
                        type="primary",
                        use_container_width=True,
                        key="ai_qa_commit_save_btn",
                    ):
                        final_title = str(save_title or "").strip() or _fallback_title(draft.get("question", ""))
                        saved_rec = db.upsert_ai_qa_record(
                            {
                                "saved_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                                "title": final_title,
                                "question": draft.get("question", ""),
                                "answer": draft.get("answer", ""),
                                "used_data": draft.get("used_data", "아니오"),
                            }
                        )
                        sheet_note = ""
                        if active_script_url:
                            with st.spinner("구글 시트 'AI질의응답' 탭에 저장 중..."):
                                ok_s, msg_s = sync_mod.push_ai_qa_records_to_sheet(
                                    active_script_url, [saved_rec]
                                )
                            sheet_note = f" · {msg_s}" if ok_s else f" (로컬 저장 완료 · {msg_s})"
                        st.cache_data.clear()
                        if clear_caches_fn:
                            clear_caches_fn()
                        st.session_state.pop("ai_qa_draft", None)
                        st.session_state["ai_qa_pending_save_title"] = "__CLEAR__"
                        st.session_state["ai_qa_pending_select"] = str(
                            saved_rec.get("record_id") or NEW_MODE_TOKEN
                        )
                        st.session_state["ai_qa_flash"] = f"'{final_title}' 제목으로 누적 저장 완료!{sheet_note}"
                        st.rerun()
