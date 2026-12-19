# Extraction accuracy report

Generated: 2026-12-19

Scores of the DA and DTI PDF parsers against the committed 30-PDF gold set
(`data/gold/`). Raw PDFs are not committed; the gold files store the labels and
the SHA-256 hash of each source PDF.

## Summary

| Metric | Definition | Value |
|---|---|---|
| Gold rows | Labels across 30 documents | 1353 |
| Row recall | Gold rows with a parsed row on the same page | 96.90% (1311 of 1353) |
| Price accuracy | Found rows with the right price | 100.00% (1311 of 1311) |
| Exact accuracy | Gold rows found with the right price | 96.90% (1311 of 1353) |

## By document

| Document | Source | Gold rows | Found | Price correct | Parsed rows | Note |
|---|---|---:|---:|---:|---:|---|
| `2026-11-18` | da | 29 | 29 | 29 | 308 |  |
| `2026-11-19` | da | 30 | 30 | 30 | 308 |  |
| `2026-11-20` | da | 29 | 29 | 29 | 308 |  |
| `2026-11-21` | da | 30 | 30 | 30 | 308 |  |
| `2026-11-22` | da | 30 | 30 | 30 | 308 |  |
| `2026-11-23` | da | 33 | 27 | 27 | 262 | 5-column tables on pages 1 and 3; parser skips those pages |
| `2026-11-24` | da | 33 | 27 | 27 | 262 | 5-column tables on pages 1 and 3; parser skips those pages |
| `2026-11-25` | da | 32 | 26 | 26 | 262 | 5-column tables on pages 1 and 3; parser skips those pages; file name says 2026-11-25; page 1 prints Wednesday, November 13, 2026 |
| `2026-11-26` | da | 34 | 28 | 28 | 262 | 5-column tables on pages 1 and 3; parser skips those pages |
| `2026-11-27` | da | 33 | 27 | 27 | 262 | 5-column tables on pages 1 and 3; parser skips those pages |
| `2026-11-28` | da | 33 | 27 | 27 | 262 | 5-column tables on pages 1 and 3; parser skips those pages |
| `2026-11-29` | da | 29 | 29 | 29 | 308 |  |
| `2026-11-30` | da | 30 | 24 | 24 | 262 | 5-column tables on pages 1 and 3; parser skips those pages |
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

## Mismatches (42)

### `2026-11-23`

- page 1: row not found: `Basmati` (gold price 196.00)
- page 1: row not found: `Japonica/Jasponica` (gold price missing)
- page 1: row not found: `Corn Grits (Yellow, Feed Grade) No. 12` (gold price 46.25)
- page 3: row not found: `Tilapia` (gold price 156.64)
- page 3: row not found: `Yellow-Fin Tuna (Tambakol), Imported` (gold price missing)
- page 3: row not found: `Short Ribs, Imported` (gold price missing)

### `2026-11-24`

- page 1: row not found: `Basmati` (gold price 196.00)
- page 1: row not found: `Japonica/Jasponica` (gold price missing)
- page 1: row not found: `Corn Grits (Yellow, Feed Grade) No. 12` (gold price 46.25)
- page 3: row not found: `Tilapia` (gold price 156.88)
- page 3: row not found: `Yellow-Fin Tuna (Tambakol), Imported` (gold price missing)
- page 3: row not found: `Short Ribs, Imported` (gold price missing)

### `2026-11-25`

- page 1: row not found: `Basmati` (gold price 174.00)
- page 1: row not found: `Regular Milled` (gold price missing)
- page 1: row not found: `Corn Grits (Yellow, Feed Grade) No. 12` (gold price 47.67)
- page 3: row not found: `Tilapia` (gold price 157.48)
- page 3: row not found: `Chuck (Kadera sa Unahan), Imported` (gold price missing)
- page 3: row not found: `Short Ribs, Imported` (gold price missing)

### `2026-11-26`

- page 1: row not found: `Basmati` (gold price 193.75)
- page 1: row not found: `Japonica/Jasponica` (gold price missing)
- page 1: row not found: `Corn Grits (Yellow, Feed Grade) No. 12` (gold price 46.60)
- page 3: row not found: `Tilapia` (gold price 158.15)
- page 3: row not found: `Yellow-Fin Tuna (Tambakol), Imported` (gold price missing)
- page 3: row not found: `Short Ribs, Imported` (gold price missing)

### `2026-11-27`

- page 1: row not found: `Basmati` (gold price 193.75)
- page 1: row not found: `Japonica/Jasponica` (gold price missing)
- page 1: row not found: `Corn Grits (Yellow, Feed Grade) No. 12` (gold price 46.60)
- page 3: row not found: `Tilapia` (gold price 157.93)
- page 3: row not found: `Yellow-Fin Tuna (Tambakol), Imported` (gold price missing)
- page 3: row not found: `Short Ribs, Imported` (gold price missing)

### `2026-11-28`

- page 1: row not found: `Basmati` (gold price 150.00)
- page 1: row not found: `Japonica/Jasponica` (gold price missing)
- page 1: row not found: `Corn Grits (Yellow, Feed Grade) No. 12` (gold price 47.50)
- page 3: row not found: `Tilapia` (gold price 155.08)
- page 3: row not found: `Yellow-Fin Tuna (Tambakol), Imported` (gold price missing)
- page 3: row not found: `Short Ribs, Imported` (gold price missing)

### `2026-11-30`

- page 1: row not found: `Basmati` (gold price 207.50)
- page 1: row not found: `Regular Milled` (gold price missing)
- page 1: row not found: `Corn Grits (Yellow, Feed Grade) No. 12` (gold price 46.67)
- page 3: row not found: `Tilapia` (gold price 155.91)
- page 3: row not found: `Chuck (Kadera sa Unahan), Imported` (gold price missing)
- page 3: row not found: `Short Ribs, Imported` (gold price missing)
