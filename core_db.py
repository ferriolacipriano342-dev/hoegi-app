import datetime
import os
import re
import shutil
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MOBILE_DB_PATH = os.path.join(BASE_DIR, "임대관리_스마트폰용.db")
CLOUD_FALLBACK_DB_PATH = os.path.join(BASE_DIR, "rental_management.db")
UPLOAD_REPAIR_DIR = os.path.join(BASE_DIR, "임대관리_스마트폰_업로드", "repairs")

DEFAULT_PRO_GOOGLE_EMAIL = "ferriolacipriano342@gmail.com"
DEFAULT_LAW_OC_ID = "sdgpks21"
APP_PUBLIC_URL = "https://twlxfvbliagbpo96tnpvri.streamlit.app/"


def get_active_db_path() -> str:
    if os.path.exists(MOBILE_DB_PATH):
        return MOBILE_DB_PATH
    if os.path.exists(CLOUD_FALLBACK_DB_PATH):
        return CLOUD_FALLBACK_DB_PATH
    return MOBILE_DB_PATH


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(get_active_db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_tables() -> None:
    os.makedirs(UPLOAD_REPAIR_DIR, exist_ok=True)
    conn = get_db()
    cur = conn.cursor()

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS contracts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dong TEXT NOT NULL,
            room TEXT NOT NULL,
            tenant_name TEXT NOT NULL,
            deposit INTEGER DEFAULT 0,
            rent INTEGER DEFAULT 0,
            maintenance_fee INTEGER DEFAULT 0,
            expiry_date TEXT,
            note TEXT,
            phone TEXT DEFAULT '',
            start_date TEXT DEFAULT '',
            report_status TEXT DEFAULT '미완료',
            occupancy_status TEXT DEFAULT '입주'
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            contract_id INTEGER,
            year INTEGER,
            month INTEGER,
            status TEXT DEFAULT 'Unpaid',
            payment_date TEXT,
            alert_sent_date TEXT,
            FOREIGN KEY (contract_id) REFERENCES contracts(id) ON DELETE CASCADE
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dong TEXT,
            room TEXT,
            title TEXT,
            event_date TEXT,
            description TEXT
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS repairs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dong TEXT,
            room TEXT,
            repair_date TEXT,
            category TEXT,
            title TEXT,
            description TEXT,
            cost INTEGER DEFAULT 0,
            photo_path TEXT DEFAULT '',
            receipt_path TEXT DEFAULT '',
            created_at TEXT
        )
        """
    )
    cur.execute(
        "CREATE TABLE IF NOT EXISTS app_assets (key TEXT PRIMARY KEY, mime TEXT, b64 TEXT)"
    )
    cur.execute(
        "CREATE TABLE IF NOT EXISTS law_search_cache (cache_key TEXT PRIMARY KEY, json_data TEXT)"
    )
    cur.execute(
        "CREATE TABLE IF NOT EXISTS law_detail_cache (detail_key TEXT PRIMARY KEY, json_data TEXT)"
    )
    cur.execute(
        "CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT DEFAULT '')"
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS brokers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category TEXT DEFAULT '주력',
            manager TEXT DEFAULT '',
            phone TEXT DEFAULT '',
            url TEXT DEFAULT '',
            note TEXT DEFAULT ''
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS renewals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            history_id TEXT UNIQUE NOT NULL,
            dong TEXT NOT NULL,
            room TEXT NOT NULL,
            tenant_name TEXT DEFAULT '',
            contract_type TEXT DEFAULT '정식재계약',
            prev_expiry_date TEXT DEFAULT '',
            new_start_date TEXT DEFAULT '',
            new_expiry_date TEXT DEFAULT '',
            deposit INTEGER DEFAULT 0,
            rent INTEGER DEFAULT 0,
            maintenance_fee INTEGER DEFAULT 0,
            progress_status TEXT DEFAULT '만기임박(협의전)',
            sms_content TEXT DEFAULT '',
            attachment_names TEXT DEFAULT '',
            attachment_data TEXT DEFAULT '',
            report_status TEXT DEFAULT '미완료',
            created_at TEXT DEFAULT ''
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS kakao_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            log_id TEXT UNIQUE NOT NULL,
            uploaded_at TEXT DEFAULT '',
            file_names TEXT DEFAULT '',
            summary_text TEXT DEFAULT '',
            unit_count INTEGER DEFAULT 0,
            repair_count INTEGER DEFAULT 0,
            general_notes TEXT DEFAULT '',
            raw_excerpt TEXT DEFAULT ''
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_qa_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            record_id TEXT UNIQUE NOT NULL,
            saved_at TEXT DEFAULT '',
            title TEXT DEFAULT '',
            question TEXT DEFAULT '',
            answer TEXT DEFAULT '',
            used_data TEXT DEFAULT '아니오'
        )
        """
    )

    # repairs 테이블에 정산상태/비고/외부기록ID 컬럼 안전 추가
    cur.execute("PRAGMA table_info(repairs)")
    rep_cols = {row[1] for row in cur.fetchall()}
    for r_col, r_ddl in [
        ("settlement_status", "ALTER TABLE repairs ADD COLUMN settlement_status TEXT DEFAULT '정산완료'"),
        ("note", "ALTER TABLE repairs ADD COLUMN note TEXT DEFAULT ''"),
        ("ledger_id", "ALTER TABLE repairs ADD COLUMN ledger_id TEXT DEFAULT ''"),
    ]:
        if r_col not in rep_cols:
            cur.execute(r_ddl)

    # renewals 테이블에 실무 정밀 분류 컬럼 안전 추가 (기존 데이터 100% 하위 호환)
    cur.execute("PRAGMA table_info(renewals)")
    rn_cols = {row[1] for row in cur.fetchall()}
    for rn_col, rn_ddl in [
        ("check_required", "ALTER TABLE renewals ADD COLUMN check_required TEXT DEFAULT ''"),
        ("contract_expiry_date", "ALTER TABLE renewals ADD COLUMN contract_expiry_date TEXT DEFAULT ''"),
        ("desired_moveout_date", "ALTER TABLE renewals ADD COLUMN desired_moveout_date TEXT DEFAULT ''"),
        ("tenant_wish", "ALTER TABLE renewals ADD COLUMN tenant_wish TEXT DEFAULT ''"),
        ("landlord_wish", "ALTER TABLE renewals ADD COLUMN landlord_wish TEXT DEFAULT ''"),
        ("broker_adjustment", "ALTER TABLE renewals ADD COLUMN broker_adjustment TEXT DEFAULT ''"),
        ("action_plan", "ALTER TABLE renewals ADD COLUMN action_plan TEXT DEFAULT ''"),
    ]:
        if rn_col not in rn_cols:
            cur.execute(rn_ddl)

    # 기존 contracts 테이블에 신규 컬럼 안전 추가 (기존 데이터 100% 보존)
    cur.execute("PRAGMA table_info(contracts)")
    cols = {row[1] for row in cur.fetchall()}
    migrations = [
        ("phone", "ALTER TABLE contracts ADD COLUMN phone TEXT DEFAULT ''"),
        ("start_date", "ALTER TABLE contracts ADD COLUMN start_date TEXT DEFAULT ''"),
        ("report_status", "ALTER TABLE contracts ADD COLUMN report_status TEXT DEFAULT '미완료'"),
        ("occupancy_status", "ALTER TABLE contracts ADD COLUMN occupancy_status TEXT DEFAULT '입주'"),
    ]
    for col_name, ddl in migrations:
        if col_name not in cols:
            cur.execute(ddl)

    # payments 테이블에 실수납금액(amount) 컬럼 안전 추가
    cur.execute("PRAGMA table_info(payments)")
    p_cols = {row[1] for row in cur.fetchall()}
    if "amount" not in p_cols:
        cur.execute("ALTER TABLE payments ADD COLUMN amount INTEGER DEFAULT 0")

    # 기존 빈 값 정리 (NULL 방지)
    cur.execute(
        "UPDATE contracts SET report_status = '미완료' WHERE report_status IS NULL OR TRIM(report_status) = ''"
    )
    cur.execute(
        """
        UPDATE contracts
        SET occupancy_status = CASE
            WHEN TRIM(COALESCE(tenant_name, '')) = '' OR tenant_name LIKE '%공실%' THEN '공실'
            ELSE '입주'
        END
        WHERE occupancy_status IS NULL OR TRIM(occupancy_status) = ''
        """
    )

    conn.commit()
    conn.close()


