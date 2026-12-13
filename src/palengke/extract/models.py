"""Row schema for one DA Daily Price Index document."""

from datetime import date
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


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
