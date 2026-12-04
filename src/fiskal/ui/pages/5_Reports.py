"""Reports page: yearly summary and cost-center view.

Both reports reuse the Transactions catalog filters (account, category and
cost center, each optional and multi-valued) and share one cash versus
real-cost selector. All business logic lives in ``fiskal.reports``; this page
only renders the results and the CSV download buttons.
"""

from __future__ import annotations

from datetime import date

import streamlit as st
from sqlalchemy.orm import Session

from fiskal.i18n import translate
from fiskal.reports.cost_centers import (
    CostCenterLine,
    CostCenterSummary,
    build_cost_center_report,
)
from fiskal.reports.csv_export import cost_center_csv, yearly_summary_csv
from fiskal.reports.helpers import (
    DATE_SHORTCUTS,
    TransactionFilter,
    date_range_shortcut,
)
from fiskal.reports.views import ReportView
from fiskal.reports.yearly_summary import (
    CategoryMonthLine,
    ExcludedMovements,
    YearlySummary,
    available_years,
    build_yearly_report,
)
from fiskal.services import list_accounts, list_categories, list_cost_centers
from fiskal.ui.labels import (
    category_label,
    cost_center_label,
    format_minor,
    format_minor_plain,
)
from fiskal.ui.language import apply_profile_language
from fiskal.ui.messages import show_flashes
from fiskal.ui.session import open_session

_DATE_SHORTCUT_OPTIONS = [None, "custom", *DATE_SHORTCUTS]


def _date_shortcut_label(value: str | None) -> str:
    if value is None:
        return translate("transactions.date_shortcut.all")
    if value == "custom":
        return translate("transactions.date_shortcut.custom")
    return translate(f"transactions.date_shortcut.{value}")


def _render_view_selector() -> ReportView:
    return st.radio(
        translate("reports.view"),
        [ReportView.CASH, ReportView.REAL_COST],
        format_func=lambda view: translate(f"reports.view.{view.value}"),
        key="reports_view",
        horizontal=True,
    )


def _render_filters(session: Session) -> TransactionFilter:
    accounts = list_accounts(session, active_only=False)
    categories = list_categories(session, active_only=False)
    cost_centers = list_cost_centers(session, active_only=False)
    selected_accounts = st.multiselect(
        translate("transactions.account"),
        accounts,
        format_func=lambda account: account.name,
        key="reports_account",
    )
    selected_categories = st.multiselect(
        translate("transactions.category"),
        categories,
        format_func=category_label,
        key="reports_category",
    )
    selected_cost_centers = st.multiselect(
        translate("transactions.cost_center"),
        cost_centers,
        format_func=cost_center_label,
        key="reports_cost_center",
    )
    return TransactionFilter(
        account_ids=tuple(item.id for item in selected_accounts),
        category_ids=tuple(item.id for item in selected_categories),
        cost_center_ids=tuple(item.id for item in selected_cost_centers),
    )


def _render_period() -> tuple[date | None, date | None]:
    shortcut = st.selectbox(
        translate("transactions.date_shortcut"),
        _DATE_SHORTCUT_OPTIONS,
        format_func=_date_shortcut_label,
        key="reports_date_shortcut",
    )
    if shortcut == "custom":
        from_date = st.date_input(
            translate("transactions.date_from"),
            value=None,
            key="reports_date_from",
        )
        to_date = st.date_input(
            translate("transactions.date_to"),
            value=None,
            key="reports_date_to",
        )
        return from_date, to_date
    if shortcut in DATE_SHORTCUTS:
        return date_range_shortcut(shortcut, date.today())
    return None, None


def _render_exclusions(excluded: ExcludedMovements) -> None:
    if excluded.total == 0:
        return
    st.caption(
        translate("reports.excluded").format(
            total=excluded.total,
            internal=excluded.internal_transfer,
            unclassified=excluded.unclassified,
            pending=excluded.pending,
        )
    )


def _month_columns(year: int) -> list[str]:
    return [f"{year}-{month:02d}" for month in range(1, 13)]


def _category_rows(
    lines: tuple[CategoryMonthLine, ...], categories_by_id: dict, year: int
) -> list[dict[str, str]]:
    columns = _month_columns(year)
    rows = []
    for line in lines:
        row: dict[str, str] = {
            translate("transactions.category"): category_label(
                categories_by_id.get(line.category_id)
            )
        }
        for index, value in enumerate(line.months):
            row[columns[index]] = format_minor_plain(value)
        row[translate("reports.total")] = format_minor_plain(line.total_minor)
        rows.append(row)
    return rows


def _savings_row(summary: YearlySummary, year: int) -> dict[str, str]:
    columns = _month_columns(year)
    row: dict[str, str] = {
        translate("transactions.category"): translate("type.savings_investment")
    }
    for index, value in enumerate(summary.savings_months):
        row[columns[index]] = format_minor_plain(value)
    row[translate("reports.total")] = format_minor_plain(summary.savings_total_minor)
    return row


