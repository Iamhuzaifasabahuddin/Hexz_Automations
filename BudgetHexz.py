import calendar
import hashlib
import time
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import extra_streamlit_components as stx
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import pytz
import streamlit as st
from notion_client import Client


def setup_page():
    """Configure Streamlit page settings"""
    st.set_page_config(
        page_title="Hexz Personal Budget Tracker",
        page_icon="💰",
        layout="wide",
        initial_sidebar_state="collapsed"
    )

    st.markdown("""
    <style>
        #MainMenu {visibility: hidden;}
        header {visibility: hidden;}
        .block-container {padding-top: 1.5rem; max-width: 1280px;}
        [data-testid="stMetricValue"] {font-size: 1.35rem; font-variant-numeric: tabular-nums;}
        [data-testid="stMetricLabel"] p {font-size: 0.85rem; opacity: 0.8;}
        .stTabs [data-baseweb="tab-list"] {gap: 0.25rem;}
        h1 {font-size: 1.8rem !important; padding-bottom: 0 !important;}
    </style>
    """, unsafe_allow_html=True)


def hash_password(password):
    """Hash password using SHA256"""
    return hashlib.sha256(password.encode()).hexdigest()


class CookieAuth:
    """Handle cookie-based passwordless authentication with password fallback"""

    def __init__(self):
        self.cookie_manager = stx.CookieManager()
        self.cookie_name = st.secrets.get("cookie_name", "hexz_budget_cookie")
        self.cookie_key = st.secrets.get("cookie_key", "secret_key")
        self.expiry_days = int(st.secrets.get("cookie_expiry_days", 30))
        self.username = st.secrets.get("auth_username_hexz", "hexz")
        self.user_name = st.secrets.get("auth_name_hexz", "Hexz User")
        self.password_hash = st.secrets.get("auth_password_hexz", "")

    def generate_token(self):
        """Generate a secure token"""
        timestamp = datetime.now().isoformat()
        data = f"{self.username}:{self.cookie_key}:{timestamp}"
        return hashlib.sha256(data.encode()).hexdigest()

    def verify_token(self, token):
        """Verify if token is valid"""
        return len(token) == 64 and token.isalnum()

    def verify_password(self, password):
        """Verify password against hash"""
        return hash_password(password) == self.password_hash

    def set_auth_cookie(self):
        """Set authentication cookie"""
        token = self.generate_token()
        expiry = datetime.now() + timedelta(days=self.expiry_days)

        self.cookie_manager.set(
            self.cookie_name,
            token,
            expires_at=expiry
        )

        st.session_state.authentication_status = True
        st.session_state.username = self.username
        st.session_state.name = self.user_name

    def check_cookie(self):
        """Check if valid cookie exists"""
        cookies = self.cookie_manager.get_all()

        if self.cookie_name in cookies:
            token = cookies[self.cookie_name]

            if self.verify_token(token):
                st.session_state.authentication_status = True
                st.session_state.username = self.username
                st.session_state.name = self.user_name
                return True

        return False

    def is_authenticated(self):
        """Check if user is authenticated"""
        if st.session_state.get('authentication_status') is False:
            return False

        if st.session_state.get('authentication_status') is True:
            return True
        return self.check_cookie()

    def logout(self):
        """Clear authentication"""
        self.cookie_manager.delete(self.cookie_name)
        st.session_state.authentication_status = False
        st.session_state.username = None
        st.session_state.name = None


def login_page(auth):
    """Display login page"""
    st.title("🔑 Hexz Budget Tracker Login")

    with st.form("login_form"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submit = st.form_submit_button("Login")

        if submit:
            if username == auth.username and auth.verify_password(password):
                auth.set_auth_cookie()
                st.success("✅ Login successful!")
                time.sleep(0.5)
                st.rerun()
            else:
                st.error("❌ Invalid username or password")


EXPENSE_CATEGORIES = [
    "Rent", "Bills & Utilities", "Food & Dining", "Transportation", "Shopping",
    "Entertainment", "Healthcare", "Education", "Savings", "Physical Investments",
    "Stocks", "Mutual Funds", "Other"
]

INCOME_CATEGORIES = [
    "Salary", "Freelance", "Bonus", "Investment", "Gift", "Other"
]

SAVINGS_DEBIT_CATEGORIES = [
    "Shopping", "Food & Dining", "Transportation", "Entertainment",
    "Healthcare", "Education", "Travel", "Electronics", "Clothing", "Other"
]

MONTHS = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December"
]

# ---------- Budget Allocation Plan ----------
# Share of monthly salary assigned to each bucket
BUDGET_ALLOCATIONS = {
    "Bills & Rent": 0.40,
    "Daily Life": 0.30,
    "Pro Investments": 0.10,
    "Savings": 0.10,
    "Others": 0.10,
}

# Which spending categories count toward each bucket
BUCKET_CATEGORIES = {
    "Bills & Rent": ["Rent", "Bills & Utilities", "Food & Dining"],
    "Daily Life": [
        "Transportation", "Shopping", "Entertainment",
        "Healthcare", "Education",
    ],
    "Pro Investments": ["Physical Investments", "Stocks", "Mutual Funds"],
    "Savings": ["Savings"],
    "Others": ["Other"],
}

BUCKET_EMOJIS = {
    "Bills & Rent": "🏠",
    "Daily Life": "🛒",
    "Pro Investments": "📈",
    "Savings": "💳",
    "Others": "📦",
}


# ---------------------------------------------------------------------------
# Self-contained finance core (no cross-file imports so each tracker runs standalone
# on Streamlit Cloud as a single file).
# Why Decimal: Python float cannot represent currency exactly (0.1 + 0.2 != 0.3)
# and drifts over hundreds of transactions. All money is coerced via to_currency()
# at ingestion, all arithmetic happens in Decimal, float/str only at display.
# ---------------------------------------------------------------------------
PKT_TZ_NAME = "Asia/Karachi"
CENT = Decimal("0.01")
DEFAULT_SAVINGS_RATE_TARGET = 0.20


def to_currency(value) -> Decimal:
    """Convert to Decimal rounded to 2 places (ROUND_HALF_UP).

    Why it matters: float stores numbers in binary, so sums of float amounts
    drift by paisa. Converting via str() + quantize keeps totals exact.
    None/empty/invalid -> Decimal("0.00") so one bad row never poisons a month.
    """
    if value is None:
        return Decimal("0.00")
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, bool):
        dec = Decimal(int(value))
    elif isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, float):
        dec = Decimal(str(value))
    elif isinstance(value, str):
        text = value.strip().replace(",", "").replace("PKR", "").strip()
        if not text:
            return Decimal("0.00")
        try:
            dec = Decimal(text)
        except InvalidOperation:
            return Decimal("0.00")
    else:
        try:
            dec = Decimal(str(value))
        except (InvalidOperation, ValueError):
            return Decimal("0.00")
    if not dec.is_finite():
        return Decimal("0.00")
    return dec.quantize(CENT, rounding=ROUND_HALF_UP)


