"""Row schemas for DA Daily Price Index documents and DTI SRP bulletins."""

from datetime import date
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from palengke.extract.aliases import Origin
from palengke.extract.units import Unit, UnitBasis


class PriceStatus(StrEnum):
    """What the source document said about this commodity on this date."""

    OBSERVED = "observed"
    MISSING = "missing"


class PriceRow(BaseModel):
    """One commodity line from one page of one DA price PDF.

    The row keeps its provenance, so every number can be traced back to a page.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    doc_date: date = Field(description="Publication date printed inside the PDF.")
    region: str = Field(description="Region named on page 1, like 'National Capital Region'.")
    category: str | None = Field(default=None, description="Section header, like 'LEGUMES'.")
    commodity: str = Field(description="Commodity name, as printed.")
    specification: str | None = Field(default=None, description="Specification, as printed.")
    price_php: Decimal | None = Field(default=None, description="Price in pesos, or None.")
    price_status: PriceStatus = Field(description="'observed' if priced, else 'missing'.")
    unit_label: str | None = Field(default=None, description="Unit from the table header.")
    source_document_id: str = Field(description="Stable document id, here the file stem.")
    source_page: int = Field(ge=1, description="1-based page number in the PDF.")


class ParsedPriceDocument(BaseModel):
    """Result of parsing one DA Daily Price Index PDF."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_document_id: str
    doc_date: date
    region: str
    page_count: int = Field(ge=1)
    rows: tuple[PriceRow, ...]
    warnings: tuple[str, ...] = ()

    @property
    def observed_count(self) -> int:
        """Number of rows that carry a price."""
        return sum(1 for row in self.rows if row.price_status is PriceStatus.OBSERVED)


class NormalizedPriceRow(BaseModel):
    """One price row with a commodity id and a real unit.

    The printed name stays in ``commodity`` so the source is still readable, and
    ``commodity_id`` gives the stable key that time series and joins use.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    doc_date: date = Field(description="Publication date printed inside the PDF.")
    region: str
    category: str | None = Field(default=None, description="Section header, as printed.")
    commodity: str = Field(description="Commodity name, as printed.")
    specification: str | None = Field(default=None, description="Specification, as printed.")
    commodity_id: str = Field(description="Stable id from the alias table, like 'galunggong'.")
    canonical_name: str = Field(description="One display name per commodity id.")
    origin: Origin = Field(description="Local, imported, or not stated.")
    brand: str | None = Field(default=None, description="Brand from the name, if any.")
    alias_matched: bool = Field(description="True when the alias table knows this name.")
    price_php: Decimal | None = Field(default=None, description="Price in pesos, or None.")
    price_status: PriceStatus
    unit: Unit = Field(description="Unit the price is quoted in: kg, pc, liter or unknown.")
    unit_basis: UnitBasis = Field(description="What decided the unit.")
    unit_note: str | None = Field(default=None, description="Short reason for the unit.")
    source_document_id: str = Field(description="Stable document id, here the file stem.")
    source_page: int = Field(ge=1, description="1-based page number in the PDF.")


class NormalizedPriceDocument(BaseModel):
    """Result of normalising one parsed document."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_document_id: str
    doc_date: date
    region: str
    rows: tuple[NormalizedPriceRow, ...]
    warnings: tuple[str, ...] = ()

    @property
    def observed_count(self) -> int:
        """Number of rows that carry a price."""
        return sum(1 for row in self.rows if row.price_status is PriceStatus.OBSERVED)

    @property
    def unit_counts(self) -> dict[str, int]:
        """How many rows fall in each unit, including unknown."""
        counts: dict[str, int] = {unit.value: 0 for unit in Unit}
        for row in self.rows:
            counts[row.unit.value] += 1
        return counts

    @property
    def alias_coverage(self) -> float:
        """Share of rows whose name the alias table knows, from 0 to 1."""
        if not self.rows:
            return 0.0
        return sum(1 for row in self.rows if row.alias_matched) / len(self.rows)