def _render_yearly_summary(
    session: Session, view: ReportView, filters: TransactionFilter
) -> None:
    st.subheader(translate("reports.yearly_summary"))
    year_options, default_year = available_years(session)
    year = st.selectbox(
        translate("reports.year"),
        year_options,
        index=year_options.index(default_year),
        key="reports_year",
    )
    report = build_yearly_report(session, year, view=view, filters=filters)
    _render_exclusions(report.excluded)
    if not report.summaries:
        st.info(translate("reports.no_data"))
        return
    categories_by_id = {
        item.id: item for item in list_categories(session, active_only=False)
    }
    for summary in report.summaries:
        st.caption(summary.currency_code)
        st.write(translate("transactions.total_expenses"))
        expense_rows = _category_rows(summary.expense_lines, categories_by_id, year)
        if expense_rows:
            st.dataframe(expense_rows, use_container_width=True, hide_index=True)
        st.write(translate("transactions.total_income"))
        income_rows = _category_rows(summary.income_lines, categories_by_id, year)
        if income_rows:
            st.dataframe(income_rows, use_container_width=True, hide_index=True)
        st.write(translate("type.savings_investment"))
        if any(summary.savings_months):
            savings_rows = [_savings_row(summary, year)]
            st.dataframe(savings_rows, use_container_width=True, hide_index=True)
    st.download_button(
        translate("reports.download_csv"),
        data=yearly_summary_csv(session, report),
        file_name=f"yearly-summary-{year}.csv",
        mime="text/csv",
        key="reports_yearly_csv",
    )


def _detail_label(cost_centers_by_id: dict, filters: TransactionFilter) -> str:
    if filters.cost_center_ids and len(filters.cost_center_ids) == 1:
        return cost_center_label(cost_centers_by_id.get(filters.cost_center_ids[0]))
    if filters.cost_center_ids:
        return translate("reports.selected_cost_centers")
    return translate("reports.all_cost_centers")


def _line_label(line: CostCenterLine, cost_centers_by_id: dict) -> str:
    if line.cost_center_id is None:
        return translate("reports.no_cost_center")
    return cost_center_label(cost_centers_by_id.get(line.cost_center_id))


def _render_cost_center_summary(
    summary: CostCenterSummary,
    cost_centers_by_id: dict,
    filters: TransactionFilter,
) -> None:
    income = sum(line.income_minor for line in summary.lines)
    expenses = sum(line.expense_minor for line in summary.lines)
    detail = _detail_label(cost_centers_by_id, filters)
    st.metric(
        f"{detail} · {translate('transactions.total_income')}",
        format_minor(income, summary.currency_code),
    )
    st.metric(
        f"{detail} · {translate('transactions.total_expenses')}",
        format_minor(expenses, summary.currency_code),
    )
    st.metric(
        f"{detail} · {translate('transactions.total_balance')}",
        format_minor(income + expenses, summary.currency_code),
    )
    rows = []
    for line in summary.lines:
        rows.append(
            {
                translate("transactions.cost_center"): _line_label(
                    line, cost_centers_by_id
                ),
                translate("transactions.total_income"): format_minor(
                    line.income_minor, summary.currency_code
                ),
                translate("transactions.total_expenses"): format_minor(
                    line.expense_minor, summary.currency_code
                ),
                translate("transactions.total_balance"): format_minor(
                    line.balance_minor, summary.currency_code
                ),
            }
        )
    st.dataframe(rows, use_container_width=True, hide_index=True)


def _render_cost_center_view(
    session: Session, view: ReportView, filters: TransactionFilter
) -> None:
    st.subheader(translate("reports.cost_center_view"))
    from_date, to_date = _render_period()
    report = build_cost_center_report(
        session,
        view=view,
        from_date=from_date,
        to_date=to_date,
        filters=filters,
    )
    _render_exclusions(report.excluded)
    if not report.summaries:
        st.info(translate("reports.no_data"))
        return
    cost_centers_by_id = {
        item.id: item for item in list_cost_centers(session, active_only=False)
    }
    for summary in report.summaries:
        st.caption(summary.currency_code)
        _render_cost_center_summary(summary, cost_centers_by_id, filters)
    st.download_button(
        translate("reports.download_csv"),
        data=cost_center_csv(session, report),
        file_name="cost-centers.csv",
        mime="text/csv",
        key="reports_cost_center_csv",
    )


def main() -> None:
    """Render the Reports page."""
    apply_profile_language()
    st.set_page_config(page_title=translate("nav.reports"), page_icon="📊")
    st.header(translate("nav.reports"))
    show_flashes()
    with open_session() as session:
        if not list_accounts(session, active_only=False):
            st.info(translate("transactions.empty"))
            return
        view = _render_view_selector()
        filters = _render_filters(session)
        _render_yearly_summary(session, view, filters)
        _render_cost_center_view(session, view, filters)


if __name__ == "__main__":
    main()
