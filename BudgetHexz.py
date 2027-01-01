import calendar
import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import extra_streamlit_components as stx
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import pytz
import streamlit as st
from notion_client import Client


STYLE = """
<style>
    #MainMenu, header {visibility: hidden;}
    .block-container {padding-top: 1.5rem; padding-bottom: 4rem; max-width: 1200px;}
    h1 {font-size: 1.6rem !important; letter-spacing: -0.02em; padding: 0 !important;}
    h3 {font-size: 1.15rem !important; letter-spacing: -0.01em;}
    [data-testid="stMetricValue"] {font-size: 1.4rem; font-weight: 600; font-variant-numeric: tabular-nums;}
    [data-testid="stMetricLabel"] p {font-size: 0.85rem; opacity: 0.75;}
    .st-key-hero [data-testid="stMetricValue"] {font-size: 2.6rem; letter-spacing: -0.03em; line-height: 1.15;}
    .st-key-hero {background: color-mix(in srgb, #0F8F6E 9%, transparent); border-color: transparent;}

    /* Page navigation: a radio drawn as a row of pills that scrolls sideways on phones */
    .st-key-page [role="radiogroup"], .st-key-analysis_view [role="radiogroup"] {
        flex-wrap: nowrap; overflow-x: auto; gap: 0.25rem; scrollbar-width: none;}
    .st-key-page label[data-baseweb="radio"], .st-key-analysis_view label[data-baseweb="radio"] {
        padding: 0.45rem 0.95rem; margin: 0; border-radius: 999px; white-space: nowrap; flex-shrink: 0;
        cursor: pointer; transition: background 120ms ease;}
    .st-key-page label[data-baseweb="radio"] > div:first-child,
    .st-key-analysis_view label[data-baseweb="radio"] > div:first-child {display: none;}
    .st-key-page label[data-baseweb="radio"] > div:last-child,
    .st-key-analysis_view label[data-baseweb="radio"] > div:last-child {padding-left: 0;}
    .st-key-page label:hover, .st-key-analysis_view label:hover {
        background: color-mix(in srgb, currentColor 8%, transparent);}
    .st-key-page label:has(input:checked) {background: #0B7A5E;}
    .st-key-page label:has(input:checked) p {color: #fff; font-weight: 600;}
    .st-key-analysis_view label:has(input:checked) {background: color-mix(in srgb, currentColor 14%, transparent);}
    .st-key-page label:has(input:focus-visible), .st-key-analysis_view label:has(input:focus-visible) {
        outline: 2px solid #0F8F6E; outline-offset: -2px;}

    /* Progress bars follow the accent; over-budget buckets turn red */
    [data-testid="stProgress"] [role="progressbar"] > div > div > div {background-color: #0F8F6E;}
    [class*="st-key-over_"] [data-testid="stProgress"] [role="progressbar"] > div > div > div {
        background-color: #D0453B;}

    @media (max-width: 640px) {  /* headline figures two per row instead of one */
        [class*="st-key-kpis"] [data-testid="stHorizontalBlock"] {gap: 0.6rem;}
        [class*="st-key-kpis"] [data-testid="stColumn"] {min-width: calc(50% - 0.6rem); flex: 1 1 calc(50% - 0.6rem);}
        [class*="st-key-kpis"] [data-testid="stMetricValue"] {font-size: 1.15rem;}
        .st-key-hero [data-testid="stMetricValue"] {font-size: 2.1rem;}
    }

    button[kind="primary"], button[kind="primaryFormSubmit"] {
        background: #0B7A5E !important; border-color: #0B7A5E !important; color: #fff !important;}
    button[kind="primary"]:hover, button[kind="primaryFormSubmit"]:hover {background: #096650 !important;}
</style>
"""


def setup_page():
    """Configure Streamlit page settings"""
    st.set_page_config(
        page_title="Hexz Personal Budget Tracker",
        page_icon="💰",
        layout="wide",
        initial_sidebar_state="collapsed"
    )
    st.markdown(STYLE, unsafe_allow_html=True)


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

    def _sign(self, expires):
        """Signature only this app can make; changing the password or cookie_key voids old logins."""
        key = f"{self.cookie_key}:{self.password_hash}".encode()
        return hmac.new(key, f"{self.username}:{expires}".encode(), hashlib.sha256).hexdigest()

    def generate_token(self):
        """Login token: expiry time plus its signature"""
        expires = int(time.time()) + self.expiry_days * 86400
        return f"{expires}.{self._sign(expires)}"

    def verify_token(self, token):
        """True only for an unexpired token signed by this app"""
        expires, _, signature = str(token).partition(".")
        if not self.password_hash or not (expires.isascii() and expires.isdigit()):
            return False
        return (hmac.compare_digest(signature.encode(), self._sign(expires).encode())
                and int(expires) > time.time())

    def verify_password(self, password):
        """Verify password against hash"""
        return hmac.compare_digest(hash_password(password).encode(), self.password_hash.encode())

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
    "Salary", "Freelance", "SaaS", "Bonus", "Investment", "Gift", "Other"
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

# Buckets where reaching the target is the aim, not a limit
SAVING_BUCKETS = ("Pro Investments", "Savings")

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


def build_allocation_frame(salary, actuals, allocations=None, targets=None):
    """Allocation summary; Decimal arithmetic, floats only for display compat.

    `targets` overrides the plain share-of-income targets (used for carry-over).
    """
    salary_dec = to_currency(salary)
    rows = []
    for name, pct in (allocations or BUDGET_ALLOCATIONS).items():
        target = to_currency(targets[name] if targets else salary_dec * to_currency(pct))
        actual = to_currency(actuals.get(name, 0) if actuals else 0)
        ratio = safe_ratio(actual, target)
        rows.append({
            "Bucket": name,
            "Allocation": f"{_to_float(pct) * 100:.0f}%",
            "Target (PKR)": float(target),
            "Actual (PKR)": float(actual),
            "Remaining (PKR)": float(target - actual),
            "Utilized": f"{ratio * 100:.1f}%" if target > 0 else "—",
        })
    return pd.DataFrame(rows, columns=[
        "Bucket", "Allocation", "Target (PKR)", "Actual (PKR)",
        "Remaining (PKR)", "Utilized",
    ])


# --- Spending pace ---
def days_in_month(year: int, month: int) -> int:
    return calendar.monthrange(int(year), int(month))[1]


def pace_info(year: int, month: int, today=None) -> dict:
    """days_elapsed/days_in_month pace ratio; past=1.0, future=0.0, current=day/dim."""
    dim = days_in_month(year, month)
    if today is None:
        today = pkt_now().date()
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


def render_bucket_progress(name, pct, target, actual, projected=None):
    """One bucket: progress bar, what's left, and where it's heading.

    `projected` is the month-end estimate for the current month, or None. For
    savings and investments reaching the target is the aim, so going past it
    is never shown as overspending.
    """
    target, actual = _to_float(target), _to_float(actual)
    ratio = safe_ratio(actual, target)
    saving = name in SAVING_BUCKETS
    gap = target - actual
    if target <= 0:
        status = ":gray[No target]"
    elif saving:
        status = ":green[Target reached]" if ratio >= 1 else f"{pkr_round(gap)} still to move"
    elif ratio > 1:
        status = f":red[Over by {pkr_round(-gap)}]"
    elif projected is not None and projected > target:
        status = f":orange[Heading over: about {pkr_round(projected)} by month-end]"
    elif ratio >= 0.9:
        status = f":orange[Close to the limit: {pkr_round(gap)} left]"
    else:
        status = f":green[On track: {pkr_round(gap)} left]"
    over = not saving and target > 0 and ratio > 1
    with st.container(border=True, key=f"{'over' if over else 'bucket'}_{name}"):
        split_row(f"**{BUCKET_EMOJIS.get(name, '🎯')} {name}** · {pct * 100:.0f}%",
                  f"**{pkr_short(actual)}** of {pkr_short(target)} ({ratio * 100:.0f}%)")
        st.progress(min(max(ratio, 0.0), 1.0))
        st.markdown(f":small[{status}]")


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

    def get_transactions(self, month=None):
        """All rows (optionally one month's), or None when Notion can't be reached."""
        try:
            return self._fetch_rows(month)
        except Exception as e:
            st.error(f"Error fetching transactions: {e}")
            return None

    @st.cache_data(ttl=300)
    def _fetch_rows(_self, month=None):
        """
        Fetch transactions from Notion with optional month filter.

        Args:
            month: Filter by month string (e.g., "January 2026"). If None, fetches all transactions.
        """
        transactions = []
        has_more = True
        start_cursor = None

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
                    # Long text is stored in several segments; settings need all of them.
                    "description": "".join(part["plain_text"] for part in props["Description"]["rich_text"]),
                })

            has_more = data.get("has_more", False)
            start_cursor = data.get("next_cursor")

        return transactions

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

    def save_setting(self, setting_type, name, data, page_id=None):
        """Create or update a goal, subscription or income split (stored as JSON)."""
        text = json.dumps(data, ensure_ascii=False)
        properties = {
            "Name": {"title": [{"text": {"content": f"{setting_type} - {name}"}}]},
            "Type": {"select": {"name": setting_type}},
            "Category": {"rich_text": [{"text": {"content": name}}]},
            # Notion allows 2000 characters per text segment.
            "Description": {"rich_text": [{"text": {"content": text[i:i + 1900]}}
                                          for i in range(0, len(text), 1900)]},
        }
        try:
            if page_id:
                self.client.pages.update(page_id, properties=properties)
            else:
                self.client.pages.create(parent={"data_source_id": self.datasource_id}, properties=properties)
            st.cache_data.clear()
            return True
        except Exception as e:
            st.error(f"Error saving {name}: {e}")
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


def flash(message):
    """Show a toast after the next rerun."""
    st.session_state["flash"] = message


@st.dialog("Add a transaction", on_dismiss="ignore")
def add_transaction_dialog(notion_service, goals):
    render_add_transaction(notion_service, goals)