def _to_float(value, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        if isinstance(value, Decimal):
            return float(value)
        if isinstance(value, float) and pd.isna(value):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def safe_ratio(numerator, denominator) -> float:
    """Guarded division: numerator/denominator, 0.0 on zero/negative/missing denom.

    Why it matters: denominators (income, salary, target, prior-month spend)
    come from user data and are routinely zero. One helper avoids scattered
    inline ternaries that inevitably miss a spot (ZeroDivisionError / inf%).
    """
    denom = _to_float(denominator, default=0.0)
    if denom is None or denom <= 0:
        return 0.0
    num = _to_float(numerator, default=0.0)
    if num is None or pd.isna(num):
        return 0.0
    return num / denom


def _series_decimal_sum(series) -> Decimal:
    if series is None or len(series) == 0:
        return Decimal("0.00")
    total = Decimal("0.00")
    for v in series.tolist():
        try:
            if v is None:
                continue
            if isinstance(v, float) and pd.isna(v):
                continue
            if v is pd.NA:
                continue
        except Exception:
            pass
        total += to_currency(v)
    return total.quantize(CENT, rounding=ROUND_HALF_UP)


def format_pkr(value) -> str:
    return f"PKR {to_currency(value):,.2f}"


def compute_bucket_actuals(df):
    """Actual spend per bucket in Decimal; empty/missing cols -> zeros (no crash)."""
    result = {name: Decimal("0.00") for name in BUCKET_CATEGORIES}
    if df is None or len(df) == 0:
        return result
    if "type" not in df.columns or "category" not in df.columns or "amount" not in df.columns:
        return result
    for bucket, cats in BUCKET_CATEGORIES.items():
        try:
            mask = (df["type"] == "Expense") & (df["category"].isin(list(cats)))
            result[bucket] = _series_decimal_sum(df.loc[mask, "amount"])
        except Exception:
            result[bucket] = Decimal("0.00")
    try:
        gross = result.get("Savings", Decimal("0.00"))
        debits = _series_decimal_sum(df.loc[df["type"] == "Savings Debit", "amount"])
        result["Savings"] = (to_currency(gross) - to_currency(debits)).quantize(
            CENT, rounding=ROUND_HALF_UP)
    except Exception:
        pass
    return result


def build_allocation_frame(salary, actuals):
    """Allocation summary; Decimal arithmetic, floats only for display compat."""
    salary_dec = to_currency(salary)
    rows = []
    for name, pct in BUDGET_ALLOCATIONS.items():
        target = (salary_dec * to_currency(pct)).quantize(CENT, rounding=ROUND_HALF_UP)
        actual = to_currency(actuals.get(name, 0) if actuals else 0)
        remaining = (target - actual).quantize(CENT, rounding=ROUND_HALF_UP)
        ratio = safe_ratio(actual, target)
        rows.append({
            "Bucket": name,
            "Allocation": f"{_to_float(pct) * 100:.0f}%",
            "Target (PKR)": float(target),
            "Actual (PKR)": float(actual),
            "Remaining (PKR)": float(remaining),
            "Utilized": f"{ratio * 100:.1f}%" if _to_float(target) > 0 else "—",
        })
    return pd.DataFrame(rows, columns=[
        "Bucket", "Allocation", "Target (PKR)", "Actual (PKR)",
        "Remaining (PKR)", "Utilized",
    ])


# --- Spending pace / forecasting (YNAB-style "trending over") ---
def days_in_month(year: int, month: int) -> int:
    return calendar.monthrange(int(year), int(month))[1]


def pace_info(year: int, month: int, today=None) -> dict:
    """days_elapsed/days_in_month pace ratio; past=1.0, future=0.0, current=day/dim."""
    dim = days_in_month(year, month)
    if today is None:
        today = datetime.now(pytz.timezone(PKT_TZ_NAME)).date()
    if isinstance(today, datetime):
        today = today.date()
    if today.year == year and today.month == month:
        elapsed = max(1, min(today.day, dim))
        return {"days_elapsed": elapsed, "days_in_month": dim,
                "pace_ratio": elapsed / dim, "is_current_month": True}
    if (today.year, today.month) > (year, month):
        return {"days_elapsed": dim, "days_in_month": dim,
                "pace_ratio": 1.0, "is_current_month": False}
    return {"days_elapsed": 0, "days_in_month": dim,
            "pace_ratio": 0.0, "is_current_month": False}


def project_month_end_spend(actual_so_far, pace_ratio):
    """Projected month-end: actual / pace_ratio (Decimal); None if pace <= 0."""
    try:
        pace = float(pace_ratio)
    except (TypeError, ValueError):
        return None
    if pace <= 0:
        return None
    return (to_currency(actual_so_far) / Decimal(str(pace))).quantize(
        CENT, rounding=ROUND_HALF_UP)


def is_overshoot_projected(actual_so_far, target, pace_ratio,
                           is_current_month: bool = True) -> bool:
    """True when burn rate guarantees overshoot even though actual < target today.

    Why it matters: 80% of budget spent by day 12 looks "on track" on a plain
    ratio but is already doomed. Flagging projected > target is what separates
    a tracker from a real budgeting tool. Current month only.
    """
    if not is_current_month:
        return False
    try:
        pace = float(pace_ratio)
    except (TypeError, ValueError):
        return False
    if pace <= 0:
        return False
    target_dec = to_currency(target)
    if target_dec <= 0:
        return False
    projected = project_month_end_spend(actual_so_far, pace)
    if projected is None:
        return False
    return projected > target_dec


# --- Rolling trends / health / timezone helpers ---
def monthly_totals(df, value_col: str = "amount", type_filter="Expense"):
    if df is None or len(df) == 0 or "date" not in df.columns:
        return pd.Series(dtype=float)
    work = df.copy()
    work["_mk"] = pd.to_datetime(work["date"], errors="coerce").dt.strftime("%Y-%m")
    if type_filter is not None and "type" in work.columns:
        work = work[work["type"] == type_filter]
    work = work.dropna(subset=["_mk"])
    if work.empty:
        return pd.Series(dtype=float)
    return work.groupby("_mk")[value_col].apply(
        lambda s: float(_series_decimal_sum(s))).sort_index()


def rolling_average(monthly, window: int):
    if monthly is None or len(monthly) == 0:
        return pd.Series(dtype=float)
    return monthly.sort_index().rolling(window=int(window), min_periods=1).mean()


def mom_pct_change(current, previous):
    try:
        prev, cur = float(previous), float(current)
    except (TypeError, ValueError):
        return None
    if prev is None or prev <= 0:
        return None
    return (cur - prev) / prev


def yoy_comparison(df, year: int, type_filter="Expense") -> dict:
    """This year vs last year on the same months only (like-for-like)."""
    if df is None or len(df) == 0 or "date" not in df.columns:
        return {"months": [], "current": 0.0, "previous": 0.0,
                "delta": 0.0, "pct_change": None}
    work = df.copy()
    work["_dt"] = pd.to_datetime(work["date"], errors="coerce")
    work = work.dropna(subset=["_dt"])
    if type_filter is not None and "type" in work.columns:
        work = work[work["type"] == type_filter]
    work["_y"] = work["_dt"].dt.year
    work["_m"] = work["_dt"].dt.month
    cur = work[work["_y"] == int(year)]
    prev = work[work["_y"] == int(year) - 1]
    months = sorted(set(cur["_m"].tolist()) & set(prev["_m"].tolist()))
    if not months:
        return {"months": [], "current": 0.0, "previous": 0.0,
                "delta": 0.0, "pct_change": None}
    cur_total = float(_series_decimal_sum(cur[cur["_m"].isin(months)]["amount"]))
    prev_total = float(_series_decimal_sum(prev[prev["_m"].isin(months)]["amount"]))
    return {"months": months, "current": cur_total, "previous": prev_total,
            "delta": cur_total - prev_total,
            "pct_change": mom_pct_change(cur_total, prev_total)}


def savings_rate(net_savings, total_income) -> float:
    return safe_ratio(net_savings, total_income)


def emergency_runway(total_savings_balance, avg_monthly_expense):
    try:
        avg = float(avg_monthly_expense)
    except (TypeError, ValueError):
        return None
    if avg is None or avg <= 0:
        return None
    try:
        bal = float(total_savings_balance)
    except (TypeError, ValueError):
        return None
    return bal / avg


def compute_financial_health(df, savings_target: float = DEFAULT_SAVINGS_RATE_TARGET) -> dict:
    empty = {"total_income": Decimal("0.00"), "total_expense": Decimal("0.00"),
             "gross_savings": Decimal("0.00"), "savings_debits": Decimal("0.00"),
             "net_savings": Decimal("0.00"), "net_balance": Decimal("0.00"),
             "savings_rate": 0.0, "savings_on_track": False,
             "avg_monthly_expense": Decimal("0.00"),
             "emergency_runway_months": None}
    if df is None or len(df) == 0 or "amount" not in df.columns:
        return empty
    types = df["type"] if "type" in df.columns else pd.Series(dtype=object)
    cats = df["category"] if "category" in df.columns else pd.Series(dtype=object)
    total_income = _series_decimal_sum(df.loc[types == "Income", "amount"])
    total_expense = _series_decimal_sum(df.loc[types == "Expense", "amount"])
    gross_savings = _series_decimal_sum(
        df.loc[(types == "Expense") & (cats == "Savings"), "amount"])
    if gross_savings == 0 and "Savings" in cats.tolist():
        gross_savings = _series_decimal_sum(df.loc[cats == "Savings", "amount"])
    savings_debits = _series_decimal_sum(df.loc[types == "Savings Debit", "amount"])
    net_savings = (gross_savings - savings_debits).quantize(CENT, rounding=ROUND_HALF_UP)
    rate = savings_rate(net_savings, total_income)
    avg_exp = Decimal("0.00")
    try:
        monthly = monthly_totals(df, type_filter="Expense")
        if len(monthly) > 0:
            avg_exp = to_currency(float(monthly.mean()))
    except Exception:
        avg_exp = Decimal("0.00")
    runway = emergency_runway(net_savings if net_savings > 0 else gross_savings, avg_exp)
    return {"total_income": total_income, "total_expense": total_expense,
            "gross_savings": gross_savings, "savings_debits": savings_debits,
            "net_savings": net_savings,
            "net_balance": (total_income - total_expense).quantize(CENT, rounding=ROUND_HALF_UP),
            "savings_rate": rate, "savings_on_track": bool(rate >= float(savings_target)),
            "avg_monthly_expense": avg_exp, "emergency_runway_months": runway}


def pkt_now() -> datetime:
    return datetime.now(pytz.timezone(PKT_TZ_NAME))


def month_str_for_date(value) -> str:
    """Month label from any date-like, always PKT-local (avoids 11:58 PM drift)."""
    tz = pytz.timezone(PKT_TZ_NAME)
    try:
        if isinstance(value, datetime):
            dt = value if value.tzinfo else tz.localize(value)
            return dt.astimezone(tz).strftime("%B %Y")
        if isinstance(value, date):
            return value.strftime("%B %Y")
        ts = pd.to_datetime(value, errors="coerce")
        if pd.isna(ts):
            return pkt_now().strftime("%B %Y")
        dt = ts.to_pydatetime()
        if dt.tzinfo is None:
            dt = tz.localize(dt)
        return dt.astimezone(tz).strftime("%B %Y")
    except Exception:
        return pkt_now().strftime("%B %Y")


# --- Carryover / rollover (zero-based budgeting; derived from existing data, no schema change) ---
ROLLOVER_FRESH = "fresh"
ROLLOVER_ROLL = "roll"


def compute_carryover_adjustments(prev_actuals, prev_targets, modes):
    """Last month's leftover (target - actual) per bucket for mode == "roll"."""
    adjustments = {}
    for bucket, target in (prev_targets or {}).items():
        if (modes or {}).get(bucket, ROLLOVER_FRESH) != ROLLOVER_ROLL:
            adjustments[bucket] = Decimal("0.00")
            continue
        carry = to_currency(target) - to_currency(
            prev_actuals.get(bucket, 0) if prev_actuals else 0)
        adjustments[bucket] = carry.quantize(CENT, rounding=ROUND_HALF_UP)
    return adjustments


def apply_carryover(base_targets, adjustments):
    effective = {}
    for bucket, base in (base_targets or {}).items():
        adj = to_currency(adjustments.get(bucket, 0) if adjustments else 0)
        effective[bucket] = (to_currency(base) + adj).quantize(
            CENT, rounding=ROUND_HALF_UP)
    return effective


# --- Debt-to-income + net worth (keyword detection; no schema change) ---
DEBT_KEYWORDS = ("loan", "debt", "emi", "mortgage", "credit", "financing", "markup")


def is_debt_category(category) -> bool:
    if category is None:
        return False
    text = str(category).strip().lower()
    return any(kw in text for kw in DEBT_KEYWORDS)


def total_debt_payments(df) -> Decimal:
    if df is None or len(df) == 0:
        return Decimal("0.00")
    if "type" not in df.columns or "category" not in df.columns \
            or "amount" not in df.columns:
        return Decimal("0.00")
    try:
        mask = (df["type"] == "Expense") & (df["category"].apply(is_debt_category))
        return _series_decimal_sum(df.loc[mask, "amount"])
    except Exception:
        return Decimal("0.00")


def debt_to_income(df) -> float:
    if df is None or len(df) == 0 or "amount" not in df.columns:
        return 0.0
    income = _series_decimal_sum(df.loc[df["type"] == "Income", "amount"]) \
        if "type" in df.columns else Decimal("0.00")
    return safe_ratio(total_debt_payments(df), income)


def compute_net_worth(total_assets, total_liabilities) -> Decimal:
    return (to_currency(total_assets) - to_currency(total_liabilities)).quantize(
        CENT, rounding=ROUND_HALF_UP)


def render_bucket_progress(name, pct, target, actual, year=None, month=None, today=None):
    """Render bucket with progress bar, status, and pace/forecast warning badge."""
    target_dec, actual_dec = to_currency(target), to_currency(actual)
    ratio = safe_ratio(actual_dec, target_dec)

    if year is not None and month is not None:
        info = pace_info(int(year), int(month), today=today)
        projected = project_month_end_spend(actual_dec, info["pace_ratio"]) \
            if info["is_current_month"] else actual_dec
        overshoot = is_overshoot_projected(actual_dec, target_dec,
                                           info["pace_ratio"], info["is_current_month"])
    else:
        info = {"pace_ratio": 0.0, "is_current_month": False,
                "days_elapsed": 0, "days_in_month": 0}
        projected, overshoot = actual_dec, False

    if _to_float(target_dec) <= 0:
        status = "⚪ No target"
    elif ratio > 1.0:
        status = "🔴 Over budget"
    elif overshoot:
        status = "🟠 On pace to overshoot ⚠️"
    elif ratio >= 0.9:
        status = "🟡 Near limit"
    else:
        status = "🟢 On track"

    remaining = (target_dec - actual_dec).quantize(CENT, rounding=ROUND_HALF_UP)

    with st.container(border=True):
        col_1, col_2, col_3 = st.columns([2, 3, 2])
        col_1.metric(
            f"{BUCKET_EMOJIS.get(name, '🎯')} {name}",
            f"{_to_float(pct) * 100:.0f}% of salary",
            f"Target PKR {_to_float(target_dec):,.0f}"
        )
        col_2.write(f"**Spent:** PKR {_to_float(actual_dec):,.2f} ({ratio * 100:.1f}% of target)")
        col_2.progress(min(ratio, 1.0))
        if info["is_current_month"] and projected is not None:
            col_2.caption(
                f"📈 Day {info['days_elapsed']}/{info['days_in_month']} · "
                f"projected {format_pkr(projected)}"
                + (" ⚠️ trending over target" if overshoot else "")
            )
        col_3.metric(
            "Remaining",
            f"PKR {_to_float(remaining):,.2f}",
            delta=f"{'over' if remaining < 0 else 'left'}",
            delta_color="inverse" if remaining < 0 else "normal",
        )
        st.caption(status)


class NotionService:
    """Handle all Notion API interactions"""

    def __init__(self):
        self.notion_token = st.secrets["notion_token_3"]
        self.database_id = st.secrets["database_id_3"]
        self.datasource_id = st.secrets["data_source_id_3"]
        self.client = self._get_client()

    @staticmethod
    @st.cache_resource
    def _get_client():
        """Create and cache Notion client"""
        try:
            return Client(auth=st.secrets["notion_token_3"])
        except Exception as e:
            st.error(f"Failed to initialize Notion client: {e}")
            return None

    @st.cache_data(ttl=300)
    def get_transactions(_self, month=None):
        """
        Fetch transactions from Notion with optional month filter.

        Args:
            month: Filter by month string (e.g., "January 2026"). If None, fetches all transactions.
        """
        transactions = []
        has_more = True
        start_cursor = None

        try:
            while has_more:
                query_params = {"data_source_id": _self.datasource_id}

                if month:
                    query_params["filter"] = {
                        "property": "Month",
                        "rich_text": {
                            "equals": month
                        }
                    }

                if start_cursor:
                    query_params["start_cursor"] = start_cursor

                data = _self.client.data_sources.query(**query_params)

                for row in data["results"]:
                    props = row["properties"]
                    transactions.append({
                        "id": row["id"],
                        "date": props["Date"]["date"]["start"] if props["Date"]["date"] else None,
                        "time": props["Time"]["rich_text"][0]["text"]["content"] if props["Time"][
                            "rich_text"] else "Unknown",
                        "type": props["Type"]["select"]["name"] if props["Type"]["select"] else "Unknown",
                        "category": props["Category"]["rich_text"][0]["text"]["content"] if props["Category"][
                            "rich_text"] else "Unknown",
                        # Decimal-at-ingestion: quantize once so float drift never enters totals.
                        "amount": float(to_currency(props["Amount"]["number"] if props["Amount"]["number"] else 0)),
                        "month": props["Month"]["rich_text"][0]["text"]["content"] if props["Month"][
                            "rich_text"] else "Unknown",
                        "description": props["Description"]["rich_text"][0]["text"]["content"] if
                        props["Description"]["rich_text"] else ""
                    })

                has_more = data.get("has_more", False)
                start_cursor = data.get("next_cursor")

            return transactions
        except Exception as e:
            st.error(f"Error fetching transactions: {e}")
            return []

    def save_transaction(self, transaction_type, category, date_obj, time_obj, amount, description):
        """Save transaction to Notion (PKT-aware month label, quantized amount)."""
        # Timezone edge case: a transaction at 11:58 PM PKT saved with a naive
        # date could be labelled into the wrong month. Derive the Month string
        # from the PKT-local date, never the naive input.
        pkt = pytz.timezone(PKT_TZ_NAME)
        try:
            if isinstance(date_obj, datetime):
                base = date_obj if date_obj.tzinfo else pkt.localize(date_obj)
            else:
                base = pkt.localize(datetime.combine(date_obj, time_obj)
                                    if isinstance(date_obj, date) and hasattr(time_obj, "hour")
                                    else datetime.combine(date_obj, datetime.min.time()))
            pkt_date = base.astimezone(pkt).date()
        except Exception:
            pkt_date = date_obj if isinstance(date_obj, date) else pkt_now().date()
        month = pkt_date.strftime("%B %Y")
        formatted_time = time_obj.strftime("%I:%M %p")
        amount = float(to_currency(amount))

        try:
            self.client.pages.create(
                parent={"data_source_id": self.datasource_id},
                properties={
                    "Name": {"title": [{"text": {"content": f"{transaction_type} - {category} ({date_obj})"}}]},
                    "Type": {"select": {"name": transaction_type}},
                    "Category": {"rich_text": [{"text": {"content": category}}]},
                    "Date": {"date": {"start": date_obj.isoformat()}},
                    "Time": {"rich_text": [{"text": {"content": formatted_time}}]},
                    "Amount": {"number": amount},
                    "Month": {"rich_text": [{"text": {"content": month}}]},
                    "Description": {"rich_text": [{"text": {"content": description or ""}}]},
                },
            )
            st.success(
                f"{transaction_type} - {category} for PKR {amount:,.2f} @ {date_obj} - {formatted_time} saved! ✅")
            st.cache_data.clear()
            return True
        except Exception as e:
            st.error(f"Error saving transaction: {e}")
            return False

    def delete_transaction(self, transaction_id):
        """Archive a transaction in Notion"""
        try:
            self.client.pages.update(transaction_id, archived=True)
            st.cache_data.clear()
            return True
        except Exception as e:
            st.error(f"Error deleting transaction: {e}")
            return False


def render_add_transaction_tab(notion_service):
    """Render the Add Transaction tab"""
    st.header("💸 Add a Transaction")
    flash = st.session_state.pop("add_flash", None)
    if flash:
        st.success(flash)

    pkt = pytz.timezone("Asia/Karachi")
    now_pkt = datetime.now(pkt)

    transaction_type = st.selectbox("Type", ["Expense", "Income", "Savings Debit"])
    if transaction_type == "Expense":
        category = st.selectbox("Category", EXPENSE_CATEGORIES)
    elif transaction_type == "Income":
        category = st.selectbox("Category", INCOME_CATEGORIES)
    else:
        transaction_type = "Savings Debit"
        st.info("💡 This will be deducted from your Savings balance.")
        category = st.selectbox("Spending Category", SAVINGS_DEBIT_CATEGORIES)

    with st.form("transaction_form", clear_on_submit=False):
        transaction_date = st.date_input("Date", now_pkt.date())
        transaction_time = st.time_input("Time", now_pkt.time(), key="transaction_time")
        amount = st.number_input("Amount (PKR)", min_value=0, step=50)
        description = st.text_input("Description (Optional)")

        preview = st.form_submit_button("Preview Transaction")
        submitted = st.form_submit_button("Save Transaction")

    if preview:
        transaction_dt = datetime.combine(transaction_date, transaction_time)
        transaction_dt_pkt = pkt.localize(transaction_dt)
        formatted_dt = transaction_dt_pkt.strftime("%d-%m-%Y at %I:%M %p")
        emoji = "➖" if transaction_type == "Expense" else "➕" if transaction_type == "Income" else "➖"
        st.info(f"Preview {emoji} {transaction_type}: {category} | {formatted_dt} | PKR {amount:,}")

    if submitted:
        if amount > 0 and category and transaction_type:
            if notion_service.save_transaction(transaction_type, category, transaction_date, transaction_time,
                                               amount, description):
                # Rerun so every tab is rebuilt from fresh data (tabs share one load per run).
                st.session_state["add_flash"] = (
                    f"Saved {transaction_type} · {category} · {format_pkr(amount)} ✅")
                st.rerun()
        else:
            st.warning("⚠️ Missing or Invalid Data Detected!")


# ---------------------------------------------------------------------------
# Analysis layer: pure functions (DataFrame in, DataFrame/dict out), no Streamlit
# calls, so each one is unit-testable on synthetic data.
# Everything is derived from the existing Notion fields (Date, Time, Type,
# Category, Amount, Month, Description) — no schema change.
# ---------------------------------------------------------------------------
INVESTMENT_CATEGORIES = ("Physical Investments", "Stocks", "Mutual Funds")
# Expense rows that move money into savings/investments rather than consuming it.
NON_SPEND_CATEGORIES = ("Savings",) + INVESTMENT_CATEGORIES
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
COLORS = {
    "income": "#2E9E6B",
    "expense": "#E4572E",
    "living": "#E4572E",
    "net": "#29335C",
    "saved": "#3E7CB1",
    "invested": "#7B4FA0",
    "target": "#9AA0A6",
}
FRAME_COLUMNS = ["id", "date", "time", "type", "category", "amount", "month", "description"]


def prepare_frame(transactions) -> pd.DataFrame:
    """One cleaned DataFrame for every view.

    Adds: dt (parsed date), period (calendar month; falls back to the Notion
    Month text for undated rows), year, weekday, day, is_spend (living costs =
    Expense minus savings/investment transfers). Sorting by period fixes the
    old alphabetical "April, August, ..." month ordering.
    """
    df = pd.DataFrame(list(transactions or []))
    for col in FRAME_COLUMNS:
        if col not in df.columns:
            df[col] = 0.0 if col == "amount" else None
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0).astype(float)
    df["description"] = df["description"].fillna("").astype(str)
    df["category"] = df["category"].fillna("Unknown").astype(str)
    df["type"] = df["type"].fillna("Unknown").astype(str)
    df["time"] = df["time"].fillna("").astype(str)
    df["dt"] = pd.to_datetime(df["date"], errors="coerce")
    month_dt = pd.to_datetime(df["month"], format="%B %Y", errors="coerce")
    base = df["dt"].fillna(month_dt)
    df["period"] = base.dt.to_period("M")
    df["year"] = base.dt.year
    df["weekday"] = df["dt"].dt.day_name()
    df["day"] = df["dt"].dt.day
    df["is_spend"] = (df["type"] == "Expense") & ~df["category"].isin(NON_SPEND_CATEGORIES)
    df = df.sort_values(["period", "dt"], na_position="first").reset_index(drop=True)
    return df


