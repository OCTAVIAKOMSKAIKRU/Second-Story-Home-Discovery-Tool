"""The availability guardrail: stale listings must not reach a buyer as if they were for sale."""
import pandas as pd

from logic import availability as av

NOW = "2026-12-13T12:00:00Z"


def _snap(urls, **extra):
    return pd.DataFrame({"URL": urls, "Title": ["t"] * len(urls), **extra})


def test_tile_status_words_and_classes():
    assert av.tile_status("3 bed house Under Offer R 500 000") == "under_offer"
    assert av.tile_status("SOLD R 450 000") == "sold"
    assert av.tile_status("Reduced R 450 000", ["p24_reducedBanner"]) == "available"
    assert av.tile_status("Soldier Street flat") == "available"   # word boundary, not a substring


def test_history_keeps_first_seen_and_ages_out_missing_listings():
    day1 = av.upsert_history(None, _snap(["https://x/a?p=1", "https://x/b"]), "2026-12-01T00:00:00Z")
    day2 = av.upsert_history(day1, _snap(["https://x/a?p=2"]), "2026-12-12T00:00:00Z")
    rows = day2.set_index("listing_id")
    assert len(day2) == 2                                    # nothing deleted
    assert rows.loc["https://x/a", "first_seen"] == "2026-12-01T00:00:00Z"
    assert rows.loc["https://x/a", "last_seen"] == "2026-12-12T00:00:00Z"
    assert rows.loc["https://x/a", "times_seen"] == 2
    out = av.annotate(day2, NOW).set_index("listing_id")
    assert out.loc["https://x/a", "availability"] == "live"
    assert out.loc["https://x/b", "availability"] == "stale"


def test_annotate_bands_and_status_override():
    df = pd.DataFrame({
        "last_seen": ["2026-12-12T12:00:00Z", "2026-12-08T12:00:00Z", "2026-11-01T00:00:00Z", "2026-12-13T00:00:00Z", "2026-12-13T00:00:00Z"],
        "Listing_Status": ["available", "available", "available", "under_offer", "sold"],
    })
    got = av.annotate(df, NOW)["availability"].tolist()
    assert got == ["live", "recent", "stale", "under_offer", "sold"]
    assert av.shown_by_default(av.annotate(df, NOW)).tolist() == [True, True, False, True, False]


def test_legacy_snapshot_is_dated_and_hidden():
    h = av.history_from_legacy(_snap(["https://x/a?q", "https://x/a?r", "https://x/b"]))
    assert len(h) == 2 and (h["last_seen"] == av.LEGACY_LAST_SEEN).all()
    assert not av.shown_by_default(av.annotate(h, NOW)).any()


def test_first_price_is_kept_and_moves_are_measured():
    import pandas as pd
    from logic.availability import price_moves, upsert_history
    snap = lambda prices: pd.DataFrame({"URL": ["https://p24/a", "https://p24/b", "https://p24/c"], "Price": prices,
                                        "Price_Reduced": ["No", "No", "No"]})
    h = upsert_history(None, snap([500_000, 600_000, 700_000]), "2026-12-01T00:00:00Z")
    h = upsert_history(h, snap([480_000, 600_000, 720_000]), "2026-12-08T00:00:00Z")
    h = upsert_history(h, snap([470_000, 600_000, 720_000]), "2026-12-13T00:00:00Z")
    assert h.sort_values("URL")["First_Price"].tolist() == [500_000, 600_000, 700_000]
    assert price_moves(h.sort_values("URL")).tolist() == ["cut", "", "rise"]


def test_history_without_first_price_starts_from_its_last_price():
    import pandas as pd
    from logic.availability import upsert_history
    old = pd.DataFrame({"URL": ["https://p24/a"], "Price": [550_000], "listing_id": ["https://p24/a"],
                        "first_seen": ["2026-01-18T01:57:25Z"], "last_seen": ["2026-01-18T01:57:25Z"], "times_seen": [1]})
    h = upsert_history(old, pd.DataFrame({"URL": ["https://p24/a"], "Price": [520_000]}), "2026-12-13T00:00:00Z")
    assert h["First_Price"].tolist() == [550_000]
