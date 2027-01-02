import datetime
import html as html_lib
import json
import re
from typing import Any, Dict, List, Optional, Tuple

import streamlit as st
import streamlit.components.v1 as components

import core_db as db
import core_kakao as kakao_mod
import core_renewals as renewals_mod

PRINT_VER = "2.0"

PRINTABLE_PAGES = {
    "총괄 대시보드",
    "table",
    "renewal",
    "kakao_progress",
    "repairs",
}


# ==============================================================================
# 1. 공통 A4 공식 서식 HTML/CSS 래퍼 (@page · 컬러/흑백 · 다중 페이지 표 머리글 반복)
# ==============================================================================
def _esc(val: Any) -> str:
    return html_lib.escape(str(val if val is not None else ""))


def _build_a4_html(
    doc_title: str,
    subtitle: str,
    summary_items: List[Tuple[str, str, str]],
    body_html: str,
    orientation: str = "portrait",
    color_mode: str = "color",
    printed_at: str = "",
    preview_wrapper: bool = False,
) -> str:
    is_land = orientation == "landscape"
    is_bw = color_mode == "bw"
    now_str = printed_at or datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    page_size = "A4 landscape" if is_land else "A4 portrait"
    paper_width = "297mm" if is_land else "210mm"
    paper_min_h = "205mm" if is_land else "285mm"

    # 컬러 서식 vs 흑백 절약 서식 팔레트
    if is_bw:
        c_brand = "#111827"
        c_accent = "#374151"
        c_head_bg = "#F3F4F6"
        c_head_fg = "#111827"
        c_tot_bg = "#F3F4F6"
        c_border = "#9CA3AF"
        c_muted = "#374151"
        c_kpi_bg = "#FFFFFF"
        badge_css = """
        .b-green, .b-blue, .b-amber, .b-red, .b-gray {
          background: #FFFFFF !important;
          color: #111827 !important;
          border: 1px solid #374151 !important;
        }
        .b-red { font-weight: 800 !important; border-width: 1.5px !important; }
        """
    else:
        c_brand = "#0F2942"
        c_accent = "#D4AF37"
        c_head_bg = "#F1F5F9"
        c_head_fg = "#0F2942"
        c_tot_bg = "#FAF6ED"
        c_border = "#CBD5E1"
        c_muted = "#334155"
        c_kpi_bg = "#F8FAFC"
        badge_css = """
        .b-green { background: #ECFDF5; color: #065F46; border: 1px solid #6EE7B7; }
        .b-blue  { background: #EFF6FF; color: #1D4ED8; border: 1px solid #93C5FD; }
        .b-amber { background: #FFFBEB; color: #92400E; border: 1px solid #FCD34D; }
        .b-red   { background: #FEF2F2; color: #B91C1C; border: 1px solid #FCA5A5; }
        .b-gray  { background: #F1F5F9; color: #334155; border: 1px solid #CBD5E1; }
        """

    # 요약 바 HTML
    summary_html = ""
    if summary_items:
        cols_n = max(1, min(len(summary_items), 4))
        cells = []
        for k, v, sub in summary_items:
            sub_div = f'<div class="sum-sub">{_esc(sub)}</div>' if sub else ""
            cells.append(
                f'<div class="sum-cell">'
                f'<div class="sum-k">{_esc(k)}</div>'
                f'<div class="sum-v">{_esc(v)}</div>'
                f'{sub_div}</div>'
            )
        summary_html = f'<div class="sum-grid" style="grid-template-columns: repeat({cols_n}, minmax(0, 1fr));">{"".join(cells)}</div>'

    # 미리보기 모드일 때만 상단 인쇄 툴바 및 회색 데스크 배경 표시 (실제 인쇄 시 자동 숨김)
    preview_chrome_css = (
        f"""
        body {{
          background: #E2E8F0;
          padding: 14px 12px 24px 12px;
        }}
        .preview-toolbar {{
          max-width: {paper_width};
          margin: 0 auto 10px auto;
          display: flex;
          justify-content: space-between;
          align-items: center;
          flex-wrap: wrap;
          gap: 8px;
          background: #0F2942;
          color: #FFFFFF;
          padding: 9px 14px;
          border-radius: 10px;
          box-shadow: 0 3px 10px rgba(15, 23, 42, 0.16);
        }}
        .preview-toolbar-info {{
          font-size: 12.5px;
          font-weight: 700;
          color: #E2E8F0;
        }}
        .preview-toolbar-btn {{
          background: linear-gradient(135deg, #2563EB 0%, #0D9488 100%);
          color: #FFFFFF;
          border: 1px solid rgba(255, 255, 255, 0.35);
          border-radius: 8px;
          padding: 7px 16px;
          font-size: 13px;
          font-weight: 800;
          cursor: pointer;
          box-shadow: 0 2px 8px rgba(0, 0, 0, 0.22);
        }}
        .preview-toolbar-btn:hover {{
          filter: brightness(1.08);
        }}
        .a4-sheet {{
          width: {paper_width};
          max-width: 100%;
          min-height: {paper_min_h};
          margin: 0 auto;
          background: #FFFFFF;
          padding: 13mm 12mm 14mm 12mm;
          border: 1px solid #CBD5E1;
          box-shadow: 0 10px 28px rgba(15, 23, 42, 0.16);
          border-radius: 4px;
        }}
        """
        if preview_wrapper
        else """
        body {
          background: #FFFFFF;
          padding: 0;
        }
        .preview-toolbar {
          display: flex;
          justify-content: space-between;
          align-items: center;
          background: #0F2942;
          color: #FFFFFF;
          padding: 10px 16px;
          margin-bottom: 12px;
        }
        .preview-toolbar-info { font-size: 13px; font-weight: 700; color: #E2E8F0; }
        .preview-toolbar-btn {
          background: #2563EB; color: #FFFFFF; border: 1px solid #93C5FD;
          border-radius: 8px; padding: 7px 16px; font-size: 13px; font-weight: 800; cursor: pointer;
        }
        .a4-sheet {
          width: 100%;
          background: #FFFFFF;
          padding: 6mm 6mm 8mm 6mm;
        }
        """
    )

    orient_kr = "A4 가로" if is_land else "A4 세로"
    mode_kr = "흑백 절약 서식" if is_bw else "컬러 서식"

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<title>{_esc(doc_title)}</title>
<link rel="stylesheet" as="style" crossorigin href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css" />
<style>
  @page {{
    size: {page_size};
    margin: 12mm 12mm 14mm 12mm;
  }}
  * {{
    box-sizing: border-box;
    -webkit-print-color-adjust: exact !important;
    print-color-adjust: exact !important;
  }}
  html, body {{
    margin: 0;
    color: #0F172A;
    font-family: 'Pretendard Variable', 'Pretendard', 'Malgun Gothic', 'Apple SD Gothic Neo', 'Noto Sans KR', sans-serif;
    font-size: 9.8pt;
    line-height: 1.48;
    -webkit-font-smoothing: antialiased;
  }}
  {preview_chrome_css}
  @media print {{
    html, body {{
      background: #FFFFFF !important;
      padding: 0 !important;
      margin: 0 !important;
    }}
    .no-print, .preview-toolbar {{
      display: none !important;
    }}
    .a4-sheet {{
      width: 100% !important;
      max-width: none !important;
      min-height: 0 !important;
      margin: 0 !important;
      padding: 0 !important;
      border: none !important;
      box-shadow: none !important;
      border-radius: 0 !important;
    }}
  }}

  /* 문서 공식 중앙 고급 헤더 (결재란 없음) */
  .doc-header {{
    text-align: center;
    border-bottom: 2.2px solid {c_brand};
    padding-bottom: 10px;
    margin-bottom: 12px;
    position: relative;
  }}
  .doc-header::after {{
    content: "";
    display: block;
    width: 68px;
    height: 2.5px;
    background: {c_accent if not is_bw else "#374151"};
    margin: 7px auto 0 auto;
    border-radius: 2px;
  }}
  .doc-eyebrow {{
    font-size: 7.8pt;
    font-weight: 800;
    letter-spacing: 0.16em;
    color: {c_accent if not is_bw else "#374151"};
    margin-bottom: 3px;
  }}
  .doc-title {{
    font-size: 16pt;
    font-weight: 800;
    color: {c_brand};
    letter-spacing: -0.025em;
    margin: 0 0 4px 0;
    line-height: 1.25;
  }}
  .doc-sub {{
    font-size: 8.6pt;
    font-weight: 600;
    color: {c_muted};
  }}

  /* 상단 요약 KPI 바 */
  .sum-grid {{
    display: grid;
    gap: 7px;
    margin-bottom: 13px;
    page-break-inside: avoid;
    break-inside: avoid;
  }}
  .sum-cell {{
    background: {c_kpi_bg};
    border: 1px solid {c_border};
    border-top: 2.5px solid {c_brand};
    border-radius: 6px;
    padding: 7px 10px;
  }}
  .sum-k {{
    font-size: 8pt;
    font-weight: 700;
    color: {c_muted};
    margin-bottom: 2px;
  }}
  .sum-v {{
    font-size: 12pt;
    font-weight: 800;
    color: #0F172A;
    font-variant-numeric: tabular-nums;
    line-height: 1.2;
  }}
  .sum-sub {{
    font-size: 7.6pt;
    font-weight: 600;
    color: {c_muted};
    margin-top: 2px;
  }}

  /* 섹션 제목 */
  .sec-h {{
    font-size: 10.5pt;
    font-weight: 800;
    color: {c_brand};
    border-left: 3.5px solid {c_brand};
    padding: 2px 0 2px 8px;
    margin: 12px 0 7px 0;
    page-break-after: avoid;
    break-after: avoid;
  }}

  /* 공식 보고서 표 */
  table.rep-tbl {{
    width: 100%;
    border-collapse: collapse;
    font-size: 8.8pt;
    margin-bottom: 10px;
  }}
  table.rep-tbl.compact {{
    font-size: 7.8pt;
  }}
  table.rep-tbl.kp-tbl {{
    font-size: {"8.7pt" if is_land else "8.1pt"};
    table-layout: fixed;
  }}
  table.rep-tbl.kp-tbl th {{
    padding: 5px 4px;
    font-size: {"8.5pt" if is_land else "7.9pt"};
  }}
  table.rep-tbl.kp-tbl td {{
    padding: 5px 4px;
    line-height: 1.38;
    word-break: keep-all;
    overflow-wrap: break-word;
  }}
  .cmp-cur-ln {{
    color: {c_muted};
    font-size: {"8.0pt" if is_land else "7.5pt"};
    font-weight: 600;
  }}
  .cmp-cur-ln b {{
    color: #0F172A;
    font-weight: 700;
  }}
  .cmp-ong-ln {{
    color: {"#111827" if is_bw else "#1D4ED8"};
    font-size: {"8.2pt" if is_land else "7.7pt"};
    font-weight: 800;
    margin-top: 2px;
  }}
  .cmp-bar {{
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
    align-items: center;
    gap: 8px;
    background: {c_kpi_bg};
    border: 1px solid {c_border};
    border-radius: 5px;
    padding: 6px 9px;
    margin-bottom: 6px;
  }}
  .cmp-bar-k {{
    font-size: 7.4pt;
    font-weight: 700;
    color: {c_muted};
  }}
  .cmp-bar-v {{
    font-size: 8.6pt;
    font-weight: 800;
    color: #0F172A;
    margin-top: 1px;
  }}
  .cmp-bar-v.ong {{
    color: {"#111827" if is_bw else "#1E3A8A"};
  }}
  .cmp-bar-mid {{
    text-align: center;
    padding: 0 4px;
  }}
  /* 2x2 구조화 실무 판단 4칸 그리드 */
  .prac-grid {{
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 6px;
    margin-top: 5px;
  }}
  .prac-box {{
    border: 1px solid {c_border};
    border-radius: 5px;
    padding: 6px 8px;
    background: #FFFFFF;
  }}
  .prac-box.action {{
    background: {"#F3F4F6" if is_bw else "#FEF2F2"};
    border-color: {"#374151" if is_bw else "#FCA5A5"};
  }}
  .prac-k {{
    font-size: 7.4pt;
    font-weight: 800;
    color: {c_brand};
    margin-bottom: 2px;
  }}
  .prac-box.action .prac-k {{
    color: {"#111827" if is_bw else "#B91C1C"};
  }}
  .prac-v {{
    font-size: 8.3pt;
    line-height: 1.42;
    color: #0F172A;
    font-weight: 500;
    word-break: keep-all;
  }}
  .prac-box.action .prac-v {{
    font-weight: 700;
  }}
  table.rep-tbl thead {{
    display: table-header-group;
  }}
  table.rep-tbl tr {{
    page-break-inside: avoid;
    break-inside: avoid;
  }}
  table.rep-tbl th {{
    background: {c_head_bg};
    color: {c_head_fg};
    font-weight: 800;
    border: 1px solid {c_border};
    padding: 5px 5px;
    text-align: center;
    white-space: nowrap;
  }}
  table.rep-tbl td {{
    border: 1px solid {c_border};
    padding: 5px 5px;
    vertical-align: middle;
    color: #0F172A;
    font-weight: 500;
    word-break: keep-all;
  }}
  table.rep-tbl td.num {{
    text-align: right;
    font-variant-numeric: tabular-nums;
    font-weight: 700;
    white-space: nowrap;
  }}
  table.rep-tbl td.ctr {{
    text-align: center;
    white-space: nowrap;
  }}
  table.rep-tbl tr.tot-row td {{
    background: {c_tot_bg};
    font-weight: 800;
    border-top: 1.5px solid {c_brand};
  }}

  /* 호실·이력 블록 카드 (페이지 넘김 보호) */
  .room-block {{
    border: 1px solid {c_border};
    border-left: 3.5px solid {c_brand};
    border-radius: 6px;
    padding: 8px 10px;
    margin-bottom: 8px;
    background: #FFFFFF;
    page-break-inside: avoid;
    break-inside: avoid;
  }}
  .room-block-head {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
    padding-bottom: 5px;
    margin-bottom: 5px;
    border-bottom: 1px solid #E2E8F0;
  }}
  .room-block-title {{
    font-size: 10pt;
    font-weight: 800;
    color: #0F172A;
  }}
  .room-block-meta {{
    font-size: 8.2pt;
    font-weight: 600;
    color: {c_muted};
  }}
  .room-entry {{
    font-size: 8.7pt;
    line-height: 1.48;
    color: #0F172A;
    padding: 3px 0;
  }}
  .room-entry + .room-entry {{
    border-top: 1px dashed #CBD5E1;
    margin-top: 4px;
    padding-top: 5px;
  }}

  /* 상태 배지 */
  .badge {{
    display: inline-block;
    padding: 1px 7px;
    border-radius: 999px;
    font-size: 7.5pt;
    font-weight: 800;
    white-space: nowrap;
  }}
  {badge_css}

  /* 하단 공식 푸터 */
  .doc-footer {{
    margin-top: 14px;
    padding-top: 6px;
    border-top: 1px solid {c_border};
    display: flex;
    justify-content: space-between;
    font-size: 7.8pt;
    font-weight: 600;
    color: {c_muted};
  }}
