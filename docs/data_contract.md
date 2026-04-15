# Data contract — Lab Day 10

> Đồng bộ với `contracts/data_contract.yaml` — owner: AI-in-Action Lab Group

---

## 1. Nguồn dữ liệu (source map)

| Nguồn | Phương thức ingest | Failure mode chính | Metric / alert |
|-------|-------------------|-------------------|----------------|
| `data/docs/policy_refund_v4.txt` | CSV export (`policy_export_dirty.csv`) — trường `doc_id=policy_refund_v4` | Chunk stale chứa "14 ngày làm việc" từ bản v3 cũ (migration lỗi) | `quarantine_records` tăng khi inject; expectation `refund_no_stale_14d_window` FAIL |
| `data/docs/hr_leave_policy.txt` | CSV export — `doc_id=hr_leave_policy` | Version xung đột: bản 2025 (10 ngày) vs 2026 (12 ngày); `effective_date < 2026-01-01` → stale | `quarantine_records` tăng; expectation `hr_leave_no_stale_10d_annual` FAIL |
| `data/docs/sla_p1_2026.txt` | CSV export — `doc_id=sla_p1_2026` | Thiếu `effective_date` hoặc ngày sai định dạng (DD/MM/YYYY) | `quarantine_records` tăng; metric `non_iso_rows` trong expectation E5 |
| `data/docs/it_helpdesk_faq.txt` | CSV export — `doc_id=it_helpdesk_faq` | Duplicate chunk (export nhiều lần); `doc_id` viết sai case (IT_Helpdesk_FAQ) | `quarantine_records` tăng (duplicate); Rule 9 normalize lowercase fix case |

---

## 2. Schema cleaned

| Cột | Kiểu | Bắt buộc | Ghi chú |
|-----|------|----------|---------|
| chunk_id | string | Có | SHA-256 hash của `doc_id|chunk_text|seq` (16 ký tự) — ổn định qua rerun |
| doc_id | string | Có | Phải nằm trong `ALLOWED_DOC_IDS` (4 giá trị); lowercase hóa trước khi check |
| chunk_text | string | Có | Tối thiểu 20 ký tự sau strip; không được rỗng hoặc chỉ whitespace |
| effective_date | date (YYYY-MM-DD) | Có | Chuẩn hóa từ ISO hoặc DD/MM/YYYY; rỗng/invalid → quarantine |
| exported_at | datetime | Có | ISO timestamp; rỗng → quarantine (cần cho freshness SLA) |

---

## 3. Quy tắc quarantine vs drop

Tất cả record bị reject được ghi vào `artifacts/quarantine/quarantine_<run_id>.csv` kèm cột `reason`:

| Reason | Điều kiện | Hành động |
|--------|-----------|-----------|
| `unknown_doc_id` | `doc_id` không thuộc allowlist sau normalize | Quarantine |
| `missing_effective_date` | `effective_date` rỗng | Quarantine |
| `invalid_effective_date_format` | Không parse được sang ISO | Quarantine |
| `stale_hr_policy_effective_date` | `doc_id=hr_leave_policy` và `effective_date < HR_LEAVE_MIN_DATE` | Quarantine |
| `missing_chunk_text` | `chunk_text` rỗng | Quarantine |
| `missing_exported_at` | `exported_at` rỗng | Quarantine (Rule 8 mới) |
| `chunk_too_short` | `len(chunk_text.strip()) < 20` | Quarantine (Rule 7 mới) |
| `duplicate_chunk_text` | Trùng nội dung với chunk đã xử lý | Quarantine |

Record trong quarantine **không** được embed. Để re-ingest: sửa nguồn gốc và chạy lại pipeline với `run_id` mới.  
Approve merge: Data Owner (owner_team) review quarantine CSV và xác nhận bằng tay trước khi xóa.

---

## 4. Phiên bản & canonical

| Document | Source of truth | Version hiện tại | Cutoff versioning |
|----------|----------------|-----------------|-------------------|
| Policy Refund | `data/docs/policy_refund_v4.txt` | v4 (7 ngày làm việc) | Chunk chứa "14 ngày làm việc" → stale (bản v3) |
| HR Leave Policy | `data/docs/hr_leave_policy.txt` | 2026 (12 ngày phép) | `effective_date < HR_LEAVE_MIN_DATE` env var (default: `2026-01-01`) |
| SLA P1 | `data/docs/sla_p1_2026.txt` | 2026 | Không có version conflict hiện tại |
| IT Helpdesk FAQ | `data/docs/it_helpdesk_faq.txt` | Hiện hành | Không có version conflict hiện tại |

> **Distinction note:** `HR_LEAVE_MIN_DATE` được đọc từ environment variable (`.env`) hoặc `contracts/data_contract.yaml` — không hard-code trong code. Thay đổi cutoff không cần sửa code, chỉ cần cập nhật `.env` hoặc contract.
