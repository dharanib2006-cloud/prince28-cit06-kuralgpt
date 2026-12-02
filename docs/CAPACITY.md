# KuralGPT Capacity Report

<!-- generated:start -->

## Generated Measurements

| Metric | Measured / Estimated Value |
|---|---:|
| Current downloaded files | 4.24 MB |
| Current Kural records | 1,330 |
| Current PDF pages | 0 |
| Full corpus planning target | 3,000 PDF pages |
| Estimated text tokens (planning assumption) | 133,000 |
| Estimated chunks at 500 tokens each | 266 |
| Vector dimensions | 1,024 |
| Estimated raw vector storage (float32) | 1.04 MB |
| Example embedding budget | $0.20 (approximately ₹19.00) |

## What I Conclude

1. **Is embedding cost a problem?**

   The example embedding budget is approximately $0.20 (₹19.00). This is relatively small for the planning estimate. However, the actual embedding provider price and token count must be verified before deployment.

2. **Do vectors and text fit in free PostgreSQL?**

   The estimated raw vector storage is 1.04 MB, and the downloaded source files occupy 4.24 MB. These values should be compared with the actual database storage allowance. Additional space is required for database indexes, metadata, text records and row overhead.

3. **Which number is least certain?**

   The estimated token count and chunk count are planning assumptions. Actual extracted text tokens and chunk counts should be measured after processing the final corpus.

4. **What changes if the corpus grows 10 times?**

   Text, vector and index storage requirements will increase substantially. Database usage, embedding costs and available storage should be measured again before scaling.

<!-- generated:end -->

---

## Actual Database Capacity – Neon

**Database measurement date:** 27 November 2026

The database size was measured using:

```sql
SELECT pg_database_size(current_database());
```

### Actual Database Measurements

| Metric | Actual Value |
|---|---:|
| Database provider | Neon |
| Plan | Free |
| PostgreSQL storage allowance | 1 GB per project (previously verified) |
| Current database size | 15.39 MB |
| Database size in bytes | 15,392,768 bytes |
| Approximate remaining storage | 984.61 MB |
| Approximate storage used | 1.54% |
| Approximate storage remaining | 98.46% |

## Capacity Conclusion

The current PostgreSQL database occupies approximately **15.39 MB**, which is comfortably within the previously verified 1 GB Neon Free Plan storage allowance.

Approximately **984.61 MB (98.46%)** of the storage allowance remains available.

Actual storage consumption also depends on:

- Extracted document text and Kural records.
- Vector embeddings.
- Database indexes.
- Structured metadata.
- Database overhead.

These measurements represent database usage at the time of checking. Storage consumption may increase as more documents are processed and the project grows.

**Final observation:** The current database storage is sufficient for the project's present data. Actual capacity should be monitored as corpus extraction, metadata storage and future vector integration progress.

<!-- vectors:start -->
## Vector Capacity Estimate

- Chunk strategy: `structure`
- Current embedding model: `gemini-embedding-001`
- Current dimensions: **768**
- Current corpus documents: **1,351**
- Current parsed pages represented by chunks: **2,374**
- Current non-parent chunks: **4,728**
- Measured non-parent chunks per page: **1.99**
- Current unique embeddable texts / vectors: **3,642**
- Current chunk tokens: **846,948**
- Full-corpus planning target: **3,000 pages**
- Projected non-parent chunks: **5,975**
- Projected unique vectors: **4,602**
- Projected tokens: **1,070,280**

### Estimated vector and index memory

Raw vector storage uses 4 bytes per number (float32). Allow approximately the same amount again for the index.

| Dimensions | Current vectors | Current + index | Target vectors | Target + index |
|---:|---:|---:|---:|---:|
| 768 | 11.19 MB | 22.38 MB | 14.14 MB | 28.28 MB |
| 3,072 | 44.75 MB | 89.50 MB | 56.55 MB | 113.10 MB |
| 256 | 3.73 MB | 7.46 MB | 4.71 MB | 9.42 MB |

### Embedding everything once - estimated list price

- Price assumption: **$0.15 per million tokens** for `gemini-embedding-001` (trainer reference dated 22 November 2026).
- USD-to-INR conversion: **$1 = INR 95**, from project settings.
- Current corpus: 846,948 tokens = **$0.13 (INR 12.07)**.
- 3,000-page target: 1,070,280 tokens = **$0.16 (INR 15.25)**.

These are estimated one-time embedding costs, not actual billing amounts.

> Storage estimates use unique embeddable vectors and raw float32 values. The index allowance is an approximate additional amount equal to raw vector storage; actual index size depends on the index type and configuration. Database row, metadata and replication overhead are not included. The target projection uses the measured current corpus page-to-chunk ratio.

<!-- vectors:end -->
