"""Tests for the DA and DTI price fact tables in DuckDB."""

from __future__ import annotations

import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from palengke.config import Settings, get_settings
from palengke.extract.aliases import Origin
from palengke.extract.models import (
    NormalizedPriceDocument,
    NormalizedPriceRow,
    NormalizedSrpDocument,
    NormalizedSrpRow,
    PriceStatus,
    SrpSection,
)
from palengke.extract.units import Unit, UnitBasis
from palengke.ingest.dti_srp import SRP_BULLETINS
from palengke.warehouse.duckdb_store import DuckDbPriceStore
from palengke.warehouse.facts import FactSummary, build_price_facts, render_summary


def make_settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path)


def da_row(commodity: str = "Mungbean", price: str | None = "145.04") -> NormalizedPriceRow:
    return NormalizedPriceRow(
        doc_date=date(2026, 12, 13),
        region="National Capital Region (NCR)",
        category="LEGUMES",
        commodity=commodity,
        specification="Dried, Green",
        commodity_id="mungbean",
        canonical_name="Mungbean",
        origin=Origin.UNSPECIFIED,
        alias_matched=True,
        price_php=Decimal(price) if price is not None else None,
        price_status=PriceStatus.OBSERVED if price is not None else PriceStatus.MISSING,
        unit=Unit.KILOGRAM,
        unit_basis=UnitBasis.CATEGORY,
        source_document_id="2026-12-13",
        source_page=2,
    )


def da_document(rows: tuple[NormalizedPriceRow, ...]) -> NormalizedPriceDocument:
    return NormalizedPriceDocument(
        source_document_id="2026-12-13",
        doc_date=date(2026, 12, 13),
        region="National Capital Region (NCR)",
        rows=rows,
    )


def srp_row(item: str = "Atami Regular Lid") -> NormalizedSrpRow:
    return NormalizedSrpRow(
        bulletin_id="dti-srp-2026-05-11",
        section=SrpSection.BASIC_NECESSITIES,
        category="CANNED SARDINES IN TOMATO SAUCE",
        item=item,
        unit="155g",
        srp_php=Decimal("22.50"),
        category_id="canned_sardines",
        canonical_category="Canned Sardines in Tomato Sauce",
        item_id="canned_sardines__atami_regular_lid__155g",
        product="Atami Regular Lid",
        market="ncr",
        alias_matched=True,
        brand_matched=False,
        source_url="https://example.test/bulletin.pdf",
        source_page=1,
    )


def srp_document(rows: tuple[NormalizedSrpRow, ...]) -> NormalizedSrpDocument:
    return NormalizedSrpDocument(
        bulletin_id="dti-srp-2026-05-11",
        effective_from=date(2026, 5, 11),
        rows=rows,
    )


def test_replace_da_document_is_idempotent_and_drops_stale_rows(tmp_path: Path) -> None:
    store = DuckDbPriceStore(tmp_path / "palengke.duckdb")

    first = da_document((da_row(), da_row("Peanut", "123.11")))
    assert store.replace_da_document(first) == 2
    assert store.replace_da_document(first) == 2
    assert store.count_da_facts() == 2
    assert store.count_da_documents() == 1

    shorter = da_document((da_row(),))
    assert store.replace_da_document(shorter) == 1
    assert store.count_da_facts() == 1
    assert store.count_da_documents() == 1


def test_da_facts_keep_provenance_and_missing_prices(tmp_path: Path) -> None:
    path = tmp_path / "palengke.duckdb"
    store = DuckDbPriceStore(path)
    store.replace_da_document(da_document((da_row("Basmati", None),)))

    import duckdb

    with duckdb.connect(str(path)) as con:
        row = con.execute(
            "SELECT source_document_id, source_page, commodity, price_php, price_status, "
            "unit, row_index FROM da_price_facts"
        ).fetchone()

    assert row == ("2026-12-13", 2, "Basmati", None, "missing", "kg", 1)


def test_replace_srp_bulletin_is_idempotent_and_drops_stale_rows(tmp_path: Path) -> None:
    store = DuckDbPriceStore(tmp_path / "palengke.duckdb")

    first = srp_document((srp_row(), srp_row("555 Sardines")))
    assert store.replace_srp_bulletin(first) == 2
    assert store.replace_srp_bulletin(first) == 2
    assert store.count_srp_facts() == 2
    assert store.count_srp_bulletins() == 1

    assert store.replace_srp_bulletin(srp_document((srp_row(),))) == 1
    assert store.count_srp_facts() == 1


def test_render_summary_lists_both_fact_tables() -> None:
    summary = FactSummary(
        da_documents=32,
        da_rows=9856,
        da_warnings=0,
        srp_bulletins=3,
        srp_rows=533,
        srp_warnings=0,
        warehouse="data/palengke.duckdb",
    )
    text = render_summary(summary)
    assert "da_price_facts: 9856 rows from 32 documents" in text
    assert "dti_srp_facts: 533 rows from 3 bulletins" in text


def test_build_price_facts_loads_cached_pdfs(tmp_path: Path) -> None:
    project = get_settings()
    da_pdfs = sorted(project.price_cache_dir.glob("*.pdf"))
    srp_paths = [project.dti_cache_dir / spec.filename for spec in SRP_BULLETINS]
    if not da_pdfs or not all(path.is_file() for path in srp_paths):
        pytest.skip("cached DA and DTI PDFs are not available")

    settings = make_settings(tmp_path)
    (tmp_path / "raw" / "da").mkdir(parents=True)
    (tmp_path / "raw" / "dti").mkdir(parents=True)
    shutil.copy(da_pdfs[-1], tmp_path / "raw" / "da" / da_pdfs[-1].name)
    for path in srp_paths:
        shutil.copy(path, tmp_path / "raw" / "dti" / path.name)

    summary = build_price_facts(settings)

    assert summary.da_documents == 1
    assert summary.da_rows == 308
    assert summary.srp_bulletins == 3
    assert summary.srp_rows == 533
    store = DuckDbPriceStore(settings.warehouse_path)
    assert store.count_da_facts() == 308
    assert store.count_da_documents() == 1
    assert store.count_srp_facts() == 533
    assert store.count_srp_bulletins() == 3
