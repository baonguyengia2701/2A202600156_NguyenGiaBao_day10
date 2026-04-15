# Báo Cáo Nhóm — Lab Day 10: Data Pipeline & Data Observability

**Tên nhóm:** AI-in-Action Lab Group  
**Thành viên:**
| Tên | Vai trò (Day 10) |
|-----|------------------|
| Hiếu | Ingestion / Raw Owner |
| Bảo | Cleaning & Quality Owner |
| Thành | Embed & Idempotency Owner | 
| Trung | Monitoring / Docs Owner | 

**Ngày nộp:** 2026-04-15  
**Repo:** D:/Lecture-Day-08-09-10  
**Độ dài khuyến nghị:** 600–1000 từ

---

> **Artifact tham chiếu chính:**
> - run_id tốt: `clean-final` → `artifacts/manifests/manifest_clean-final.json`
> - run_id inject: `inject-bad` → `artifacts/manifests/manifest_inject-bad.json`
> - Before eval: `artifacts/eval/after_inject_bad.csv`
> - After eval: `artifacts/eval/after_clean_eval.csv`

---

## 1. Pipeline tổng quan

**Nguồn raw:** `data/raw/policy_export_dirty.csv` — 10 dòng từ 4 doc_id khác nhau, có chứa duplicate, missing fields, ngày sai format, version conflict và unknown doc_id mô phỏng export thực tế từ hệ nguồn.

**Chuỗi lệnh chạy end-to-end:**

```bash
# Setup (lần đầu)
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env

# Chạy pipeline chuẩn
python etl_pipeline.py run

# Kiểm tra freshness
python etl_pipeline.py freshness --manifest artifacts/manifests/manifest_clean-final.json

# Eval retrieval
python eval_retrieval.py --out artifacts/eval/after_clean_eval.csv
```

**Lệnh chạy một dòng (pipeline chuẩn):**
```bash
python etl_pipeline.py run
```

**`run_id` lấy ở đâu:** Trường `run_id=` trên dòng đầu tiên của log `artifacts/logs/run_<id>.log`; cũng nằm trong manifest JSON trường `"run_id"`.

**Kết quả run clean-final:**
- `raw_records=10` → `cleaned_records=6` → `quarantine_records=4`
- Tất cả 8 expectations pass (6 baseline + 2 mới)
- `embed_upsert count=6 collection=day10_kb`
- `manifest_written=artifacts/manifests/manifest_clean-final.json`

---

## 2. Cleaning & expectation

**Baseline rules (6 rules nhận được):** allowlist doc_id, normalize effective_date, stale HR version, missing chunk_text, dedupe chunk_text, fix stale refund (14→7 ngày).

**Nhóm thêm ≥3 rule mới** (file: `transform/cleaning_rules.py`):

### 2a. Bảng metric_impact (bắt buộc — chống trivial)

| Rule / Expectation mới | Trước (số liệu) | Sau / khi inject (số liệu) | Chứng cứ |
|------------------------|-----------------|---------------------------|----------|
| **Rule 9: normalize_doc_id_lowercase** | Inject row `doc_id="IT_Helpdesk_FAQ"` → `quarantine_records` tăng (unknown_doc_id) | Với rule: `cleaned_records` tăng 1 (pass qua allowlist) | Thay đổi `cleaned_records` đo được khi inject uppercase doc_id |
| **Rule 8: quarantine_empty_exported_at** | Inject row với `exported_at=""` → không có rule: row đi vào cleaned nhưng thiếu timestamp SLA | Với rule: `quarantine_records` tăng 1, reason=`missing_exported_at` | Freshness pipeline không thể đo `age_hours` nếu thiếu trường này |
| **Rule 7: quarantine_short_chunk** (MIN_CHUNK_LENGTH=20) | Inject row với `chunk_text="OK."` → không có rule: row vào cleaned (3 ký tự < 20) | Với rule: `quarantine_records` tăng 1, reason=`chunk_too_short` | Chunk quá ngắn không có giá trị retrieval; E4 baseline chỉ warn ở 8 ký tự |
| **E7: no_duplicate_chunk_ids (halt)** | Bypass cleaning + inject 2 rows cùng doc_id/text/seq → `duplicate_ids=1` → FAIL halt | Pipeline chuẩn: `duplicate_ids=0` → OK | Bảo vệ ChromaDB khỏi upsert không xác định khi có collision |
| **E8: min_distinct_doc_ids (warn)** | Inject CSV chỉ có `doc_id=policy_refund_v4` → `distinct_doc_ids=1` < 2 → WARN | Pipeline chuẩn: `distinct_doc_ids=4` → OK | Phát hiện over-quarantine hoặc thiếu content type trong index |
| **Distinction: HR_LEAVE_MIN_DATE từ env** | Hard-code `"2026-01-01"` trong code | Đọc `os.environ.get("HR_LEAVE_MIN_DATE", "2026-01-01")` → set `HR_LEAVE_MIN_DATE=2027-01-01` → quarantine thêm row HR 2026 | Thay đổi cutoff không cần sửa code; `quarantine_records` thay đổi khi đổi env var |

**Rule chính (baseline + mở rộng):**

