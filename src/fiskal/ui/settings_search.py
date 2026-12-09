"""Search bar shared by every Settings section.

The filter only narrows what is displayed; it never touches stored data.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import streamlit as st

from fiskal.i18n import translate


def matches_query(query: str, *texts: str | None) -> bool:
    """Return whether every word of ``query`` appears in any of ``texts``.

    The comparison ignores case; an empty query matches everything.
    """
    haystack = " ".join(text for text in texts if text).casefold()
    return all(word in haystack for word in query.casefold().split())


def render_search(section: str) -> str:
    """Draw the search box for a Settings section and return its text."""
    return st.text_input(
        translate("settings.search"),
        key=f"settings_search_{section}",
        placeholder=translate("settings.search"),
        label_visibility="collapsed",
    )


def filter_items[T](
    section: str,
    items: Sequence[T],
    texts: Callable[[T], Sequence[str | None]],
) -> list[T]:
    """Draw the search box and return the items whose texts match it.

    Shows a message when the query hides every item.
    """
    query = render_search(section)
    shown = [item for item in items if matches_query(query, *texts(item))]
    if items and not shown:
        st.caption(translate("settings.search_no_results"))
    return shown
