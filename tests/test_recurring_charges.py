"""Tests for the recurring-charge detector, decisions and page.

All data is synthetic.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from streamlit.testing.v1 import AppTest

from fiskal.db.models import RecurringChargeDecision, RecurringTemplate, Transaction
from fiskal.db.session import build_session_factory
from fiskal.domain.enums import TransactionType
from fiskal.domain.recurring_charges import (
    DetectionSettings,
    DetectionSettingsError,
    Interval,
    Occurrence,
    detect_recurrences,
    entry_key,
    normalize_counterparty,
)
from fiskal.profile_settings import set_setting
from fiskal.reports.recurring_charges import (
    Decision,
    acknowledge_increase,
    clear_decision,
    detect_recurring_charges,
    load_detection_settings,
    pending_proposal_count,
    record_decision,
    save_detection_settings,
)
from tests.support.factories import _account, _category, _transaction

PRICE = 1_000
FOUR = 4
PAGE = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "fiskal"
    / "ui"
    / "pages"
    / "7_Recurring_charges.py"
)


def _monthly(amounts: list[int], start: date = date(2024, 1, 5)) -> list[Occurrence]:
    return [
        Occurrence(date(start.year, start.month + i, start.day), amount)
        for i, amount in enumerate(amounts)
    ]


def test_normalize_counterparty_groups_variants() -> None:
    """Case, punctuation, spacing and reference numbers do not split a group."""
    assert normalize_counterparty("ACME Cloud #123") == "acme cloud"
    assert normalize_counterparty("  Acme   cloud ") == "acme cloud"
    assert normalize_counterparty("1234 5678") == ""


def test_monthly_recurrence_needs_three_occurrences() -> None:
    """Two monthly charges are not enough; three are."""
    assert detect_recurrences(_monthly([PRICE, PRICE])) == []
    [found] = detect_recurrences(_monthly([PRICE] * 3))
    assert found.interval is Interval.MONTHLY
    assert found.last_increase is None


def test_quarterly_recurrence() -> None:
    """Charges about three months apart are quarterly."""
    days = [date(2024, 1, 10), date(2024, 4, 10), date(2024, 7, 10)]
    [found] = detect_recurrences([Occurrence(d, PRICE) for d in days])
    assert found.interval is Interval.QUARTERLY


def test_annual_recurrence_needs_only_two_occurrences() -> None:
    """Two charges a year apart are an annual recurrence."""
    pair = [Occurrence(date(2023, 3, 1), PRICE), Occurrence(date(2024, 3, 1), PRICE)]
    [found] = detect_recurrences(pair)
    assert found.interval is Interval.ANNUAL


def test_irregular_gaps_are_not_recurring() -> None:
    """Charges at uneven intervals are not proposed."""
    days = [date(2024, 1, 5), date(2024, 1, 20), date(2024, 3, 25)]
    assert detect_recurrences([Occurrence(d, PRICE) for d in days]) == []


def test_amount_tolerance() -> None:
    """A spread within 10% keeps the cluster; a larger one splits it."""
    [found] = detect_recurrences(_monthly([1_000, 1_050, 1_100]))
    assert found.last_increase is None
    assert detect_recurrences(_monthly([1_000, 1_000, 1_200])) == []


def test_increase_between_clusters_is_reported() -> None:
    """A newer cluster at a higher amount reports its first charge as the rise."""
    jumped = 1_200
    older, newer = detect_recurrences(_monthly([PRICE] * 3 + [jumped] * 3))
    assert older.last_increase is None
    assert newer.interval is Interval.MONTHLY
    assert newer.last_increase == Occurrence(date(2024, 4, 5), jumped)
    assert newer.previous_amount_minor == PRICE


def test_single_new_amount_is_not_an_increase_yet() -> None:
    """A new amount seen once is not a recurrence nor an increase."""
    [found] = detect_recurrences(_monthly([PRICE] * 3 + [1_200]))
    assert found.last == Occurrence(date(2024, 3, 5), PRICE)
    assert found.last_increase is None


def test_every_gap_must_fall_in_the_band() -> None:
    """Same-amount charges with one gap off the band are not proposed."""
    for days in (
        [date(2024, 1, 5), date(2024, 2, 3), date(2024, 8, 20)],
        [date(2023, 1, 5), date(2023, 4, 5), date(2024, 5, 9)],
    ):
        assert detect_recurrences([Occurrence(d, PRICE) for d in days]) == []


def test_stray_purchases_never_hide_or_replace_a_recurrence() -> None:
    """Purchases at other amounts form their own clusters."""
    strays = [
        Occurrence(date(2024, 1, 3), 500),
        Occurrence(date(2024, 2, 20), 5_000),
        Occurrence(date(2024, 4, 8), 5_000 * 2),
    ]
    [found] = detect_recurrences([*_monthly([PRICE] * 4, date(2024, 2, 5)), *strays])
    assert found.interval is Interval.MONTHLY
    assert found.occurrences == tuple(_monthly([PRICE] * 4, date(2024, 2, 5)))
    assert found.last_increase is None


def test_annual_stray_pair_is_a_separate_recurrence() -> None:
    """Two purchases a year apart do not hide a running monthly charge."""
    monthly = [
        Occurrence(date(2023 + i // 12, 1 + i % 12, 5), PRICE) for i in range(18)
    ]
    pair = [Occurrence(date(2023, 6, 20), 3_000), Occurrence(date(2024, 6, 20), 3_100)]
    found = detect_recurrences(monthly + pair)
    assert [(r.interval, r.occurrences) for r in found] == [
        (Interval.MONTHLY, tuple(monthly)),
        (Interval.ANNUAL, tuple(pair)),
    ]
    assert all(r.last_increase is None for r in found)


def test_switch_from_monthly_to_annual_billing() -> None:
    """Long monthly history does not hide a current annual charge."""
    monthly = [
        Occurrence(date(2022 + i // 12, 1 + i % 12, 5), PRICE) for i in range(24)
    ]
    annual = [
        Occurrence(date(2024, 1, 5), 10_000),
        Occurrence(date(2025, 1, 5), 10_000),
    ]
    found = detect_recurrences(monthly + annual)
    assert [r.interval for r in found] == [Interval.MONTHLY, Interval.ANNUAL]
    assert found[-1].last == annual[-1]


def _charge(session: Session, account, day: date, amount: int = PRICE, **kw):
    return _transaction(
        session,
        account=account,
        counterparty=kw.pop("counterparty", "Stream Co"),
        amount_minor=-amount,
        operation_date=day,
        **kw,
    )


def _plant(session: Session, account, amounts: list[int], **kw) -> None:
    for i, amount in enumerate(amounts):
        _charge(session, account, date(2024, 1 + i, 5), amount, **kw)


def test_service_detects_and_reports_last_increase(session: Session) -> None:
    """A planted monthly charge with a price rise is proposed with the rise."""
    jumped = 1_200
    account = _account(session)
    _plant(session, account, [PRICE] * 3 + [jumped] * 3)
    newer, older = detect_recurring_charges(session)
    assert newer.entry_key == older.entry_key == "stream co"
    assert newer.interval is Interval.MONTHLY
    assert newer.decision is None
    assert newer.last_increase_date == date(2024, 4, 5)
    assert newer.last_increase_amount_minor == jumped
    assert newer.previous_amount_minor == PRICE
    assert older.last_increase_date is None


def test_service_leaves_out_transfers_templates_and_income(session: Session) -> None:
    """Only expense charges not generated from templates are considered."""
    account = _account(session)
    category = _category(session, key="category.demo")
    template = RecurringTemplate(
        account_id=account.id,
        description="Template Co",
        amount_minor=-PRICE,
        transaction_type=TransactionType.EXPENSE.value,
        category_id=category.id,
        day_of_month=5,
        start_month=date(2024, 1, 1),
    )
    session.add(template)
    session.commit()
    _plant(
        session,
        account,
        [PRICE] * 3,
        counterparty="Transfer Co",
        transaction_type=TransactionType.INTERNAL_TRANSFER,
    )
    _plant(session, account, [PRICE] * 3, counterparty="Template Co")
    for txn in session.scalars(
        select(Transaction).where(Transaction.counterparty == "Template Co")
    ):
        txn.recurring_template_id = template.id
    for i in range(3):
        _transaction(
            session,
            account=account,
            counterparty="Employer",
            amount_minor=PRICE,
            operation_date=date(2024, 1 + i, 5),
        )
    _plant(session, account, [PRICE] * 3, counterparty="Real Co")
    session.commit()

    assert [c.name for c in detect_recurring_charges(session)] == ["Real Co"]


def test_currencies_are_not_mixed(session: Session) -> None:
    """The same counterparty in two currencies is grouped separately."""
    account = _account(session)
    _plant(session, account, [PRICE] * 3)
    _charge(session, account, date(2024, 4, 5), currency_code="USD")
    [charge] = detect_recurring_charges(session)
    assert charge.currency_code == "EUR"


def test_confirm_dismiss_and_idempotency(session: Session) -> None:
    """Decisions are stored once per counterparty and replaced, never duplicated."""
    account = _account(session)
    _plant(session, account, [PRICE] * 3)
    key = {"entry_key": "stream co", "currency_code": "EUR"}

    record_decision(session, decision=Decision.CONFIRMED, **key)
    record_decision(session, decision=Decision.CONFIRMED, **key)
    assert session.scalar(select(func.count(RecurringChargeDecision.id))) == 1
    assert detect_recurring_charges(session)[0].decision is Decision.CONFIRMED

    record_decision(session, decision=Decision.DISMISSED, **key)
    assert session.scalar(select(func.count(RecurringChargeDecision.id))) == 1
    assert detect_recurring_charges(session)[0].decision is Decision.DISMISSED

    clear_decision(session, **key)
    clear_decision(session, **key)
    assert detect_recurring_charges(session)[0].decision is None


def test_decision_survives_new_movements(session: Session) -> None:
    """The decision is keyed by counterparty, so later charges keep it."""
    account = _account(session)
    _plant(session, account, [PRICE] * 3)
    record_decision(
        session,
        entry_key="stream co",
        currency_code="EUR",
        decision=Decision.CONFIRMED,
    )
    _charge(session, account, date(2024, 4, 5) + timedelta(days=1))
    [charge] = detect_recurring_charges(session)
    assert len(charge.occurrences) == FOUR
    assert charge.decision is Decision.CONFIRMED


def test_confirmed_charge_stays_listed_after_big_rise(session: Session) -> None:
    """A confirmed charge whose price jumps beyond the tolerance stays listed."""
    jumped = 1_200
    account = _account(session)
    _plant(session, account, [PRICE] * 3)
    record_decision(
        session,
        entry_key="stream co",
        currency_code="EUR",
        decision=Decision.CONFIRMED,
    )
    _charge(session, account, date(2024, 4, 5), jumped)
    [charge] = detect_recurring_charges(session)
    assert charge.decision is Decision.CONFIRMED
    assert charge.last_amount_minor == PRICE


def test_loans_differing_by_number_keep_their_own_description(
    session: Session,
) -> None:
    """Two loans in one group each show their own description, not the group's."""
    account = _account(session)
    for month in (8, 9, 10):
        day = date(2025, month, 28)
        _charge(
            session, account, day, 48_000, counterparty="PERIODICA PRESTAMO 1002880 100"
        )
        _charge(
            session, account, day, 10_578, counterparty="PERIODICA PRESTAMO 1002881 103"
        )
    found = {c.last_amount_minor: c.name for c in detect_recurring_charges(session)}
    assert found == {
        48_000: "PERIODICA PRESTAMO 1002880 100",
        10_578: "PERIODICA PRESTAMO 1002881 103",
    }


