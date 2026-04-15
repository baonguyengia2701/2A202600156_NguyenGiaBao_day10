# Kiến trúc pipeline — Lab Day 10

**Nhóm:** AI-in-Action Lab Group  
**Cập nhật:** 2026-04-15  
**run_id tham chiếu:** clean-final

---

## 1. Sơ đồ luồng

```mermaid
flowchart TD
    subgraph ingest [Ingest Layer]
        RAW["data/raw/\npolicy_export_dirty.csv\n(10 rows)"]
        LOAD["load_raw_csv()\ntransform/cleaning_rules.py"]
        RAW -->|"raw_records=10"| LOAD
    end

    subgraph transform [Transform Layer - clean_rows()]
        R9["Rule 9: normalize_doc_id_lowercase\n(IT_Helpdesk_FAQ → it_helpdesk_faq)"]
        R1["Rule 1: allowlist check\n(unknown_doc_id → quarantine)"]
        R8["Rule 8: quarantine_empty_exported_at\n(missing exported_at → quarantine)"]
        R2["Rule 2: normalize effective_date\n(DD/MM/YYYY → YYYY-MM-DD)"]
        R3["Rule 3: stale_hr_policy\n(effective_date < HR_LEAVE_MIN_DATE → quarantine)"]
        R4["Rule 4: empty chunk_text → quarantine"]
        R5["Rule 5: dedupe chunk_text"]
        R7["Rule 7: quarantine_short_chunk\n(len < MIN_CHUNK_LENGTH=20)"]
        R6["Rule 6: fix stale refund\n(14 ngày → 7 ngày)"]
        R9 --> R1 --> R8 --> R2 --> R3 --> R4 --> R5 --> R7 --> R6
    end

    subgraph quality [Quality Gate - run_expectations()]
        E1["E1: min_one_row (halt)"]
        E2["E2: no_empty_doc_id (halt)"]
        E3["E3: refund_no_stale_14d_window (halt)"]
        E4["E4: chunk_min_length_8 (warn)"]
        E5["E5: effective_date_iso (halt)"]
        E6["E6: hr_leave_no_stale_10d (halt)"]
        E7["E7: no_duplicate_chunk_ids (halt)"]
        E8["E8: min_distinct_doc_ids (warn)"]
    end

    subgraph embed [Embed Layer - ChromaDB]
        UPSERT["col.upsert(ids=chunk_ids)\nidempotent by chunk_id"]
        PRUNE["prune: delete old ids\nnot in current cleaned"]
        CHROMA["chroma_db/day10_kb\n(PersistentClient)"]
        UPSERT --> PRUNE --> CHROMA
    end

    subgraph monitor [Monitor Layer]
        MANIFEST["artifacts/manifests/\nmanifest_<run_id>.json\n(run_id, counts, timestamps)"]
        FRESH["freshness_check.py\nPASS / WARN / FAIL\nvs SLA_HOURS"]
        LOG["artifacts/logs/\nrun_<run_id>.log"]
    end

    subgraph quarantine_store [Quarantine Store]
        QUAR["artifacts/quarantine/\nquarantine_<run_id>.csv\n(reason column)"]
    end

    LOAD -->|"rows"| transform
    transform -->|"cleaned rows\ncleaned_records=6"| quality
    transform -->|"rejected rows\nquarantine_records=4"| quarantine_store

    quality -->|"halt=False → proceed"| embed
    quality -->|"halt=True + --skip-validate\n(Sprint 3 demo only)"| embed
    quality -->|"halt=True (no flag)\nexit 2"| HALT["PIPELINE_HALT\nexit code 2"]

    embed --> monitor
    monitor -->|"latest_exported_at"| FRESH
    monitor --> LOG
    embed --> MANIFEST
```

**Điểm đo freshness (Distinction — 2 boundary):**
- **Boundary 1 (ingest):** `latest_exported_at` = max `exported_at` trong cleaned rows → đo độ tươi của data nguồn
- **Boundary 2 (publish):** `run_timestamp` = thời điểm pipeline chạy xong → đo độ trễ từ trigger đến publish

---

## 2. Ranh giới trách nhiệm

| Thành phần | Input | Output | Owner nhóm | File |
|------------|-------|--------|--------------|------|
| Ingest | `data/raw/*.csv` | `List[Dict[str,str]]` (rows) | Ingestion Owner | `transform/cleaning_rules.py::load_raw_csv` |
| Transform | raw rows | cleaned rows + quarantine rows | Cleaning & Quality Owner | `transform/cleaning_rules.py::clean_rows` |
| Quality | cleaned rows | `List[ExpectationResult]`, `halt: bool` | Cleaning & Quality Owner | `quality/expectations.py::run_expectations` |
| Embed | cleaned CSV + run_id | ChromaDB upsert + prune | Embed Owner | `etl_pipeline.py::cmd_embed_internal` |
| Monitor | manifest JSON | PASS/WARN/FAIL + detail dict | Monitoring / Docs Owner | `monitoring/freshness_check.py::check_manifest_freshness` |

---

## 3. Idempotency & rerun

**Strategy:** upsert theo `chunk_id` (SHA-256 hash của `doc_id|chunk_text|seq`)

- **Upsert:** `col.upsert(ids=ids, documents=docs, metadatas=metas)` — nếu `chunk_id` đã tồn tại → update; mới → insert
- **Prune:** trước upsert, lấy `prev_ids = col.get(include=[])["ids"]`; xóa `prev_ids - current_ids` → không còn vector lạc hậu
- **Rerun 2 lần (sprint2 → sprint2-rerun):** `embed_upsert count=6` cả 2 lần, không có `embed_prune_removed` → tập chunk không thay đổi → collection không phình

**Inject → Clean (sprint3):**
- inject-bad embed 6 chunks (có chunk "14 ngày làm việc" khác hash với bản fixed)
- clean-final embed 6 chunks → prune phát hiện 1 chunk lạc hậu → `embed_prune_removed=1`

---

## 4. Liên hệ Day 09

Pipeline này cung cấp corpus mới cho `day10_kb` ChromaDB collection — **tách biệt** với `day09_kb` (hoặc collection Day 09) để:
- Tránh làm bẩn vector store cũ khi inject test
- Đảm bảo retrieval Day 10 chỉ dùng dữ liệu đã qua ETL + expectation

Corpus `data/docs/` được tái dùng từ Day 09 (cùng policy files). Điểm khác biệt: Day 10 kiểm soát qua pipeline ETL thay vì ingest thẳng từ text file.

---

## 5. Rủi ro đã biết

- **Freshness FAIL trên data mẫu:** `exported_at=2026-04-10` → 5 ngày cũ → FAIL với SLA 24h. Xem runbook để giải thích
- **UnicodeEncodeError trên Windows:** `etl_pipeline.py` có ký tự UTF-8 trong log message → cần set `PYTHONIOENCODING=utf-8` trước khi chạy inject
- **Model download lần đầu:** `all-MiniLM-L6-v2` (~90MB) cần mạng; sau đó cached local
- **CSV mẫu nhỏ (10 dòng):** không đủ để test tất cả rule mới (Rule 7, Rule 8) trực tiếp — cần inject row thêm để demo đầy đủ
