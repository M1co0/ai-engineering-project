"""Decide which unit a DA price is quoted in.

The table header only says ``PREVAILING RETAIL PRICE PER UNIT (P/UNIT)``. The real
unit lives in the section, the commodity and the specification:

- rice, meat, fish, vegetables, fruit, sugar and salt are quoted per kilo,
- eggs are quoted per piece,
- cooking oil is quoted per litre.

The specification sometimes gives a count instead of a mass, like
``3-4 Small Bundles`` or ``8-10 cm diam./bunch hd``. Those rows stay ``unknown``:
the source contradicts the per-kilo convention, and a guess would be a made-up
number downstream.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class Unit(StrEnum):
    """The unit a price is quoted in."""

    KILOGRAM = "kg"
    PIECE = "pc"
    LITER = "liter"
    UNKNOWN = "unknown"


class UnitBasis(StrEnum):
    """What decided the unit, so a reader can audit it."""

    SPECIFICATION = "specification"
    CATEGORY = "category"
    COMMODITY = "commodity"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class UnitMatch:
    """One unit decision."""

    unit: Unit
    basis: UnitBasis
    note: str | None = None


# Sections the DA quotes per kilo.
KILOGRAM_CATEGORIES = frozenset(
    {
        "IMPORTED COMMERCIAL RICE",
        "LOCAL COMMERCIAL RICE",
        "CORN PRODUCTS",
        "LEGUMES",
        "FISHERIES AND SEAFOOD",
        "BEEF",
        "BEEF OFFALS",
        "BUFFALO",
        "PORK",
        "PORK OFFALS",
        "LAMB",
        "CHICKEN",
        "CHICKEN OFFALS",
        "DUCK",
        "DUCK OFFALS",
        "LOWLAND VEGETABLES",
        "HIGHLAND VEGETABLES",
        "ROOTCROPS",
        "SPICES",
        "FRUITS",
        "OTHER BASIC COMMODITIES",
    }
)

# Sections the DA quotes per piece.
PIECE_CATEGORIES = frozenset({"EGG"})

LITER_RE = re.compile(r"\blit(?:er|re)s?\b", re.IGNORECASE)
COOKING_OIL_RE = re.compile(r"\bcooking oil\b", re.IGNORECASE)
# A count unit in the specification: "3-4 Small Bundles", ".../bunch hd", "1 kg/head".
# A size in grams per piece is not a count unit: bell pepper is still sold per kilo.
COUNT_SPEC_RE = re.compile(r"\b(?:bundles?|bunch(?:es)?)\b|/\s*heads?\b", re.IGNORECASE)
EGG_COMMODITY_RE = re.compile(r"^chicken egg\b", re.IGNORECASE)


def resolve_unit(
    commodity: str,
    specification: str | None = None,
    category: str | None = None,
) -> UnitMatch:
    """Return the unit for one row, with the reason for the choice."""
    spec = specification or ""

    if LITER_RE.search(spec):
        return UnitMatch(Unit.LITER, UnitBasis.SPECIFICATION, "specification gives a litre pack")
    if LITER_RE.search(commodity) or COOKING_OIL_RE.search(commodity):
        return UnitMatch(Unit.LITER, UnitBasis.COMMODITY, "commodity is sold per litre pack")

    if category and category.upper() in PIECE_CATEGORIES:
        return UnitMatch(Unit.PIECE, UnitBasis.CATEGORY, "eggs are sold per piece")
    if EGG_COMMODITY_RE.search(commodity):
        return UnitMatch(Unit.PIECE, UnitBasis.COMMODITY, "eggs are sold per piece")

    if COUNT_SPEC_RE.search(spec):
        return UnitMatch(
            Unit.UNKNOWN,
            UnitBasis.SPECIFICATION,
            "specification gives a count unit, not a mass",
        )

    if category and category.upper() in KILOGRAM_CATEGORIES:
        return UnitMatch(Unit.KILOGRAM, UnitBasis.CATEGORY, "section is quoted per kilo")

    return UnitMatch(Unit.UNKNOWN, UnitBasis.UNKNOWN, "no unit evidence in the source")