def _plant_loans(session: Session, account, months: range, rise: int = 0) -> None:
    for month in months:
        day = date(2025, month, 28)
        _charge(session, account, day, 48_000 + rise, counterparty="LOAN 1002880 100")
        _charge(session, account, day, 10_578, counterparty="LOAN 1002881 103")


def _loan(session: Session, number: str):
    return next(c for c in detect_recurring_charges(session) if number in c.entry_key)


def test_entry_key_keeps_long_numbers_and_drops_other_digit_words() -> None:
    """A long number identifies the entry; dates, short numbers and tokens do not."""
    assert entry_key("Loan 1002880 card 7731") == "loan 1002880 card"
    assert entry_key("Loan 1002880 card 8842") == "loan 1002880 card"
    assert entry_key("Loan 1002881 x") == "loan 1002881 x"
    assert entry_key("Ref 12345 2026 x9") == "ref"


def test_dated_descriptions_stay_one_entry(session: Session) -> None:
    """A monthly fee whose description carries the month and year is one entry."""
    account = _account(session)
    for year, month in ((2026, 10), (2026, 11), (2026, 12), (2027, 1)):
        _charge(
            session,
            account,
            date(year, month, 5),
            PRICE,
            counterparty=f"CUOTA GIMNASIO {month:02d}/{year}",
        )
    (charge,) = detect_recurring_charges(session)
    assert charge.entry_key == "cuota gimnasio"
    assert len(charge.occurrences) == FOUR


