"""Alias table for the DTI Suggested Retail Price (SRP) bulletins.

The DTI prints SRP bulletins as posters. Items sit under printed category headers
such as ``CANNED SARDINES IN TOMATO SAUCE`` or ``IODIZED SALT``. The same category
can be printed a little differently between bulletins:

* ``INSTANT MAMI NOODLES CHICKEN & BEEF`` and ``... CHICKEN & BEEF FLAVOR``
* item names with an en dash (``VINEGAR – GIN AND PET BOTTLE``) or a hyphen

And some item names carry a market or region suffix after the last dash:

* ``Datu Puti - White Vinegar - SMKT`` (supermarket)
* ``Fidel Coarse (Red) - Visayas & Mindanao``

This module maps a printed category to a stable ``category_id``. Where the product
is also tracked by the DA price list, ``commodity_id`` links to the same id the DA
alias table uses, so both sources can join. It also maps a printed item name plus
pack size to a stable ``item_id`` and splits the market suffix into its own column.

A category the table does not know keeps a stable slug and ``alias_matched=False``,
so coverage stays visible. The curated brand aliases are few today; the rest of
every item still gets an id from the category, the product name and the unit.
"""

from __future__ import annotations

from dataclasses import dataclass

from palengke.extract.aliases import lookup_key, slug
from palengke.extract.models import SrpSection

# Typographic dashes and spaces that appear in the printed bulletins.
_TEXT_FIXES = str.maketrans(
    {
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u00a0": " ",
    }
)


def normalize_text(text: str) -> str:
    """Unify the printed dashes and collapse the whitespace in a label."""
    return " ".join(text.translate(_TEXT_FIXES).split())


def category_key(category: str) -> str:
    """Reduce a printed category or item name to a comparison key."""
    return lookup_key(normalize_text(category))


# Market and region suffixes the DTI prints after the last " - ". The key is the
# comparison key of the suffix; the value is the short token stored on the row.
MARKET_SUFFIXES: dict[str, str] = {
    "ncr": "ncr",
    "luzon": "luzon",
    "visayas and mindanao": "visayas_mindanao",
    "visayas mindanao": "visayas_mindanao",
    "luzon viz min": "luzon_visayas_mindanao",
    "smkt": "smkt",
    "supermarket smkt": "smkt",
    "wmkt": "wmkt",
    "nationwide": "nationwide",
}

# Product names the DTI prints in two ways for the same brand. Key and value use
# the comparison key; the value is the display name stored in ``product``.
SRP_BRAND_ALIASES: dict[str, str] = {
    "saba phil sardines": "Saba Philippines Sardines",
    "saba philippines sardines": "Saba Philippines Sardines",
}


@dataclass(frozen=True)
class SrpCategoryAlias:
    """One SRP product category, with every printed header that means it."""

    category_id: str
    canonical_name: str
    section: SrpSection
    aliases: tuple[str, ...]
    commodity_id: str | None = None


@dataclass(frozen=True)
class SrpCategoryMatch:
    """Result of resolving one printed SRP category header."""

    category_id: str
    canonical_name: str
    commodity_id: str | None
    alias_matched: bool


@dataclass(frozen=True)
class SrpItemMatch:
    """Result of resolving one printed SRP item name and pack size."""

    item_id: str
    product: str
    market: str | None
    brand_matched: bool


