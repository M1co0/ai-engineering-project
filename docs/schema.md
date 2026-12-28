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

## DTI SRP rows (Day 7)

Code: `src/palengke/ingest/dti_srp.py` (fetch), `src/palengke/extract/dti_srp.py`
(parse), `src/palengke/extract/srp_aliases.py` (alias table). Run it with
`python -m palengke.ingest.dti_srp`, then `python -m palengke.extract.dti_srp --sample 15`.

Three DTI e-Presyo SRP bulletins are in the catalog. Each is one A3 poster PDF on
the public DTI S3 bucket, cached under `data/raw/dti`.

| Bulletin id | Effective | Until | Rows |
|---|---|---|---|
| `dti-srp-2026-05-11` | 2026-05-11 | open | 167 |
| `dti-srp-2026-02-02` | 2026-02-02 | 2026-04-16 | 183 |
| `dti-srp-2026-02-02-extended` | 2026-02-02 | 2026-05-10 | 183 |

The file named `BNPC SRP BULLETIN 01 FEBRUARY 2025.002.pdf` is the extended
February bulletin: its text says effective 02 February until 10 May 2026, and its
rows equal the 02 February 2026 bulletin. The February bulletins print the start
date without a year, so the parser takes the year from the end date.

### How the poster is read

- The page holds one to three pdfplumber tables of 3 or 6 columns. Each group of
  three columns is one vertical column: `item | unit | SRP`.
- Columns are read top to bottom, left to right. A category header covers the rows
  below it, and carries over to the top of the next column when a column fills up
  (for example `CANDLES` at the bottom of column 2 covers the first rows of column 3).
- A `PRIME COMMODITIES` line inside a column switches the section and clears the
  category. A row with only a name is a category header.

### Parsed columns

| Column | Type | Example | Notes |
|---|---|---|---|
| `bulletin_id` | str | `dti-srp-2026-05-11` | Stable id from the catalog |
| `section` | `basic_necessities` / `prime_commodities` | `basic_necessities` | From the column header or a section line |
| `category` | str or null | `CANNED SARDINES IN TOMATO SAUCE` | Printed header above the item |
| `item` | str | `Atami Regular Lid` | As printed, newlines collapsed |
| `unit` | str | `155g`, `1L`, `#03`, `AA` | Pack size or count, as printed |
| `srp_php` | decimal | `22.50` | Suggested retail price |
| `source_url` | str | S3 PDF link | Public document |
| `source_page` | int | `1` | 1-based page number |

### Normalised columns and the alias table

| Column | Type | Example | Notes |
|---|---|---|---|
| `category_id` | str | `canned_sardines` | Stable id from 26 curated categories |
| `canonical_category` | str | `Canned Sardines in Tomato Sauce` | One display name per id |
| `commodity_id` | str or null | `salt_iodized` | DA alias id when the product is also a DA commodity |
| `item_id` | str | `canned_sardines__atami_regular_lid__155g` | `category_id__product__unit`; unit case does not matter |
| `product` | str | `Saba Philippines Sardines` | Item name without the market suffix |
| `market` | str or null | `ncr`, `luzon`, `visayas_mindanao`, `smkt`, `wmkt`, `nationwide` | Suffix after the last ` - `, when it is a market name |
| `alias_matched` | bool | `true` | True when the category is in the curated table |
| `brand_matched` | bool | `false` | True when the product is in the curated brand alias table |

Rules:

- Category aliases merge the printed variants: `INSTANT MAMI NOODLES CHICKEN &
  BEEF` and `... BEEF FLAVOR` share `instant_mami_noodles`; dashes and case do not
  matter.
- Only the salt categories link to the DA bridge: `iodized_rock_salt` to
  `salt_rock`, `iodized_salt` to `salt_iodized`. The other SRP products (canned
  goods, soap, batteries) have no DA market price row to join yet.
- The market suffix goes to `market` and is kept out of `item_id`, so the NCR and
  Luzon prices for one product share an item id. A dash that belongs to the product
  (`Lorins - Budget Pouch`) stays in the product name.
- The brand alias table merges `Saba Phil. Sardines` and `Saba Philippines
  Sardines` under one product. It covers 5 rows today (1%), and every other item
  still gets a stable id from its category, product and unit.

