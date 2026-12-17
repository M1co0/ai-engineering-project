"""Store monthly PSA retail prices in DuckDB.

One table, ``psa_monthly_prices``. The primary key is
``(table_id, commodity_id, geolocation_code, period)``, so a re-run replaces
the same row instead of adding a duplicate. The source table page stays on
every row for attribution.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Protocol

import duckdb


class PsaRowLike(Protocol):
    """The fields the store needs from one monthly PSA row."""

    @property
    def table_id(self) -> str: ...

    @property
    def category(self) -> str: ...

    @property
    def commodity_id(self) -> str: ...

    @property
    def commodity(self) -> str: ...

    @property
    def geolocation_code(self) -> str: ...

    @property
    def geolocation(self) -> str: ...

    @property
    def year(self) -> int: ...

    @property
    def month(self) -> int: ...

    @property
    def period(self) -> date: ...

    @property
    def price_php(self) -> Decimal | None: ...

    @property
    def price_status(self) -> str: ...

    @property
    def source_url(self) -> str: ...


_SCHEMA = """
CREATE TABLE IF NOT EXISTS psa_monthly_prices (
    table_id VARCHAR NOT NULL,
    category VARCHAR NOT NULL,
    commodity_id VARCHAR NOT NULL,
    commodity VARCHAR NOT NULL,
    geolocation_code VARCHAR NOT NULL,
    geolocation VARCHAR NOT NULL,
    year INTEGER NOT NULL,
    month INTEGER NOT NULL,
    period DATE NOT NULL,
    price_php DECIMAL(10, 2),
    price_status VARCHAR NOT NULL,
    source_url VARCHAR NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (table_id, commodity_id, geolocation_code, period)
)
"""

_UPSERT = """
INSERT OR REPLACE INTO psa_monthly_prices (
    table_id, category, commodity_id, commodity, geolocation_code, geolocation,
    year, month, period, price_php, price_status, source_url, fetched_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


class DuckDbPriceStore:
    """Thin DuckDB store for the PSA monthly price facts."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path) if not isinstance(path, Path) else path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _connect(self) -> duckdb.DuckDBPyConnection:
        return duckdb.connect(str(self.path))

    def ensure_schema(self) -> None:
        """Create the price table when it is not there yet."""
        with self._connect() as con:
            con.execute(_SCHEMA)

    def upsert_psa_rows(self, rows: Sequence[PsaRowLike]) -> int:
        """Insert or replace the given rows. Return how many rows were written."""
        if not rows:
            return 0
        fetched_at = datetime.now(UTC)
        values = [
            (
                row.table_id,
                row.category,
                row.commodity_id,
                row.commodity,
                row.geolocation_code,
                row.geolocation,
                row.year,
                row.month,
                row.period,
                row.price_php,
                row.price_status,
                row.source_url,
                fetched_at,
            )
            for row in rows
        ]
        with self._connect() as con:
            con.execute(_SCHEMA)
            con.executemany(_UPSERT, values)
        return len(values)

    def count_psa_rows(self) -> int:
        """Count every stored PSA monthly row."""
        with self._connect() as con:
            con.execute(_SCHEMA)
            row = con.execute("SELECT COUNT(*) FROM psa_monthly_prices").fetchone()
        return int(row[0]) if row else 0

    def monthly_series(
        self, commodity_id: str, geolocation_code: str = "00"
    ) -> list[tuple[date, Decimal | None]]:
        """Return one commodity's monthly series, oldest first."""
        with self._connect() as con:
            con.execute(_SCHEMA)
            rows = con.execute(
                """
                SELECT period, price_php FROM psa_monthly_prices
                WHERE commodity_id = ? AND geolocation_code = ?
                ORDER BY period
                """,
                [commodity_id, geolocation_code],
            ).fetchall()
        return [(row[0], row[1]) for row in rows]
