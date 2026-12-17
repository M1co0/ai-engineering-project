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

## Normalised rows (Day 5)

Code: `src/palengke/extract/normalize.py` (`NormalizedPriceRow`), alias table in
`src/palengke/extract/aliases.py`, unit rules in `src/palengke/extract/units.py`.
Run it with `python -m palengke.extract.normalize --limit 5`.

Every parsed row gains these columns. The printed name stays in `commodity`, so the
row still reads like the source.

| Column | Type | Example | Notes |
|---|---|---|---|
| `commodity_id` | str | `galunggong` | Stable id from the alias table |
| `canonical_name` | str | `Roundscad (Galunggong)` | One display name per id |
| `origin` | `local` / `imported` / `unspecified` | `local` | Taken from the name suffix |
| `brand` | str or null | `Magnolia` | Taken from the name suffix |
| `alias_matched` | bool | `true` | False when the table does not know the name |
| `unit` | `kg` / `pc` / `liter` / `unknown` | `kg` | Unit the price is quoted in |
| `unit_basis` | `specification` / `category` / `commodity` / `unknown` | `category` | What decided the unit |
| `unit_note` | str or null | `section is quoted per kilo` | Short reason, for audit |

`unit_label` (`UNIT`) is dropped, because it carries no information.

### What the alias table does

| Printed names | One id |
|---|---|
| `Roundscad (Galunggong), Local`, `Roundscad (Galunggong), Imported`, `Galunggong` | `galunggong` |
| `Breast (Pecho), Bounty Fresh`, `Breast (Pecho), Magnolia`, `Breast (Pecho), Unbranded` | `chicken_breast` |
| `Cabbage (Rare Ball), Local`, `Cabbage (Scorpio), Local`, `Cabbage (Wonder Ball), Local`, `Cabbage, Imported` | `repolyo` |
| `Forequarter, Local` in `BEEF` and in `BUFFALO` | `beef_forequarter` and `buffalo_forequarter` |

Rules:

- A trailing `, Local`, `, Imported`, `, Unbranded` or brand name becomes `origin` and
  `brand`, not part of the id. A comma inside brackets belongs to the name.
- The section breaks ties, because meat cut names repeat across sections.
- A name the table does not know keeps a stable id built from its section and name,
  for example `spices_tiger_chillies`, and is marked `alias_matched = false`.

### What the unit rules do

- Eggs are `pc`. Cooking oil is `liter`.
- Sections the DA quotes per kilo are `kg`: rice, corn, legumes, fish, meat, poultry,
  vegetables, root crops, spices, fruit, sugar and salt.
- A count unit in the specification (`3-4 Small Bundles`, `.../bunch hd`, `1 kg/head`)
  stays `unknown`. So do rows with no section. The source contradicts the per-kilo
  convention there, and a guess would be a made-up number.
- A size in grams per piece (`151-250 gm/pc` for bell pepper) does not change the
  unit. It describes the item, not the price.

### Result on the five cached PDFs

Each document has 308 rows, the same split on all five days:

| Unit | Rows |
|---|---|
| `kg` | 284 |
| `pc` | 10 |
| `liter` | 5 |
| `unknown` | 9 |

The 9 `unknown` rows are leafy and head vegetables: eggplant, native pechay and pole
sitao (sold by the bundle), plus broccoli, cabbage, cauliflower and iceberg lettuce
(sold by the head or bunch).

Alias coverage is 35% of rows. The other 65% are names the curated table does not
list yet, mostly offal cuts and rice grades. They still get a stable id from the
section and the name. Coverage is reported, not hidden, and grows with the gold set.

## PSA monthly series (Day 6)

Code: `src/palengke/ingest/psa_openstat.py`, store in
`src/palengke/warehouse/duckdb_store.py`. Run it with
`python -m palengke.ingest.psa_openstat --since 2015`.

The source is the PSA OpenSTAT PXWeb API (Retail Price Survey). We follow 8
commodities in 5 tables, for 3 geolocations: Philippines (`00`), NCR (`13`) and
Region IV-A, CALABARZON (`04`).

| Table | Commodity id | Printed name |
|---|---|---|
| `0042M4ARP01` | `rice_regular_milled` | Regular Milled Rice (RMR) |
| `0042M4ARP01` | `rice_well_milled` | Well Milled Rice (WMR) |
| `0042M4ARP01` | `corn_yellow` | Corngrain Yellow |
| `0042M4ARP02` | `carrots` | Carrots |
| `0042M4ARP04` | `garlic` | Garlic |
| `0042M4ARP05` | `ampalaya` | Ampalaya [Bitter gourd] |
| `0042M4ARP05` | `eggplant` | Eggplant long, purple |
| `0042M4ARP06` | `cabbage` | Cabbage |

Table `psa_monthly_prices` in DuckDB (`data/palengke.duckdb`, gitignored):

| Column | Type | Notes |
|---|---|---|
| `table_id` | VARCHAR | OpenSTAT table, e.g. `0042M4ARP01` |
| `category` | VARCHAR | `cereals`, `rootcrops`, `condiments`, ... |
| `commodity_id` | VARCHAR | Stable id, e.g. `rice_regular_milled` |
| `commodity` | VARCHAR | Name as printed by PSA |
| `geolocation_code` | VARCHAR | `00`, `13`, `04` |
| `geolocation` | VARCHAR | Printed region name, tree dots removed |
| `year`, `month` | INTEGER | From the Year and Period labels |
| `period` | DATE | First day of the month |
| `price_php` | DECIMAL(10,2) | Null when PSA prints `..` / `...` |
| `price_status` | VARCHAR | `observed` or `missing` |
| `source_url` | VARCHAR | Public PXWeb table page |
| `fetched_at` | TIMESTAMPTZ | Time of the write |

The primary key is `(table_id, commodity_id, geolocation_code, period)`, so a
re-run replaces rows and never duplicates them. The Annual period is skipped.
Every response (metadata and query) is cached under `data/raw/psa`; a second
run makes zero requests.

Note: the live server answers `json-stat2` with a single dummy `[1.0]` for
these tables (checked 2026-12-17). The client asks for `json-stat` instead.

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
