import datetime
import io
import json
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import requests

import core_db as db


CSV_COLUMNS = [
    "호실",
    "임차인명",
    "연락처",
    "보증금",
    "월세",
    "관리비",
    "계약시작일",
    "계약만기일",
    "주택임대차신고여부",
    "당월수납상태",
    "비고(민원·수선이력)",
    "입주상태",
    "당월수납일",
    "안내발송일",
    "동",
    "호수",
    "기준년월",
    "contract_id",
]


APPS_SCRIPT_CODE = r"""/**
 * =====================================================================
 * 회기동 다가구주택 39가구 임대관리 — Google Apps Script 양방향 동기화 서버
 * =====================================================================
 * [설치 방법]
 * 1. 구글 시트 상단 메뉴 [확장 프로그램] → [Apps Script] 클릭
 * 2. 기존 코드를 모두 지우고 아래 코드를 그대로 붙여넣은 뒤 저장(Ctrl+S)
 * 3. 우측 상단 [배포] → [새 배포] → 유형: [웹 앱]
 *    - 실행 주체: [나]
 *    - 액세스 권한: [모든 사용자]
 * 4. 발급된 웹 앱 URL(https://script.google.com/macros/s/.../exec)을 복사해
 *    임대관리 앱의 [설정/연동 안내] 탭 또는 Streamlit Secrets에 입력!
 */

const SHEET_CONTRACTS = "임대현황_39가구";
const SHEET_PAYMENTS  = "월별수납이력";
const SHEET_REPAIRS   = "수리보수이력";
const SHEET_SCHEDULES = "일정관리";

function jsonOut(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function normalizeCell(val) {
  if (val === null || val === undefined) return "";
  if (val instanceof Date) {
    return Utilities.formatDate(val, "Asia/Seoul", "yyyy-MM-dd");
  }
  return String(val);
}

function readSheetObjects(ss, sheetName) {
  const sh = ss.getSheetByName(sheetName);
  if (!sh) return [];
  const lastRow = sh.getLastRow();
  const lastCol = sh.getLastColumn();
  if (lastRow < 2 || lastCol < 1) return [];

  const values = sh.getRange(1, 1, lastRow, lastCol).getValues();
  const headers = values[0].map(h => String(h || "").trim());
  const rows = [];
  for (let i = 1; i < values.length; i++) {
    const row = values[i];
    const hasAny = row.some(v => v !== "" && v !== null && v !== undefined);
    if (!hasAny) continue;
    const obj = {};
    for (let c = 0; c < headers.length; c++) {
      if (headers[c]) {
        obj[headers[c]] = normalizeCell(row[c]);
      }
    }
    rows.push(obj);
  }
  return rows;
}

function writeSheetObjects(ss, sheetName, headers, rows, textCols) {
  let sh = ss.getSheetByName(sheetName);
  if (!sh) {
    sh = ss.insertSheet(sheetName);
  }
  sh.clearContents();
  sh.clearFormats();

  const matrix = [headers];
  for (let i = 0; i < rows.length; i++) {
    const r = rows[i] || {};
    matrix.push(headers.map(h => (r[h] === undefined || r[h] === null) ? "" : r[h]));
  }

  const range = sh.getRange(1, 1, matrix.length, headers.length);
  // 연락처·날짜 등 앞자리 0 유지가 필요한 컬럼은 텍스트 서식 지정
  if (textCols && textCols.length > 0 && matrix.length > 1) {
    textCols.forEach(colName => {
      const idx = headers.indexOf(colName);
      if (idx >= 0) {
        sh.getRange(2, idx + 1, matrix.length - 1, 1).setNumberFormat("@");
      }
    });
  }
  range.setValues(matrix);

  // 헤더 스타일링
  const headerRange = sh.getRange(1, 1, 1, headers.length);
  headerRange
    .setBackground("#1d4ed8")
    .setFontColor("#ffffff")
    .setFontWeight("bold")
    .setHorizontalAlignment("center");
  sh.setFrozenRows(1);
  sh.autoResizeColumns(1, headers.length);
  return rows.length;
}

function doGet(e) {
  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const action = (e && e.parameter && e.parameter.action) ? e.parameter.action : "load";
    const nowStr = Utilities.formatDate(new Date(), "Asia/Seoul", "yyyy-MM-dd HH:mm:ss");

    if (action === "ping") {
      return jsonOut({
        ok: true,
        message: "구글 시트 Apps Script 연결 성공!",
        spreadsheetName: ss.getName(),
        serverTime: nowStr
      });
    }

    const contracts = readSheetObjects(ss, SHEET_CONTRACTS);
    const payments  = readSheetObjects(ss, SHEET_PAYMENTS);
    const repairs   = readSheetObjects(ss, SHEET_REPAIRS);
    const schedules = readSheetObjects(ss, SHEET_SCHEDULES);

    return jsonOut({
      ok: true,
      spreadsheetName: ss.getName(),
      syncedAt: nowStr,
      contracts: contracts,
      payments: payments,
      repairs: repairs,
      schedules: schedules
    });
  } catch (err) {
    return jsonOut({ ok: false, error: String(err) });
  }
}

function doPost(e) {
  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const raw = (e && e.postData && e.postData.contents) ? e.postData.contents : "{}";
    const payload = JSON.parse(raw);
    const nowStr = Utilities.formatDate(new Date(), "Asia/Seoul", "yyyy-MM-dd HH:mm:ss");

    const counts = {};

    if (Array.isArray(payload.contracts) && Array.isArray(payload.contract_headers)) {
      counts.contracts = writeSheetObjects(
        ss,
        SHEET_CONTRACTS,
        payload.contract_headers,
        payload.contracts,
        ["연락처", "호수", "계약시작일", "계약만기일", "당월수납일", "안내발송일", "기준년월"]
      );
    }

    if (Array.isArray(payload.payments) && Array.isArray(payload.payment_headers)) {
      counts.payments = writeSheetObjects(
        ss,
        SHEET_PAYMENTS,
        payload.payment_headers,
        payload.payments,
        ["호수", "수납일", "안내발송일"]
      );
    }

    if (Array.isArray(payload.repairs) && Array.isArray(payload.repair_headers)) {
      counts.repairs = writeSheetObjects(
        ss,
        SHEET_REPAIRS,
        payload.repair_headers,
        payload.repairs,
        ["호수", "수리일", "등록일시"]
      );
    }

    if (Array.isArray(payload.schedules) && Array.isArray(payload.schedule_headers)) {
      counts.schedules = writeSheetObjects(
        ss,
        SHEET_SCHEDULES,
        payload.schedule_headers,
        payload.schedules,
        ["호수", "일정일"]
      );
    }

    return jsonOut({
      ok: true,
      message: "구글 시트 저장 완료",
      spreadsheetName: ss.getName(),
      syncedAt: nowStr,
      counts: counts
    });
  } catch (err) {
    return jsonOut({ ok: false, error: String(err) });
  }
}
"""


