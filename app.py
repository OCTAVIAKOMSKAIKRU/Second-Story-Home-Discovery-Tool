"""Second Story Homes: find a home you can actually afford, and see what is around it.

Flow (same step-pill pattern as Second Story Finance): 1 Budget -> 2 Discover (3D map) -> 3 Compare -> 4 Shortlist.
Every figure comes from logic/; ui/ only draws. The scheduled scrape is run_scrape.py, not this file.
"""
import html
import os

import sys

import pandas as pd
import streamlit as st

# Checked before the ui imports: an older Streamlit fails there with an AttributeError that does not say why.
MIN_STREAMLIT = (1, 68)
_found = tuple(int(p) for p in st.__version__.split(".")[:2] if p.isdigit())
if _found < MIN_STREAMLIT:
    st.error(f"This app needs Streamlit {'.'.join(map(str, MIN_STREAMLIT))} or newer; this Python has {st.__version__} "
             f"({sys.executable}). Activate the project's environment (for example `conda activate homes`) and run "
             "`python -m streamlit run app.py`, or install the requirements: `python -m pip install -r requirements.txt`.")
    st.stop()

from logic import assumptions as A  # noqa: E402  (after the version check, on purpose)
from logic import area as AR
from logic import rents as RENTS
from logic.affordability import Buyer, first_home_finance_band, max_price
from logic.availability import RECENT_DAYS, shown_by_default
from logic.geo import neighbours
from logic.listings import GEOCODES_FILE, HISTORY_FILE, LISTINGS_FILE, load, location_note, suburbs, with_affordability
from ui import map3d
from ui.components import budget, cards, seen_label
from ui.theme import apply_theme, brand_header, empty, journey, note, section, sidebar_logo, status_strip

st.set_page_config(page_title="Second Story Homes", layout="wide", initial_sidebar_state="collapsed")
apply_theme()
DRIVE_HELP = ("Kilometres: straight line to the hub's Gautrain station. Minutes, when shown: driving by car with no traffic "
              "(OSRM on OpenStreetMap roads). Peak-hour traffic in Gauteng is often much slower.")
BUDGET, DISCOVER, COMPARE, SHORTLIST = TABS = ["1 · Budget", "2 · Discover", "3 · Compare", "4 · Shortlist"]
DEFAULTS = dict(buyer=None, selected=None, last_tap=None, radius_km=5, shortlist=[], flash=None, goto=None, seen=set(),
                include_old=False, visited=set(), work_hub=None)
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
def _load(stamp):
    return load()


@st.cache_data(show_spinner=False)
def _profile(stamp):
    return AR.load_profile()


@st.cache_data(show_spinner=False)
def _stations(stamp):
    return AR.load_stations()


@st.cache_data(show_spinner=False)
def _shapes(stamp):
    return AR.load_shapes()


@st.cache_data(show_spinner=False)
def _rents(stamp):
    return RENTS.medians(RENTS.load())


def _stamp():
    files = (LISTINGS_FILE, HISTORY_FILE, GEOCODES_FILE, AR.AREA_FILE, AR.STATIONS_FILE, AR.SHAPES_FILE, AR.DRIVE_FILE,
             RENTS.RENT_FILE)
    return tuple(os.path.getmtime(f) if os.path.exists(f) else 0 for f in files)


def legend_item(colour, text):
    """A legend swatch: a fill, or 'ring:#hex' / 'dot:#hex' for the outline and station markers."""
    kind, _, hexcol = colour.rpartition(":")
    style = {"ring": f"background:transparent;border:2px solid {hexcol};border-radius:99px",
             "dot": f"background:{hexcol};border-radius:99px"}.get(kind, f"background:{hexcol}")
    return f'<span><i style="{style}"></i>{html.escape(text)}</span>'


everything = _load(_stamp())
current = shown_by_default(everything)
# The availability guardrail: by default a buyer only sees listings seen for sale in the last RECENT_DAYS.
listings = everything if st.session_state.include_old else everything[current]
buyer = st.session_state.buyer
rent_table = _rents(_stamp())
ranked = with_affordability(listings, buyer, rent_table) if buyer and len(listings) else None
areas = AR.attach(suburbs(listings, buyer), _profile(_stamp())) if buyer and len(listings) else None
hub = st.session_state.work_hub