class SrpSection(StrEnum):
    """Which part of a DTI SRP bulletin an item belongs to."""

    BASIC_NECESSITIES = "basic_necessities"
    PRIME_COMMODITIES = "prime_commodities"


class SrpRow(BaseModel):
    """One item line from one page of one DTI SRP bulletin.

    ``category`` is the printed category header above the item, for example
    ``CANNED SARDINES IN TOMATO SAUCE``. ``unit`` is the pack size as printed,
    for example ``155g``, ``1L`` or the candle count ``#03``.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    bulletin_id: str = Field(description="Stable bulletin id, like 'dti-srp-2026-05-11'.")
    section: SrpSection = Field(description="Basic necessities or prime commodities.")
    category: str | None = Field(default=None, description="Printed category header.")
    item: str = Field(description="Item name, as printed, newlines collapsed.")
    unit: str = Field(description="Pack size or count, as printed, like '155g' or '#03'.")
    srp_php: Decimal = Field(gt=0, description="Suggested retail price in pesos.")
    source_url: str = Field(description="Public PDF link.")
    source_page: int = Field(ge=1, description="1-based page number in the PDF.")


class ParsedSrpDocument(BaseModel):
    """Result of parsing one DTI SRP bulletin PDF."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    bulletin_id: str
    effective_from: date
    effective_until: date | None = None
    source_url: str = ""
    page_count: int = Field(ge=1)
    rows: tuple[SrpRow, ...]
    warnings: tuple[str, ...] = ()

    @property
    def row_count(self) -> int:
        """Number of SRP item rows."""
        return len(self.rows)

    @property
    def category_count(self) -> int:
        """Number of distinct printed categories."""
        return len({row.category for row in self.rows if row.category})


class NormalizedSrpRow(BaseModel):
    """One SRP row with a stable category id and item id.

    ``item`` and ``unit`` stay as printed, so the row still reads like the
    bulletin. ``item_id`` is the join key across bulletins; ``market`` holds a
    regional or store suffix such as ``ncr`` or ``smkt`` when the DTI prints one.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    bulletin_id: str
    section: SrpSection
    category: str | None = Field(default=None, description="Printed category header.")
    item: str = Field(description="Item name, as printed.")
    unit: str = Field(description="Pack size or count, as printed.")
    srp_php: Decimal
    category_id: str = Field(description="Stable category id from the SRP alias table.")
    canonical_category: str = Field(description="One display name per category id.")
    commodity_id: str | None = Field(
        default=None,
        description="DA commodity id when the category maps to one, like 'salt_iodized'.",
    )
    item_id: str = Field(description="Stable item id: category, product and unit.")
    product: str = Field(description="Item name without the market suffix.")
    market: str | None = Field(default=None, description="Market or region suffix, like 'smkt'.")
    alias_matched: bool = Field(description="True when the alias table knows the category.")
    brand_matched: bool = Field(description="True when the brand alias table knows the product.")
    source_url: str
    source_page: int = Field(ge=1)


class NormalizedSrpDocument(BaseModel):
    """Result of normalising one parsed SRP bulletin."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    bulletin_id: str
    effective_from: date
    effective_until: date | None = None
    source_url: str = ""
    rows: tuple[NormalizedSrpRow, ...]
    warnings: tuple[str, ...] = ()

    @property
    def row_count(self) -> int:
        """Number of SRP item rows."""
        return len(self.rows)

    @property
    def unique_item_count(self) -> int:
        """Number of distinct item ids, before the market split."""
        return len({row.item_id for row in self.rows})

    @property
    def alias_coverage(self) -> float:
        """Share of rows whose category the alias table knows, from 0 to 1."""
        if not self.rows:
            return 0.0
        return sum(1 for row in self.rows if row.alias_matched) / len(self.rows)

    @property
    def brand_coverage(self) -> float:
        """Share of rows whose product is in the curated brand alias table, from 0 to 1."""
        if not self.rows:
            return 0.0
        return sum(1 for row in self.rows if row.brand_matched) / len(self.rows)