def test_two_loans_decide_independently(session: Session) -> None:
    """Confirming one loan leaves the other, with another number, undecided."""
    account = _account(session)
    _plant_loans(session, account, range(8, 11))
    first = _loan(session, "1002880")
    assert first.entry_key != _loan(session, "1002881").entry_key
    record_decision(
        session,
        entry_key=first.entry_key,
        currency_code="EUR",
        decision=Decision.CONFIRMED,
    )
    assert _loan(session, "1002880").decision is Decision.CONFIRMED
    assert _loan(session, "1002881").decision is None


def test_decision_survives_amount_increase_and_reimport(session: Session) -> None:
    """A loan keeps its decision when its amount rises and movements are re-added."""
    account = _account(session)
    _plant_loans(session, account, range(5, 8))
    key = _loan(session, "1002880").entry_key
    record_decision(
        session, entry_key=key, currency_code="EUR", decision=Decision.DISMISSED
    )
    session.query(Transaction).delete()
    session.commit()
    _plant_loans(session, account, range(5, 11), rise=4_000)
    assert _loan(session, "1002880").entry_key == key
    assert _loan(session, "1002880").decision is Decision.DISMISSED
    assert _loan(session, "1002881").decision is None


def test_page_confirms_a_proposal(isolated_profile: Path) -> None:
    """Confirming on the page stores the decision."""
    factory = build_session_factory(f"sqlite:///{isolated_profile / 'profile.db'}")
    with factory() as session:
        _plant(session, _account(session), [PRICE] * 3)
    app = AppTest.from_file(str(PAGE)).run()
    assert not app.exception
    app.button(key=f"recurring_recurring.confirm_EUR_stream co_{PRICE}").click().run()
    assert not app.exception
    with factory() as session:
        assert detect_recurring_charges(session)[0].decision is Decision.CONFIRMED


