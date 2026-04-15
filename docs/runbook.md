# Runbook — Lab Day 10 (Data Pipeline & Observability)

**Owner:** AI-in-Action Lab Group  
**Cập nhật:** 2026-04-15  
**Collection:** `day10_kb` (ChromaDB)

---

## Symptom

Agent hoặc người dùng nhận được câu trả lời **sai về policy**:

- Agent trả lời **"14 ngày làm việc"** thay vì "7 ngày" cho câu hỏi về hoàn tiền
- Agent trả lời **"10 ngày phép năm"** thay vì "12 ngày" cho chính sách nghỉ phép 2026
- Retrieval trả về chunk từ **doc_id không hợp lệ** (`legacy_catalog_xyz_zzz`, v.v.)
- Pipeline exit code **2** (PIPELINE_HALT) hoặc **3** (embed error) sau khi chạy `etl_pipeline.py run`

---

## Detection

Các metric và tín hiệu báo lỗi:

| Signal | Nguồn | Mức độ |
|--------|-------|--------|
| `expectation[refund_no_stale_14d_window] FAIL` | `artifacts/logs/run_<id>.log` | **halt** — pipeline dừng |
| `expectation[hr_leave_no_stale_10d_annual] FAIL` | log | **halt** |
| `expectation[no_duplicate_chunk_ids] FAIL` | log | **halt** |
| `hits_forbidden=yes` (bất kỳ dòng nào) | `artifacts/eval/after_*.csv` | retrieval bị nhiễm |
| `freshness_check=FAIL` | log / manifest | data quá cũ theo SLA |
| `quarantine_records` tăng đột biến so với run trước | log / manifest | nguồn data thay đổi |
| `embed_prune_removed` > 0 sau rerun không có thay đổi CSV | log | pipeline không idempotent |

---

## Diagnosis

| Bước | Việc làm | Kết quả mong đợi |
|------|----------|------------------|
| 1 | Kiểm tra `artifacts/manifests/manifest_<run_id>.json` — xem `cleaned_records`, `quarantine_records`, `no_refund_fix`, `skipped_validate` | `no_refund_fix=false`, `skipped_validate=false` trong run chuẩn |
| 2 | Mở `artifacts/quarantine/quarantine_<run_id>.csv` — lọc cột `reason` | Xác định loại lỗi: `stale_hr_policy_effective_date`, `unknown_doc_id`, `missing_exported_at`, v.v. |
| 3 | Xem log `artifacts/logs/run_<run_id>.log` — tìm dòng `expectation[...] FAIL` | Tìm expectation nào fail và severity (warn/halt) |
| 4 | Chạy `python eval_retrieval.py --out artifacts/eval/diag_<date>.csv` | Kiểm tra `hits_forbidden` và `contains_expected` cho từng câu hỏi |
| 5 | So sánh `embed_upsert count` giữa run hiện tại và run trước trong log | Nếu count tăng bất thường: kiểm tra prune logic |

**Lệnh chuẩn đoán nhanh:**
```bash
# Xem 20 dòng cuối log run gần nhất
Get-Content artifacts\logs\run_clean-final.log

# Kiểm tra freshness
python etl_pipeline.py freshness --manifest artifacts/manifests/manifest_clean-final.json

# Chạy eval kiểm tra retrieval
python eval_retrieval.py --out artifacts/eval/diag.csv
```

---

## Mitigation

**Trường hợp 1: Chunk stale còn trong index (hits_forbidden=yes)**
```bash
# Chạy lại pipeline sạch — prune tự động xóa chunk cũ
python etl_pipeline.py run --run-id recovery-$(date +%Y%m%d)
# Verify
python eval_retrieval.py --out artifacts/eval/verify_recovery.csv
```

**Trường hợp 2: Expectation halt (exit 2)**
```bash
# Tìm violation trong log
Get-Content artifacts\logs\run_<id>.log | Select-String "FAIL"
# Sửa nguồn dữ liệu hoặc cleaning rule rồi rerun
python etl_pipeline.py run --run-id fix-<id>
```

**Trường hợp 3: Freshness FAIL**
- Nếu data mẫu (exported_at cũ): giải thích trong quality report — FAIL hợp lý
- Nếu production: trigger ingest mới từ nguồn, cập nhật `exported_at`
- Tạm thời: tăng `FRESHNESS_SLA_HOURS` trong `.env` nếu SLA policy thay đổi
- Tạm banner: thông báo cho người dùng "data snapshot có thể không mới nhất"

**Trường hợp 4: Freshness WARN (no timestamp)**
- Kiểm tra manifest có trường `latest_exported_at` không
- Nếu thiếu: kiểm tra Rule 8 (`missing_exported_at`) — có thể quarantine hết dòng có timestamp

---

## Prevention

1. **Expectation tự động halt** khi có chunk stale (E3, E6) — pipeline không embed dữ liệu xấu trừ khi dùng `--skip-validate` có chủ đích (chỉ cho demo/test)

2. **Prune idempotent** — mỗi lần `run`, index được đồng bộ hoàn toàn với cleaned output; không cần manual cleanup

3. **Freshness SLA** — `monitoring/freshness_check.py` tích hợp trong mỗi `run`; FAIL sẽ log rõ `age_hours` vs `sla_hours`

4. **Quarantine CSV** — mọi record bị reject đều có `reason`; Owner review định kỳ để phát hiện pattern lỗi từ nguồn

5. **Distinction — HR_LEAVE_MIN_DATE từ env** — thay đổi cutoff không cần sửa code; chỉ cần cập nhật `.env`:
   ```
   HR_LEAVE_MIN_DATE=2027-01-01
   ```
   Sau đó rerun pipeline → cleaning rule tự động apply cutoff mới

6. **Liên hệ Day 11** — nếu có guardrail LLM, thêm expectation kiểm tra chunk_text không chứa PII hoặc nội dung mâu thuẫn với canonical source

---

## Giải thích PASS / WARN / FAIL (freshness)

| Trạng thái | Điều kiện | Hành động |
|-----------|-----------|-----------|
| **PASS** | `age_hours ≤ FRESHNESS_SLA_HOURS` | Không cần làm gì |
| **WARN** | Manifest thiếu timestamp (`latest_exported_at` và `run_timestamp` đều rỗng) | Kiểm tra Rule 8 (missing_exported_at); xem manifest có đúng format không |
| **FAIL** | `age_hours > FRESHNESS_SLA_HOURS` | Trigger ingest mới hoặc giải thích có chủ đích (data snapshot dùng cho lab) |

**Ví dụ thực tế (run clean-final):**
```
FAIL {"latest_exported_at": "2026-04-10T08:00:00", "age_hours": 121.5, "sla_hours": 24.0}
```
CSV mẫu có `exported_at=2026-04-10`, chạy ngày 2026-04-15 → 121h > 24h SLA → FAIL hợp lý.  
Nhóm xác nhận: SLA 24h áp cho **production ingestion**; data mẫu lab là snapshot cố định — ghi nhận trong quality report.
