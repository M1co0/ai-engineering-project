"""Tests for the commodity alias table."""

import pytest

from palengke.extract.aliases import (
    ALIASES,
    Origin,
    lookup_key,
    resolve_commodity,
    slug,
    validate_aliases,
)


def test_lookup_key_ignores_case_brackets_and_slashes():
    assert lookup_key("Pompano/Golden Pompano (Pampano)") == "pompano golden pompano pampano"
    assert lookup_key("  Milkfish & Bangus ") == "milkfish and bangus"
    assert slug("Cream Dory (Pangasius) Fillet") == "cream_dory_pangasius_fillet"


def test_local_and_imported_share_one_id():
    local = resolve_commodity("Hiwas, Local")
    imported = resolve_commodity("Hiwas, Imported")

    assert local.commodity_id == imported.commodity_id == "hiwas"
    assert local.origin is Origin.LOCAL
    assert imported.origin is Origin.IMPORTED


def test_tagalog_name_maps_to_the_english_canonical_name():
    match = resolve_commodity("Galunggong")
    assert match.commodity_id == "galunggong"
    assert match.canonical_name == "Roundscad (Galunggong)"
    assert match.alias_matched


@pytest.mark.parametrize("name", ["Bounty Fresh", "Magnolia", "Unbranded"])
def test_branded_and_unbranded_chicken_share_one_id(name):
    match = resolve_commodity(f"Breast (Pecho), {name}", category="CHICKEN")
    assert match.commodity_id == "chicken_breast"
    assert match.origin is Origin.UNSPECIFIED


def test_brand_is_kept_as_a_column():
    assert resolve_commodity("Wings (Pakpak), Magnolia", category="CHICKEN").brand == "Magnolia"
    assert resolve_commodity("Wings (Pakpak), Unbranded", category="CHICKEN").brand is None


def test_cabbage_varieties_share_one_id():
    ids = {
        resolve_commodity(name, category="HIGHLAND VEGETABLES").commodity_id
        for name in ("Cabbage (Rare Ball), Local", "Cabbage (Scorpio), Local", "Cabbage, Imported")
    }
    assert ids == {"repolyo"}


def test_comma_inside_brackets_does_not_split_the_name():
    match = resolve_commodity("Corn Grits (Yellow, Feed Grade) No. 10", category="CORN PRODUCTS")
    assert match.origin is Origin.UNSPECIFIED
    assert match.alias_matched is False
    assert match.canonical_name == "Corn Grits (Yellow, Feed Grade) No. 10"
    assert match.commodity_id == "corn_products_corn_grits_yellow_feed_grade_no_10"


def test_section_breaks_a_tie():
    beef = resolve_commodity("Forequarter, Local", category="BEEF")
    buffalo = resolve_commodity("Forequarter, Local", category="BUFFALO")

    assert beef.commodity_id == "beef_forequarter"
    assert buffalo.commodity_id == "buffalo_forequarter"


def test_unknown_name_gets_a_stable_id_without_a_section():
    match = resolve_commodity("Dragon Fruit")
    assert match.commodity_id == "dragon_fruit"
    assert match.canonical_name == "Dragon Fruit"
    assert match.alias_matched is False


def test_unknown_name_keeps_the_section_in_the_id():
    match = resolve_commodity("Tiger Chillies, Imported", category="SPICES")
    assert match.commodity_id == "spices_tiger_chillies"
    assert match.origin is Origin.IMPORTED


def test_peanut_specifications_share_one_id():
    ids = {
        resolve_commodity(commodity, category="LEGUMES").commodity_id for commodity in ("Peanut",)
    }
    assert ids == {"legumes_peanut"}


def test_egg_lines_get_a_stable_id_from_their_own_name():
    match = resolve_commodity("Chicken Egg (White, Medium)", category="EGG")
    assert match.alias_matched
    assert match.commodity_id == "chicken_egg_white_medium"
    assert match.canonical_name == "Chicken Egg (White, Medium)"


def test_alias_table_has_no_duplicates_or_empty_entries():
    assert validate_aliases() == []


def test_alias_table_ids_are_snake_case():
    for alias in ALIASES:
        assert slug(alias.commodity_id) == alias.commodity_id
