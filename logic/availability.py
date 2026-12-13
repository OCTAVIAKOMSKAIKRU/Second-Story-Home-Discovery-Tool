"""Is a listing still for sale? The guardrail between a stale snapshot and a buyer.

What we can observe (probe of 13 Dec 2026, docs/DATA_SOURCING.md): the portal's search
results list active listings and badge price reductions. Its individual listing pages
answer automated requests with HTTP 503, so we cannot open a listing to check it, and we
do not disguise requests to get round that. The honest signal is therefore *when we last
saw the listing in search results*:

- live:   seen in a search snapshot within FRESH_DAYS
- recent: last seen within RECENT_DAYS; may have gone since
- stale:  not seen for longer; most likely sold or withdrawn, hidden by default
- sold / under_offer: the search tile itself said so

listing_history.csv keeps every listing ever seen with first_seen and last_seen, so a
listing that drops out of the results ages into 'stale' instead of staying on screen.
"""
import re

import pandas as pd

FRESH_DAYS = 2
RECENT_DAYS = 7
# The pre-Phase-2 snapshot recorded no collection time. Git history shows its last automated
# update on 2026-01-18 01:57 UTC (commit 55c4930), so its rows were last seen then at the latest.
LEGACY_LAST_SEEN = "2026-01-18T01:57:25Z"

_SOLD = re.compile(r"\bsold\b", re.I)
_OFFER = re.compile(r"under offer|offer pending|offer accepted", re.I)


def tile_status(text, classes=()):
    """Status from a search tile's text and class names: 'sold', 'under_offer' or 'available'."""
    blob = " ".join([text or "", " ".join(classes or [])])
    if _SOLD.search(blob) or re.search(r"soldbanner|soldbadge", blob, re.I):
        return "sold"
    if _OFFER.search(blob) or re.search(r"underoffer", blob, re.I):
        return "under_offer"
    return "available"


def listing_key(url):
    """One listing per URL path; tracking parameters after '?' vary between snapshots."""
    return url.split("?")[0] if isinstance(url, str) else None


def upsert_history(history, snapshot, seen_at):
    """Merge a validated snapshot into the history. Rows are never deleted: a listing missing
    from the snapshot keeps its old last_seen and ages out of view on its own."""
    snap = snapshot.copy()
    snap["listing_id"] = snap["URL"].map(listing_key)
    snap["last_seen"] = seen_at
    if "Listing_Status" not in snap:
        snap["Listing_Status"] = "available"
    if history is None or history.empty:
        snap["first_seen"] = seen_at
        snap["times_seen"] = 1
        if "Price" in snap:
            snap["First_Price"] = snap["Price"]
        return snap.reset_index(drop=True)
    prev = history.set_index("listing_id")
    snap["first_seen"] = snap["listing_id"].map(prev["first_seen"]).fillna(seen_at)
    snap["times_seen"] = snap["listing_id"].map(prev["times_seen"]).fillna(0).astype(int) + 1
    # The asking price when we first saw the listing, kept so later cuts or rises can be measured.
    # History rows from before this column use their last recorded price: the earliest we still have.
    if "Price" in snap:
        last = prev["Price"] if "Price" in prev else pd.Series(dtype=float)
        earliest = prev["First_Price"].fillna(last) if "First_Price" in prev else last
        snap["First_Price"] = snap["listing_id"].map(earliest).fillna(snap["Price"])
    kept = history[~history["listing_id"].isin(snap["listing_id"])]
    return pd.concat([kept, snap], ignore_index=True)


def history_from_legacy(legacy):
    """Seed the history from the pre-Phase-2 CSV, dated by LEGACY_LAST_SEEN (no fresher evidence)."""
    h = legacy.copy()
    h["listing_id"] = h["URL"].map(listing_key)
    h = h.drop_duplicates("listing_id")
    h["first_seen"] = h["last_seen"] = h.get("Scraped_At", pd.Series(index=h.index, dtype=object)).fillna(LEGACY_LAST_SEEN)
    h["times_seen"] = 1
    if "Price" in h:
        h["First_Price"] = h["Price"]
    h["Listing_Status"] = h.get("Listing_Status", pd.Series(index=h.index, dtype=object)).fillna("available")
    return h.reset_index(drop=True)


def price_moves(df):
    """Per listing: 'cut', 'rise' or '' against the first asking price we saw, or the portal's reduced tag."""
    if "Price" not in df:
        return pd.Series("", index=df.index)
    now = pd.to_numeric(df["Price"], errors="coerce")
    first = pd.to_numeric(df["First_Price"], errors="coerce").fillna(now) if "First_Price" in df else now
    reduced = df.get("Price_Reduced", pd.Series("", index=df.index)).eq("Yes")
    move = pd.Series("", index=df.index)
    move[(now < first) | reduced] = "cut"
    move[(now > first) & ~reduced] = "rise"
    return move


def annotate(df, now=None):
    """Add days_since_seen and availability (live | recent | stale | sold | under_offer)."""
    now = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    last = pd.to_datetime(df["last_seen"].fillna(LEGACY_LAST_SEEN), utc=True, errors="coerce")
    days = (now - last).dt.total_seconds() / 86400
    out = df.assign(last_seen_at=last, days_since_seen=days.round(1))
    status = out.get("Listing_Status", pd.Series("available", index=out.index)).fillna("available")
    age = pd.Series("stale", index=out.index)
    age[days <= RECENT_DAYS] = "recent"
    age[days <= FRESH_DAYS] = "live"
    out["availability"] = age
    out.loc[(status == "under_offer") & (age != "stale"), "availability"] = "under_offer"
    out.loc[status == "sold", "availability"] = "sold"
    return out


def shown_by_default(df):
    """Listings a buyer should see without asking: not sold, and seen in the last RECENT_DAYS."""
    return df["availability"].isin(["live", "recent", "under_offer"])
