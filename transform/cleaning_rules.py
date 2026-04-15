"""
Cleaning rules — raw export → cleaned rows + quarantine.

Baseline gồm các failure mode mở rộng (allowlist doc_id, parse ngày, HR stale version).
Sinh viên thêm ≥3 rule mới: mỗi rule phải ghi `metric_impact` (xem README — chống trivial).

Rule mới (Sprint 2):
  Rule 7 — quarantine_short_chunk: chunk_text < MIN_CHUNK_LENGTH ký tự sau strip → quarantine.
      metric_impact: inject row với chunk_text="OK." → quarantine_records +1.
  Rule 8 — quarantine_empty_exported_at: exported_at rỗng → quarantine.
      metric_impact: inject row với exported_at="" → quarantine_records +1 (freshness pipeline
      cần timestamp này để đo SLA; thiếu = không thể audit data lineage).
  Rule 9 — normalize_doc_id_lowercase: lowercase doc_id trước khi check allowlist.
      metric_impact: inject row với doc_id="IT_Helpdesk_FAQ" → không có rule: quarantine
      (unknown_doc_id); có rule: pass qua allowlist → cleaned_records +1.

Distinction: HR_LEAVE_MIN_DATE đọc từ biến môi trường HR_LEAVE_MIN_DATE (default 2026-01-01)
  thay vì hard-code. Thay đổi cutoff không cần sửa code, chỉ cần set env var.
"""

from __future__ import annotations

import csv
import hashlib
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

# Khớp export hợp lệ trong lab (mở rộng khi nhóm thêm doc mới — phải đồng bộ contract).
ALLOWED_DOC_IDS = frozenset(
    {
        "policy_refund_v4",
        "sla_p1_2026",
        "it_helpdesk_faq",
        "hr_leave_policy",
    }
)

# Rule 7: chunk_text phải đủ dài (tính bằng ký tự sau strip).
MIN_CHUNK_LENGTH = int(os.environ.get("MIN_CHUNK_LENGTH", "20"))

# Distinction: đọc từ env thay vì hard-code — cho phép thay đổi cutoff không cần sửa code.
HR_LEAVE_MIN_DATE = os.environ.get("HR_LEAVE_MIN_DATE", "2026-01-01")

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DMY_SLASH = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")


def _norm_text(s: str) -> str:
    return " ".join((s or "").strip().split()).lower()


def _stable_chunk_id(doc_id: str, chunk_text: str, seq: int) -> str:
    h = hashlib.sha256(f"{doc_id}|{chunk_text}|{seq}".encode("utf-8")).hexdigest()[:16]
    return f"{doc_id}_{seq}_{h}"


def _normalize_effective_date(raw: str) -> Tuple[str, str]:
    """
    Trả về (iso_date, error_reason).
    iso_date rỗng nếu không parse được.
    """
    s = (raw or "").strip()
    if not s:
        return "", "empty_effective_date"
    if _ISO_DATE.match(s):
        return s, ""
    m = _DMY_SLASH.match(s)
    if m:
        dd, mm, yyyy = m.group(1), m.group(2), m.group(3)
        return f"{yyyy}-{mm}-{dd}", ""
    return "", "invalid_effective_date_format"


def load_raw_csv(path: Path) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for r in reader:
            rows.append({k: (v or "").strip() for k, v in r.items()})
    return rows


