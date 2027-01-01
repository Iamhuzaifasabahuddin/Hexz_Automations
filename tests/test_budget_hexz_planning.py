"""Tests for goals, subscriptions, income split and the forecast. Synthetic data only."""
import json
from datetime import date

import pandas as pd
import pytest

import BudgetHexz as bh
from tests.test_budget_hexz_analysis import TODAY, sample_transactions, tx

NOV = pd.Period("2026-11", "M")


def setting(type_, data, id_="s1"):
    return {"id": id_, "date": None, "time": "Unknown", "type": type_, "category": data.get("name", ""),
            "amount": 0.0, "month": "Unknown", "description": json.dumps(data)}


def frame(*rows):
    return bh.prepare_frame(list(rows))


def find(commitments, name):
    return next(c for c in commitments if c["name"] == name)


# --- saved settings ---
def test_settings_never_reach_the_transactions():
    rows = sample_transactions()
    mixed = rows + [setting(bh.GOAL_TYPE, {"name": "Umrah", "tag": "Umrah", "target": 5}),
                    {**setting(bh.GOAL_TYPE, {}), "description": "{broken"}]
    transactions, settings = bh.separate_settings(mixed)
    assert transactions == rows
    assert [g["name"] for g in settings[bh.GOAL_TYPE]] == ["Umrah"]
    assert settings[bh.GOAL_TYPE][0]["page_id"] == "s1"


@pytest.mark.parametrize("shares,ok", [
    ((40, 30, 10, 10, 10), True), ((35, 30, 15, 15, 5), True),
    ((40, 30, 10, 10, 9), False), ((50, 30, 10, 20, -10), False)])
def test_split_must_total_100(shares, ok):
    shares = dict(zip(bh.BUDGET_ALLOCATIONS, shares))
    assert bh.valid_shares(shares) is ok
    split = bh.read_split([{"shares": shares, "base": "income", "page_id": "p"}])
    assert split["page_id"] == "p"  # an invalid row is overwritten, not duplicated
    assert split["base"] == ("income" if ok else "salary")
    assert sum(split["allocations"].values()) == pytest.approx(1)


def test_split_base_and_income_sources():
    df = frame(tx("2026-11-01", "Income", "Salary", 100), tx("2026-11-02", "Income", "Freelance", 300),
               tx("2026-10-02", "Income", "Freelance", 200))
    nov = df[df["period"] == NOV]
    assert bh.split_base_amount(nov, "salary") == 100
    assert bh.split_base_amount(nov, "income") == 400
    sources = bh.income_by_source(df, NOV).set_index("Source")
    assert sources.loc["Freelance", "Share"] == 0.75 and sources.loc["Freelance", "3-month average"] == 200


# --- subscriptions ---
def test_due_dates_keep_the_31st_and_cross_years():
    got = bh.due_dates(date(2026, 12, 31), "Monthly", date(2027, 1, 1), date(2027, 4, 30))
    assert got == [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30)]
    assert bh.due_dates(date(2024, 2, 29), "Yearly", date(2025, 1, 1), date(2025, 12, 31)) == [date(2025, 2, 28)]
    assert bh.due_dates(date(2026, 1, 1), "Irregular", date(2026, 1, 1), date(2027, 1, 1)) == []


def test_kinds_separate_subscriptions_bills_and_groceries():
    groceries = [tx(f"2026-{m:02d}-{d}", "Expense", "Food & Dining", 3000, "Weekly shop")
                 for m in range(6, 12) for d in ("07", "14")]
    items = bh.build_commitments(frame(*sample_transactions(), *groceries), today=TODAY)
    assert find(items, "Netflix")["kind"] == bh.KIND_SUBSCRIPTION
    assert find(items, "Flat rent")["kind"] == bh.KIND_BILL
    assert find(items, "Weekly shop")["kind"] == bh.KIND_HABIT
    assert "Weekly shop" not in [c["name"] for c in bh.active_commitments(items)]


def test_price_rise_is_still_recurring_and_reported():
    rows = [tx(f"2026-{m:02d}-05", "Expense", "Entertainment", 1000 if m < 10 else 2000, "Netflix")
            for m in range(5, 12)]
    netflix = find(bh.build_commitments(frame(*rows), today=TODAY), "Netflix")
    assert (netflix["previous"], netflix["amount"], netflix["yearly"]) == (1000, 2000, 24000)


