"""Search bar shared by the Settings sections."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from streamlit.testing.v1 import AppTest

from fiskal.ui.settings_search import matches_query

SETTINGS_PAGE = (
    Path(__file__).resolve().parents[1] / "src/fiskal/ui/pages/4_Settings.py"
)


def test_matches_query_ignores_case_and_requires_every_word() -> None:
    """Matching is case-insensitive and needs every word."""
    assert matches_query("", "anything")
    assert matches_query("GROC", "Groceries")
    assert matches_query("fuel car", "Car", "fuel and tolls")
    assert not matches_query("fuel boat", "Car", "fuel and tolls")
    assert not matches_query("x", None, "")


def _labels(app: AppTest) -> list[str]:
    return [expander.label for expander in app.expander]


def _elements(node: Any) -> list[Any]:
    children = getattr(node, "children", None)
    if not children:
        return [node]
    return [leaf for child in children.values() for leaf in _elements(child)]


def test_each_section_filters_by_name_and_description(isolated_profile: Path) -> None:
    """Every section opens with its search box, and the categories one filters."""
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    for section in ("cost_centers", "categories", "rules", "templates"):
        app.radio(key="settings_section").set_value(section).run()
        assert not app.exception
        elements = _elements(app.main)
        selector = next(
            i for i, el in enumerate(elements) if el.key == "settings_section"
        )
        search = elements[selector + 1]
        assert search.type == "text_input"
        assert search.key == f"settings_search_{section}"
        assert search.placeholder == "Search"

    app.radio(key="settings_section").set_value("categories").run()
    total = len(_labels(app))
    app.text_input(key="settings_search_categories").set_value("GROCERIES").run()
    shown = _labels(app)
    assert 0 < len(shown) < total
    assert "Groceries, restaurants and takeaway." in [c.value for c in app.caption]
    # The description is searched too: the seed help text of Groceries.
    app.text_input(key="settings_search_categories").set_value("takeaway").run()
    assert "Groceries, restaurants and takeaway." in [c.value for c in app.caption]

    app.text_input(key="settings_search_categories").set_value("zzzz-nothing").run()
    assert _labels(app) == []
    assert "No items match your search." in [c.value for c in app.caption]
