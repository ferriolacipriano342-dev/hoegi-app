import streamlit as st


def _fmt_man_kor(man: int) -> str:
    """만원 단위 숫자를 읽기 편한 한글 금액(예: 1억 6,500만원)으로 변환합니다."""
    val = int(round(man))
    if val <= 0:
        return "0원"
    if val >= 10000:
        eok = val // 10000
        rem = val % 10000
        return f"{eok:,}억 {rem:,}만원" if rem else f"{eok:,}억원"
    return f"{val:,}만원"


def _fmt_won_kor(won: int) -> str:
    val = int(round(won))
    if val <= 0:
        return "0원"
    if val >= 10000 and val % 10000 == 0:
        return _fmt_man_kor(val // 10000)
    return f"{val:,}원"


def _render_close_button(pos_key: str) -> None:
    if st.button(
        "✕ 전체화면 닫기 (대시보드로 돌아가기)",
        type="primary",
        use_container_width=True,
        key=f"close_fs_ref_{pos_key}",
    ):
        st.session_state["fullscreen_ref"] = None
        st.rerun()


def render_brokerage_fee_fullscreen() -> None:
    """📋 부동산 중개보수 요율표 및 간편 계산기 (2021년 10월 개정 공인중개사법 시행규칙 기준)"""
    _render_close_button("brokerage_top")

    st.markdown(
        '<div class="view-banner" style="margin-top:10px;">'
        '<div>'
        '<div class="view-banner-title">📋 부동산 중개보수 요율표 &amp; 간편 계산기</div>'
        '<div class="view-banner-sub">2021년 10월 개정 「공인중개사법 시행규칙」 기준 · 주택 임대차 · 매매·교환 · 오피스텔·상가·토지</div>'
        '</div>'
        '</div>',
        unsafe_allow_html=True,
    )

    # 1. 간편 중개보수 계산기 (주택 임대차 기준)
    st.markdown(
        '<div class="form-sec-title">🧮 간편 중개보수 계산기 (주택 임대차 기준)</div>',
        unsafe_allow_html=True,
    )
    calc_c1, calc_c2 = st.columns(2)
    with calc_c1:
        dep_man = st.number_input(
            "보증금 (만원)",
            min_value=0,
            max_value=500000,
            value=1000,
            step=100,
            key="ref_bf_deposit",
        )
    with calc_c2:
        rent_man = st.number_input(
            "월세 (만원) — 전세는 0 입력",
            min_value=0,
            max_value=10000,
            value=50,
            step=5,
            key="ref_bf_rent",
        )

    # 환산보증금 법정 산식: 보증금 + (월세 × 100), 단 합산액 5천만원 미만이면 보증금 + (월세 × 70) 재산정
    base_100 = int(dep_man) + int(rent_man) * 100
    if int(rent_man) > 0 and base_100 < 5000:
        converted_man = int(dep_man) + int(rent_man) * 70
        formula_note = f"5천만원 미만 특례 적용: 보증금({dep_man:,}) + 월세({rent_man:,})×70"
    elif int(rent_man) > 0:
        converted_man = base_100
        formula_note = f"기본 산식 적용: 보증금({dep_man:,}) + 월세({rent_man:,})×100"
    else:
        converted_man = int(dep_man)
        formula_note = "전세 보증금 기준"

    # 주택 임대차 구간별 상한요율 및 한도액
    if converted_man < 5000:
        bracket_lbl, rate_pct, cap_won = "5천만원 미만", 0.5, 200000
    elif converted_man < 10000:
        bracket_lbl, rate_pct, cap_won = "5천만원 ~ 1억원 미만", 0.4, 300000
    elif converted_man < 60000:
        bracket_lbl, rate_pct, cap_won = "1억원 ~ 6억원 미만", 0.3, None
    elif converted_man < 120000:
        bracket_lbl, rate_pct, cap_won = "6억원 ~ 12억원 미만", 0.4, None
    elif converted_man < 150000:
        bracket_lbl, rate_pct, cap_won = "12억원 ~ 15억원 미만", 0.5, None
    else:
        bracket_lbl, rate_pct, cap_won = "15억원 이상 (협의)", 0.6, None

    raw_fee_won = int(round(converted_man * 10000 * (rate_pct / 100.0)))
    max_fee_won = min(raw_fee_won, cap_won) if cap_won is not None else raw_fee_won
    cap_applied = cap_won is not None and raw_fee_won > cap_won
    vat_10 = int(round(max_fee_won * 0.1))

    cap_disp = _fmt_won_kor(cap_won) if cap_won is not None else "한도 없음"
    cap_sub = "한도액 적용됨" if cap_applied else ("구간 상한 한도" if cap_won else "상한요율 그대로 적용")

    st.markdown(
        '<div class="fin-strip" style="margin-top:8px;">'
        '<div class="fin-box" style="--fin-bg:#f2f5ff; --fin-bd:#d4ddfc; --fin-top:#6366f1;">'
        '<div class="fin-k">환산보증금</div>'
        f'<div class="fin-v" style="color:#3730a3;">{_fmt_man_kor(converted_man)}</div>'
        f'<div class="fin-sub">{formula_note}</div>'
        '</div>'
        '<div class="fin-box" style="--fin-bg:#eef9f8; --fin-bd:#c7eae6; --fin-top:#0d9488;">'
        '<div class="fin-k">적용 상한요율</div>'
        f'<div class="fin-v" style="color:#115e59;">{rate_pct}% 이내</div>'
        f'<div class="fin-sub">{bracket_lbl}</div>'
        '</div>'
        '<div class="fin-box" style="--fin-bg:#fdf7ee; --fin-bd:#f2dfc0; --fin-top:#d97706;">'
        '<div class="fin-k">구간 한도액</div>'
        f'<div class="fin-v" style="color:#92400e;">{cap_disp}</div>'
        f'<div class="fin-sub">{cap_sub}</div>'
        '</div>'
        '<div class="fin-box" style="--fin-bg:#eefaf3; --fin-bd:#c6ecd6; --fin-top:#10b981;">'
        '<div class="fin-k">최대 중개보수 (부가세 별도)</div>'
        f'<div class="fin-v" style="color:#065f46;">{max_fee_won:,}원</div>'
        f'<div class="fin-sub">일반과세 부가세(10%) 포함 시 {max_fee_won + vat_10:,}원</div>'
        '</div>'
        '</div>',
        unsafe_allow_html=True,
    )

    st.markdown("<div style='height:8px;'></div>", unsafe_allow_html=True)

    # 2. 주택 임대차 등 요율표
    st.markdown(
        '<div class="form-sec-title">🏠 주택 임대차 등 중개보수 요율표</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="full-table-wrap">'
        '<table class="luxury-table" style="min-width:520px;">'
        '<thead><tr>'
        '<th>거래금액 (환산보증금 기준)</th><th>상한요율</th><th>한도액</th><th>비고</th>'
        '</tr></thead>'
        '<tbody>'
        '<tr><td><b>5천만원 미만</b></td><td><b>0.5%</b></td><td><b>20만원</b></td><td>월세 합산 5천만 미만 시 ×70 재산정</td></tr>'
        '<tr><td><b>5천만원 이상 ~ 1억원 미만</b></td><td><b>0.4%</b></td><td><b>30만원</b></td><td>한도액 초과 불가</td></tr>'
        '<tr><td><b>1억원 이상 ~ 6억원 미만</b></td><td><b>0.3%</b></td><td>없음</td><td>상한요율 이내 협의</td></tr>'
        '<tr><td><b>6억원 이상 ~ 12억원 미만</b></td><td><b>0.4%</b></td><td>없음</td><td>상한요율 이내 협의</td></tr>'
        '<tr><td><b>12억원 이상 ~ 15억원 미만</b></td><td><b>0.5%</b></td><td>없음</td><td>상한요율 이내 협의</td></tr>'
        '<tr><td><b>15억원 이상</b></td><td><b>0.6% 이내 협의</b></td><td>없음</td><td>상한요율 이내 협의</td></tr>'
        '</tbody></table></div>',
        unsafe_allow_html=True,
    )

    st.markdown("<div style='height:10px;'></div>", unsafe_allow_html=True)

    # 3. 주택 매매·교환 요율표
    st.markdown(
        '<div class="form-sec-title">🏢 주택 매매 · 교환 중개보수 요율표</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="full-table-wrap">'
        '<table class="luxury-table" style="min-width:520px;">'
        '<thead><tr>'
        '<th>거래금액</th><th>상한요율</th><th>한도액</th><th>비고</th>'
        '</tr></thead>'
        '<tbody>'
        '<tr><td><b>5천만원 미만</b></td><td><b>0.6%</b></td><td><b>25만원</b></td><td>한도액 초과 불가</td></tr>'
        '<tr><td><b>5천만원 이상 ~ 2억원 미만</b></td><td><b>0.5%</b></td><td><b>80만원</b></td><td>한도액 초과 불가</td></tr>'
        '<tr><td><b>2억원 이상 ~ 9억원 미만</b></td><td><b>0.4%</b></td><td>없음</td><td>상한요율 이내 협의</td></tr>'
        '<tr><td><b>9억원 이상 ~ 12억원 미만</b></td><td><b>0.5%</b></td><td>없음</td><td>상한요율 이내 협의</td></tr>'
        '<tr><td><b>12억원 이상 ~ 15억원 미만</b></td><td><b>0.6%</b></td><td>없음</td><td>상한요율 이내 협의</td></tr>'
        '<tr><td><b>15억원 이상</b></td><td><b>0.7% 이내 협의</b></td><td>없음</td><td>상한요율 이내 협의</td></tr>'
        '</tbody></table></div>',
        unsafe_allow_html=True,
    )

    st.markdown("<div style='height:10px;'></div>", unsafe_allow_html=True)

    # 4. 오피스텔·상가·토지 요율표
    st.markdown(
        '<div class="form-sec-title">🏬 오피스텔 · 상가 · 토지 중개보수 요율표</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="full-table-wrap">'
        '<table class="luxury-table" style="min-width:540px;">'
        '<thead><tr>'
        '<th>구분</th><th>거래 유형</th><th>상한요율</th><th>적용 요건</th>'
        '</tr></thead>'
        '<tbody>'
        '<tr><td><b>주거용 오피스텔</b></td><td>매매 · 교환</td><td><b>0.5%</b></td><td class="note-col">전용면적 85㎡ 이하 &amp; 상·하수도 전용입식 부엌, 전용수세식 화장실 및 목욕시설 구비</td></tr>'
        '<tr><td><b>주거용 오피스텔</b></td><td>임대차 등</td><td><b>0.4%</b></td><td class="note-col">위 주거용 설비 요건 충족 시</td></tr>'
        '<tr><td><b>그 외 (상가 · 토지 · 비주거용 오피스텔 등)</b></td><td>매매 · 교환 · 임대차</td><td><b>0.9% 이내 협의</b></td><td class="note-col">중개의뢰인과 개업공인중개사가 상한요율 내에서 협의 결정</td></tr>'
        '</tbody></table></div>',
        unsafe_allow_html=True,
    )

    st.markdown(
        '<div class="unit-note" style="margin-top:12px;">'
        '💡 <b>안내:</b> 중개보수는 거래 당사자 쌍방으로부터 각각 받되, 한도는 법정 상한요율 및 한도액을 초과할 수 없습니다(부가가치세 별도). '
        '시·도 조례 개정 여부를 아래 국가법령정보센터에서 수시로 확인하세요.'
        '</div>',
        unsafe_allow_html=True,
    )

    st.markdown("<div style='height:10px;'></div>", unsafe_allow_html=True)
    st.link_button(
        "⚖️ 국가법령정보센터에서 최신 법령 개정 여부 확인 ↗",
        "https://www.law.go.kr",
        use_container_width=True,
    )
    st.markdown("<div style='height:8px;'></div>", unsafe_allow_html=True)
    _render_close_button("brokerage_bottom")


def render_small_tenant_fullscreen() -> None:
    """🏠 주택임대차보호법상 소액임차인의 범위 (2023년 2월 개정 주택임대차보호법 시행령 기준)"""
    _render_close_button("small_top")

    st.markdown(
        '<div class="view-banner" style="margin-top:10px;">'
        '<div>'
        '<div class="view-banner-title">🏠 주택임대차보호법상 소액임차인의 범위 &amp; 최우선변제금</div>'
        '<div class="view-banner-sub">2023년 2월 21일 시행 개정 「주택임대차보호법 시행령」 기준 · 회기동(서울특별시) 간편 판별기 포함</div>'
        '</div>'
        '</div>',
        unsafe_allow_html=True,
    )

    # 1. 회기동(서울특별시) 소액임차인 간편 판별기
    st.markdown(
        '<div class="form-sec-title">🔍 회기동(서울특별시) 소액임차인 간편 판별기</div>',
        unsafe_allow_html=True,
    )
    chk_c1, chk_c2 = st.columns([1.2, 1.8])
    with chk_c1:
        st_dep_man = st.number_input(
            "임차보증금 (만원)",
            min_value=0,
            max_value=300000,
            value=8000,
            step=500,
            key="ref_st_deposit",
        )
    with chk_c2:
        seoul_limit = 16500
        seoul_protect = 5500
        if int(st_dep_man) <= seoul_limit:
            actual_protect = min(int(st_dep_man), seoul_protect)
            st.markdown(
                '<div class="fin-box" style="--fin-bg:#eefaf3; --fin-bd:#86efac; --fin-top:#10b981; margin-top:4px;">'
                '<div class="fin-k">서울특별시(회기동) 판별 결과</div>'
                '<div class="fin-v" style="color:#065f46;">✅ 소액임차인 해당 (최우선변제 대상)</div>'
                f'<div class="fin-sub">입력 보증금 <b>{_fmt_man_kor(int(st_dep_man))}</b> ≤ 1억 6,500만원 · '
                f'최우선변제 보호 한도: <b>최대 {_fmt_man_kor(actual_protect)}</b> (서울 상한 5,500만원)</div>'
                '</div>',
                unsafe_allow_html=True,
            )
        else:
            over_man = int(st_dep_man) - seoul_limit
            st.markdown(
                '<div class="fin-box" style="--fin-bg:#fff4f6; --fin-bd:#fecdd3; --fin-top:#e11d48; margin-top:4px;">'
                '<div class="fin-k">서울특별시(회기동) 판별 결과</div>'
                '<div class="fin-v" style="color:#be123c;">❌ 소액임차인 기준 초과 (최우선변제 미해당)</div>'
                f'<div class="fin-sub">입력 보증금 <b>{_fmt_man_kor(int(st_dep_man))}</b> (기준 1억 6,500만원 대비 <b>+{over_man:,}만원 초과</b>) · '
                '전입신고 + 확정일자 기반 우선변제권 확인 필요</div>'
                '</div>',
                unsafe_allow_html=True,
            )

    st.markdown("<div style='height:10px;'></div>", unsafe_allow_html=True)

    # 2. 권역별 소액임차인 보증금 및 최우선변제금 기준표 (서울특별시·회기동 강조)
    st.markdown(
        '<div class="form-sec-title">🗺️ 권역별 소액임차인 보증금 및 최우선변제금 기준표 (2023.2.21. 시행)</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="full-table-wrap">'
        '<table class="luxury-table" style="min-width:560px;">'
        '<thead><tr>'
        '<th>지역 (권역 구분)</th><th>소액임차인 보증금 범위</th><th>최우선변제금 한도</th>'
        '</tr></thead>'
        '<tbody>'
        '<tr style="background:#eef2ff !important; border:2px solid #6366f1;">'
        '<td><b style="color:#1e3a8a; font-size:0.96rem;">⭐ 서울특별시 (회기동 해당)</b></td>'
        '<td><b style="color:#1e3a8a; font-size:0.96rem;">1억 6,500만 원 이하</b></td>'
        '<td><b style="color:#065f46; font-size:0.96rem;">5,500만 원 이하</b></td>'
        '</tr>'
        '<tr>'
        '<td class="note-col" style="text-align:center;"><b>수도권 과밀억제권역(서울 제외) · 세종 · 용인 · 화성 · 김포</b></td>'
        '<td><b>1억 4,500만 원 이하</b></td>'
        '<td><b>4,800만 원 이하</b></td>'
        '</tr>'
        '<tr>'
        '<td class="note-col" style="text-align:center;"><b>광역시(군 지역 제외) · 안산 · 광주 · 파주 · 이천 · 평택</b></td>'
        '<td><b>8,500만 원 이하</b></td>'
        '<td><b>2,800만 원 이하</b></td>'
        '</tr>'
        '<tr>'
        '<td class="note-col" style="text-align:center;"><b>그 밖의 지역</b></td>'
        '<td><b>7,500만 원 이하</b></td>'
        '<td><b>2,500만 원 이하</b></td>'
        '</tr>'
        '</tbody></table></div>',
        unsafe_allow_html=True,
    )

    st.markdown("<div style='height:12px;'></div>", unsafe_allow_html=True)

    # 3. 실무 핵심 유의사항 박스
    st.markdown(
        '<div style="background:#fffbeb; border:1.5px solid #f59e0b; border-left:5px solid #d97706; '
        'border-radius:14px; padding:15px 17px; color:#111827; line-height:1.7;">'
        '<div style="font-size:1.0rem; font-weight:900; color:#92400e; margin-bottom:8px;">⚠️ 임대차 실무 핵심 유의사항 (반드시 확인)</div>'
        '<div style="margin-bottom:8px;">'
        '<b>① 적용 기준 시점은 계약일이 아니라 「선순위 담보물권 설정일」입니다.</b><br/>'
        '소액임차인 범위와 최우선변제금은 임대차 계약 체결일이 아니라, 해당 주택 등기부등본상 '
        '<b>가장 앞선 선순위 담보물권(근저당권·담보가등기 등)이 설정된 날 당시의 주택임대차보호법 시행령</b> 기준이 적용됩니다. '
        '(예: 근저당권 설정일이 2023년 2월 21일 이전이라면 그 설정일 당시의 구 시행령 기준 적용)'
        '</div>'
        '<div style="margin-bottom:8px;">'
        '<b>② 최우선변제금은 주택가액(대지가액 포함)의 1/2 범위 내에서만 보호됩니다.</b><br/>'
        '경매 낙찰가 등 주택가액(대지가액 포함)의 <b>2분의 1</b>을 초과할 수 없습니다. '
        '특히 <b>회기동 다가구주택(39가구)처럼 소액임차인이 여러 명인 경우</b>, 전체 소액임차인 최우선변제금 합계가 '
        '주택가액의 1/2을 넘으면 각 보증금 비율에 따라 안분 배당됩니다.'
        '</div>'
        '<div>'
        '<b>③ 대항력 유지 요건:</b> 경매개시결정 등기 전까지 <b>주택 인도(점유) + 주민등록(전입신고)</b>을 갖추고 배당요구 종기까지 유지해야 최우선변제권이 인정됩니다.'
        '</div>'
        '</div>',
        unsafe_allow_html=True,
    )

    st.markdown("<div style='height:10px;'></div>", unsafe_allow_html=True)
    st.link_button(
        "⚖️ 국가법령정보센터에서 주택임대차보호법 시행령 확인 ↗",
        "https://www.law.go.kr",
        use_container_width=True,
    )
    st.markdown("<div style='height:8px;'></div>", unsafe_allow_html=True)
    _render_close_button("small_bottom")
