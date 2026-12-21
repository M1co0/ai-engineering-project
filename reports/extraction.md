# Extraction accuracy report

Generated: 2026-12-21

Scores of the DA and DTI PDF parsers against the committed 30-PDF gold set
(`data/gold/`). Raw PDFs are not committed; the gold files store the labels and
the SHA-256 hash of each source PDF.

## Summary

| Metric | Definition | Value |
|---|---|---|
| Gold rows | Labels across 30 documents | 1353 |
| Row recall | Gold rows with a parsed row on the same page | 100.00% (1353 of 1353) |
| Price accuracy | Found rows with the right price | 100.00% (1353 of 1353) |
| Exact accuracy | Gold rows found with the right price | 100.00% (1353 of 1353) |

## By document

| Document | Source | Gold rows | Found | Price correct | Parsed rows | Note |
|---|---|---:|---:|---:|---:|---|
| `2026-11-18` | da | 29 | 29 | 29 | 308 |  |
| `2026-11-19` | da | 30 | 30 | 30 | 308 |  |
| `2026-11-20` | da | 29 | 29 | 29 | 308 |  |
| `2026-11-21` | da | 30 | 30 | 30 | 308 |  |
| `2026-11-22` | da | 30 | 30 | 30 | 308 |  |
| `2026-11-23` | da | 33 | 33 | 33 | 308 | 5-column tables on pages 1 and 3 |
| `2026-11-24` | da | 33 | 33 | 33 | 308 | 5-column tables on pages 1 and 3 |
| `2026-11-25` | da | 32 | 32 | 32 | 308 | 5-column tables on pages 1 and 3; file name says 2026-11-25; page 1 prints Wednesday, November 13, 2026 |
| `2026-11-26` | da | 34 | 34 | 34 | 308 | 5-column tables on pages 1 and 3 |
| `2026-11-27` | da | 33 | 33 | 33 | 308 | 5-column tables on pages 1 and 3 |
| `2026-11-28` | da | 33 | 33 | 33 | 308 | 5-column tables on pages 1 and 3 |
| `2026-11-29` | da | 29 | 29 | 29 | 308 |  |
| `2026-11-30` | da | 30 | 30 | 30 | 308 | 5-column tables on pages 1 and 3 |
| `2026-12-01` | da | 30 | 30 | 30 | 308 |  |
| `2026-12-03` | da | 29 | 29 | 29 | 308 |  |
| `2026-12-05` | da | 30 | 30 | 30 | 308 |  |
| `2026-12-07` | da | 28 | 28 | 28 | 308 |  |
| `2026-12-09` | da | 30 | 30 | 30 | 308 |  |
| `2026-12-10` | da | 30 | 30 | 30 | 308 |  |
| `2026-12-11` | da | 29 | 29 | 29 | 308 |  |
| `2026-12-12` | da | 30 | 30 | 30 | 308 |  |
| `2026-12-13` | da | 30 | 30 | 30 | 308 |  |
| `2026-12-14` | da | 29 | 29 | 29 | 308 |  |
| `2026-12-15` | da | 30 | 30 | 30 | 308 |  |
| `2026-12-17` | da | 30 | 30 | 30 | 308 |  |
| `2026-12-18` | da | 30 | 30 | 30 | 308 |  |
| `2026-12-19` | da | 30 | 30 | 30 | 308 |  |
| `dti-srp-2026-05-11` | dti | 167 | 167 | 167 | 167 | all rows labelled; February 2025 file name holds the 2026 extended bulletin |
| `dti-srp-2026-02-02-extended` | dti | 183 | 183 | 183 | 183 | all rows labelled; February 2025 file name holds the 2026 extended bulletin |
| `dti-srp-2026-02-02` | dti | 183 | 183 | 183 | 183 | all rows labelled; February 2025 file name holds the 2026 extended bulletin |

## Mismatches (0)

No mismatch between the parsers and the gold set.