### Result on the three cached bulletins

- 533 rows in total: 183 for each February bulletin, 167 for May 2026.
- 26 categories in every bulletin, all matched by the alias table (100%).
- Between February and May, 158 item ids are common to both bulletins, and 164 of
  the 167 May rows match a February item id. The rest are new lines or renamed
  variants where the DTI dropped a store suffix.
- No parse warnings and no duplicate `(item_id, market)` pair in any bulletin.
- `tests/fixtures/dti_srp_bulletin_items.json` holds the expected rows for the
  three bulletins. `tests/test_dti_srp.py` compares the parser output against it
  when the PDFs are cached, and fails on any difference.

## Extraction gold set and accuracy (Day 8)

Code: `src/palengke/evaluate/extraction.py`. Gold labels are in
`data/gold/extraction_gold.csv`, the labelled PDF list in `data/gold/documents.csv`,
and the accuracy baseline for the gate in `data/gold/baseline.json`. Run it with
`python -m palengke.evaluate.extraction --report reports/extraction.md`.

The gold set has 30 PDFs: 27 DA daily price PDFs (2026-11-18 to 2026-12-19) and the 3
DTI SRP bulletins. Raw PDFs stay out of git, so `documents.csv` stores the SHA-256 hash
of each source PDF instead.

What is labelled:

- DTI bulletins: every row (533 labels), checked against the poster text.
- DA PDFs: about 24 to 34 labels per document. On each page, the first row, the last
  row and the first `n/a` row. Every label is checked against the text of that page.

### Gold columns (`extraction_gold.csv`)

| Column | Example | Notes |
|---|---|---|
| `doc_id` | `2026-11-23` or `dti-srp-2026-05-11` | File stem for DA, bulletin id for DTI |
| `source` | `da` or `dti` | Which parser to score |
| `page` | `1` | 1-based page number |
| `commodity` | `Mungbean` or `Atami Regular Lid` | As printed |
| `specification` | `Dried, Green` | DA only, empty for DTI |
| `unit` | `155g` | DTI only, empty for DA |
| `price` | `145.04` | Empty when the DA printed `n/a` |
| `price_status` | `observed` or `missing` | `missing` when `price` is empty |

### How accuracy is scored

A gold row matches a parsed row when the page, the commodity and the third field
(specification for DA, unit for DTI) are equal. Then the price is compared.

| Metric | Definition | Result |
|---|---|---|
| Row recall | Gold rows with a parsed row on the same page | 100.00% (1353 of 1353) |
| Price accuracy | Found rows with the right price | 100.00% (1353 of 1353) |
| Exact accuracy | Gold rows found with the right price | 100.00% (1353 of 1353) |

### The five-column layout

Seven DA PDFs (2026-11-23, 24, 25, 26, 27, 28 and 30) use a 5-column table on
pages 1 and 3. Cells 1, 2 and 3 hold the commodity name and a wrapped category
header (`IMPORTED COMMERCIAL` then `RICE`), cell 4 holds the specification and
cell 5 holds the price. The parser first skipped these pages, which lost 42 gold
rows. `rows_from_tables` now accepts 3-column and 5-column tables, joins the
wrapped header, and treats an all-caps header in cell 1 (`BEEF`) as a new
category. Each of the seven files now parses 308 rows, and the gold set has zero
mismatches.

The file `2026-11-25.pdf` is also unusual: page 1 prints `(Wednesday, November 13,
2026)`. The parser keeps the printed date (`doc_date = 2026-11-13`) and the file stem
as `source_document_id`. The gold set follows the printed page content.

The 5-column layout was fixed after Day 8. The committed baseline is now 100% on
all three metrics, with the same 0.01 tolerance. `baseline.json` records the new
numbers; the change is a measured improvement, not a lowered gate.

The full per-document table and the mismatch list are in
[reports/extraction.md](../reports/extraction.md). `tests/test_extraction_gold.py`
checks the gold files, the gate (accuracy must stay within 1 point of the committed
baseline) and that the committed report matches the current parse, when the PDFs are
cached.

## Price warehouse facts