def render_add_transaction(notion_service, goals=()):
    now_pkt = pkt_now()
    transaction_type = st.segmented_control(
        "Type", ["Expense", "Income", "Savings Debit"], default="Expense", key="add_type") or "Expense"
    if transaction_type == "Expense":
        category = st.selectbox("Category", EXPENSE_CATEGORIES, key="add_cat_expense")
    elif transaction_type == "Income":
        category = st.selectbox("Category", INCOME_CATEGORIES, key="add_cat_income")
    else:
        st.caption("Money spent out of your savings. It's deducted from your savings balance.")
        category = st.selectbox("Spending category", SAVINGS_DEBIT_CATEGORIES, key="add_cat_debit")

    tag = None
    if goals and (transaction_type == "Savings Debit" or category == "Savings"):
        names = {g["tag"]: g["name"] for g in goals}
        tag = st.selectbox("Goal", [None, *names], key="add_goal",
                           format_func=lambda t: names.get(t, "Not for a specific goal"))

    with st.form("transaction_form", clear_on_submit=False, border=False):
        amount = st.number_input("Amount (PKR)", min_value=0, step=50, value=None, placeholder="0")
        description = st.text_input("Description (optional)", max_chars=1500,
                                    placeholder="e.g. Netflix, groceries",
                                    help="Use the same wording each time so repeat charges are recognised.")
        c1, c2 = st.columns(2)
        transaction_date = c1.date_input("Date", now_pkt.date(), key="transaction_date")
        transaction_time = c2.time_input("Time", now_pkt.time(), key="transaction_time")
        b1, b2 = st.columns(2)
        submitted = b1.form_submit_button("Save", type="primary", width="stretch")
        preview = b2.form_submit_button("Preview", width="stretch")

    if preview:
        sign = "+" if transaction_type == "Income" else "−"
        st.info(f"{transaction_type} · {category} · {sign}{format_pkr(amount)} · "
                f"{transaction_date:%d %b %Y} at {transaction_time:%I:%M %p}")
    if submitted:
        if not amount:
            st.warning("Enter an amount above 0.")
        elif notion_service.save_transaction(transaction_type, category, transaction_date, transaction_time,
                                             amount, tag_description(description, tag) if tag else description):
            flash(f"Saved {transaction_type} · {category} · {format_pkr(amount)}")
            st.rerun()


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
COLORS = {  # mid-tones that read on both the light and dark theme
    "income": "#2E9E6B",
    "expense": "#DB6443",
    "living": "#DB6443",
    "net": "#7C83DB",
    "saved": "#3F8FC4",
    "invested": "#9A6CC2",
    "target": "#9AA0A6",
}
SERIES_COLORS = ["#2E9E6B", "#3F8FC4", "#E0A030", "#9A6CC2", "#DB6443", "#4FB3A9", "#C2608F", "#8A9A3B", "#9AA0A6"]
CATEGORY_COLORS = {  # fixed, so a category keeps its colour on every chart
    "Rent": "#3F8FC4", "Bills & Utilities": "#4FB3A9", "Food & Dining": "#DB6443", "Transportation": "#E0A030",
    "Shopping": "#C2608F", "Entertainment": "#9A6CC2", "Healthcare": "#2E9E6B", "Education": "#7C83DB",
    "Other": "#8A9A3B", "Everything else": "#9AA0A6",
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


def build_insights(df, period, today=None, savings_target: float = DEFAULT_SAVINGS_RATE_TARGET,
                   commitments=None, goals=()) -> list:
    """Plain-language findings for the selected month, most useful first."""
    insights = []
    if df is None or df.empty or period is None:
        return insights
    if commitments is None:
        commitments = build_commitments(df, today=today)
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
                                  f"{savings_target * 100:.0f}% target — about {pkr_round(gap)} short."))
    if row is not None and row["expense"] > row["income"] > 0:
        insights.append(("🔻", f"You spent **{pkr_round(row['expense'] - row['income'])}** more than you earned."))

    fc = forecast_period(df, period, today=today, commitments=commitments)
    if fc["is_current_month"] and fc["vs_baseline"] is not None and fc["baseline_months"] >= 2:
        direction = "above" if fc["vs_baseline"] > 0 else "below"
        icon = "🔥" if fc["vs_baseline"] > 0.10 else "📉" if fc["vs_baseline"] < -0.05 else "➖"
        insights.append((icon, f"At today's pace, living costs reach **{pkr_round(fc['projected'])}** "
                               f"by month-end — {abs(fc['vs_baseline']) * 100:.0f}% {direction} your "
                               f"{fc['baseline_months']}-month average."))
        if fc["daily_allowance"]:
            insights.append(("🎯", f"To stay at your average, keep daily spend under "
                                  f"**{pkr_round(fc['daily_allowance'])}** for the remaining {fc['days_left']} day(s)."))

    spend = df[df["is_spend"] & (df["period"] == period)]
    if not spend.empty:
        by_cat = spend.groupby("category")["amount"].sum().sort_values(ascending=False)
        share = by_cat.iloc[0] / by_cat.sum() if by_cat.sum() > 0 else 0
        insights.append(("🏷️", f"**{by_cat.index[0]}** was the biggest living cost at "
                              f"{share * 100:.0f}% ({pkr_round(by_cat.iloc[0])})."))

    movers = category_movers(df, period)
    movers = movers[movers["Last month"] > 0]
    if not movers.empty:
        top = movers.iloc[0]
        if abs(top["Change"]) > 0:
            word = "up" if top["Change"] > 0 else "down"
            insights.append(("📊", f"**{top['Category']}** is {word} {abs(top['Change %']) * 100:.0f}% "
                                  f"({'+' if top['Change'] > 0 else '-'}{pkr_round(abs(top['Change']))}) vs last month."))

    anomalies = detect_anomalies(df)
    month_anoms = anomalies[anomalies["period"] == period]
    if not month_anoms.empty:
        worst = month_anoms.iloc[0]
        insights.append(("🚨", f"{len(month_anoms)} unusual charge(s) this month — largest: "
                              f"{pkr_round(worst['amount'])} on {worst['category']} "
                              f"({worst['times_typical']:.1f}× your usual)."))

    active = active_commitments(commitments)
    if active:
        yearly = sum(c["yearly"] for c in active)
        insights.append(("🔁", f"{len(active)} recurring charge(s) cost about **{pkr_round(yearly / 12)}/month** "
                              f"({pkr_round(yearly)}/year)."))
    for goal in goals:
        progress = goal_progress(goal, df, today=today)
        if progress["status"] == "behind":
            insights.append(("⏳", f"**{goal['name']}** needs {pkr_round(progress['required'])} a month to finish on "
                                  f"time; you're adding {pkr_round(progress['pace'])}."))

    if fc["days_elapsed"] > 0 and not df[df["period"] == period].empty:
        days = daily_spend(df, period).head(fc["days_elapsed"])
        no_spend = int((days["spent"] == 0).sum())
        if no_spend:
            insights.append(("🌱", f"{no_spend} no-spend day(s) out of {fc['days_elapsed']}."))
    return insights


# ---------------------------------------------------------------------------
# Saved settings: goals, subscriptions and the income split.
# Each one is a row in the same Notion source with its own Type and the values as
# JSON in Description. Month stays blank, so the monthly summary email (which
# filters on Month and only counts Income/Expense) never sees these rows.
# ---------------------------------------------------------------------------
GOAL_TYPE = "Budget Goal"
SUBSCRIPTION_TYPE = "Budget Subscription"
SPLIT_TYPE = "Budget Split"
SETTING_TYPES = (GOAL_TYPE, SUBSCRIPTION_TYPE, SPLIT_TYPE)
SPLIT_BASES = {"salary": "Salary only", "income": "All income"}


def separate_settings(rows):
    """Split raw Notion rows into (transactions, settings).

    settings = {Type: [dict, ...]}, each dict carrying its Notion `page_id`.
    Rows whose JSON can't be read are skipped rather than breaking the app.
    """
    transactions, settings = [], {t: [] for t in SETTING_TYPES}
    for row in rows or []:
        if row.get("type") not in SETTING_TYPES:
            transactions.append(row)
            continue
        try:
            data = json.loads(row.get("description") or "")
        except ValueError:
            continue
        if isinstance(data, dict):
            settings[row["type"]].append({**data, "page_id": row["id"]})
    return transactions, settings


def read_split(saved) -> dict:
    """Saved split as {"allocations", "base", "page_id"}; defaults when missing or invalid."""
    for item in saved or []:
        shares = item.get("shares")
        if valid_shares(shares):
            base = item.get("base")
            return {"allocations": {b: shares[b] / 100 for b in BUDGET_ALLOCATIONS},
                    "base": base if base in SPLIT_BASES else "salary",
                    "page_id": item.get("page_id")}
    page_id = saved[0].get("page_id") if saved else None
    return {"allocations": dict(BUDGET_ALLOCATIONS), "base": "salary", "page_id": page_id}


def valid_shares(shares) -> bool:
    """Whole percentages, one per bucket, adding up to exactly 100."""
    return (isinstance(shares, dict) and set(shares) == set(BUDGET_ALLOCATIONS)
            and all(isinstance(v, int) and v >= 0 for v in shares.values())
            and sum(shares.values()) == 100)


def split_base_amount(frame, base) -> float:
    """Income that the split applies to: Salary only, or every income source."""
    if frame is None or frame.empty:
        return 0.0
    mask = frame["type"] == "Income"
    if base != "income":
        mask &= frame["category"] == "Salary"
    return float(_series_decimal_sum(frame.loc[mask, "amount"]))


def income_by_source(df, period) -> pd.DataFrame:
    """This month's income per source, its share, and the average of the 3 months before."""
    cols = ["Source", "This month", "Share", "3-month average"]
    income = df[df["type"] == "Income"]
    now = income[income["period"] == period].groupby("category")["amount"].sum()
    before = income[income["period"].isin([period - k for k in (1, 2, 3)])]
    average = before.groupby("category")["amount"].sum() / max(before["period"].nunique(), 1)
    both = pd.concat([now.rename("This month"), average.rename("3-month average")], axis=1).fillna(0.0)
    if both.empty:
        return pd.DataFrame(columns=cols)
    both["Share"] = both["This month"] / both["This month"].sum() if both["This month"].sum() > 0 else 0.0
    both = both.sort_values(["This month", "3-month average"], ascending=False)
    return both.rename_axis("Source").reset_index()[cols]