# ==============================================================================
# 설정(app_settings) CRUD
# ==============================================================================
def get_setting(key: str, default: str = "") -> str:
    conn = get_db()
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    conn.close()
    if row and row["value"] is not None:
        return str(row["value"])
    return default


def set_setting(key: str, value: str) -> None:
    conn = get_db()
    conn.execute(
        """
        INSERT INTO app_settings (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (key, str(value or "")),
    )
    conn.commit()
    conn.close()


# ==============================================================================
# 중개업소(brokers) 캐시 저장/조회
# ==============================================================================
def list_brokers_local() -> List[Dict[str, Any]]:
    conn = get_db()
    rows = conn.execute("SELECT name, category, manager, phone, url, note FROM brokers ORDER BY id ASC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def replace_brokers_local(broker_rows: List[Dict[str, Any]]) -> int:
    if not broker_rows:
        return 0
    conn = get_db()
    cur = conn.cursor()
    cur.execute("DELETE FROM brokers")
    cnt = 0
    for br in broker_rows:
        name = str(br.get("업소명") or br.get("name") or "").strip()
        if not name:
            continue
        cur.execute(
            """
            INSERT INTO brokers (name, category, manager, phone, url, note)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                str(br.get("구분") or br.get("category") or "").strip(),
                str(br.get("담당자") or br.get("manager") or "").strip(),
                str(br.get("연락처") or br.get("phone") or "").strip(),
                str(br.get("바로가기URL") or br.get("url") or "").strip(),
                str(br.get("메모") or br.get("note") or "").strip(),
            ),
        )
        cnt += 1
    conn.commit()
    conn.close()
    return cnt


# ==============================================================================
# 헬퍼: 날짜/호실 파싱
# ==============================================================================
def parse_date_safe(val: Any) -> Optional[datetime.date]:
    s = str(val or "").strip()
    if not s or s.lower() in ("nan", "none", "nat"):
        return None
    s = s.replace(".", "-").replace("/", "-")
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def parse_int_safe(val: Any) -> int:
    if val is None:
        return 0
    if isinstance(val, (int, float)):
        try:
            if val != val:  # NaN
                return 0
            return int(round(val))
        except Exception:
            return 0
    cleaned = re.sub(r"[^0-9\-]", "", str(val).strip())
    if not cleaned or cleaned == "-":
        return 0
    try:
        return int(cleaned)
    except ValueError:
        return 0


def parse_room_label(room_label: str, dong_fallback: str = "", room_fallback: str = "") -> Tuple[str, str]:
    dong = str(dong_fallback or "").strip()
    room = str(room_fallback or "").strip()
    if dong and room:
        room = room.replace("호", "").strip()
        return dong, room

    txt = str(room_label or "").strip()
    m = re.match(r"^\s*([A-Za-z가-힣0-9]+동)\s*[-/]?\s*([0-9A-Za-z가-힣]+)\s*호?\s*$", txt)
    if m:
        return m.group(1).strip(), m.group(2).replace("호", "").strip()
    if txt:
        parts = txt.split()
        if len(parts) >= 2:
            return parts[0].strip(), parts[1].replace("호", "").strip()
        return dong or "A동", txt.replace("호", "").strip()
    return dong or "A동", room or "0"


def format_won(amount: int) -> str:
    return f"{parse_int_safe(amount):,}원"


def format_manwon(amount: int) -> str:
    val = parse_int_safe(amount)
    if val == 0:
        return "0원"
    if val >= 10000 and val % 10000 == 0:
        man = val // 10000
        if man >= 10000:
            eok = man // 10000
            rem = man % 10000
            return f"{eok}억 {rem:,}만원" if rem else f"{eok}억원"
        return f"{man:,}만원"
    return f"{val:,}원"


# ==============================================================================
# 계약 + 당월 수납 + 만기/신고 상태 통합 조회
# ==============================================================================
def get_contracts_with_status(year: int, month: int) -> List[Dict[str, Any]]:
    conn = get_db()
    cur = conn.cursor()

    cur.execute(
        """
        SELECT id, dong, room, tenant_name, COALESCE(phone, '') AS phone,
               COALESCE(deposit, 0) AS deposit,
               COALESCE(rent, 0) AS rent,
               COALESCE(maintenance_fee, 0) AS maintenance_fee,
               COALESCE(start_date, '') AS start_date,
               COALESCE(expiry_date, '') AS expiry_date,
               COALESCE(report_status, '미완료') AS report_status,
               COALESCE(occupancy_status, '입주') AS occupancy_status,
               COALESCE(note, '') AS note
        FROM contracts
        ORDER BY dong ASC, CAST(room AS INTEGER) ASC, room ASC
        """
    )
    contracts = [dict(r) for r in cur.fetchall()]

    cur.execute(
        """
        SELECT contract_id, status, COALESCE(payment_date, '') AS payment_date,
               COALESCE(alert_sent_date, '') AS alert_sent_date,
               COALESCE(amount, 0) AS amount
        FROM payments
        WHERE year = ? AND month = ?
        """,
        (year, month),
    )
    pay_map = {r["contract_id"]: dict(r) for r in cur.fetchall()}

    cur.execute(
        """
        SELECT dong, REPLACE(room, '호', '') AS room_clean, COUNT(*) AS cnt,
               MAX(repair_date) AS last_repair_date,
               GROUP_CONCAT(repair_date || ' ' || title, ' / ') AS summary
        FROM repairs
        GROUP BY dong, room_clean
        """
    )
    repair_map = {(r["dong"], r["room_clean"]): dict(r) for r in cur.fetchall()}

    # 호실별 미정산 수리 건수 조회
    unsettled_repair_map: Dict[Tuple[str, str], int] = {}
    try:
        for ur in cur.execute(
            """
            SELECT dong, REPLACE(room, '호', '') AS room_clean, COUNT(*) AS cnt
            FROM repairs
            WHERE COALESCE(settlement_status, '정산완료') IN ('영수증대기', '정산예정')
            GROUP BY dong, room_clean
            """
        ).fetchall():
            unsettled_repair_map[(ur["dong"], ur["room_clean"])] = int(ur["cnt"])
    except Exception:
        pass

    # 호실별 최신 재계약/연장 이력 조회 (완료 상태, 사전 연장, 확인필요 판별용)
    latest_renewal_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    try:
        for rr in cur.execute(
            "SELECT * FROM renewals ORDER BY created_at DESC, id DESC"
        ).fetchall():
            r_dict = dict(rr)
            rk = (str(r_dict.get("dong") or "").strip(), str(r_dict.get("room") or "").replace("호", "").strip())
            if rk not in latest_renewal_map:
                latest_renewal_map[rk] = r_dict
    except Exception:
        pass
    conn.close()

    completed_rn_statuses = {"문자합의완료", "계약서작성완료", "임대차신고완료"}
    today = datetime.date.today()
    enriched: List[Dict[str, Any]] = []

    for c in contracts:
        cid = c["id"]
        room_clean = str(c["room"]).replace("호", "").strip()
        c["room"] = room_clean
        c["room_label"] = f"{c['dong']} {room_clean}호"
        c["total_bill"] = parse_int_safe(c["rent"]) + parse_int_safe(c["maintenance_fee"])

        tname = (c["tenant_name"] or "").strip()
        occ = (c["occupancy_status"] or "").strip()
        if occ == "공실" or not tname or "공실" in tname:
            c["occupancy_status"] = "공실"
            c["is_vacant"] = True
        else:
            c["occupancy_status"] = "입주"
            c["is_vacant"] = False

        pinfo = pay_map.get(cid, {})
        raw_status = pinfo.get("status", "Unpaid")
        raw_amount = parse_int_safe(pinfo.get("amount", 0))
        c["pay_status_raw"] = raw_status
        c["pay_status_kr"] = "완납" if raw_status == "Paid" else ("공실" if c["is_vacant"] else "미납")
        c["payment_date"] = pinfo.get("payment_date", "")
        c["alert_sent_date"] = pinfo.get("alert_sent_date", "")
        c["is_paid"] = (raw_status == "Paid")
        c["paid_amount"] = raw_amount if raw_amount > 0 else (c["total_bill"] if c["is_paid"] else 0)
        c["is_unpaid"] = (not c["is_vacant"]) and (not c["is_paid"])

        latest_rn = latest_renewal_map.get((c["dong"], room_clean)) or {}
        rn_status = str(latest_rn.get("progress_status") or "").strip()
        c["latest_renewal_status"] = rn_status
        c["is_renewal_completed"] = rn_status in completed_rn_statuses
        c["needs_check_text"] = extract_needs_check(latest_rn)
        c["needs_check"] = bool(c["needs_check_text"])
        c["unsettled_repair_count"] = unsettled_repair_map.get((c["dong"], room_clean), 0)

        # 계약 만기 및 연장확정 배지 계산
        start_dt = parse_date_safe(c["start_date"])
        exp_date = parse_date_safe(c["expiry_date"])
        # 완료된 재계약 이력의 새 만기일이 현재 만기일보다 최신이면 배지 판별에도 반영
        rn_start_dt = parse_date_safe(latest_rn.get("new_start_date", "")) if c["is_renewal_completed"] else None
        rn_exp_dt = parse_date_safe(latest_rn.get("new_expiry_date", "")) if c["is_renewal_completed"] else None
        eff_exp_date = exp_date
        eff_start_dt = start_dt
        if rn_exp_dt and (exp_date is None or rn_exp_dt > exp_date):
            eff_exp_date = rn_exp_dt
            if rn_start_dt:
                eff_start_dt = rn_start_dt

        c["expiry_days"] = None
        c["expiry_state"] = "none"  # extended / expired / soon / normal / none
        c["expiry_badge"] = "만기 미입력"
        c["is_expiring_2m"] = False
        if eff_exp_date:
            delta = (eff_exp_date - today).days
            exp_iso = eff_exp_date.isoformat()
            c["expiry_days"] = delta
            is_pre_extended = (eff_start_dt is not None and eff_start_dt > today and delta >= 0)
            if is_pre_extended:
                c["expiry_state"] = "extended"
                c["expiry_badge"] = f"✅ 연장확정 (만기 {exp_iso} · D-{delta})"
                c["is_expiring_2m"] = False
            elif delta < 0:
                if c["is_renewal_completed"]:
                    c["expiry_state"] = "extended"
                    c["expiry_badge"] = f"✅ 연장확정 (만기 {exp_iso})"
                    c["is_expiring_2m"] = False
                else:
                    c["expiry_state"] = "expired"
                    c["expiry_badge"] = f"만료 {exp_iso} (+{abs(delta)}일)"
                    c["is_expiring_2m"] = not c["is_vacant"]
            elif delta <= 60:
                if c["is_renewal_completed"]:
                    c["expiry_state"] = "extended"
                    c["expiry_badge"] = f"✅ 연장확정 (만기 {exp_iso} · D-{delta})"
                    c["is_expiring_2m"] = False
                else:
                    c["expiry_state"] = "soon"
                    c["expiry_badge"] = f"만기 {exp_iso} (D-{delta})"
                    c["is_expiring_2m"] = not c["is_vacant"]
            else:
                c["expiry_state"] = "normal"
                c["expiry_badge"] = f"만기 {exp_iso} (D-{delta})"

        # 주택임대차신고 여부
        rep_status = (c["report_status"] or "미완료").strip()
        if rep_status not in ("완료", "미완료", "대상아님"):
            rep_status = "미완료"
        c["report_status"] = rep_status
        c["is_unreported"] = (not c["is_vacant"]) and (rep_status == "미완료")

        # 수선 이력 요약
        rinfo = repair_map.get((c["dong"], room_clean), {})
        c["repair_count"] = rinfo.get("cnt", 0)
        c["repair_summary"] = rinfo.get("summary", "") or ""
        enriched.append(c)

    return enriched