# ---------------- SIDEBAR: brand, snapshot facts, how we calculate
sidebar_logo()
with st.sidebar:
    st.caption(f"**{int(current.sum())} listings** seen for sale in the last {RECENT_DAYS} days · "
               f"{len(everything)} in the history")
    st.caption(f"{everything.dropna(subset=['lat'])['suburb_key'].nunique()} suburbs placed on the map")
    with st.expander("Is it still for sale?"):
        st.markdown(
            f"We check the portal's search results every night. A listing that appears there is for sale; one that stops "
            f"appearing has usually sold or been withdrawn. Each card says when we last saw it. Listings not seen for "
            f"{RECENT_DAYS} days are hidden unless you ask for them. We cannot open individual listing pages to check them "
            "(the portal refuses automated requests, and we do not disguise ours), so always confirm with the agent.")
    with st.expander("How we calculate"):
        st.markdown(
            f"- **Monthly, all-in** = bond repayment + your monthly extras (levies, rates, insurance). Listings do not include those, so add your own estimate.\n"
            f"- **Bond**: standard amortising loan at the rate you choose (default {A.DEFAULT_PRIME_RATE_PCT}% prime: {A.PRIME_RATE_SOURCE}). Use the rate your bank quotes you.\n"
            f"- **Comfortable** ≤ {A.COMFORTABLE_SHARE:.0%}, **stretch** ≤ {A.MAX_SHARE:.0%} of gross income, the common bank guideline. Banks run their own checks.\n"
            f"- **Transfer duty**: {A.TRANSFER_DUTY_SOURCE}.\n"
            "- **Not included**: transfer and bond attorney fees, bond registration, moving costs.\n"
            f"- **Local rent**: the median advertised rent of similar homes (same bedroom band, else all sizes) in the same suburb, "
            f"from Property24 rental adverts seen in the last {RENTS.MAX_AGE_DAYS} days. Shown only with at least {RENTS.MIN_SAMPLE} adverts. "
            "Advertised rents, not signed leases, and renting carries no levies, rates or maintenance, so compare like with like.\n"
            "- **Rent benchmark**: an unverified assumption carried from Phase 1, shown only where we have no local rent. It never ranks or colours anything.\n\n"
            "General information, not financial advice.")

brand_header('Find a home you can <em class="ss">actually afford.</em>',
             "Listings checked against your income, deposit and the real monthly cost, then placed on a map of the areas around them.")

newest = everything.loc[current, "last_seen_at"].max() if current.any() else None
oldest_hidden = everything.loc[~current, "last_seen_at"].max() if (~current).any() else None
status_strip(int(current.sum()), int((~current).sum()), newest, oldest_hidden, RECENT_DAYS)
if (~current).any():
    st.toggle(f"Include {int((~current).sum())} older listings (not seen recently, most are likely gone)", key="include_old")


def journey_state():
    """Where the buyer is in the funnel and the one next thing worth doing, in plain words."""
    if not buyer:
        return 0, "Start with two numbers, your gross monthly income and your deposit. It takes under a minute."
    if ranked is None:
        return 1, "No listings to check yet. Include older listings above, or come back after the next nightly collection."
    sl = st.session_state.shortlist
    if sl:
        return 3, (f"{len(sl)} home{'s' if len(sl) != 1 else ''} shortlisted. Next: download your list, then ask a bank "
                   "or bond originator for pre-approval.")
    sel = st.session_state.selected
    if sel and sel in set(areas["suburb_key"]):
        row = areas.set_index("suburb_key").loc[sel]
        return 2, (f"{row['suburb']}: {int(row['within_budget'])} of {int(row['listings'])} homes fit. "
                   "Next: compare them by what they cost you each month, or include the suburbs around it.")
    fit = int(ranked["verdict"].isin(["comfortable", "stretch"]).sum())
    nsub = int((areas["within_budget"] > 0).sum())
    near = f" The suggestions under the map start closest to {hub}." if hub else ""
    return 1, (f"Your ceiling is {r0(max_price(buyer))}: {fit} home{'s' if fit != 1 else ''} fit across {nsub} "
               f"suburb{'s' if nsub != 1 else ''}.{near} Next: tap a suburb on the map to see it and the areas around it.")


