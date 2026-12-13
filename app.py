"""Second Story Homes: find a home you can actually afford, and see what is around it.

Flow (same step-pill pattern as Second Story Finance): 1 Budget -> 2 Discover (3D map) -> 3 Compare -> 4 Shortlist.
Every figure comes from logic/; ui/ only draws. The scheduled scrape is run_scrape.py, not this file.
"""
import os

import pandas as pd
import streamlit as st

from logic import assumptions as A
from logic.affordability import Buyer, first_home_finance_band, max_price
from logic.geo import neighbours
from logic.listings import GEOCODES_FILE, LISTINGS_FILE, load, suburbs, with_affordability
from ui import map3d
from ui.components import budget, cards
from ui.theme import apply_theme, brand_header, empty, note, section, sidebar_logo

st.set_page_config(page_title="Second Story Homes", layout="wide", initial_sidebar_state="collapsed")
apply_theme()
BUDGET, DISCOVER, COMPARE, SHORTLIST = TABS = ["1 · Budget", "2 · Discover", "3 · Compare", "4 · Shortlist"]
DEFAULTS = dict(buyer=None, selected=None, last_tap=None, radius_km=5, shortlist=[], flash=None, goto=None, seen=set())
for k, v in DEFAULTS.items():
    st.session_state.setdefault(k, v)


def done(msg, goto=None):
    """Finish an action: a toast on the next run, optionally moving the user to the next step."""
    st.session_state.flash = msg
    if goto:
        st.session_state.goto = goto
    st.rerun()


def first_view(name):
    """Animate a component only the first time it is shown in a session."""
    seen = st.session_state.seen
    if name in seen:
        return False
    seen.add(name)
    return True


def rk(v):
    """Compact rand for narrow metric cards: R415k, R1.2m."""
    if v is None or pd.isna(v):
        return "–"
    return f"R{v / 1e6:.1f}m" if v >= 1e6 else f"R{v / 1e3:.0f}k"


def r0(v):
    return "–" if v is None or pd.isna(v) else "R " + f"{int(round(v)):,}".replace(",", " ")


@st.cache_data(show_spinner=False)
def _load(_stamp):
    return load()


def _stamp():
    return tuple(os.path.getmtime(f) if os.path.exists(f) else 0 for f in (LISTINGS_FILE, GEOCODES_FILE))


listings = _load(_stamp())
buyer = st.session_state.buyer
ranked = with_affordability(listings, buyer) if buyer else None
areas = suburbs(listings, buyer) if buyer else None

# ---------------- SIDEBAR: brand, snapshot facts, how we calculate
sidebar_logo()
with st.sidebar:
    snap = listings["Scraped_At"].dropna()
    st.caption(f"**{len(listings)} listings** in {listings['suburb_key'].nunique()} suburbs · "
               f"snapshot {snap.max()[:10] if len(snap) else 'date not recorded'}")
    st.caption(f"{listings.dropna(subset=['lat'])['suburb_key'].nunique()} suburbs placed on the map")
    with st.expander("How we calculate"):
        st.markdown(
            f"- **Monthly, all-in** = bond repayment + your monthly extras (levies, rates, insurance). Listings do not include those, so add your own estimate.\n"
            f"- **Bond**: standard amortising loan at the rate you choose (default {A.DEFAULT_PRIME_RATE_PCT}% prime: {A.PRIME_RATE_SOURCE}). Use the rate your bank quotes you.\n"
            f"- **Comfortable** ≤ {A.COMFORTABLE_SHARE:.0%}, **stretch** ≤ {A.MAX_SHARE:.0%} of gross income, the common bank guideline. Banks run their own checks.\n"
            f"- **Transfer duty**: {A.TRANSFER_DUTY_SOURCE}.\n"
            "- **Not included**: transfer and bond attorney fees, bond registration, moving costs.\n"
            "- **Rent benchmark**: an unverified assumption carried from Phase 1. It never ranks or colours anything.\n\n"
            "General information, not financial advice.")

brand_header('Find a home you can <em class="ss">actually afford.</em>',
             "Listings checked against your income, deposit and the real monthly cost, then placed on a map of the areas around them.")

if st.session_state.goto:
    st.session_state["main_tab"] = st.session_state.goto
    st.session_state.goto = None
if st.session_state.flash:
    st.toast(st.session_state.flash, icon=":material/check_circle:")
    st.session_state.flash = None

t_budget, t_discover, t_compare, t_short = st.tabs(TABS, key="main_tab", on_change="rerun")


def need_budget(where):
    empty(f"Set your budget in step 1 first: {where} depends on what you can afford.")
    if st.button("Go to step 1", key=f"go_budget_{where}"):
        done("Start with your income and deposit.", BUDGET)


