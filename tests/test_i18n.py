"""Tests for the translation catalog."""

import re
from pathlib import Path

import pytest

from fiskal import i18n


def test_all_locales_supported() -> None:
    """English and Spanish must both be supported."""
    assert "en" in i18n.SUPPORTED_LOCALES
    assert "es" in i18n.SUPPORTED_LOCALES


def test_catalog_key_parity() -> None:
    """Every key present in English must also exist in Spanish and vice versa."""
    en_keys = i18n.list_keys("en")
    es_keys = i18n.list_keys("es")
    missing_in_spanish = en_keys - es_keys
    missing_in_english = es_keys - en_keys
    assert not missing_in_spanish, f"Keys missing in Spanish: {missing_in_spanish}"
    assert not missing_in_english, f"Keys missing in English: {missing_in_english}"


@pytest.mark.parametrize("locale", ["en", "es"])
def test_translate_returns_text(locale: str) -> None:
    """Known keys resolve to non-empty text in every supported locale."""
    text = i18n.translate("app.title", locale=locale)
    assert text
    assert isinstance(text, str)


# Keys looked up dynamically (``translate(f"<prefix>{value}")``); every key that
# starts with one of these prefixes counts as used.
_DYNAMIC_PREFIXES = (
    "errors.category.is_",
    "guided.direction.",
    "language.",
    "recurring.interval.",
    "reports.view.",
    "settings.kind.",
    "settings.nature.",
    "settings.proration_anchor.",
    "settings.rule_mode.",
    "settings.rule_origin.",
    "settings.source.",
    "status.",
    "transactions.date_shortcut.",
    "transactions.nature.",
    "type.",
    "validate.view.",
)

# Keys of rows an existing profile may still store: the former Work cost center
# and the unsplit income category.
_STORED_NAME_KEYS = frozenset({"category.income", "costcenter.work"})

_KEY_LITERAL = re.compile(r"""["']([a-z0-9_]+(?:\.[a-z0-9_]+)+)["']""")


def _is_referenced(key: str, literals: set[str]) -> bool:
    if key in literals or key.startswith(_DYNAMIC_PREFIXES):
        return True
    if key in _STORED_NAME_KEYS:
        return True
    # Category and cost-center descriptions are looked up as ``<name_key>.help``.
    base = key.removesuffix(".help")
    return key.endswith(".help") and (base in literals or base in _STORED_NAME_KEYS)


def test_every_catalog_key_is_used() -> None:
    """A catalog key nothing in ``src`` references is legacy and must go."""
    source_dir = Path(i18n.__file__).resolve().parents[1]
    literals: set[str] = set()
    for path in source_dir.rglob("*.py"):
        literals.update(_KEY_LITERAL.findall(path.read_text(encoding="utf-8")))
    unused = sorted(
        key for key in i18n.list_keys("en") if not _is_referenced(key, literals)
    )
    assert not unused, f"Unused catalog keys, remove them from en and es: {unused}"