journey(TABS, *journey_state())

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


AVAIL_TEXT = {
    "live": "Seen for sale on Property24 {seen}.",
    "recent": "Last seen for sale {seen}. It may have sold since.",
    "under_offer": "Marked under offer when we last saw it, {seen}.",
    "stale": "Not seen for sale since {seen}. It has most likely sold or been withdrawn.",
    "sold": "Marked sold when we last saw it, {seen}.",
}


@st.dialog("Listing preview", width="large")
def preview(lid):
    """Everything we know about a listing before the buyer leaves for the portal."""
    hit = ranked[ranked["listing_id"] == lid]
    if hit.empty:
        st.write("This listing is no longer in the current view.")
        return
    r = hit.iloc[0]
    av = r["availability"]
    msg = AVAIL_TEXT[av].format(seen=seen_label(r["last_seen_at"]))
    (st.success if av == "live" else st.warning if av in ("recent", "under_offer") else st.error)(msg)
    st.markdown(f"### {r['Title']}")
    facts = [f"{int(r['bedrooms'])} bed" if pd.notna(r["bedrooms"]) else None,
             f"{int(r['Bathrooms'])} bath" if r["Bathrooms"] else None, f"{int(r['Parking'])} parking" if r["Parking"] else None]
    st.caption(" · ".join([f"{r['suburb']}, {r['town']}"] + [f for f in facts if f])
               + (" · Price reduced" if r.get("Price_Reduced") == "Yes" else ""))
    if r["verdict"] == "unknown":
        st.info("No usable price in the listing. Ask the agent for it before comparing.")
    else:
        c1, c2, c3 = st.columns(3)
        c1.metric("Price", rk(r["price"]))
        c2.metric("Per month, all-in", r0(r["monthly_total"]))
        c3.metric("Of gross income", f"{r['share']:.0%}")
        st.markdown(
            f"| | |\n|---|---:|\n| Bond repayment ({buyer.rate_pct}%, {buyer.term_years} years) | {r0(r['repayment'])} |\n"
            f"| Your monthly extras | {r0(buyer.monthly_extras)} |\n| Transfer duty | {r0(r['transfer_duty'])} |\n"
            f"| Cash upfront (deposit + duty) | {r0(r['upfront_cash'])} |\n| Income that keeps it under {A.MAX_SHARE:.0%} | {r0(r['income_needed'])} |"
            + (f"\n| Similar homes here rent for (median, {RENTS.band_label(r['rent_band'])}, {int(r['rent_n'])} adverts) | {r0(r['rent_local'])} |"
               if pd.notna(r.get("rent_local")) else "")
            + (f"\n| Your rent now | {r0(buyer.current_rent)} |" if buyer.current_rent > 0 else ""))
        if pd.notna(r.get("rent_local")):
            gap = r["buy_minus_rent"]
            note(f"Buying costs about <b>{r0(abs(gap))} {'less' if gap <= 0 else 'more'}</b> a month than renting a similar home here. "
                 "Renting has no levies, rates or maintenance; buying builds equity. General information, not financial advice.")
    st.markdown("**Before you contact the agent:** ask whether it is still available, the levy and rates figures, "
                "and whether any offers are on the table.")
    shortlisted = lid in st.session_state.shortlist
    b1, b2 = st.columns(2)
    if b1.button("Remove from shortlist" if shortlisted else "Add to shortlist", use_container_width=True, key="pv_sl"):
        sl = st.session_state.shortlist
        st.session_state.shortlist = [x for x in sl if x != lid] if shortlisted else sl + [lid]
        done("Removed from your shortlist." if shortlisted else "Added to your shortlist.")
    if isinstance(r["URL"], str) and r["URL"].startswith("https://www.property24.com/"):
        b2.link_button("Open on Property24", r["URL"], width="stretch", type="primary" if av != "stale" else "secondary")
    note("Opens the portal in a new tab. If it says the listing is no longer available, it has sold or been withdrawn since we last saw it.")