# ---------------- 1 · BUDGET
with t_budget:
    section("Step 1 · Your numbers", 'What can you <em class="ss">really</em> carry each month?',
            "Two numbers get you started. We work out your price ceiling and check every listing against it.")
    b = buyer or Buyer(gross_income=0.0)
    with st.form("budget_form", border=False):
        c1, c2 = st.columns(2)
        income = c1.number_input("Gross monthly income (R)", min_value=0, step=1000, value=int(b.gross_income) or None,
                                 placeholder="e.g. 25 000", help="Before tax. Add a partner's income if you are buying together.")
        deposit = c2.number_input("Deposit you have saved (R)", min_value=0, step=5000, value=int(b.deposit))
        extras = st.number_input("Monthly levies, rates and insurance (R, your estimate)", min_value=0, step=100, value=int(b.monthly_extras),
                                 help="Listings do not show these. For a sectional-title flat, ask the agent for the levy and rates figures.")
        with st.expander("Assumptions: interest rate and term"):
            a1, a2 = st.columns(2)
            rate = a1.number_input("Interest rate (% a year)", min_value=0.0, max_value=30.0, step=0.25, value=float(b.rate_pct),
                                   help=f"Default is prime, {A.PRIME_RATE_SOURCE}. Use the rate your bank quotes you.")
            term = a2.selectbox("Term (years)", [20, 25, 30], index=[20, 25, 30].index(b.term_years))
        go = st.form_submit_button("Show homes I can afford", type="primary")
    if go:
        if not income:
            st.error("Enter your gross monthly income to continue.")
        else:
            nb = Buyer(gross_income=float(income), deposit=float(deposit), monthly_extras=float(extras), rate_pct=float(rate), term_years=int(term))
            st.session_state.buyer = nb
            n = int((with_affordability(listings, nb)["verdict"].isin(["comfortable", "stretch"])).sum())
            done(f"{n} homes fit within your ceiling of {r0(max_price(nb))}.", DISCOVER)
    if buyer:
        counts = ranked["verdict"].value_counts().reindex(["comfortable", "stretch", "over", "unknown"], fill_value=0).astype(int).to_dict()
        budget(buyer, max_price(buyer), counts, len(ranked), animate=first_view("budget"))
        if first_home_finance_band(buyer.gross_income):
            note(f"<b>You may qualify for First Home Finance</b> (formerly FLISP), a government subsidy for first-time buyers earning "
                 f"R{A.FHF_MIN_INCOME:,}–R{A.FHF_MAX_INCOME:,} a month as a household. It can go towards your deposit or reduce the loan. "
                 "Other conditions apply (citizenship or permanent residence, no previous housing subsidy, bond finance). "
                 f"{A.FHF_SOURCE}. Not included in the figures above.")
        if buyer.monthly_extras == 0:
            note("You have not added levies, rates or insurance. Monthly costs below are the bond only, so they read low.")

# ---------------- 2 · DISCOVER
with t_discover:
    section("Step 2 · Discover", 'See the areas <em class="ss">around</em> you.',
            "Each column is a suburb: taller means more listings, colour shows how many fit your budget. Tap one to see it and its neighbours. Drag to pan; right-drag or two-finger drag to tilt and turn.")
    if not buyer:
        need_budget("the map")
    elif areas["lat"].notna().sum() == 0:
        empty("No suburb coordinates yet. They are built by the data maintenance workflow.")
    else:
        sel = st.session_state.selected
        map_col, side = st.columns([2, 1], gap="medium")
        with map_col:
            event = st.pydeck_chart(map3d.deck(areas, sel, st.session_state.radius_km), on_select="rerun",
                                    selection_mode="single-object", key="map", height=560)
            tapped = map3d.selected_key(event)
            if tapped and tapped != st.session_state.last_tap:
                st.session_state.update(selected=tapped, last_tap=tapped)
                st.rerun()
            st.markdown('<div class="ss-legend">' + "".join(f'<span><i style="background:{c}"></i>{t}</span>' for c, t in map3d.LEGEND) + "</div>",
                        unsafe_allow_html=True)
            unplaced = int(areas["lat"].isna().sum())
            note("Columns stand on suburb centres from OpenStreetMap, not exact addresses."
                 + (f" {unplaced} suburb{'s' if unplaced != 1 else ''} could not be placed and appear in Compare only." if unplaced else ""))
        with side:
            if sel and sel in set(areas["suburb_key"]):
                row = areas.set_index("suburb_key").loc[sel]
                st.markdown(f"### {row['suburb']}\n{row['town']}")
                m1, m2 = st.columns(2)
                m1.metric("Within budget", f"{int(row['within_budget'])} of {int(row['listings'])}")
                m2.metric("Median price", rk(row["median_price"]))
                radius = st.slider("Surrounding area (km)", 1, 15, st.session_state.radius_km, key="radius_slider")
                if radius != st.session_state.radius_km:
                    st.session_state.radius_km = radius
                    st.rerun()
                near = neighbours(areas, sel, radius)
                if near.empty:
                    st.caption("No other listed suburbs inside this radius. Widen it to compare.")
                else:
                    st.dataframe(near[["suburb", "distance_km", "within_budget", "listings", "median_price"]].head(10), hide_index=True,
                                 use_container_width=True, column_config={
                                     "suburb": "Suburb", "distance_km": st.column_config.NumberColumn("km", format="%.1f"),
                                     "within_budget": "Fit", "listings": "Listed",
                                     "median_price": st.column_config.NumberColumn("Median", format="R %d")})
                if st.button(f"Compare homes in {row['suburb']}", type="primary", use_container_width=True):
                    st.session_state["f_suburbs"] = [sel]
                    done(f"Showing {row['suburb']}.", COMPARE)
                if not near.empty and st.button(f"Include {len(near)} nearby suburb{'s' if len(near) != 1 else ''}", use_container_width=True):
                    st.session_state["f_suburbs"] = [sel] + near["suburb_key"].tolist()
                    done(f"Showing {row['suburb']} and {len(near)} nearby.", COMPARE)
            else:
                st.markdown("### Where your budget goes furthest")
                st.caption("Tap a column on the map, or start with one of these.")
                for _, r in areas[areas["within_budget"] > 0].head(5).iterrows():
                    if st.button(f"{r['suburb']} · {int(r['within_budget'])} fit", key=f"pick_{r['suburb_key']}", use_container_width=True):
                        st.session_state.update(selected=r["suburb_key"])
                        st.rerun()