def period_range_of(df):
    periods = df["period"].dropna() if df is not None and "period" in df else pd.Series(dtype=object)
    if periods.empty:
        return pd.PeriodIndex([], freq="M")
    return pd.period_range(periods.min(), periods.max(), freq="M")


def monthly_cashflow(df) -> pd.DataFrame:
    """Per-month income, spend, saving and net, with empty months filled as zero."""
    cols = ["income", "expense", "living", "saved", "invested", "savings_debit", "net", "savings_rate"]
    if df is None or df.empty:
        return pd.DataFrame(columns=cols)
    work = df.dropna(subset=["period"])
    if work.empty:
        return pd.DataFrame(columns=cols)
    index = period_range_of(work)

    def total(mask):
        return work[mask].groupby("period")["amount"].sum()

    is_exp = work["type"] == "Expense"
    frame = pd.DataFrame({
        "income": total(work["type"] == "Income"),
        "expense": total(is_exp),
        "living": total(work["is_spend"]),
        "saved": total(is_exp & (work["category"] == "Savings")),
        "invested": total(is_exp & work["category"].isin(INVESTMENT_CATEGORIES)),
        "savings_debit": total(work["type"] == "Savings Debit"),
    }, index=index).fillna(0.0)
    frame["net"] = frame["income"] - frame["expense"]
    net_saved = frame["saved"] - frame["savings_debit"]
    money = [c for c in cols if c != "savings_rate"]
    frame[money] = frame[money].round(2)
    frame["savings_rate"] = (net_saved / frame["income"]).where(frame["income"] > 0)
    return frame


