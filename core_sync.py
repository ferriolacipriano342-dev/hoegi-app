import datetime
import io
import json
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import requests

import core_db as db

SYNC_VER = "10.0"

AI_QA_HEADERS = [
    "저장ID",
    "저장일시",
    "제목",
    "질문내용",
    "AI답변",
    "데이터참고여부",
]

RENEWAL_HEADERS = [
    "이력ID",
    "동",
    "호수",
    "임차인명",
    "계약유형(정식재계약/약식문자연장)",
    "이전만기일",
    "새시작일",
    "새만기일",
    "보증금",
    "월세",
    "관리비",
    "진행상태",
    "약식문자내용",
    "첨부파일명",
    "첨부파일데이터",
    "임대차신고여부",
    "등록일시",
    "계약서상_만기일",
    "퇴실희망일",
    "임차인_희망사항",
    "임대인_희망사항",
    "중개업소_조정내용",
    "실무판단_및_조치사항",
]

REPAIR_LEDGER_HEADERS = [
    "기록ID",
    "대상",
    "동",
    "호수",
    "발생일",
    "수리항목",
    "상세내용",
    "비용",
    "정산상태",
    "비고",
    "등록일시",
]

KAKAO_LOG_HEADERS = [
    "기록ID",
    "업로드일시",
    "파일명",
    "요약내용",
    "호실연계건수",
    "수리연계건수",
    "공통메모",
    "원문발췌",
]

DEFAULT_BROKER_FALLBACK_URL = (
    "https://new.land.naver.com/houses?ms=2AN6rz,3zkJzL,17&a=VL:DDDGG:JWJT:SGJT:HOJT&b=B1:B2&e=RETAIL"
)


def normalize_broker_url(raw_url: str) -> str:
    """'new.land.naver.com/...' https:// 누락 보정 및 realtorId 포함 시 신버전 fin.land.naver.com 전용 주소로 자동 변환합니다."""
    u = str(raw_url or "").strip()
    if not u:
        return ""
    if not u.startswith(("http://", "https://")):
        if "." in u and " " not in u:
            u = "https://" + u.lstrip("/")
        else:
            return u
    # 구버전 new.land.naver.com 또는 m.land.naver.com URL에 realtorId가 있으면
    # 좌표 변환으로 realtorId가 사라지지 않는 신버전 전용 리다이렉트 주소로 자동 정리
    try:
        parsed = urllib.parse.urlparse(u)
        host = (parsed.netloc or "").lower()
        if "land.naver.com" in host:
            qs = urllib.parse.parse_qs(parsed.query)
            rid = (qs.get("realtorId") or [""])[0].strip()
            if rid:
                return f"https://fin.land.naver.com/map/redirect?realtorId={urllib.parse.quote(rid, safe='')}"
    except Exception:
        pass
    return u

DEFAULT_PRIMARY_BROKERS: List[Dict[str, str]] = [
    {
        "short_name": "소망",
        "label": "소망",
        "name": "소망",
        "category": "주력",
        "manager": "",
        "phone": "",
        "url": DEFAULT_BROKER_FALLBACK_URL,
        "raw_url": "",
        "note": "",
    },
    {
        "short_name": "경희대",
        "label": "경희대",
        "name": "경희대",
        "category": "주력",
        "manager": "",
        "phone": "",
        "url": DEFAULT_BROKER_FALLBACK_URL,
        "raw_url": "",
        "note": "",
    },
    {
        "short_name": "루비",
        "label": "루비",
        "name": "루비",
        "category": "주력",
        "manager": "",
        "phone": "",
        "url": DEFAULT_BROKER_FALLBACK_URL,
        "raw_url": "",
        "note": "",
    },
    {
        "short_name": "브라운홈즈",
        "label": "브라운홈즈",
        "name": "브라운홈즈",
        "category": "주력",
        "manager": "",
        "phone": "",
        "url": DEFAULT_BROKER_FALLBACK_URL,
        "raw_url": "",
        "note": "",
    },
]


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
 * 회기동 다가구주택 39가구 임대관리 — Google Apps Script 양방향 동기화 서버 v2
 * =====================================================================
 * - 5개 탭 완전 양방향 연동:
 *   1) {연도}_월별수납금액표 (₩ 원 표시 없음 · 누적합계 없음 · 월별 소계/합계만 표시)
 *   2) 임대현황_39가구
 *   3) 월별수납이력
 *   4) 수리보수이력
 *   5) 일정관리
 */

const SHEET_CONTRACTS = "임대현황_39가구";
const SHEET_PAYMENTS  = "월별수납이력";
const SHEET_REPAIRS   = "수리보수이력";
const SHEET_SCHEDULES = "일정관리";
const SHEET_BROKERS   = "중개업소";
const SHEET_RENEWALS  = "재계약이력";
const SHEET_REPAIR_LEDGER = "수리내역";
const SHEET_KAKAO_LOGS    = "카톡대화기록";
const SHEET_AI_QA         = "AI질의응답";
const RENEWAL_HEADERS = [
  "이력ID", "동", "호수", "임차인명", "계약유형(정식재계약/약식문자연장)",
  "이전만기일", "새시작일", "새만기일", "보증금", "월세", "관리비",
  "진행상태", "약식문자내용", "첨부파일명", "첨부파일데이터", "임대차신고여부", "등록일시",
  "계약서상_만기일", "퇴실희망일", "임차인_희망사항", "임대인_희망사항", "중개업소_조정내용", "실무판단_및_조치사항"
];
const REPAIR_LEDGER_HEADERS = [
  "기록ID", "대상", "동", "호수", "발생일", "수리항목", "상세내용",
  "비용", "정산상태", "비고", "등록일시"
];
const KAKAO_LOG_HEADERS = [
  "기록ID", "업로드일시", "파일명", "요약내용", "호실연계건수",
  "수리연계건수", "공통메모", "원문발췌"
];
const AI_QA_HEADERS = [
  "저장ID", "저장일시", "제목", "질문내용", "AI답변", "데이터참고여부"
];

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

function readMonthlyMatrix(ss, yearNum) {
  const sheetName = yearNum + "_월별수납금액표";
  const sh = ss.getSheetByName(sheetName);
  if (!sh) return [];
  const lastRow = sh.getLastRow();
  const lastCol = sh.getLastColumn();
  if (lastRow < 3 || lastCol < 5) return [];

  const values = sh.getRange(1, 1, lastRow, lastCol).getValues();
  let headerIdx = -1;
  for (let i = 0; i < Math.min(values.length, 10); i++) {
    const c0 = String(values[i][0] || "").trim();
    const c1 = String(values[i][1] || "").trim();
    if (c0 === "동" && (c1 === "호실" || c1 === "호수")) {
      headerIdx = i;
      break;
    }
  }
  if (headerIdx < 0) return [];

  const headers = values[headerIdx].map(h => String(h || "").trim());
  const rows = [];
  for (let i = headerIdx + 1; i < values.length; i++) {
    const dong = String(values[i][0] || "").trim();
    if (dong !== "A동" && dong !== "B동") continue;
    const obj = {};
    for (let c = 0; c < headers.length; c++) {
      if (headers[c]) {
        obj[headers[c]] = normalizeCell(values[i][c]);
      }
    }
    rows.push(obj);
  }
  return rows;
}

function writeSheetObjects(ss, sheetName, headers, rows, textCols, numCols) {
  let sh = ss.getSheetByName(sheetName);
  if (!sh) {
    sh = ss.insertSheet(sheetName);
  }
  sh.setFrozenRows(0);
  sh.setFrozenColumns(0);
  sh.clearContents();
  sh.clearFormats();

  const matrix = [headers];
  for (let i = 0; i < rows.length; i++) {
    const r = rows[i] || {};
    matrix.push(headers.map(h => (r[h] === undefined || r[h] === null) ? "" : r[h]));
  }

  const range = sh.getRange(1, 1, matrix.length, headers.length);
  if (textCols && textCols.length > 0 && matrix.length > 1) {
    textCols.forEach(colName => {
      const idx = headers.indexOf(colName);
      if (idx >= 0) {
        sh.getRange(2, idx + 1, matrix.length - 1, 1).setNumberFormat("@");
      }
    });
  }
  range.setValues(matrix);

  // 금액 컬럼은 원(₩) 표시 없이 깔끔한 천단위 콤마 숫자(#,##0)로 서식 지정
  if (numCols && numCols.length > 0 && matrix.length > 1) {
    numCols.forEach(colName => {
      const idx = headers.indexOf(colName);
      if (idx >= 0) {
        sh.getRange(2, idx + 1, matrix.length - 1, 1)
          .setNumberFormat("#,##0")
          .setHorizontalAlignment("right");
      }
    });
  }

  const headerRange = sh.getRange(1, 1, 1, headers.length);
  headerRange
    .setBackground("#e9eff7")
    .setFontColor("#1e293b")
    .setFontWeight("bold")
    .setHorizontalAlignment("center");
  sh.setFrozenRows(1);
  sh.autoResizeColumns(1, headers.length);
  return rows.length;
}