def build_export_dataframe(units: List[Dict[str, Any]], year: int, month: int) -> pd.DataFrame:
    ym = f"{year}-{month:02d}"
    rows = []
    for u in units:
        rows.append(
            {
                "호실": u["room_label"],
                "임차인명": u["tenant_name"],
                "연락처": u["phone"],
                "보증금": u["deposit"],
                "월세": u["rent"],
                "관리비": u["maintenance_fee"],
                "계약시작일": u["start_date"],
                "계약만기일": u["expiry_date"],
                "주택임대차신고여부": u["report_status"],
                "당월수납상태": u["pay_status_kr"],
                "비고(민원·수선이력)": u["note"],
                "입주상태": u["occupancy_status"],
                "당월수납일": u["payment_date"],
                "안내발송일": u["alert_sent_date"],
                "동": u["dong"],
                "호수": u["room"],
                "기준년월": ym,
                "contract_id": u["id"],
            }
        )
    return pd.DataFrame(rows, columns=CSV_COLUMNS)


def export_units_to_csv_bytes(units: List[Dict[str, Any]], year: int, month: int) -> bytes:
    df = build_export_dataframe(units, year, month)
    return df.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")


def parse_uploaded_csv(file_bytes: bytes) -> Tuple[Optional[pd.DataFrame], str]:
    last_err = ""
    for enc in ("utf-8-sig", "utf-8", "cp949", "euc-kr"):
        try:
            text = file_bytes.decode(enc)
            df = pd.read_csv(io.StringIO(text), dtype=str).fillna("")
            df.columns = [str(c).strip() for c in df.columns]
            if len(df.columns) < 2:
                continue
            return df, f"인코딩({enc})으로 {len(df)}건 읽음"
        except Exception as e:
            last_err = str(e)
    return None, f"CSV 파일을 읽을 수 없습니다. ({last_err})"


