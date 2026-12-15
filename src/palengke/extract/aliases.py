"""Commodity alias table: printed DA names to one stable commodity id.

The DA prints the same commodity under different names and suffixes:

- ``Roundscad (Galunggong), Local`` and ``Roundscad (Galunggong), Imported``
- ``Breast (Pecho), Bounty Fresh``, ``Breast (Pecho), Magnolia`` and
  ``Breast (Pecho), Unbranded``
- ``Cabbage (Rare Ball)``, ``Cabbage (Scorpio)``, ``Cabbage (Wonder Ball)``
- ``Galunggong`` as the Tagalog name of ``Roundscad``

This module strips the suffix into ``origin`` and ``brand`` columns, then maps the
rest to a curated ``commodity_id``. A name that the table does not know still gets
a stable id built from its section and its name, so new commodities never drop out.

Anything the table does not cover is marked ``alias_matched=False``, so coverage
stays visible instead of looking complete.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class Origin(StrEnum):
    """Where the commodity came from, when the DA states it."""

    LOCAL = "local"
    IMPORTED = "imported"
    UNSPECIFIED = "unspecified"


@dataclass(frozen=True)
class CommodityAlias:
    """One commodity, with every printed name that means it."""

    commodity_id: str
    canonical_name: str
    aliases: tuple[str, ...]
    category: str | None = None


@dataclass(frozen=True)
class CommodityMatch:
    """Result of resolving one printed commodity name."""

    commodity_id: str
    canonical_name: str
    origin: Origin
    brand: str | None
    alias_matched: bool
    base_name: str


# Suffixes the DA adds after the last comma. The key is the normalised modifier.
_MODIFIERS: dict[str, tuple[Origin, str | None]] = {
    "local": (Origin.LOCAL, None),
    "native local": (Origin.LOCAL, None),
    "imported": (Origin.IMPORTED, None),
    "unbranded": (Origin.UNSPECIFIED, None),
    "bounty fresh": (Origin.UNSPECIFIED, "Bounty Fresh"),
    "magnolia": (Origin.UNSPECIFIED, "Magnolia"),
}

_NON_KEY_CHARS_RE = re.compile(r"[^a-z0-9 ]+")


def lookup_key(text: str) -> str:
    """Reduce a printed name to a comparison key.

    Lowercase, ``&`` as ``and``, punctuation and brackets as spaces. So
    ``Pompano/Golden Pompano (Pampano)`` and ``pompano golden pompano, pampano``
    share one key.
    """
    lowered = text.lower().replace("&", " and ")
    return " ".join(_NON_KEY_CHARS_RE.sub(" ", lowered).split())


def slug(text: str) -> str:
    """Turn a printed name into a snake_case id."""
    return lookup_key(text).replace(" ", "_")


def _split_modifier(commodity: str) -> tuple[str, Origin, str | None]:
    """Split ``'Breast (Pecho), Magnolia'`` into name, origin and brand.

    Commas inside brackets belong to the name, so ``'Corn Grits (Yellow, Feed
    Grade) No. 10'`` keeps its whole name.
    """
    depth = 0
    cut = -1
    for index, char in enumerate(commodity):
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(depth - 1, 0)
        elif char == "," and depth == 0:
            cut = index

    if cut == -1:
        return commodity.strip(), Origin.UNSPECIFIED, None

    tail = lookup_key(commodity[cut + 1 :])
    if tail not in _MODIFIERS:
        return commodity.strip(), Origin.UNSPECIFIED, None

    origin, brand = _MODIFIERS[tail]
    return commodity[:cut].strip(), origin, brand


ALIASES: tuple[CommodityAlias, ...] = (
    # Fish and seafood.
    CommodityAlias("bangus", "Milkfish (Bangus)", ("Milkfish (Bangus)", "Bangus")),
    CommodityAlias(
        "galunggong", "Roundscad (Galunggong)", ("Roundscad (Galunggong)", "Galunggong")
    ),
    CommodityAlias(
        "alumahan", "Indian Mackerel (Alumahan)", ("Indian Mackerel (Alumahan)", "Alumahan")
    ),
    CommodityAlias("tamban", "Sardines (Tamban)", ("Sardines (Tamban)", "Tamban")),
    CommodityAlias(
        "tanigue", "Spanish Mackerel (Tanigue)", ("Spanish Mackerel (Tanigue)", "Tanigue")
    ),
    CommodityAlias(
        "pampano",
        "Pompano (Pampano)",
        ("Pompano (Pampano)", "Pompano/Golden Pompano (Pampano)", "Pampano"),
    ),
    CommodityAlias(
        "tambakol", "Yellow-Fin Tuna (Tambakol)", ("Yellow-Fin Tuna (Tambakol)", "Tambakol")
    ),
    CommodityAlias("bonito", "Bonito (Frigate Tuna)", ("Bonito (Frigate Tuna)", "Bonito")),
    CommodityAlias("hiwas", "Hiwas", ("Hiwas",)),
    CommodityAlias("tilapia", "Tilapia", ("Tilapia",)),
    CommodityAlias(
        "pusit", "Squid (Pusit)", ("Squid (Pusit Bisaya)", "Squid (Pusit Kalawang)", "Pusit")
    ),
    CommodityAlias(
        "suahe", "Suahe (White Shrimp)", ("Suahe (White Shrimp)", "White Shrimp", "Suahe")
    ),
    CommodityAlias(
        "cream_dory", "Cream Dory (Pangasius)", ("Cream Dory (Pangasius) Fillet", "Cream Dory")
    ),
    CommodityAlias("salmon_belly", "Salmon Belly", ("Salmon Belly",)),
    CommodityAlias("salmon_head", "Salmon Head", ("Salmon Head",)),
    # Meat and poultry. These need the section, because cut names repeat across sections.
    CommodityAlias(
        "pork_liempo", "Pork Belly (Liempo)", ("Belly (Liempo)", "Liempo"), category="PORK"
    ),
    CommodityAlias(
        "pork_kasim",
        "Pork Picnic Shoulder (Kasim)",
        ("Picnic Shoulder (Kasim)", "Kasim"),
        category="PORK",
    ),
    CommodityAlias(
        "pork_pigue", "Pork Hind Leg (Pigue)", ("Hind Leg (Pigue)", "Pigue"), category="PORK"
    ),
    CommodityAlias(
        "chicken_breast",
        "Chicken Breast (Pecho)",
        ("Breast (Pecho)", "Pecho"),
        category="CHICKEN",
    ),
    CommodityAlias("chicken_drumstick", "Chicken Drumstick", ("Drumstick",), category="CHICKEN"),
    CommodityAlias("chicken_thigh", "Chicken Thigh", ("Thigh",), category="CHICKEN"),
    CommodityAlias(
        "chicken_wings", "Chicken Wings (Pakpak)", ("Wings (Pakpak)", "Pakpak"), category="CHICKEN"
    ),
    CommodityAlias(
        "chicken_leg_quarter", "Chicken Leg Quarter", ("Leg Quarter",), category="CHICKEN"
    ),
    CommodityAlias("chicken_whole", "Whole Chicken", ("Whole Chicken",), category="CHICKEN"),
    CommodityAlias("beef_forequarter", "Beef Forequarter", ("Forequarter",), category="BEEF"),
    CommodityAlias(
        "buffalo_forequarter", "Buffalo Forequarter", ("Forequarter",), category="BUFFALO"
    ),
    # Vegetables.
    CommodityAlias("talong", "Eggplant (Talong)", ("Eggplant", "Talong")),
    CommodityAlias("kamatis", "Tomato (Kamatis)", ("Tomato", "Kamatis")),
    CommodityAlias("kalabasa", "Squash (Kalabasa)", ("Squash", "Kalabasa")),
    CommodityAlias("ampalaya", "Bitter Gourd (Ampalaya)", ("Bitter Gourd (Ampalaya)", "Ampalaya")),
    CommodityAlias("upo", "Bottle Gourd (Upo)", ("Bottle Gourd (Upo)", "Upo")),
    CommodityAlias("patola", "Sponge Gourd (Patola)", ("Sponge Gourd (Patola)", "Patola")),
    CommodityAlias("sitao", "Pole Sitao", ("Pole Sitao", "Sitao")),
    CommodityAlias(
        "saluyot", "Jute Leaves (Saluyot)", ("Jute Leaves/Spinach (Saluyot)", "Saluyot")
    ),
    CommodityAlias(
        "sigarilyas", "Winged Beans (Sigarilyas)", ("Winged Beans (Sigarilyas)", "Sigarilyas")
    ),
    CommodityAlias(
        "repolyo",
        "Cabbage (Repolyo)",
        (
            "Cabbage",
            "Cabbage (Rare Ball)",
            "Cabbage (Scorpio)",
            "Cabbage (Wonder Ball)",
            "Repolyo",
        ),
    ),
    CommodityAlias("pechay_native", "Native Pechay", ("Native Pechay", "Pechay")),
    CommodityAlias("pechay_baguio", "Pechay Baguio", ("Pechay Baguio",)),
    CommodityAlias("carrots", "Carrots", ("Carrots", "Carrot")),
    CommodityAlias("white_potato", "White Potato", ("White Potato", "Potato")),
    # Spices and condiments.
    CommodityAlias("bawang", "Garlic (Bawang)", ("Garlic", "Bawang")),
    CommodityAlias("sibuyas_pula", "Red Onion (Sibuyas Pula)", ("Red Onion", "Sibuyas Pula")),
    CommodityAlias("sibuyas_puti", "White Onion (Sibuyas Puti)", ("White Onion", "Sibuyas Puti")),
    CommodityAlias("luya", "Ginger (Luya)", ("Ginger", "Luya")),
    CommodityAlias("sili_pula", "Chilli (Red)", ("Chilli (Red)", "Red Chilli")),
    CommodityAlias("sili_berde", "Chilli (Green)", ("Chilli (Green)", "Green Chilli")),
    # Staples.
    CommodityAlias("sugar_refined", "Refined Sugar", ("Sugar (Refined)",)),
    CommodityAlias("sugar_washed", "Washed Sugar", ("Sugar (Washed)",)),
    CommodityAlias("sugar_brown", "Brown Sugar", ("Sugar (Brown)",)),
    CommodityAlias("salt_rock", "Rock Salt", ("Salt (Rock)",)),
    CommodityAlias("salt_iodized", "Iodized Salt", ("Salt (Iodized)",)),
    CommodityAlias("cooking_oil_palm", "Palm Cooking Oil", ("Cooking Oil (Palm)",)),
    CommodityAlias("cooking_oil_coconut", "Coconut Cooking Oil", ("Cooking Oil (Coconut)",)),
    CommodityAlias(
        "cooking_oil_palm_olein", "Palm Olein Cooking Oil", ("Cooking Oil (Palm Olein)",)
    ),
)

# Every egg line, so the id does not repeat the section name twice.
_EGG_NAMES = (
    "Chicken Egg (White, Pewee)",
    "Chicken Egg (White, Extra Small)",
    "Chicken Egg (White, Small)",
    "Chicken Egg (White, Medium)",
    "Chicken Egg (White, Large)",
    "Chicken Egg (White, Extra Large)",
    "Chicken Egg (White, Jumbo)",
    "Chicken Egg (Brown, Medium)",
    "Chicken Egg (Brown, Large)",
    "Chicken Egg (Brown, Extra Large)",
)

ALIASES = ALIASES + tuple(
    CommodityAlias(slug(name), name, (name,), category="EGG") for name in _EGG_NAMES
)


def _build_indexes() -> tuple[dict[str, CommodityAlias], dict[tuple[str, str], CommodityAlias]]:
    in_section: dict[tuple[str, str], CommodityAlias] = {}
    anywhere: dict[str, CommodityAlias] = {}
    for alias in ALIASES:
        for name in alias.aliases:
            key = lookup_key(name)
            if alias.category is None:
                anywhere[key] = alias
            else:
                in_section[(alias.category.upper(), key)] = alias
    return anywhere, in_section


_ANYWHERE, _IN_SECTION = _build_indexes()


def validate_aliases() -> list[str]:
    """Return the problems in the table, so a test can fail on them."""
    problems: list[str] = []
    seen_ids: dict[str, set[str | None]] = {}
    seen_keys: dict[tuple[str | None, str], str] = {}

    for alias in ALIASES:
        if not alias.aliases:
            problems.append(f"{alias.commodity_id}: no aliases")
        seen_ids.setdefault(alias.commodity_id, set()).add(
            alias.category.upper() if alias.category else None
        )
        for name in alias.aliases:
            if not lookup_key(name):
                problems.append(f"{alias.commodity_id}: empty alias {name!r}")
            marker = (alias.category.upper() if alias.category else None, lookup_key(name))
            if marker in seen_keys:
                problems.append(f"duplicate alias {name!r} for {alias.commodity_id}")
            seen_keys[marker] = alias.commodity_id

    for commodity_id, categories in seen_ids.items():
        if len(categories) > 1:
            problems.append(f"{commodity_id}: used in more than one section")
    return problems


def resolve_commodity(commodity: str, category: str | None = None) -> CommodityMatch:
    """Resolve one printed commodity name to a stable id.

    The section breaks ties: ``Forequarter, Local`` is beef in the beef section and
    buffalo in the buffalo section.
    """
    base_name, origin, brand = _split_modifier(commodity)
    key = lookup_key(base_name)
    section = category.upper() if category else None

    found = _IN_SECTION.get((section, key)) if section else None
    if found is None:
        found = _ANYWHERE.get(key)

    if found is not None:
        return CommodityMatch(
            commodity_id=found.commodity_id,
            canonical_name=found.canonical_name,
            origin=origin,
            brand=brand,
            alias_matched=True,
            base_name=base_name,
        )

    base_slug = slug(base_name) or "unknown"
    commodity_id = f"{slug(category)}_{base_slug}" if category else base_slug
    return CommodityMatch(
        commodity_id=commodity_id,
        canonical_name=base_name,
        origin=origin,
        brand=brand,
        alias_matched=False,
        base_name=base_name,
    )