Code: `src/palengke/warehouse/facts.py`, store methods in
`src/palengke/warehouse/duckdb_store.py`. Run it with
`python -m palengke.warehouse.facts`. It reads every cached DA PDF and the three
cached DTI SRP bulletins, normalises them, and writes two fact tables to
`data/palengke.duckdb`.

### `da_price_facts`

One row per normalised DA daily price row.

| Column | Type | Notes |
|---|---|---|
| `source_document_id` | VARCHAR | PDF file stem, `2026-12-13` |
| `row_index` | INTEGER | Printed order inside the document, from 1 |
| `doc_date` | DATE | Printed date |
| `region` | VARCHAR | Region named on page 1 |
| `source_page` | INTEGER | 1-based page number |
| `category` | VARCHAR | Section header, nullable |
| `commodity` | VARCHAR | Printed name |
| `specification` | VARCHAR | Printed specification, nullable |
| `commodity_id` | VARCHAR | Stable id from the alias table |
| `canonical_name` | VARCHAR | Display name |
| `origin` | VARCHAR | `local`, `imported` or `unspecified` |
| `brand` | VARCHAR | Brand suffix, nullable |
| `alias_matched` | BOOLEAN | True when the alias table knows the name |
| `price_php` | DECIMAL(10,2) | Null when the DA printed `n/a` |
| `price_status` | VARCHAR | `observed` or `missing` |
| `unit` | VARCHAR | `kg`, `pc`, `liter` or `unknown` |
| `unit_basis` | VARCHAR | What decided the unit |
| `unit_note` | VARCHAR | Short reason, nullable |
| `fetched_at` | TIMESTAMPTZ | Time of the write |

The primary key is `(source_document_id, row_index)`. `row_index` is needed
because one printed line (for example `Glutinous`) can appear in two categories
on the same page, so page and commodity alone are not unique.

### `dti_srp_facts`

One row per normalised DTI SRP bulletin row: `bulletin_id`, `row_index`,
`effective_from`, `effective_until`, `section`, `category`, `category_id`,
`canonical_category`, `commodity_id`, `item`, `item_id`, `product`, `market`,
`unit`, `srp_php`, `alias_matched`, `brand_matched`, `source_url`, `source_page`
and `fetched_at`. The primary key is `(bulletin_id, row_index)`.

### How a re-run behaves

Each document replaces its own rows: the store deletes the rows for the
document, then inserts the new ones in one connection. A re-run never duplicates
a row, and a parse fix cannot leave stale rows behind. The PSA monthly table
keeps its own key and is not touched.

## DA history backfill and the older layouts

Day 9 needs more than 30 days of history for the 30-day median and the later
forecast, so the fetcher pulled the newest 190 DA PDFs
(`python -m palengke.ingest.da_prices --limit 190`): 158 fetched, 32 cached,
0 failed, 159 requests. The cache now covers 2026-06-14 to 2026-12-28 after
the daily refreshes.

The older files showed a second layout family:

| Files | Pages | Table widths | Rows each |
|---|---|---|---|
| 2026-06-14 to 2026-11-01 | 8 | 3, 7 and 9 columns | 203 to 208 |
| 2026-11-02 to 2026-12-28 | 12 | 3 and 5 columns | 308 |

At first the parser skipped the 7- and 9-column tables, which lost about 80 rows
per old file. `rows_from_tables` now reads the SPECIFICATION column and the price
column from the header row and accepts 3-, 5-, 7- and 9-column tables. The
columns between COMMODITY and SPECIFICATION hold the wrapped category header.
All 198 cached PDFs parse with zero warnings, and the 30-PDF gold set stays at
100% on all three metrics.

Warehouse build after the backfill: 43,914 rows from 190 DA documents (34,178
with a price) and 533 rows from the 3 DTI SRP bulletins. After the daily
refreshes the warehouse holds 46,378 rows from 198 DA documents (36,110 with a
price). The printed-date anomaly in `2026-11-25` (`doc_date = 2026-11-13`) stays
as printed.

## Data quality (Day 9)

Code: `src/palengke/evaluate/quality.py`. Run it after the facts build:
`python -m palengke.evaluate.quality --report reports/quality.md`. The report is
committed as [reports/quality.md](../reports/quality.md).