def _parse_apps_script_response(resp: requests.Response) -> Tuple[bool, Dict[str, Any], str]:
    text = (resp.text or "").strip()
    if resp.status_code >= 400:
        return False, {}, f"HTTP 오류 {resp.status_code}: 웹앱 URL이 올바른지 확인해 주세요."
    if text.startswith("<!DOCTYPE") or "<html" in text[:200].lower():
        return (
            False,
            {},
            "구글 로그인 화면이 반환되었습니다. Apps Script 배포 설정에서 [액세스 권한: 모든 사용자]로 설정했는지 확인해 주세요.",
        )
    try:
        data = json.loads(text)
    except Exception:
        return False, {}, f"JSON 응답 파싱 실패: {text[:160]}"
    if not data.get("ok"):
        return False, data, f"Apps Script 오류: {data.get('error', '알 수 없는 오류')}"
    return True, data, data.get("message", "성공")


def ping_apps_script(url: str) -> Tuple[bool, str]:
    u = (url or "").strip()
    if not u.startswith("https://script.google.com/"):
        return False, "올바른 Google Apps Script 웹앱 URL(`https://script.google.com/macros/s/.../exec`)을 입력해 주세요."
    try:
        resp = requests.get(u, params={"action": "ping"}, timeout=15, allow_redirects=True)
        ok, data, msg = _parse_apps_script_response(resp)
        if not ok:
            return False, msg
        ss_name = data.get("spreadsheetName", "")
        srv_time = data.get("serverTime", "")
        return True, f"연결 성공! 시트명: [{ss_name}] (서버시각: {srv_time})"
    except requests.Timeout:
        return False, "연결 시간 초과(15초). 잠시 후 다시 시도해 주세요."
    except Exception as e:
        return False, f"연결 실패: {e}"