def category_monthly(df, top_n: int = 8) -> pd.DataFrame:
    """Living-cost pivot: rows = month, columns = category (small ones grouped)."""
    work = df[df["is_spend"] & df["period"].notna()] if df is not None and not df.empty else None
    if work is None or work.empty:
        return pd.DataFrame()
    totals = work.groupby("category")["amount"].sum().sort_values(ascending=False)
    keep = set(totals.index[:top_n])
    labels = work["category"].where(work["category"].isin(keep), "Everything else")
    pivot = work.assign(cat=labels).pivot_table(
        index="period", columns="cat", values="amount", aggfunc="sum", fill_value=0.0)
    pivot = pivot.reindex(period_range_of(work), fill_value=0.0)
    ordered = [c for c in totals.index if c in pivot.columns]
    if "Everything else" in pivot.columns:
        ordered.append("Everything else")
    return pivot[ordered]


def category_movers(df, period) -> pd.DataFrame:
    """Living-cost change by category: selected month vs the month before."""
    cols = ["Category", "This month", "Last month", "Change", "Change %"]
    if df is None or df.empty or period is None:
        return pd.DataFrame(columns=cols)
    spend = df[df["is_spend"]]
    cur = spend[spend["period"] == period].groupby("category")["amount"].sum()
    prev = spend[spend["period"] == period - 1].groupby("category")["amount"].sum()
    both = pd.concat([cur.rename("This month"), prev.rename("Last month")], axis=1).fillna(0.0)
    if both.empty:
        return pd.DataFrame(columns=cols)
    both["Change"] = both["This month"] - both["Last month"]
    both["Change %"] = (both["Change"] / both["Last month"]).where(both["Last month"] > 0)
    both = both.reindex(both["Change"].abs().sort_values(ascending=False).index)
    return both.reset_index().rename(columns={"index": "Category", "category": "Category"})[cols]


def weekday_heatmap(df, months: int = 12) -> pd.DataFrame:
    """Living costs by weekday (rows) and month (columns), last `months` months."""
    work = df[df["is_spend"] & df["dt"].notna()] if df is not None and not df.empty else None
    if work is None or work.empty:
        return pd.DataFrame()
    recent = period_range_of(work)[-months:]
    work = work[work["period"].isin(recent)]
    pivot = work.pivot_table(index="weekday", columns="period", values="amount",
                             aggfunc="sum", fill_value=0.0)
    pivot = pivot.reindex(index=WEEKDAYS, columns=recent, fill_value=0.0)
    pivot.columns = [p.strftime("%b %Y") for p in pivot.columns]
    return pivot


def daily_spend(df, period) -> pd.DataFrame:
    """Living costs per calendar day of `period` plus the running total."""
    dim = days_in_month(period.year, period.month)
    work = df[df["is_spend"] & (df["period"] == period) & df["day"].notna()]
    per_day = work.groupby(work["day"].astype(int))["amount"].sum()
    frame = pd.DataFrame({"day": range(1, dim + 1)})
    frame["spent"] = frame["day"].map(per_day).fillna(0.0)
    frame["cumulative"] = frame["spent"].cumsum()
    return frame


def detect_recurring(df, min_months: int = 3, max_cv: float = 0.15, today=None) -> pd.DataFrame:
    """Find repeating charges (rent, subscriptions, bills).

    A charge is recurring when the same category + description (or, with no
    description, the same exact amount) shows up in at least `min_months`
    different months with a stable amount (coefficient of variation <= max_cv).
    """
    cols = ["Name", "Category", "Typical amount", "Months seen", "Last charged",
            "Yearly cost", "Active"]
    work = df[df["is_spend"] & df["period"].notna()].copy() if df is not None and not df.empty else None
    if work is None or work.empty:
        return pd.DataFrame(columns=cols)
    desc = work["description"].str.strip().str.lower()
    work["key"] = desc.where(desc != "", "≈" + work["amount"].round(0).astype(int).astype(str))
    last_seen_cutoff = (pd.Timestamp(today) if today is not None
                        else work["dt"].max()) - pd.Timedelta(days=45)
    rows = []
    for (category, key), grp in work.groupby(["category", "key"]):
        months_seen = grp["period"].nunique()
        if months_seen < min_months:
            continue
        mean = grp["amount"].mean()
        if mean <= 0:
            continue
        cv = grp["amount"].std(ddof=0) / mean
        if cv > max_cv:
            continue
        per_month = len(grp) / months_seen
        typical = float(grp["amount"].median())
        last = grp["dt"].max()
        name = grp["description"].iloc[-1].strip() or category
        rows.append({
            "Name": name,
            "Category": category,
            "Typical amount": typical,
            "Months seen": int(months_seen),
            "Last charged": last.date() if pd.notna(last) else None,
            "Yearly cost": round(typical * per_month * 12, 2),
            "Active": bool(pd.notna(last) and last >= last_seen_cutoff),
        })
    if not rows:
        return pd.DataFrame(columns=cols)
    return pd.DataFrame(rows, columns=cols).sort_values("Yearly cost", ascending=False).reset_index(drop=True)


def detect_anomalies(df, z_threshold: float = 2.0, min_samples: int = 5) -> pd.DataFrame:
    """Living-cost transactions far above normal for their own category.

    Flags z-score >= z_threshold within the category AND at least 1.5x the
    category median (so a tight category doesn't flag tiny wobbles).
    Categories with fewer than `min_samples` rows are skipped (no baseline).
    """
    cols = ["dt", "period", "category", "description", "amount", "typical", "times_typical", "z"]
    work = df[df["is_spend"]].copy() if df is not None and not df.empty else None
    if work is None or work.empty:
        return pd.DataFrame(columns=cols)
    stats = work.groupby("category")["amount"].agg(["mean", "std", "median", "count"])
    work = work.join(stats, on="category")
    work = work[(work["count"] >= min_samples) & (work["std"] > 0)]
    if work.empty:
        return pd.DataFrame(columns=cols)
    work["z"] = (work["amount"] - work["mean"]) / work["std"]
    work["typical"] = work["median"]
    work["times_typical"] = work["amount"] / work["median"].where(work["median"] > 0)
    flagged = work[(work["z"] >= z_threshold) & (work["amount"] >= 1.5 * work["median"])]
    return flagged.sort_values("z", ascending=False)[cols].reset_index(drop=True)


def forecast_period(df, period, today=None) -> dict:
    """Month-end living-cost forecast from the current burn rate.

    Compares against the average of the 3 months before `period`, and gives a
    daily allowance that would keep the month at that average.
    """
    info = pace_info(period.year, period.month, today=today)
    spend = df[df["is_spend"]] if df is not None and not df.empty else pd.DataFrame(columns=["period", "amount"])
    spent = float(spend.loc[spend["period"] == period, "amount"].sum())
    history = [float(spend.loc[spend["period"] == period - k, "amount"].sum()) for k in (1, 2, 3)]
    history = [h for h in history if h > 0]
    baseline = sum(history) / len(history) if history else 0.0
    elapsed = info["days_elapsed"]
    if info["is_current_month"]:
        projected = spent / info["pace_ratio"] if info["pace_ratio"] > 0 else spent
    elif info["pace_ratio"] >= 1.0:
        projected = spent
    else:
        projected = None
    days_left = info["days_in_month"] - elapsed if info["is_current_month"] else 0
    allowance = None
    if info["is_current_month"] and days_left > 0 and baseline > 0:
        allowance = max(baseline - spent, 0.0) / days_left
    return {
        "spent": round(spent, 2),
        "projected": round(projected, 2) if projected is not None else None,
        "baseline": round(baseline, 2),
        "baseline_months": len(history),
        "daily_burn": round(spent / elapsed, 2) if elapsed else 0.0,
        "days_elapsed": elapsed,
        "days_in_month": info["days_in_month"],
        "days_left": days_left,
        "daily_allowance": round(allowance, 2) if allowance is not None else None,
        "is_current_month": info["is_current_month"],
        "vs_baseline": (projected - baseline) / baseline if projected is not None and baseline > 0 else None,
    }


def bucket_for_category(category) -> str:
    for bucket, cats in BUCKET_CATEGORIES.items():
        if category in cats:
            return bucket
    return "Others"


