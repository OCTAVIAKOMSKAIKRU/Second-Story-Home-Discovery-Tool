"""Interactive components (Streamlit components v2: inline HTML/CSS/JS, no build step), same pattern as
Second Story Finance. The JS only draws and animates; every figure comes from logic/. Components are
trusted code: only data built here is passed in, and the JS escapes all text."""
import os

import pandas as pd
import streamlit as st

from logic import assumptions as A
from logic import rents as RENTS

_WEB = os.path.join(os.path.dirname(__file__), "web")
_SAFE_URL = "https://www.property24.com/"


def _read(name):
    with open(os.path.join(_WEB, name), encoding="utf-8") as f:
        return f.read()


# GSAP ships as UMD, which assigns `window.window` when `this` is undefined: forbidden inside an ES module.
# Running it with a private `this` puts its exports on GSAP_NS.window (GSAP may still register window.gsap itself).
_GSAP = ("const GSAP_NS = {};\n(function () {\n" + _read("vendor/gsap.min.js") + "\n}).call(GSAP_NS);\n"
         "const GSAP_LIB = (GSAP_NS.window && GSAP_NS.window.gsap) || null;\n")
_HOMES = st.components.v2.component(
    "ss_homes", js=_GSAP + _read("motion.js") + "\n" + _read("homes.js"), css=_read("tokens.css") + "\n" + _read("homes.css"))


def seen_label(ts, now=None):
    """'today', 'yesterday', '3 days ago', or a date such as '18 Jan 2026' for anything older than a week."""
    if ts is None or pd.isna(ts):
        return "on an unrecorded date"
    now = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    days = (now.normalize() - pd.Timestamp(ts).tz_convert("UTC").normalize()).days
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    return f"{days} days ago" if days <= 7 else f"on {pd.Timestamp(ts).day} {pd.Timestamp(ts):%b %Y}"


def _num(v):
    return None if v is None or pd.isna(v) else round(float(v), 2)


def budget(buyer, ceiling, counts, total, key="budget", animate=True):
    repay_budget = A.MAX_SHARE * buyer.gross_income - buyer.monthly_extras
    _HOMES(key=key, data=dict(mode="budget", key=key, animate=animate, ceiling=round(ceiling), counts=counts, total=total,
                              max_share=A.MAX_SHARE, repay_budget=round(max(0, repay_budget)), term=buyer.term_years,
                              rate=buyer.rate_pct, extras=buyer.monthly_extras, deposit=buyer.deposit))


def cards(df, buyer, shortlist, key="cards", animate=True, on_toggle=None):
    """Ranked listing cards. Returns the component result (triggers: toggle or preview -> listing id)."""
    rows = []
    for _, r in df.iterrows():
        url = r["URL"] if isinstance(r["URL"], str) and r["URL"].startswith(_SAFE_URL) else None
        rows.append(dict(
            id=r["listing_id"], title=str(r["Title"]), suburb=r["suburb"] if isinstance(r["suburb"], str) else None,
            town=r["town"] if isinstance(r["town"], str) else None,
            beds=_num(r["bedrooms"]), baths=_num(r["Bathrooms"]) or None, parking=_num(r["Parking"]) or None,
            price=_num(r["price"]), monthly_total=_num(r.get("monthly_total")), repayment=_num(r.get("repayment")),
            extras=buyer.monthly_extras, share=_num(r.get("share")), verdict=r["verdict"],
            income_needed=_num(r.get("income_needed")), deposit_gap=_num(r.get("deposit_gap")) or 0,
            transfer_duty=_num(r.get("transfer_duty")), upfront_cash=_num(r.get("upfront_cash")),
            total_interest=_num(r.get("total_interest")), rent_benchmark=_num(r.get("rent_benchmark")),
            rent_local=_num(r.get("rent_local")), rent_n=int(r.get("rent_n") or 0),
            rent_band=RENTS.band_label(r["rent_band"]) if isinstance(r.get("rent_band"), str) else None,
            buy_minus_rent=_num(r.get("buy_minus_rent")),
            my_rent=buyer.current_rent or None, buy_minus_my_rent=_num(r.get("buy_minus_my_rent")),
            kw_power=r["Power_Resilient"] == "Yes", url=url, shortlisted=r["listing_id"] in shortlist,
            availability=r.get("availability", "stale"), seen=seen_label(r.get("last_seen_at")),
            reduced=r.get("Price_Reduced") == "Yes",
        ))
    return _HOMES(key=key, data=dict(mode="cards", key=key, animate=animate, rows=rows,
                                     comfortable=A.COMFORTABLE_SHARE, max=A.MAX_SHARE),
                  on_toggle_change=on_toggle or (lambda: None), on_preview_change=lambda: None)
