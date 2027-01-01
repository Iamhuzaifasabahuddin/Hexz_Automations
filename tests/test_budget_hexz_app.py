"""Every page of BudgetHexz renders, and saving works, against a fake Notion."""
import json
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import BudgetHexz as bh

APP = str(Path(__file__).with_name("budget_hexz_app.py"))


def run(**state):
    at = AppTest.from_file(APP, default_timeout=60)
    for key, value in state.items():
        at.session_state[key] = value
    return check(at.run())


def check(at):
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]
    assert not [w.value for w in at.warning if "Session State API" in w.value]
    return at


def text(at):
    return " ".join(x.value for x in [*at.markdown, *at.caption, *at.info, *at.warning, *at.subheader])


def saved(at, type_):
    return [json.loads(r["description"]) for r in at.session_state["fake_rows"] if r["type"] == type_]


@pytest.mark.parametrize("page", list(bh.PAGES))
@pytest.mark.parametrize("state", [
    {}, {"fake_rows": []}, {"fake_now": "2027-01-01 09:00"}, {"global_period": pd.Period("2025-11", "M")}],
    ids=["november", "no data", "new month", "old month"])
def test_page_renders(page, state):
    run(page=page, **state)


@pytest.mark.parametrize("view", bh.ANALYSIS_VIEWS)
def test_analysis_views(view):
    run(page="Analysis", analysis_view=view)


def test_overview_content():
    at = run()
    assert "unusual charge" in text(at) and "recurring charge" in text(at)
    assert "Left to spend this month" in [m.label for m in at.metric]
    fresh = run(fake_now="2026-12-01 09:00")
    assert "Nothing logged in December 2026 yet" in text(fresh)


def test_notion_failure_stops_before_showing_zeros():
    at = run(fake_offline=True)
    assert not at.metric and at.button[0].label == "Try again"


def test_filters_survive_changing_page():
    at = run(page="Transactions")
    at.text_input(key="tx_query").set_value("netflix").run()
    at.radio(key="page").set_value("Goals").run()
    check(at.radio(key="page").set_value("Transactions").run())
    assert at.text_input(key="tx_query").value == "netflix"


def button(at, label, nth=0):
    return [b for b in at.button if b.label == label][nth]


def field(items, label):
    return next(i for i in items if i.label == label)


def test_goal_lifecycle():
    at = run(page="Goals")
    field(at.text_input, "Name").set_value("Umrah [2027]")
    field(at.number_input, "Target (PKR)").set_value(300000.0)
    check(button(at, "Save goal").click().run())
    assert [g["tag"] for g in saved(at, bh.GOAL_TYPE)] == ["Umrah 2027"]

    field(at.number_input, "Amount (PKR)").set_value(25000)
    check(button(at, "Add").click().run())
    assert at.session_state["fake_rows"][-1]["description"] == "[Umrah 2027]"
    assert "PKR 25.0k" in [m.value for m in at.metric]

    # index 0 is the New goal form, 1 edits the existing goal; a rename keeps the tag and money
    [i for i in at.text_input if i.label == "Name"][1].set_value("Hajj")
    check(button(at, "Save goal", 1).click().run())
    goals = saved(at, bh.GOAL_TYPE)
    assert [(g["name"], g["tag"]) for g in goals] == [("Hajj", "Umrah 2027")]
    assert "PKR 25.0k" in [m.value for m in at.metric]


def test_split_saves_only_at_100():
    at = run(page="Budget")
    field(at.number_input, "Savings (%)").set_value(25)
    check(button(at, "Save split").click().run())
    assert "add up to 115%" in text(at) and not saved(at, bh.SPLIT_TYPE)
    field(at.number_input, "Daily Life (%)").set_value(15)
    check(button(at, "Save split").click().run())
    assert saved(at, bh.SPLIT_TYPE)[0]["shares"]["Savings"] == 25
    assert "Savings** · 25%" in text(at)


def test_cancel_and_restore_subscription():
    at = run(page="Subscriptions")
    key = next(b.key for b in at.button if (b.key or "").startswith("cancel_") and "netflix" in b.key)
    check(at.button(key=key).click().run())
    assert saved(at, bh.SUBSCRIPTION_TYPE)[0]["state"] == "cancelled"
    check(button(at, "Restore").click().run())
    subs = saved(at, bh.SUBSCRIPTION_TYPE)
    assert len(subs) == 1 and subs[0]["state"] == "active"


def test_salary_edit_survives_changing_page():
    at = run(page="Budget")
    label = "Income to split (PKR) · salary only"
    field(at.number_input, label).set_value(150000.0)
    check(at.run())
    check(at.radio(key="page").set_value("Goals").run())
    check(at.radio(key="page").set_value("Budget").run())
    assert field(at.number_input, label).value == 150000


def test_new_salary_refreshes_the_split_amount():
    at = run(page="Budget")
    label = "Income to split (PKR) · salary only"
    assert field(at.number_input, label).value == 200000
    rows = at.session_state["fake_rows"]
    at.session_state["fake_rows"] = rows + [{**rows[0], "id": "extra", "date": "2026-11-14",
                                             "month": "November 2026", "amount": 50000.0}]
    check(at.run())
    assert field(at.number_input, label).value == 250000