def sankey_flows(month_df) -> dict:
    """Income sources -> Income -> budget buckets -> categories for one month."""
    empty = {"labels": [], "source": [], "target": [], "value": []}
    if month_df is None or month_df.empty:
        return empty
    income = month_df[month_df["type"] == "Income"].groupby("category")["amount"].sum()
    expense = month_df[month_df["type"] == "Expense"].groupby("category")["amount"].sum()
    income, expense = income[income > 0], expense[expense > 0]
    if income.empty and expense.empty:
        return empty
    nodes, links = {}, []

    def node(kind, name):
        key = (kind, name)
        if key not in nodes:
            nodes[key] = len(nodes)
        return nodes[key]

    hub = node("hub", "Income")
    for cat, amt in income.items():
        links.append((node("in", cat), hub, amt))
    total_in, total_out = float(income.sum()), float(expense.sum())
    if total_out > total_in:
        links.append((node("in", "From savings / reserves"), hub, total_out - total_in))
    buckets = {}
    for cat, amt in expense.items():
        buckets.setdefault(bucket_for_category(cat), []).append((cat, amt))
    for bucket, items in buckets.items():
        b = node("bucket", bucket)
        links.append((hub, b, sum(a for _, a in items)))
        for cat, amt in items:
            links.append((b, node("cat", cat), amt))
    if total_in > total_out:
        links.append((hub, node("out", "Unspent"), total_in - total_out))
    labels = [name for (_, name), _ in sorted(nodes.items(), key=lambda kv: kv[1])]
    return {
        "labels": labels,
        "source": [s for s, _, _ in links],
        "target": [t for _, t, _ in links],
        "value": [round(float(v), 2) for _, _, v in links],
    }


def build_insights(df, period, today=None, savings_target: float = DEFAULT_SAVINGS_RATE_TARGET) -> list:
    """Plain-language findings for the selected month, most useful first."""
    insights = []
    if df is None or df.empty or period is None:
        return insights
    cash = monthly_cashflow(df)
    row = cash.loc[period] if period in cash.index else None

    if row is not None and row["income"] > 0 and pd.notna(row["savings_rate"]):
        rate = float(row["savings_rate"])
        if rate >= savings_target:
            insights.append(("✅", f"You kept **{rate * 100:.0f}%** of income as savings — "
                                  f"above the {savings_target * 100:.0f}% target."))
        else:
            gap = (savings_target - rate) * float(row["income"])
            insights.append(("⚠️", f"Savings rate is **{rate * 100:.0f}%**, below the "
                                  f"{savings_target * 100:.0f}% target — about {format_pkr(gap)} short."))
    if row is not None and row["expense"] > row["income"] > 0:
        insights.append(("🔻", f"You spent **{format_pkr(row['expense'] - row['income'])}** more than you earned."))

    fc = forecast_period(df, period, today=today)
    if fc["is_current_month"] and fc["vs_baseline"] is not None and fc["baseline_months"] >= 2:
        direction = "above" if fc["vs_baseline"] > 0 else "below"
        icon = "🔥" if fc["vs_baseline"] > 0.10 else "📉" if fc["vs_baseline"] < -0.05 else "➖"
        insights.append((icon, f"At today's pace, living costs reach **{format_pkr(fc['projected'])}** "
                               f"by month-end — {abs(fc['vs_baseline']) * 100:.0f}% {direction} your "
                               f"{fc['baseline_months']}-month average."))
        if fc["daily_allowance"] is not None:
            insights.append(("🎯", f"To stay at your average, keep daily spend under "
                                  f"**{format_pkr(fc['daily_allowance'])}** for the last {fc['days_left']} days."))

    spend = df[df["is_spend"] & (df["period"] == period)]
    if not spend.empty:
        by_cat = spend.groupby("category")["amount"].sum().sort_values(ascending=False)
        share = by_cat.iloc[0] / by_cat.sum() if by_cat.sum() > 0 else 0
        insights.append(("🏷️", f"**{by_cat.index[0]}** was the biggest living cost at "
                              f"{share * 100:.0f}% ({format_pkr(by_cat.iloc[0])})."))

    movers = category_movers(df, period)
    movers = movers[movers["Last month"] > 0]
    if not movers.empty:
        top = movers.iloc[0]
        if abs(top["Change"]) > 0:
            word = "up" if top["Change"] > 0 else "down"
            insights.append(("📊", f"**{top['Category']}** is {word} {abs(top['Change %']) * 100:.0f}% "
                                  f"({'+' if top['Change'] > 0 else '-'}{format_pkr(abs(top['Change']))}) vs last month."))

    anomalies = detect_anomalies(df)
    month_anoms = anomalies[anomalies["period"] == period]
    if not month_anoms.empty:
        worst = month_anoms.iloc[0]
        insights.append(("🚨", f"{len(month_anoms)} unusual charge(s) this month — largest: "
                              f"{format_pkr(worst['amount'])} on {worst['category']} "
                              f"({worst['times_typical']:.1f}× your usual)."))

    recurring = detect_recurring(df, today=today)
    active = recurring[recurring["Active"]] if not recurring.empty else recurring
    if not active.empty:
        insights.append(("🔁", f"{len(active)} recurring charge(s) cost about "
                              f"**{format_pkr(active['Yearly cost'].sum() / 12)}/month** "
                              f"({format_pkr(active['Yearly cost'].sum())}/year)."))

    if fc["days_elapsed"] > 0 and not df[df["period"] == period].empty:
        days = daily_spend(df, period).head(fc["days_elapsed"])
        no_spend = int((days["spent"] == 0).sum())
        if no_spend:
            insights.append(("🌱", f"{no_spend} no-spend day(s) out of {fc['days_elapsed']} so far."))
    return insights


# ---------------------------------------------------------------------------
# Presentation helpers
# ---------------------------------------------------------------------------
def pkr_short(value) -> str:
    v = _to_float(value)
    sign = "-" if v < 0 else ""
    v = abs(v)
    if v >= 1_000_000:
        return f"{sign}PKR {v / 1_000_000:.2f}M"
    if v >= 10_000:
        return f"{sign}PKR {v / 1_000:.1f}k"
    return f"{sign}PKR {v:,.0f}"


def delta_pkr(current, previous, suffix=" vs last month"):
    if previous is None:
        return None
    diff = _to_float(current) - _to_float(previous)
    return f"{'+' if diff >= 0 else '-'}PKR {abs(diff):,.0f}{suffix}"


def show_chart(fig, key, height=360, unified=True):
    fig.update_layout(
        height=height,
        margin=dict(l=8, r=8, t=56, b=8),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, title=None),
        hovermode="x unified" if unified else "closest",
        title_font_size=15,
    )
    st.plotly_chart(fig, key=key, config={"displayModeBar": False})


def pkr_columns(*names):
    """Money columns: locale thousands separators, currency in the header."""
    return {n: st.column_config.NumberColumn(f"{n} (PKR)", format="localized") for n in names}


def render_period_picker(df):
    """Single month selector shared by Overview, Analysis and Budget."""
    current = pd.Period(pkt_now().date(), freq="M")
    periods = set(df["period"].dropna().tolist()) if not df.empty else set()
    periods.add(current)
    options = sorted(periods, reverse=True)
    return st.selectbox(
        "Month", options, index=options.index(current),
        format_func=lambda p: p.strftime("%B %Y"), key="global_period",
    )


# ---------------------------------------------------------------------------
# Tabs
# ---------------------------------------------------------------------------
def render_overview_tab(df, period):
    st.subheader(f"{period.strftime('%B %Y')} at a glance")
    if df.empty:
        st.info("No transactions recorded yet — add your first one in the ➕ Add tab.")
        return
    cash = monthly_cashflow(df)
    zero = pd.Series(0.0, index=cash.columns)
    row = cash.loc[period] if period in cash.index else zero
    prev = cash.loc[period - 1] if (period - 1) in cash.index else None
    recent = cash[cash.index <= period].tail(12)

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("💰 Income", pkr_short(row["income"]),
              delta=delta_pkr(row["income"], prev["income"] if prev is not None else None),
              chart_data=recent["income"].tolist(), border=True)
    k2.metric("🛒 Living costs", pkr_short(row["living"]),
              delta=delta_pkr(row["living"], prev["living"] if prev is not None else None),
              delta_color="inverse", chart_data=recent["living"].tolist(), border=True,
              help="Expenses excluding money moved to Savings or investments.")
    k3.metric("💵 Net cash flow", pkr_short(row["net"]),
              delta=delta_pkr(row["net"], prev["net"] if prev is not None else None),
              chart_data=recent["net"].tolist(), border=True,
              help="Income minus all expenses (including savings and investment transfers).")
    rate = row["savings_rate"]
    prev_rate = prev["savings_rate"] if prev is not None else None
    k4.metric("🏦 Savings rate", f"{rate * 100:.1f}%" if pd.notna(rate) else "—",
              delta=(f"{(rate - prev_rate) * 100:+.1f} pts vs last month"
                     if pd.notna(rate) and prev_rate is not None and pd.notna(prev_rate) else None),
              chart_data=recent["savings_rate"].fillna(0).mul(100).tolist(), border=True,
              help=f"(Savings − Savings Debits) ÷ Income. Target {DEFAULT_SAVINGS_RATE_TARGET * 100:.0f}%.")

    insights = build_insights(df, period)
    with st.container(border=True):
        st.markdown("**💡 Insights**")
        if insights:
            for icon, text in insights:
                st.markdown(f"{icon} {text}")
        else:
            st.caption("Not enough data for this month yet.")

    c1, c2 = st.columns([3, 2])
    with c1:
        if not recent.empty:
            labels = [p.strftime("%b %y") for p in recent.index]
            fig = go.Figure()
            fig.add_bar(x=labels, y=recent["income"], name="Income", marker_color=COLORS["income"])
            fig.add_bar(x=labels, y=recent["living"], name="Living costs", marker_color=COLORS["living"])
            fig.add_bar(x=labels, y=recent["saved"] + recent["invested"], name="Saved + invested",
                        marker_color=COLORS["saved"])
            fig.add_scatter(x=labels, y=recent["net"], name="Net cash flow", mode="lines+markers",
                            line=dict(color=COLORS["net"], width=3))
            fig.update_layout(title="Cash flow — last 12 months", barmode="group",
                              yaxis_tickprefix="PKR ", yaxis_tickformat="~s")
            show_chart(fig, "ov_cashflow")
    with c2:
        fc = forecast_period(df, period)
        with st.container(border=True):
            st.markdown("**🔮 Month-end forecast**")
            if fc["is_current_month"]:
                st.metric("Projected living costs", format_pkr(fc["projected"]),
                          delta=(f"{fc['vs_baseline'] * 100:+.0f}% vs {fc['baseline_months']}-mo avg"
                                 if fc["vs_baseline"] is not None else None),
                          delta_color="inverse")
                st.progress(min(fc["days_elapsed"] / fc["days_in_month"], 1.0),
                            text=f"Day {fc['days_elapsed']} of {fc['days_in_month']}")
                a, b = st.columns(2)
                a.metric("Daily burn", pkr_short(fc["daily_burn"]))
                b.metric("Daily allowance",
                         pkr_short(fc["daily_allowance"]) if fc["daily_allowance"] is not None else "—",
                         help="Daily spend that keeps the month at your recent average.")
            elif fc["projected"] is not None:
                st.metric("Final living costs", format_pkr(fc["spent"]),
                          delta=(f"{fc['vs_baseline'] * 100:+.0f}% vs prior {fc['baseline_months']}-mo avg"
                                 if fc["vs_baseline"] is not None else None),
                          delta_color="inverse")
            else:
                st.caption("This month hasn't started yet.")
        rates = recent["savings_rate"].dropna()
        if not rates.empty:
            fig = go.Figure()
            fig.add_scatter(x=[p.strftime("%b %y") for p in rates.index], y=rates * 100,
                            mode="lines+markers", name="Savings rate",
                            line=dict(color=COLORS["saved"], width=3))
            fig.add_hline(y=DEFAULT_SAVINGS_RATE_TARGET * 100, line_dash="dash",
                          line_color=COLORS["target"], annotation_text="target")
            fig.update_layout(title="Savings rate trend", yaxis_ticksuffix="%", showlegend=False)
            show_chart(fig, "ov_rate", height=260)

    render_long_term_health(df)


