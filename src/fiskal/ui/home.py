"""Home page: pending movements, the last import, quick-summary charts and links.

The quick summary shows a pie of expenses net of refunds, broken down by
category or cost center, and a balance chart of income minus expenses per
month. All figures reuse the report builders in ``fiskal.reports`` so they
agree with the Reports tables; this page only renders them.
"""

from __future__ import annotations

from datetime import date

import altair as alt
import streamlit as st

from fiskal.i18n import translate
from fiskal.reports.quick_summary import (
    LAST_MONTH,
    YEAR_TO_DATE,
    MonthlyBalance,
    PeriodWindow,
    Pie,
    SliceSet,
    build_pie,
    expense_slice_sets_by_category,
    expense_slice_sets_by_cost_center,
    monthly_balances,
    period_window,
)
from fiskal.reports.recurring_charges import pending_proposal_count
from fiskal.services import home_overview
from fiskal.ui.labels import format_minor
from fiskal.ui.messages import show_flashes
from fiskal.ui.session import open_session

# Page files relative to the launcher, with their navigation label keys.
WORKING_PAGES: tuple[tuple[str, str, str], ...] = (
    ("pages/1_Import.py", "nav.import", "📥"),
    ("pages/2_Validate.py", "nav.validate", "✅"),
    ("pages/3_Transactions.py", "nav.transactions", "🧾"),
    ("pages/4_Settings.py", "nav.settings", "⚙️"),
    ("pages/5_Reports.py", "nav.reports", "📊"),
    ("pages/6_Months.py", "nav.months", "🔒"),
    ("pages/7_Recurring_charges.py", "nav.recurring_charges", "🔁"),
)

_POSITIVE_BAR = "#2ca02c"
_NEGATIVE_BAR = "#d62728"


def _period_label(value: str) -> str:
    if value == YEAR_TO_DATE:
        return translate("home.quick.period.year_to_date")
    return translate("transactions.date_shortcut.last_month")


def _breakdown_label(value: str) -> str:
    if value == "category":
        return translate("transactions.category")
    return translate("transactions.cost_center")


def _pie_chart(pie: Pie, currency_code: str) -> None:
    rows = [
        {
            "label": slice_.label,
            "value": slice_.amount_minor / 100,
            "amount": format_minor(slice_.amount_minor, currency_code),
        }
        for slice_ in pie.slices
    ]
    chart = (
        alt.Chart(alt.Data(values=rows))
        .mark_arc()
        .encode(
            theta=alt.Theta("value:Q"),
            color=alt.Color("label:N", legend=alt.Legend(title=None)),
            tooltip=[alt.Tooltip("label:N"), alt.Tooltip("amount:N")],
        )
    )
    st.altair_chart(chart, use_container_width=True)


def _pie_table(pie: Pie, currency_code: str, breakdown: str) -> None:
    label_header = (
        translate("transactions.category")
        if breakdown == "category"
        else translate("transactions.cost_center")
    )
    amount_header = translate("transactions.total_expenses")
    rows = [
        {
            label_header: slice_.label,
            amount_header: format_minor(slice_.amount_minor, currency_code),
        }
        for slice_ in pie.slices
    ]
    st.dataframe(rows, use_container_width=True, hide_index=True)


def _net_refund_items(pie: Pie, currency_code: str) -> str:
    return ", ".join(
        f"{slice_.label} {format_minor(slice_.amount_minor, currency_code)}"
        for slice_ in pie.net_refunds
    )


def _balance_chart(line: MonthlyBalance, window: PeriodWindow) -> None:
    rows = [
        {
            "month": f"{window.reference_year}-{month:02d}",
            "balance": amount / 100,
            "amount": format_minor(amount, line.currency_code),
        }
        for month, amount in enumerate(line.months[: window.reference_month], start=1)
    ]
    chart = (
        alt.Chart(alt.Data(values=rows))
        .mark_bar()
        .encode(
            x=alt.X("month:N", sort=None, title=None),
            y=alt.Y("balance:Q", title=None),
            color=alt.condition(
                alt.datum.balance >= 0,
                alt.value(_POSITIVE_BAR),
                alt.value(_NEGATIVE_BAR),
            ),
            tooltip=[alt.Tooltip("month:N"), alt.Tooltip("amount:N")],
        )
    )
    st.altair_chart(chart, use_container_width=True)


