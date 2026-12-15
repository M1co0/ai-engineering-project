"""Tests for the unit rules."""

import pytest

from palengke.extract.units import Unit, UnitBasis, resolve_unit


@pytest.mark.parametrize(
    ("commodity", "specification", "category"),
    [
        ("Premium", "5% broken", "IMPORTED COMMERCIAL RICE"),
        ("Milkfish (Bangus)", "Medium (3-4 pcs/kg)", "FISHERIES AND SEAFOOD"),
        ("Belly (Liempo), Local", "Fresh or Chilled", "PORK"),
        ("Tomato", "Ripe, 15-18 pcs/kg", "LOWLAND VEGETABLES"),
        ("Sugar (Refined)", None, "OTHER BASIC COMMODITIES"),
        ("Carrots, Local", "Medium (8-10 pcs/kg)", "HIGHLAND VEGETABLES"),
        ("Duck Leg, Local", "Fresh or Chilled", "DUCK"),
        (
            "Head Mask, Local",
            "Fresh or Chilled; the head cut of a pig, including the skin and cheeks",
            "PORK OFFALS",
        ),
    ],
)
def test_sections_that_are_quoted_per_kilo(commodity, specification, category):
    match = resolve_unit(commodity, specification, category)
    assert match.unit is Unit.KILOGRAM
    assert match.basis is UnitBasis.CATEGORY


def test_eggs_are_per_piece_from_the_section():
    match = resolve_unit("Chicken Egg (White, Medium)", "56-60 grams/pc", "EGG")
    assert match.unit is Unit.PIECE
    assert match.basis is UnitBasis.CATEGORY


def test_eggs_are_per_piece_without_a_section():
    match = resolve_unit("Chicken Egg (Brown, Large)", "Large", None)
    assert match.unit is Unit.PIECE
    assert match.basis is UnitBasis.COMMODITY


def test_a_size_in_grams_per_piece_does_not_change_the_unit():
    match = resolve_unit(
        "Bell Pepper (Green), Local", "Medium (151-250 gm/pc)", "HIGHLAND VEGETABLES"
    )
    assert match.unit is Unit.KILOGRAM
    assert match.basis is UnitBasis.CATEGORY


def test_cooking_oil_is_per_litre():
    match = resolve_unit("Cooking Oil (Palm)", "1 Liter/bottle", "OTHER BASIC COMMODITIES")
    assert match.unit is Unit.LITER
    assert match.basis is UnitBasis.SPECIFICATION


def test_cooking_oil_without_a_specification_is_per_litre():
    match = resolve_unit("Cooking Oil (Minola)", None, "OTHER BASIC COMMODITIES")
    assert match.unit is Unit.LITER


@pytest.mark.parametrize(
    "specification",
    ["3-4 Small Bundles", "Medium (8-10 cm diam./bunch hd)", "510 gm - 1 kg/head"],
)
def test_count_units_in_the_specification_stay_unknown(specification):
    match = resolve_unit("Eggplant", specification, "LOWLAND VEGETABLES")
    assert match.unit is Unit.UNKNOWN
    assert match.basis is UnitBasis.SPECIFICATION
    assert match.note is not None


def test_missing_section_stays_unknown():
    match = resolve_unit("Something New", None, None)
    assert match.unit is Unit.UNKNOWN
    assert match.basis is UnitBasis.UNKNOWN