# --- Recurring charges and subscriptions ---
CYCLE_MONTHS = {"Monthly": 1, "Quarterly": 3, "Yearly": 12}
CYCLES = ["Weekly", *CYCLE_MONTHS]
CHARGES_PER_YEAR = {"Weekly": 52, "Monthly": 12, "Quarterly": 4, "Yearly": 1}
KIND_SUBSCRIPTION, KIND_BILL, KIND_HABIT = "Subscription", "Fixed bill", "Repeat purchase"
SUBSCRIPTION_NAMES = re.compile(
    r"\b(netflix|spotify|youtube|icloud|apple|google one|chatgpt|openai|claude|prime|disney|"
    r"hbo|hulu|adobe|canva|notion|github|figma|microsoft 365|office 365|dropbox|playstation|"
    r"ps plus|xbox|game pass|linkedin|audible|tapmad|gym|vpn|domain|hosting|membership|"
    r"subscriptions?)\b", re.IGNORECASE)
BILL_NAMES = re.compile(r"\b(loan|emi|instal?lments?|insurance|committee|fees?)\b", re.IGNORECASE)


def recurring_key(df) -> pd.Series:
    """Identity of a repeating charge: category + description, or + amount without one."""
    desc = df["description"].str.strip().str.lower()
    amount = "≈" + df["amount"].round(0).astype(int).astype(str)
    return df["category"] + "|" + desc.where(desc != "", amount)


def infer_cycle(dates):
    """Billing cycle from the median gap between charge dates; None when irregular."""
    days = sorted(set(pd.Series(dates).dropna().dt.normalize()))
    if len(days) < 2:
        return None
    gap = pd.Series(days).diff().dt.days.median()
    for cycle, low, high in (("Weekly", 6, 8), ("Monthly", 26, 35),
                             ("Quarterly", 80, 100), ("Yearly", 345, 385)):
        if low <= gap <= high:
            return cycle
    return None


def classify_recurring(name, category, cycle, per_month) -> str:
    if SUBSCRIPTION_NAMES.search(name):
        return KIND_SUBSCRIPTION
    if category in ("Rent", "Bills & Utilities") or BILL_NAMES.search(name):
        return KIND_BILL
    if category in ("Food & Dining", "Transportation") or cycle in (None, "Weekly") or per_month > 1.3:
        return KIND_HABIT
    return KIND_SUBSCRIPTION


def previous_price(charges, today):
    """The old price after a recent change, or None.

    Only counts a move of 2% or more in the last 60 days from a price that had
    held steady, so bills that vary every month don't raise a notice each time.
    """
    charges = charges.dropna(subset=["dt"])
    values, days = charges["amount"].tolist(), charges["dt"].tolist()
    start = len(values) - 1
    while start > 0 and values[start - 1] == values[-1]:
        start -= 1
    if start < 1 or days[start] < pd.Timestamp(today) - pd.Timedelta(days=60):
        return None
    old = values[start - 1]
    steady = start == 1 or values[start - 2] == old
    return old if steady and old > 0 and abs(values[-1] - old) / old >= 0.02 else None


def detect_recurring(df, min_months: int = 3, max_cv: float = 0.15, today=None) -> pd.DataFrame:
    """Find repeating charges (rent, subscriptions, bills).

    A charge is recurring when the same category + description (or, with no
    description, the same exact amount) shows up in at least `min_months`
    different months and its amount is stable: coefficient of variation <= max_cv,
    or a once-a-month charge that only stepped between a few prices. Known
    subscription names and yearly charges need just two.
    """
    cols = ["Name", "Category", "Typical amount", "Months seen", "Last charged", "Yearly cost",
            "Active", "Cycle", "Kind", "Previous amount", "key"]
    work = df[df["is_spend"] & df["period"].notna()].copy() if df is not None and not df.empty else None
    if work is None or work.empty:
        return pd.DataFrame(columns=cols)
    work["key"] = recurring_key(work)
    now = pd.Timestamp(today if today is not None else pkt_now().date())
    rows = []
    for key, grp in work.groupby("key"):
        months_seen = grp["period"].nunique()
        if months_seen < 2:
            continue
        category = grp["category"].iloc[-1]
        described = grp["description"].iloc[-1].strip()
        name = described or category
        per_month = len(grp) / months_seen
        cycle = infer_cycle(grp["dt"])
        known = bool(described) and (cycle == "Yearly" or bool(SUBSCRIPTION_NAMES.search(name)))
        if months_seen < (2 if known else min_months):
            continue
        amounts = grp["amount"]
        mean = amounts.mean()
        if mean <= 0:
            continue
        once = per_month <= 1.3
        stable = amounts.std(ddof=0) / mean <= max_cv
        stepped = bool(described) and once and amounts.round(2).nunique() <= len(grp) // 2
        if not (stable or stepped):
            continue
        typical = float(amounts.iloc[-1] if once else amounts.median())
        if cycle:
            per_year = CHARGES_PER_YEAR[cycle]
        else:
            span = (grp["period"].max() - grp["period"].min()).n + 1
            per_year = len(grp) / span * 12
        last = grp["dt"].max()
        quiet_days = max(45, 1.5 * 365 / CHARGES_PER_YEAR.get(cycle, 12))
        rows.append({
            "Name": name,
            "Category": category,
            "Typical amount": typical,
            "Months seen": int(months_seen),
            "Last charged": last.date() if pd.notna(last) else None,
            "Yearly cost": round(typical * per_year, 2),
            "Active": bool(pd.notna(last) and last >= now - pd.Timedelta(days=quiet_days)),
            "Cycle": cycle or "Irregular",
            "Kind": classify_recurring(name, category, cycle, per_month),
            "Previous amount": previous_price(grp, now) if once else None,
            "key": key,
        })
    if not rows:
        return pd.DataFrame(columns=cols)
    return pd.DataFrame(rows, columns=cols).sort_values("Yearly cost", ascending=False).reset_index(drop=True)


def parse_day(value):
    """ISO text -> date, or None."""
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def due_dates(anchor, cycle, start, end) -> list:
    """Every due date in [start, end], counting forward from `anchor`.

    Each date is computed from the anchor, so a charge on the 31st goes
    Jan 31 -> Feb 28 -> Mar 31 instead of sticking to the 28th.
    """
    if anchor is None or cycle not in CYCLES:
        return []
    found, k = [], 0
    while True:
        if cycle == "Weekly":
            due = anchor + timedelta(days=7 * k)
        else:
            months = anchor.month - 1 + CYCLE_MONTHS[cycle] * k
            year, month = anchor.year + months // 12, months % 12 + 1
            due = date(year, month, min(anchor.day, days_in_month(year, month)))
        if due > end:
            return found
        if due >= start:
            found.append(due)
        k += 1


def matching_charges(df, item) -> pd.DataFrame:
    """Ledger rows paying for a saved subscription: same detected key, or its name in the description."""
    spend = df[df["is_spend"] & (df["category"] == item["category"])]
    if spend.empty:
        return spend
    named = spend["description"].str.contains(
        rf"(?<!\w){re.escape(item['name'])}(?!\w)", case=False, regex=True)
    return spend[named | (recurring_key(spend) == item.get("key"))]


def build_commitments(df, saved=(), today=None) -> list:
    """Saved subscriptions merged with detected ones, one dict per charge.

    state: "active", "cancelled" or "hidden" (set by the user), "stopped"
    (detected, but not charged lately).
    """
    today = today or pkt_now().date()
    items, claimed = [], set()
    for entry in saved or []:
        if not entry.get("name") or entry.get("cycle") not in CYCLES:
            continue
        item = {"name": str(entry["name"]), "category": entry.get("category") or "Other",
                "kind": entry.get("kind") or KIND_SUBSCRIPTION, "cycle": entry["cycle"],
                "amount": float(to_currency(entry.get("amount"))), "anchor": parse_day(entry.get("anchor")),
                "state": entry.get("state") or "active", "key": entry.get("key"),
                "page_id": entry.get("page_id"), "updated": entry.get("updated"),
                "cancelled_on": entry.get("cancelled_on")}
        charges = matching_charges(df, item)
        claimed |= set(recurring_key(charges)) if not charges.empty else set()
        claimed.add(item["key"])
        dated = charges.dropna(subset=["dt"])
        item["last_charged"] = dated["dt"].max().date() if not dated.empty else None
        item["previous"] = previous_price(dated, today)
        updated = parse_day(item["updated"])
        if item["last_charged"] and updated and item["last_charged"] > updated:
            latest = float(dated["amount"].iloc[-1])
            first_since_saving = (dated["dt"] > pd.Timestamp(updated)).sum() == 1
            if first_since_saving and abs(latest - item["amount"]) >= 0.02 * item["amount"] > 0:
                item["previous"] = item["amount"]
            item["amount"] = latest
        cancelled = parse_day(item["cancelled_on"])
        item["charged_after_cancel"] = bool(item["state"] == "cancelled" and cancelled
                                            and item["last_charged"] and item["last_charged"] > cancelled)
        item["yearly"] = round(item["amount"] * CHARGES_PER_YEAR[item["cycle"]], 2)
        items.append(item)

    for row in detect_recurring(df, today=today).to_dict("records"):
        if row["key"] in claimed:
            continue
        previous = row["Previous amount"]
        items.append({
            "name": row["Name"], "category": row["Category"], "kind": row["Kind"], "cycle": row["Cycle"],
            "amount": row["Typical amount"], "anchor": row["Last charged"],
            "state": "active" if row["Active"] else "stopped", "key": row["key"], "page_id": None,
            "last_charged": row["Last charged"], "yearly": row["Yearly cost"],
            "previous": previous if pd.notna(previous) else None, "charged_after_cancel": False,
        })
    for item in items:
        upcoming = due_dates(item["anchor"], item["cycle"], today, today + timedelta(days=370))
        item["next_due"] = next((d for d in upcoming if not is_paid(item, d)), None)
    return sorted(items, key=lambda i: -i["yearly"])


def is_paid(item, due) -> bool:
    """True when the last logged charge covers `due` (allowing it to land a little early)."""
    early = timedelta(days=3 if item["cycle"] == "Weekly" else 7)
    return bool(item.get("last_charged") and item["last_charged"] >= due - early)