def clean_rows(
    rows: List[Dict[str, str]],
    *,
    apply_refund_window_fix: bool = True,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Trả về (cleaned, quarantine).

    Baseline (mở rộng theo narrative Day 10):
    1) Rule 9 — normalize_doc_id_lowercase: lowercase doc_id trước khi check allowlist.
       metric_impact: inject "IT_Helpdesk_FAQ" → không có rule bị quarantine, có rule → cleaned.
    2) Quarantine: doc_id không thuộc allowlist (export lạ / catalog sai).
    3) Rule 8 — quarantine_empty_exported_at: exported_at rỗng → quarantine.
       metric_impact: inject row với exported_at="" → quarantine_records +1.
    4) Chuẩn hoá effective_date sang YYYY-MM-DD; quarantine nếu không parse được.
    5) Quarantine: chunk hr_leave_policy có effective_date < HR_LEAVE_MIN_DATE (env var, default 2026-01-01).
    6) Quarantine: chunk_text rỗng hoặc effective_date rỗng sau chuẩn hoá.
    7) Loại trùng nội dung chunk_text (giữ bản đầu).
    8) Rule 7 — quarantine_short_chunk: chunk_text < MIN_CHUNK_LENGTH ký tự sau strip.
       metric_impact: inject "OK." → quarantine_records +1.
    9) Fix stale refund: policy_refund_v4 chứa '14 ngày làm việc' → 7 ngày.
    """
    quarantine: List[Dict[str, Any]] = []
    seen_text: set[str] = set()
    cleaned: List[Dict[str, Any]] = []
    seq = 0

    for raw in rows:
        # Rule 9: normalize doc_id sang lowercase trước khi check allowlist.
        # Phòng trường hợp export viết sai case (IT_Helpdesk_FAQ, Policy_Refund_V4, v.v.)
        doc_id = (raw.get("doc_id") or "").strip().lower()
        text = raw.get("chunk_text", "")
        eff_raw = raw.get("effective_date", "")
        exported_at = raw.get("exported_at", "")

        if doc_id not in ALLOWED_DOC_IDS:
            quarantine.append({**raw, "reason": "unknown_doc_id"})
            continue

        # Rule 8: exported_at bắt buộc có giá trị — cần thiết cho freshness SLA audit.
        if not exported_at.strip():
            quarantine.append({**raw, "reason": "missing_exported_at"})
            continue

        eff_norm, eff_err = _normalize_effective_date(eff_raw)
        if eff_err == "empty_effective_date":
            quarantine.append({**raw, "reason": "missing_effective_date"})
            continue
        if eff_err == "invalid_effective_date_format":
            quarantine.append({**raw, "reason": eff_err, "effective_date_raw": eff_raw})
            continue

        # Distinction: dùng HR_LEAVE_MIN_DATE từ env (không hard-code "2026-01-01").
        if doc_id == "hr_leave_policy" and eff_norm < HR_LEAVE_MIN_DATE:
            quarantine.append(
                {
                    **raw,
                    "reason": "stale_hr_policy_effective_date",
                    "effective_date_normalized": eff_norm,
                    "hr_leave_min_date": HR_LEAVE_MIN_DATE,
                }
            )
            continue

        if not text:
            quarantine.append({**raw, "reason": "missing_chunk_text"})
            continue

        key = _norm_text(text)
        if key in seen_text:
            quarantine.append({**raw, "reason": "duplicate_chunk_text"})
            continue
        seen_text.add(key)

        # Rule 7: quarantine_short_chunk — chunk quá ngắn không có giá trị retrieval.
        # MIN_CHUNK_LENGTH đọc từ env (default 20). metric_impact: inject "OK." → quar +1.
        if len(text.strip()) < MIN_CHUNK_LENGTH:
            quarantine.append({**raw, "reason": "chunk_too_short", "chunk_length": len(text.strip())})
            continue

        fixed_text = text
        if apply_refund_window_fix and doc_id == "policy_refund_v4":
            if "14 ngày làm việc" in fixed_text:
                fixed_text = fixed_text.replace(
                    "14 ngày làm việc",
                    "7 ngày làm việc",
                )
                fixed_text += " [cleaned: stale_refund_window]"

        seq += 1
        cleaned.append(
            {
                "chunk_id": _stable_chunk_id(doc_id, fixed_text, seq),
                "doc_id": doc_id,
                "chunk_text": fixed_text,
                "effective_date": eff_norm,
                "exported_at": exported_at or "",
            }
        )

    return cleaned, quarantine


def write_cleaned_csv(path: Path, rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("chunk_id,doc_id,chunk_text,effective_date,exported_at\n", encoding="utf-8")
        return
    fieldnames = ["chunk_id", "doc_id", "chunk_text", "effective_date", "exported_at"]
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fieldnames})


def write_quarantine_csv(path: Path, rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("chunk_id,doc_id,chunk_text,effective_date,exported_at,reason\n", encoding="utf-8")
        return
    keys: List[str] = []
    seen_k: set[str] = set()
    for r in rows:
        for k in r.keys():
            if k not in seen_k:
                seen_k.add(k)
                keys.append(k)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore", restval="")
        w.writeheader()
        for r in rows:
            w.writerow(r)