function writeMonthlyMatrixSheet(ss, matrixInfo) {
  const yearNum = matrixInfo.year || 2026;
  const sheetName = yearNum + "_월별수납금액표";
  const rows = matrixInfo.rows || [];
  let sh = ss.getSheetByName(sheetName);
  if (!sh) {
    sh = ss.insertSheet(sheetName, 0);
  }
  // 항상 첫 번째 탭으로 배치하여 시트 열자마자 월별 현황 확인
  ss.setActiveSheet(sh);
  ss.moveActiveSheet(1);

  sh.setFrozenRows(0);
  sh.setFrozenColumns(0);
  sh.clearContents();
  sh.clearFormats();
  // 기존 병합 셀 해제
  try {
    sh.getRange(1, 1, Math.max(sh.getMaxRows(), 60), Math.max(sh.getMaxColumns(), 20)).breakApart();
  } catch (e) {}

  // 누적합계/연간합계 열 없이 월별(1월~12월) + 최근 입금일 + 비고만 깔끔하게 구성
  const headers = [
    "동", "호실", "성명",
    "1월", "2월", "3월", "4월", "5월", "6월",
    "7월", "8월", "9월", "10월", "11월", "12월",
    "최근 입금일", "비고"
  ];
  const totalCols = headers.length; // 17열 (A ~ Q)

  // Row 1: 깔끔한 중앙 제목 배너
  sh.getRange(1, 1, 1, totalCols).merge()
    .setValue("회기동 39가구 " + yearNum + "년 월별 수납현황 (월세+관리비 · 단위: 원)")
    .setBackground("#112447")
    .setFontColor("#ffffff")
    .setFontWeight("bold")
    .setFontSize(13)
    .setHorizontalAlignment("center")
    .setVerticalAlignment("middle");
  sh.setRowHeight(1, 36);

  // Row 2: 열 헤더 (연한 슬레이트 블루)
  sh.getRange(2, 1, 1, totalCols)
    .setValues([headers])
    .setBackground("#e9eff7")
    .setFontColor("#1e293b")
    .setFontWeight("bold")
    .setHorizontalAlignment("center")
    .setVerticalAlignment("middle");
  sh.setRowHeight(2, 28);

  const aRows = rows.filter(r => r.dong === "A동");
  const bRows = rows.filter(r => r.dong === "B동");
  const otherRows = rows.filter(r => r.dong !== "A동" && r.dong !== "B동");
  const ordered = aRows.concat(bRows).concat(otherRows);

  const startDataRow = 3;
  const dataMatrix = [];
  for (let i = 0; i < ordered.length; i++) {
    const r = ordered[i];
    const mVals = [];
    for (let m = 1; m <= 12; m++) {
      const v = Number(r["m" + m] || 0);
      mVals.push(v > 0 ? v : "");
    }
    dataMatrix.push([
      r.dong || "",
      r.room_disp || "",
      r.tenant_name || "",
      ...mVals,
      r.last_date || "",
      r.note || ""
    ]);
  }

  if (dataMatrix.length > 0) {
    // 입금일 컬럼은 텍스트(@)
    sh.getRange(startDataRow, 16, dataMatrix.length, 1).setNumberFormat("@");
    sh.getRange(startDataRow, 1, dataMatrix.length, totalCols).setValues(dataMatrix);

    // 기본 정렬 및 ₩ 없는 숫자 서식 (#,##0)
    sh.getRange(startDataRow, 1, dataMatrix.length, 3).setHorizontalAlignment("center");
    sh.getRange(startDataRow, 4, dataMatrix.length, 12)
      .setNumberFormat("#,##0")
      .setHorizontalAlignment("right");
    sh.getRange(startDataRow, 16, dataMatrix.length, 1).setHorizontalAlignment("center");
    sh.getRange(startDataRow, 17, dataMatrix.length, 1).setHorizontalAlignment("left");

    // 미납(빈칸) 셀은 연한 크림색으로 구분
    const bgMatrix = [];
    for (let i = 0; i < dataMatrix.length; i++) {
      const bgRow = [];
      for (let m = 0; m < 12; m++) {
        bgRow.push(dataMatrix[i][3 + m] === "" ? "#fffdf0" : "#ffffff");
      }
      bgMatrix.push(bgRow);
    }
    sh.getRange(startDataRow, 4, dataMatrix.length, 12).setBackgrounds(bgMatrix);
  }

  // 월별 합계 행 (A동 소계, B동 소계, 전체 합계, 월별 수납 가구수) — 누적합계 없음!
  const aStart = startDataRow;
  const aEnd = startDataRow + aRows.length - 1;
  const bStart = aEnd + 1;
  const bEnd = bStart + bRows.length - 1;
  const allEnd = startDataRow + ordered.length - 1;

  const rowASum = allEnd + 1;
  const rowBSum = allEnd + 2;
  const rowTot  = allEnd + 3;
  const rowCnt  = allEnd + 4;

  const colLetters = ["D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "N", "O"];

  // A동 소계
  sh.getRange(rowASum, 1, 1, 3).merge().setValue("A동 소계 (" + aRows.length + "가구)");
  // B동 소계
  sh.getRange(rowBSum, 1, 1, 3).merge().setValue("B동 소계 (" + bRows.length + "가구)");
  // 전체 합계
  sh.getRange(rowTot, 1, 1, 3).merge().setValue("전체 합계 (" + ordered.length + "가구)");
  // 월별 수납 가구수
  sh.getRange(rowCnt, 1, 1, 3).merge().setValue("월별 수납 가구수");

  const aFormulas = [];
  const bFormulas = [];
  const totFormulas = [];
  const cntFormulas = [];
  for (let i = 0; i < 12; i++) {
    const col = colLetters[i];
    aFormulas.push(aRows.length > 0 ? "=SUM(" + col + aStart + ":" + col + aEnd + ")" : 0);
    bFormulas.push(bRows.length > 0 ? "=SUM(" + col + bStart + ":" + col + bEnd + ")" : 0);
    totFormulas.push("=" + col + rowASum + "+" + col + rowBSum);
    cntFormulas.push('=COUNTIF(' + col + startDataRow + ':' + col + allEnd + ', ">0") & "가구"');
  }

  sh.getRange(rowASum, 4, 1, 12).setFormulas([aFormulas]).setNumberFormat("#,##0").setHorizontalAlignment("right");
  sh.getRange(rowBSum, 4, 1, 12).setFormulas([bFormulas]).setNumberFormat("#,##0").setHorizontalAlignment("right");
  sh.getRange(rowTot,  4, 1, 12).setFormulas([totFormulas]).setNumberFormat("#,##0").setHorizontalAlignment("right");
  sh.getRange(rowCnt,  4, 1, 12).setFormulas([cntFormulas]).setHorizontalAlignment("center");

  // 소계/합계 행 스타일 (연파스텔 & 고대비, ₩ 없음)
  sh.getRange(rowASum, 1, 1, totalCols).setBackground("#f2f5ff").setFontWeight("bold").setFontColor("#1e293b");
  sh.getRange(rowBSum, 1, 1, totalCols).setBackground("#eef9f8").setFontWeight("bold").setFontColor("#1e293b");
  sh.getRange(rowTot,  1, 1, totalCols).setBackground("#faf6ed").setFontWeight("bold").setFontColor("#0f172a");
  sh.getRange(rowCnt,  1, 1, totalCols).setBackground("#f8fafc").setFontWeight("bold").setFontColor("#334155");
  sh.getRange(rowASum, 1, 4, 3).setHorizontalAlignment("center");

  // 전체 깔끔한 테두리
  sh.getRange(2, 1, rowCnt - 1, totalCols).setBorder(true, true, true, true, true, true, "#cbd5e1", SpreadsheetApp.BorderStyle.SOLID);
  sh.setFrozenRows(2);
  sh.autoResizeColumns(1, totalCols);
  return ordered.length;
}

function ensureBrokersSheet(ss) {
  let sh = ss.getSheetByName(SHEET_BROKERS);
  if (sh) return sh;
  sh = ss.insertSheet(SHEET_BROKERS);
  const headers = ["업소명", "구분", "담당자", "연락처", "바로가기URL", "메모"];
  const defaults = [
    ["소망", "주력", "", "", "https://map.naver.com/p/search/%ED%9A%8C%EA%B8%B0%EB%8F%99%20%EC%86%8C%EB%A7%9D%EA%B3%B5%EC%9D%B8%EC%A4%91%EA%B0%9C%EC%82%AC", "회기동 주력 중개업소"],
    ["경희대", "주력", "", "", "https://map.naver.com/p/search/%ED%9A%8C%EA%B8%B0%EB%8F%99%20%EA%B2%BD%ED%9D%AC%EB%8C%80%EA%B3%B5%EC%9D%B8%EC%A4%91%EA%B0%9C%EC%82%AC", "회기동 주력 중개업소"],
    ["루비", "주력", "", "", "https://map.naver.com/p/search/%ED%9A%8C%EA%B8%B0%EB%8F%99%20%EB%A3%A8%EB%B9%84%EA%B3%B5%EC%9D%B8%EC%A4%91%EA%B0%9C%EC%82%AC", "회기동 주력 중개업소"],
    ["브라운홈즈", "주력", "", "", "https://map.naver.com/p/search/%ED%9A%8C%EA%B8%B0%EB%8F%99%20%EB%B8%8C%EB%9D%BC%EC%9A%B4%ED%99%88%EC%A6%88", "회기동 주력 중개업소"]
  ];
  sh.getRange(1, 1, 1, headers.length)
    .setValues([headers])
    .setBackground("#e9eff7")
    .setFontColor("#1e293b")
    .setFontWeight("bold")
    .setHorizontalAlignment("center");
  sh.getRange(2, 4, defaults.length, 1).setNumberFormat("@");
  sh.getRange(2, 1, defaults.length, headers.length).setValues(defaults);
  sh.setFrozenRows(1);
  sh.autoResizeColumns(1, headers.length);
  return sh;
}

function ensureRenewalsSheet(ss) {
  let sh = ss.getSheetByName(SHEET_RENEWALS);
  if (sh) {
    if (sh.getLastRow() < 1) {
      sh.getRange(1, 1, 1, RENEWAL_HEADERS.length)
        .setValues([RENEWAL_HEADERS])
        .setBackground("#e9eff7")
        .setFontColor("#1e293b")
        .setFontWeight("bold")
        .setHorizontalAlignment("center");
      sh.setFrozenRows(1);
    } else {
      // 기존 시트 데이터 보존: 누락된 확장 헤더 컬럼만 우측 끝에 안전하게 추가
      const curLastCol = Math.max(sh.getLastColumn(), 1);
      const curHeaders = sh.getRange(1, 1, 1, curLastCol).getValues()[0].map(h => String(h || "").trim());
      const missing = RENEWAL_HEADERS.filter(h => curHeaders.indexOf(h) < 0);
      if (missing.length > 0) {
        sh.getRange(1, curLastCol + 1, 1, missing.length)
          .setValues([missing])
          .setBackground("#e9eff7")
          .setFontColor("#1e293b")
          .setFontWeight("bold")
          .setHorizontalAlignment("center");
      }
    }
    return sh;
  }
  sh = ss.insertSheet(SHEET_RENEWALS);
  sh.getRange(1, 1, 1, RENEWAL_HEADERS.length)
    .setValues([RENEWAL_HEADERS])
    .setBackground("#e9eff7")
    .setFontColor("#1e293b")
    .setFontWeight("bold")
    .setHorizontalAlignment("center");
  sh.setFrozenRows(1);
  sh.setColumnWidth(1, 180);
  sh.setColumnWidth(13, 280);
  sh.setColumnWidth(14, 180);
  sh.setColumnWidth(15, 160);
  return sh;
}

function upsertRenewalsInSheet(ss, items) {
  const sh = ensureRenewalsSheet(ss);
  const lastRow = sh.getLastRow();
  const lastCol = Math.max(sh.getLastColumn(), RENEWAL_HEADERS.length);
  const headers = sh.getRange(1, 1, 1, lastCol).getValues()[0].map(h => String(h || "").trim());
  const useHeaders = headers[0] ? headers : RENEWAL_HEADERS;
  const idCol = useHeaders.indexOf("이력ID");
  const existingMap = {};
  if (lastRow >= 2 && idCol >= 0) {
    const idVals = sh.getRange(2, idCol + 1, lastRow - 1, 1).getValues();
    for (let i = 0; i < idVals.length; i++) {
      const k = String(idVals[i][0] || "").trim();
      if (k) existingMap[k] = i + 2;
    }
  }

  let saved = 0;
  for (let i = 0; i < items.length; i++) {
    const rec = items[i] || {};
    const hid = String(rec["이력ID"] || "").trim();
    if (!hid) continue;
    const rowArr = useHeaders.map(h => (rec[h] === undefined || rec[h] === null) ? "" : rec[h]);
    if (existingMap[hid]) {
      const rowNum = existingMap[hid];
      sh.getRange(rowNum, 1, 1, useHeaders.length).setValues([rowArr]);
    } else {
      sh.appendRow(rowArr);
      const newRowNum = sh.getLastRow();
      existingMap[hid] = newRowNum;
      // 숫자 서식 (보증금, 월세, 관리비)
      ["보증금", "월세", "관리비"].forEach(colName => {
        const ci = useHeaders.indexOf(colName);
        if (ci >= 0) {
          sh.getRange(newRowNum, ci + 1).setNumberFormat("#,##0").setHorizontalAlignment("right");
        }
      });
    }
    saved++;
  }
  return saved;
}

function deleteRenewalInSheet(ss, historyId) {
  const sh = ss.getSheetByName(SHEET_RENEWALS);
  if (!sh || !historyId) return 0;
  const lastRow = sh.getLastRow();
  if (lastRow < 2) return 0;
  const headers = sh.getRange(1, 1, 1, sh.getLastColumn()).getValues()[0].map(h => String(h || "").trim());
  const idCol = headers.indexOf("이력ID");
  if (idCol < 0) return 0;
  const vals = sh.getRange(2, idCol + 1, lastRow - 1, 1).getValues();
  for (let i = vals.length - 1; i >= 0; i--) {
    if (String(vals[i][0] || "").trim() === String(historyId).trim()) {
      sh.deleteRow(i + 2);
      return 1;
    }
  }
  return 0;
}

function ensureSimpleLedgerSheet(ss, sheetName, defaultHeaders) {
  let sh = ss.getSheetByName(sheetName);
  if (sh) {
    if (sh.getLastRow() < 1) {
      sh.getRange(1, 1, 1, defaultHeaders.length)
        .setValues([defaultHeaders])
        .setBackground("#e9eff7")
        .setFontColor("#1e293b")
        .setFontWeight("bold")
        .setHorizontalAlignment("center");
      sh.setFrozenRows(1);
    }
    return sh;
  }
  sh = ss.insertSheet(sheetName);
  sh.getRange(1, 1, 1, defaultHeaders.length)
    .setValues([defaultHeaders])
    .setBackground("#e9eff7")
    .setFontColor("#1e293b")
    .setFontWeight("bold")
    .setHorizontalAlignment("center");
  sh.setFrozenRows(1);
  sh.autoResizeColumns(1, defaultHeaders.length);
  return sh;
}

function upsertRowsByKey(ss, sheetName, defaultHeaders, keyColName, items, numCols) {
  const sh = ensureSimpleLedgerSheet(ss, sheetName, defaultHeaders);
  const lastRow = sh.getLastRow();
  const lastCol = Math.max(sh.getLastColumn(), defaultHeaders.length);
  const rawHeaders = sh.getRange(1, 1, 1, lastCol).getValues()[0].map(h => String(h || "").trim());
  const useHeaders = rawHeaders[0] ? rawHeaders : defaultHeaders;
  const idCol = useHeaders.indexOf(keyColName);
  const existingMap = {};
  if (lastRow >= 2 && idCol >= 0) {
    const idVals = sh.getRange(2, idCol + 1, lastRow - 1, 1).getValues();
    for (let i = 0; i < idVals.length; i++) {
      const k = String(idVals[i][0] || "").trim();
      if (k) existingMap[k] = i + 2;
    }
  }
  let saved = 0;
  for (let i = 0; i < items.length; i++) {
    const rec = items[i] || {};
    const kid = String(rec[keyColName] || "").trim();
    if (!kid) continue;
    const rowArr = useHeaders.map(h => (rec[h] === undefined || rec[h] === null) ? "" : rec[h]);
    if (existingMap[kid]) {
      sh.getRange(existingMap[kid], 1, 1, useHeaders.length).setValues([rowArr]);
    } else {
      sh.appendRow(rowArr);
      const newRowNum = sh.getLastRow();
      existingMap[kid] = newRowNum;
      (numCols || []).forEach(colName => {
        const ci = useHeaders.indexOf(colName);
        if (ci >= 0) {
          sh.getRange(newRowNum, ci + 1).setNumberFormat("#,##0").setHorizontalAlignment("right");
        }
      });
    }
    saved++;
  }
  return saved;
}

function deleteRowByKey(ss, sheetName, keyColName, keyVal) {
  const sh = ss.getSheetByName(sheetName);
  if (!sh || !keyVal) return 0;
  const lastRow = sh.getLastRow();
  if (lastRow < 2) return 0;
  const headers = sh.getRange(1, 1, 1, sh.getLastColumn()).getValues()[0].map(h => String(h || "").trim());
  const idCol = headers.indexOf(keyColName);
  if (idCol < 0) return 0;
  const vals = sh.getRange(2, idCol + 1, lastRow - 1, 1).getValues();
  for (let i = vals.length - 1; i >= 0; i--) {
    if (String(vals[i][0] || "").trim() === String(keyVal).trim()) {
      sh.deleteRow(i + 2);
      return 1;
    }
  }
  return 0;
}

function doGet(e) {
  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const action = (e && e.parameter && e.parameter.action) ? e.parameter.action : "load";
    const yearParam = Number((e && e.parameter && e.parameter.year) ? e.parameter.year : 2026);
    const nowStr = Utilities.formatDate(new Date(), "Asia/Seoul", "yyyy-MM-dd HH:mm:ss");

    if (action === "ping") {
      return jsonOut({
        ok: true,
        message: "구글 시트 Apps Script 연결 성공!",
        spreadsheetName: ss.getName(),
        serverTime: nowStr
      });
    }

    if (action === "brokers") {
      ensureBrokersSheet(ss);
      const brokersOnly = readSheetObjects(ss, SHEET_BROKERS);
      return jsonOut({
        ok: true,
        spreadsheetName: ss.getName(),
        syncedAt: nowStr,
        brokers: brokersOnly
      });
    }

    if (action === "renewals") {
      ensureRenewalsSheet(ss);
      const renewalsOnly = readSheetObjects(ss, SHEET_RENEWALS);
      return jsonOut({
        ok: true,
        spreadsheetName: ss.getName(),
        syncedAt: nowStr,
        renewals: renewalsOnly
      });
    }

    if (action === "kakao_logs") {
      ensureSimpleLedgerSheet(ss, SHEET_KAKAO_LOGS, KAKAO_LOG_HEADERS);
      const logsOnly = readSheetObjects(ss, SHEET_KAKAO_LOGS);
      return jsonOut({
        ok: true,
        spreadsheetName: ss.getName(),
        syncedAt: nowStr,
        kakao_logs: logsOnly
      });
    }

    if (action === "ai_qa") {
      ensureSimpleLedgerSheet(ss, SHEET_AI_QA, AI_QA_HEADERS);
      const qaOnly = readSheetObjects(ss, SHEET_AI_QA);
      return jsonOut({
        ok: true,
        spreadsheetName: ss.getName(),
        syncedAt: nowStr,
        ai_qa: qaOnly
      });
    }

    ensureBrokersSheet(ss);
    ensureRenewalsSheet(ss);
    ensureSimpleLedgerSheet(ss, SHEET_REPAIR_LEDGER, REPAIR_LEDGER_HEADERS);
    ensureSimpleLedgerSheet(ss, SHEET_KAKAO_LOGS, KAKAO_LOG_HEADERS);
    ensureSimpleLedgerSheet(ss, SHEET_AI_QA, AI_QA_HEADERS);
    const contracts = readSheetObjects(ss, SHEET_CONTRACTS);
    const payments  = readSheetObjects(ss, SHEET_PAYMENTS);
    const repairs   = readSheetObjects(ss, SHEET_REPAIRS);
    const schedules = readSheetObjects(ss, SHEET_SCHEDULES);
    const brokers   = readSheetObjects(ss, SHEET_BROKERS);
    const renewals  = readSheetObjects(ss, SHEET_RENEWALS);
    const repairLedger = readSheetObjects(ss, SHEET_REPAIR_LEDGER);
    const kakaoLogs    = readSheetObjects(ss, SHEET_KAKAO_LOGS);
    const aiQa         = readSheetObjects(ss, SHEET_AI_QA);
    const monthlyMatrix = readMonthlyMatrix(ss, yearParam);

    return jsonOut({
      ok: true,
      spreadsheetName: ss.getName(),
      syncedAt: nowStr,
      matrixYear: yearParam,
      contracts: contracts,
      payments: payments,
      repairs: repairs,
      schedules: schedules,
      brokers: brokers,
      renewals: renewals,
      repair_ledger: repairLedger,
      kakao_logs: kakaoLogs,
      ai_qa: aiQa,
      monthly_matrix: monthlyMatrix
    });
  } catch (err) {
    return jsonOut({ ok: false, error: String(err) });
  }
}