def handle(res):
    """Card triggers: shortlist toggle or preview."""
    if not res:
        return
    if res.get("preview"):
        preview(res["preview"])
    lid = res.get("toggle")
    if lid:
        sl = st.session_state.shortlist
        added = lid not in sl
        st.session_state.shortlist = sl + [lid] if added else [x for x in sl if x != lid]
        done("Added to your shortlist." if added else "Removed from your shortlist.")


def living_here(row):
    """Commute, everyday services and safety status for the selected suburb, from data/area_profile.csv."""
    st.markdown('<div class="ss-band"><span class="ss-lbl">Living here</span>'
                '<h3>Getting to work, and <em class="ss">everyday life.</em></h3></div>', unsafe_allow_html=True)
    if "gautrain_km" not in row or pd.isna(row.get("gautrain_km")):
        empty("This suburb has no area profile yet. It is built nightly from OpenStreetMap.")
        return
    c1, c2, c3 = st.columns(3)
    c1.metric("Nearest Gautrain", f"{row['gautrain_km']:.1f} km", help=f"{row['nearest_gautrain']}. Straight line, not travel time.")
    col = AR.hub_col(hub)
    if col and pd.notna(row.get(col)):
        c2.metric(f"To {hub}", f"{row[col]:.0f} km{AR.drive_text(row, hub)}", help=DRIVE_HELP)
    else:
        c2.metric("To Sandton", f"{row['km_Sandton']:.0f} km{AR.drive_text(row, 'Sandton')}" if pd.notna(row.get("km_Sandton")) else "–",
                  help=DRIVE_HELP)
    c3.metric("To Pretoria CBD", f"{row['km_Pretoria CBD']:.0f} km{AR.drive_text(row, 'Pretoria CBD')}"
              if pd.notna(row.get("km_Pretoria CBD")) else "–", help=DRIVE_HELP)
    tiles = "".join(
        f'<div><b>{int(row[c])}</b><span>{label}</span><i>{AR.relative(areas, c, row[c])}</i></div>'
        for c, label in AR.SERVICES.items() if pd.notna(row.get(c)))
    if not tiles:
        note("Nearby services have not been counted for this suburb yet. Commute distances above are ready.")
    else:
        st.markdown(f'<div class="ss-tiles">{tiles}</div>', unsafe_allow_html=True)
        note(f"Places mapped in OpenStreetMap within {int(row['around_m']) / 1000:.0f} km of the suburb centre, compared with the "
             "other suburbs here. Some areas, townships especially, are under-mapped, so a low count can mean missing map data.")
    note("<b>Safety is not scored yet.</b> We will only show it from SAPS station statistics matched to police precinct "
         "boundaries and population, so the figure is a rate for the right area. Until then, check the "
         "SAPS crime statistics for the local station and ask neighbours and the agent.")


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
        c3, c4 = st.columns(2)
        rent_now = c4.number_input("What you pay in rent now (R, optional)", min_value=0, step=500, value=int(b.current_rent),
                                   help="We show which homes would cost you no more each month than renting does today.")
        extras = c3.number_input("Monthly levies, rates and insurance (R, your estimate)", min_value=0, step=100, value=int(b.monthly_extras),
                                 help="Listings do not show these. For a sectional-title flat, ask the agent for the levy and rates figures.")
        work = st.selectbox("Where will you work?", [AR.REMOTE] + AR.HUBS,
                            index=([AR.REMOTE] + AR.HUBS).index(st.session_state.work_hub or AR.REMOTE),
                            help="We rank areas by distance to this hub's Gautrain station. Working remotely? "
                                 "Then the whole province is open to you, and the outer suburbs usually cost less.")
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
            nb = Buyer(gross_income=float(income), deposit=float(deposit), monthly_extras=float(extras), rate_pct=float(rate), term_years=int(term),
                       current_rent=float(rent_now or 0))
            st.session_state.buyer = nb
            st.session_state.work_hub = None if work == AR.REMOTE else work
            n = int((with_affordability(listings, nb, rent_table)["verdict"].isin(["comfortable", "stretch"])).sum()) if len(listings) else 0
            done(f"{n} homes fit within your ceiling of {r0(max_price(nb))}.", DISCOVER)
    if buyer and ranked is not None:
        counts = ranked["verdict"].value_counts().reindex(["comfortable", "stretch", "over", "unknown"], fill_value=0).astype(int).to_dict()
        budget(buyer, max_price(buyer), counts, len(ranked), animate=first_view("budget"))
        if first_home_finance_band(buyer.gross_income):
            note(f"<b>You may qualify for First Home Finance</b> (formerly FLISP), a government subsidy for first-time buyers earning "
                 f"R{A.FHF_MIN_INCOME:,}–R{A.FHF_MAX_INCOME:,} a month as a household. It can go towards your deposit or reduce the loan. "
                 "Other conditions apply (citizenship or permanent residence, no previous housing subsidy, bond finance). "
                 f"{A.FHF_SOURCE}. Not included in the figures above.")
        priced = ranked[ranked["verdict"] != "unknown"]
        # Paying a rent does not mean a bank will lend the same amount: a home above MAX_SHARE of income is usually
        # declined however low it is next to rent, so it is counted apart, never among the homes that "work".
        in_budget = priced["verdict"].isin(["comfortable", "stretch"])

        def over_line(n):
            return (f" {n} more would too, but take over {A.MAX_SHARE:.0%} of your income, which banks usually decline."
                    if n else "")
        vs_local = priced["rent_local"].notna()
        if vs_local.any():
            le = priced["buy_minus_rent"] <= 0
            note(f"<b>Buy or rent?</b> {int((le & in_budget).sum())} of the {int(vs_local.sum())} priced homes we can compare are "
                 "within your budget and cost no more a month than similar homes in the same suburb are advertised to rent for. "
                 "Filter for them in step 3." + over_line(int((le & ~in_budget).sum()))
                 + (" <b>This is the bond only:</b> add levies, rates and insurance above, or buying will look cheaper than it is."
                    if buyer.monthly_extras == 0 else ""))
        if buyer.current_rent > 0:
            le = priced["buy_minus_my_rent"] <= 0
            note(f"<b>{int((le & in_budget).sum())} homes within your budget</b> would cost no more each month than the "
                 f"{r0(buyer.current_rent)} rent you pay now (bond plus your extras, before maintenance)."
                 + over_line(int((le & ~in_budget).sum())))
        if buyer.monthly_extras == 0:
            note("You have not added levies, rates or insurance. Monthly costs below are the bond only, so they read low.")

