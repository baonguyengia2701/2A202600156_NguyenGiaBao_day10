# Quality report — Lab Day 10 (nhóm)

**run_id:** clean-final  
**Ngày:** 2026-04-15

---

## 1. Tóm tắt số liệu

| Chỉ số | inject-bad (trước fix) | clean-final (sau fix) | Ghi chú |
|--------|------------------------|----------------------|---------|
| raw_records | 10 | 10 | CSV mẫu `policy_export_dirty.csv` |
| cleaned_records | 6 | 6 | Cùng số vì --no-refund-fix không ảnh hưởng quarantine |
| quarantine_records | 4 | 4 | Row 2 (dup), Row 5 (no text), Row 7 (stale HR), Row 9 (unknown doc_id) |
| Expectation halt? | **YES** — `refund_no_stale_14d_window` FAIL (violations=1) | **NO** — tất cả halt pass | Inject dùng `--skip-validate` để bypass và embed dữ liệu xấu |
| embed_prune_removed | — | 1 | Sau clean-final, chunk stale từ inject-bad bị prune |

**Chi tiết quarantine (run clean-final):**

| reason | count |
|--------|-------|
| duplicate_chunk_text | 1 (Row 2 = duplicate của Row 1) |
| missing_chunk_text | 1 (Row 5: chunk_text rỗng) |
| stale_hr_policy_effective_date | 1 (Row 7: 2025-01-01 < HR_LEAVE_MIN_DATE=2026-01-01) |
| unknown_doc_id | 1 (Row 9: legacy_catalog_xyz_zzz) |

---

## 2. Before / after retrieval (bắt buộc)

File đính kèm:
- **Before (inject xấu):** `artifacts/eval/after_inject_bad.csv`
- **After (pipeline sạch):** `artifacts/eval/after_clean_eval.csv`

### Câu hỏi then chốt: refund window (`q_refund_window`)

**Trước (inject-bad, chunk "14 ngày làm việc" còn trong index):**
```
question_id=q_refund_window
contains_expected=yes   (vẫn thấy "7 ngày" vì chunk đã fix cũng có)
hits_forbidden=YES      ← FAIL: "14 ngày làm việc" vẫn xuất hiện trong top-3 context
```

**Sau (clean-final, chunk stale đã bị prune):**
```
question_id=q_refund_window
contains_expected=yes
hits_forbidden=NO       ← PASS: không còn chunk stale trong index
```

> **Giải thích:** Khi chạy `--no-refund-fix`, chunk "14 ngày làm việc" không được fix sang 7 ngày và vẫn được embed. Eval quét toàn bộ top-3 blob, phát hiện chuỗi cấm → `hits_forbidden=yes`. Sau khi pipeline sạch chạy lại, `embed_prune_removed=1` xác nhận chunk cũ bị xóa khỏi ChromaDB.

### Merit: versioning HR — `q_leave_version`

**Trước (inject-bad):**
```
question_id=q_leave_version
contains_expected=yes       (12 ngày vẫn thấy vì row 8 còn được clean)
hits_forbidden=no
top1_doc_expected=yes       (top-1 đúng là hr_leave_policy)
```

**Sau (clean-final):**
```
question_id=q_leave_version
contains_expected=yes
hits_forbidden=no
top1_doc_expected=yes
```

> Row 7 (HR stale 2025, "10 ngày phép năm") bị quarantine bởi Rule baseline 3 + cutoff `HR_LEAVE_MIN_DATE=2026-01-01`. Expectation E6 `hr_leave_no_stale_10d_annual` xác nhận không còn marker cũ. Nếu không có rule này, agent có thể trả lời "10 ngày" cho câu hỏi về chính sách 2026.

---

## 3. Freshness & monitor

**Kết quả freshness check (manifest clean-final):**
```
FAIL {"latest_exported_at": "2026-04-10T08:00:00", "age_hours": 120.827, "sla_hours": 24.0, "reason": "freshness_sla_exceeded"}
```

**Giải thích:**
- CSV mẫu có `exported_at=2026-04-10T08:00:00` (5 ngày trước ngày chạy 2026-04-15)
- SLA = 24 giờ → `age_hours=120.8` >> SLA → **FAIL**
- Đây là FAIL **hợp lý và có chủ đích** trên data mẫu (xem FAQ trong SCORING.md)
- Trong môi trường production: SLA áp cho "pipeline run" — nếu pipeline chạy hàng ngày thì `run_timestamp` ≤ 24h là PASS; còn `latest_exported_at` đo độ tươi của bản data nguồn
- Nhóm chọn: `FRESHNESS_SLA_HOURS=24` (có thể tăng lên 168h=7 ngày nếu SLA cho batch weekly)

---

## 4. Corruption inject (Sprint 3)

**Kịch bản:** Chạy `python etl_pipeline.py run --run-id inject-bad --no-refund-fix --skip-validate`

**Loại corruption:** Bỏ qua rule fix refund window (14→7) → chunk "14 ngày làm việc" không được normalize → embed vào ChromaDB với nội dung sai

**Phát hiện qua expectation:**
```
expectation[refund_no_stale_14d_window] FAIL (halt) :: violations=1
```

**Pipeline hành xử:**
- Expectation FAIL → nếu không có `--skip-validate` → exit 2 (PIPELINE_HALT) → không embed
- Với `--skip-validate` → log WARN → vẫn embed (chỉ dùng cho demo Sprint 3)

**Phát hiện qua eval:**
- `q_refund_window: hits_forbidden=yes` — context trả về cho agent chứa thông tin sai

**Recovery:**
- Chạy lại pipeline sạch: `python etl_pipeline.py run --run-id clean-final`
- `embed_prune_removed=1` → chunk stale bị xóa khỏi index
- Verify bằng `eval_retrieval.py` → `hits_forbidden=no`

---

## 5. Hạn chế & việc chưa làm

- CSV mẫu chỉ có 10 dòng — cần thêm inject cases để test Rule 7 (short chunk) và Rule 8 (empty exported_at) trực tiếp trên file dirty
- Freshness FAIL trên data mẫu (dữ liệu 5 ngày tuổi); cần cập nhật exported_at hoặc điều chỉnh SLA để demo PASS
- Chưa tích hợp Great Expectations (GE) thật — đang dùng expectation suite tự xây
- LLM-judge eval chưa được thực hiện (retrieval keyword đủ cho Pass/Merit)