function updateBrokerUrlsInSheet(ss, updates) {
  const sh = ensureBrokersSheet(ss);
  const lastRow = sh.getLastRow();
  const lastCol = sh.getLastColumn();
  if (lastRow < 1 || lastCol < 1) return 0;

  const values = sh.getRange(1, 1, lastRow, lastCol).getValues();
  const headers = values[0].map(h => String(h || "").trim());
  const nameCol = headers.indexOf("업소명");
  const catCol  = headers.indexOf("구분");
  const urlCol  = headers.indexOf("바로가기URL");
  if (nameCol < 0 || urlCol < 0) return 0;

  let updated = 0;
  for (let u = 0; u < updates.length; u++) {
    const item = updates[u] || {};
    const targetName = String(item.short_name || item.name || "").trim();
    const newUrl = String(item.url || "").trim();
    if (!targetName) continue;

    let foundRow = -1;
    for (let r = 1; r < values.length; r++) {
      const rName = String(values[r][nameCol] || "").trim();
      const rCat  = catCol >= 0 ? String(values[r][catCol] || "").trim() : "주력";
      if (rName.indexOf(targetName) >= 0 && (!catCol || rCat === "주력" || rCat === "")) {
        foundRow = r + 1;
        break;
      }
    }
    if (foundRow > 0) {
      sh.getRange(foundRow, urlCol + 1).setValue(newUrl);
      updated++;
    } else {
      const newRow = new Array(headers.length).fill("");
      newRow[nameCol] = targetName;
      if (catCol >= 0) newRow[catCol] = "주력";
      newRow[urlCol] = newUrl;
      sh.appendRow(newRow);
      updated++;
    }
  }
  return updated;
}