def test_price_notice_expires_and_ignores_bills_that_always_vary():
    steady = [tx(f"2026-{m:02d}-05", "Expense", "Entertainment", 1000 if m < 6 else 2000, "Netflix")
              for m in range(2, 12)]
    varying = [tx(f"2026-{m:02d}-08", "Expense", "Bills & Utilities", 4000 + 150 * (m % 3), "Gas") for m in range(2, 12)]
    items = bh.build_commitments(frame(*steady, *varying), today=TODAY)
    assert find(items, "Netflix")["previous"] is None and find(items, "Gas")["previous"] is None


def test_quarterly_and_yearly_costs():
    rows = [tx(d, "Expense", "Healthcare", 9000, "Checkup plan") for d in ("2026-04-10", "2026-07-10", "2026-10-10")]
    rows += [tx(d, "Expense", "Other", 5000, "Domain renewal") for d in ("2025-03-01", "2026-03-01")]
    items = bh.build_commitments(frame(*rows), today=TODAY)
    assert (find(items, "Checkup plan")["cycle"], find(items, "Checkup plan")["yearly"]) == ("Quarterly", 36000)
    domain = find(items, "Domain renewal")
    assert (domain["cycle"], domain["yearly"], domain["next_due"]) == ("Yearly", 5000, date(2027, 3, 1))


def test_saved_subscription_replaces_the_detected_one():
    df = frame(*sample_transactions())
    saved = {"name": "Netflix", "category": "Entertainment", "kind": "Subscription", "cycle": "Monthly",
             "amount": 1500, "anchor": "2026-12-05", "state": "active", "page_id": "p1", "updated": "2026-11-10"}
    items = bh.build_commitments(df, [saved], today=TODAY)
    assert [c["page_id"] for c in items if c["name"] == "Netflix"] == ["p1"]
    cancelled = bh.build_commitments(df, [{**saved, "state": "cancelled", "cancelled_on": "2026-10-20"}], today=TODAY)
    assert find(cancelled, "Netflix")["charged_after_cancel"]  # logged again on 5 Nov
    assert "Netflix" not in [c["name"] for c in bh.active_commitments(cancelled)]


def test_unlogged_charge_is_due_and_logged_one_is_not():
    rows = [tx(f"2026-{m:02d}-05", "Expense", "Entertainment", 1500, "Netflix") for m in range(7, 11)]
    month = (date(2026, 11, 1), date(2026, 11, 30))
    due = bh.charges_due(bh.build_commitments(frame(*rows), today=TODAY), *month)
    assert [(d, i["name"]) for d, i in due] == [(date(2026, 11, 5), "Netflix")]
    rows.append(tx("2026-11-04", "Expense", "Entertainment", 1500, "Netflix"))
    assert bh.charges_due(bh.build_commitments(frame(*rows), today=TODAY), *month) == []


# --- forecast and left to spend ---
def test_early_rent_does_not_explode_the_forecast():
    df = frame(*[r for r in sample_transactions() if not (r["date"] or "").startswith("2026-11")],
               tx("2026-11-02", "Expense", "Rent", 60000, "Flat rent"))
    fc = bh.forecast_period(df, NOV, today=date(2026, 11, 2))
    assert 61500 < fc["projected"] < 75000  # straight-line would say 900,000
    assert fc["still_due"] == 1500  # Netflix on the 5th


def test_bucket_projection_leaves_savings_alone():
    df = frame(*sample_transactions())
    actuals = bh.compute_bucket_actuals(df[df["period"] == NOV])
    projected = bh.project_buckets(df, NOV, actuals, bh.build_commitments(df, today=TODAY), today=TODAY)
    assert projected["Savings"] == 20000 and projected["Pro Investments"] == 10000
    assert projected["Bills & Rent"] > float(actuals["Bills & Rent"])


def test_left_to_spend_adds_up():
    df = frame(*sample_transactions())
    items = bh.build_commitments(df, today=TODAY)
    plan = bh.left_to_spend(df, NOV, items, bh.BUDGET_ALLOCATIONS, today=TODAY)
    # 200,000 income; 110,100 spent; 30,000 moved; split wants 40,000 moved, so 10,000 is held back
    assert plan["to_move"] == 10000 and plan["left"] == 200000 - 110100 - 30000 - 10000
    assert plan["days"] == 16 and not plan["income_is_usual"]
    assert bh.left_to_spend(df, NOV - 1, items, bh.BUDGET_ALLOCATIONS, today=TODAY) is None
    december = bh.left_to_spend(df, NOV + 1, items, bh.BUDGET_ALLOCATIONS, today=date(2026, 12, 1))
    assert december["income_is_usual"] and december["income"] == 200000 and december["due"] == 61500