# ---------------- 2 · DISCOVER
with t_discover:
    section("Step 2 · Discover", 'See the areas <em class="ss">around</em> you.',
            "Each column is a suburb: taller means more homes for sale, colour shows how many fit your budget. "
            "Tap a column to see it and its neighbours. Drag to pan; right-drag or two-finger drag to tilt and turn.")
    if not buyer:
        need_budget("the map")
    elif areas is None:
        empty("No listings seen recently to place on the map. Include older listings above to explore the last snapshot.")
    elif areas["lat"].notna().sum() == 0:
        empty("No suburb coordinates yet. They are built by the data maintenance workflow.")
    else:
        sel = st.session_state.selected
        sel = sel if sel in set(areas["suburb_key"]) else None
        stations = _stations(_stamp())
        shapes = _shapes(_stamp())
        event = st.pydeck_chart(map3d.deck(areas, sel, st.session_state.radius_km, stations, AR.hub_station(stations, hub),
                                           shapes),
                                on_select="rerun",
                                selection_mode="single-object", key="map", height=660)
        tapped = map3d.selected_key(event)
        if tapped and tapped != st.session_state.last_tap:
            st.session_state.update(selected=tapped, last_tap=tapped)
            done(f"{areas.set_index('suburb_key').loc[tapped, 'suburb']} selected. Its neighbours are listed below the map.")
        st.markdown('<div class="ss-legend">' + "".join(legend_item(c, t) for c, t in map3d.LEGEND
                                                           if stations is not None or not c.startswith("dot:"))
                    + (f'<span><i class="arc"></i>Your commute to {html.escape(hub)}</span>' if hub and sel else "")
                    + "</div>", unsafe_allow_html=True)
        unplaced = int(areas["lat"].isna().sum())
        approx = int((areas["lat"].notna() & areas["placed_at"].astype(bool)).sum()) if "placed_at" in areas else 0
        note("Map data © OpenStreetMap contributors (ODbL), basemap © CARTO. "
             + (f"Shaded areas are suburb outlines from OpenStreetMap ({sum(k in shapes for k in areas['suburb_key'])} "
                "suburbs); the rest stand as columns on their centres. Height is the number of listings. Positions are "
                "suburbs, not exact addresses." if shapes else
                "Columns stand on suburb centres from OpenStreetMap, not exact addresses.")
             + (f" {approx} suburb{'s are' if approx != 1 else ' is'} placed approximately, on the area "
                f"{'they belong' if approx != 1 else 'it belongs'} to." if approx else "")
             + (f" {unplaced} suburb{'s' if unplaced != 1 else ''} could not be placed and appear in Compare only." if unplaced else ""))

        if sel:
            row = areas.set_index("suburb_key").loc[sel]
            if pd.isna(row["lat"]):
                note(f"{row['suburb']} could not be placed on the map yet, so the map shows every placed suburb instead.")
            st.markdown(f'<div class="ss-band"><span class="ss-lbl">Selected area</span><h3>{row["suburb"]} '
                        f'<em class="ss">{row["town"]}</em></h3></div>', unsafe_allow_html=True)
            if location_note(row):
                note(html.escape(location_note(row)))
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Within budget", f"{int(row['within_budget'])} of {int(row['listings'])}")
            m2.metric("Median price", rk(row["median_price"]))
            m3.metric("From", rk(row["lowest_price"]))
            m4.metric("Fit share", f"{row['fit_share']:.0%}" if row["priced"] else "–")
            note(f"<b>Price movement:</b> {map3d.moves_text(row)} on listings we have watched here. A cut can mean room "
                 "to negotiate. This is asking prices only, not a valuation or a growth rate: those need deeds or "
                 "Lightstone data.")
            c_l, c_r = st.columns([3, 2], gap="large")
            with c_l:
                radius = st.slider("Surrounding area (km)", 1, 15, st.session_state.radius_km, key="radius_slider",
                                   help="The ring on the map. Suburbs inside it are listed here.")
                if radius != st.session_state.radius_km:
                    st.session_state.radius_km = radius
                    st.rerun()
                near = neighbours(areas, sel, radius)
                if near.empty:
                    st.caption("No other suburbs with listings inside this radius. Widen it to compare.")
                else:
                    st.dataframe(near[["suburb", "distance_km", "within_budget", "listings", "median_price"]].head(12), hide_index=True,
                                 use_container_width=True, column_config={
                                     "suburb": "Suburb", "distance_km": st.column_config.NumberColumn("km", format="%.1f"),
                                     "within_budget": "Fit", "listings": "For sale",
                                     "median_price": st.column_config.NumberColumn("Median", format="R %d")})
            with c_r:
                st.markdown("**What next?**")
                st.caption("Compare ranks every home by what it costs you each month, not by the price tag.")
                if st.button(f"Compare homes in {row['suburb']}", type="primary", use_container_width=True):
                    st.session_state["f_suburbs"] = [sel]
                    done(f"Showing {row['suburb']}, cheapest monthly cost first.", COMPARE)
                if not near.empty and st.button(f"Include {len(near)} nearby suburb{'s' if len(near) != 1 else ''}", use_container_width=True):
                    st.session_state["f_suburbs"] = [sel] + near["suburb_key"].tolist()
                    done(f"Showing {row['suburb']} and {len(near)} nearby.", COMPARE)
                if st.button("Clear selection", use_container_width=True):
                    st.session_state.update(selected=None)
                    st.rerun()
            living_here(row)
        else:
            lbl = f"In budget, closest to {hub}" if hub else "Where your budget goes furthest"
            st.markdown(f'<div class="ss-band"><span class="ss-lbl">{lbl}</span>'
                        '<h3>Tap a column, or start with <em class="ss">one of these.</em></h3></div>', unsafe_allow_html=True)
            top = AR.best_for(areas, hub).head(6)
            col = AR.hub_col(hub)
            if top.empty:
                st.caption("No suburb has a home inside your ceiling yet. Check your deposit and extras in step 1, or include older listings.")
            cols = st.columns(3)
            for i, (_, r) in enumerate(top.iterrows()):
                dist = f" · {r[col]:.0f} km" if col and col in r and pd.notna(r[col]) else ""
                if cols[i % 3].button(f"{r['suburb']} · {int(r['within_budget'])} of {int(r['listings'])} fit{dist}",
                                      key=f"pick_{r['suburb_key']}", use_container_width=True):
                    st.session_state.update(selected=r["suburb_key"])
                    st.rerun()

