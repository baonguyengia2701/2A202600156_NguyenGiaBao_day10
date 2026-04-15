# Báo Cáo Cá Nhân — Lab Day 10: Data Pipeline & Observability

**Họ và tên:** Nguyễn Gia Bảo
**Vai trò:** Cleaning & Quality Owner  
**Ngày nộp:** 2026-04-15  
**Độ dài yêu cầu:** 400–650 từ

---

## 1. Tôi phụ trách phần nào?

**File / module:**

- `transform/cleaning_rules.py` — thêm Rule 7 (`quarantine_short_chunk`), Rule 8 (`quarantine_empty_exported_at`), Rule 9 (`normalize_doc_id_lowercase`); cập nhật module-level docstring ghi `metric_impact`
- `quality/expectations.py` — thêm E7 (`no_duplicate_chunk_ids`, halt) và E8 (`min_distinct_doc_ids`, warn)
- `contracts/data_contract.yaml` — điền `owner_team`, `alert_channel`; ghi nhận `policy_versioning.hr_leave_min_effective_date`

**Kết nối với thành viên khác:**

- Rule 9 (normalize lowercase) và E7 (no_duplicate_chunk_ids) liên quan trực tiếp đến Embed Owner: nếu chunk_id duplicate → `col.upsert()` không xác định
- Rule 8 (missing_exported_at) liên quan đến Monitoring Owner: `freshness_check` cần `exported_at` để tính `age_hours`

**Bằng chứng:**

- Function `clean_rows()` trong `transform/cleaning_rules.py`: constants `MIN_CHUNK_LENGTH`, `HR_LEAVE_MIN_DATE` đọc từ `os.environ`
- Function `run_expectations()` trong `quality/expectations.py`: E7 và E8 được append vào `results` list

---

## 2. Một quyết định kỹ thuật

**Quyết định: Chọn `halt` cho E7 (`no_duplicate_chunk_ids`) và `warn` cho E8 (`min_distinct_doc_ids`)**

E7 được đặt severity `halt` vì duplicate `chunk_id` trực tiếp gây ra hành vi không xác định trong ChromaDB: `col.upsert()` với ID đã tồn tại sẽ ghi đè, nhưng nếu 2 dòng có cùng ID nhưng text khác nhau — dòng thứ 2 sẽ ghi đè dòng thứ 1 mà không cảnh báo. Điều này tạo ra index không nhất quán và retrieval sai mà không có signal rõ ràng.

E8 được đặt severity `warn` vì `distinct_doc_ids < 2` không ngăn retrieval hoạt động — chỉ cảnh báo rằng corpus có thể quá hẹp (ví dụ: quarantine rule quá aggressive đã loại hết dữ liệu từ một doc type). Pipeline vẫn nên chạy tiếp để Embed Owner có thể kiểm tra collection.

Kết quả run `sprint2`: `expectation[no_duplicate_chunk_ids] OK (halt) :: duplicate_ids=0` và `expectation[min_distinct_doc_ids] OK (warn) :: distinct_doc_ids=4` — xác nhận baseline CSV không có vấn đề, expectations chỉ phát hiện khi inject.

---

## 3. Một lỗi hoặc anomaly đã xử lý

**Triệu chứng:** Chạy inject (`run-id=inject-bad`) với `--skip-validate` trên Windows PowerShell → pipeline crash với `UnicodeEncodeError: 'charmap' codec can't encode character '\u2192'`.

**Metric/check phát hiện:** Pipeline exit với traceback trước khi embed, nhưng không có `PIPELINE_HALT` hay `PIPELINE_OK` trong output → embed không xảy ra → `after_inject_bad.csv` sẽ phản ánh data từ run trước (clean), không phải inject.

**Fix:** Set `$env:PYTHONIOENCODING="utf-8"` trước khi chạy lệnh trên PowerShell. Nguyên nhân: `etl_pipeline.py` có ký tự `→` (U+2192) trong chuỗi log message tiếng Việt; Windows cp1252 không encode được ký tự này.

**Sau fix:** Pipeline inject chạy thành công, `embed_prune_removed=1` xác nhận chunk cũ bị xóa và chunk stale được embed, `expectation[refund_no_stale_14d_window] FAIL (halt) :: violations=1` ghi đúng trong log.

---

## 4. Bằng chứng trước / sau

**run_id inject-bad** (`artifacts/eval/after_inject_bad.csv`):
```
q_refund_window,...,contains_expected=yes,hits_forbidden=yes,...
```

**run_id clean-final** (`artifacts/eval/after_clean_eval.csv`):
```
q_refund_window,...,contains_expected=yes,hits_forbidden=no,...
```

Delta: `hits_forbidden` từ `yes` → `no` sau khi pipeline sạch chạy lại. `embed_prune_removed=1` trong log `run_clean-final.log` xác nhận vector stale bị xóa khỏi ChromaDB.

---

## 5. Cải tiến tiếp theo

Nếu có thêm 2 giờ: thêm vào `data/raw/policy_export_dirty.csv` 3 inject rows — một row với `chunk_text="OK."` (test Rule 7), một row với `exported_at=""` (test Rule 8), một row với `doc_id="IT_Helpdesk_FAQ"` uppercase (test Rule 9) — để bảng `metric_impact` có số liệu thực trên file dirty gốc thay vì chỉ mô tả kịch bản inject. Điều này làm cho chứng cứ "non-trivial" rõ ràng hơn khi giảng viên chạy `python etl_pipeline.py run` trực tiếp.