def _breakdown_slice_sets(
    session, window: PeriodWindow, breakdown: str
) -> tuple[SliceSet, ...]:
    if breakdown == "cost_center":
        return expense_slice_sets_by_cost_center(session, window)
    return expense_slice_sets_by_category(session, window)


def _render_pie_section(slice_sets: tuple[SliceSet, ...], breakdown: str) -> None:
    if not slice_sets:
        st.info(translate("home.quick.no_data"))
        return
    for slice_set in slice_sets:
        pie = build_pie(slice_set.slices, translate("home.quick.other"))
        if not pie.slices and not pie.net_refunds:
            st.caption(f"{slice_set.currency_code}: {translate('home.quick.no_data')}")
            continue
        st.caption(slice_set.currency_code)
        _pie_chart(pie, slice_set.currency_code)
        _pie_table(pie, slice_set.currency_code, breakdown)
        if pie.grouped_count:
            st.caption(
                translate("home.quick.other_note").format(
                    percent=int(pie.threshold * 100)
                )
            )
        if pie.net_refunds:
            st.caption(
                translate("home.quick.net_refund_note").format(
                    items=_net_refund_items(pie, slice_set.currency_code)
                )
            )


def _render_balance_section(
    balances: tuple[MonthlyBalance, ...], window: PeriodWindow
) -> None:
    if not balances:
        st.info(translate("home.quick.no_data"))
        return
    visible_months = window.reference_month
    for line in balances:
        if not any(line.months[:visible_months]):
            st.caption(f"{line.currency_code}: {translate('home.quick.no_data')}")
            continue
        st.caption(line.currency_code)
        _balance_chart(line, window)


def _render_quick_summary(session) -> None:
    st.subheader(translate("home.quick.title"))
    st.caption(translate("home.quick.help"))
    period = st.radio(
        translate("transactions.date_shortcut"),
        [YEAR_TO_DATE, LAST_MONTH],
        format_func=_period_label,
        key="home_quick_period",
        horizontal=True,
    )
    breakdown = st.radio(
        translate("home.quick.breakdown"),
        ["category", "cost_center"],
        format_func=_breakdown_label,
        key="home_quick_breakdown",
        horizontal=True,
    )
    window = period_window(period, date.today())
    slice_sets = _breakdown_slice_sets(session, window, breakdown)
    balances = monthly_balances(session, window)

    if not slice_sets and not balances:
        st.info(translate("home.quick.no_data"))
        return

    st.write(translate("transactions.total_expenses"))
    st.caption(translate("home.quick.net_of_refunds"))
    _render_pie_section(slice_sets, breakdown)

    st.write(translate("transactions.total_balance"))
    _render_balance_section(balances, window)


def render_home() -> None:
    """Render the Home page."""
    st.header(translate("nav.home"))
    st.caption(translate("home.intro"))
    show_flashes()
    with open_session() as session:
        overview = home_overview(session)
        recurring_pending = pending_proposal_count(session)

        pending_col, import_col = st.columns(2)
        pending_col.metric(
            translate("home.pending"),
            overview.pending_count,
            help=translate("home.pending_help"),
        )
        last_import = (
            f"{overview.last_import_at:%Y-%m-%d}"
            if overview.last_import_at is not None
            else translate("home.no_import")
        )
        import_col.metric(translate("home.last_import"), last_import)

        if recurring_pending:
            st.warning(
                translate("home.recurring_alert").format(count=recurring_pending),
                icon="🔁",
            )
            if st.button(
                translate("home.recurring_review"),
                type="primary",
                icon="🔁",
                use_container_width=True,
            ):
                st.switch_page("pages/7_Recurring_charges.py")

        _render_quick_summary(session)

        st.subheader(translate("home.links"))
        for path, label_key, icon in WORKING_PAGES:
            st.page_link(path, label=translate(label_key), icon=icon)