Every run reads `da_price_facts` from DuckDB, checks the four items of ADR-003,
and stores the result in `dq_runs` (one row per run) and `dq_document_scores`
(one row per document per run). The run id is a UTC timestamp.

| Check | Weight | Rule |
|---|---:|---|
| Completeness | 40 | Rows found divided by the previous document's row count, capped at 1 |
| Duplicates | 20 | Rows that repeat the same category, commodity and specification in one document |
| Outliers | 20 | Price more than 3x the median of the same commodity, origin, brand, specification and unit over the prior 30 days |
| Unit conflicts | 20 | One commodity reported in two known units (`kg`, `pc`, `liter`) on the same day |

The score is `40*completeness + 20*(1-dup share) + 20*(1-outlier share) +
20*(1-conflict share)`, from 0 to 100. The run score uses the totals across all
documents; each document also gets its own score. A commodity printed in two
categories, like `Glutinous` under imported and local rice, is not a duplicate.
DTI SRP rows are a price cap list, not a daily series, so they are checked for
duplicate item/market rows only.

### Result on the 198 cached DA PDFs

| Metric | Value |
|---|---|
| Documents, rows | 198, 46,378 (36,110 with a price) |
| Completeness | 100.00% (46,378 of 46,274 expected; capped at 1) |
| Duplicate rows | 0 |
| Outlier rows | 1 (0.003% of priced rows) |
| Unit-conflict commodities | 0 of 20,107 |
| DQ score | 100.00 / 100 |
| DTI SRP duplicate rows | 0 of 533 |

The single outlier is `2026-09-10`: `Chicken Egg (White, Medium)`, `56-60
grams/pc`, printed as 200.00 against a 30-day median of 8.03. It stays in the
table as printed and is listed in the report; the check flags it, it does not
change the value. One outlier in 36,110 priced rows costs less than 0.001
points, so the score still rounds to 100.00. The two clean documents just under 100 are
`2026-07-08` (203 rows against 204) and `2026-10-19` (207 against 208).

## Alerts (Day 10)

Code: `src/palengke/evaluate/alerts.py`. Run it after the facts build:
`python -m palengke.evaluate.alerts --report reports/alerts.md`. The report is
committed as [reports/alerts.md](../reports/alerts.md); the hand-check verdicts are
in `data/alerts/handcheck.csv`.

### SRP check

A DA daily row joins a DTI SRP row when both share a `commodity_id`. Only the two
salt commodities join. The DA reports loose salt per kilo, while the DTI SRP lists
branded packs, so the SRP is converted to PHP per kilo with the printed pack size
(`250g` is 0.25 kg) and only the bulletins in force on the document's date are used.
A row is flagged as an SRP breach when its price per kilo is above the highest SRP
per kilo of its commodity. Rows above the cheapest SRP per kilo are counted as a
watch figure only, because loose salt and a branded pack are not like-for-like
goods.

| Commodity | DA rows | DA price/kg | SRP per kg | Days above cheapest | Days above dearest |
|---|---:|---|---|---:|---:|
| `salt_iodized` | 198 | P36.73 to P47.44 | P31.50 to P54.00 | 198 | 0 |
| `salt_rock` | 198 | P20.00 to P24.46 | P25.00 to P47.00 | 0 | 0 |

SRP breach flags: 0.

### Spike alerts

A series is one printed line: commodity id, origin, brand, specification and unit.
Local and imported garlic, for example, stay apart. A day is flagged when the price
is at least 1.3x the median of the previous 14 days of the series and above every
price of those 14 days (a new 14-day high). The series needs at least 5 priced days
in the window. Nearby flagged days form one event with a start, an end and a peak.

On the 198 cached DA PDFs the rule gives 33 events. Every event was checked against
its source PDF page and the daily series. A verdict of `confirmed` means the price
is printed on the page, on the same table row as the commodity, and is a plausible
market price. One event is rejected: on 2026-09-10 the egg row prints 200.00 per
piece against a series of 7.84 to 8.31, treated as a source data-entry error.
The newest event is confirmed: on 2026-12-26 page 6 prints 273.33 on the Kidney,
Imported Frozen row, against a 14-day median of 125.00 (x2.19).
Precision: 32 of 33 = 96.97%.