</style>
</head>
<body>
  <div class="preview-toolbar no-print">
    <div class="preview-toolbar-info">📄 A4 인쇄 미리보기 · {orient_kr} · {mode_kr}</div>
    <button type="button" class="preview-toolbar-btn" onclick="window.print()">🖨️ 바로 A4 인쇄하기 (PDF 저장)</button>
  </div>

  <div class="a4-sheet">
    <div class="doc-header">
      <div class="doc-eyebrow">HOEGI ASSET MANAGEMENT · 39 UNITS</div>
      <h1 class="doc-title">{_esc(doc_title)}</h1>
      <div class="doc-sub">{_esc(subtitle)}</div>
    </div>

    {summary_html}
    {body_html}

    <div class="doc-footer">
      <span>회기동 39가구 임대관리 시스템 공식 출력물</span>
      <span>출력일시: {_esc(now_str)}</span>
    </div>
  </div>
</body>
</html>"""


# ==============================================================================
# 2. 5개 주요 메뉴별 A4 보고서 콘텐츠 빌더
# ==============================================================================
def _build_dashboard_report(
    units: List[Dict[str, Any]],
    metrics: Dict[str, Any],
    sel_year: int,
    sel_month: int,
) -> Tuple[str, str, List[Tuple[str, str, str]], str]:
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    title = f"회기동 39가구 임대관리 총괄 현황 보고서 ({sel_year}년 {sel_month}월)"
    subtitle = f"기준 연·월: {sel_year}년 {sel_month}월 · 출력일시: {now_str}"

    summary = [
        ("총 보증금 합계", db.format_eok(metrics["total_deposit"]), db.format_won(metrics["total_deposit"])),
        ("월 임대료(월세) 합계", db.format_manwon(metrics["total_rent"]), db.format_won(metrics["total_rent"])),
        ("월 관리비 합계", db.format_manwon(metrics["total_maint"]), f"월 청구 합계 {db.format_manwon(metrics['expected_total'])}"),
        (f"{sel_month}월 수납 완료", db.format_manwon(metrics["paid_total"]), f"수납률 {metrics['collection_rate']}% ({metrics['paid_count']}/{metrics['occupied_count']}호)"),
    ]

    # 1. 운영 리스크 현황
    risk_html = (
        '<div class="sec-h">1. 운영 리스크 현황</div>'
        '<table class="rep-tbl">'
        '<thead><tr><th>입주 현황</th><th>당월 미납 호실</th><th>2개월 이내 만기</th><th>임대차신고 미완료</th></tr></thead>'
        '<tbody><tr>'
        f'<td class="ctr"><b>{metrics["occupied_count"]} / {metrics["total_count"]}호</b> (입주율 {metrics["occupancy_rate"]}% · 공실 {metrics["vacant_count"]}호)</td>'
        f'<td class="ctr"><b>{metrics["unpaid_count"]}호</b> (미납 {db.format_manwon(metrics["unpaid_total"])})</td>'
        f'<td class="ctr"><b>{metrics["expiring_2m_count"]}호</b> (만료경과 {metrics["expired_count"]}호 포함)</td>'
        f'<td class="ctr"><b>{metrics["unreported_count"]}호</b> (입주 {metrics["occupied_count"]}호 중)</td>'
        '</tr></tbody></table>'
    )

    # 2. 동별 총괄 요약표
    dong_rows = db.compute_dong_subtotals(units)
    d_trs = []
    for dr in dong_rows:
        cls = ' class="tot-row"' if dr["is_total"] else ""
        lbl = "전체 합계" if dr["is_total"] else dr["label"].replace("🏠 ", "").replace("🏢 ", "").replace("⭐ ", "").strip()
        d_trs.append(
            f'<tr{cls}>'
            f'<td class="ctr"><b>{_esc(lbl)}</b> ({dr["total_count"]}호)</td>'
            f'<td class="num">{db.format_eok(dr["deposit"])}<br/><span style="font-size:7.6pt;color:#475569;font-weight:500;">{dr["deposit"]:,}원</span></td>'
            f'<td class="num">{dr["rent"]:,}</td>'
            f'<td class="num">{dr["maint"]:,}</td>'
            f'<td class="num">{dr["total_target"]:,}</td>'
            f'<td class="num">{dr["total_collected"]:,}</td>'
            f'<td class="num">{dr["total_unpaid"]:,}</td>'
            f'<td class="ctr">{dr["unpaid_count"]} / {dr["total_count"]}</td>'
            f'<td class="ctr"><b>{dr["rate"]}%</b></td>'
            f'</tr>'
        )
    dong_html = (
        '<div class="sec-h">2. 동별 총괄 요약표 (단위: 원)</div>'
        '<table class="rep-tbl">'
        '<thead><tr><th>구분</th><th>총 보증금</th><th>월세</th><th>관리비</th><th>당월 청구 합계</th><th>수납액</th><th>미납액</th><th>미납 호수</th><th>수납률</th></tr></thead>'
        f'<tbody>{"".join(d_trs)}</tbody></table>'
    )

    # 3. 주요 현장 알림 (카톡방 진행 중 + 공용부/미정산 수리)
    kp_groups = kakao_mod.get_kakao_progress_room_groups(units)
    ongoing_kp = [g for g in kp_groups if not g["is_done"]]
    common_rep = db.list_common_or_unsettled_repairs()
    unsettled_rep = [r for r in common_rep if str(r.get("settlement_status") or "정산완료") in ("영수증대기", "정산예정")]

    alert_rows = []
    for g in ongoing_kp[:12]:
        chk = f" [확인필요: {g['needs_check_text']}]" if g.get("needs_check_text") else ""
        alert_rows.append(
            f'<tr><td class="ctr"><span class="badge b-blue">카톡 진행중</span></td>'
            f'<td class="ctr"><b>{_esc(g["room_label"])}</b> ({_esc(g["tenant_name"])})</td>'
            f'<td class="ctr">{_esc(g["progress_status"])}</td>'
            f'<td>{_esc(g["category_label"])}{_esc(chk)}</td>'
            f'<td class="ctr">{_esc(g["latest_date"])}</td></tr>'
        )
    for r in unsettled_rep[:10]:
        rm_s = str(r.get("room") or "공용부")
        rm_disp = rm_s if rm_s in ("공통", "전체", "공용부") or rm_s.endswith("호") else f"{rm_s}호"
        alert_rows.append(
            f'<tr><td class="ctr"><span class="badge b-amber">수리 미정산</span></td>'
            f'<td class="ctr"><b>{_esc(r.get("dong") or "공통")} {_esc(rm_disp)}</b></td>'
            f'<td class="ctr">{_esc(r.get("settlement_status") or "")}</td>'
            f'<td>{_esc(r.get("title") or "")} ({db.format_won(r.get("cost", 0)) if db.parse_int_safe(r.get("cost", 0)) > 0 else "비용 미확인"})</td>'
            f'<td class="ctr">{_esc(r.get("repair_date") or "")}</td></tr>'
        )
    if not alert_rows:
        alert_rows.append('<tr><td colspan="5" class="ctr" style="padding:10px;color:#475569;">현재 미완료된 현장 진행 건이나 미정산 수리 내역이 없습니다.</td></tr>')

    alert_html = (
        f'<div class="sec-h">3. 주요 현장 알림 (카톡 진행중 {len(ongoing_kp)}건 · 수리 미정산 {len(unsettled_rep)}건)</div>'
        '<table class="rep-tbl">'
        '<thead><tr><th style="width:14%;">구분</th><th style="width:20%;">대상 호실</th><th style="width:16%;">현재 상태</th><th>주요 내용</th><th style="width:13%;">최근일</th></tr></thead>'
        f'<tbody>{"".join(alert_rows)}</tbody></table>'
    )

    return title, subtitle, summary, risk_html + dong_html + alert_html


def _build_full_table_report(
    units: List[Dict[str, Any]],
    sel_year: int,
    sel_month: int,
) -> Tuple[str, str, List[Tuple[str, str, str]], str]:
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    t_dong = str(st.session_state.get("tbl_dong_flt") or "전체")
    t_stat = str(st.session_state.get("tbl_stat_flt") or "전체")
    t_q = str(st.session_state.get("tbl_q") or "").strip()

    rows = []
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
            hay = f"{u['room_label']} {u['tenant_name']} {u['phone']} {u['note']}".lower()
            if t_q.lower() not in hay:
                continue
        rows.append(u)

    flt_desc = f"동: {t_dong} · 상태: {t_stat}" + (f" · 검색: '{t_q}'" if t_q else "")
    title = f"회기동 전체 39가구 임대차 통합 현황표 ({sel_year}년 {sel_month}월)"
    subtitle = f"기준 연·월: {sel_year}년 {sel_month}월 · 적용 필터({flt_desc}) · 출력일시: {now_str}"

    tot_dep = sum(u["deposit"] for u in rows)
    tot_rent = sum(u["rent"] for u in rows)
    tot_maint = sum(u["maintenance_fee"] for u in rows)
    paid_cnt = sum(1 for u in rows if u["is_paid"])
    occ_cnt = sum(1 for u in rows if not u["is_vacant"])

    summary = [
        ("표시 호실", f"{len(rows)}호", f"입주 {occ_cnt}호 · 공실 {len(rows) - occ_cnt}호"),
        ("보증금 합계", db.format_eok(tot_dep), db.format_won(tot_dep)),
        ("월세 · 관리비 합계", db.format_manwon(tot_rent + tot_maint), f"월세 {tot_rent:,} / 관리비 {tot_maint:,}"),
        (f"{sel_month}월 수납", f"{paid_cnt} / {occ_cnt}호", f"미납 {max(0, occ_cnt - paid_cnt)}호"),
    ]

    trs = []
    for u in rows:
        pay_badge = (
            '<span class="badge b-gray">공실</span>'
            if u["is_vacant"]
            else (
                '<span class="badge b-green">완납</span>'
                if u["is_paid"]
                else '<span class="badge b-red">미납</span>'
            )
        )
        rep_badge = (
            '<span class="badge b-green">완료</span>'
            if u["report_status"] == "완료"
            else ('<span class="badge b-gray">제외</span>' if u["report_status"] == "대상아님" else '<span class="badge b-amber">미완료</span>')
        )
        period = f"{u['start_date'] or '-'} ~ {u['expiry_date'] or '-'}"
        pdate_s = f" ({u['payment_date'][5:]})" if u.get("is_paid") and len(str(u.get("payment_date") or "")) >= 10 else ""
        trs.append(
            f'<tr>'
            f'<td class="ctr"><b>{_esc(u["room_label"])}</b></td>'
            f'<td class="ctr">{_esc(u["tenant_name"])}</td>'
            f'<td class="ctr">{_esc(u["phone"] or "-")}</td>'
            f'<td class="ctr">{_esc(u["occupancy_status"])}</td>'
            f'<td class="num">{u["deposit"]:,}</td>'
            f'<td class="num">{u["rent"]:,}</td>'
            f'<td class="num">{u["maintenance_fee"]:,}</td>'
            f'<td class="num">{u["rent"] + u["maintenance_fee"]:,}</td>'
            f'<td class="ctr">{_esc(period)}</td>'
            f'<td class="ctr">{rep_badge}</td>'
            f'<td class="ctr">{pay_badge}{_esc(pdate_s)}</td>'
            f'<td style="font-size:7.4pt;">{_esc(u["note"] or "")}</td>'
            f'</tr>'
        )
    trs.append(
        f'<tr class="tot-row">'
        f'<td class="ctr" colspan="4">합계 ({len(rows)}가구 · 입주 {occ_cnt}호 · 완납 {paid_cnt}호)</td>'
        f'<td class="num">{tot_dep:,}</td>'
        f'<td class="num">{tot_rent:,}</td>'
        f'<td class="num">{tot_maint:,}</td>'
        f'<td class="num">{tot_rent + tot_maint:,}</td>'
        f'<td colspan="4" class="ctr">보증금 {db.format_eok(tot_dep)} · 월 합계 {db.format_won(tot_rent + tot_maint)}</td>'
        f'</tr>'
    )

    body_html = (
        '<table class="rep-tbl compact">'
        '<thead><tr>'
        '<th>동·호실</th><th>임차인명</th><th>연락처</th><th>상태</th>'
        '<th>보증금</th><th>월세</th><th>관리비</th><th>월 합계</th>'
        '<th>계약기간</th><th>신고</th><th>당월수납</th><th>비고</th>'
        '</tr></thead>'
        f'<tbody>{"".join(trs)}</tbody></table>'
    )
    return title, subtitle, summary, body_html


def _build_renewal_report(
    units: List[Dict[str, Any]],
    sel_year: int,
    sel_month: int,
    scope: str = "room",
) -> Tuple[str, str, List[Tuple[str, str, str]], str]:
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    all_renewals = db.list_renewals()
    sel_dong = str(st.session_state.get("renewal_selected_dong") or "")
    sel_room = str(st.session_state.get("renewal_selected_room") or "").replace("호", "").strip()

    matched_unit = next(
        (u for u in units if u["dong"] == sel_dong and str(u["room"]).replace("호", "").strip() == sel_room),
        units[0] if units else None,
    )

    if scope == "room" and matched_unit is not None:
        d_val = matched_unit["dong"]
        r_val = str(matched_unit["room"]).replace("호", "").strip()
        room_hist = db.list_renewals(d_val, r_val)
        title = f"회기동 {d_val} {r_val}호 ({matched_unit['tenant_name']}) 재계약·연장 누적 이력 보고서"
        subtitle = f"기준 연·월: {sel_year}년 {sel_month}월 · 누적 이력 {len(room_hist)}건 · 출력일시: {now_str}"

        summary = [
            ("보증금", db.format_manwon(matched_unit["deposit"]), db.format_won(matched_unit["deposit"])),
            ("월세 · 관리비", f"{db.format_manwon(matched_unit['rent'])} / {db.format_manwon(matched_unit['maintenance_fee'])}", f"월 합계 {db.format_won(matched_unit['rent'] + matched_unit['maintenance_fee'])}"),
            ("현재 계약기간", f"{matched_unit['start_date'] or '-'} ~ {matched_unit['expiry_date'] or '-'}", f"임대차신고: {matched_unit['report_status']}"),
            ("누적 재계약·연장", f"{len(room_hist)}건", f"연락처: {matched_unit.get('phone') or '-'}"),
        ]

        blocks = []
        if not room_hist:
            blocks.append(
                '<div class="room-block"><div class="room-entry" style="text-align:center;color:#475569;padding:12px;">'
                '등록된 재계약·연장 누적 이력이 없습니다.</div></div>'
            )
        else:
            for idx, rec in enumerate(room_hist, 1):
                prog = str(rec.get("progress_status") or "")
                b_cls = "b-green" if prog in ("문자합의완료", "계약서작성완료", "임대차신고완료") else "b-blue"
                sms_txt = str(rec.get("sms_content") or "").strip()
                sms_html = (
                    f'<div class="room-entry" style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:4px;padding:5px 8px;margin-top:4px;white-space:pre-wrap;">{_esc(sms_txt)}</div>'
                    if sms_txt
                    else ""
                )
                att_s = str(rec.get("attachment_names") or "").strip()
                att_html = f'<div class="room-entry"><b>첨부파일:</b> {_esc(att_s)}</div>' if att_s else ""
                blocks.append(
                    f'<div class="room-block">'
                    f'<div class="room-block-head">'
                    f'<div class="room-block-title">#{idx} {_esc(rec.get("contract_type") or "")} · 등록일 {_esc(str(rec.get("created_at") or "")[:16])}</div>'
                    f'<div><span class="badge {b_cls}">{_esc(prog)}</span> <span class="badge b-gray">신고: {_esc(rec.get("report_status") or "미완료")}</span></div>'
                    f'</div>'
                    f'<div class="room-entry">'
                    f'<b>이전 만기일:</b> {_esc(rec.get("prev_expiry_date") or "-")} &nbsp;→&nbsp; '
                    f'<b>새 계약기간:</b> {_esc(rec.get("new_start_date") or "-")} ~ {_esc(rec.get("new_expiry_date") or "-")}<br/>'
                    f'<b>보증금/월세/관리비:</b> {db.format_won(rec.get("deposit", 0))} / {db.format_won(rec.get("rent", 0))} / {db.format_won(rec.get("maintenance_fee", 0))}'
                    f'</div>'
                    f'{sms_html}{att_html}'
                    f'</div>'
                )

        body_html = '<div class="sec-h">누적 재계약·연장 상세 이력 (최신순)</div>' + "".join(blocks)
        return title, subtitle, summary, body_html

    # 전체 호실 재계약·연장 종합 요약표
    title = f"회기동 39가구 재계약·연장 전체 누적 요약 보고서 ({sel_year}년 {sel_month}월)"
    subtitle = f"기준 연·월: {sel_year}년 {sel_month}월 · 전체 누적 {len(all_renewals)}건 · 출력일시: {now_str}"
    done_cnt = sum(1 for r in all_renewals if str(r.get("progress_status") or "") in ("문자합의완료", "계약서작성완료", "임대차신고완료"))
    ing_cnt = len(all_renewals) - done_cnt
    rooms_cnt = len({(r.get("dong"), r.get("room")) for r in all_renewals})
    summary = [
        ("전체 누적 이력", f"{len(all_renewals)}건", f"대상 호실 {rooms_cnt}호"),
        ("완료 건수", f"{done_cnt}건", "합의·계약서·신고 완료"),
        ("진행 중 건수", f"{ing_cnt}건", "협의전 · 연장협의중"),
        ("기준일", datetime.date.today().isoformat(), "최신 등록일 순"),
    ]
    trs = []
    for r in all_renewals:
        prog = str(r.get("progress_status") or "")
        b_cls = "b-green" if prog in ("문자합의완료", "계약서작성완료", "임대차신고완료") else "b-blue"
        period = f"{r.get('new_start_date') or '-'} ~ {r.get('new_expiry_date') or '-'}"
        memo_short = str(r.get("sms_content") or "").replace("\n", " ").strip()[:80]
        trs.append(
            f'<tr>'
            f'<td class="ctr">{_esc(str(r.get("created_at") or "")[:10])}</td>'
            f'<td class="ctr"><b>{_esc(r.get("dong") or "")} {_esc(r.get("room") or "")}호</b></td>'
            f'<td class="ctr">{_esc(r.get("tenant_name") or "")}</td>'
            f'<td class="ctr">{_esc(r.get("contract_type") or "")}</td>'
            f'<td class="ctr">{_esc(period)}</td>'
            f'<td class="num">{db.format_manwon(r.get("deposit", 0))} / {db.format_manwon(r.get("rent", 0))}</td>'
            f'<td class="ctr"><span class="badge {b_cls}">{_esc(prog)}</span></td>'
            f'<td style="font-size:7.8pt;">{_esc(memo_short)}</td>'
            f'</tr>'
        )
    if not trs:
        trs.append('<tr><td colspan="8" class="ctr" style="padding:12px;">등록된 재계약·연장 이력이 없습니다.</td></tr>')
    body_html = (
        '<div class="sec-h">전체 호실 재계약·연장 누적 목록 (최신순)</div>'
        '<table class="rep-tbl compact">'
        '<thead><tr><th>등록일</th><th>동·호실</th><th>임차인</th><th>유형</th><th>새 계약기간</th><th>보증금/월세</th><th>진행상태</th><th>메모 요약</th></tr></thead>'
        f'<tbody>{"".join(trs)}</tbody></table>'
    )
    return title, subtitle, summary, body_html


def _build_kakao_progress_report(
    units: List[Dict[str, Any]],
    sel_year: int,
    sel_month: int,
) -> Tuple[str, str, List[Tuple[str, str, str]], str]:
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    groups = kakao_mod.get_kakao_progress_room_groups(units)
    ongoing_cnt = sum(1 for g in groups if not g["is_done"])
    done_cnt = sum(1 for g in groups if g["is_done"])
    chk_cnt = sum(1 for g in groups if g["needs_check_text"])

    raw_flt = str(st.session_state.get("kp_dlg_filter") or "전체")
    if raw_flt.startswith("진행중"):
        flt_label = "진행중"
        shown = [g for g in groups if not g["is_done"]]
    elif raw_flt.startswith("완료"):
        flt_label = "완료"
        shown = [g for g in groups if g["is_done"]]
    elif raw_flt.startswith("확인필요"):
        flt_label = "확인필요"
        shown = [g for g in groups if g["needs_check_text"]]
    else:
        flt_label = "전체"
        shown = groups

    title = "회기동 39가구 카톡방 진행·완료 종합현황 보고서"
    subtitle = f"기준 연·월: {sel_year}년 {sel_month}월 · 적용 필터: {flt_label} ({len(shown)}호) · 출력일시: {now_str}"

    summary = [
        ("전체 호실", f"{len(groups)}호", f"출력 대상 {len(shown)}호 ({flt_label})"),
        ("진행중", f"{ongoing_cnt}호", "협의 · 퇴실 · 중개 · 공실"),
        ("완료", f"{done_cnt}호", "문자합의 · 계약서 · 신고완료"),
        ("확인필요", f"{chk_cnt}호", "추가 확인·조치 요망"),
    ]

    # 1) 호별 한눈에 요약표 (만기·퇴실일 빠른 순 · 8열 레이아웃 자동 최적화)
    sum_trs = []
    for g in shown:
        st_b = '<span class="badge b-green">완료</span>' if g["is_done"] else '<span class="badge b-blue">진행중</span>'
        chk_b = f'<span class="badge b-red" style="white-space:normal;border-radius:5px;display:inline-block;text-align:left;line-height:1.3;">{_esc(g["needs_check_text"])}</span>' if g.get("needs_check_text") else "-"
        lc = g.get("lease_cmp") or {}
        dtone = lc.get("diff_tone", "missing")
        dbadge_cls = "b-blue" if dtone == "changed" else ("b-green" if dtone == "freeze" else "b-gray")
        cmp_cell = (
            f'<div class="cmp-cur-ln">현) <b>{_esc(lc.get("current_short", "-"))}</b></div>'
            f'<div class="cmp-ong-ln">진) {_esc(lc.get("ongoing_short", "진행조건 미기재"))} '
            f'<span class="badge {dbadge_cls}" style="font-size:6.8pt;padding:0 5px;margin-left:2px;">{_esc(lc.get("diff_badge", "미기재"))}</span>'
            f'</div>'
        )
        sum_trs.append(
            f'<tr>'
            f'<td class="ctr"><b>{_esc(g["room_label"])}</b></td>'
            f'<td class="ctr">{_esc(g["tenant_name"])}</td>'
            f'<td class="ctr">{_esc(g["category_label"])}</td>'
            f'<td class="ctr">{_esc(g.get("target_date") or "-")}</td>'
            f'<td>{cmp_cell}</td>'
            f'<td class="ctr">{st_b}<br/><span style="font-size:7.2pt;">{_esc(g["progress_status"])}</span></td>'
            f'<td style="font-size:7.4pt;">{chk_b}</td>'
            f'<td class="ctr" style="font-size:7.5pt;">{_esc(g["latest_date"])}</td>'
            f'</tr>'
        )
    if not sum_trs:
        sum_trs.append('<tr><td colspan="8" class="ctr" style="padding:12px;">선택한 필터에 해당하는 호실이 없습니다.</td></tr>')

    overview_tbl = (
        '<div class="sec-h">1. 호별 진행·완료 요약표 (만기·퇴실일 빠른 순)</div>'
        '<table class="rep-tbl kp-tbl">'
        '<colgroup>'
        '<col style="width:9%;"/>'
        '<col style="width:7.5%;"/>'
        '<col style="width:8.5%;"/>'
        '<col style="width:10.5%;"/>'
        '<col style="width:24.5%;"/>'
        '<col style="width:11%;"/>'
        '<col style="width:20%;"/>'
        '<col style="width:9%;"/>'
        '</colgroup>'
        '<thead><tr>'
        '<th>동·호실</th><th>임차인</th><th>구분</th><th>만기·퇴실일</th>'
        '<th>임대조건 비교 (현→진행)</th><th>진행상태</th><th>확인필요 사항</th><th>업로드일</th>'
        '</tr></thead>'
        f'<tbody>{"".join(sum_trs)}</tbody></table>'
    )

    # 2) 호별 상세 진행 내역 (구조화 2단 비교 바 + 4칸 실무 판단 그리드 · page-break-inside: avoid)
    detail_blocks = []
    for g in shown:
        st_b = '<span class="badge b-green">완료</span>' if g["is_done"] else '<span class="badge b-blue">진행중</span>'
        cat_lbl = str(g.get("category_label") or "")
        cat_cls = "b-red" if ("공실" in cat_lbl or "조기" in cat_lbl) else ("b-amber" if ("퇴실" in cat_lbl or "중개" in cat_lbl) else "b-blue")
        cat_b = f'<span class="badge {cat_cls}">{_esc(cat_lbl)}</span>'
        lc = g.get("lease_cmp") or {}
        dtone = lc.get("diff_tone", "missing")
        dbadge_cls = "b-blue" if dtone == "changed" else ("b-green" if dtone == "freeze" else "b-gray")

        pf = g.get("practical") or kakao_mod.extract_practical_fields(g["records"][0], g.get("unit"))
        dt_meta = f"계약만기 <b>{_esc(pf['contract_expiry'])}</b>"
        if pf["desired_moveout"] and pf["desired_moveout"] != "-":
            dt_meta += f" · 퇴실·이사희망 <b>{_esc(pf['desired_moveout'])}</b>"

        cmp_bar = (
            '<div class="cmp-bar">'
            '<div>'
            '<div class="cmp-bar-k">현 임차인 조건</div>'
            f'<div class="cmp-bar-v">{_esc(lc.get("current_full", "-"))}</div>'
            '</div>'
            '<div class="cmp-bar-mid">'
            '<div style="font-weight:800;font-size:9.5pt;line-height:1;">→</div>'
            f'<span class="badge {dbadge_cls}" style="margin-top:2px;">{_esc(lc.get("diff_full", "진행조건 미기재"))}</span>'
            '</div>'
            '<div style="text-align:right;">'
            '<div class="cmp-bar-k">진행 중 조건</div>'
            f'<div class="cmp-bar-v ong">{_esc(lc.get("ongoing_full", "진행조건 미기재"))}</div>'
            '</div>'
            '</div>'
        )

        prac_grid = (
            '<div class="prac-grid">'
            '<div class="prac-box">'
            '<div class="prac-k">임차인 희망사항</div>'
            f'<div class="prac-v">{_esc(pf["tenant_wish"])}</div>'
            '</div>'
            '<div class="prac-box">'
            '<div class="prac-k">임대인 희망·방침</div>'
            f'<div class="prac-v">{_esc(pf["landlord_wish"])}</div>'
            '</div>'
            '<div class="prac-box">'
            '<div class="prac-k">중개업소 조정·의뢰내용</div>'
            f'<div class="prac-v">{_esc(pf["broker_adjustment"])}</div>'
            '</div>'
            '<div class="prac-box action">'
            '<div class="prac-k">실무 판단 및 즉시 조치사항</div>'
            f'<div class="prac-v">{_esc(pf["action_plan"])}</div>'
            '</div>'
            '</div>'
        )

        prev_lines = []
        for prev_rec in g["records"][1:]:
            p_dt = str(prev_rec.get("created_at") or "")[:10] or "-"
            p_pf = kakao_mod.extract_practical_fields(prev_rec, g.get("unit"))
            p_txt = p_pf["tenant_wish"] if p_pf["tenant_wish"] != "-" else p_pf["action_plan"]
            prev_lines.append(
                f'<div class="room-entry" style="font-size:7.9pt;color:#334155;">'
                f'<b>이전 기록 ({_esc(p_dt)})</b> · {_esc(prev_rec.get("progress_status") or "")}: {_esc(p_txt)}</div>'
            )

        detail_blocks.append(
            f'<div class="room-block">'
            f'<div class="room-block-head">'
            f'<div><span class="room-block-title">{_esc(g["room_label"])} · {_esc(g["tenant_name"])}</span> {cat_b} '
            f'<span class="room-block-meta" style="margin-left:6px;">{dt_meta}</span></div>'
            f'<div>{st_b} <span class="room-block-meta" style="margin-left:4px;">{_esc(g["progress_status"])} · 업로드 {_esc(g["latest_date"])}</span></div>'
            f'</div>'
            f'{cmp_bar}'
            f'{prac_grid}'
            f'{"".join(prev_lines)}'
            f'</div>'
        )

    detail_sec = (
        '<div class="sec-h">2. 호별 상세 진행·합의 내역</div>' + "".join(detail_blocks)
        if detail_blocks
        else ""
    )
    return title, subtitle, summary, overview_tbl + detail_sec


def _build_repairs_report(
    sel_year: int,
    sel_month: int,
) -> Tuple[str, str, List[Tuple[str, str, str]], str]:
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    repairs = db.list_repairs()
    yr_flt = str(st.session_state.get("rep_yr_flt") or "전체")
    shown = [
        r for r in repairs
        if yr_flt == "전체" or str(r.get("repair_date") or "").startswith(yr_flt)
    ]

    tot_cost = sum(db.parse_int_safe(r.get("cost", 0)) for r in shown)
    unsettled = [r for r in shown if str(r.get("settlement_status") or "정산완료") in ("영수증대기", "정산예정")]
    unsettled_cost = sum(db.parse_int_safe(r.get("cost", 0)) for r in unsettled)
    common_cnt = sum(
        1 for r in shown
        if str(r.get("room") or "") in ("공통", "전체", "공용부") or str(r.get("dong") or "") in ("공통", "전체")
    )

    yr_lbl = f"{yr_flt}년" if yr_flt != "전체" else "전체 기간"
    title = f"회기동 39가구 수리·보수 및 정산 내역 보고서 ({yr_lbl})"
    subtitle = f"기준 연·월: {sel_year}년 {sel_month}월 · 조회 범위: {yr_lbl} ({len(shown)}건) · 출력일시: {now_str}"

    summary = [
        ("수리 건수", f"{len(shown)}건", f"조회 범위: {yr_lbl}"),
        ("수리 비용 합계", db.format_manwon(tot_cost), db.format_won(tot_cost)),
        ("미정산 건수", f"{len(unsettled)}건", f"미정산액 {db.format_won(unsettled_cost)}" if unsettled_cost else "영수증대기 · 정산예정"),
        ("공용부 수리", f"{common_cnt}건", f"개별 호실 {len(shown) - common_cnt}건"),
    ]

    trs = []
    for r in shown:
        rm_s = str(r.get("room") or "공용부")
        rm_disp = rm_s if rm_s in ("공통", "전체", "공용부") or rm_s.endswith("호") else f"{rm_s}호"
        s_st = str(r.get("settlement_status") or "정산완료")
        b_cls = "b-red" if s_st == "영수증대기" else ("b-amber" if s_st == "정산예정" else "b-green")
        cost_v = db.parse_int_safe(r.get("cost", 0))
        cost_str = f"{cost_v:,}" if cost_v > 0 else "미확인"
        trs.append(
            f'<tr>'
            f'<td class="ctr">{_esc(r.get("repair_date") or "-")}</td>'
            f'<td class="ctr"><b>{_esc(r.get("dong") or "공통")} {_esc(rm_disp)}</b></td>'
            f'<td class="ctr">{_esc(r.get("category") or "보수공사/수리")}</td>'
            f'<td><b>{_esc(r.get("title") or "")}</b></td>'
            f'<td style="font-size:8pt;">{_esc(r.get("description") or "-")}</td>'
            f'<td class="num">{cost_str}</td>'
            f'<td class="ctr"><span class="badge {b_cls}">{_esc(s_st)}</span></td>'
            f'</tr>'
        )
    if not trs:
        trs.append('<tr><td colspan="7" class="ctr" style="padding:12px;">해당 기간에 등록된 수리·보수 내역이 없습니다.</td></tr>')
    else:
        trs.append(
            f'<tr class="tot-row">'
            f'<td colspan="5" class="ctr">합계 ({len(shown)}건 · 미정산 {len(unsettled)}건)</td>'
            f'<td class="num">{tot_cost:,}원</td>'
            f'<td class="ctr">-</td>'
            f'</tr>'
        )

    body_html = (
        '<div class="sec-h">수리·보수 및 정산 상세 내역표 (단위: 원)</div>'
        '<table class="rep-tbl">'
        '<thead><tr>'
        '<th style="width:12%;">발생일</th><th style="width:14%;">대상</th><th style="width:12%;">분류</th>'
        '<th style="width:18%;">수리항목</th><th>상세내역</th><th style="width:12%;">비용</th><th style="width:11%;">정산상태</th>'
        '</tr></thead>'
        f'<tbody>{"".join(trs)}</tbody></table>'
    )
    return title, subtitle, summary, body_html


def generate_report_html_for_page(
    page_key: str,
    units: List[Dict[str, Any]],
    metrics: Dict[str, Any],
    sel_year: int,
    sel_month: int,
    orientation: str = "portrait",
    color_mode: str = "color",
    renewal_scope: str = "room",
    preview_wrapper: bool = False,
) -> Tuple[str, str]:
    """(doc_title, full_a4_html)를 반환합니다."""
    if page_key == "총괄 대시보드":
        title, sub, summary, body = _build_dashboard_report(units, metrics, sel_year, sel_month)
    elif page_key == "table":
        title, sub, summary, body = _build_full_table_report(units, sel_year, sel_month)
    elif page_key == "renewal":
        title, sub, summary, body = _build_renewal_report(units, sel_year, sel_month, scope=renewal_scope)
    elif page_key == "kakao_progress":
        title, sub, summary, body = _build_kakao_progress_report(units, sel_year, sel_month)
    elif page_key == "repairs":
        title, sub, summary, body = _build_repairs_report(sel_year, sel_month)
    else:
        title, sub, summary, body = _build_dashboard_report(units, metrics, sel_year, sel_month)

    full_html = _build_a4_html(
        doc_title=title,
        subtitle=sub,
        summary_items=summary,
        body_html=body,
        orientation=orientation,
        color_mode=color_mode,
        preview_wrapper=preview_wrapper,
    )
    return title, full_html


# ==============================================================================
# 3. 전용 'A4 인쇄 미리보기' 모달 (@st.dialog, width="large")
# ==============================================================================
def _render_direct_print_button(print_html: str, uid: str) -> None:
    """
    클릭 시 전용 인쇄 창(window.open) 또는 팝업 차단 시 숨김 iframe을 열어
    사이드바·메뉴 없이 순수 A4 보고서만 바로 인쇄(PDF 저장)합니다.
    """
    js_doc = json.dumps(print_html, ensure_ascii=False)
    safe_uid = re.sub(r"[^A-Za-z0-9_]", "_", uid)
    components.html(
        f"""