def active_commitments(commitments) -> list:
    return [c for c in commitments or [] if c["state"] == "active" and c["kind"] != KIND_HABIT]


def charges_due(commitments, start, end) -> list:
    """Unpaid (date, commitment) pairs between two dates, soonest first."""
    pairs = [(due, item) for item in active_commitments(commitments)
             for due in due_dates(item["anchor"], item["cycle"], start, end) if not is_paid(item, due)]
    return sorted(pairs, key=lambda p: (p[0], p[1]["name"]))


def fixed_mask(df, commitments) -> pd.Series:
    """Living costs that are fixed commitments; rent always counts."""
    fixed = df["is_spend"] & (df["category"] == "Rent")
    for item in active_commitments(commitments):
        fixed |= df.index.isin(matching_charges(df, item).index)
    return fixed


def month_bounds(period):
    return date(period.year, period.month, 1), date(period.year, period.month, days_in_month(period.year, period.month))


def project_variable(spent, typical_month, pace) -> float:
    """Month-end day-to-day spending from what's spent so far.

    The remaining days run at a blend of this month's rate and a typical month.
    Early on the typical month dominates, so one big shop on day 2 doesn't turn
    into a huge forecast.
    """
    if pace <= 0:
        return float(typical_month)
    run_rate = spent / pace
    rate = pace * run_rate + (1 - pace) * typical_month if typical_month > 0 else run_rate
    return spent + (1 - pace) * rate


def forecast_period(df, period, today=None, commitments=None) -> dict:
    """Month-end living-cost forecast.

    Fixed charges already paid + fixed charges still due + day-to-day spending
    projected to month-end. Compared with the average of the 3 months before
    `period`; the daily allowance is what keeps the month at that average.
    """
    today = today or pkt_now().date()
    info = pace_info(period.year, period.month, today=today)
    if commitments is None:
        commitments = build_commitments(df, today=today)
    spend = df[df["is_spend"]]
    fixed = fixed_mask(df, commitments)[df["is_spend"]]
    spent = float(spend.loc[spend["period"] == period, "amount"].sum())
    past = [period - k for k in (1, 2, 3) if (spend["period"] == period - k).any()]
    in_past = spend["period"].isin(past)
    baseline = float(spend.loc[in_past, "amount"].sum()) / len(past) if past else 0.0
    typical_variable = float(spend.loc[in_past & ~fixed, "amount"].sum()) / len(past) if past else 0.0
    variable = float(spend.loc[(spend["period"] == period) & ~fixed, "amount"].sum())
    elapsed, still_due, allowance, days_left = info["days_elapsed"], 0.0, None, 0
    if info["is_current_month"]:
        days_left = info["days_in_month"] - elapsed
        still_due = sum(item["amount"] for _, item in charges_due(commitments, *month_bounds(period)))
        projected = (spent - variable) + still_due + project_variable(
            variable, typical_variable, info["pace_ratio"])
        if days_left > 0 and baseline > 0:
            allowance = max(baseline - spent - still_due, 0.0) / days_left
    else:
        projected = spent if info["pace_ratio"] >= 1.0 else None
    return {
        "spent": round(spent, 2),
        "projected": round(projected, 2) if projected is not None else None,
        "still_due": round(still_due, 2),
        "baseline": round(baseline, 2),
        "baseline_months": len(past),
        "daily_burn": round(variable / elapsed, 2) if elapsed else 0.0,
        "days_elapsed": elapsed,
        "days_in_month": info["days_in_month"],
        "days_left": days_left,
        "daily_allowance": round(allowance, 2) if allowance is not None else None,
        "is_current_month": info["is_current_month"],
        "vs_baseline": (projected - baseline) / baseline if projected is not None and baseline > 0 else None,
    }


def project_buckets(df, period, actuals, commitments, today=None) -> dict:
    """Projected month-end total per bucket.

    Savings and investments are one-off transfers, so they stay at their actual.
    """
    today = today or pkt_now().date()
    info = pace_info(period.year, period.month, today=today)
    result = {bucket: _to_float(actuals.get(bucket)) for bucket in BUCKET_CATEGORIES}
    if not info["is_current_month"]:
        return result
    fixed = fixed_mask(df, commitments)
    due = charges_due(commitments, *month_bounds(period))
    past = [period - k for k in (1, 2, 3) if (df["is_spend"] & (df["period"] == period - k)).any()]
    for bucket, cats in BUCKET_CATEGORIES.items():
        if bucket in SAVING_BUCKETS:
            continue
        day_to_day = df[df["is_spend"] & df["category"].isin(cats) & ~fixed]
        variable = float(day_to_day.loc[day_to_day["period"] == period, "amount"].sum())
        typical = float(day_to_day.loc[day_to_day["period"].isin(past), "amount"].sum()) / max(len(past), 1)
        result[bucket] += (project_variable(variable, typical, info["pace_ratio"]) - variable
                           + sum(i["amount"] for _, i in due if i["category"] in cats))
    return result


def usual_amount(amounts) -> float:
    """Median of the months that had any income; 0 when none did."""
    amounts = [float(a) for a in amounts if a > 0]
    return float(pd.Series(amounts).median()) if amounts else 0.0


def left_to_spend(df, period, commitments, allocations, today=None, base="salary"):
    """What's free to spend for the rest of the current month; None for other months.

    Income (or the usual income, until this month's arrives) minus what's spent,
    saved and invested, minus charges still due, minus what the income split
    still wants moved into savings and investments (the same shortfall the Budget
    page shows, so `base` decides which income the split applies to).
    """
    today = today or pkt_now().date()
    if (today.year, today.month) != (period.year, period.month):
        return None
    cash = monthly_cashflow(df)
    row = cash.loc[period] if period in cash.index else pd.Series(0.0, index=cash.columns)
    usual = usual_amount(cash.loc[period - k, "income"] for k in (1, 2, 3) if period - k in cash.index)
    income = max(float(row["income"]), usual)
    if income <= 0:
        return None
    moved = float(row["saved"] + row["invested"])
    month_df = df[df["period"] == period]
    to_split = max(split_base_amount(month_df, base), usual_amount(
        split_base_amount(df[df["period"] == period - k], base) for k in (1, 2, 3)))
    actuals = compute_bucket_actuals(month_df)
    to_move = sum(max(to_split * allocations[b] - float(actuals[b]), 0.0) for b in SAVING_BUCKETS)
    due = sum(item["amount"] for _, item in charges_due(commitments, *month_bounds(period)))
    left = income - float(row["living"]) - moved - due - to_move
    days = days_in_month(period.year, period.month) - today.day + 1
    return {"left": round(left, 2), "per_day": round(max(left, 0.0) / days, 2), "days": days,
            "income": round(income, 2), "income_is_usual": float(row["income"]) < usual,
            "spent": float(row["living"]), "due": round(due, 2), "moved": moved, "to_move": round(to_move, 2)}


# --- Goals ---
DAYS_PER_MONTH = 365.25 / 12


def clean_goal_name(name) -> str:
    return " ".join(str(name or "").replace("[", "").replace("]", "").split())


def tag_description(description, tag) -> str:
    """Mark a transaction as belonging to a goal, readably: "bonus [Umrah]"."""
    return f"{(description or '').strip()} [{tag}]".strip()


def goal_entries(df, tag) -> pd.DataFrame:
    """Savings in and savings debits out that are tagged with a goal, as signed amounts."""
    moves = df[((df["type"] == "Expense") & (df["category"] == "Savings")) | (df["type"] == "Savings Debit")]
    moves = moves[moves["description"].str.contains(f"[{tag}]", case=False, regex=False)]
    return moves.assign(signed=moves["amount"].where(moves["type"] == "Expense", -moves["amount"]))


def goal_progress(goal, df, today=None) -> dict:
    """Saved so far, pace, and whether the goal will make its deadline.

    The balance comes from the ledger (opening amount + tagged savings - tagged
    debits), so there is no second number to keep in sync.
    """
    today = today or pkt_now().date()
    target, deadline = _to_float(goal.get("target")), parse_day(goal.get("deadline"))
    entries = goal_entries(df, goal["tag"])
    saved = _to_float(goal.get("opening")) + float(entries["signed"].sum())
    remaining = max(target - saved, 0.0)
    # Whole months, so the pace doesn't dip at the start of a month before money moves.
    by_month = entries.groupby("period")["signed"].sum()
    this_month = pd.Period(today, freq="M")
    complete = [this_month - k for k in (1, 2, 3) if len(by_month) and this_month - k >= by_month.index.min()]
    pace = float(sum(by_month.get(m, 0.0) for m in complete)) / len(complete) if complete else 0.0
    if pace <= 0:
        pace = max(float(by_month.get(this_month, 0.0)), 0.0)
    finish = None
    if remaining > 0 and pace > 0 and remaining / pace < 600:
        finish = today + timedelta(days=round(remaining / pace * DAYS_PER_MONTH))
    required = None
    if deadline and remaining > 0:
        required = remaining / max((deadline - today).days / DAYS_PER_MONTH, 1.0)
    if remaining <= 0:
        status = "done"
    elif deadline and deadline < today:
        status = "overdue"
    elif pace <= 0:
        status = "not started" if saved <= 0 else "paused"
    elif deadline:
        status = "on track" if finish and finish <= deadline else "behind"
    else:
        status = "in progress"
    return {"saved": round(saved, 2), "target": target, "remaining": round(remaining, 2),
            "ratio": safe_ratio(saved, target), "pace": round(pace, 2), "finish": finish,
            "deadline": deadline, "required": round(required, 2) if required is not None else None,
            "status": status}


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


def pkr_round(value) -> str:
    """Whole rupees, for estimates and summaries where paisa would be false precision."""
    return f"PKR {_to_float(value):,.0f}"


def split_row(left, right):
    """A label and its value at opposite ends of one line, at any screen width."""
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.markdown(left, width="content")
        st.markdown(right, width="content")


def kpi_columns(count):
    """A row of headline figures: side by side, or two per row on a phone."""
    return st.container(key="kpis").columns(count)