def render_long_term_health(df):
    """All-time health: runway, debt-to-income, net worth (manual inputs)."""
    with st.expander("🩺 Long-term financial health (all time)"):
        health = compute_financial_health(df)
        dti = debt_to_income(df)
        debt_total = total_debt_payments(df)
        h1, h2, h3, h4 = st.columns(4)
        h1.metric("All-time savings rate", f"{health['savings_rate'] * 100:.1f}%",
                  delta="on track ✅" if health["savings_on_track"] else "below 20% target",
                  delta_color="normal" if health["savings_on_track"] else "inverse")
        runway = health["emergency_runway_months"]
        h2.metric("🛟 Emergency runway", f"{runway:.1f} months" if runway is not None else "—",
                  help="Net savings ÷ average monthly expenses.")
        h3.metric("🧾 Debt-to-income", f"{dti * 100:.1f}%",
                  delta=format_pkr(debt_total) + " paid" if debt_total > 0 else "no debt payments found",
                  delta_color="off")
        nw_assets = float(st.session_state.get("net_worth_assets", 0.0) or 0.0)
        nw_liab = float(st.session_state.get("net_worth_liab", 0.0) or 0.0)
        nw = compute_net_worth(nw_assets, nw_liab)
        h4.metric("🏦 Net worth", format_pkr(nw) if (nw_assets or nw_liab) else "— set below")
        n1, n2 = st.columns(2)
        n1.number_input("Total assets (PKR)", min_value=0.0, step=1000.0, key="net_worth_assets")
        n2.number_input("Total liabilities (PKR)", min_value=0.0, step=1000.0, key="net_worth_liab")
        st.caption("Net worth inputs stay in this session only — they are not saved to Notion.")

        totals = df[df["type"] == "Expense"].groupby("category")["amount"].sum()
        i1, i2, i3, i4 = st.columns(4)
        i1.metric("💳 Total saved", format_pkr(health["net_savings"]))
        i2.metric("🥇 Physical investments", format_pkr(totals.get("Physical Investments", 0)))
        i3.metric("📈 Stocks", format_pkr(totals.get("Stocks", 0)))
        i4.metric("💹 Mutual funds", format_pkr(totals.get("Mutual Funds", 0)))


ANALYSIS_VIEWS = ["Categories", "Spending patterns", "Recurring", "Unusual charges", "Money flow"]


def render_analysis_tab(df, period):
    if df.empty:
        st.info("No transactions recorded yet.")
        return
    view = st.segmented_control("View", ANALYSIS_VIEWS, default=ANALYSIS_VIEWS[0],
                                key="analysis_view", label_visibility="collapsed")
    view = view or ANALYSIS_VIEWS[0]
    if view == ANALYSIS_VIEWS[0]:
        render_category_analysis(df, period)
    elif view == ANALYSIS_VIEWS[1]:
        render_pattern_analysis(df, period)
    elif view == ANALYSIS_VIEWS[2]:
        render_recurring_analysis(df)
    elif view == ANALYSIS_VIEWS[3]:
        render_anomaly_analysis(df, period)
    else:
        render_money_flow(df, period)


def render_category_analysis(df, period):
    month_spend = df[df["is_spend"] & (df["period"] == period)]
    c1, c2 = st.columns([2, 3])
    with c1:
        if month_spend.empty:
            st.info(f"No living costs in {period.strftime('%B %Y')}.")
        else:
            by_cat = month_spend.groupby("category")["amount"].sum().sort_values(ascending=False)
            fig = go.Figure(go.Pie(labels=by_cat.index, values=by_cat.values, hole=0.55,
                                   textinfo="percent", sort=False))
            fig.update_layout(title=f"Where it went — {period.strftime('%b %Y')}",
                              annotations=[dict(text=pkr_short(by_cat.sum()), showarrow=False,
                                                font_size=16)])
            show_chart(fig, "an_donut", unified=False)
    with c2:
        trend = category_monthly(df)
        if not trend.empty:
            trend = trend.tail(12)
            long = trend.reset_index(names="period").melt(id_vars="period", var_name="Category",
                                                         value_name="Amount")
            long["Month"] = long["period"].dt.strftime("%b %y")
            fig = px.area(long, x="Month", y="Amount", color="Category",
                          title="Living costs by category — last 12 months")
            fig.update_layout(yaxis_tickprefix="PKR ", yaxis_tickformat="~s")
            show_chart(fig, "an_area")

    st.markdown("**📊 Biggest movers vs last month**")
    movers = category_movers(df, period)
    if movers.empty:
        st.caption("Need spending in this month or last month to compare.")
    else:
        st.dataframe(
            movers, hide_index=True,
            column_config={
                **pkr_columns("This month", "Last month"),
                **pkr_columns("Change"),
                "Change %": st.column_config.NumberColumn("Change %", format="percent"),
            },
        )

    cash = monthly_cashflow(df)
    if period in cash.index and cash.loc[period, "income"] > 0:
        income = cash.loc[period, "income"]
        share = (month_spend.groupby("category")["amount"].sum() / income).sort_values()
        if not share.empty:
            fig = px.bar(x=share.values * 100, y=share.index, orientation="h",
                         title="Each category as % of this month's income",
                         labels={"x": "% of income", "y": ""})
            fig.update_traces(marker_color=COLORS["living"])
            fig.update_layout(xaxis_ticksuffix="%")
            show_chart(fig, "an_share", height=max(240, 34 * len(share)), unified=False)


def render_pattern_analysis(df, period):
    daily = daily_spend(df, period)
    fc = forecast_period(df, period)
    fig = go.Figure()
    fig.add_bar(x=daily["day"], y=daily["spent"], name="Spent that day", marker_color=COLORS["living"])
    fig.add_scatter(x=daily["day"], y=daily["cumulative"], name="Running total", yaxis="y2",
                    mode="lines", line=dict(color=COLORS["net"], width=3))
    if fc["baseline"] > 0:
        dim = len(daily)
        fig.add_scatter(x=daily["day"], y=[fc["baseline"] * d / dim for d in daily["day"]],
                        name=f"{fc['baseline_months']}-mo avg pace", yaxis="y2", mode="lines",
                        line=dict(color=COLORS["target"], dash="dash"))
    fig.update_layout(title=f"Daily living costs — {period.strftime('%B %Y')}",
                      xaxis_title="Day of month", yaxis=dict(title="Per day", tickformat="~s"),
                      yaxis2=dict(title="Running total", overlaying="y", side="right",
                                  tickformat="~s", showgrid=False))
    show_chart(fig, "pt_daily")

    c1, c2 = st.columns([3, 2])
    with c1:
        heat = weekday_heatmap(df)
        if heat.empty:
            st.caption("No dated living costs yet.")
        else:
            fig = px.imshow(heat, aspect="auto", color_continuous_scale="OrRd",
                            labels=dict(color="PKR"), title="Spend by weekday × month")
            show_chart(fig, "pt_heat", height=340, unified=False)
    with c2:
        dated = df[df["is_spend"] & df["dt"].notna()]
        if not dated.empty:
            span_days = pd.date_range(dated["dt"].min().normalize(), dated["dt"].max().normalize())
            weekday_counts = pd.Series(span_days.day_name()).value_counts()
            avg = (dated.groupby("weekday")["amount"].sum() / weekday_counts).reindex(WEEKDAYS).fillna(0)
            fig = px.bar(x=[d[:3] for d in avg.index], y=avg.values,
                         title="Average spend per weekday", labels={"x": "", "y": "PKR"})
            fig.update_traces(marker_color=COLORS["saved"])
            show_chart(fig, "pt_weekday", height=340, unified=False)

    month_rows = df[(df["period"] == period) & (df["type"] == "Expense")]
    if not month_rows.empty:
        st.markdown(f"**🔝 Largest expenses in {period.strftime('%B %Y')}**")
        top = month_rows.nlargest(10, "amount")[["dt", "category", "description", "amount"]]
        st.dataframe(top.rename(columns={"dt": "Date", "category": "Category",
                                         "description": "Description", "amount": "Amount"}),
                     hide_index=True,
                     column_config={"Date": st.column_config.DateColumn(format="DD MMM YYYY"),
                                    **pkr_columns("Amount")})


def render_recurring_analysis(df):
    st.caption("Charges that repeat in 3+ months with a steady amount — rent, bills, subscriptions. "
               "Matched on category + description (or exact amount when there is no description).")
    recurring = detect_recurring(df)
    if recurring.empty:
        st.info("No recurring charges detected yet. Adding consistent descriptions "
                "(e.g. “Netflix”, “Internet”) makes detection much more reliable.")
        return
    active = recurring[recurring["Active"]]
    c1, c2, c3 = st.columns(3)
    c1.metric("Active recurring charges", len(active), border=True)
    c2.metric("Monthly commitment", pkr_short(active["Yearly cost"].sum() / 12), border=True)
    c3.metric("Yearly commitment", pkr_short(active["Yearly cost"].sum()), border=True)
    st.dataframe(recurring, hide_index=True,
                 column_config={**pkr_columns("Typical amount", "Yearly cost"),
                                "Last charged": st.column_config.DateColumn(format="DD MMM YYYY"),
                                "Active": st.column_config.CheckboxColumn(help="Charged in the last 45 days")})


