"""Neutral seed loading.

Installs the repository's default categories, cost centers and seed rules into
a profile database. Categories and cost centers are inserted by translation
key and never overwrite user-customised names. Each default key is installed
once: a profile setting records it, so a default item the owner deleted never
comes back, while a key added in a later release still reaches older profiles.
A key whose row already exists counts as seeded. Rule seeding is a first-run
action: seed rules are installed once, and a profile setting records
that they were seeded, so deleted or edited seed rules never come back, even
after every rule is deleted. A profile that already has rules counts as seeded.
Restoring the default rules later would be a separate, explicit feature.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from fiskal.db.models import Category, CostCenter, Rule
from fiskal.domain.enums import RuleMatchMode, RuleOrigin
from fiskal.domain.rule_matching import validate_pattern
from fiskal.domain.seed import DEFAULT_CATEGORIES, DEFAULT_COST_CENTERS, DEFAULT_RULES
from fiskal.profile_settings import get_setting, set_setting

RULES_SEEDED_KEY = "rules_seeded"
CATEGORY_SEEDED_PREFIX = "category_seeded:"
COST_CENTER_SEEDED_PREFIX = "cost_center_seeded:"


@dataclass(frozen=True)
class SeedResult:
    """How many rows a seeding run created."""

    categories_created: int
    cost_centers_created: int
    rules_created: int


def seed_neutral_data(session: Session) -> SeedResult:
    """Install default categories, cost centers and, on first run, seed rules.

    Categories and cost centers are matched by translation key, installed once
    per key and existing rows are never modified. Seed rules are installed only
    once per profile: never after the seeded marker is recorded, and never when
    the profile already has rules (seed or user, active or not).
    """
    categories_created = _seed_categories(session)
    cost_centers_created = _seed_cost_centers(session)
    session.flush()
    rules_created = _seed_rules(session)
    session.commit()
    return SeedResult(
        categories_created=categories_created,
        cost_centers_created=cost_centers_created,
        rules_created=rules_created,
    )


def _seed_categories(session: Session) -> int:
    created = 0
    for seed_category in DEFAULT_CATEGORIES:
        marker = CATEGORY_SEEDED_PREFIX + seed_category.key
        if get_setting(session, marker) is not None:
            continue
        existing = session.execute(
            select(Category).where(Category.name_key == seed_category.key)
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                Category(
                    name_key=seed_category.key,
                    kind=seed_category.kind,
                    nature=seed_category.nature,
                    income_source=seed_category.income_source,
                    is_active=True,
                )
            )
            created += 1
        set_setting(session, marker, "1")
    return created


def _seed_cost_centers(session: Session) -> int:
    created = 0
    for seed_cost_center in DEFAULT_COST_CENTERS:
        marker = COST_CENTER_SEEDED_PREFIX + seed_cost_center.key
        if get_setting(session, marker) is not None:
            continue
        existing = session.execute(
            select(CostCenter).where(CostCenter.name_key == seed_cost_center.key)
        ).scalar_one_or_none()
        if existing is None:
            session.add(CostCenter(name_key=seed_cost_center.key, is_active=True))
            created += 1
        set_setting(session, marker, "1")
    return created


def _seed_rules(session: Session) -> int:
    if get_setting(session, RULES_SEEDED_KEY) is not None:
        return 0
    if session.execute(select(Rule.id).limit(1)).first() is not None:
        set_setting(session, RULES_SEEDED_KEY, "1")
        return 0
    categories = {
        category.name_key: category
        for category in session.execute(select(Category)).scalars()
    }
    cost_centers = {
        cost_center.name_key: cost_center
        for cost_center in session.execute(select(CostCenter)).scalars()
    }
    created = 0
    for seed_rule in DEFAULT_RULES:
        category = categories.get(seed_rule.category_key)
        if category is None:
            continue
        cost_center_id = (
            cost_centers[seed_rule.cost_center_key].id
            if seed_rule.cost_center_key is not None
            else None
        )
        validate_pattern(RuleMatchMode(seed_rule.mode), seed_rule.pattern)
        session.add(
            Rule(
                priority=seed_rule.priority,
                mode=seed_rule.mode,
                pattern=seed_rule.pattern,
                amount_min_minor=seed_rule.amount_min_minor,
                amount_max_minor=seed_rule.amount_max_minor,
                transaction_type=seed_rule.transaction_type,
                category_id=category.id,
                cost_center_id=cost_center_id,
                is_active=True,
                origin=RuleOrigin.SEED.value,
            )
        )
        created += 1
    set_setting(session, RULES_SEEDED_KEY, "1")
    return created
