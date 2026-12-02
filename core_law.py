import json
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

import requests

import core_db as db

QUICK_LAW_TOPICS = [
    "주택임대차",
    "계약갱신",
    "임대차보증금",
    "차임연체",
    "전세사기",
    "상가건물 임대차",
    "권리금",
]


def search_law_items(query: str, target: str = "law", oc_id: str = "") -> Tuple[List[Dict[str, Any]], str]:
    q = (query or "").strip()
    if not q:
        return [], "검색어를 입력해 주세요."

    cache_key = f"{target}:{q}"
    conn = db.get_db()
    row = conn.execute(
        "SELECT json_data FROM law_search_cache WHERE cache_key = ?", (cache_key,)
    ).fetchone()
    if row:
        conn.close()
        try:
            items = json.loads(row["json_data"])
            return items, "로컬 법령 캐시에서 즉시 조회됨"
        except Exception:
            pass

    # 부분 일치 캐시 검색
    like_rows = conn.execute(
        "SELECT cache_key, json_data FROM law_search_cache WHERE cache_key LIKE ?",
        (f"{target}:%{q}%",),
    ).fetchall()
    conn.close()
    if like_rows:
        merged: List[Dict[str, Any]] = []
        seen = set()
        for lr in like_rows:
            try:
                for it in json.loads(lr["json_data"]):
                    key = it.get("id")
                    if key not in seen:
                        seen.add(key)
                        merged.append(it)
            except Exception:
                pass
        if merged:
            return merged, "로컬 법령 캐시(관련 키워드)에서 조회됨"

    # 실시간 국가법령정보센터 Open API 조회
    oc = (oc_id or db.get_setting("law_oc_id", db.DEFAULT_LAW_OC_ID)).strip() or db.DEFAULT_LAW_OC_ID
    enc = urllib.parse.quote(q)
    display = 15 if target == "law" else 20
    url = f"https://www.law.go.kr/DRF/lawSearch.do?OC={oc}&target={target}&display={display}&type=JSON&query={enc}"

    try:
        resp = requests.get(url, timeout=10)
        if resp.status_code != 200:
            return [], f"국가법령정보센터 응답 오류(HTTP {resp.status_code})"
        data = resp.json()
        items: List[Dict[str, Any]] = []

        if target == "law":
            raw_list = data.get("LawSearch", {}).get("law", [])
            if isinstance(raw_list, dict):
                raw_list = [raw_list]
            for it in raw_list:
                items.append(
                    {
                        "id": str(it.get("법령일련번호") or it.get("법령ID") or ""),
                        "target": "law",
                        "title": f"{it.get('법령명한글', '')} ({it.get('법령구분명', '')})".strip(),
                        "sub": f"소관: {it.get('소관부처명', '-')} | 공포일: {it.get('공포일자', '-')} | 시행일: {it.get('시행일자', '-')}",
                    }
                )
        else:
            raw_list = data.get("PrecSearch", {}).get("prec", [])
            if isinstance(raw_list, dict):
                raw_list = [raw_list]
            for it in raw_list:
                items.append(
                    {
                        "id": str(it.get("판례일련번호") or ""),
                        "target": "prec",
                        "title": f"[{it.get('사건번호', '')}] {it.get('사건명', '')}".strip(),
                        "sub": f"선고일: {it.get('선고일자', '-')} | 법원: {it.get('법원명', '-')}",
                    }
                )

        if items:
            conn = db.get_db()
            conn.execute(
                "INSERT OR REPLACE INTO law_search_cache (cache_key, json_data) VALUES (?, ?)",
                (cache_key, json.dumps(items, ensure_ascii=False)),
            )
            conn.commit()
            conn.close()
            return items, "국가법령정보센터 실시간 조회 완료"
        return [], "검색 결과가 없습니다."
    except Exception as e:
        return [], f"실시간 조회 실패 ({e}) — 국가법령정보센터 바로가기 링크를 이용해 주세요."


def get_law_detail(item_id: str, target: str = "law", oc_id: str = "") -> Optional[Dict[str, Any]]:
    detail_key = f"{target}:{item_id}"
    conn = db.get_db()
    row = conn.execute(
        "SELECT json_data FROM law_detail_cache WHERE detail_key = ?", (detail_key,)
    ).fetchone()
    conn.close()
    if row:
        try:
            return json.loads(row["json_data"])
        except Exception:
            pass

    oc = (oc_id or db.get_setting("law_oc_id", db.DEFAULT_LAW_OC_ID)).strip() or db.DEFAULT_LAW_OC_ID
    url = (
        f"https://www.law.go.kr/DRF/lawService.do?OC={oc}&target=law&MST={item_id}&type=XML"
        if target == "law"
        else f"https://www.law.go.kr/DRF/lawService.do?OC={oc}&target=prec&ID={item_id}&type=XML"
    )
    try:
        resp = requests.get(url, timeout=10)
        if resp.status_code != 200:
            return None
        root = ET.fromstring(resp.content)
        if target == "law":
            title = (root.findtext(".//법령명_한글") or "법령 상세").strip()
            meta = f"시행일자: {root.findtext('.//시행일자') or '-'} | 공포일자: {root.findtext('.//공포일자') or '-'}"
            parts = []
            for jo in root.findall(".//조문단위")[:40]:
                txt = (jo.findtext("조문내용") or "").strip()
                if txt:
                    parts.append(f"<p style='margin:6px 0; line-height:1.6;'>{txt}</p>")
            html_body = "\n".join(parts) or "<p>상세 조문이 없습니다.</p>"
        else:
            title = (root.findtext(".//사건명") or "판례 상세").strip()
            meta = f"사건번호: {root.findtext('.//사건번호') or '-'} | 선고일자: {root.findtext('.//선고일자') or '-'}"
            summary = (root.findtext(".//판시사항") or "").strip()
            gist = (root.findtext(".//판결요지") or "").strip()
            html_body = f"<h4>판시사항</h4><p>{summary or '-'}</p><h4>판결요지</h4><p>{gist or '-'}</p>"

        result = {"title": title, "meta": meta, "html": html_body}
        conn = db.get_db()
        conn.execute(
            "INSERT OR REPLACE INTO law_detail_cache (detail_key, json_data) VALUES (?, ?)",
            (detail_key, json.dumps(result, ensure_ascii=False)),
        )
        conn.commit()
        conn.close()
        return result
    except Exception:
        return None