def delta_pkr(current, previous, suffix=" vs last month"):
    if previous is None:
        return None
    diff = _to_float(current) - _to_float(previous)
    return f"{'+' if diff >= 0 else '-'}PKR {abs(diff):,.0f}{suffix}"


def show_chart(fig, key, height=360, unified=True):
    fig.update_layout(
        height=height,
        margin=dict(l=8, r=8, t=44, b=8),
        legend=dict(orientation="h", yanchor="top", y=-0.22, x=0, title=None),
        hovermode="x unified" if unified else "closest",
        title_font_size=15,
    )
    st.plotly_chart(fig, key=key, config={"displayModeBar": False})


def pkr_columns(*names):
    """Money columns: locale thousands separators, currency in the header."""
    return {n: st.column_config.NumberColumn(f"{n} (PKR)", format="localized") for n in names}


@dataclass
class Context:
    """Everything a page needs, loaded once per run."""
    df: pd.DataFrame
    period: pd.Period
    today: date
    service: object
    commitments: list
    goals: list
    allocations: dict
    split_base: str
    split_page_id: str | None


def render_period_picker(df):
    """Single month selector shared by every monthly page."""
    current = pd.Period(pkt_now().date(), freq="M")
    periods = set(df["period"].dropna().tolist()) if not df.empty else set()
    periods.add(current)
    options = sorted(periods, reverse=True)
    if st.session_state.get("global_period") not in options:
        st.session_state["global_period"] = current
    return st.selectbox("Month", options, label_visibility="collapsed", format_func=lambda p: p.strftime("%B %Y"), key="global_period")


def go_to(page):
    st.session_state["page"] = page


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
def render_overview(ctx):
    df, period = ctx.df, ctx.period
    if df.empty:
        st.info("No transactions yet. Use **Add transaction** above to record your first one.")
        return
    cash = monthly_cashflow(df)
    shown = period
    if period not in cash.index or not cash.loc[period, ["income", "expense", "savings_debit"]].any():
        earlier = cash.index[cash.index < period]
        shown = earlier[-1] if len(earlier) else period

    render_left_to_spend(ctx)
    if shown != period:
        st.caption(f"Nothing logged in {period.strftime('%B %Y')} yet. "
                   f"The figures below are for {shown.strftime('%B %Y')}.")
    render_kpis(cash, shown)

    recent = cash[cash.index <= period].tail(12)
    left, right = st.columns([3, 2])
    with left, st.container(border=True):
        st.markdown(f"**Insights · {shown.strftime('%B %Y')}**")
        insights = build_insights(df, shown, today=ctx.today, commitments=ctx.commitments, goals=ctx.goals)
        for icon, text in insights:
            st.markdown(f"{icon} {text}")
        if not insights:
            st.caption("Not enough data for this month yet.")
    with right:
        render_forecast_card(ctx)
        render_upcoming(ctx, limit=4)
        render_goal_summary(ctx)
    with left:
        render_cashflow_chart(recent)
        render_savings_rate_chart(recent)
    render_long_term_health(df)


def render_left_to_spend(ctx):
    plan = left_to_spend(ctx.df, ctx.period, ctx.commitments, ctx.allocations,
                         today=ctx.today, base=ctx.split_base)
    if plan is None:
        return
    with st.container(border=True, key="hero"):
        c1, c2 = st.columns([2, 3], vertical_alignment="center")
        if plan["left"] >= 0:
            c1.metric("Left to spend this month", pkr_short(plan["left"]))
            c1.markdown(f"About **{pkr_round(plan['per_day'])}** a day for {plan['days']} days")
        else:
            c1.metric("Over your plan this month", pkr_short(-plan["left"]))
            c1.markdown("Spending, bills still due and planned savings add up to more than your income.")
        income_label = "Usual income" if plan["income_is_usual"] else "Income"
        parts = [(income_label, plan["income"]), ("Spent", -plan["spent"]),
                 ("Bills still due", -plan["due"]), ("Saved and invested", -plan["moved"]),
                 ("Still to save", -plan["to_move"])]
        with c2:
            for label, value in parts:
                if value or label == income_label:
                    split_row(label, f"**{pkr_short(value)}**")
        if plan["income_is_usual"]:
            st.caption("This month's income isn't fully in yet, so this uses your median income "
                       "from the last 3 months.")


def render_kpis(cash, period):
    zero = pd.Series(0.0, index=cash.columns)
    row = cash.loc[period] if period in cash.index else zero
    prev = cash.loc[period - 1] if (period - 1) in cash.index else None
    recent = cash[cash.index <= period].tail(12)
    versus = f" vs {(period - 1).strftime('%b')}"
    k1, k2, k3, k4 = kpi_columns(4)
    k1.metric("Income", pkr_short(row["income"]),
              delta=delta_pkr(row["income"], prev["income"] if prev is not None else None, versus),
              chart_data=recent["income"].tolist(), border=True, height="stretch")
    k2.metric("Living costs", pkr_short(row["living"]),
              delta=delta_pkr(row["living"], prev["living"] if prev is not None else None, versus),
              delta_color="inverse", chart_data=recent["living"].tolist(), border=True, height="stretch",
              help="Expenses excluding money moved to Savings or investments.")
    k3.metric("Net cash flow", pkr_short(row["net"]),
              delta=delta_pkr(row["net"], prev["net"] if prev is not None else None, versus),
              chart_data=recent["net"].tolist(), border=True, height="stretch",
              help="Income minus all expenses (including savings and investment transfers).")
    rate = row["savings_rate"]
    prev_rate = prev["savings_rate"] if prev is not None else None
    k4.metric("Savings rate", f"{rate * 100:.1f}%" if pd.notna(rate) else "—",
              delta=(f"{(rate - prev_rate) * 100:+.1f} pts{versus}"
                     if pd.notna(rate) and prev_rate is not None and pd.notna(prev_rate) else None),
              chart_data=recent["savings_rate"].fillna(0).mul(100).tolist(), border=True, height="stretch",
              help=f"(Savings − Savings Debits) ÷ Income. Target {DEFAULT_SAVINGS_RATE_TARGET * 100:.0f}%.")


def render_upcoming(ctx, limit=None):
    """Charges due in the next 30 days, including any from the past week not logged yet."""
    due = charges_due(ctx.commitments, ctx.today - timedelta(days=7), ctx.today + timedelta(days=30))
    with st.container(border=True):
        st.markdown("**Due in the next 30 days**")
        if not due:
            st.caption("No upcoming charges found.")
            return
        for day, item in due[:limit]:
            when = (f":orange[{day:%d %b} · not logged]" if day < ctx.today
                    else "today" if day == ctx.today else f"{day:%d %b}")
            split_row(f"{item['name']} :small[· {when}]", f"**{pkr_short(item['amount'])}**")
        more = f" · {len(due) - limit} more" if limit and len(due) > limit else ""
        st.caption(f"Total {pkr_round(sum(i['amount'] for _, i in due))}{more}")
        if limit:
            st.button("See all subscriptions", key="to_subs", on_click=go_to, args=("Subscriptions",))


def render_goal_summary(ctx):
    with st.container(border=True):
        st.markdown("**Goals**")
        for goal in ctx.goals[:3]:
            p = goal_progress(goal, ctx.df, today=ctx.today)
            st.progress(min(max(p["ratio"], 0.0), 1.0), text=f"{goal['name']} · {p['ratio'] * 100:.0f}%")
        if not ctx.goals:
            st.caption("Save towards something specific and see when you'll get there.")
        st.button("See goals" if ctx.goals else "Set a goal", key="to_goals", on_click=go_to, args=("Goals",))


def render_cashflow_chart(recent):
    if recent.empty:
        return
    labels = [p.strftime("%b %y") for p in recent.index]
    fig = go.Figure()
    fig.add_bar(x=labels, y=recent["income"], name="Income", marker_color=COLORS["income"])
    fig.add_bar(x=labels, y=recent["living"], name="Living costs", marker_color=COLORS["living"])
    fig.add_bar(x=labels, y=recent["saved"] + recent["invested"], name="Saved + invested",
                marker_color=COLORS["saved"])
    fig.add_scatter(x=labels, y=recent["net"], name="Net", mode="lines+markers",
                    line=dict(color=COLORS["net"], width=3))
    fig.update_layout(title="Cash flow, last 12 months", barmode="group", yaxis_tickformat="~s")
    show_chart(fig, "ov_cashflow", height=420)


def render_forecast_card(ctx):
    fc = forecast_period(ctx.df, ctx.period, today=ctx.today, commitments=ctx.commitments)
    versus = (f"{fc['vs_baseline'] * 100:+.0f}% vs {fc['baseline_months']}-month average"
              if fc["vs_baseline"] is not None else None)
    with st.container(border=True):
        if fc["is_current_month"]:
            st.metric("Month-end forecast, living costs", pkr_short(fc["projected"]),
                      delta=versus, delta_color="inverse",
                      help="Fixed charges paid and still due, plus your day-to-day spending carried "
                           "to month-end. Early in the month it leans on your recent average.")
            st.progress(fc["days_elapsed"] / fc["days_in_month"],
                        text=f"Day {fc['days_elapsed']} of {fc['days_in_month']}")
            a, b = st.columns(2)
            a.metric("Day-to-day, per day", pkr_short(fc["daily_burn"]), help="Excludes fixed charges.")
            b.metric("To match average",
                     f"{pkr_short(fc['daily_allowance'])}/day" if fc["daily_allowance"] is not None else "—",
                     help="Daily spending that keeps the month at your recent average, after bills still due.")
        else:
            st.metric("Final living costs", pkr_short(fc["spent"]), delta=versus, delta_color="inverse")


def render_savings_rate_chart(recent):
    rates = recent["savings_rate"].dropna()
    if rates.empty:
        return
    fig = go.Figure()
    fig.add_scatter(x=[p.strftime("%b %y") for p in rates.index], y=rates * 100,
                    mode="lines+markers", name="Savings rate", line=dict(color=COLORS["saved"], width=3))
    fig.add_hline(y=DEFAULT_SAVINGS_RATE_TARGET * 100, line_dash="dash",
                  line_color=COLORS["target"], annotation_text="target")
    fig.update_layout(title="Savings rate", yaxis_ticksuffix="%", showlegend=False)
    show_chart(fig, "ov_rate", height=230)