### Note on the Day 9 outlier key

Day 10 found that the Day 9 outlier check grouped rows by commodity id,
specification and unit, which mixed the local and imported series of the same
commodity (`bawang` at P380/kg and P151/kg share an id and an empty specification).
The check now keys on commodity id, origin, brand, specification and unit. The result
on the 198 documents is unchanged: the same single outlier (the egg row above) and
the same score of 100.00.

## Forecast and backtest (Day 11)

Code: `src/palengke/evaluate/forecast.py`. Run it after the PSA ingest:
`python -m palengke.evaluate.forecast --report reports/forecast.md`.

It scores the one-month-ahead forecast of the 8 PSA monthly series (national,
geolocation `00`, 2015-01 to 2021-01, 73 priced months each) per ADR-002. The PSA
tables print no value for 2021-02 to 2021-12, so those months are left out.

| Item | Value |
|---|---|
| Horizon | 1 month ahead |
| Backtest | Rolling origin: train on every row with target month at or before the origin, forecast the next month, roll forward |
| Origins | 49 (target months 2017-01 to 2021-01) |
| Forecasts | 392 (8 commodities x 49 origins) |
| Baseline | Seasonal naive with recent level: `price[t-12] * price[t-1] / price[t-13]` |
| Model | LightGBM on lags 1, 2, 3 and 12, year-over-year ratio, 3- and 6-month rolling means, month sine and cosine, one-hot commodity id; 300 trees, 7 leaves, learning rate 0.05, seed 42 |
| Metrics | WAPE (sum of absolute errors / sum of actuals) and MAPE, per commodity and pooled |

Result: baseline WAPE 7.13% (MAPE 6.52%), LightGBM WAPE 6.19% (MAPE 5.65%).
The model ships. Per commodity the model is better on 4 of 8 (`ampalaya`, `cabbage`,
`carrots`, `garlic`) and worse on 4 (`corn_yellow`, `eggplant`,
`rice_regular_milled`, `rice_well_milled`). The full table is in
[reports/forecast.md](../reports/forecast.md).

Committed files under `data/forecast/`:

- `series.csv`: the observed monthly series (585 rows including the header). It lets
the forecast gate run in CI without the warehouse or the network.
- `baseline.json`: the shipped WAPE (6.19%) and the tolerance (0.02) for the gate.

`python -m palengke.evaluate.forecast --check` applies the gate against the
warehouse: the shipped WAPE must not be more than 0.02 above the committed value.
`--write-series` and `--write-baseline` regenerate the two committed files.

## Pipeline runs (Day 12)

Code: `src/palengke/pipeline/graph.py`. Run it with
`python -m palengke.pipeline run` (add `--skip-fetch` to use the local cache).
One LangGraph `StateGraph` runs eight steps in order, each a wrapper around the
existing command of that step (the `explain` step runs the ten sample questions
from Day 13 and does not need the network):

| Step | Calls | What it reports |
|---|---|---|
| `ingest_da` | `palengke.ingest.da_prices --limit 7` | `exit_code` |
| `ingest_dti` | `palengke.ingest.dti_srp` | `exit_code` |
| `ingest_psa` | `palengke.ingest.psa_openstat --since 2015` | `exit_code` |
| `build_facts` | `build_price_facts` | DA documents and rows, SRP bulletins and rows |
| `check_quality` | `run_quality` + `save_run` | `dq_run_id`, documents, rows, `score` |
| `run_alerts` | `run_alerts` | `srp_flags`, `spike_events`, `checked`, `confirmed`, `precision` |
| `run_forecast` | `load_monthly_series` + `run_backtest` | `shipped`, `shipped_wape`, `baseline_wape`, `origins`, `forecasts` |
| `explain` | `rag.answer_samples` (committed corpus, no network) | `questions`, `answered`, `grounded` |

### Checkpoint and resume (ADR-004)

State is `run_id`, `steps` (one record per step) and `completed`. After each
step LangGraph saves the state with `SqliteSaver` to
`data/checkpoints/pipeline.sqlite` (gitignored), under thread id = run id.