function doPost(e) {
  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const raw = (e && e.postData && e.postData.contents) ? e.postData.contents : "{}";
    const payload = JSON.parse(raw);
    const nowStr = Utilities.formatDate(new Date(), "Asia/Seoul", "yyyy-MM-dd HH:mm:ss");

    if (payload.action === "update_brokers" && Array.isArray(payload.broker_urls)) {
      const updatedCnt = updateBrokerUrlsInSheet(ss, payload.broker_urls);
      return jsonOut({
        ok: true,
        message: "중개업소 매물목록 URL 저장 완료",
        spreadsheetName: ss.getName(),
        syncedAt: nowStr,
        updated: updatedCnt,
        brokers: readSheetObjects(ss, SHEET_BROKERS)
      });
    }

    if (payload.action === "upsert_renewal" && Array.isArray(payload.renewals)) {
      const savedCnt = upsertRenewalsInSheet(ss, payload.renewals);
      return jsonOut({
        ok: true,
        message: "재계약이력 시트 저장 완료",
        spreadsheetName: ss.getName(),
        syncedAt: nowStr,
        saved: savedCnt
      });
    }

    if (payload.action === "delete_renewal" && payload.history_id) {
      const delCnt = deleteRenewalInSheet(ss, payload.history_id);
      return jsonOut({
        ok: true,
        message: "재계약이력 삭제 완료",
        spreadsheetName: ss.getName(),
        syncedAt: nowStr,
        deleted: delCnt
      });
    }

    if (payload.action === "upsert_repair_ledger" && Array.isArray(payload.repair_ledger)) {
      const savedCnt = upsertRowsByKey(ss, SHEET_REPAIR_LEDGER, REPAIR_LEDGER_HEADERS, "기록ID", payload.repair_ledger, ["비용"]);
      return jsonOut({
        ok: true,
        message: "수리내역 시트 저장 완료",
        spreadsheetName: ss.getName(),
        syncedAt: nowStr,
        saved: savedCnt
      });
    }

    if (payload.action === "upsert_kakao_log" && Array.isArray(payload.kakao_logs)) {
      const savedCnt = upsertRowsByKey(ss, SHEET_KAKAO_LOGS, KAKAO_LOG_HEADERS, "기록ID", payload.kakao_logs, ["호실연계건수", "수리연계건수"]);
      return jsonOut({
        ok: true,
        message: "카톡대화기록 시트 저장 완료",
        spreadsheetName: ss.getName(),
        syncedAt: nowStr,
        saved: savedCnt
      });
    }

    if (payload.action === "upsert_ai_qa" && Array.isArray(payload.ai_qa)) {
      const savedCnt = upsertRowsByKey(ss, SHEET_AI_QA, AI_QA_HEADERS, "저장ID", payload.ai_qa, []);
      return jsonOut({
        ok: true,
        message: "AI질의응답 시트 저장 완료",
        spreadsheetName: ss.getName(),
        syncedAt: nowStr,
        saved: savedCnt
      });
    }

    if (payload.action === "delete_ai_qa" && payload.record_id) {
      const delCnt = deleteRowByKey(ss, SHEET_AI_QA, "저장ID", payload.record_id);
      return jsonOut({
        ok: true,
        message: "AI질의응답 삭제 완료",
        spreadsheetName: ss.getName(),
        syncedAt: nowStr,
        deleted: delCnt
      });
    }

    const counts = {};

    if (Array.isArray(payload.contracts) && Array.isArray(payload.contract_headers)) {
      counts.contracts = writeSheetObjects(
        ss,
        SHEET_CONTRACTS,
        payload.contract_headers,
        payload.contracts,
        ["연락처", "호수", "계약시작일", "계약만기일", "당월수납일", "안내발송일", "기준년월"],
        ["보증금", "월세", "관리비"]
      );
    }

    if (Array.isArray(payload.payments) && Array.isArray(payload.payment_headers)) {
      counts.payments = writeSheetObjects(
        ss,
        SHEET_PAYMENTS,
        payload.payment_headers,
        payload.payments,
        ["호수", "수납일", "안내발송일"],
        ["수납금액"]
      );
    }

    if (Array.isArray(payload.repairs) && Array.isArray(payload.repair_headers)) {
      counts.repairs = writeSheetObjects(
        ss,
        SHEET_REPAIRS,
        payload.repair_headers,
        payload.repairs,
        ["호수", "수리일", "등록일시"],
        ["비용"]
      );
    }

    if (Array.isArray(payload.schedules) && Array.isArray(payload.schedule_headers)) {
      counts.schedules = writeSheetObjects(
        ss,
        SHEET_SCHEDULES,
        payload.schedule_headers,
        payload.schedules,
        ["호수", "일정일"],
        []
      );
    }

    if (payload.monthly_matrix && Array.isArray(payload.monthly_matrix.rows)) {
      counts.monthly_matrix = writeMonthlyMatrixSheet(ss, payload.monthly_matrix);
    }

    ensureRenewalsSheet(ss);
    if (Array.isArray(payload.renewals) && payload.renewals.length > 0) {
      counts.renewals = upsertRenewalsInSheet(ss, payload.renewals);
    } else {
      counts.renewals = Math.max(0, (ss.getSheetByName(SHEET_RENEWALS).getLastRow() || 1) - 1);
    }

    ensureSimpleLedgerSheet(ss, SHEET_REPAIR_LEDGER, REPAIR_LEDGER_HEADERS);
    if (Array.isArray(payload.repair_ledger) && payload.repair_ledger.length > 0) {
      counts.repair_ledger = upsertRowsByKey(ss, SHEET_REPAIR_LEDGER, REPAIR_LEDGER_HEADERS, "기록ID", payload.repair_ledger, ["비용"]);
    }

    ensureSimpleLedgerSheet(ss, SHEET_KAKAO_LOGS, KAKAO_LOG_HEADERS);
    if (Array.isArray(payload.kakao_logs) && payload.kakao_logs.length > 0) {
      counts.kakao_logs = upsertRowsByKey(ss, SHEET_KAKAO_LOGS, KAKAO_LOG_HEADERS, "기록ID", payload.kakao_logs, ["호실연계건수", "수리연계건수"]);
    }

    ensureSimpleLedgerSheet(ss, SHEET_AI_QA, AI_QA_HEADERS);
    if (Array.isArray(payload.ai_qa) && payload.ai_qa.length > 0) {
      counts.ai_qa = upsertRowsByKey(ss, SHEET_AI_QA, AI_QA_HEADERS, "저장ID", payload.ai_qa, []);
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


def build_monthly_matrix_payload(units: List[Dict[str, Any]], payments_raw: List[Dict[str, Any]], year: int) -> Dict[str, Any]:
    pay_by_cid: Dict[int, Dict[int, Tuple[int, str]]] = {}
    for p in payments_raw:
        if db.parse_int_safe(p.get("year")) != int(year):
            continue
        cid = db.parse_int_safe(p.get("contract_id"))
        mo = db.parse_int_safe(p.get("month"))
        if not cid or not (1 <= mo <= 12):
            continue
        is_paid = str(p.get("status") or "") == "Paid"
        amt = db.parse_int_safe(p.get("amount"))
        if is_paid and amt <= 0:
            amt = db.parse_int_safe(p.get("default_bill"))
        if not is_paid:
            amt = 0
        pdate = str(p.get("payment_date") or "").strip()
        pay_by_cid.setdefault(cid, {})[mo] = (amt, pdate)

    matrix_rows = []
    for u in units:
        cid = int(u["id"])
        m_map = pay_by_cid.get(cid, {})
        row_obj: Dict[str, Any] = {
            "dong": u["dong"],
            "room_disp": f"{u['room']}호",
            "tenant_name": u["tenant_name"],
            "last_date": "",
            "note": u["note"] or (
                f"입주 {u['start_date']} / 만기 {u['expiry_date']}"
                if u.get("start_date") else ""
            ),
        }
        latest_date = ""
        for m in range(1, 13):
            amt, pdate = m_map.get(m, (0, ""))
            row_obj[f"m{m}"] = amt
            if amt > 0 and pdate:
                latest_date = pdate
        row_obj["last_date"] = latest_date
        matrix_rows.append(row_obj)

    return {"year": int(year), "rows": matrix_rows}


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
        return False, "먼저 [⚙️ 설정/연동] 탭에서 Google Apps Script 웹앱 URL을 저장해 주세요."

    units = db.get_contracts_with_status(year, month)
    df_contracts = build_export_dataframe(units, year, month)
    contracts_payload = df_contracts.to_dict(orient="records")

    payments_raw = db.get_all_payments()
    payment_headers = [
        "contract_id", "동", "호수", "임차인명", "연도", "월", "상태", "수납금액", "수납일", "안내발송일"
    ]
    payments_payload = []
    for p in payments_raw:
        is_paid = p["status"] == "Paid"
        amt = db.parse_int_safe(p.get("amount"))
        if is_paid and amt <= 0:
            amt = db.parse_int_safe(p.get("default_bill"))
        payments_payload.append(
            {
                "contract_id": p["contract_id"],
                "동": p["dong"] or "",
                "호수": p["room"] or "",
                "임차인명": p["tenant_name"] or "",
                "연도": p["year"],
                "월": p["month"],
                "상태": "완납" if is_paid else "미납",
                "수납금액": amt if is_paid else 0,
                "수납일": p["payment_date"] or "",
                "안내발송일": p["alert_sent_date"] or "",
            }
        )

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

    monthly_matrix = build_monthly_matrix_payload(units, payments_raw, year)

    renewals_raw = db.list_renewals()
    renewals_payload = [renewal_row_to_sheet_dict(r) for r in renewals_raw]
    repair_ledger_payload = [repair_row_to_ledger_dict(r) for r in repairs_raw]
    kakao_logs_payload = [kakao_log_to_sheet_dict(k) for k in db.list_kakao_logs()]
    ai_qa_payload = [ai_qa_row_to_sheet_dict(q) for q in db.list_ai_qa_records()]

    body = {
        "contract_headers": CSV_COLUMNS,
        "contracts": contracts_payload,
        "payment_headers": payment_headers,
        "payments": payments_payload,
        "repair_headers": repair_headers,
        "repairs": repairs_payload,
        "schedule_headers": schedule_headers,
        "schedules": schedules_payload,
        "renewal_headers": RENEWAL_HEADERS,
        "renewals": renewals_payload,
        "repair_ledger": repair_ledger_payload,
        "kakao_logs": kakao_logs_payload,
        "ai_qa": ai_qa_payload,
        "monthly_matrix": monthly_matrix,
        "meta": {"year": year, "month": month, "exportedAt": datetime.datetime.now().isoformat()},
    }

    try:
        resp = requests.post(
            u,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=30,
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
            f"구글 시트 저장 완료! ({year}_월별수납금액표 · 임대현황 {counts.get('contracts', len(contracts_payload))}가구 · "
            f"수납이력 {counts.get('payments', len(payments_payload))}건 · "
            f"수리 {counts.get('repairs', len(repairs_payload))}건 · "
            f"일정 {counts.get('schedules', len(schedules_payload))}건 · "
            f"재계약이력 {counts.get('renewals', len(renewals_payload))}건)",
        )
    except requests.Timeout:
        return False, "구글 시트 저장 시간 초과(30초). 잠시 후 다시 시도해 주세요."
    except Exception as e:
        return False, f"구글 시트 저장 중 오류 발생: {e}"


def pull_from_google_sheet(url: str, year: int, month: int) -> Tuple[bool, str]:
    u = (url or "").strip()
    if not u.startswith("https://script.google.com/"):
        return False, "먼저 [⚙️ 설정/연동] 탭에서 Google Apps Script 웹앱 URL을 저장해 주세요."

    try:
        resp = requests.get(u, params={"action": "load", "year": year}, timeout=30, allow_redirects=True)
        ok, data, msg = _parse_apps_script_response(resp)
        if not ok:
            return False, msg

        contracts = data.get("contracts") or []
        payments = data.get("payments") or []
        repairs = data.get("repairs") or []
        schedules = data.get("schedules") or []
        brokers = data.get("brokers") or []
        renewals = data.get("renewals") or []
        repair_ledger = data.get("repair_ledger") or []
        kakao_logs = data.get("kakao_logs") or []
        ai_qa = data.get("ai_qa") or []
        monthly_matrix = data.get("monthly_matrix") or []
        matrix_year = db.parse_int_safe(data.get("matrixYear")) or year

        if brokers:
            db.replace_brokers_local(brokers)

        if not contracts:
            return False, "구글 시트 [임대현황_39가구]에 불러올 데이터가 없습니다. 먼저 [구글 시트로 저장]을 실행해 주세요."

        res = db.restore_contracts_and_optional_tables(
            contract_rows=contracts,
            year=year,
            month=month,
            payments_rows=payments if payments else None,
            repairs_rows=repairs if repairs else None,
            schedules_rows=schedules if schedules else None,
            monthly_matrix_rows=monthly_matrix if monthly_matrix else None,
            matrix_year=matrix_year,
            renewals_rows=renewals if renewals else None,
            repair_ledger_rows=repair_ledger if repair_ledger else None,
            kakao_logs_rows=kakao_logs if kakao_logs else None,
            ai_qa_rows=ai_qa if ai_qa else None,
        )
        now_str = data.get("syncedAt") or datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db.set_setting("last_sync_at", now_str)
        db.set_setting("last_sync_dir", "구글 시트에서 불러오기")
        return (
            True,
            f"구글 시트 불러오기 완료! (업데이트 {res['updated']}가구 · 신규 {res['inserted']}가구 · "
            f"수납반영 {res['payments_synced']}건 · 수리추가 {res['repairs_synced']}건 · "
            f"일정추가 {res['schedules_synced']}건 · 재계약이력 {res.get('renewals_synced', 0)}건)",
        )
    except requests.Timeout:
        return False, "구글 시트 불러오기 시간 초과(30초). 잠시 후 다시 시도해 주세요."
    except Exception as e:
        return False, f"구글 시트 불러오기 중 오류 발생: {e}"


def _build_primary_broker_list(raw_rows: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """'중개업소' 시트 행에서 구분='주력' 4곳(소망, 경희대, 루비, 브라운홈즈)을 안전하게 매핑합니다."""
    defaults = [dict(d) for d in DEFAULT_PRIMARY_BROKERS]
    if not raw_rows:
        return defaults

    # 구분 == '주력' 필터링 (시트에 구분 컬럼이 있는 경우 우선 적용)
    primary_rows = [
        r for r in raw_rows
        if str(r.get("구분") or r.get("category") or "").strip() == "주력"
    ]
    source_rows = primary_rows if primary_rows else raw_rows

    matched_indices = set()
    result = [dict(d) for d in defaults]

    def _apply_row(target: Dict[str, str], row: Dict[str, Any]) -> None:
        raw_name = str(row.get("업소명") or row.get("name") or "").strip()
        raw_url = str(row.get("바로가기URL") or row.get("URL") or row.get("url") or "").strip()
        mgr = str(row.get("담당자") or row.get("manager") or "").strip()
        phone = str(row.get("연락처") or row.get("phone") or "").strip()
        note = str(row.get("메모") or row.get("note") or "").strip()

        if raw_name:
            target["name"] = raw_name
        norm_url = normalize_broker_url(raw_url)
        target["raw_url"] = norm_url or raw_url
        # 시트에 저장된 개별 업소 URL을 우선 그대로 사용 (비어있거나 http 미시작 시에만 회기동 매물 폴백)
        if norm_url.startswith(("http://", "https://")):
            target["url"] = norm_url
        else:
            target["url"] = DEFAULT_BROKER_FALLBACK_URL
        target["manager"] = mgr
        target["phone"] = phone
        target["note"] = note

    # 1차: 기본 4곳(소망, 경희대, 루비, 브라운홈즈) 이름 포함 매칭
    for idx, item in enumerate(result):
        kw = item["short_name"]
        for r_i, row in enumerate(source_rows):
            if r_i in matched_indices:
                continue
            r_name = str(row.get("업소명") or row.get("name") or "").strip()
            if kw in r_name:
                _apply_row(item, row)
                matched_indices.add(r_i)
                break

    # 2차: 시트의 '주력' 행 중 아직 매칭되지 않은 행이 있고, 기본 슬롯 중 비어있는 곳이 있으면 보완
    unmatched = [row for r_i, row in enumerate(primary_rows) if r_i not in matched_indices]
    if unmatched:
        for item in result:
            if not item.get("manager") and not item.get("phone") and unmatched:
                # 기본 4곳이 이미 이름 매칭되지 않았을 때만 대체
                pass

    return result


def fetch_primary_brokers(url: str) -> List[Dict[str, str]]:
    """구글 시트 '중개업소' 탭에서 주력 4곳을 불러오며, 실패 시 로컬 캐시/기본 4곳으로 안전 폴백합니다."""
    u = (url or "").strip()
    if u.startswith("https://script.google.com/"):
        try:
            resp = requests.get(u, params={"action": "brokers"}, timeout=10, allow_redirects=True)
            ok, data, _ = _parse_apps_script_response(resp)
            if ok and isinstance(data.get("brokers"), list) and len(data["brokers"]) > 0:
                db.replace_brokers_local(data["brokers"])
                return _build_primary_broker_list(data["brokers"])
        except Exception:
            pass

    # 폴백 1: 로컬 SQLite 캐시
    try:
        cached = db.list_brokers_local()
        if cached:
            return _build_primary_broker_list(cached)
    except Exception:
        pass

    # 폴백 2: 기본 4곳 (소망, 경희대, 루비, 브라운홈즈)
    return [dict(d) for d in DEFAULT_PRIMARY_BROKERS]


def save_primary_broker_urls_to_sheet(
    url: str, broker_updates: List[Dict[str, str]]
) -> Tuple[bool, str]:
    """주력 중개업소 4곳의 개별 매물목록 URL을 로컬 DB 및 구글 시트 '중개업소' 탭에 즉시 저장합니다."""
    cleaned_updates = [
        {"short_name": item["short_name"], "url": normalize_broker_url(item.get("url", ""))}
        for item in broker_updates
    ]
    # 1. 로컬 SQLite 캐시 선반영 (기존 담당자/연락처/메모 유지)
    existing = db.list_brokers_local()
    if existing:
        by_kw = {item["short_name"]: item["url"] for item in cleaned_updates}
        merged = []
        matched_kws = set()
        for row in existing:
            r_copy = dict(row)
            for kw, new_u in by_kw.items():
                if kw in str(r_copy.get("name") or ""):
                    r_copy["url"] = new_u
                    matched_kws.add(kw)
                    break
            merged.append(r_copy)
        for item in cleaned_updates:
            if item["short_name"] not in matched_kws:
                merged.append(
                    {
                        "name": item["short_name"],
                        "category": "주력",
                        "manager": "",
                        "phone": "",
                        "url": item["url"],
                        "note": "",
                    }
                )
        db.replace_brokers_local(merged)
    else:
        db.replace_brokers_local(
            [
                {
                    "name": item["short_name"],
                    "category": "주력",
                    "manager": "",
                    "phone": "",
                    "url": item["url"],
                    "note": "",
                }
                for item in cleaned_updates
            ]
        )

    # 2. 구글 시트 '중개업소' 탭 업데이트
    u = (url or "").strip()
    if not u.startswith("https://script.google.com/"):
        return True, "로컬 DB에 저장되었습니다. (구글 시트 URL이 연결되면 시트에도 자동 저장됩니다.)"

    payload = {
        "action": "update_brokers",
        "broker_urls": cleaned_updates,
    }
    try:
        resp = requests.post(
            u,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=20,
            allow_redirects=True,
        )
        ok, data, msg = _parse_apps_script_response(resp)
        if not ok:
            return False, f"로컬 저장은 완료되었으나 구글 시트 반영 실패: {msg}"
        if isinstance(data.get("brokers"), list) and data["brokers"]:
            db.replace_brokers_local(data["brokers"])
        return True, f"구글 시트 '중개업소' 탭에 {data.get('updated', len(broker_updates))}곳 매물목록 URL 저장 완료!"
    except Exception as e:
        return False, f"구글 시트 저장 중 오류 발생: {e}"


# ==============================================================================
# 재계약이력(renewals) 구글 시트 전용 양방향 동기화
# ==============================================================================
MAX_SHEET_CELL_CHARS = 48000


def renewal_row_to_sheet_dict(r: Dict[str, Any]) -> Dict[str, Any]:
    att_data = str(r.get("attachment_data") or "")
    if len(att_data) > MAX_SHEET_CELL_CHARS:
        # 구글 시트 단일 셀 50,000자 제한 보호: 시트에는 메타 안내만 남기고 에러 방지
        att_data = json.dumps(
            [{"name": str(r.get("attachment_names") or ""), "oversized": True}],
            ensure_ascii=False,
        )
    return {
        "이력ID": str(r.get("history_id") or ""),
        "동": str(r.get("dong") or ""),
        "호수": str(r.get("room") or "").replace("호", "").strip(),
        "임차인명": str(r.get("tenant_name") or ""),
        "계약유형(정식재계약/약식문자연장)": str(r.get("contract_type") or "정식재계약"),
        "이전만기일": str(r.get("prev_expiry_date") or ""),
        "새시작일": str(r.get("new_start_date") or ""),
        "새만기일": str(r.get("new_expiry_date") or ""),
        "보증금": db.parse_int_safe(r.get("deposit", 0)),
        "월세": db.parse_int_safe(r.get("rent", 0)),
        "관리비": db.parse_int_safe(r.get("maintenance_fee", 0)),
        "진행상태": str(r.get("progress_status") or "만기임박(협의전)"),
        "약식문자내용": str(r.get("sms_content") or ""),
        "첨부파일명": str(r.get("attachment_names") or ""),
        "첨부파일데이터": att_data,
        "임대차신고여부": str(r.get("report_status") or "미완료"),
        "등록일시": str(r.get("created_at") or ""),
        "계약서상_만기일": str(r.get("contract_expiry_date") or r.get("prev_expiry_date") or ""),
        "퇴실희망일": str(r.get("desired_moveout_date") or ""),
        "임차인_희망사항": str(r.get("tenant_wish") or ""),
        "임대인_희망사항": str(r.get("landlord_wish") or ""),
        "중개업소_조정내용": str(r.get("broker_adjustment") or ""),
        "실무판단_및_조치사항": str(r.get("action_plan") or r.get("check_required") or ""),
    }


def fetch_renewals_from_sheet(url: str) -> Tuple[bool, int, str]:
    """구글 시트 '재계약이력' 탭을 읽어 로컬 SQLite renewals 테이블에 병합합니다."""
    u = (url or "").strip()
    if not u.startswith("https://script.google.com/"):
        return False, 0, "Apps Script URL 미연결"
    try:
        resp = requests.get(u, params={"action": "renewals"}, timeout=15, allow_redirects=True)
        ok, data, msg = _parse_apps_script_response(resp)
        if not ok:
            return False, 0, msg
        rows = data.get("renewals") or []
        cnt = db.sync_renewals_from_rows(rows)
        return True, cnt, f"재계약이력 {cnt}건 동기화 완료"
    except Exception as e:
        return False, 0, f"재계약이력 불러오기 오류: {e}"


def push_renewal_records_to_sheet(url: str, records: List[Dict[str, Any]]) -> Tuple[bool, str]:
    """1건 또는 여러 건의 재계약이력을 구글 시트 '재계약이력' 탭에 즉시 누적/업데이트합니다."""
    u = (url or "").strip()
    if not u.startswith("https://script.google.com/"):
        return True, "로컬 DB에 저장되었습니다. (구글 시트 URL 연결 시 시트에도 자동 저장)"
    if not records:
        return True, "저장할 이력이 없습니다."

    sheet_rows = [renewal_row_to_sheet_dict(r) for r in records]
    payload = {
        "action": "upsert_renewal",
        "renewals": sheet_rows,
    }
    try:
        resp = requests.post(
            u,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=25,
            allow_redirects=True,
        )
        ok, data, msg = _parse_apps_script_response(resp)
        if not ok:
            return False, f"구글 시트 '재계약이력' 반영 실패: {msg}"
        return True, f"구글 시트 '재계약이력' 탭에 {data.get('saved', len(sheet_rows))}건 저장 완료!"
    except Exception as e:
        return False, f"구글 시트 '재계약이력' 저장 중 오류: {e}"


def delete_renewal_from_sheet(url: str, history_id: str) -> Tuple[bool, str]:
    """구글 시트 '재계약이력' 탭에서 특정 이력ID 행을 삭제합니다."""
    u = (url or "").strip()
    if not u.startswith("https://script.google.com/"):
        return True, "로컬 DB에서 삭제되었습니다."
    payload = {
        "action": "delete_renewal",
        "history_id": str(history_id or "").strip(),
    }
    try:
        resp = requests.post(
            u,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=20,
            allow_redirects=True,
        )
        ok, _, msg = _parse_apps_script_response(resp)
        if not ok:
            return False, f"시트 삭제 실패: {msg}"
        return True, "구글 시트 '재계약이력'에서도 삭제 완료"
    except Exception as e:
        return False, f"시트 삭제 오류: {e}"


# ==============================================================================
# 수리내역(수리내역 탭) 및 카톡대화기록(카톡대화기록 탭) 구글 시트 전용 동기화
# ==============================================================================
def repair_row_to_ledger_dict(r: Dict[str, Any]) -> Dict[str, Any]:
    dong = str(r.get("dong") or "").strip()
    room = str(r.get("room") or "").replace("호", "").strip()
    if room in ("공통", "전체", "공용부"):
        target = f"{dong} 공용부" if dong in ("A동", "B동") else "전체 공용부"
    else:
        target = f"{dong} {room}호".strip()
    lid = str(r.get("ledger_id") or "").strip() or f"RP-ID-{r.get('id', '')}"
    return {
        "기록ID": lid,
        "대상": target,
        "동": dong,
        "호수": room,
        "발생일": str(r.get("repair_date") or ""),
        "수리항목": str(r.get("title") or ""),
        "상세내용": str(r.get("description") or ""),
        "비용": db.parse_int_safe(r.get("cost", 0)),
        "정산상태": str(r.get("settlement_status") or "정산완료"),
        "비고": str(r.get("note") or ""),
        "등록일시": str(r.get("created_at") or ""),
    }


def kakao_log_to_sheet_dict(k: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "기록ID": str(k.get("log_id") or ""),
        "업로드일시": str(k.get("uploaded_at") or ""),
        "파일명": str(k.get("file_names") or ""),
        "요약내용": str(k.get("summary_text") or ""),
        "호실연계건수": db.parse_int_safe(k.get("unit_count", 0)),
        "수리연계건수": db.parse_int_safe(k.get("repair_count", 0)),
        "공통메모": str(k.get("general_notes") or ""),
        "원문발췌": str(k.get("raw_excerpt") or "")[:3000],
    }


def push_repair_ledger_to_sheet(url: str, repair_rows: List[Dict[str, Any]]) -> Tuple[bool, str]:
    u = (url or "").strip()
    if not u.startswith("https://script.google.com/"):
        return True, "로컬 DB 저장 완료"
    if not repair_rows:
        return True, "저장할 수리내역 없음"
    payload = {
        "action": "upsert_repair_ledger",
        "repair_ledger": [repair_row_to_ledger_dict(r) for r in repair_rows],
    }
    try:
        resp = requests.post(
            u,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=25,
            allow_redirects=True,
        )
        ok, data, msg = _parse_apps_script_response(resp)
        if not ok:
            return False, f"수리내역 시트 반영 실패: {msg}"
        return True, f"수리내역 {data.get('saved', len(repair_rows))}건 저장"
    except Exception as e:
        return False, f"수리내역 시트 오류: {e}"


def push_kakao_log_to_sheet(url: str, log_rec: Dict[str, Any]) -> Tuple[bool, str]:
    u = (url or "").strip()
    if not u.startswith("https://script.google.com/"):
        return True, "로컬 DB 저장 완료"
    payload = {
        "action": "upsert_kakao_log",
        "kakao_logs": [kakao_log_to_sheet_dict(log_rec)],
    }
    try:
        resp = requests.post(
            u,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=20,
            allow_redirects=True,
        )
        ok, _, msg = _parse_apps_script_response(resp)
        if not ok:
            return False, f"카톡대화기록 시트 반영 실패: {msg}"
        return True, "카톡대화기록 저장 완료"
    except Exception as e:
        return False, f"카톡대화기록 시트 오류: {e}"


def fetch_kakao_logs_from_sheet(url: str) -> Tuple[bool, int, str]:
    u = (url or "").strip()
    if not u.startswith("https://script.google.com/"):
        return False, 0, "Apps Script URL 미연결"
    try:
        resp = requests.get(u, params={"action": "kakao_logs"}, timeout=15, allow_redirects=True)
        ok, data, msg = _parse_apps_script_response(resp)
        if not ok:
            return False, 0, msg
        cnt = db.sync_kakao_logs_from_rows(data.get("kakao_logs") or [])
        return True, cnt, f"카톡대화기록 {cnt}건 동기화 완료"
    except Exception as e:
        return False, 0, f"카톡대화기록 불러오기 오류: {e}"


# ==============================================================================
# 제미나이 AI 질의응답(AI질의응답 탭) 구글 시트 전용 동기화
# ==============================================================================
def ai_qa_row_to_sheet_dict(q: Dict[str, Any]) -> Dict[str, Any]:
    ans = str(q.get("answer") or q.get("AI답변") or "")
    if len(ans) > MAX_SHEET_CELL_CHARS:
        ans = ans[:MAX_SHEET_CELL_CHARS] + "\n...(구글 시트 셀 용량 제한으로 뒷부분 축약)"
    q_txt = str(q.get("question") or q.get("질문내용") or "")
    if len(q_txt) > 20000:
        q_txt = q_txt[:20000]
    return {
        "저장ID": str(q.get("record_id") or q.get("저장ID") or ""),
        "저장일시": str(q.get("saved_at") or q.get("저장일시") or ""),
        "제목": str(q.get("title") or q.get("제목") or ""),
        "질문내용": q_txt,
        "AI답변": ans,
        "데이터참고여부": str(q.get("used_data") or q.get("데이터참고여부") or "아니오"),
    }


def fetch_ai_qa_from_sheet(url: str) -> Tuple[bool, int, str]:
    u = (url or "").strip()
    if not u.startswith("https://script.google.com/"):
        return False, 0, "Apps Script URL 미연결"
    try:
        resp = requests.get(u, params={"action": "ai_qa"}, timeout=15, allow_redirects=True)
        ok, data, msg = _parse_apps_script_response(resp)
        if not ok:
            return False, 0, msg
        cnt = db.sync_ai_qa_from_rows(data.get("ai_qa") or [])
        return True, cnt, f"AI질의응답 {cnt}건 동기화 완료"
    except Exception as e:
        return False, 0, f"AI질의응답 불러오기 오류: {e}"


def push_ai_qa_records_to_sheet(url: str, records: List[Dict[str, Any]]) -> Tuple[bool, str]:
    u = (url or "").strip()
    if not u.startswith("https://script.google.com/"):
        return True, "로컬 DB에 저장되었습니다. (구글 시트 URL 연결 시 시트에도 자동 저장)"
    if not records:
        return True, "저장할 기록이 없습니다."
    payload = {
        "action": "upsert_ai_qa",
        "ai_qa": [ai_qa_row_to_sheet_dict(r) for r in records],
    }
    try:
        resp = requests.post(
            u,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=25,
            allow_redirects=True,
        )
        ok, data, msg = _parse_apps_script_response(resp)
        if not ok:
            return False, f"구글 시트 'AI질의응답' 반영 실패: {msg}"
        return True, f"구글 시트 'AI질의응답' 탭에 {data.get('saved', len(records))}건 저장 완료!"
    except Exception as e:
        return False, f"구글 시트 'AI질의응답' 저장 오류: {e}"


def delete_ai_qa_from_sheet(url: str, record_id: str) -> Tuple[bool, str]:
    u = (url or "").strip()
    if not u.startswith("https://script.google.com/"):
        return True, "로컬 DB에서 삭제되었습니다."
    payload = {
        "action": "delete_ai_qa",
        "record_id": str(record_id or "").strip(),
    }
    try:
        resp = requests.post(
            u,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=20,
            allow_redirects=True,
        )
        ok, _, msg = _parse_apps_script_response(resp)
        if not ok:
            return False, f"구글 시트 'AI질의응답' 삭제 실패: {msg}"
        return True, "구글 시트 'AI질의응답'에서도 삭제 완료"
    except Exception as e:
        return False, f"구글 시트 'AI질의응답' 삭제 오류: {e}"