def render_anomaly_analysis(df, period):
    st.caption("Living-cost transactions at least 2 standard deviations above their category's "
               "normal and 1.5× its median. Categories need 5+ transactions for a baseline.")
    anomalies = detect_anomalies(df)
    spend = df[df["is_spend"] & df["dt"].notna()]
    if not spend.empty:
        plot = spend.copy()
        keys = set(zip(anomalies["dt"], anomalies["category"], anomalies["amount"]))
        plot["Unusual"] = [(d, c, a) in keys for d, c, a in zip(plot["dt"], plot["category"], plot["amount"])]
        fig = px.scatter(plot, x="dt", y="amount", color="Unusual", hover_data=["category", "description"],
                         color_discrete_map={True: COLORS["expense"], False: "#B8C4D0"},
                         title="Every living-cost transaction (unusual ones highlighted)",
                         labels={"dt": "", "amount": "PKR"})
        show_chart(fig, "anom_scatter", unified=False)
    if anomalies.empty:
        st.success("No unusual charges found. 🎉")
        return
    only_month = st.toggle(f"Only {period.strftime('%B %Y')}", key="anom_month_only")
    shown = anomalies[anomalies["period"] == period] if only_month else anomalies
    table = shown.drop(columns=["period", "z"]).rename(columns={
        "dt": "Date", "category": "Category", "description": "Description", "amount": "Amount",
        "typical": "Usual (median)", "times_typical": "× usual"})
    st.dataframe(table, hide_index=True,
                 column_config={"Date": st.column_config.DateColumn(format="DD MMM YYYY"),
                                **pkr_columns("Amount", "Usual (median)"),
                                "× usual": st.column_config.NumberColumn(format="%.1f×")})


def render_money_flow(df, period):
    month_df = df[df["period"] == period]
    flows = sankey_flows(month_df)
    if not flows["value"]:
        st.info(f"No income or expenses in {period.strftime('%B %Y')}.")
        return
    fig = go.Figure(go.Sankey(
        node=dict(label=flows["labels"], pad=18, thickness=16),
        link=dict(source=flows["source"], target=flows["target"], value=flows["value"]),
    ))
    fig.update_layout(title=f"Money flow — {period.strftime('%B %Y')}: income → budget bucket → category")
    show_chart(fig, "flow_sankey", height=520, unified=False)


def render_budget_tab(df, period):
    """Salary allocation buckets for the selected month (with rollover)."""
    st.caption("How your salary splits across the budget buckets: "
               + " · ".join(f"{BUCKET_EMOJIS[n]} {n} {p * 100:.0f}%" for n, p in BUDGET_ALLOCATIONS.items()))
    month_str = period.strftime("%B %Y")
    month_df = df[df["period"] == period]
    if month_df.empty:
        st.info(f"No transactions found for {month_str}.")
        return

    salary_income = month_df[(month_df["type"] == "Income") & (month_df["category"] == "Salary")]["amount"].sum()
    salary_key = f"salary_{month_str}"
    if salary_key not in st.session_state:
        st.session_state[salary_key] = float(to_currency(salary_income))
    salary = st.number_input("Monthly salary (PKR)", min_value=0.0, step=1000.0, key=salary_key,
                             help="Pre-filled from this month's Salary income. Edits stay in this session.")
    if salary <= 0:
        st.info("💡 Enter your monthly salary above (or record a **Salary** income for this month) "
                "to unlock allocation stats.")
        return

    actuals = compute_bucket_actuals(month_df)
    prev_period = period - 1
    prev_month_str = prev_period.strftime("%B %Y")
    prev_df = df[df["period"] == prev_period]
    prev_salary = float(to_currency(
        prev_df[(prev_df["type"] == "Income") & (prev_df["category"] == "Salary")]["amount"].sum()
    )) if not prev_df.empty else 0.0

    with st.expander("🔁 Rollover / carryover (zero-based budgeting)"):
        st.caption(f"Carry last month's leftover ({prev_month_str}) into this month's targets. "
                   "Fresh start = reset · Roll = surplus adds, deficit subtracts.")
        modes = {}
        rcols = st.columns(len(BUDGET_ALLOCATIONS))
        for i, bname in enumerate(BUDGET_ALLOCATIONS):
            with rcols[i]:
                modes[bname] = st.radio(
                    bname, [ROLLOVER_FRESH, ROLLOVER_ROLL],
                    format_func=lambda m: "Fresh start" if m == ROLLOVER_FRESH else "Roll ↔",
                    key=f"rollover_mode_{bname}_{month_str}")
    base_targets = {n: (to_currency(salary) * to_currency(p)).quantize(CENT, rounding=ROUND_HALF_UP)
                    for n, p in BUDGET_ALLOCATIONS.items()}
    if prev_salary > 0:
        prev_targets = {n: (to_currency(prev_salary) * to_currency(p)).quantize(CENT, rounding=ROUND_HALF_UP)
                        for n, p in BUDGET_ALLOCATIONS.items()}
        adjustments = compute_carryover_adjustments(compute_bucket_actuals(prev_df), prev_targets, modes)
    else:
        adjustments = {n: Decimal("0.00") for n in BUDGET_ALLOCATIONS}
        if any(m == ROLLOVER_ROLL for m in modes.values()):
            st.caption(f"⚠️ No Salary income found for {prev_month_str} — rollover needs last month's salary.")
    effective_targets = apply_carryover(base_targets, adjustments)

    spent_total = sum((_to_float(v) for v in actuals.values()), 0.0)
    target_total = sum((_to_float(v) for v in effective_targets.values()), 0.0)
    over = [n for n in BUDGET_ALLOCATIONS if _to_float(actuals.get(n)) > _to_float(effective_targets[n]) > 0]
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("💰 Salary", pkr_short(salary), border=True)
    k2.metric("💸 Allocated so far", pkr_short(spent_total), border=True)
    k3.metric("🧮 Utilisation", f"{safe_ratio(spent_total, target_total) * 100:.1f}%", border=True)
    k4.metric("🚦 Buckets over", f"{len(over)} / {len(BUDGET_ALLOCATIONS)}", border=True,
              delta=", ".join(over) if over else "all within target",
              delta_color="inverse" if over else "normal", delta_arrow="off")

    names = list(BUDGET_ALLOCATIONS)
    fig = go.Figure()
    fig.add_bar(y=names, x=[_to_float(effective_targets[n]) for n in names], name="Target",
                orientation="h", marker_color="#D5DEE8")
    fig.add_bar(y=names, x=[_to_float(actuals.get(n)) for n in names], name="Actual", orientation="h",
                marker_color=[COLORS["expense"] if n in over else COLORS["saved"] for n in names])
    fig.update_layout(title="Target vs actual by bucket", barmode="overlay",
                      xaxis_tickprefix="PKR ", xaxis_tickformat="~s", yaxis_autorange="reversed")
    fig.update_traces(selector=dict(name="Actual"), width=0.45)
    show_chart(fig, "bud_bars", height=300, unified=False)

    for name, pct in BUDGET_ALLOCATIONS.items():
        adj = adjustments.get(name, Decimal("0.00"))
        if adj != 0:
            st.caption(f"🔁 {name}: {format_pkr(adj)} carried from {prev_month_str}")
        render_bucket_progress(name, pct, float(effective_targets[name]), actuals.get(name, Decimal("0.00")),
                               year=period.year, month=period.month)

    st.subheader("📋 Allocation breakdown")
    alloc_frame = build_allocation_frame(salary, actuals)
    if any(adjustments.get(n, 0) != 0 for n in BUDGET_ALLOCATIONS):
        for idx, row in alloc_frame.iterrows():
            adj = float(to_currency(adjustments.get(row["Bucket"], 0)))
            alloc_frame.at[idx, "Target (PKR)"] = row["Target (PKR)"] + adj
            alloc_frame.at[idx, "Remaining (PKR)"] = alloc_frame.at[idx, "Target (PKR)"] - row["Actual (PKR)"]
            tgt = alloc_frame.at[idx, "Target (PKR)"]
            alloc_frame.at[idx, "Utilized"] = (
                f"{safe_ratio(row['Actual (PKR)'], tgt) * 100:.1f}%" if tgt > 0 else "—")
        st.caption("Targets include the rollover adjustments above.")
    st.dataframe(alloc_frame, hide_index=True,
                 column_config=pkr_columns("Target (PKR)", "Actual (PKR)", "Remaining (PKR)"))

    with st.expander("🗂️ What counts in each bucket"):
        for name, cats in BUCKET_CATEGORIES.items():
            cat_df = month_df[(month_df["type"] == "Expense") & (month_df["category"].isin(cats))]
            st.markdown(f"**{BUCKET_EMOJIS.get(name, '🎯')} {name}** — {', '.join(cats)}")
            if name == "Savings":
                debits = month_df[month_df["type"] == "Savings Debit"]["amount"].sum()
                st.caption(f"Savings Debits this month: {format_pkr(debits)}")
            if cat_df.empty:
                st.caption("No spending in this bucket yet.")
            else:
                cat_totals = cat_df.groupby("category")["amount"].sum().reset_index().sort_values(
                    "amount", ascending=False)
                st.dataframe(cat_totals, hide_index=True, column_config=pkr_columns("amount"))


