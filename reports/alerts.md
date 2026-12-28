# Alerts report: SRP flags and price spikes

Generated: 2026-12-28

Two alert types run on the DA daily price facts in the warehouse. Both
point back to the source page of the DA PDF. The SRP reference is the
latest DTI SRP bulletin that is in force on the document's date.

## Summary

| Alert | Rule | Events | Hand-checked | Confirmed | Precision |
|---|---|---:|---:|---:|---:|
| SRP breach | DA price per kilo above the highest SRP per kilo of the same commodity | 0 | n/a | n/a | n/a |
| Price spike | Price at least 1.3x the median of the previous 14 days and a new 14-day high | 33 | 33 | 32 | 96.97% |

- Spike rule: a series is one printed line (commodity id, origin, brand,
  specification, unit). It needs at least 5 priced days
  in the previous 14 days before it can alert. Nearby
  flagged days form one event.
- Hand check: each spike event is checked against its source PDF page and
  the daily series. A verdict of `confirmed` means the price is printed on
  the page, on the same table row as the commodity, and is a plausible
  market price. `rejected` means the source prints the price but the value
  is a clear source error, or the parser read the wrong row. The verdicts
  are in `data/alerts/handcheck.csv`.
- SRP alerts are not hand-checked as events: no DA salt price is above the
  highest SRP per kilo. See the SRP watch table below.

## SRP watch

A DA row joins an SRP item when both share a `commodity_id`. Only the two
salt commodities join: the DA reports loose salt per kilo, while the DTI
SRP lists branded packs (for example 250g and 1kg). The SRP is converted
to PHP per kilo with the printed pack size before the comparison.

| Commodity | DA rows | DA days | DA price/kg | SRP per kg | Cheapest SRP item | Dearest SRP item | Days above cheapest | Days above dearest |
|---|---:|---:|---|---|---|---|---:|---:|
| Salt (Iodized) (`salt_iodized`) | 198 | 198 | P36.73 to P47.44 | P31.50 to P54.00 | Lasap Iodized Salt 1kg | Fidel Free Flowing (Green) - Visayas & Mindanao 250g | 198 of 198 | 0 of 198 |
| Salt (Rock) (`salt_rock`) | 198 | 198 | P20.00 to P24.46 | P25.00 to P47.00 | Lasap Rock Salt 1kg | Fidel Coarse (Red) - Visayas / Mindanao 250g | 0 of 198 | 0 of 198 |

### SRP breach flags (0)

No DA daily price is above the highest SRP per kilo of its commodity. Loose market salt and a branded SRP pack are not like-for-like goods, so a price above the cheapest branded pack is shown as a watch figure only and is not flagged as a breach.

## Price spike events (33)

