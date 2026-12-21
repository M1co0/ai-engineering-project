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

from palengke.extract.models import NormalizedPriceDocument, NormalizedSrpDocument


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


_DA_SCHEMA = """
CREATE TABLE IF NOT EXISTS da_price_facts (
    source_document_id VARCHAR NOT NULL,
    row_index INTEGER NOT NULL,
    doc_date DATE NOT NULL,
    region VARCHAR NOT NULL,
    source_page INTEGER NOT NULL,
    category VARCHAR,
    commodity VARCHAR NOT NULL,
    specification VARCHAR,
    commodity_id VARCHAR NOT NULL,
    canonical_name VARCHAR NOT NULL,
    origin VARCHAR NOT NULL,
    brand VARCHAR,
    alias_matched BOOLEAN NOT NULL,
    price_php DECIMAL(10, 2),
    price_status VARCHAR NOT NULL,
    unit VARCHAR NOT NULL,
    unit_basis VARCHAR NOT NULL,
    unit_note VARCHAR,
    fetched_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (source_document_id, row_index)
)
"""

_DA_INSERT = """
INSERT INTO da_price_facts (
    source_document_id, row_index, doc_date, region, source_page, category,
    commodity, specification, commodity_id, canonical_name, origin, brand,
    alias_matched, price_php, price_status, unit, unit_basis, unit_note, fetched_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_SRP_SCHEMA = """