# --- Subscriptions page ---
def render_subscriptions(ctx):
    active = active_commitments(ctx.commitments)
    subs = [c for c in active if c["kind"] == KIND_SUBSCRIPTION]
    bills = [c for c in active if c["kind"] == KIND_BILL]
    yearly = sum(c["yearly"] for c in active)
    cash = monthly_cashflow(ctx.df)
    past_income = cash.loc[cash.index < pd.Period(ctx.today, freq="M"), "income"].tail(3)
    income = float(past_income.mean()) if not past_income.empty else 0.0

    k1, k2, k3, k4 = kpi_columns(4)
    k1.metric("Subscriptions per month", pkr_short(sum(c["yearly"] for c in subs) / 12), border=True, height="stretch",
              delta=f"{len(subs)} active", delta_color="off", delta_arrow="off")
    k2.metric("Fixed bills per month", pkr_short(sum(c["yearly"] for c in bills) / 12), border=True, height="stretch",
              delta=f"{len(bills)} active", delta_color="off", delta_arrow="off")
    k3.metric("Committed per year", pkr_short(yearly), border=True, height="stretch",
              delta="subscriptions and bills", delta_color="off", delta_arrow="off")
    k4.metric("Share of income", f"{yearly / 12 / income * 100:.0f}%" if income > 0 else "—", border=True, height="stretch",
              delta="of your 3-month average", delta_color="off", delta_arrow="off")

    for item in ctx.commitments:
        if item["charged_after_cancel"]:
            st.warning(f"**{item['name']}** was charged on {item['last_charged']:%d %b %Y}, "
                       f"after you marked it cancelled.")
    for item in active:
        if item["previous"]:
            change = item["amount"] / item["previous"] - 1
            extra = (item["amount"] - item["previous"]) * CHARGES_PER_YEAR.get(item["cycle"], 12)
            st.info(f"**{item['name']}** went {'up' if change > 0 else 'down'} {abs(change) * 100:.0f}%, from "
                    f"{pkr_round(item['previous'])} to {pkr_round(item['amount'])}. That's "
                    f"{pkr_round(abs(extra))} {'more' if change > 0 else 'less'} a year.")

    left, right = st.columns([3, 2])
    with left:
        head, add = st.columns([3, 2], vertical_alignment="center")
        head.subheader("What you pay for")
        with add.popover("Add a subscription", width="stretch"):
            render_subscription_form(ctx, None)
        if not active:
            st.info("No repeating charges found yet. They show up once the same description appears "
                    "in 3 months (2 for well-known services), or you can add one yourself.")
        for title, group in (("Subscriptions", subs), ("Fixed bills", bills)):
            if group:
                st.markdown(f"**{title}**")
                for item in group:
                    render_commitment(ctx, item)
    with right:
        render_upcoming(ctx)
        if active:
            top = sorted(active, key=lambda c: c["yearly"])[-8:]
            fig = px.bar(x=[c["yearly"] for c in top], y=[c["name"] for c in top], orientation="h",
                         title="Cost per year", labels={"x": "", "y": ""})
            fig.update_traces(marker_color=COLORS["saved"])
            fig.update_layout(xaxis_tickformat="~s")
            show_chart(fig, "sub_cost", height=max(220, 38 * len(top) + 70), unified=False)

    ended = [c for c in ctx.commitments if c["state"] in ("cancelled", "hidden", "stopped")
             and c["kind"] != KIND_HABIT]
    if ended:
        cancelled = sum(c["yearly"] for c in ended if c["state"] == "cancelled")
        label = f"Ended or hidden ({len(ended)})"
        with st.expander(label + (f" · cancelling saves {pkr_short(cancelled)} a year" if cancelled else "")):
            for item in ended:
                a, b = st.columns([4, 1], vertical_alignment="center")
                seen = f"last charged {item['last_charged']:%d %b %Y}" if item["last_charged"] else "never logged"
                a.markdown(f"{item['name']} · {pkr_round(item['amount'])} · {item['state']}, {seen}")
                if item["page_id"] and b.button("Restore", key=f"restore_{item['page_id']}", width="stretch"):
                    save_commitment(ctx, item, state="active")
    habits = [c for c in ctx.commitments if c["kind"] == KIND_HABIT and c["state"] == "active"]
    if habits:
        with st.expander(f"Repeat purchases, not counted as commitments ({len(habits)})"):
            st.dataframe(pd.DataFrame([{"Name": c["name"], "Category": c["category"], "Typical": c["amount"],
                                        "Per year": c["yearly"]} for c in habits]),
                         hide_index=True, column_config=pkr_columns("Typical", "Per year"))


def render_commitment(ctx, item):
    with st.container(border=True):
        a, b, c = st.columns([3, 2, 2], vertical_alignment="center")
        due = f"next {item['next_due']:%d %b %Y}" if item["next_due"] else "no fixed date"
        a.markdown(f"**{item['name']}**  \n:small[{item['category']} · {due}]")
        b.markdown(f"**{pkr_round(item['amount'])}**  \n:small[{item['cycle'].lower()}]")
        with c.popover("Manage", width="stretch"):
            render_subscription_form(ctx, item)
            x, y = st.columns(2)
            uid = item["page_id"] or item["key"]
            if x.button("I cancelled this", key=f"cancel_{uid}", width="stretch"):
                save_commitment(ctx, item, state="cancelled", cancelled_on=ctx.today.isoformat())
            if y.button("Not recurring", key=f"hide_{uid}", width="stretch",
                        help="Hide it here and leave it out of forecasts."):
                save_commitment(ctx, item, state="hidden")


def render_subscription_form(ctx, item):
    uid = (item["page_id"] or item["key"]) if item else "new"
    with st.form(f"sub_form_{uid}", border=False):
        name = st.text_input("Name", item["name"] if item else "", max_chars=80,
                             help="Charges are matched when their description contains this name.")
        c1, c2 = st.columns(2)
        amount = c1.number_input("Amount (PKR)", min_value=0.0, step=50.0,
                                 value=float(item["amount"]) if item else None, placeholder="0")
        cycle = c2.selectbox("Billed", CYCLES, index=CYCLES.index(
            item["cycle"] if item and item["cycle"] in CYCLES else "Monthly"))
        due = c1.date_input("Next charge", (item["next_due"] if item else None) or ctx.today)
        kind = c2.selectbox("Kind", [KIND_SUBSCRIPTION, KIND_BILL],
                            index=1 if item and item["kind"] == KIND_BILL else 0)
        options = [c for c in EXPENSE_CATEGORIES if c not in NON_SPEND_CATEGORIES]
        default = item["category"] if item and item["category"] in options else "Entertainment"
        category = st.selectbox("Category", options, index=options.index(default))
        if st.form_submit_button("Save", type="primary", width="stretch"):
            if not name.strip() or not amount:
                st.warning("Enter a name and an amount above 0.")
            else:
                save_commitment(ctx, item or {}, name=name.strip(), amount=amount, cycle=cycle, kind=kind,
                                anchor=due, category=category, state="active")


def save_commitment(ctx, item, **changes):
    """Save a detected or edited subscription to Notion, then rerun."""
    merged = {**item, **changes}
    anchor = merged.get("anchor")
    data = {k: merged.get(k) for k in ("name", "category", "kind", "amount", "state", "key", "cancelled_on")}
    data["cycle"] = merged["cycle"] if merged["cycle"] in CYCLES else "Monthly"
    data["anchor"] = anchor.isoformat() if anchor else None
    data["updated"] = ctx.today.isoformat()
    if data["state"] != "cancelled":
        data["cancelled_on"] = None
    if ctx.service.save_setting(SUBSCRIPTION_TYPE, data["name"], data, item.get("page_id")):
        flash(f"{data['name']}: saved")
        st.rerun()


# --- Goals page ---
GOAL_STATUS = {"done": ":green[Reached]", "on track": ":green[On track]", "behind": ":orange[Behind]",
               "overdue": ":red[Past its date]", "paused": ":orange[Nothing added lately]",
               "not started": ":gray[Not started]", "in progress": ":blue[In progress]"}


def render_goals(ctx):
    progress = [(g, goal_progress(g, ctx.df, today=ctx.today)) for g in ctx.goals]
    head, add = st.columns([4, 2], vertical_alignment="center")
    head.subheader("Goals")
    with add.popover("New goal", width="stretch"):
        render_goal_form(ctx, None)
    if not progress:
        st.info("No goals yet. Create one, such as an emergency fund, a trip or a laptop, then add savings to it. "
                "You'll see the monthly amount it needs and when you'll reach it.")
        return

    needed = sum(p["required"] or 0 for _, p in progress)
    saved = sum(p["saved"] for _, p in progress)
    balance = float(compute_financial_health(ctx.df)["net_savings"])
    cash = monthly_cashflow(ctx.df)
    k1, k2, k3 = kpi_columns(3)
    k1.metric("Saved towards goals", pkr_short(saved), border=True, height="stretch",
              delta=f"of {pkr_short(sum(p['target'] for _, p in progress))}", delta_color="off", delta_arrow="off")
    k2.metric("Needed per month", pkr_short(needed), border=True, height="stretch",
              help="To reach every goal that has a date on time.")
    k3.metric("Savings not in a goal", pkr_short(max(balance - saved, 0)), border=True, height="stretch",
              help="Your logged savings balance minus what's in goals.")
    past = cash[cash.index < pd.Period(ctx.today, freq="M")].tail(3)
    usual = float((past["saved"] - past["savings_debit"]).mean()) if not past.empty else 0.0
    if needed > 0 and needed > usual:
        st.warning(f"Your dated goals need {pkr_round(needed)} a month. You've been saving "
                   f"{pkr_round(usual)} a month, which is {pkr_round(needed - usual)} short.")

    columns = st.columns(2)
    for i, (goal, p) in enumerate(progress):
        with columns[i % 2]:
            render_goal(ctx, goal, p)


