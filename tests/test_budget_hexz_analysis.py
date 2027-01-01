"""Tests for the BudgetHexz analysis layer + an app smoke test.

Synthetic data only. Notion and the cookie login are replaced by fakes, so the
real Notion database is never touched.
"""
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

import BudgetHexz as bh

TODAY = date(2026, 11, 15)


def tx(day, type_, category, amount, description="", time="10:00 AM", i=[0]):
    i[0] += 1
    d = pd.Timestamp(day)
    return {"id": f"id-{i[0]}", "date": d.date().isoformat(), "time": time, "type": type_,
            "category": category, "amount": float(amount), "month": d.strftime("%B %Y"),
            "description": description}


def sample_transactions():
    rows = []
    for m in range(1, 12):  # Jan..Nov 2026
        rows += [
            tx(f"2026-{m:02d}-01", "Income", "Salary", 200000),
            tx(f"2026-{m:02d}-02", "Expense", "Rent", 60000, "Flat rent"),
            tx(f"2026-{m:02d}-05", "Expense", "Entertainment", 1500, "Netflix"),
            tx(f"2026-{m:02d}-06", "Expense", "Food & Dining", 4000 + 100 * m, "Groceries"),
            tx(f"2026-{m:02d}-12", "Expense", "Food & Dining", 3500, "Groceries"),
            tx(f"2026-{m:02d}-03", "Expense", "Savings", 20000),
            tx(f"2026-{m:02d}-04", "Expense", "Stocks", 10000),
        ]
    rows.append(tx("2026-11-10", "Expense", "Food & Dining", 40000, "Wedding dinner"))
    rows.append(tx("2026-10-20", "Savings Debit", "Electronics", 5000, "Headphones"))
    rows.append(tx("2025-11-06", "Expense", "Food & Dining", 3000, "Groceries"))
    undated = tx("2026-09-09", "Expense", "Other", 700, "cash")
    undated["date"] = None
    rows.append(undated)
    return rows


@pytest.fixture
def df():
    return bh.prepare_frame(sample_transactions())


def test_prepare_frame_handles_empty_and_undated(df):
    empty = bh.prepare_frame([])
    assert empty.empty and "period" in empty.columns
    undated = df[df["description"] == "cash"].iloc[0]
    assert pd.isna(undated["dt"]) and undated["period"] == pd.Period("2026-09", "M")
    assert not df.loc[df["category"].isin(["Savings", "Stocks"]), "is_spend"].any()


def test_monthly_cashflow_sorted_and_gap_filled(df):
    cash = bh.monthly_cashflow(df)
    assert list(cash.index) == list(pd.period_range("2025-11", "2026-11", freq="M"))
    assert cash.loc[pd.Period("2026-03", "M"), "income"] == 200000
    assert pd.isna(cash.loc[pd.Period("2025-12", "M"), "savings_rate"])  # no income -> no rate
    oct_ = cash.loc[pd.Period("2026-10", "M")]
    assert oct_["savings_rate"] == pytest.approx((20000 - 5000) / 200000)
    assert oct_["living"] == 60000 + 1500 + 5000 + 3500


def test_category_movers(df):
    movers = bh.category_movers(df, pd.Period("2026-11", "M"))
    assert movers.iloc[0]["Category"] == "Food & Dining"
    assert movers.iloc[0]["Change"] == pytest.approx(40000 + 100)


def test_detect_recurring_finds_rent_and_netflix(df):
    rec = bh.detect_recurring(df, today=TODAY)
    names = set(rec["Name"])
    assert {"Flat rent", "Netflix"} <= names
    rent = rec[rec["Name"] == "Flat rent"].iloc[0]
    assert rent["Yearly cost"] == pytest.approx(720000) and rent["Active"]
    assert "Wedding dinner" not in names


def test_detect_anomalies_flags_only_the_spike(df):
    anomalies = bh.detect_anomalies(df)
    assert list(anomalies["description"]) == ["Wedding dinner"]
    assert anomalies.iloc[0]["times_typical"] > 5


def test_forecast_current_month(df):
    fc = bh.forecast_period(df, pd.Period("2026-11", "M"), today=TODAY)
    assert fc["is_current_month"] and fc["days_elapsed"] == 15
    # Rent and Netflix (61,500) are paid and must not be extrapolated. Day-to-day so far is
    # 48,600; the second half runs at the mean of this month's rate (97,200) and a typical 8,633.33.
    typical = (8300 + 700 + 8400 + 8500 - 0) / 3
    assert fc["projected"] == pytest.approx(61500 + 48600 + 0.5 * (97200 + typical) / 2, abs=0.01)
    assert fc["still_due"] == 0
    assert fc["baseline_months"] == 3 and fc["daily_allowance"] == 0  # already over the average
    past = bh.forecast_period(df, pd.Period("2026-05", "M"), today=TODAY)
    assert past["projected"] == past["spent"] and not past["is_current_month"]


def test_sankey_balances(df):
    flows = bh.sankey_flows(df[df["period"] == pd.Period("2026-11", "M")])
    hub = flows["labels"].index("Income")
    into = sum(v for t, v in zip(flows["target"], flows["value"]) if t == hub)
    out = sum(v for s, v in zip(flows["source"], flows["value"]) if s == hub)
    assert into == pytest.approx(out)


def test_insights_and_empty_inputs(df):
    insights = bh.build_insights(df, pd.Period("2026-11", "M"), today=TODAY)
    text = " ".join(t for _, t in insights)
    assert "unusual" in text and "recurring" in text
    empty = bh.prepare_frame([])
    assert bh.build_insights(empty, pd.Period("2026-11", "M")) == []
    assert bh.detect_recurring(empty).empty and bh.detect_anomalies(empty).empty
    assert bh.weekday_heatmap(empty).empty and bh.category_monthly(empty).empty