@pytest.mark.parametrize(
    ("amounts", "expected"),
    [
        ([PRICE] * 3, "2024-01-05, 2024-02-05, 2024-03-05"),
        (
            [PRICE, PRICE, 1_050],
            "- 2024-01-05: 10.00 EUR\n- 2024-02-05: 10.00 EUR\n- 2024-03-05: 10.50 EUR",
        ),
    ],
)
def test_page_lists_every_charge_date_of_a_proposal(
    isolated_profile: Path, amounts: list[int], expected: str
) -> None:
    """A proposal lists all its dates, with amounts only when they differ."""
    factory = build_session_factory(f"sqlite:///{isolated_profile / 'profile.db'}")
    with factory() as session:
        _plant(session, _account(session), amounts)
    app = AppTest.from_file(str(PAGE)).run()
    assert not app.exception
    (dates,) = [e for e in app.expander if e.label == "Charge dates"]
    assert [m.value for m in dates.markdown] == [expected]


def test_page_runs_empty(isolated_profile: Path) -> None:
    """The page renders with no data."""
    app = AppTest.from_file(str(PAGE)).run()
    assert not app.exception


def test_settings_default_to_current_values(session: Session) -> None:
    """Unset thresholds are the original ones."""
    assert load_detection_settings(session) == DetectionSettings(10, 3, 2)


def test_settings_validate_ranges() -> None:
    """Thresholds outside their range are rejected by the domain."""
    for bad in ((-1, 3, 2), (31, 3, 2), (10, 1, 2), (10, 3, 13), (10, 3, 1)):
        with pytest.raises(DetectionSettingsError):
            DetectionSettings(*bad)


def test_settings_round_trip_and_invalid_stored_value(session: Session) -> None:
    """Saved thresholds are returned; a corrupt stored value falls back."""
    save_detection_settings(session, DetectionSettings(5, 4, 3))
    assert load_detection_settings(session) == DetectionSettings(5, 4, 3)
    set_setting(session, "recurring.min_occurrences", "99")
    assert load_detection_settings(session) == DetectionSettings()