| # | Start | End | Commodity | Specification | Unit | First price | 14-day median | Ratio | Days | Page | Verdict |
|---:|---|---|---|---|---|---:|---:|---:|---:|---:|---|
| 1 | `2026-06-23` | `2026-06-23` | Red Onion, Imported | Large | kg | P166.67 | P85.00 | x1.96 | 1 | 7 | confirmed |
| 2 | `2026-07-05` | `2026-07-08` | Tomato | 15-18 pcs/kg | kg | P104.05 | P72.86 | x1.43 | 4 | 6 | confirmed |
| 3 | `2026-08-11` | `2026-08-15` | Lettuce (Green Ice) | - | kg | P231.79 | P167.14 | x1.39 | 5 | 6 | confirmed |
| 4 | `2026-08-12` | `2026-08-15` | Ampalaya | 4-5 pcs/kg | kg | P130.43 | P99.59 | x1.31 | 4 | 5 | confirmed |
| 5 | `2026-08-12` | `2026-08-13` | Lettuce (Romaine) | - | kg | P247.65 | P183.65 | x1.35 | 2 | 6 | confirmed |
| 6 | `2026-08-14` | `2026-08-19` | Habichuelas/Baguio Beans, Local | - | kg | P170.12 | P125.74 | x1.35 | 6 | 6 | confirmed |
| 7 | `2026-08-15` | `2026-08-25` | Lettuce (Romaine) | - | kg | P294.85 | P204.90 | x1.44 | 11 | 6 | confirmed |
| 8 | `2026-08-17` | `2026-08-19` | Lettuce (Green Ice) | - | kg | P345.27 | P208.42 | x1.66 | 3 | 6 | confirmed |
| 9 | `2026-08-18` | `2026-08-19` | Ampalaya | 4-5 pcs/kg | kg | P162.89 | P112.32 | x1.45 | 2 | 5 | confirmed |
| 10 | `2026-08-23` | `2026-08-24` | Lettuce (Green Ice) | - | kg | P462.61 | P309.68 | x1.49 | 2 | 6 | confirmed |
| 11 | `2026-08-30` | `2026-08-30` | Cauliflower, Imported | - | kg | P350.00 | P233.33 | x1.50 | 1 | 6 | confirmed |
| 12 | `2026-09-02` | `2026-09-06` | Chayote | Medium (301-400 g) | kg | P102.99 | P69.22 | x1.49 | 5 | 6 | confirmed |
| 13 | `2026-09-02` | `2026-09-12` | Pechay Baguio | - | kg | P166.61 | P121.62 | x1.37 | 11 | 6 | confirmed |
| 14 | `2026-09-07` | `2026-09-09` | Celery | Medium (501-800 g) | kg | P319.78 | P242.99 | x1.32 | 3 | 6 | confirmed |
| 15 | `2026-09-08` | `2026-09-08` | Chayote | Medium (301-400 g) | kg | P118.34 | P81.16 | x1.46 | 1 | 6 | confirmed |
| 16 | `2026-09-10` | `2026-09-10` | Chicken Egg (White, Medium) | 56-60 grams/pc | pc | P200.00 | P8.09 | x24.72 | 1 | 5 | rejected |
| 17 | `2026-09-12` | `2026-09-13` | Celery | Medium (501-800 g) | kg | P368.75 | P282.72 | x1.30 | 2 | 6 | confirmed |
| 18 | `2026-10-13` | `2026-10-13` | Corn Grits (Yellow, Food Grade) | - | kg | P105.00 | P70.00 | x1.50 | 1 | 1 | confirmed |
| 19 | `2026-10-17` | `2026-10-17` | White Onion, Imported | Large | kg | P311.00 | P120.00 | x2.59 | 1 | 7 | confirmed |
| 20 | `2026-10-17` | `2026-10-18` | Chilli (Red), Local | Tingala | kg | P311.90 | P234.10 | x1.33 | 2 | 7 | confirmed |
| 21 | `2026-10-18` | `2026-10-20` | White Onion, Imported | Medium | kg | P244.00 | P130.00 | x1.88 | 3 | 7 | confirmed |
| 22 | `2026-10-21` | `2026-10-21` | Red Onion, Imported | Medium | kg | P120.00 | P90.00 | x1.33 | 1 | 7 | confirmed |
| 23 | `2026-11-07` | `2026-11-07` | Strawberry | Ripe | kg | P721.43 | P490.80 | x1.47 | 1 | 11 | confirmed |
| 24 | `2026-11-10` | `2026-11-10` | Honeycomb Tripe (Reticulum)/Tuwalya, Imported | Frozen; Honeycomb pattern | kg | P280.00 | P200.00 | x1.40 | 1 | 4 | confirmed |
| 25 | `2026-11-16` | `2026-11-16` | Corn Grits (Yellow, Feed Grade) No. 10 | Particle size from 1.69 mm to 2.00 mm, passed through US Sieve No. 10 but are retained in US Sieve No. 12 | kg | P90.00 | P47.00 | x1.91 | 1 | 1 | confirmed |
| 26 | `2026-11-16` | `2026-11-16` | Rind/Skin, Local | Fresh or Chilled | kg | P170.00 | P104.30 | x1.63 | 1 | 5 | confirmed |
| 27 | `2026-11-16` | `2026-11-16` | Sardines (Tamban), Local | Medium, Fresh or Chilled | kg | P290.56 | P212.82 | x1.37 | 1 | 2 | confirmed |
| 28 | `2026-11-20` | `2026-11-20` | Red Onion, Imported | Medium (13-15 pcs/kg) | kg | P130.00 | P100.00 | x1.30 | 1 | 10 | confirmed |
| 29 | `2026-11-28` | `2026-11-28` | Hiwas, Imported | Medium, Frozen | kg | P280.00 | P185.00 | x1.51 | 1 | 2 | confirmed |
| 30 | `2026-11-30` | `2026-11-30` | Trimmings, Local | Fresh or Chilled | kg | P245.00 | P150.00 | x1.63 | 1 | 5 | confirmed |
| 31 | `2026-12-08` | `2026-12-08` | Rind/Skin, Local | Fresh or Chilled | kg | P127.86 | P96.10 | x1.33 | 1 | 5 | confirmed |
| 32 | `2026-12-20` | `2026-12-20` | Yellow-Fin Tuna (Tambakol), Imported | Frozen | kg | P320.00 | P210.00 | x1.52 | 1 | 3 | confirmed |
| 33 | `2026-12-26` | `2026-12-26` | Kidney, Imported | Frozen | kg | P273.33 | P125.00 | x2.19 | 1 | 6 | confirmed |

### Hand-check notes

- Checked: 33 of 33 events (32 confirmed, 1 rejected).
- Precision: 32 of 33 = 96.97%.
- Rejected events:
  - `2026-09-10`: Chicken Egg (White, Medium), 56-60 grams/pc (pc): 200.00 vs median 8.09 (x24.72, 1 day). Reason: page 5 prints 200.00 but every other day prints 7.84 to 8.31 per piece; 24.7x the median, treated as a source data-entry error
- Confirmed events: the price is printed on the source page on the same table row as the commodity, and the level is a plausible market price. Reasons are in `data/alerts/handcheck.csv`.