def push_to_google_sheet(url: str, year: int, month: int) -> Tuple[bool, str]:
    u = (url or "").strip()
    if not u.startswith("https://script.google.com/"):
        return False, "먼저 [설정/연동 안내] 탭에서 Google Apps Script 웹앱 URL을 저장해 주세요."

    units = db.get_contracts_with_status(year, month)
    df_contracts = build_export_dataframe(units, year, month)
    contracts_payload = df_contracts.to_dict(orient="records")

    payments_raw = db.get_all_payments()
    payment_headers = ["contract_id", "동", "호수", "임차인명", "연도", "월", "상태", "수납일", "안내발송일"]
    payments_payload = [
        {
            "contract_id": p["contract_id"],
            "동": p["dong"] or "",
            "호수": p["room"] or "",
            "임차인명": p["tenant_name"] or "",
            "연도": p["year"],
            "월": p["month"],
            "상태": "완납" if p["status"] == "Paid" else "미납",
            "수납일": p["payment_date"] or "",
            "안내발송일": p["alert_sent_date"] or "",
        }
        for p in payments_raw
    ]

    repairs_raw = db.list_repairs()
    repair_headers = ["id", "동", "호수", "수리일", "분류", "제목", "상세내역", "비용", "사진파일", "영수증파일", "등록일시"]
    repairs_payload = [
        {
            "id": r["id"],
            "동": r["dong"] or "",
            "호수": r["room"] or "",
            "수리일": r["repair_date"] or "",
            "분류": r["category"] or "",
            "제목": r["title"] or "",
            "상세내역": r["description"] or "",
            "비용": r["cost"] or 0,
            "사진파일": r["photo_path"] or "",
            "영수증파일": r["receipt_path"] or "",
            "등록일시": r["created_at"] or "",
        }
        for r in repairs_raw
    ]

    schedules_raw = db.list_schedules()
    schedule_headers = ["id", "동", "호수", "일정일", "제목", "메모"]
    schedules_payload = [
        {
            "id": s["id"],
            "동": s["dong"] or "",
            "호수": s["room"] or "",
            "일정일": s["event_date"] or "",
            "제목": s["title"] or "",
            "메모": s["description"] or "",
        }
        for s in schedules_raw
    ]

    body = {
        "contract_headers": CSV_COLUMNS,
        "contracts": contracts_payload,
        "payment_headers": payment_headers,
        "payments": payments_payload,
        "repair_headers": repair_headers,
        "repairs": repairs_payload,
        "schedule_headers": schedule_headers,
        "schedules": schedules_payload,
        "meta": {"year": year, "month": month, "exportedAt": datetime.datetime.now().isoformat()},
    }

    try:
        resp = requests.post(
            u,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=25,
            allow_redirects=True,
        )
        ok, data, msg = _parse_apps_script_response(resp)
        if not ok:
            return False, msg
        counts = data.get("counts", {})
        now_str = data.get("syncedAt") or datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db.set_setting("last_sync_at", now_str)
        db.set_setting("last_sync_dir", "구글 시트로 저장")
        return (
            True,
            f"구글 시트 저장 완료! (임대현황 {counts.get('contracts', len(contracts_payload))}가구 · "
            f"수납이력 {counts.get('payments', len(payments_payload))}건 · "
            f"수리 {counts.get('repairs', len(repairs_payload))}건 · "
            f"일정 {counts.get('schedules', len(schedules_payload))}건)",
        )
    except requests.Timeout:
        return False, "구글 시트 저장 시간 초과(25초). 잠시 후 다시 시도해 주세요."
    except Exception as e:
        return False, f"구글 시트 저장 중 오류 발생: {e}"


def pull_from_google_sheet(url: str, year: int, month: int) -> Tuple[bool, str]:
    u = (url or "").strip()
    if not u.startswith("https://script.google.com/"):
        return False, "먼저 [설정/연동 안내] 탭에서 Google Apps Script 웹앱 URL을 저장해 주세요."

    try:
        resp = requests.get(u, params={"action": "load"}, timeout=25, allow_redirects=True)
        ok, data, msg = _parse_apps_script_response(resp)
        if not ok:
            return False, msg

        contracts = data.get("contracts") or []
        payments = data.get("payments") or []
        repairs = data.get("repairs") or []
        schedules = data.get("schedules") or []

        if not contracts:
            return False, "구글 시트 [임대현황_39가구]에 불러올 데이터가 없습니다. 먼저 [구글 시트로 저장]을 실행해 주세요."

        res = db.restore_contracts_and_optional_tables(
            contract_rows=contracts,
            year=year,
            month=month,
            payments_rows=payments if payments else None,
            repairs_rows=repairs if repairs else None,
            schedules_rows=schedules if schedules else None,
        )
        now_str = data.get("syncedAt") or datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db.set_setting("last_sync_at", now_str)
        db.set_setting("last_sync_dir", "구글 시트에서 불러오기")
        return (
            True,
            f"구글 시트 불러오기 완료! (업데이트 {res['updated']}가구 · 신규 {res['inserted']}가구 · "
            f"수납반영 {res['payments_synced']}건 · 수리추가 {res['repairs_synced']}건 · 일정추가 {res['schedules_synced']}건)",
        )
    except requests.Timeout:
        return False, "구글 시트 불러오기 시간 초과(25초). 잠시 후 다시 시도해 주세요."
    except Exception as e:
        return False, f"구글 시트 불러오기 중 오류 발생: {e}"