SRP_CATEGORIES: tuple[SrpCategoryAlias, ...] = (
    # Basic necessities.
    SrpCategoryAlias(
        "canned_sardines",
        "Canned Sardines in Tomato Sauce",
        SrpSection.BASIC_NECESSITIES,
        ("CANNED SARDINES IN TOMATO SAUCE",),
    ),
    SrpCategoryAlias(
        "condensed_milk",
        "Condensed Milk",
        SrpSection.BASIC_NECESSITIES,
        ("CONDENSED MILK",),
    ),
    SrpCategoryAlias(
        "evaporated_milk",
        "Evaporated Milk",
        SrpSection.BASIC_NECESSITIES,
        ("EVAPORATED MILK",),
    ),
    SrpCategoryAlias(
        "powdered_milk",
        "Powdered Milk",
        SrpSection.BASIC_NECESSITIES,
        ("POWDERED MILK",),
    ),
    SrpCategoryAlias(
        "coffee_3in1_original",
        "3-in-1 Original Coffee",
        SrpSection.BASIC_NECESSITIES,
        ("COFFEE 3-in-1 ORIGINAL",),
    ),
    SrpCategoryAlias(
        "bread",
        "Bread",
        SrpSection.BASIC_NECESSITIES,
        ("BREAD",),
    ),
    SrpCategoryAlias(
        "instant_mami_noodles",
        "Instant Mami Noodles, Chicken & Beef",
        SrpSection.BASIC_NECESSITIES,
        ("INSTANT MAMI NOODLES CHICKEN & BEEF", "INSTANT MAMI NOODLES CHICKEN & BEEF FLAVOR"),
    ),
    SrpCategoryAlias(
        "iodized_rock_salt",
        "Iodized Rock Salt",
        SrpSection.BASIC_NECESSITIES,
        ("IODIZED ROCK SALT",),
        commodity_id="salt_rock",
    ),
    SrpCategoryAlias(
        "iodized_salt",
        "Iodized Salt",
        SrpSection.BASIC_NECESSITIES,
        ("IODIZED SALT",),
        commodity_id="salt_iodized",
    ),
    SrpCategoryAlias(
        "detergent_soap",
        "Detergent Soap (Laundry Soap)",
        SrpSection.BASIC_NECESSITIES,
        ("DETERGENT SOAP/LAUNDRY SOAP",),
    ),
    SrpCategoryAlias(
        "distilled_water",
        "Distilled Water",
        SrpSection.BASIC_NECESSITIES,
        ("DISTILLED WATER",),
    ),
    SrpCategoryAlias(
        "purified_water",
        "Purified Water",
        SrpSection.BASIC_NECESSITIES,
        ("PURIFIED WATER",),
    ),
    SrpCategoryAlias(
        "mineralized_water",
        "Mineralized Water",
        SrpSection.BASIC_NECESSITIES,
        ("MINERALIZED WATER",),
    ),
    SrpCategoryAlias(
        "candles",
        "Candles",
        SrpSection.BASIC_NECESSITIES,
        ("CANDLES",),
    ),
    # Prime commodities.
    SrpCategoryAlias(
        "luncheon_meat",
        "Luncheon Meat",
        SrpSection.PRIME_COMMODITIES,
        ("LUNCHEON MEAT",),
    ),
    SrpCategoryAlias(
        "meat_loaf",
        "Meat Loaf",
        SrpSection.PRIME_COMMODITIES,
        ("MEAT LOAF",),
    ),
    SrpCategoryAlias(
        "corned_beef",
        "Corned Beef",
        SrpSection.PRIME_COMMODITIES,
        ("CORNED BEEF",),
    ),
    SrpCategoryAlias(
        "beef_loaf",
        "Beef Loaf",
        SrpSection.PRIME_COMMODITIES,
        ("BEEF LOAF",),
    ),
    SrpCategoryAlias(
        "vinegar_gin_pet",
        "Vinegar, Gin / PET Bottle",
        SrpSection.PRIME_COMMODITIES,
        ("VINEGAR – GIN AND PET BOTTLE",),
    ),
    SrpCategoryAlias(
        "vinegar_doy_refill",
        "Vinegar, Doy / Refill Pack",
        SrpSection.PRIME_COMMODITIES,
        ("VINEGAR – DOY / REFILL PACK",),
    ),
    SrpCategoryAlias(
        "patis_gin_pet",
        "Patis, Gin / PET Bottle",
        SrpSection.PRIME_COMMODITIES,
        ("PATIS – GIN / PET BOTTLE",),
    ),
    SrpCategoryAlias(
        "patis_doy_budget",
        "Patis, Doy Pack / Budget Pack",
        SrpSection.PRIME_COMMODITIES,
        ("PATIS – DOY PACK / BUDGET PACK",),
    ),
    SrpCategoryAlias(
        "soy_sauce_gin_pet",
        "Soy Sauce, Gin / PET Bottle",
        SrpSection.PRIME_COMMODITIES,
        ("SOY SAUCE – GIN / PET BOTTLE",),
    ),
    SrpCategoryAlias(
        "soy_sauce_doy_refill",
        "Soy Sauce, Doy Pack / Refill Pack",
        SrpSection.PRIME_COMMODITIES,
        ("SOY SAUCE – DOY PACK / REFILL PACK",),
    ),
    SrpCategoryAlias(
        "toilet_soap",
        "Toilet Soap",
        SrpSection.PRIME_COMMODITIES,
        ("TOILET SOAP",),
    ),
    SrpCategoryAlias(
        "batteries",
        "Batteries",
        SrpSection.PRIME_COMMODITIES,
        ("BATTERIES",),
    ),
)