@pytest.mark.parametrize("base", ["salary", "income"])
def test_still_to_save_matches_the_budget_page(base):
    rows = [tx("2026-11-01", "Income", "Salary", 200000), tx("2026-11-02", "Income", "Freelance", 50000),
            tx("2026-11-03", "Expense", "Savings", 15000), tx("2026-11-03", "Expense", "Stocks", 40000),
            tx("2026-11-04", "Savings Debit", "Travel", 5000)]
    df = frame(*rows)
    plan = bh.left_to_spend(df, NOV, [], bh.BUDGET_ALLOCATIONS, today=TODAY, base=base)
    # Extra investing must not hide the savings shortfall: only 10,000 net is saved.
    assert plan["to_move"] == (20000 if base == "salary" else 25000) - 10000


# --- goals ---
def goal(**extra):
    return {"name": "Umrah", "tag": "Umrah", "target": 120000, "opening": 30000, "deadline": None, **extra}


def test_goal_balance_comes_from_tagged_rows():
    df = frame(tx("2026-09-01", "Expense", "Savings", 20000, "[Umrah]"),
               tx("2026-10-01", "Expense", "Savings", 20000, "bonus [umrah]"),
               tx("2026-10-05", "Expense", "Savings", 99000), tx("2026-10-06", "Expense", "Shopping", 500, "[Umrah]"),
               tx("2026-10-09", "Savings Debit", "Travel", 10000, "[Umrah]"))
    p = bh.goal_progress(goal(), df, today=TODAY)
    assert (p["saved"], p["remaining"], p["status"]) == (60000, 60000, "in progress")
    assert p["pace"] == 15000  # 20,000 in September, 10,000 net in October


@pytest.mark.parametrize("day", [1, 2, 4, 28])
def test_steady_saving_gives_the_same_pace_on_any_day(day):
    rows = [tx(f"2026-{m:02d}-03", "Expense", "Savings", 20000, "[Umrah]") for m in range(8, 13)]
    rows += [tx("2027-01-03", "Expense", "Savings", 20000, "[Umrah]")] if day >= 3 else []
    assert bh.goal_progress(goal(target=900000), frame(*rows), today=date(2027, 1, day))["pace"] == 20000


def test_new_goal_uses_this_month():
    df = frame(tx("2026-11-10", "Expense", "Savings", 8000, "[Umrah]"))
    assert bh.goal_progress(goal(), df, today=TODAY)["pace"] == 8000


@pytest.mark.parametrize("extra,status", [
    ({"deadline": "2027-11-15"}, "on track"), ({"deadline": "2026-12-31"}, "behind"),
    ({"deadline": "2026-11-01"}, "overdue"), ({"target": 40000}, "done")])
def test_goal_status(extra, status):
    df = frame(tx("2026-10-16", "Expense", "Savings", 15000, "[Umrah]"))
    assert bh.goal_progress(goal(**extra), df, today=TODAY)["status"] == status


def test_empty_data():
    df = frame()
    assert bh.build_commitments(df, today=TODAY) == []
    assert bh.forecast_period(df, NOV, today=TODAY)["projected"] == 0
    assert bh.left_to_spend(df, NOV, [], bh.BUDGET_ALLOCATIONS, today=TODAY) is None
    assert bh.goal_progress(goal(opening=0), df, today=TODAY)["status"] == "not started"
    assert bh.income_by_source(df, NOV).empty


# --- Notion payload ---
def test_save_setting_payload(monkeypatch):
    calls = []

    class Pages:
        def create(self, **kw): calls.append(("create", kw))
        def update(self, page_id, **kw): calls.append((page_id, kw))

    service = bh.NotionService.__new__(bh.NotionService)
    service.client, service.datasource_id = type("C", (), {"pages": Pages()})(), "ds"
    data = {"name": "x" * 4000}
    assert service.save_setting(bh.GOAL_TYPE, "Big", data) and service.save_setting(bh.GOAL_TYPE, "Big", data, "p9")
    assert [c[0] for c in calls] == ["create", "p9"]
    props = calls[0][1]["properties"]
    parts = [s["text"]["content"] for s in props["Description"]["rich_text"]]
    assert max(map(len, parts)) <= 2000 and json.loads("".join(parts)) == data
    assert "Month" not in props and "Amount" not in props  # invisible to the monthly email