def render_goal(ctx, goal, p):
    with st.container(border=True):
        split_row(f"**{goal['name']}**", GOAL_STATUS[p["status"]])
        st.metric("Saved", pkr_short(p["saved"]), delta=f"of {pkr_short(p['target'])}",
                  delta_color="off", delta_arrow="off", label_visibility="collapsed")
        st.progress(min(max(p["ratio"], 0.0), 1.0), text=f"{p['ratio'] * 100:.0f}%")
        facts = []
        if p["deadline"]:
            facts.append(f"Due {p['deadline']:%d %b %Y}")
        if p["required"]:
            facts.append(f"needs {pkr_round(p['required'])} a month")
        if p["pace"] > 0 and p["status"] != "done":
            facts.append(f"adding {pkr_round(p['pace'])} a month")
        if p["finish"]:
            facts.append(f"there by {p['finish']:%b %Y}")
        st.caption(" · ".join(facts) or ("Fully funded." if p["status"] == "done"
                                         else "Add money to start tracking your pace."))
        c1, c2 = st.columns(2)
        with c1.popover("Add money", width="stretch"), \
                st.form(f"goal_add_{goal['page_id']}", border=False, clear_on_submit=True):
            amount = st.number_input("Amount (PKR)", min_value=0, step=500, value=None, placeholder="0")
            day = st.date_input("Date", ctx.today)
            st.caption("Saved as a Savings expense tagged with this goal.")
            if st.form_submit_button("Add", type="primary", width="stretch"):
                if not amount:
                    st.warning("Enter an amount above 0.")
                elif ctx.service.save_transaction("Expense", "Savings", day, pkt_now().time(), amount,
                                                  tag_description("", goal["tag"])):
                    flash(f"Added {format_pkr(amount)} to {goal['name']}")
                    st.rerun()
        with c2.popover("Edit", width="stretch"):
            render_goal_form(ctx, goal)
            sure = st.checkbox("Delete this goal (its transactions stay)", key=f"goal_sure_{goal['page_id']}")
            if st.button("Delete goal", key=f"goal_delete_{goal['page_id']}", disabled=not sure, width="stretch") \
                    and ctx.service.delete_transaction(goal["page_id"]):
                flash(f"Deleted {goal['name']}")
                st.rerun()


def render_goal_form(ctx, goal):
    with st.form(f"goal_form_{goal['page_id'] if goal else 'new'}", border=False):
        name = st.text_input("Name", goal["name"] if goal else "", max_chars=60, placeholder="Emergency fund")
        target = st.number_input("Target (PKR)", min_value=0.0, step=5000.0, placeholder="0",
                                 value=_to_float(goal["target"]) if goal else None)
        opening = st.number_input("Already saved for it (PKR)", min_value=0.0, step=1000.0,
                                  value=_to_float(goal.get("opening")) if goal else 0.0)
        deadline = st.date_input("Target date (optional)", parse_day(goal.get("deadline")) if goal else None)
        if not st.form_submit_button("Save goal", type="primary", width="stretch"):
            return
        name = clean_goal_name(name)
        # The tag never changes after creation, so renaming a goal keeps its transactions.
        tag = goal["tag"] if goal else name
        taken = {g["tag"].lower() for g in ctx.goals if not goal or g["page_id"] != goal["page_id"]}
        if not name or not target:
            st.warning("Enter a name and a target above 0.")
        elif tag.lower() in taken:
            st.warning("You already have a goal with that name.")
        elif ctx.service.save_setting(GOAL_TYPE, name, {
                "name": name, "tag": tag, "target": target, "opening": opening,
                "deadline": deadline.isoformat() if deadline else None}, goal["page_id"] if goal else None):
            flash(f"{name}: saved")
            st.rerun()


def render_long_term_health(df):
    """All-time health: runway, debt-to-income, net worth (manual inputs)."""
    with st.expander("Long-term financial health (all time)"):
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


ANALYSIS_VIEWS = ["Categories", "Spending patterns", "Unusual charges", "Money flow"]


def render_analysis(ctx):
    df, period = ctx.df, ctx.period
    if df.empty:
        st.info("No transactions recorded yet.")
        return
    view = st.radio("View", ANALYSIS_VIEWS, horizontal=True, key="analysis_view", label_visibility="collapsed")
    if view == "Categories":
        render_category_analysis(df, period)
    elif view == "Spending patterns":
        render_pattern_analysis(ctx)
    elif view == "Unusual charges":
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
            fig = go.Figure(go.Pie(labels=by_cat.index, values=by_cat.values, hole=0.6,
                                   textinfo="percent", sort=False,
                                   marker_colors=[CATEGORY_COLORS.get(c, COLORS["target"])
                                                  for c in by_cat.index]))
            fig.update_layout(title=f"Where it went, {period.strftime('%b %Y')}",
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
                          color_discrete_map=CATEGORY_COLORS,
                          title="Living costs by category, last 12 months")
            fig.update_layout(yaxis_tickformat="~s", xaxis_title=None, yaxis_title=None)
            show_chart(fig, "an_area")

    st.markdown("**Biggest changes vs last month**")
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


def render_pattern_analysis(ctx):
    df, period = ctx.df, ctx.period
    daily = daily_spend(df, period)
    fc = forecast_period(df, period, today=ctx.today, commitments=ctx.commitments)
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
        st.markdown(f"**Largest expenses in {period.strftime('%B %Y')}**")
        top = month_rows.nlargest(10, "amount")[["dt", "category", "description", "amount"]]
        st.dataframe(top.rename(columns={"dt": "Date", "category": "Category",
                                         "description": "Description", "amount": "Amount"}),
                     hide_index=True,
                     column_config={"Date": st.column_config.DateColumn(format="DD MMM YYYY"),
                                    **pkr_columns("Amount")})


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
        st.success("No unusual charges found.")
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


def render_budget(ctx):
    """Where income comes from, how it's meant to split, and how the month compares."""
    df, period = ctx.df, ctx.period
    month_df = df[df["period"] == period]
    month_str = period.strftime("%B %Y")
    render_income_sources(ctx)

    st.subheader(f"Income split · {month_str}")
    base_label = SPLIT_BASES[ctx.split_base]
    logged = split_base_amount(month_df, ctx.split_base)
    # The logged amount is part of the key, so recording new income refreshes the field.
    c1, c2 = st.columns([3, 2], vertical_alignment="bottom")
    key = f"salary_{month_str}_{ctx.split_base}_{logged:.2f}"
    st.session_state.setdefault(key, logged)
    amount = c1.number_input(f"Income to split (PKR) · {base_label.lower()}", min_value=0.0, step=1000.0,
                             key=key,
                             help="Filled in from this month's logged income. Edits here aren't saved.")
    with c2.popover("Change the split", width="stretch"):
        render_split_form(ctx, amount)
    if amount <= 0:
        st.info(f"No {'income' if ctx.split_base == 'income' else 'Salary income'} logged for {month_str} yet. "
                "Enter an amount above to see the split.")
        return

    allocations = ctx.allocations
    actuals = compute_bucket_actuals(month_df)
    prev_period = period - 1
    prev_month_str = prev_period.strftime("%B %Y")
    prev_df = df[df["period"] == prev_period]
    prev_amount = split_base_amount(prev_df, ctx.split_base)

    with st.expander("Carry over last month's leftovers"):
        st.caption(f"Fresh start ignores {prev_month_str}. Roll over adds what was left, or takes off what you "
                   "overspent.")
        modes = {}
        rcols = st.columns(len(allocations))
        for i, bname in enumerate(allocations):
            with rcols[i]:
                modes[bname] = st.radio(
                    bname, [ROLLOVER_FRESH, ROLLOVER_ROLL],
                    format_func=lambda m: "Fresh start" if m == ROLLOVER_FRESH else "Roll over",
                    key=f"rollover_mode_{bname}_{month_str}")

    def targets_for(value):
        return {n: to_currency(to_currency(value) * to_currency(p)) for n, p in allocations.items()}

    if prev_amount > 0:
        adjustments = compute_carryover_adjustments(
            compute_bucket_actuals(prev_df), targets_for(prev_amount), modes)
    else:
        adjustments = {n: Decimal("0.00") for n in allocations}
        if ROLLOVER_ROLL in modes.values():
            st.caption(f"Nothing to roll over: no income logged for {prev_month_str}.")
    targets = apply_carryover(targets_for(amount), adjustments)
    projected = project_buckets(df, period, actuals, ctx.commitments, today=ctx.today)
    current = (ctx.today.year, ctx.today.month) == (period.year, period.month)

    spent_total = sum(_to_float(v) for v in actuals.values())
    target_total = sum(_to_float(v) for v in targets.values())
    over = [n for n in allocations if n not in SAVING_BUCKETS
            and _to_float(actuals[n]) > _to_float(targets[n])]
    k1, k2, k3 = kpi_columns(3)
    k1.metric("Used so far", pkr_short(spent_total), border=True, height="stretch",
              delta=f"{safe_ratio(spent_total, target_total) * 100:.0f}% of the plan",
              delta_color="off", delta_arrow="off")
    k2.metric("Not used yet", pkr_short(target_total - spent_total), border=True, height="stretch")
    k3.metric("Buckets over", f"{len(over)} of {len(allocations)}", border=True, height="stretch",
              delta=", ".join(over) if over else "all within target",
              delta_color="inverse" if over else "normal", delta_arrow="off")

    for name, pct in allocations.items():
        render_bucket_progress(name, pct, targets[name], actuals[name], projected[name] if current else None)
        if adjustments.get(name):
            st.caption(f"{name} includes {format_pkr(adjustments[name])} carried from {prev_month_str}.")

    with st.expander("Table and what counts in each bucket"):
        frame = build_allocation_frame(amount, actuals, allocations, targets)
        st.dataframe(frame, hide_index=True, column_config={
            c: st.column_config.NumberColumn(c, format="localized")
            for c in ("Target (PKR)", "Actual (PKR)", "Remaining (PKR)")})
        for name, cats in BUCKET_CATEGORIES.items():
            totals = month_df[(month_df["type"] == "Expense") & month_df["category"].isin(cats)] \
                .groupby("category")["amount"].sum().sort_values(ascending=False)
            spent = ", ".join(f"{c} {format_pkr(v)}" for c, v in totals.items()) or "nothing yet"
            st.markdown(f"**{name}** ({', '.join(cats)}): {spent}")
            if name == "Savings":
                debits = month_df.loc[month_df["type"] == "Savings Debit", "amount"].sum()
                st.caption(f"Minus savings debits this month: {format_pkr(debits)}")


