"""Tests for the DTI SRP category and item alias table."""

from palengke.extract.aliases import ALIASES, slug
from palengke.extract.models import SrpSection
from palengke.extract.srp_aliases import (
    MARKET_SUFFIXES,
    SRP_BRAND_ALIASES,
    SRP_CATEGORIES,
    category_key,
    normalize_text,
    resolve_srp_category,
    resolve_srp_item,
    split_market,
    validate_srp_aliases,
)


def test_normalize_text_unifies_dashes_and_spaces() -> None:
    assert normalize_text("VINEGAR – DOY / REFILL PACK") == "VINEGAR - DOY / REFILL PACK"
    assert normalize_text("Patis \u2014 GIN") == "Patis - GIN"
    assert normalize_text("  two\u00a0spaces  ") == "two spaces"
    assert category_key("VINEGAR – GIN AND PET BOTTLE") == category_key(
        "VINEGAR - GIN AND PET BOTTLE"
    )


def test_category_alias_merges_the_noodle_header_variants() -> None:
    plain = resolve_srp_category("INSTANT MAMI NOODLES CHICKEN & BEEF")
    flavored = resolve_srp_category("INSTANT MAMI NOODLES CHICKEN & BEEF FLAVOR")

    assert plain.category_id == flavored.category_id == "instant_mami_noodles"
    assert plain.alias_matched and flavored.alias_matched
    assert plain.canonical_name == "Instant Mami Noodles, Chicken & Beef"


def test_category_alias_ignores_case_and_dash_style() -> None:
    printed = resolve_srp_category("VINEGAR – GIN AND PET BOTTLE")
    typed = resolve_srp_category("vinegar - gin and pet bottle")
    assert printed.category_id == typed.category_id == "vinegar_gin_pet"


def test_unknown_category_gets_a_stable_slug_and_no_commodity() -> None:
    match = resolve_srp_category("RICE (WELL MILLED)")
    assert match.alias_matched is False
    assert match.category_id == "rice_well_milled"
    assert match.commodity_id is None


def test_missing_category_is_uncategorized() -> None:
    match = resolve_srp_category(None)
    assert match.category_id == "uncategorized"
    assert match.alias_matched is False


def test_salt_categories_link_to_the_da_commodity_ids() -> None:
    iodized = resolve_srp_category("IODIZED SALT")
    rock = resolve_srp_category("IODIZED ROCK SALT")
    assert iodized.commodity_id == "salt_iodized"
    assert rock.commodity_id == "salt_rock"

    da_ids = {alias.commodity_id for alias in ALIASES}
    assert iodized.commodity_id in da_ids
    assert rock.commodity_id in da_ids


def test_split_market_reads_store_and_region_suffixes() -> None:
    assert split_market("El Rancho - SMKT") == ("El Rancho", "smkt")
    assert split_market("Winner - Supermarket (SMKT)") == ("Winner", "smkt")
    assert split_market("Datu Puti - WMKT") == ("Datu Puti", "wmkt")
    assert split_market("Saba Phil. Sardines - NCR") == ("Saba Phil. Sardines", "ncr")
    assert split_market("Saba Phil. Sardines - Luzon/Viz/Min") == (
        "Saba Phil. Sardines",
        "luzon_visayas_mindanao",
    )
    assert split_market("Fidel Coarse (Red) - Visayas & Mindanao") == (
        "Fidel Coarse (Red)",
        "visayas_mindanao",
    )
    assert split_market("Fidel Coarse (Red) – Visayas / Mindanao") == (
        "Fidel Coarse (Red)",
        "visayas_mindanao",
    )
    assert split_market("Viva - Nationwide") == ("Viva", "nationwide")


def test_split_market_keeps_a_dash_that_belongs_to_the_product() -> None:
    assert split_market("Lorins - Budget Pouch") == ("Lorins - Budget Pouch", None)
    assert split_market("Datu Puti - White Vinegar") == ("Datu Puti - White Vinegar", None)
    assert split_market("Atami Regular Lid") == ("Atami Regular Lid", None)


def test_brand_alias_merges_the_saba_sardine_names() -> None:
    old = resolve_srp_item("Saba Phil. Sardines - NCR", "155g", "CANNED SARDINES IN TOMATO SAUCE")
    new = resolve_srp_item("Saba Philippines Sardines", "155g", "CANNED SARDINES IN TOMATO SAUCE")

    assert old.item_id == new.item_id == "canned_sardines__saba_philippines_sardines__155g"
    assert old.product == new.product == "Saba Philippines Sardines"
    assert old.market == "ncr"
    assert new.market is None
    assert old.brand_matched and new.brand_matched


def test_item_id_ignores_unit_case_and_keeps_printed_item() -> None:
    upper = resolve_srp_item("Wilkins", "500mL", "PURIFIED WATER")
    lower = resolve_srp_item("Wilkins", "500ml", "PURIFIED WATER")

    assert upper.item_id == lower.item_id == "purified_water__wilkins__500ml"
    assert upper.market is None
    assert upper.brand_matched is False


def test_item_id_uses_category_product_and_unit() -> None:
    match = resolve_srp_item("Atami Regular Lid", "155g", "CANNED SARDINES IN TOMATO SAUCE")
    assert match.item_id == "canned_sardines__atami_regular_lid__155g"
    assert match.product == "Atami Regular Lid"
    assert match.market is None


def test_same_brand_in_two_categories_gets_two_item_ids() -> None:
    patis = resolve_srp_item("Datu Puti - SMKT", "350ml", "PATIS – GIN / PET BOTTLE")
    soy = resolve_srp_item("Datu Puti - SMKT", "350ml", "SOY SAUCE – GIN / PET BOTTLE")
    assert patis.item_id != soy.item_id
    assert patis.item_id.startswith("patis_gin_pet__")
    assert soy.item_id.startswith("soy_sauce_gin_pet__")


def test_alias_table_is_valid() -> None:
    assert validate_srp_aliases() == []
    assert len(SRP_CATEGORIES) == 26
    for alias in SRP_CATEGORIES:
        assert slug(alias.category_id) == alias.category_id
        assert isinstance(alias.section, SrpSection)
    assert SRP_BRAND_ALIASES
    assert "smkt" in MARKET_SUFFIXES.values()