# ---------------- 3 · COMPARE
with t_compare:
    section("Step 3 · Compare", 'Ranked by what it <em class="ss">costs you</em>, not the price tag.',
            "Cheapest monthly commitment first. Open a card for the full breakdown, and shortlist the ones worth a viewing.")
    if not buyer:
        need_budget("ranking")
    elif ranked is None:
        empty("No listings seen recently. Include older listings above to see the last snapshot.")
    else:
        names = areas.set_index("suburb_key")
        f1, f2, f3, f4 = st.columns([2, 2, 1, 1])
        picked = f1.multiselect("Suburbs", names.index.tolist(), key="f_suburbs", placeholder="All suburbs",
                                format_func=lambda k: f"{names.loc[k, 'suburb']} ({names.loc[k, 'town']})")
        verdicts = f2.pills("Show", ["comfortable", "stretch", "over", "unknown"], selection_mode="multi", default=["comfortable", "stretch"],
                            format_func={"comfortable": "Comfortable", "stretch": "Stretch", "over": "Over budget", "unknown": "Price on request"}.get,
                            key="f_verdicts")
        beds = f3.selectbox("Min. bedrooms", [0, 1, 2, 3], format_func=lambda n: "Any" if n == 0 else f"{n}+", key="f_beds")
        rent_opts = ["any", "local"] + (["mine"] if buyer.current_rent > 0 else [])
        vs_rent = f4.selectbox("Against rent", rent_opts, key="f_rent",
                               format_func={"any": "Any", "local": "≤ local rent", "mine": "≤ my rent"}.get,
                               help="Local rent: the median advertised rent of similar homes in the same suburb.")
        view = ranked
        if vs_rent == "local":
            view = view[view["buy_minus_rent"] <= 0]
        elif vs_rent == "mine":
            view = view[view["buy_minus_my_rent"] <= 0]
        if picked:
            view = view[view["suburb_key"].isin(picked)]
        if verdicts:
            view = view[view["verdict"].isin(verdicts)]
        if beds:
            view = view[view["bedrooms"].fillna(0) >= beds]
        st.caption(f"{len(view)} of {len(ranked)} listings")
        handle(cards(view, buyer, set(st.session_state.shortlist), key="cards_compare", animate=first_view("cards_compare")))