def render_transactions_tab(df, notion_service):
    if df.empty:
        st.info("No transactions recorded yet.")
        return
    with st.container(border=True):
        f1, f2, f3 = st.columns([2, 2, 3])
        dated = df["dt"].dropna()
        min_d = dated.min().date() if not dated.empty else pkt_now().date()
        max_d = dated.max().date() if not dated.empty else pkt_now().date()
        with f1:
            # No key: bounds come from the data, so a new min/max yields a fresh widget.
            date_range = st.date_input("Date range", value=(min_d, max_d))
            types = st.multiselect("Type", ["Expense", "Income", "Savings Debit"], key="tx_types",
                                   placeholder="All types")
        with f2:
            categories = st.multiselect("Category", sorted(df["category"].unique().tolist()),
                                        key="tx_cats", placeholder="All categories")
            max_amount = float(df["amount"].max()) if df["amount"].max() > 0 else 1.0
            amount_range = st.slider("Amount (PKR)", 0.0, max_amount, (0.0, max_amount))
        with f3:
            query = st.text_input("Search description / category", key="tx_query",
                                  placeholder="e.g. groceries, netflix")
            sort_by = st.selectbox("Sort by", ["Newest first", "Oldest first", "Largest amount",
                                               "Smallest amount"], key="tx_sort")

    filtered = df.copy()
    if isinstance(date_range, (tuple, list)) and len(date_range) == 2:
        start, end = date_range
        in_range = filtered["dt"].dt.date.between(start, end)
        filtered = filtered[in_range | filtered["dt"].isna()] if (start, end) == (min_d, max_d) else filtered[in_range]
    if types:
        filtered = filtered[filtered["type"].isin(types)]
    if categories:
        filtered = filtered[filtered["category"].isin(categories)]
    filtered = filtered[filtered["amount"].between(amount_range[0], amount_range[1])]
    if query.strip():
        q = query.strip().lower()
        filtered = filtered[filtered["description"].str.lower().str.contains(q, regex=False)
                            | filtered["category"].str.lower().str.contains(q, regex=False)]
    order = {"Newest first": ("dt", False), "Oldest first": ("dt", True),
             "Largest amount": ("amount", False), "Smallest amount": ("amount", True)}[sort_by]
    filtered = filtered.sort_values(order[0], ascending=order[1], na_position="last")

    inc = filtered.loc[filtered["type"] == "Income", "amount"].sum()
    exp = filtered.loc[filtered["type"] == "Expense", "amount"].sum()
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Transactions", f"{len(filtered):,}", border=True)
    m2.metric("Income", pkr_short(inc), border=True)
    m3.metric("Expenses", pkr_short(exp), border=True)
    m4.metric("Net", pkr_short(inc - exp), border=True)

    table = filtered[["dt", "time", "type", "category", "amount", "description"]].rename(columns={
        "dt": "Date", "time": "Time", "type": "Type", "category": "Category", "amount": "Amount",
        "description": "Description"})
    st.dataframe(table, hide_index=True, height=420,
                 column_config={"Date": st.column_config.DateColumn(format="DD MMM YYYY"),
                                **pkr_columns("Amount")})
    st.download_button("⬇️ Download as CSV", table.to_csv(index=False).encode("utf-8"),
                       file_name=f"hexz_transactions_{pkt_now():%Y%m%d}.csv", mime="text/csv",
                       key="tx_csv")

    if not filtered.empty and len(filtered) > 1:
        c1, c2 = st.columns(2)
        with c1:
            by_type = filtered.groupby("type")["amount"].sum()
            fig = px.bar(x=by_type.index, y=by_type.values, color=by_type.index,
                         color_discrete_map={"Income": COLORS["income"], "Expense": COLORS["expense"],
                                             "Savings Debit": "#F3A712"},
                         title="Totals by type", labels={"x": "", "y": "PKR"})
            fig.update_layout(showlegend=False)
            show_chart(fig, "tx_types_chart", height=300, unified=False)
        with c2:
            by_cat = filtered.groupby("category")["amount"].sum().sort_values().tail(10)
            fig = px.bar(x=by_cat.values, y=by_cat.index, orientation="h", title="Top categories",
                         labels={"x": "PKR", "y": ""})
            show_chart(fig, "tx_cat_chart", height=300, unified=False)

    with st.expander("🗑️ Delete a transaction"):
        if filtered.empty:
            st.caption("No transactions match the filters.")
        else:
            options = filtered["id"].tolist()[:500]
            labels = {
                r["id"]: (f"{r['dt']:%d %b %Y}" if pd.notna(r["dt"]) else "No date")
                + f" · {r['type']} · {r['category']} · {format_pkr(r['amount'])}"
                + (f" · {r['description']}" if r["description"] else "")
                for _, r in filtered.head(500).iterrows()
            }
            target = st.selectbox("Transaction", options, format_func=lambda i: labels.get(i, i),
                                  key="tx_delete_target")
            confirm = st.checkbox("Yes, archive this transaction in Notion", key="tx_delete_confirm")
            if st.button("🗑 Delete", type="primary", disabled=not confirm, key="tx_delete_btn"):
                if notion_service.delete_transaction(target):
                    st.success("Transaction deleted.")
                    time.sleep(0.8)
                    st.rerun()


def render_year_tab(df):
    years = sorted({int(y) for y in df["year"].dropna().unique()}, reverse=True) if not df.empty else []
    if not years:
        st.info("No dated transactions yet — the yearly review needs transaction dates.")
        return
    year = st.selectbox("Year", years, key="year_review")
    yearly = df[df["year"] == year]
    cash = monthly_cashflow(df)
    cash_y = cash[[p.year == year for p in cash.index]]
    prev_cash = cash[[p.year == year - 1 for p in cash.index]]

    totals = cash_y.sum(numeric_only=True)
    prev_totals = prev_cash.sum(numeric_only=True) if not prev_cash.empty else None
    rate = safe_ratio(totals["saved"] - totals["savings_debit"], totals["income"])
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("💰 Income", pkr_short(totals["income"]), border=True,
              delta=delta_pkr(totals["income"], prev_totals["income"] if prev_totals is not None else None,
                              f" vs {year - 1}"))
    k2.metric("🛒 Living costs", pkr_short(totals["living"]), border=True, delta_color="inverse",
              delta=delta_pkr(totals["living"], prev_totals["living"] if prev_totals is not None else None,
                              f" vs {year - 1}"))
    k3.metric("🏦 Saved + invested", pkr_short(totals["saved"] - totals["savings_debit"] + totals["invested"]),
              border=True)
    k4.metric("📈 Savings rate", f"{rate * 100:.1f}%", border=True)

    labels = [p.strftime("%b") for p in cash_y.index]
    fig = go.Figure()
    fig.add_bar(x=labels, y=cash_y["income"], name="Income", marker_color=COLORS["income"])
    fig.add_bar(x=labels, y=cash_y["living"], name="Living costs", marker_color=COLORS["living"])
    fig.add_bar(x=labels, y=cash_y["saved"], name="Saved", marker_color=COLORS["saved"])
    fig.add_bar(x=labels, y=cash_y["invested"], name="Invested", marker_color=COLORS["invested"])
    fig.add_scatter(x=labels, y=cash_y["net"].cumsum(), name="Cumulative net", mode="lines+markers",
                    line=dict(color=COLORS["net"], width=3))
    fig.update_layout(title=f"{year} month by month", barmode="group",
                      yaxis_tickprefix="PKR ", yaxis_tickformat="~s")
    show_chart(fig, "yr_months")

    c1, c2 = st.columns(2)
    with c1:
        exp = yearly[yearly["type"] == "Expense"].groupby("category")["amount"].sum().sort_values()
        if not exp.empty:
            fig = px.bar(x=exp.values, y=exp.index, orientation="h", title="Expenses by category",
                         labels={"x": "PKR", "y": ""})
            fig.update_traces(marker_color=COLORS["expense"])
            show_chart(fig, "yr_exp", height=max(280, 30 * len(exp)), unified=False)
    with c2:
        inc = yearly[yearly["type"] == "Income"].groupby("category")["amount"].sum()
        if not inc.empty:
            fig = go.Figure(go.Pie(labels=inc.index, values=inc.values, hole=0.55))
            fig.update_layout(title="Income sources")
            show_chart(fig, "yr_inc", height=max(280, 30 * len(exp)) if not exp.empty else 300,
                       unified=False)

    salary_income = yearly[(yearly["type"] == "Income") & (yearly["category"] == "Salary")]["amount"].sum()
    if salary_income > 0:
        annual_actuals = compute_bucket_actuals(yearly)
        st.subheader("🎯 Annual allocation check")
        alloc_cols = st.columns(len(BUDGET_ALLOCATIONS))
        for i, (name, pct) in enumerate(BUDGET_ALLOCATIONS.items()):
            target = salary_income * pct
            actual = _to_float(annual_actuals.get(name, 0.0))
            ratio = safe_ratio(actual, target)
            with alloc_cols[i]:
                st.metric(f"{BUCKET_EMOJIS.get(name, '🎯')} {name}", f"{ratio * 100:.0f}%",
                          delta="Over" if ratio > 1.0 else "OK",
                          delta_color="inverse" if ratio > 1.0 else "normal")
                st.progress(min(ratio, 1.0))
                st.caption(f"PKR {actual:,.0f} / {target:,.0f}")

    yoy = yoy_comparison(df.assign(date=df["dt"]), int(year), type_filter="Expense")
    st.subheader(f"🪞 Year over year (vs {year - 1}, same months)")
    if yoy["months"]:
        c1, c2, c3 = st.columns(3)
        c1.metric(f"{year} expenses", pkr_short(yoy["current"]))
        c2.metric(f"{year - 1} expenses", pkr_short(yoy["previous"]))
        pct = yoy["pct_change"]
        c3.metric("Change", "—" if pct is None else f"{pct * 100:+.1f}%",
                  delta=f"{len(yoy['months'])} months compared", delta_color="off")
    else:
        st.caption("Not enough overlapping months with last year yet.")

    st.subheader("📋 Monthly table")
    table = cash_y.copy()
    table.index = [p.strftime("%B") for p in table.index]
    table = table.rename(columns={"income": "Income", "expense": "All expenses", "living": "Living costs",
                                  "saved": "Saved", "invested": "Invested", "savings_debit": "Savings debits",
                                  "net": "Net", "savings_rate": "Savings rate"})
    st.dataframe(table, column_config={**pkr_columns("Income", "All expenses", "Living costs", "Saved",
                                                     "Invested", "Savings debits", "Net"),
                                       "Savings rate": st.column_config.NumberColumn(format="percent")})


def main():
    """Main application entry point"""
    setup_page()

    auth = CookieAuth()

    if not auth.is_authenticated():
        with st.spinner("🔄 Initializing secure session..."):
            time.sleep(1.5)
        login_page(auth)
        return

    notion_service = NotionService()
    with st.spinner("Loading transactions…"):
        df = prepare_frame(notion_service.get_transactions())

    head, picker_col, refresh_col, logout_col = st.columns([4, 2, 1, 1], vertical_alignment="bottom")
    head.title(f"💰 Hi {st.session_state.get('name')}")
    with picker_col:
        period = render_period_picker(df)
    if refresh_col.button("🔄 Refresh", width="stretch"):
        st.cache_data.clear()
        st.rerun()
    if logout_col.button("🚪 Logout", width="stretch"):
        auth.logout()
        st.rerun()

    tabs = st.tabs(["➕ Add", "🏠 Overview", "🔬 Analysis", "🎯 Budget", "🧾 Transactions", "📅 Year in Review"])

    with tabs[0]:
        render_add_transaction_tab(notion_service)

    with tabs[1]:
        render_overview_tab(df, period)
    with tabs[2]:
        render_analysis_tab(df, period)
    with tabs[3]:
        render_budget_tab(df, period)
    with tabs[4]:
        render_transactions_tab(df, notion_service)
    with tabs[5]:
        render_year_tab(df)


if __name__ == "__main__":
    main()