# ---------------- 3 · COMPARE
with t_compare:
    section("Step 3 · Compare", 'Ranked by what it <em class="ss">costs you</em>, not the price tag.',
            "Cheapest monthly commitment first. Open a card for the full breakdown, and shortlist the ones worth a viewing.")
    if not buyer:
        need_budget("ranking")
    else:
        names = areas.set_index("suburb_key")
        f1, f2, f3 = st.columns([2, 2, 1])
        picked = f1.multiselect("Suburbs", names.index.tolist(), key="f_suburbs", placeholder="All suburbs",
                                format_func=lambda k: f"{names.loc[k, 'suburb']} ({names.loc[k, 'town']})")
        verdicts = f2.pills("Show", ["comfortable", "stretch", "over", "unknown"], selection_mode="multi", default=["comfortable", "stretch"],
                            format_func={"comfortable": "Comfortable", "stretch": "Stretch", "over": "Over budget", "unknown": "Price on request"}.get,
                            key="f_verdicts")
        beds = f3.selectbox("Min. bedrooms", [0, 1, 2, 3], format_func=lambda n: "Any" if n == 0 else f"{n}+", key="f_beds")
        view = ranked
        if picked:
            view = view[view["suburb_key"].isin(picked)]
        if verdicts:
            view = view[view["verdict"].isin(verdicts)]
        if beds:
            view = view[view["bedrooms"].fillna(0) >= beds]
        st.caption(f"{len(view)} of {len(ranked)} listings")
        res = cards(view, buyer, set(st.session_state.shortlist), key="cards_compare", animate=first_view("cards_compare"))
        lid = res.get("toggle") if res else None
        if lid:
            sl = st.session_state.shortlist
            added = lid not in sl
            st.session_state.shortlist = sl + [lid] if added else [x for x in sl if x != lid]
            done("Added to your shortlist." if added else "Removed from your shortlist.")

# ---------------- 4 · SHORTLIST
with t_short:
    section("Step 4 · Shortlist", 'From browsing to a <em class="ss">viewing.</em>',
            "Your shortlist lives in this browser session only; download it to keep it.")
    sl = st.session_state.shortlist
    if not buyer:
        need_budget("the shortlist")
    elif not sl:
        empty("Nothing shortlisted yet. In step 3, tap Shortlist on the homes worth a closer look.")
    else:
        mine = ranked[ranked["listing_id"].isin(sl)]
        res = cards(mine, buyer, set(sl), key="cards_short", animate=False)
        lid = res.get("toggle") if res else None
        if lid:
            st.session_state.shortlist = [x for x in sl if x != lid]
            done("Removed from your shortlist.")
        out = mine[["Title", "suburb", "town", "price", "monthly_total", "share", "verdict", "transfer_duty", "upfront_cash", "income_needed", "URL"]].copy()
        out["assumptions"] = f"rate {buyer.rate_pct}% / {buyer.term_years}y, extras R{buyer.monthly_extras:.0f}/m, deposit R{buyer.deposit:.0f}"
        st.download_button("Download shortlist (CSV)", out.to_csv(index=False).encode(), "second-story-shortlist.csv", "text/csv")
        st.markdown("#### Before you make an offer")
        st.markdown(
            "1. **Get bond pre-approval** from a bank or bond originator: it turns the estimate above into a real number.\n"
            "2. **Ask the agent for levies, rates and any special levies**, then update your monthly extras in step 1.\n"
            "3. **Budget for attorney and bond registration fees**: they are not included here.\n"
            "4. **Visit at the times you would live there**: the commute, the noise, the street at night.")
        note("General information, not financial advice.")