# ---------------- 4 · SHORTLIST
with t_short:
    section("Step 4 · Shortlist", 'From browsing to a <em class="ss">viewing.</em>',
            "Your shortlist lives in this browser session only; download it to keep it.")
    sl = st.session_state.shortlist
    if not buyer:
        need_budget("the shortlist")
    elif not sl or ranked is None:
        empty("Nothing shortlisted yet. In step 3, tap Shortlist on the homes worth a closer look.")
    else:
        mine = ranked[ranked["listing_id"].isin(sl)]
        handle(cards(mine, buyer, set(sl), key="cards_short", animate=False))
        out = mine[["Title", "suburb", "town", "price", "monthly_total", "share", "verdict", "transfer_duty", "upfront_cash",
                    "income_needed", "rent_local", "rent_n", "availability", "last_seen", "URL"]].copy()
        out["assumptions"] = f"rate {buyer.rate_pct}% / {buyer.term_years}y, extras R{buyer.monthly_extras:.0f}/m, deposit R{buyer.deposit:.0f}"
        st.download_button("Download shortlist (CSV)", out.to_csv(index=False).encode(), "second-story-shortlist.csv", "text/csv")
        st.markdown("#### Before you make an offer")
        st.markdown(
            "1. **Get bond pre-approval** from a bank or bond originator: it turns the estimate above into a real number.\n"
            "2. **Ask the agent for levies, rates and any special levies**, then update your monthly extras in step 1.\n"
            "3. **Budget for attorney and bond registration fees**: they are not included here.\n"
            "4. **Visit at the times you would live there**: the commute, the noise, the street at night.")
        note("General information, not financial advice.")