- Rule 1: `unknown_doc_id` → quarantine Row 9 (`legacy_catalog_xyz_zzz`)
- Rule 2: normalize `effective_date` DD/MM/YYYY → ISO (Row 10: `01/02/2026` → `2026-02-01`)
- Rule 3: `stale_hr_policy_effective_date` → quarantine Row 7 (`2025-01-01 < HR_LEAVE_MIN_DATE`)
- Rule 4: `missing_chunk_text` → quarantine Row 5 (chunk_text rỗng)
- Rule 5: `duplicate_chunk_text` → quarantine Row 2 (duplicate Row 1)
- Rule 6: fix stale refund `14 ngày làm việc` → `7 ngày làm việc` (Row 3)
- Rule 7 (mới): `chunk_too_short` (len < 20) → quarantine
- Rule 8 (mới): `missing_exported_at` → quarantine
- Rule 9 (mới): normalize `doc_id` lowercase trước allowlist check

**Ví dụ expectation fail (Sprint 3):**
```
run_id=inject-bad (--no-refund-fix)
expectation[refund_no_stale_14d_window] FAIL (halt) :: violations=1
WARN: expectation failed but --skip-validate → tiếp tục embed (chỉ dùng cho demo Sprint 3).
```

---

## 3. Before / after ảnh hưởng retrieval

**Kịch bản inject:** Chạy `python etl_pipeline.py run --run-id inject-bad --no-refund-fix --skip-validate`

- `--no-refund-fix`: bỏ qua Rule 6 → chunk "14 ngày làm việc" không được normalize → embed vào index với nội dung sai
- `--skip-validate`: bypass expectation halt → embed dù E3 FAIL
- `embed_prune_removed=1`: chunk có hash khác (bản fixed vs bản gốc) → vector cũ bị xóa, vector sai được thêm vào

**Kết quả định lượng (so sánh 2 file CSV):**

| Câu hỏi | after_inject_bad.csv | after_clean_eval.csv | Diễn giải |
|---------|---------------------|---------------------|-----------|
| `q_refund_window` | `contains_expected=yes`, **`hits_forbidden=yes`** | `contains_expected=yes`, **`hits_forbidden=no`** | Context còn chunk "14 ngày" khi inject; không còn sau clean |
| `q_p1_sla` | `contains_expected=yes`, `hits_forbidden=no` | `contains_expected=yes`, `hits_forbidden=no` | Không bị ảnh hưởng bởi inject |
| `q_lockout` | `contains_expected=yes`, `hits_forbidden=no` | `contains_expected=yes`, `hits_forbidden=no` | Không bị ảnh hưởng |
| `q_leave_version` (Merit) | `contains_expected=yes`, `hits_forbidden=no`, `top1_doc_expected=yes` | `contains_expected=yes`, `hits_forbidden=no`, `top1_doc_expected=yes` | HR stale đã bị quarantine bởi Rule 3 — cả 2 scenario đều clean vì HR baseline rule chạy độc lập với `--no-refund-fix` |

**Điểm mấu chốt:** `hits_forbidden` quét toàn bộ top-3 blob (không chỉ top-1). Khi inject: `q_refund_window` thấy "14 ngày làm việc" trong context → `hits_forbidden=yes`. Sau khi chạy lại pipeline sạch: `embed_prune_removed=1` xóa chunk stale → `hits_forbidden=no`.

---

## 4. Freshness & monitoring

**SLA chọn:** `FRESHNESS_SLA_HOURS=24` (mặc định từ `.env.example`)

**Kết quả run clean-final:**
```
FAIL {"latest_exported_at": "2026-04-10T08:00:00", "age_hours": 121.5, "sla_hours": 24.0, "reason": "freshness_sla_exceeded"}
```

**Giải thích:** CSV mẫu có `exported_at=2026-04-10T08:00:00` (5 ngày trước ngày chạy 2026-04-15). Đây là FAIL **hợp lý và có chủ đích** trên data mẫu lab — timestamp cố định để kiểm tra cơ chế freshness. Trong production: pipeline chạy daily → `latest_exported_at` ≤ 24h → PASS.

**Distinction — freshness 2 boundary:**
- **Boundary 1 (ingest):** `latest_exported_at` = max `exported_at` trong cleaned → đo độ tươi data nguồn
- **Boundary 2 (publish):** `run_timestamp` trong manifest = thời điểm pipeline finish → đo độ trễ từ trigger đến agent nhận được data

---

## 5. Liên hệ Day 09

Pipeline Day 10 sử dụng cùng `data/docs/` corpus với Day 09 nhưng **tách collection** `day10_kb` để:
- Không làm bẩn vector store Day 09 khi inject test (Sprint 3)
- Kiểm soát toàn bộ qua ETL pipeline (ingest → clean → validate → embed) thay vì ingest thẳng từ text file

Nếu nhóm muốn tích hợp lại Day 09 multi-agent: chỉ cần trỏ agent `retrieval_tool` sang collection `day10_kb` — dữ liệu đã qua ETL sạch hơn và có versioning rõ ràng hơn.

---

## 6. Rủi ro còn lại & việc chưa làm

- CSV mẫu chỉ 10 dòng — chưa inject trực tiếp để demo Rule 7 (short_chunk) và Rule 8 (empty exported_at) trên file dirty gốc
- Freshness FAIL trên data mẫu — cần giải thích rõ trong runbook (đã có)
- Chưa tích hợp Great Expectations thật (dùng expectation suite tự xây)
- LLM-judge eval chưa thực hiện (retrieval keyword đủ cho Pass/Merit)
- Windows encoding issue: cần set `PYTHONIOENCODING=utf-8` trước khi chạy với `--skip-validate` trên Windows PowerShell