def _build_category_index() -> dict[str, SrpCategoryAlias]:
    index: dict[str, SrpCategoryAlias] = {}
    for alias in SRP_CATEGORIES:
        for name in alias.aliases:
            index[category_key(name)] = alias
    return index


_CATEGORY_INDEX = _build_category_index()


def validate_srp_aliases() -> list[str]:
    """Return the problems in the SRP alias table, so a test can fail on them."""
    problems: list[str] = []
    seen_categories: dict[str, str] = {}
    for alias in SRP_CATEGORIES:
        if slug(alias.category_id) != alias.category_id:
            problems.append(f"{alias.category_id}: id is not snake_case")
        if not alias.aliases:
            problems.append(f"{alias.category_id}: no aliases")
        for name in alias.aliases:
            key = category_key(name)
            if not key:
                problems.append(f"{alias.category_id}: empty alias {name!r}")
            if key in seen_categories:
                problems.append(f"duplicate category {name!r} for {alias.category_id}")
            seen_categories[key] = alias.category_id
    for key, display in SRP_BRAND_ALIASES.items():
        if not key or not display:
            problems.append(f"empty brand alias {key!r}: {display!r}")
    for key in MARKET_SUFFIXES:
        if not key:
            problems.append("empty market suffix")
    return problems


def resolve_srp_category(category: str | None) -> SrpCategoryMatch:
    """Resolve one printed SRP category header to a stable category id.

    An unknown or missing header gets a slug built from the printed text and is
    marked ``alias_matched=False``.
    """
    if not category or not category.strip():
        return SrpCategoryMatch("uncategorized", "Uncategorized", None, False)
    found = _CATEGORY_INDEX.get(category_key(category))
    if found is not None:
        return SrpCategoryMatch(found.category_id, found.canonical_name, found.commodity_id, True)
    clean = normalize_text(category)
    return SrpCategoryMatch(slug(clean) or "unknown", clean, None, False)


def split_market(item: str) -> tuple[str, str | None]:
    """Split a printed market suffix off an item name.

    ``'El Rancho - SMKT'`` becomes ``('El Rancho', 'smkt')``. A dash that belongs
    to the product name, like ``'Lorins - Budget Pouch'``, stays in the name.
    """
    text = normalize_text(item)
    cut = text.rfind(" - ")
    if cut != -1:
        tail = lookup_key(text[cut + 3 :])
        if tail in MARKET_SUFFIXES:
            return text[:cut].strip(), MARKET_SUFFIXES[tail]
    return text, None


def resolve_srp_item(item: str, unit: str, category: str | None) -> SrpItemMatch:
    """Resolve one printed SRP item, pack size and category to a stable item id.

    The id is ``<category_id>__<product>__<unit>``, for example
    ``canned_sardines__atami_regular_lid__155g``. Case and dashes in the unit do
    not matter, so ``350mL`` and ``350ml`` share one id. The market suffix goes
    to its own column and is not part of the id.
    """
    category_match = resolve_srp_category(category)
    product_text, market = split_market(item)
    key = lookup_key(product_text)
    canonical = SRP_BRAND_ALIASES.get(key)
    product = canonical if canonical is not None else product_text
    unit_token = slug(normalize_text(unit)) or "unknown"
    product_token = slug(product) or "unknown"
    return SrpItemMatch(
        item_id=f"{category_match.category_id}__{product_token}__{unit_token}",
        product=product,
        market=market,
        brand_matched=canonical is not None,
    )