def render_income_sources(ctx):
    st.subheader("Income sources")
    sources = income_by_source(ctx.df, ctx.period)
    if sources.empty:
        st.caption("No income logged in this month or the three before it.")
        return
    c1, c2 = st.columns(2)
    with c1:
        sources["Share"] *= 100
        st.dataframe(sources, hide_index=True, column_config={
            **pkr_columns("This month", "3-month average"),
            "Share": st.column_config.ProgressColumn("Share", format="%.0f%%", min_value=0, max_value=100,
                                                     color="#2E9E6B")})
        top = sources.iloc[0]
        if len(sources) > 1 and top["Share"] >= 80:
            st.caption(f"{top['Source']} makes up {top['Share']:.0f}% of this month's income.")
    with c2:
        income = ctx.df[(ctx.df["type"] == "Income") & (ctx.df["period"] <= ctx.period)
                        & (ctx.df["period"] > ctx.period - 12)]
        by_month = income.pivot_table(index="period", columns="category", values="amount",
                                      aggfunc="sum", fill_value=0.0)
        if not by_month.empty:
            by_month = by_month.reindex(pd.period_range(by_month.index.min(), ctx.period, freq="M"), fill_value=0.0)
            fig = go.Figure()
            for i, source in enumerate(by_month.sum().sort_values(ascending=False).index):
                fig.add_bar(x=[p.strftime("%b %y") for p in by_month.index], y=by_month[source], name=source,
                            marker_color=SERIES_COLORS[i % len(SERIES_COLORS)])
            fig.update_layout(title="Income by source, last 12 months", barmode="stack", yaxis_tickformat="~s")
            show_chart(fig, "bud_income", height=300)


def render_split_form(ctx, amount):
    with st.form("split_form", border=False):
        base = st.radio("Split", list(SPLIT_BASES), format_func=SPLIT_BASES.get, horizontal=True,
                        index=list(SPLIT_BASES).index(ctx.split_base))
        shares = {}
        for name, pct in ctx.allocations.items():
            shares[name] = int(st.number_input(
                f"{name} (%)", 0, 100, round(pct * 100), step=1,
                help=f"{', '.join(BUCKET_CATEGORIES[name])}. Now {pkr_round(amount * pct)}."))
        if st.form_submit_button("Save split", type="primary", width="stretch"):
            total = sum(shares.values())
            if not valid_shares(shares):
                st.warning(f"The shares add up to {total}%. They need to total 100%.")
            elif ctx.service.save_setting(SPLIT_TYPE, "Income split", {"shares": shares, "base": base},
                                          ctx.split_page_id):
                flash("Income split saved")
                st.rerun()


def render_transactions(ctx):
    df, notion_service = ctx.df, ctx.service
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
            known = sorted(df["category"].unique().tolist())
            if "tx_cats" in st.session_state:  # a kept filter may name a category that's gone
                st.session_state["tx_cats"] = [c for c in st.session_state["tx_cats"] if c in known]
            categories = st.multiselect("Category", known,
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
    st.download_button("Download as CSV", table.to_csv(index=False).encode("utf-8"),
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

    with st.expander("Delete a transaction"):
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
            if st.button("Delete", disabled=not confirm, key="tx_delete_btn"):
                if notion_service.delete_transaction(target):
                    flash("Transaction deleted")
                    st.rerun()


def render_year(ctx):
    df = ctx.df
    years = sorted({int(y) for y in df["year"].dropna().unique()}, reverse=True) if not df.empty else []
    if not years:
        st.info("No dated transactions yet — the yearly review needs transaction dates.")
        return
    if st.session_state.get("year_review") not in years:
        st.session_state["year_review"] = years[0]
    year = st.selectbox("Year", years, key="year_review")
    yearly = df[df["year"] == year]
    cash = monthly_cashflow(df)
    cash_y = cash[[p.year == year for p in cash.index]]
    prev_cash = cash[[p.year == year - 1 for p in cash.index]]

    totals = cash_y.sum(numeric_only=True)
    prev_totals = prev_cash.sum(numeric_only=True) if not prev_cash.empty else None
    rate = safe_ratio(totals["saved"] - totals["savings_debit"], totals["income"])
    k1, k2, k3, k4 = kpi_columns(4)
    k1.metric("Income", pkr_short(totals["income"]), border=True, height="stretch",
              delta=delta_pkr(totals["income"], prev_totals["income"] if prev_totals is not None else None,
                              f" vs {year - 1}"))
    k2.metric("Living costs", pkr_short(totals["living"]), border=True, height="stretch", delta_color="inverse",
              delta=delta_pkr(totals["living"], prev_totals["living"] if prev_totals is not None else None,
                              f" vs {year - 1}"))
    k3.metric("Saved + invested", pkr_short(totals["saved"] - totals["savings_debit"] + totals["invested"]),
              border=True, height="stretch")
    k4.metric("Savings rate", f"{rate * 100:.1f}%", border=True, height="stretch")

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
            fig = go.Figure(go.Pie(labels=inc.index, values=inc.values, hole=0.6,
                                   marker_colors=SERIES_COLORS[:len(inc)]))
            fig.update_layout(title="Income sources")
            show_chart(fig, "yr_inc", height=max(280, 30 * len(exp)) if not exp.empty else 300,
                       unified=False)

    base_income = split_base_amount(yearly, ctx.split_base)
    if base_income > 0:
        annual_actuals = compute_bucket_actuals(yearly)
        st.subheader("Income split over the year")
        alloc_cols = st.columns(len(ctx.allocations))
        for col, (name, pct) in zip(alloc_cols, ctx.allocations.items()):
            target = base_income * pct
            actual = _to_float(annual_actuals[name])
            ratio = safe_ratio(actual, target)
            over = ratio > 1 and name not in SAVING_BUCKETS
            with col:
                st.metric(name, f"{ratio * 100:.0f}%",
                          delta="Over" if over else "Reached" if ratio >= 1 else "Within target"
                          if name not in SAVING_BUCKETS else "Below target",
                          delta_color="red" if over else "off", delta_arrow="off")
                st.progress(min(max(ratio, 0.0), 1.0))
                st.caption(f"PKR {actual:,.0f} of {target:,.0f}")

    yoy = yoy_comparison(df.assign(date=df["dt"]), int(year), type_filter="Expense")
    st.subheader(f"Year over year (vs {year - 1}, same months)")
    if yoy["months"]:
        c1, c2, c3 = st.columns(3)
        c1.metric(f"{year} expenses", pkr_short(yoy["current"]))
        c2.metric(f"{year - 1} expenses", pkr_short(yoy["previous"]))
        pct = yoy["pct_change"]
        c3.metric("Change", "—" if pct is None else f"{pct * 100:+.1f}%",
                  delta=f"{len(yoy['months'])} month(s) compared", delta_color="off", delta_arrow="off")
    else:
        st.caption("Not enough overlapping months with last year yet.")

    st.subheader("Monthly table")
    table = cash_y.copy()
    table.index = [p.strftime("%B") for p in table.index]
    table = table.rename(columns={"income": "Income", "expense": "All expenses", "living": "Living costs",
                                  "saved": "Saved", "invested": "Invested", "savings_debit": "Savings debits",
                                  "net": "Net", "savings_rate": "Savings rate"})
    st.dataframe(table, column_config={**pkr_columns("Income", "All expenses", "Living costs", "Saved",
                                                     "Invested", "Savings debits", "Net"),
                                       "Savings rate": st.column_config.NumberColumn(format="percent")})


PAGES = {
    "Overview": render_overview,
    "Budget": render_budget,
    "Subscriptions": render_subscriptions,
    "Goals": render_goals,
    "Analysis": render_analysis,
    "Transactions": render_transactions,
    "Year": render_year,
}

# Only the open page is drawn, and Streamlit forgets widgets that aren't drawn.
# Re-assigning these keeps filters and inputs when moving between pages.
KEPT_WIDGETS = ("global_period", "analysis_view", "year_review", "tx_types", "tx_cats", "tx_query", "tx_sort",
                "salary_", "rollover_mode_", "net_worth_")


def keep_widget_values():
    for key in list(st.session_state):
        if str(key).startswith(KEPT_WIDGETS):
            st.session_state[key] = st.session_state[key]


def main():
    """Main application entry point"""
    setup_page()

    auth = CookieAuth()

    if not auth.is_authenticated():
        with st.spinner("🔄 Initializing secure session..."):
            time.sleep(1.5)
        login_page(auth)
        return

    keep_widget_values()
    if message := st.session_state.pop("flash", None):
        st.toast(message, icon="✅")

    service = NotionService()
    with st.spinner("Loading transactions…"):
        rows = service.get_transactions()
    if rows is None:
        # Carrying on with no data would show zeros and could save duplicate settings.
        if st.button("Try again"):
            st.rerun()
        return
    transactions, settings = separate_settings(rows)
    df = prepare_frame(transactions)
    goals = [g for g in settings[GOAL_TYPE] if g.get("name") and g.get("tag")]

    head, picker_col, add_col, menu_col = st.columns([4, 2, 2, 1], vertical_alignment="center")
    head.title(f"Hi {st.session_state.get('name')}")
    with picker_col:
        period = render_period_picker(df)
    if add_col.button("Add transaction", type="primary", icon=":material/add:", width="stretch", key="open_add"):
        add_transaction_dialog(service, goals)
    with menu_col.popover("More", width="stretch"):
        if st.button("Refresh data", width="stretch"):
            st.cache_data.clear()
            st.rerun()
        if st.button("Log out", width="stretch"):
            auth.logout()
            st.rerun()

    page = st.radio("Page", list(PAGES), horizontal=True, label_visibility="collapsed", key="page")

    today = pkt_now().date()
    split = read_split(settings[SPLIT_TYPE])
    PAGES[page](Context(
        df=df, period=period, today=today, service=service,
        commitments=build_commitments(df, settings[SUBSCRIPTION_TYPE], today=today), goals=goals,
        allocations=split["allocations"], split_base=split["base"], split_page_id=split["page_id"]))


if __name__ == "__main__":
    main()
