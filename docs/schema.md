# Price row schema

Day 4 output. One row per commodity line, per page, per DA document.

Code: `src/palengke/extract/models.py` (`PriceRow`), parser:
`src/palengke/extract/da_price_tables.py`.

| Column | Type | Example | Notes |
|---|---|---|---|
| `doc_date` | date | `2026-12-13` | Date printed inside the PDF, not the upload folder |
| `region` | str | `National Capital Region (NCR)` | Taken from page 1 |
| `category` | str or null | `FISHERIES AND SEAFOOD` | All-caps section header above the row |
| `commodity` | str | `Roundscad (Galunggong), Local` | As printed |
| `specification` | str or null | `Male, Medium (12-14 pcs/kg), Fresh...` | As printed, newlines collapsed |
| `price_php` | decimal or null | `242.00` | PHP, 2 decimals. `null` when not reported |
| `price_status` | `observed` / `missing` | `missing` | `missing` covers the DA `n/a` marker |
| `unit_label` | str or null | `UNIT` | From the header `(P/UNIT)`. The PDF gives no per-kilo text |
| `source_document_id` | str | `2026-12-13` | PDF file stem, joins to the manifest key |
| `source_page` | int | `2` | 1-based page number in the PDF |

## Why these columns

- **`price_php` nullable plus `price_status`.** The DA prints `n/a` when a
  commodity did not trade. A null price with a status keeps the row, so coverage
  per day stays visible instead of looking like a parser loss.
- **`category` on every row.** It makes group filters cheap and survives the PDF
  layout, where the category is a bare row.
- **`unit_label` is not a real unit.** The header only says `(P/UNIT)`. Unit
  normalisation (per kilo, per piece, per bundle) belongs to Day 5 with the
  commodity alias table.
- **Provenance in the row.** `source_document_id` and `source_page` are required,
  so any price can be traced back to one page of one public document.

## Current parse result

Five cached PDFs, 2026-12-09 to 2026-12-13, each 12 pages:

| Date | Rows | With a price |
|---|---|---|
| 2026-12-09 | 308 | 249 |
| 2026-12-10 | 308 | 238 |
| 2026-12-11 | 308 | 245 |
| 2026-12-12 | 308 | 237 |
| 2026-12-13 | 308 | 237 |

The row count is stable across days, which is a good sign that the table
extraction holds. Parse warnings are zero.