- A step that raises stops the run with exit code 1 and prints the step name.
- `python -m palengke.pipeline run --run-id <id>` resumes at that step. Finished
  steps stay in the checkpoint and are not called again.
- A finished run id does nothing; the command prints that the run is complete.
- A new run id runs every step again. The steps are idempotent (cached fetch,
  row replace, new quality run), so a rerun does not duplicate price rows.
- `python -m palengke.pipeline status --run-id <id>` shows the saved state, with
  `pending` for steps that did not run yet.

`tests/test_pipeline.py` covers the resume and rerun behaviour with fake steps
and a temporary SQLite file, so it runs in CI without network or warehouse.

## Explanations (Day 13)

Code: `src/palengke/explain/rag.py`. Build the corpus with
`python -m palengke.explain.rag build`, ask one question with
`python -m palengke.explain.rag ask "<question>"`, and write the report with
`python -m palengke.explain.rag report --report reports/explain.md`. The report
is committed as [reports/explain.md](../reports/explain.md). See
[docs/adr/005-rag-explanations.md](adr/005-rag-explanations.md) for why the
retrieval is lexical.

### Corpus

The corpus is `data/rag/corpus.jsonl` (committed, JSON Lines, one chunk per
line). Raw sources are cached under `data/raw/rag` and `data/raw/dti`. The
corpus has 8 documents and 109 chunks:

| Source | Type | Chunks |
|---|---|---:|
| Republic Act No. 7581 (Price Act), LawPhil text | `statute` | 24 |
| Four DA news advisories (2020-11-27, 2026-05-17, 2026-05-19, 2026-12-16) | `da_advisory` | 4 |
| Three DTI SRP bulletins | `dti_srp_bulletin` | 81 |

A DTI bulletin gives one validity chunk (effective dates, row and category
counts) and one chunk per SRP category, built from the parsed SRP rows, not from
the PDF text. Each chunk has these fields:

| Field | Example | Notes |
|---|---|---|
| `chunk_id` | `ra7581-s16` | Stable id |
| `label` | `RA 7581, Sec. 16` | Unique citation label used in answer markers |
| `source_id` | `ra7581`, `da-advisory-2026-05-19`, `dti-srp-2026-05-11` | Source document |
| `source_kind` | `statute`, `da_advisory`, `dti_srp_bulletin` | Document family |
| `title` | `Republic Act No. 7581 (Price Act)` | Display title |
| `locator` | `Sec. 16`, `Article`, `p.1, Canned Sardines in Tomato Sauce` | Place inside the source |
| `url` | `https://lawphil.net/...` | Public source link |
| `text` | the passage | One section, one advisory article, or one SRP category |

### Retrieval and answers

- Retrieval is Okapi BM25 (`Bm25Index`, k1 1.5, b 0.75) over lowercase words and
  numbers, a stopword list and a light suffix stemmer. The top 5 chunks go to
  answer selection.
- Sentence selection scores each sentence of those chunks by the summed IDF of
  the question terms it contains. A `What is ...?` question gives a 1.5x bonus
  to a sentence with a definition cue (`which is`, `means`, `is defined as`,
  `refers to`) and then quotes only that sentence.
- An answer is 1 or 2 sentences, each a verbatim sentence from a chunk and
  followed by `[label]`. The second sentence must come from another chunk and
  score at least 60% of the first.
- A question with no matching chunk is refused with `The corpus has no passage
  that answers this question.`
- `check_grounding` verifies that every marker resolves to a corpus chunk, the
  chunk id matches the label, the sentence is inside that chunk, and the chunk has
  a URL.

### Result on the 10 sample questions

Questions are in `data/rag/questions.json`. Each has an `expected_chunk`.

| Metric | Value |
|---|---:|
| Sample questions | 10 |
| Answered with a citation | 10 |
| Cite the expected source chunk | 10 |
| Grounded answer sentences | 100.00% (15 of 15) |

The 10 questions cover 5 RA 7581 sections (Sec. 3, 5, 6, 7, 16), 3 DA
advisories, and 2 DTI SRP chunks (one item price, one validity line). See the
full answers and citations in [reports/explain.md](../reports/explain.md).

