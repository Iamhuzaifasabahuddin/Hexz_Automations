"""BudgetHexz with a fake login and an in-memory Notion, for tests and local previews.

    streamlit run tests/budget_hexz_app.py

Nothing here talks to the real Notion database.
"""
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytz
import streamlit as st

import BudgetHexz as bh
from tests.test_budget_hexz_analysis import sample_transactions


class FakeAuth:
    def is_authenticated(self):
        st.session_state.setdefault("name", "Test")
        return True

    def logout(self):
        pass


class FakeNotion:
    @property
    def rows(self):
        return st.session_state.setdefault("fake_rows", sample_transactions())

    def get_transactions(self, month=None):
        return None if st.session_state.get("fake_offline") else list(self.rows)

    def _add(self, type_, category, amount, description, day=None, page_id=None):
        row = {"id": page_id or f"new-{len(self.rows)}", "date": day.isoformat() if day else None, "time": "",
               "type": type_, "category": category, "amount": float(amount),
               "month": day.strftime("%B %Y") if day else "Unknown", "description": description}
        st.session_state["fake_rows"] = [r for r in self.rows if r["id"] != row["id"]] + [row]
        return True

    def save_transaction(self, type_, category, day, _time, amount, description):
        return self._add(type_, category, amount, description, day)

    def save_setting(self, type_, name, data, page_id=None):
        return self._add(type_, name, 0, json.dumps(data), page_id=page_id)

    def delete_transaction(self, id_):
        st.session_state["fake_rows"] = [r for r in self.rows if r["id"] != id_]
        return True


bh.CookieAuth = FakeAuth
bh.NotionService = FakeNotion
fake_now = st.session_state.get("fake_now", "2026-11-15 12:00")
bh.pkt_now = lambda: pytz.timezone(bh.PKT_TZ_NAME).localize(datetime.fromisoformat(fake_now))
bh.main()