def compute_dashboard_metrics(units: List[Dict[str, Any]]) -> Dict[str, Any]:
    total = len(units)
    occupied = [u for u in units if not u["is_vacant"]]
    vacant = [u for u in units if u["is_vacant"]]
    unpaid = [u for u in units if u["is_unpaid"]]
    paid = [u for u in units if not u["is_vacant"] and u["is_paid"]]
    expiring_2m = [u for u in units if u["is_expiring_2m"]]
    expired_only = [u for u in expiring_2m if (u["expiry_days"] or 0) < 0]
    unreported = [u for u in units if u["is_unreported"]]

    expected_total = sum(u["total_bill"] for u in occupied)
    paid_total = sum(u["paid_amount"] for u in paid)
    unpaid_total = sum(u["total_bill"] for u in unpaid)
    total_deposit = sum(parse_int_safe(u["deposit"]) for u in occupied)
    total_rent = sum(parse_int_safe(u["rent"]) for u in occupied)
    total_maint = sum(parse_int_safe(u["maintenance_fee"]) for u in occupied)
    collection_rate = round((paid_total / expected_total * 100), 1) if expected_total else 0.0

    return {
        "total_count": total,
        "occupied_count": len(occupied),
        "vacant_count": len(vacant),
        "occupancy_rate": round((len(occupied) / total * 100), 1) if total else 0.0,
        "paid_count": len(paid),
        "unpaid_count": len(unpaid),
        "total_deposit": total_deposit,
        "total_rent": total_rent,
        "total_maint": total_maint,
        "expected_total": expected_total,
        "paid_total": paid_total,
        "unpaid_total": unpaid_total,
        "collection_rate": collection_rate,
        "expiring_2m_count": len(expiring_2m),
        "expired_count": len(expired_only),
        "unreported_count": len(unreported),
    }


def format_eok(amount: int) -> str:
    val = parse_int_safe(amount)
    if val >= 100000000:
        return f"{val / 100000000:.2f}억원"
    return format_manwon(val)


def format_man_short(amount: int) -> str:
    val = parse_int_safe(amount)
    if val == 0:
        return "0만"
    if val >= 10000:
        return f"{round(val / 10000):,}만"
    return f"{val:,}원"