Known limits: BM25 matches words, not meaning; a paraphrased question with no
shared word will not find the passage. Answers are quoted from the source, so a
statute answer can be long. This is general information from public documents,
not legal advice.

## Weekly digest and metrics (Day 14)

Code: `src/palengke/digest/weekly.py` and `src/palengke/metrics.py`.

- `python -m palengke.digest.weekly --write-digest data/digest/digest.json
  --report reports/digest.md` builds the digest from the warehouse and writes
  the committed JSON and [reports/digest.md](../reports/digest.md).
- `python -m palengke.digest.weekly --check` applies the groundedness gate to
  `data/digest/digest.json`. It needs no warehouse and no network.
- `python -m palengke.metrics` prints the Prometheus metrics; the API serves the
  same text at `GET /metrics`.
- `cd dashboard && npm install && npm run dev` starts the Next.js dashboard on
  `http://127.0.0.1:3000`; `npm run build` makes a static build.

### Digest file

A week is the last 7 DA price editions in `da_price_facts`, compared with the
7 editions before it (2026-12-14 to 2026-12-20 against 2026-12-07 to
2026-12-13 in the committed file). `data/digest/digest.json` holds:

| Field | Notes |
|---|---|
| `week_start`, `week_end`, `week_days` | The 7 edition dates of the digest week |
| `previous_days` | The 7 edition dates before that |
| `generated_at` | UTC time the digest was built |
| `documents_in_week` | 7 |
| `claims` | 7 claims: 3 price up, 3 price down, 1 spike alert |
| `sms` | The 160-character SMS form |

Each claim has `claim_id` (`c01`...), `kind` (`price_up`, `price_down`,
`spike`), `commodity_id`, `text_en`, `text_tl`, `value` and `evidence`.
`evidence` is the list of source rows: `doc_id`, `doc_date`, `source_page`,
`commodity`, `specification`, `unit`, `price_php`.

- A price claim compares the mean of the daily average prices of each week
  (per commodity id and unit, at least 3 priced days in both weeks).
- A spike claim uses the Day 10 spike rule and covers events that start in the
  week (Yellow-Fin Tuna (Tambakol), Imported on 2026-12-20 in the committed
  file).
- English and Tagalog come from fixed templates. The Tagalog text is not yet
  reviewed by a bilingual speaker.

### Groundedness gate (ADR-003, ADR-006)

The gate fails when a claim has no source row, a row lacks a document id, a
page of 1 or more or a price above 0, a price claim does not match both weekly
averages recomputed from its rows, or a spike claim has no row that repeats the
flagged price. The committed digest has 7 of 7 claims with a source row and
0 gate failures. The CI `quality` job runs
`uv run python -m palengke.digest.weekly --check`.

### Prometheus metrics

`GET /metrics` returns the Prometheus text format (gauges only):

| Metric | Meaning | Source |
|---|---|---|
| `palengke_digest_freshness_hours` | Hours from the latest DA edition date to the digest update time | `data/digest/digest.json` |
| `palengke_digest_claims_total` | Claims in the digest | same |
| `palengke_digest_claims_with_source` | Claims with at least one source row | same |
| `palengke_digest_grounded` | 1 when the gate passes, else 0 | same |
| `palengke_data_quality_score` | Latest DQ score (0-100) | DuckDB `dq_runs` |
| `palengke_forecast_shipped_wape` | Shipped forecast WAPE (fraction) | `data/forecast/baseline.json` |

Missing files leave their metric out, so the endpoint works on a fresh checkout.

### Dashboard

`dashboard/` is a Next.js 15 app. It reads the committed digest JSON at build
time and shows the stat cards, the English digest, the Tagalog draft, the SMS
form and the claim-to-source table, with the disclaimer and the DA attribution.

## Current parse result

Sample of five cached PDFs, 2026-12-09 to 2026-12-13, each 12 pages:

| Date | Rows | With a price |
|---|---|---|
| 2026-12-09 | 308 | 249 |
| 2026-12-10 | 308 | 238 |
| 2026-12-11 | 308 | 245 |
| 2026-12-12 | 308 | 237 |
| 2026-12-13 | 308 | 237 |

The row count is stable across days, which is a good sign that the table
extraction holds. Parse warnings are zero.