<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"/>
<style>
  html, body {{ margin: 0; padding: 0; background: transparent; overflow: hidden; }}
  * {{ box-sizing: border-box; }}
  .pbtn {{
    width: 100%; height: 42px; border-radius: 9px; border: 1px solid #0F2942;
    background: linear-gradient(135deg, #0F2942 0%, #1D4ED8 100%);
    color: #FFFFFF; font-family: 'Pretendard','Noto Sans KR',sans-serif;
    font-size: 13.5px; font-weight: 800; cursor: pointer;
    box-shadow: 0 3px 10px rgba(15, 41, 66, 0.22);
    transition: filter 0.15s ease, transform 0.15s ease;
  }}
  .pbtn:hover {{ filter: brightness(1.08); }}
  .pbtn:active {{ transform: scale(0.99); }}
</style></head>
<body>
  <button id="printBtn_{safe_uid}" type="button" class="pbtn">🖨️ 바로 A4 인쇄하기 (PDF 저장)</button>
  <script>
    (function() {{
      const docHtml = {js_doc};
      const btn = document.getElementById("printBtn_{safe_uid}");
      function printViaHiddenIframe() {{
        const ifr = document.createElement("iframe");
        ifr.style.position = "fixed";
        ifr.style.right = "0";
        ifr.style.bottom = "0";
        ifr.style.width = "0";
        ifr.style.height = "0";
        ifr.style.border = "0";
        document.body.appendChild(ifr);
        const w = ifr.contentWindow;
        w.document.open();
        w.document.write(docHtml);
        w.document.close();
        setTimeout(function() {{
          try {{
            w.focus();
            w.print();
          }} catch (e) {{}}
          setTimeout(function() {{
            try {{ document.body.removeChild(ifr); }} catch (e) {{}}
          }}, 1500);
        }}, 350);
      }}
      if (btn) {{
        btn.addEventListener("click", function() {{
          let w = null;
          try {{
            w = window.open("", "_blank", "width=1020,height=780");
          }} catch (e) {{
            w = null;
          }}
          if (w && w.document) {{
            w.document.open();
            w.document.write(docHtml);
            w.document.close();
            w.focus();
            setTimeout(function() {{
              try {{ w.print(); }} catch (e) {{}}
            }}, 350);
          }} else {{
            // 스마트폰/팝업 차단 환경에서는 숨김 iframe으로 즉시 인쇄 대화상자 호출
            printViaHiddenIframe();
          }}
        }});
      }}
    }})();
  </script>
</body></html>
        """,
        height=46,
    )


@st.dialog("🖨️ A4 인쇄 미리보기 및 출력", width="large")
def show_a4_print_preview_dialog(
    page_key: str,
    units: List[Dict[str, Any]],
    metrics: Dict[str, Any],
    sel_year: int,
    sel_month: int,
) -> None:
    default_orient_idx = 1 if page_key == "table" else 0
    orient_key = f"a4_orient_{page_key}"

    if page_key == "renewal":
        opt_c1, opt_c2, opt_c3 = st.columns([1.15, 1.05, 1.3])
    else:
        opt_c1, opt_c2 = st.columns([1.2, 1.1])
        opt_c3 = None

    with opt_c1:
        orient_choice = st.radio(
            "용지 방향",
            ["A4 세로 (기본)", "A4 가로 (넓은 표용)"],
            index=default_orient_idx,
            horizontal=True,
            key=orient_key,
        )
    with opt_c2:
        color_choice = st.radio(
            "인쇄 색상",
            ["컬러 서식", "흑백 절약 서식"],
            index=0,
            horizontal=True,
            key=f"a4_color_{page_key}",
        )

    renewal_scope = "room"
    if opt_c3 is not None:
        sel_d = str(st.session_state.get("renewal_selected_dong") or "")
        sel_r = str(st.session_state.get("renewal_selected_room") or "").replace("호", "").strip()
        room_tag = f"{sel_d} {sel_r}호" if sel_d and sel_r else "선택 호실"
        with opt_c3:
            rn_scope_lbl = st.radio(
                "출력 범위",
                [f"{room_tag} 상세", "전체 호실 요약"],
                index=0,
                horizontal=True,
                key="a4_renewal_scope",
            )
            renewal_scope = "room" if rn_scope_lbl.endswith("상세") else "all"

    orientation = "landscape" if "가로" in orient_choice else "portrait"
    color_mode = "bw" if "흑백" in color_choice else "color"

    doc_title, standalone_html = generate_report_html_for_page(
        page_key=page_key,
        units=units,
        metrics=metrics,
        sel_year=sel_year,
        sel_month=sel_month,
        orientation=orientation,
        color_mode=color_mode,
        renewal_scope=renewal_scope,
        preview_wrapper=False,
    )
    _, preview_html = generate_report_html_for_page(
        page_key=page_key,
        units=units,
        metrics=metrics,
        sel_year=sel_year,
        sel_month=sel_month,
        orientation=orientation,
        color_mode=color_mode,
        renewal_scope=renewal_scope,
        preview_wrapper=True,
    )

    safe_fname = re.sub(r"[^0-9A-Za-z가-힣_\-]", "_", doc_title)[:48] or "회기동_보고서"
    date_tag = datetime.date.today().strftime("%Y%m%d")

    act_c1, act_c2 = st.columns([1.35, 1.0])
    with act_c1:
        _render_direct_print_button(standalone_html, uid=f"{page_key}_{orientation}_{color_mode}")
    with act_c2:
        st.download_button(
            "📄 인쇄용 HTML 파일 저장",
            data=standalone_html.encode("utf-8"),
            file_name=f"{date_tag}_{safe_fname}.html",
            mime="text/html; charset=utf-8",
            use_container_width=True,
            key=f"a4_dl_html_{page_key}_{orientation}_{color_mode}",
        )

    st.caption(
        "아래 미리보기는 실제 A4 용지 비율로 구성되었습니다. 인쇄 창에서 [대상: PDF로 저장]을 선택하면 "
        "공식 PDF 보고서로도 바로 저장할 수 있습니다."
    )
    components.html(preview_html, height=620, scrolling=True)
