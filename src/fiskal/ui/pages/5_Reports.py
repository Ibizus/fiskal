"""Reports page: yearly summary, cost-center and income views.

Every report reuses the Transactions catalog filters (account, category and
cost center, each optional and multi-valued). The yearly summary and the
cost-center view share one cash versus real-cost selector; the income view uses
the yearly summary's year and counts income on its operation date. All business
logic lives in ``fiskal.reports``; this page only renders the results and the
CSV download buttons.
"""

from __future__ import annotations

import streamlit as st
from sqlalchemy.orm import Session

from fiskal.i18n import translate
from fiskal.reports.cost_centers import (
    CostCenterLine,
    CostCenterSummary,
    build_cost_center_report,
)
from fiskal.reports.csv_export import cost_center_csv, income_csv, yearly_summary_csv
from fiskal.reports.helpers import TransactionFilter
from fiskal.reports.income import IncomeBreakdown, income_summaries
from fiskal.reports.views import ReportView
from fiskal.reports.yearly_summary import (
    CategoryMonthLine,
    ExcludedMovements,
    YearlySummary,
    available_years,
    build_yearly_report,
)
from fiskal.services import list_accounts, list_categories, list_cost_centers
from fiskal.ui.filters import (
    render_account_filter,
    render_category_cost_center_filters,
    render_period_filter,
)
from fiskal.ui.labels import (
    category_label,
    cost_center_label,
    format_minor,
    format_minor_plain,
)
from fiskal.ui.language import apply_profile_language
from fiskal.ui.messages import show_flashes
from fiskal.ui.session import open_session


def _render_view_selector() -> ReportView:
    return st.radio(
        translate("reports.view"),
        [ReportView.CASH, ReportView.REAL_COST],
        format_func=lambda view: translate(f"reports.view.{view.value}"),
        key="reports_view",
        horizontal=True,
    )


def _render_filters(session: Session) -> TransactionFilter:
    selected_accounts = render_account_filter(
        list_accounts(session, active_only=False), "reports"
    )
    categories, cost_centers = render_category_cost_center_filters(session, "reports")
    return TransactionFilter(
        account_ids=tuple(item.id for item in selected_accounts),
        category_ids=tuple(item.id for item in categories),
        cost_center_ids=tuple(item.id for item in cost_centers),
    )


def _render_exclusions(excluded: ExcludedMovements) -> None:
    other = excluded.total - excluded.cash_expense
    if other:
        st.caption(
            translate("reports.excluded").format(
                total=other,
                internal=excluded.internal_transfer,
                unclassified=excluded.unclassified,
                pending=excluded.pending,
            )
        )
    if excluded.cash_expense:
        st.caption(
            translate("reports.excluded_cash").format(count=excluded.cash_expense)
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
) -> int:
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
        return year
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
        translate("reports.download_csv.yearly"),
        data=yearly_summary_csv(session, report),
        file_name=f"yearly-summary-{year}.csv",
        mime="text/csv",
        key="reports_yearly_csv",
    )
    return year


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
    detail = _detail_label(cost_centers_by_id, filters)
    st.metric(
        f"{detail} · {translate('transactions.total_income')}",
        format_minor(summary.detail.income_minor, summary.currency_code),
    )
    st.metric(
        f"{detail} · {translate('transactions.total_expenses')}",
        format_minor(summary.detail.expense_minor, summary.currency_code),
    )
    st.metric(
        f"{detail} · {translate('transactions.total_balance')}",
        format_minor(summary.detail.balance_minor, summary.currency_code),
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
    from_date, to_date = render_period_filter("reports")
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
        translate("reports.download_csv.cost_centers"),
        data=cost_center_csv(session, report),
        file_name="cost-centers.csv",
        mime="text/csv",
        key="reports_cost_center_csv",
    )


def _income_row(label: str, breakdown: IncomeBreakdown) -> dict[str, str]:
    return {
        translate("reports.income.holder"): label,
        translate("reports.income.labor"): format_minor_plain(breakdown.labor_minor),
        translate("reports.income.rental"): format_minor_plain(breakdown.rental_minor),
        translate("reports.income.earned"): format_minor_plain(breakdown.earned_minor),
        translate("reports.income.other"): format_minor_plain(breakdown.other_minor),
    }


def _render_income_view(
    session: Session, year: int, filters: TransactionFilter
) -> None:
    st.subheader(translate("reports.income_view"))
    st.caption(translate("reports.income.help").format(year=year))
    summaries = income_summaries(session, year, filters=filters)
    if not summaries:
        st.info(translate("reports.no_data"))
        return
    for summary in summaries:
        st.caption(summary.currency_code)
        rows = [
            _income_row(holder.person_name, holder.breakdown)
            for holder in summary.holders
        ]
        rows.append(
            _income_row(translate("reports.income.unattributed"), summary.unattributed)
        )
        rows.append(_income_row(translate("reports.total"), summary.total))
        st.dataframe(rows, use_container_width=True, hide_index=True)
    st.download_button(
        translate("reports.download_csv.income"),
        data=income_csv(summaries),
        file_name=f"income-{year}.csv",
        mime="text/csv",
        key="reports_income_csv",
    )


def main() -> None:
    """Render the Reports page."""
    apply_profile_language()
    st.set_page_config(page_title=translate("nav.reports"), page_icon="📊")
    st.header(translate("nav.reports"))
    st.caption(translate("reports.intro"))
    show_flashes()
    with open_session() as session:
        if not list_accounts(session, active_only=False):
            st.info(translate("transactions.empty"))
            return
        view = _render_view_selector()
        filters = _render_filters(session)
        year = _render_yearly_summary(session, view, filters)
        _render_cost_center_view(session, view, filters)
        _render_income_view(session, year, filters)


if __name__ == "__main__":
    main()