CREATE TABLE IF NOT EXISTS dti_srp_facts (
    bulletin_id VARCHAR NOT NULL,
    row_index INTEGER NOT NULL,
    effective_from DATE NOT NULL,
    effective_until DATE,
    section VARCHAR NOT NULL,
    category VARCHAR,
    category_id VARCHAR NOT NULL,
    canonical_category VARCHAR NOT NULL,
    commodity_id VARCHAR,
    item VARCHAR NOT NULL,
    item_id VARCHAR NOT NULL,
    product VARCHAR NOT NULL,
    market VARCHAR,
    unit VARCHAR NOT NULL,
    srp_php DECIMAL(10, 2) NOT NULL,
    alias_matched BOOLEAN NOT NULL,
    brand_matched BOOLEAN NOT NULL,
    source_url VARCHAR NOT NULL,
    source_page INTEGER NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (bulletin_id, row_index)
)
"""

_SRP_INSERT = """
INSERT INTO dti_srp_facts (
    bulletin_id, row_index, effective_from, effective_until, section, category,
    category_id, canonical_category, commodity_id, item, item_id, product, market,
    unit, srp_php, alias_matched, brand_matched, source_url, source_page, fetched_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_DQ_RUN_SCHEMA = """
CREATE TABLE IF NOT EXISTS dq_runs (
    run_id VARCHAR NOT NULL PRIMARY KEY,
    run_at TIMESTAMPTZ NOT NULL,
    dataset VARCHAR NOT NULL,
    documents INTEGER NOT NULL,
    rows INTEGER NOT NULL,
    priced_rows INTEGER NOT NULL,
    expected_rows INTEGER NOT NULL,
    completeness DOUBLE NOT NULL,
    duplicate_rows INTEGER NOT NULL,
    outlier_rows INTEGER NOT NULL,
    unit_conflict_commodities INTEGER NOT NULL,
    known_unit_commodities INTEGER NOT NULL,
    score DOUBLE NOT NULL
)
"""

_DQ_DOCUMENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS dq_document_scores (
    run_id VARCHAR NOT NULL,
    doc_id VARCHAR NOT NULL,
    doc_date DATE NOT NULL,
    rows INTEGER NOT NULL,
    priced_rows INTEGER NOT NULL,
    expected_rows INTEGER NOT NULL,
    completeness DOUBLE NOT NULL,
    duplicate_rows INTEGER NOT NULL,
    outlier_rows INTEGER NOT NULL,
    unit_conflict_commodities INTEGER NOT NULL,
    known_unit_commodities INTEGER NOT NULL,
    score DOUBLE NOT NULL,
    PRIMARY KEY (run_id, doc_id)
)
"""

_DQ_RUN_INSERT = """
INSERT INTO dq_runs (
    run_id, run_at, dataset, documents, rows, priced_rows, expected_rows, completeness,
    duplicate_rows, outlier_rows, unit_conflict_commodities, known_unit_commodities, score
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_DQ_DOCUMENT_INSERT = """
INSERT INTO dq_document_scores (
    run_id, doc_id, doc_date, rows, priced_rows, expected_rows, completeness,
    duplicate_rows, outlier_rows, unit_conflict_commodities, known_unit_commodities, score
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


class DqRunLike(Protocol):
    """The fields the store needs from one data-quality run."""

    @property
    def run_id(self) -> str: ...

    @property
    def run_at(self) -> datetime: ...

    @property
    def dataset(self) -> str: ...

    @property
    def documents(self) -> Sequence[DqDocumentLike]: ...

    @property
    def rows(self) -> int: ...

    @property
    def priced_rows(self) -> int: ...

    @property
    def expected_rows(self) -> int: ...

    @property
    def completeness(self) -> float: ...

    @property
    def duplicate_rows(self) -> int: ...

    @property
    def outlier_rows(self) -> int: ...

    @property
    def unit_conflict_commodities(self) -> int: ...

    @property
    def known_unit_commodities(self) -> int: ...

    @property
    def score(self) -> float: ...


class DqDocumentLike(Protocol):
    """The fields the store needs from one document's quality score."""

    @property
    def doc_id(self) -> str: ...

    @property
    def doc_date(self) -> date: ...

    @property
    def rows(self) -> int: ...

    @property
    def priced_rows(self) -> int: ...

    @property
    def expected_rows(self) -> int: ...

    @property
    def completeness(self) -> float: ...

    @property
    def duplicate_rows(self) -> int: ...

    @property
    def outlier_rows(self) -> int: ...

    @property
    def unit_conflict_commodities(self) -> int: ...

    @property
    def known_unit_commodities(self) -> int: ...

    @property
    def score(self) -> float: ...


class DuckDbPriceStore:
    """Thin DuckDB store for the price facts: PSA monthly, DA daily and DTI SRP."""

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

    # -- DA daily facts ----------------------------------------------------- #
    def replace_da_document(self, document: NormalizedPriceDocument) -> int:
        """Replace every stored row of one DA document. Return how many rows were written.

        A re-run deletes the old rows for the document first, so a parse fix
        cannot leave stale rows behind. ``row_index`` keeps the printed order.
        """
        fetched_at = datetime.now(UTC)
        values = [
            (
                document.source_document_id,
                index,
                row.doc_date,
                row.region,
                row.source_page,
                row.category,
                row.commodity,
                row.specification,
                row.commodity_id,
                row.canonical_name,
                row.origin.value,
                row.brand,
                row.alias_matched,
                row.price_php,
                row.price_status.value,
                row.unit.value,
                row.unit_basis.value,
                row.unit_note,
                fetched_at,
            )
            for index, row in enumerate(document.rows, start=1)
        ]
        with self._connect() as con:
            con.execute(_DA_SCHEMA)
            con.execute(
                "DELETE FROM da_price_facts WHERE source_document_id = ?",
                [document.source_document_id],
            )
            if values:
                con.executemany(_DA_INSERT, values)
        return len(values)

    def count_da_facts(self) -> int:
        """Count every stored DA daily price row."""
        with self._connect() as con:
            con.execute(_DA_SCHEMA)
            row = con.execute("SELECT COUNT(*) FROM da_price_facts").fetchone()
        return int(row[0]) if row else 0

    def count_da_documents(self) -> int:
        """Count the DA documents that have stored rows."""
        with self._connect() as con:
            con.execute(_DA_SCHEMA)
            row = con.execute(
                "SELECT COUNT(DISTINCT source_document_id) FROM da_price_facts"
            ).fetchone()
        return int(row[0]) if row else 0

    # -- DTI SRP facts ------------------------------------------------------ #
    def replace_srp_bulletin(self, document: NormalizedSrpDocument) -> int:
        """Replace every stored row of one DTI SRP bulletin. Return how many rows were written."""
        fetched_at = datetime.now(UTC)
        values = [
            (
                document.bulletin_id,
                index,
                document.effective_from,
                document.effective_until,
                row.section.value,
                row.category,
                row.category_id,
                row.canonical_category,
                row.commodity_id,
                row.item,
                row.item_id,
                row.product,
                row.market,
                row.unit,
                row.srp_php,
                row.alias_matched,
                row.brand_matched,
                row.source_url,
                row.source_page,
                fetched_at,
            )
            for index, row in enumerate(document.rows, start=1)
        ]
        with self._connect() as con:
            con.execute(_SRP_SCHEMA)
            con.execute(
                "DELETE FROM dti_srp_facts WHERE bulletin_id = ?",
                [document.bulletin_id],
            )
            if values:
                con.executemany(_SRP_INSERT, values)
        return len(values)

    def count_srp_facts(self) -> int:
        """Count every stored DTI SRP row."""
        with self._connect() as con:
            con.execute(_SRP_SCHEMA)
            row = con.execute("SELECT COUNT(*) FROM dti_srp_facts").fetchone()
        return int(row[0]) if row else 0

    def count_srp_bulletins(self) -> int:
        """Count the DTI bulletins that have stored rows."""
        with self._connect() as con:
            con.execute(_SRP_SCHEMA)
            row = con.execute("SELECT COUNT(DISTINCT bulletin_id) FROM dti_srp_facts").fetchone()
        return int(row[0]) if row else 0

    # -- Data-quality runs -------------------------------------------------- #
    def save_dq_run(self, run: DqRunLike) -> None:
        """Store one data-quality run and its per-document scores."""
        with self._connect() as con:
            con.execute(_DQ_RUN_SCHEMA)
            con.execute(_DQ_DOCUMENT_SCHEMA)
            con.execute(
                _DQ_RUN_INSERT,
                [
                    run.run_id,
                    run.run_at,
                    run.dataset,
                    len(run.documents),
                    run.rows,
                    run.priced_rows,
                    run.expected_rows,
                    run.completeness,
                    run.duplicate_rows,
                    run.outlier_rows,
                    run.unit_conflict_commodities,
                    run.known_unit_commodities,
                    run.score,
                ],
            )
            con.executemany(
                _DQ_DOCUMENT_INSERT,
                [
                    (
                        run.run_id,
                        doc.doc_id,
                        doc.doc_date,
                        doc.rows,
                        doc.priced_rows,
                        doc.expected_rows,
                        doc.completeness,
                        doc.duplicate_rows,
                        doc.outlier_rows,
                        doc.unit_conflict_commodities,
                        doc.known_unit_commodities,
                        doc.score,
                    )
                    for doc in run.documents
                ],
            )

    def count_dq_runs(self) -> int:
        """Count the stored data-quality runs."""
        with self._connect() as con:
            con.execute(_DQ_RUN_SCHEMA)
            row = con.execute("SELECT COUNT(*) FROM dq_runs").fetchone()
        return int(row[0]) if row else 0

    def latest_dq_run(self) -> dict[str, object] | None:
        """Return the newest stored run as a dict, or None when there is none."""
        with self._connect() as con:
            con.execute(_DQ_RUN_SCHEMA)
            row = con.execute(
                """
                SELECT run_id, CAST(run_at AS VARCHAR) AS run_at, dataset, documents, rows,
                       priced_rows, completeness, duplicate_rows, outlier_rows,
                       unit_conflict_commodities, score
                FROM dq_runs ORDER BY run_at DESC, run_id DESC LIMIT 1
                """
            ).fetchone()
            columns = [column[0] for column in con.description]
        if row is None:
            return None
        return dict(zip(columns, row, strict=True))