def test_min_occurrences_setting_changes_detection() -> None:
    """A higher minimum hides a recurrence; a tighter tolerance splits it."""
    three = _monthly([PRICE] * 3)
    assert detect_recurrences(three, DetectionSettings(min_occurrences=4)) == []
    assert detect_recurrences(three, DetectionSettings(min_occurrences=3))
    spread = _monthly([1_000, 1_050, 1_100])
    assert (
        detect_recurrences(spread, DetectionSettings(amount_tolerance_percent=2)) == []
    )
    pair = [Occurrence(date(2023, 3, 1), PRICE), Occurrence(date(2024, 3, 1), PRICE)]
    assert detect_recurrences(pair, DetectionSettings(min_occurrences_annual=3)) == []


def test_service_uses_stored_settings(session: Session) -> None:
    """The report detects with the profile's thresholds."""
    _plant(session, _account(session), [PRICE] * 3)
    assert len(detect_recurring_charges(session)) == 1
    save_detection_settings(session, DetectionSettings(min_occurrences=4))
    assert detect_recurring_charges(session) == []


def test_pending_proposal_count(session: Session) -> None:
    """Only proposals without a decision count."""
    _plant(session, _account(session), [PRICE] * 3)
    assert pending_proposal_count(session) == 1
    record_decision(
        session,
        entry_key="stream co",
        currency_code="EUR",
        decision=Decision.DISMISSED,
    )
    assert pending_proposal_count(session) == 0


def test_increase_of_confirmed_charge_is_a_notice_until_acknowledged(
    session: Session,
) -> None:
    """A later increase notices once; confirming does not notice an old one."""
    account = _account(session)
    _plant(session, account, [PRICE] * 3)
    record_decision(
        session,
        entry_key="stream co",
        currency_code="EUR",
        decision=Decision.CONFIRMED,
    )
    assert not any(c.increase_notice for c in detect_recurring_charges(session))
    for month in (4, 5, 6):
        _charge(session, account, date(2024, month, 5), 1_200)
    notices = [c for c in detect_recurring_charges(session) if c.increase_notice]
    assert [c.last_increase_amount_minor for c in notices] == [1_200]
    acknowledge_increase(session, notices[0])
    assert not any(c.increase_notice for c in detect_recurring_charges(session))


def test_confirming_acknowledges_existing_increase(session: Session) -> None:
    """An increase already visible when confirming is not a notice."""
    _plant(session, _account(session), [PRICE] * 3 + [1_200] * 3)
    record_decision(
        session,
        entry_key="stream co",
        currency_code="EUR",
        decision=Decision.CONFIRMED,
    )
    assert not any(c.increase_notice for c in detect_recurring_charges(session))


def test_page_shows_notices_and_acknowledges(isolated_profile: Path) -> None:
    """The page shows the proposal and increase notices; Got it clears one."""
    factory = build_session_factory(f"sqlite:///{isolated_profile / 'profile.db'}")
    with factory() as session:
        account = _account(session)
        _plant(session, account, [PRICE] * 3)
        record_decision(
            session,
            entry_key="stream co",
            currency_code="EUR",
            decision=Decision.CONFIRMED,
        )
        for month in (4, 5, 6):
            _charge(session, account, date(2024, month, 5), 1_200)
        for month in (1, 2, 3):
            _charge(session, account, date(2024, month, 9), 700, counterparty="Gym")
    app = AppTest.from_file(str(PAGE)).run()
    assert not app.exception
    texts = [w.value for w in app.warning]
    assert any("went up" in t for t in texts)
    assert any("1 recurring charge(s) detected" in t for t in texts)
    app.button(key=f"recurring_ack_EUR_stream co_{1_200}").click().run()
    assert not any("went up" in w.value for w in app.warning)


def test_home_alert_counts_pending_proposals(isolated_profile: Path) -> None:
    """Home warns about pending proposals and its button opens the page."""
    launcher = PAGE.parents[1] / "launcher.py"
    quiet = AppTest.from_file(str(launcher)).run()
    assert not quiet.warning
    assert not quiet.button
    factory = build_session_factory(f"sqlite:///{isolated_profile / 'profile.db'}")
    with factory() as session:
        _plant(session, _account(session), [PRICE] * 3)
    app = AppTest.from_file(str(launcher)).run()
    assert not app.exception
    assert [w.value for w in app.warning] == [
        "1 recurring charge(s) detected, pending review."
    ]
    [review] = app.button
    assert review.label == "Review recurring charges"
    assert review.proto.type == "primary"
    review.click().run()
    assert not app.exception
    assert [h.value for h in app.header] == ["Recurring charges"]