def compute_dong_subtotals(units: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    def _calc(label: str, subset: List[Dict[str, Any]], is_total: bool = False) -> Dict[str, Any]:
        occ = [u for u in subset if not u["is_vacant"]]
        dep = sum(parse_int_safe(u["deposit"]) for u in occ)
        rent = sum(parse_int_safe(u["rent"]) for u in occ)
        maint = sum(parse_int_safe(u["maintenance_fee"]) for u in occ)
        tgt = rent + maint
        coll = sum(u["paid_amount"] for u in occ if u["is_paid"])
        unp = sum(u["total_bill"] for u in occ if u["is_unpaid"])
        unp_cnt = sum(1 for u in occ if u["is_unpaid"])
        tot_cnt = len(subset)
        rate = round((coll / tgt * 100), 1) if tgt > 0 else 0.0
        return {
            "label": label,
            "is_total": is_total,
            "total_count": tot_cnt,
            "occupied_count": len(occ),
            "deposit": dep,
            "rent": rent,
            "maint": maint,
            "total_target": tgt,
            "total_collected": coll,
            "total_unpaid": unp,
            "unpaid_count": unp_cnt,
            "rate": rate,
        }

    dongs = sorted({u["dong"] for u in units})
    rows = []
    for d in dongs:
        icon = "🏠" if d == "A동" else "🏢"
        rows.append(_calc(f"{icon} {d}", [u for u in units if u["dong"] == d], is_total=False))
    rows.append(_calc("⭐ 합계", units, is_total=True))
    return rows


# ==============================================================================
# 수납 / 계약 CRUD
# ==============================================================================
def set_payment_status(
    contract_id: int,
    year: int,
    month: int,
    paid: bool,
    payment_date: str = "",
    amount: Optional[int] = None,
) -> None:
    conn = get_db()
    cur = conn.cursor()
    status = "Paid" if paid else "Unpaid"
    pdate = payment_date if payment_date else (datetime.date.today().isoformat() if paid else "")
    if amount is None:
        if paid:
            crow = cur.execute(
                "SELECT COALESCE(rent,0) + COALESCE(maintenance_fee,0) AS bill FROM contracts WHERE id = ?",
                (contract_id,),
            ).fetchone()
            amt = int(crow["bill"]) if crow else 0
        else:
            amt = 0
    else:
        amt = parse_int_safe(amount)

    row = cur.execute(
        "SELECT id FROM payments WHERE contract_id = ? AND year = ? AND month = ?",
        (contract_id, year, month),
    ).fetchone()
    if row:
        cur.execute(
            "UPDATE payments SET status = ?, payment_date = ?, amount = ? WHERE id = ?",
            (status, pdate, amt, row["id"]),
        )
    else:
        cur.execute(
            """
            INSERT INTO payments (contract_id, year, month, status, payment_date, alert_sent_date, amount)
            VALUES (?, ?, ?, ?, ?, '', ?)
            """,
            (contract_id, year, month, status, pdate, amt),
        )
    conn.commit()
    conn.close()


def mark_alert_sent(contract_id: int, year: int, month: int) -> None:
    conn = get_db()
    cur = conn.cursor()
    today_str = datetime.date.today().isoformat()
    row = cur.execute(
        "SELECT id FROM payments WHERE contract_id = ? AND year = ? AND month = ?",
        (contract_id, year, month),
    ).fetchone()
    if row:
        cur.execute("UPDATE payments SET alert_sent_date = ? WHERE id = ?", (today_str, row["id"]))
    else:
        cur.execute(
            """
            INSERT INTO payments (contract_id, year, month, status, payment_date, alert_sent_date)
            VALUES (?, ?, ?, 'Unpaid', '', ?)
            """,
            (contract_id, year, month, today_str),
        )
    conn.commit()
    conn.close()


def upsert_contract(data: Dict[str, Any], contract_id: Optional[int] = None) -> int:
    conn = get_db()
    cur = conn.cursor()

    dong = str(data.get("dong", "A동")).strip()
    room = str(data.get("room", "")).replace("호", "").strip()
    tenant_name = str(data.get("tenant_name", "")).strip()
    phone = str(data.get("phone", "")).strip()
    deposit = parse_int_safe(data.get("deposit", 0))
    rent = parse_int_safe(data.get("rent", 0))
    maintenance_fee = parse_int_safe(data.get("maintenance_fee", 0))
    start_date = str(data.get("start_date", "")).strip()
    expiry_date = str(data.get("expiry_date", "")).strip()
    report_status = str(data.get("report_status", "미완료")).strip() or "미완료"
    occupancy_status = str(data.get("occupancy_status", "입주")).strip() or "입주"
    if not tenant_name or "공실" in tenant_name:
        occupancy_status = "공실"
        if not tenant_name:
            tenant_name = "공실"
    note = str(data.get("note", "")).strip()

    if not contract_id and dong and room:
        ex_row = cur.execute(
            "SELECT id FROM contracts WHERE dong = ? AND REPLACE(room, '호', '') = ?",
            (dong, room),
        ).fetchone()
        if ex_row:
            contract_id = int(ex_row["id"])

    if contract_id:
        cur.execute(
            """
            UPDATE contracts
            SET dong = ?, room = ?, tenant_name = ?, phone = ?,
                deposit = ?, rent = ?, maintenance_fee = ?,
                start_date = ?, expiry_date = ?,
                report_status = ?, occupancy_status = ?, note = ?
            WHERE id = ?
            """,
            (
                dong, room, tenant_name, phone,
                deposit, rent, maintenance_fee,
                start_date, expiry_date,
                report_status, occupancy_status, note,
                contract_id,
            ),
        )
        cid = contract_id
    else:
        cur.execute(
            """
            INSERT INTO contracts (
                dong, room, tenant_name, phone,
                deposit, rent, maintenance_fee,
                start_date, expiry_date,
                report_status, occupancy_status, note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                dong, room, tenant_name, phone,
                deposit, rent, maintenance_fee,
                start_date, expiry_date,
                report_status, occupancy_status, note,
            ),
        )
        cid = cur.lastrowid

    conn.commit()
    conn.close()
    return int(cid)


def delete_contract(contract_id: int) -> None:
    conn = get_db()
    conn.execute("DELETE FROM contracts WHERE id = ?", (contract_id,))
    conn.commit()
    conn.close()


# ==============================================================================
# 수리·보수 CRUD
# ==============================================================================
def list_repairs() -> List[Dict[str, Any]]:
    conn = get_db()
    rows = conn.execute("SELECT * FROM repairs ORDER BY repair_date DESC, id DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def save_uploaded_repair_image(uploaded_file, prefix: str) -> str:
    if uploaded_file is None:
        return ""
    os.makedirs(UPLOAD_REPAIR_DIR, exist_ok=True)
    ext = os.path.splitext(uploaded_file.name)[1].lower() or ".jpg"
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    fname = f"{prefix}_{stamp}{ext}"
    fpath = os.path.join(UPLOAD_REPAIR_DIR, fname)
    with open(fpath, "wb") as f:
        f.write(uploaded_file.getbuffer())
    return fname


def resolve_repair_image_path(stored_path: str) -> Optional[str]:
    if not stored_path:
        return None
    if os.path.exists(stored_path):
        return stored_path
    candidate = os.path.join(UPLOAD_REPAIR_DIR, os.path.basename(stored_path))
    if os.path.exists(candidate):
        return candidate
    return None


def add_repair(
    dong: str,
    room: str,
    repair_date: str,
    category: str,
    title: str,
    description: str,
    cost: int,
    photo_path: str = "",
    receipt_path: str = "",
    also_add_schedule: bool = True,
    settlement_status: str = "정산완료",
    note: str = "",
    ledger_id: str = "",
) -> int:
    conn = get_db()
    cur = conn.cursor()
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    s_stat = str(settlement_status or "정산완료").strip()
    if s_stat not in ("영수증대기", "정산예정", "정산완료"):
        s_stat = "정산완료"
    lid = str(ledger_id or "").strip() or f"RP-{datetime.datetime.now().strftime('%Y%m%d%H%M%S%f')[:17]}"
    cur.execute(
        """
        INSERT INTO repairs (
            dong, room, repair_date, category, title, description,
            cost, photo_path, receipt_path, created_at,
            settlement_status, note, ledger_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            dong,
            room,
            repair_date,
            category,
            title,
            description,
            parse_int_safe(cost),
            photo_path,
            receipt_path,
            now_str,
            s_stat,
            str(note or "").strip(),
            lid,
        ),
    )
    rid = cur.lastrowid
    if also_add_schedule:
        rm_disp = room if room in ("공통", "전체", "공용부") or room.endswith("호") else f"{room}호"
        cur.execute(
            """
            INSERT INTO schedules (dong, room, title, event_date, description)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                dong,
                rm_disp,
                f"[보수공사] {title} ({format_won(cost)})",
                repair_date,
                f"분류: {category} | 비용: {format_won(cost)} | 정산: {s_stat} | 내역: {description}",
            ),
        )
    conn.commit()
    conn.close()
    return int(rid)


def update_repair_settlement(repair_id: int, new_status: str) -> Optional[Dict[str, Any]]:
    s_stat = str(new_status or "정산완료").strip()
    if s_stat not in ("영수증대기", "정산예정", "정산완료"):
        s_stat = "정산완료"
    conn = get_db()
    conn.execute("UPDATE repairs SET settlement_status = ? WHERE id = ?", (s_stat, int(repair_id)))
    conn.commit()
    row = conn.execute("SELECT * FROM repairs WHERE id = ?", (int(repair_id),)).fetchone()
    conn.close()
    return dict(row) if row else None


def list_common_or_unsettled_repairs() -> List[Dict[str, Any]]:
    """공용부/전체 수리 또는 미정산(영수증대기·정산예정) 수리 내역을 최신순으로 반환합니다."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT * FROM repairs
        WHERE COALESCE(settlement_status, '정산완료') IN ('영수증대기', '정산예정')
           OR room IN ('공통', '전체', '공용부')
           OR dong IN ('공통', '전체')
        ORDER BY
            CASE WHEN COALESCE(settlement_status, '정산완료') IN ('영수증대기', '정산예정') THEN 0 ELSE 1 END,
            repair_date DESC, id DESC
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def sync_repair_ledger_from_rows(ledger_rows: List[Dict[str, Any]]) -> int:
    """구글 시트 '수리내역' 탭 행들을 로컬 SQLite repairs 테이블에 안전 병합합니다."""
    if not ledger_rows:
        return 0
    conn = get_db()
    cur = conn.cursor()
    existing_lids = {
        str(r["ledger_id"]).strip(): int(r["id"])
        for r in cur.execute("SELECT id, ledger_id FROM repairs WHERE COALESCE(ledger_id, '') != ''").fetchall()
    }
    existing_sigs = {
        (str(r["dong"]).strip(), str(r["room"]).strip(), str(r["repair_date"]).strip(), str(r["title"]).strip())
        for r in cur.execute("SELECT dong, room, repair_date, title FROM repairs").fetchall()
    }
    cnt = 0
    for rr in ledger_rows:
        lid = str(rr.get("기록ID") or rr.get("ledger_id") or "").strip()
        target_str = str(rr.get("대상") or "").strip()
        dong = str(rr.get("동") or rr.get("dong") or "").strip()
        room = str(rr.get("호수") or rr.get("room") or "").replace("호", "").strip()
        if not dong or not room:
            if "공용" in target_str or "전체" in target_str or "공통" in target_str:
                dong = "A동" if "A동" in target_str else ("B동" if "B동" in target_str else "공통")
                room = "공용부"
            else:
                dong, room = parse_room_label(target_str, dong, room)
        rdate = str(rr.get("발생일") or rr.get("repair_date") or "").strip()
        title = str(rr.get("수리항목") or rr.get("title") or "").strip()
        if not title:
            continue
        desc = str(rr.get("상세내용") or rr.get("description") or "").strip()
        cost = parse_int_safe(rr.get("비용") or rr.get("cost") or 0)
        s_stat = str(rr.get("정산상태") or rr.get("settlement_status") or "정산완료").strip()
        if s_stat not in ("영수증대기", "정산예정", "정산완료"):
            s_stat = "정산완료"
        note = str(rr.get("비고") or rr.get("note") or "").strip()
        created = str(rr.get("등록일시") or rr.get("created_at") or "").strip() or datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if lid and lid in existing_lids:
            cur.execute(
                """
                UPDATE repairs
                SET dong = ?, room = ?, repair_date = ?, title = ?, description = ?,
                    cost = ?, settlement_status = ?, note = ?
                WHERE id = ?
                """,
                (dong, room, rdate, title, desc, cost, s_stat, note, existing_lids[lid]),
            )
            cnt += 1
        elif (dong, room, rdate, title) not in existing_sigs:
            cur.execute(
                """
                INSERT INTO repairs (
                    dong, room, repair_date, category, title, description,
                    cost, photo_path, receipt_path, created_at,
                    settlement_status, note, ledger_id
                ) VALUES (?, ?, ?, '보수공사/수리', ?, ?, ?, '', '', ?, ?, ?, ?)
                """,
                (dong, room, rdate, title, desc, cost, created, s_stat, note, lid),
            )
            existing_sigs.add((dong, room, rdate, title))
            if lid:
                existing_lids[lid] = int(cur.lastrowid)
            cnt += 1
    conn.commit()
    conn.close()
    return cnt


def delete_repair(repair_id: int) -> None:
    conn = get_db()
    conn.execute("DELETE FROM repairs WHERE id = ?", (repair_id,))
    conn.commit()
    conn.close()


# ==============================================================================
# 일정(schedules) CRUD
# ==============================================================================
def list_schedules() -> List[Dict[str, Any]]:
    conn = get_db()
    rows = conn.execute("SELECT * FROM schedules ORDER BY event_date DESC, id DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_schedule(dong: str, room: str, title: str, event_date: str, description: str) -> int:
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO schedules (dong, room, title, event_date, description)
        VALUES (?, ?, ?, ?, ?)
        """,
        (dong, room, title, event_date, description),
    )
    sid = cur.lastrowid
    conn.commit()
    conn.close()
    return int(sid)


def delete_schedule(schedule_id: int) -> None:
    conn = get_db()
    conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
    conn.commit()
    conn.close()


# ==============================================================================
# 재계약 · 연장 누적 이력 (renewals) CRUD
# ==============================================================================
RENEWAL_STATUS_OPTIONS = [
    "만기임박(협의전)",
    "연장협의중",
    "퇴실·중개진행중",
    "문자합의완료",
    "계약서작성완료",
    "임대차신고완료",
    "완료",
]

RENEWAL_TYPE_OPTIONS = [
    "정식재계약",
    "약식문자연장",
    "카톡진행기록",
]


def extract_needs_check(rec: Optional[Dict[str, Any]]) -> str:
    """재계약/카톡 진행 레코드에서 '확인필요' 또는 '실무판단·조치사항'이 있으면 텍스트를 반환합니다."""
    if not rec:
        return ""
    for k in ("check_required", "확인필요사항", "action_plan", "실무판단_및_조치사항"):
        direct = str(rec.get(k) or "").strip()
        if direct and direct not in ("없음", "-", "해당없음", "X", "x"):
            return direct
    sms = str(rec.get("sms_content") or rec.get("약식문자내용") or "")
    for pat in (r"\[실무판단[·/\s]*조치사항\]\s*([^\n]+)", r"\[확인필요\]\s*([^\n]+)"):
        m = re.search(pat, sms)
        if m:
            val = m.group(1).strip()
            if val and val not in ("없음", "-", "해당없음", "X", "x"):
                return val
    return ""


def _make_renewal_history_id(dong: str, room: str) -> str:
    now_str = datetime.datetime.now().strftime("%Y%m%d%H%M%S%f")[:17]
    d_clean = re.sub(r"[^A-Za-z0-9가-힣]", "", str(dong or "").strip()) or "X"
    r_clean = re.sub(r"[^A-Za-z0-9]", "", str(room or "").replace("호", "").strip()) or "0"
    return f"RN-{now_str}-{d_clean}-{r_clean}"


def list_renewals(dong: Optional[str] = None, room: Optional[str] = None) -> List[Dict[str, Any]]:
    conn = get_db()
    if dong and room:
        r_clean = str(room).replace("호", "").strip()
        rows = conn.execute(
            """
            SELECT * FROM renewals
            WHERE dong = ? AND REPLACE(room, '호', '') = ?
            ORDER BY created_at DESC, id DESC
            """,
            (str(dong).strip(), r_clean),
        ).fetchall()
    elif dong:
        rows = conn.execute(
            "SELECT * FROM renewals WHERE dong = ? ORDER BY created_at DESC, id DESC",
            (str(dong).strip(),),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM renewals ORDER BY created_at DESC, id DESC"
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_latest_renewal_status_map() -> Dict[Tuple[str, str], Dict[str, Any]]:
    """각 (동, 호수)별 최신 재계약/연장 이력 1건을 반환합니다."""
    rows = list_renewals()
    latest: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in rows:
        key = (str(r.get("dong") or "").strip(), str(r.get("room") or "").replace("호", "").strip())
        if key not in latest:
            latest[key] = r
    return latest


def upsert_renewal(rec: Dict[str, Any]) -> Dict[str, Any]:
    dong = str(rec.get("dong") or rec.get("동") or "").strip()
    room = str(rec.get("room") or rec.get("호수") or "").replace("호", "").strip()
    history_id = str(rec.get("history_id") or rec.get("이력ID") or "").strip()
    if not history_id:
        history_id = _make_renewal_history_id(dong, room)
    created_at = str(rec.get("created_at") or rec.get("등록일시") or "").strip()
    if not created_at:
        created_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    tenant_name = str(rec.get("tenant_name") or rec.get("임차인명") or "").strip()
    contract_type = str(
        rec.get("contract_type")
        or rec.get("계약유형(정식재계약/약식문자연장)")
        or rec.get("계약유형")
        or "정식재계약"
    ).strip()
    prev_expiry = str(rec.get("prev_expiry_date") or rec.get("이전만기일") or "").strip()
    new_start = str(rec.get("new_start_date") or rec.get("새시작일") or "").strip()
    new_expiry = str(rec.get("new_expiry_date") or rec.get("새만기일") or "").strip()
    deposit = parse_int_safe(rec.get("deposit") if "deposit" in rec else rec.get("보증금", 0))
    rent = parse_int_safe(rec.get("rent") if "rent" in rec else rec.get("월세", 0))
    maint = parse_int_safe(rec.get("maintenance_fee") if "maintenance_fee" in rec else rec.get("관리비", 0))
    progress = str(rec.get("progress_status") or rec.get("진행상태") or "만기임박(협의전)").strip()
    if progress not in RENEWAL_STATUS_OPTIONS:
        progress = "만기임박(협의전)"
    sms_content = str(rec.get("sms_content") or rec.get("약식문자내용") or "")
    att_names = str(rec.get("attachment_names") or rec.get("첨부파일명") or "").strip()
    att_data = str(rec.get("attachment_data") or rec.get("첨부파일데이터") or "")
    rep_stat = str(rec.get("report_status") or rec.get("임대차신고여부") or "미완료").strip()
    if rep_stat not in ("미완료", "완료", "대상아님"):
        rep_stat = "미완료"
    check_req = str(rec.get("check_required") or rec.get("확인필요사항") or "").strip()
    contract_exp = str(rec.get("contract_expiry_date") or rec.get("계약서상_만기일") or prev_expiry or "").strip()
    desired_mv = str(rec.get("desired_moveout_date") or rec.get("퇴실희망일") or rec.get("퇴실_또는_이사희망일") or "").strip()
    tenant_wish = str(rec.get("tenant_wish") or rec.get("임차인_희망사항") or "").strip()
    landlord_wish = str(rec.get("landlord_wish") or rec.get("임대인_희망사항") or "").strip()
    broker_adj = str(rec.get("broker_adjustment") or rec.get("중개업소_조정내용") or "").strip()
    action_plan = str(rec.get("action_plan") or rec.get("실무판단_및_조치사항") or "").strip()
    if not check_req:
        check_req = action_plan or extract_needs_check({"sms_content": sms_content})

    conn = get_db()
    conn.execute(
        """
        INSERT INTO renewals (
            history_id, dong, room, tenant_name, contract_type,
            prev_expiry_date, new_start_date, new_expiry_date,
            deposit, rent, maintenance_fee, progress_status,
            sms_content, attachment_names, attachment_data,
            report_status, created_at, check_required,
            contract_expiry_date, desired_moveout_date,
            tenant_wish, landlord_wish, broker_adjustment, action_plan
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(history_id) DO UPDATE SET
            dong = excluded.dong,
            room = excluded.room,
            tenant_name = excluded.tenant_name,
            contract_type = excluded.contract_type,
            prev_expiry_date = excluded.prev_expiry_date,
            new_start_date = excluded.new_start_date,
            new_expiry_date = excluded.new_expiry_date,
            deposit = excluded.deposit,
            rent = excluded.rent,
            maintenance_fee = excluded.maintenance_fee,
            progress_status = excluded.progress_status,
            sms_content = excluded.sms_content,
            attachment_names = excluded.attachment_names,
            attachment_data = excluded.attachment_data,
            report_status = excluded.report_status,
            created_at = excluded.created_at,
            check_required = excluded.check_required,
            contract_expiry_date = excluded.contract_expiry_date,
            desired_moveout_date = excluded.desired_moveout_date,
            tenant_wish = excluded.tenant_wish,
            landlord_wish = excluded.landlord_wish,
            broker_adjustment = excluded.broker_adjustment,
            action_plan = excluded.action_plan
        """,
        (
            history_id, dong, room, tenant_name, contract_type,
            prev_expiry, new_start, new_expiry,
            deposit, rent, maint, progress,
            sms_content, att_names, att_data,
            rep_stat, created_at, check_req,
            contract_exp, desired_mv,
            tenant_wish, landlord_wish, broker_adj, action_plan,
        ),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM renewals WHERE history_id = ?", (history_id,)).fetchone()
    conn.close()
    return dict(row) if row else {}


def update_room_renewal_status(unit: Dict[str, Any], new_status: str) -> Dict[str, Any]:
    """팝업 또는 카드에서 특정 호실의 진행상태를 즉시 변경하고 최신 이력 레코드를 반환합니다."""
    dong = str(unit.get("dong") or "").strip()
    room = str(unit.get("room") or "").replace("호", "").strip()
    existing = list_renewals(dong, room)
    if existing:
        latest = dict(existing[0])
        latest["progress_status"] = new_status
        return upsert_renewal(latest)
    return upsert_renewal(
        {
            "dong": dong,
            "room": room,
            "tenant_name": unit.get("tenant_name", ""),
            "contract_type": "약식문자연장",
            "prev_expiry_date": unit.get("expiry_date", ""),
            "new_start_date": unit.get("start_date", ""),
            "new_expiry_date": unit.get("expiry_date", ""),
            "deposit": unit.get("deposit", 0),
            "rent": unit.get("rent", 0),
            "maintenance_fee": unit.get("maintenance_fee", 0),
            "progress_status": new_status,
            "sms_content": f"[진행상태 변경] {new_status}",
            "attachment_names": "",
            "attachment_data": "",
            "report_status": unit.get("report_status", "미완료"),
        }
    )


def delete_renewal(history_id: str) -> None:
    conn = get_db()
    conn.execute("DELETE FROM renewals WHERE history_id = ?", (str(history_id or "").strip(),))
    conn.commit()
    conn.close()


def sync_renewals_from_rows(renewal_rows: List[Dict[str, Any]]) -> int:
    """구글 시트 '재계약이력' 탭 행들을 로컬 SQLite renewals 테이블에 안전 병합합니다."""
    if not renewal_rows:
        return 0
    cnt = 0
    for rr in renewal_rows:
        dong = str(rr.get("동") or rr.get("dong") or "").strip()
        room = str(rr.get("호수") or rr.get("room") or "").replace("호", "").strip()
        if not dong or not room:
            continue
        upsert_renewal(rr)
        cnt += 1
    return cnt


# ==============================================================================
# 카톡방 대화 업로드 원본 이력 (kakao_logs) CRUD
# ==============================================================================
def list_kakao_logs() -> List[Dict[str, Any]]:
    conn = get_db()
    rows = conn.execute("SELECT * FROM kakao_logs ORDER BY uploaded_at DESC, id DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def upsert_kakao_log(rec: Dict[str, Any]) -> Dict[str, Any]:
    log_id = str(rec.get("log_id") or rec.get("기록ID") or "").strip()
    if not log_id:
        log_id = f"KK-{datetime.datetime.now().strftime('%Y%m%d%H%M%S%f')[:17]}"
    uploaded_at = str(rec.get("uploaded_at") or rec.get("업로드일시") or "").strip()
    if not uploaded_at:
        uploaded_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    file_names = str(rec.get("file_names") or rec.get("파일명") or "").strip()
    summary_text = str(rec.get("summary_text") or rec.get("요약내용") or "").strip()
    unit_count = parse_int_safe(rec.get("unit_count") if "unit_count" in rec else rec.get("호실연계건수", 0))
    repair_count = parse_int_safe(rec.get("repair_count") if "repair_count" in rec else rec.get("수리연계건수", 0))
    general_notes = str(rec.get("general_notes") or rec.get("공통메모") or "").strip()
    raw_excerpt = str(rec.get("raw_excerpt") or rec.get("원문발췌") or "").strip()[:3000]

    conn = get_db()
    conn.execute(
        """
        INSERT INTO kakao_logs (
            log_id, uploaded_at, file_names, summary_text,
            unit_count, repair_count, general_notes, raw_excerpt
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(log_id) DO UPDATE SET
            uploaded_at = excluded.uploaded_at,
            file_names = excluded.file_names,
            summary_text = excluded.summary_text,
            unit_count = excluded.unit_count,
            repair_count = excluded.repair_count,
            general_notes = excluded.general_notes,
            raw_excerpt = excluded.raw_excerpt
        """,
        (log_id, uploaded_at, file_names, summary_text, unit_count, repair_count, general_notes, raw_excerpt),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM kakao_logs WHERE log_id = ?", (log_id,)).fetchone()
    conn.close()
    return dict(row) if row else {}


def sync_kakao_logs_from_rows(log_rows: List[Dict[str, Any]]) -> int:
    if not log_rows:
        return 0
    cnt = 0
    for lr in log_rows:
        if not (lr.get("기록ID") or lr.get("log_id") or lr.get("요약내용") or lr.get("summary_text")):
            continue
        upsert_kakao_log(lr)
        cnt += 1
    return cnt


# ==============================================================================
# 제미나이 AI 질의응답 누적 이력 (ai_qa_records) CRUD
# ==============================================================================
def list_ai_qa_records() -> List[Dict[str, Any]]:
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM ai_qa_records ORDER BY saved_at DESC, id DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def upsert_ai_qa_record(rec: Dict[str, Any]) -> Dict[str, Any]:
    record_id = str(rec.get("record_id") or rec.get("저장ID") or "").strip()
    if not record_id:
        record_id = f"QA-{datetime.datetime.now().strftime('%Y%m%d%H%M%S%f')[:17]}"
    saved_at = str(rec.get("saved_at") or rec.get("저장일시") or "").strip()
    if not saved_at:
        saved_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    title = str(rec.get("title") or rec.get("제목") or "").strip() or "제목 없음"
    question = str(rec.get("question") or rec.get("질문내용") or "").strip()
    answer = str(rec.get("answer") or rec.get("AI답변") or "").strip()
    used_raw = rec.get("used_data") if "used_data" in rec else rec.get("데이터참고여부", "아니오")
    if isinstance(used_raw, bool):
        used_data = "예" if used_raw else "아니오"
    else:
        u_str = str(used_raw or "").strip()
        used_data = "예" if u_str in ("예", "Y", "Yes", "TRUE", "true", "참고", "O", "1") else "아니오"

    conn = get_db()
    conn.execute(
        """
        INSERT INTO ai_qa_records (
            record_id, saved_at, title, question, answer, used_data
        ) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(record_id) DO UPDATE SET
            saved_at = excluded.saved_at,
            title = excluded.title,
            question = excluded.question,
            answer = excluded.answer,
            used_data = excluded.used_data
        """,
        (record_id, saved_at, title, question, answer, used_data),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM ai_qa_records WHERE record_id = ?", (record_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else {}


def delete_ai_qa_record(record_id: str) -> None:
    conn = get_db()
    conn.execute(
        "DELETE FROM ai_qa_records WHERE record_id = ?",
        (str(record_id or "").strip(),),
    )
    conn.commit()
    conn.close()


def sync_ai_qa_from_rows(qa_rows: List[Dict[str, Any]]) -> int:
    if not qa_rows:
        return 0
    cnt = 0
    for qr in qa_rows:
        if not (
            qr.get("저장ID")
            or qr.get("record_id")
            or qr.get("제목")
            or qr.get("title")
            or qr.get("질문내용")
            or qr.get("question")
        ):
            continue
        upsert_ai_qa_record(qr)
        cnt += 1
    return cnt


# ==============================================================================
# 전체 테이블 스냅샷 / 복원 (구글 시트 & CSV 백업용)
# ==============================================================================
def get_all_payments() -> List[Dict[str, Any]]:
    conn = get_db()
    rows = conn.execute(
        """
        SELECT p.id, p.contract_id, c.dong, c.room, c.tenant_name,
               p.year, p.month, p.status,
               COALESCE(p.amount, 0) AS amount,
               COALESCE(c.rent, 0) + COALESCE(c.maintenance_fee, 0) AS default_bill,
               COALESCE(p.payment_date, '') AS payment_date,
               COALESCE(p.alert_sent_date, '') AS alert_sent_date
        FROM payments p
        LEFT JOIN contracts c ON p.contract_id = c.id
        ORDER BY p.year DESC, p.month DESC, c.dong ASC, CAST(c.room AS INTEGER) ASC
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def create_db_safety_snapshot() -> Optional[str]:
    db_path = get_active_db_path()
    if not os.path.exists(db_path):
        return None
    snap_dir = os.path.join(BASE_DIR, ".auto_backups")
    os.makedirs(snap_dir, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = os.path.join(snap_dir, f"backup_{ts}.db")
    shutil.copy2(db_path, dst)
    # 최근 5개 스냅샷만 유지
    snaps = sorted(
        [os.path.join(snap_dir, f) for f in os.listdir(snap_dir) if f.endswith(".db")]
    )
    for old in snaps[:-5]:
        try:
            os.remove(old)
        except OSError:
            pass
    return dst


def restore_contracts_and_optional_tables(
    contract_rows: List[Dict[str, Any]],
    year: int,
    month: int,
    payments_rows: Optional[List[Dict[str, Any]]] = None,
    repairs_rows: Optional[List[Dict[str, Any]]] = None,
    schedules_rows: Optional[List[Dict[str, Any]]] = None,
    monthly_matrix_rows: Optional[List[Dict[str, Any]]] = None,
    matrix_year: Optional[int] = None,
    renewals_rows: Optional[List[Dict[str, Any]]] = None,
    repair_ledger_rows: Optional[List[Dict[str, Any]]] = None,
    kakao_logs_rows: Optional[List[Dict[str, Any]]] = None,
    ai_qa_rows: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, int]:
    """CSV 또는 구글 시트에서 가져온 데이터를 기존 DB에 안전하게 병합/복원합니다."""
    create_db_safety_snapshot()
    conn = get_db()
    cur = conn.cursor()

    updated = 0
    inserted = 0
    payments_synced = 0
    room_to_cid: Dict[Tuple[str, str], int] = {}

    # 기존 (dong, room) -> id 매핑 로드
    for r in cur.execute("SELECT id, dong, room FROM contracts").fetchall():
        room_to_cid[(str(r["dong"]).strip(), str(r["room"]).replace("호", "").strip())] = int(r["id"])

    for row in contract_rows:
        # 한글/영문 컬럼명 모두 폭넓게 허용
        def pick(*keys: str, default: Any = "") -> Any:
            for k in keys:
                if k in row and row[k] is not None and str(row[k]).strip() not in ("", "nan", "None", "NaN"):
                    return row[k]
            return default

        dong_val = str(pick("동", "dong", default="")).strip()
        room_val = str(pick("호수", "room", default="")).strip()
        room_label = str(pick("호실", "room_label", default="")).strip()
        dong, room = parse_room_label(room_label, dong_val, room_val)
        if not room or room == "0":
            continue

        tenant_name = str(pick("임차인명", "임차인", "tenant_name", default="공실")).strip()
        phone = str(pick("연락처", "전화번호", "phone", default="")).strip()
        deposit = parse_int_safe(pick("보증금", "deposit", default=0))
        rent = parse_int_safe(pick("월세", "rent", default=0))
        maintenance_fee = parse_int_safe(pick("관리비", "maintenance_fee", default=0))

        start_raw = str(pick("계약시작일", "start_date", default="")).strip()
        start_dt = parse_date_safe(start_raw)
        start_date = start_dt.isoformat() if start_dt else start_raw

        exp_raw = str(pick("계약만기일", "만기일", "expiry_date", default="")).strip()
        exp_dt = parse_date_safe(exp_raw)
        expiry_date = exp_dt.isoformat() if exp_dt else exp_raw

        report_status = str(pick("주택임대차신고여부", "임대차신고여부", "report_status", default="미완료")).strip()
        if report_status in ("Y", "Yes", "TRUE", "true", "O", "완료", "신고완료"):
            report_status = "완료"
        elif report_status in ("대상아님", "제외", "N/A"):
            report_status = "대상아님"
        else:
            report_status = "미완료"

        occ_raw = str(pick("입주상태", "occupancy_status", default="")).strip()
        if occ_raw in ("공실", "비어있음", "vacant") or not tenant_name or "공실" in tenant_name:
            occupancy_status = "공실"
            if not tenant_name:
                tenant_name = "공실"
        else:
            occupancy_status = "입주"

        note = str(pick("비고(민원·수선이력)", "비고", "note", default="")).strip()

        raw_cid = parse_int_safe(pick("contract_id", "id", default=0))
        target_cid = None
        if raw_cid > 0:
            exists = cur.execute("SELECT id FROM contracts WHERE id = ?", (raw_cid,)).fetchone()
            if exists:
                target_cid = raw_cid
        if target_cid is None:
            target_cid = room_to_cid.get((dong, room))

        if target_cid:
            cur.execute(
                """
                UPDATE contracts
                SET dong = ?, room = ?, tenant_name = ?, phone = ?,
                    deposit = ?, rent = ?, maintenance_fee = ?,
                    start_date = ?, expiry_date = ?,
                    report_status = ?, occupancy_status = ?, note = ?
                WHERE id = ?
                """,
                (
                    dong, room, tenant_name, phone,
                    deposit, rent, maintenance_fee,
                    start_date, expiry_date,
                    report_status, occupancy_status, note,
                    target_cid,
                ),
            )
            updated += 1
        else:
            cur.execute(
                """
                INSERT INTO contracts (
                    dong, room, tenant_name, phone,
                    deposit, rent, maintenance_fee,
                    start_date, expiry_date,
                    report_status, occupancy_status, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dong, room, tenant_name, phone,
                    deposit, rent, maintenance_fee,
                    start_date, expiry_date,
                    report_status, occupancy_status, note,
                ),
            )
            target_cid = int(cur.lastrowid)
            inserted += 1

        room_to_cid[(dong, room)] = target_cid

        # 당월 수납상태 반영
        pay_str = str(pick("당월수납상태", "수납상태", "pay_status", default="")).strip()
        if pay_str and occupancy_status != "공실":
            # 기준년월 컬럼이 있으면 해당 연/월 우선 사용
            ym_str = str(pick("기준년월", "year_month", default="")).strip()
            p_year, p_month = year, month
            m_ym = re.match(r"(\d{4})[-./](\d{1,2})", ym_str)
            if m_ym:
                p_year, p_month = int(m_ym.group(1)), int(m_ym.group(2))

            p_status = "Paid" if pay_str in ("완납", "Paid", "paid", "납부", "완료", "O") else "Unpaid"
            p_date = str(pick("당월수납일", "payment_date", default="")).strip()
            if p_status == "Paid" and not p_date:
                p_date = datetime.date.today().isoformat()

            ex_p = cur.execute(
                "SELECT id FROM payments WHERE contract_id = ? AND year = ? AND month = ?",
                (target_cid, p_year, p_month),
            ).fetchone()
            if ex_p:
                cur.execute(
                    "UPDATE payments SET status = ?, payment_date = ? WHERE id = ?",
                    (p_status, p_date, ex_p["id"]),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO payments (contract_id, year, month, status, payment_date, alert_sent_date)
                    VALUES (?, ?, ?, ?, ?, '')
                    """,
                    (target_cid, p_year, p_month, p_status, p_date),
                )
            payments_synced += 1

    # 구글 시트의 월별수납이력 시트가 함께 온 경우 병합
    if payments_rows:
        for pr in payments_rows:
            d_val = str(pr.get("동") or pr.get("dong") or "").strip()
            r_val = str(pr.get("호수") or pr.get("room") or "").replace("호", "").strip()
            cid = room_to_cid.get((d_val, r_val)) or parse_int_safe(pr.get("contract_id"))
            yr = parse_int_safe(pr.get("연도") or pr.get("year"))
            mo = parse_int_safe(pr.get("월") or pr.get("month"))
            if not cid or not yr or not mo:
                continue
            st_raw = str(pr.get("상태") or pr.get("status") or "Unpaid").strip()
            amt = parse_int_safe(pr.get("수납금액") or pr.get("amount") or 0)
            st_val = "Paid" if (st_raw in ("Paid", "완납") or amt > 0) else "Unpaid"
            pdate = str(pr.get("수납일") or pr.get("payment_date") or "").strip()
            adate = str(pr.get("안내발송일") or pr.get("alert_sent_date") or "").strip()
            ex = cur.execute(
                "SELECT id FROM payments WHERE contract_id = ? AND year = ? AND month = ?",
                (cid, yr, mo),
            ).fetchone()
            if ex:
                cur.execute(
                    "UPDATE payments SET status = ?, amount = ?, payment_date = ?, alert_sent_date = ? WHERE id = ?",
                    (st_val, amt, pdate, adate, ex["id"]),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO payments (contract_id, year, month, status, amount, payment_date, alert_sent_date)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (cid, yr, mo, st_val, amt, pdate, adate),
                )
            payments_synced += 1

    # 구글 시트의 2026_월별수납금액표(매트릭스)에서 직접 수정된 금액도 자동 병합!
    if monthly_matrix_rows:
        m_yr = int(matrix_year or year or 2026)
        for mr in monthly_matrix_rows:
            d_val = str(mr.get("동") or "").strip()
            r_val = str(mr.get("호실") or mr.get("호수") or "").replace("호", "").strip()
            if d_val not in ("A동", "B동") or not r_val:
                continue
            cid = room_to_cid.get((d_val, r_val))
            if not cid:
                continue
            # 성명 변경 반영
            m_name = str(mr.get("성명") or mr.get("임차인명") or "").strip()
            if m_name:
                cur.execute("UPDATE contracts SET tenant_name = ? WHERE id = ?", (m_name, cid))
            last_pdate = str(mr.get("최근 입금일") or mr.get("11월 입금월일") or "").strip()
            for mo_i in range(1, 13):
                col_key = f"{mo_i}월"
                if col_key not in mr:
                    continue
                amt = parse_int_safe(mr.get(col_key))
                st_val = "Paid" if amt > 0 else "Unpaid"
                pdate = last_pdate if (amt > 0 and last_pdate and f"-{mo_i:02d}-" in last_pdate) else ""
                ex = cur.execute(
                    "SELECT id, payment_date FROM payments WHERE contract_id = ? AND year = ? AND month = ?",
                    (cid, m_yr, mo_i),
                ).fetchone()
                if ex:
                    keep_date = pdate or (ex["payment_date"] if st_val == "Paid" else "")
                    cur.execute(
                        "UPDATE payments SET status = ?, amount = ?, payment_date = ? WHERE id = ?",
                        (st_val, amt, keep_date, ex["id"]),
                    )
                elif amt > 0:
                    cur.execute(
                        """
                        INSERT INTO payments (contract_id, year, month, status, amount, payment_date, alert_sent_date)
                        VALUES (?, ?, ?, 'Paid', ?, ?, '')
                        """,
                        (cid, m_yr, mo_i, amt, pdate),
                    )
                payments_synced += 1

    repairs_synced = 0
    if repairs_rows:
        existing_repairs = {
            (r["dong"], r["room"], r["repair_date"], r["title"], r["cost"])
            for r in cur.execute("SELECT dong, room, repair_date, title, cost FROM repairs").fetchall()
        }
        for rr in repairs_rows:
            key = (
                str(rr.get("동") or rr.get("dong") or "").strip(),
                str(rr.get("호수") or rr.get("room") or "").strip(),
                str(rr.get("수리일") or rr.get("repair_date") or "").strip(),
                str(rr.get("제목") or rr.get("title") or "").strip(),
                parse_int_safe(rr.get("비용") or rr.get("cost") or 0),
            )
            if key[3] and key not in existing_repairs:
                cur.execute(
                    """
                    INSERT INTO repairs (dong, room, repair_date, category, title, description, cost, photo_path, receipt_path, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        key[0],
                        key[1],
                        key[2],
                        str(rr.get("분류") or rr.get("category") or "보수공사/수리").strip(),
                        key[3],
                        str(rr.get("상세내역") or rr.get("description") or "").strip(),
                        key[4],
                        str(rr.get("사진파일") or rr.get("photo_path") or "").strip(),
                        str(rr.get("영수증파일") or rr.get("receipt_path") or "").strip(),
                        str(rr.get("등록일시") or rr.get("created_at") or "").strip(),
                    ),
                )
                existing_repairs.add(key)
                repairs_synced += 1

    schedules_synced = 0
    if schedules_rows:
        existing_scheds = {
            (r["dong"], r["room"], r["event_date"], r["title"])
            for r in cur.execute("SELECT dong, room, event_date, title FROM schedules").fetchall()
        }
        for sr in schedules_rows:
            key = (
                str(sr.get("동") or sr.get("dong") or "").strip(),
                str(sr.get("호수") or sr.get("room") or "").strip(),
                str(sr.get("일정일") or sr.get("event_date") or "").strip(),
                str(sr.get("제목") or sr.get("title") or "").strip(),
            )
            if key[3] and key not in existing_scheds:
                cur.execute(
                    """
                    INSERT INTO schedules (dong, room, title, event_date, description)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        key[0],
                        key[1],
                        key[3],
                        key[2],
                        str(sr.get("메모") or sr.get("description") or "").strip(),
                    ),
                )
                existing_scheds.add(key)
                schedules_synced += 1

    conn.commit()
    conn.close()

    renewals_synced = sync_renewals_from_rows(renewals_rows or [])
    repair_ledger_synced = sync_repair_ledger_from_rows(repair_ledger_rows or [])
    kakao_logs_synced = sync_kakao_logs_from_rows(kakao_logs_rows or [])
    ai_qa_synced = sync_ai_qa_from_rows(ai_qa_rows or [])

    return {
        "updated": updated,
        "inserted": inserted,
        "payments_synced": payments_synced,
        "repairs_synced": repairs_synced + repair_ledger_synced,
        "schedules_synced": schedules_synced,
        "renewals_synced": renewals_synced,
        "kakao_logs_synced": kakao_logs_synced,
        "ai_qa_synced": ai_qa_synced,
    }
