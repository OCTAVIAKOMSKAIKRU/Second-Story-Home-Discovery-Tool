"""Raw capture and replay (scraper/raw_store.py, scripts/replay_raw.py), the schema.org cross-check, tile reasons in
the ledger and the catch-up rotation (run_scrape.resume_after).

Why (30 Dec 2026): rent runs recorded 29-57 "parse failures" a night with no way to tell adverts skipped on purpose
from tiles the parser lost; a missed night (27 Dec) skipped its areas for a whole cycle; and no fetched page was kept,
so nothing could be checked or re-parsed after the fact. No network: pages come from the fakes in
tests/test_polite_ingestion.py."""
import gzip
import json
import os
from datetime import datetime, timezone

import pandas as pd
import pytest
from bs4 import BeautifulSoup

import run_scrape
from scraper import ledger as L
from scraper import raw_store
from scraper.scraper import Property24Scraper, crosscheck, crosscheck_problems
from scripts import collect_rents as C
from scripts import replay_raw
from scripts import scheduled_scrape as SCHED
from tests.test_polite_ingestion import (AREA_PATHS, SITE, FakeSite, Resp, fetcher, run_main, search_page,  # noqa: F401
                                         tiles, workdir)
from tests.test_rents import KEY, areas, rent_tiles  # noqa: F401

AGENT_PAGE = (
    '<html><script>var agent = {"name": "Jane Seller"};</script>'
    '<span itemscope itemtype="http://schema.org/RealEstateAgent"><span itemprop="name">Acme Realty Ltd</span></span>'
    '<div class="js_resultTile p24_promotedTile"><a href="/to-rent/fleurhof/roodepoort/gauteng/1645/9">x</a>'
    '<span class="p24_title">2 Bedroom Apartment</span>'
    '<span class="p24_price" itemprop="price" content="5500">R 5 500</span>'
    '<span class="p24_brandingAgentName">Jane Seller</span><div class="p24_agencyBranding">Acme Realty Ltd</div></div>'
    '<div class="p24_contactText">Call 082 000 0000</div></html>')


# --- redaction ----------------------------------------------------------------------------------------------
def test_redaction_removes_agents_contacts_and_scripts_and_keeps_every_tile():
    out = raw_store.redact(AGENT_PAGE)
    for gone in ("Jane Seller", "Acme Realty", "082 000 0000", "<script"):
        assert gone not in out
    p = Property24Scraper(base_url=SITE)
    parse = lambda h: [p.parse_listing(t) for t in BeautifulSoup(h, "html.parser").select(".js_resultTile")]  # noqa: E731
    assert parse(out) == parse(AGENT_PAGE) and len(parse(out)) == 1, "a promoted tile is never removed"


# --- the store ----------------------------------------------------------------------------------------------
def test_save_read_and_damage_detection(tmp_path):
    root = str(tmp_path / "raw")
    rid = "property24-rents-20261229T183126Z-6174f4"
    raw_store.save(root, rid, 1, f"{SITE}/to-rent/a", AGENT_PAGE)
    raw_store.save(root, rid, 2, f"{SITE}/to-rent/b", "<html>two</html>")
    entries = raw_store.manifest(root, rid)
    assert [e["page"] for e in entries] == [1, 2] and raw_store.runs(root) == [rid]
    assert "Jane Seller" not in raw_store.read_page(root, rid, entries[0]), "only the redacted page is stored"
    with gzip.open(os.path.join(root, rid, entries[1]["file"]), "wt") as f:
        f.write("tampered")
    assert raw_store.read_page(root, rid, entries[1]) is None, "a page that no longer matches its checksum is not used"
    with pytest.raises(ValueError):
        raw_store.save(root, "../escape", 1, "u", "x")


def test_prune_removes_only_run_folders_older_than_the_limit(tmp_path):
    root = str(tmp_path)
    for rid in ("property24-20261101T182300Z-aaaaaa", "property24-20261229T182300Z-bbbbbb"):
        raw_store.save(root, rid, 1, "u", "<html/>")
    os.makedirs(os.path.join(root, "keep-me"))
    gone = raw_store.prune(root, keep_days=30, now=datetime(2026, 12, 30, tzinfo=timezone.utc))
    assert gone == ["property24-20261101T182300Z-aaaaaa"]
    assert sorted(os.listdir(root)) == ["keep-me", "property24-20261229T182300Z-bbbbbb"]


# --- the cross-check ----------------------------------------------------------------------------------------
def _tile(shown, md, dev=False):
    cls = "js_resultTile p24_development" if dev else "js_resultTile"
    return BeautifulSoup(f'<div class="{cls}"><span class="p24_price" itemprop="price" content="{md}">{shown}</span>'
                         '</div>', "html.parser").div


def test_crosscheck_counts_disagreements_and_skips_developments():
    cc = crosscheck([_tile("R 5 500", 5500), _tile("R 6 000", 6500), _tile("From R 4 500", 45006500, dev=True),
                     _tile("POA", 0)])
    assert (cc["checked"], cc["mismatched"], cc["no_microdata"]) == (2, 1, 0)
    assert cc["examples"] == [{"shown": 6000, "microdata": 6500}]
    assert crosscheck_problems(cc) == [], "too few tiles checked to judge"
    many = crosscheck([_tile("R 6 000", 6500)] * 4 + [_tile("R 5 500", 5500)] * 6)
    assert crosscheck_problems(many) and "4 of 10" in crosscheck_problems(many)[0]


def test_a_layout_change_that_moves_shown_prices_rejects_the_run(tmp_path, areas):
    wrong = rent_tiles(range(1, 13)).replace('content="5500">R<', 'itemprop="price" content="5500">R 9 999<')
    url = f"{SITE}/to-rent/fleurhof/roodepoort/gauteng/1645"
    f, _ = fetcher(FakeSite(pages={url: [Resp(200, wrong)]}), respect_robots=False)
    code = C.main(fetcher=f, env={"RENT_PAGES": "1"}, ledger_path=str(tmp_path / "l.jsonl"), areas_path=areas,
                  rent_file=str(tmp_path / "r.csv"))
    rec = L.read(str(tmp_path / "l.jsonl"))[-1]
    assert code == 1 and rec["outcome"] == "rejected" and any(p.startswith("crosscheck:") for p in rec["gate_problems"])
    assert not (tmp_path / "r.csv").exists()


# --- tile reasons in the ledger -----------------------------------------------------------------------------
def test_rent_runs_record_why_each_tile_was_kept_or_skipped(tmp_path, areas):
    url = f"{SITE}/to-rent/fleurhof/roodepoort/gauteng/1645"
    f, _ = fetcher(FakeSite(pages={url: [Resp(200, rent_tiles([1, 2, 3], dev=True))]}), respect_robots=False)
    C.main(fetcher=f, env={"RENT_PAGES": "1"}, ledger_path=str(tmp_path / "l.jsonl"), areas_path=areas,
           rent_file=str(tmp_path / "r.csv"))
    rec = L.read(str(tmp_path / "l.jsonl"))[-1]
    assert rec["tile_reasons"] == {"tiles": 5, "kept": 3, "not_rental": 1, "not_home": 1}
    assert rec["crosscheck"]["checked"] == 0, "fixture tiles show no amount, so nothing is compared"


def test_listing_runs_record_kept_poa_and_unparsed(workdir):
    page = tiles(3)[:-7] + '<div class="js_resultTile"><span>no link</span></div></html>'
    site = FakeSite(pages={search_page(1): [Resp(200, page)], search_page(2): [Resp(200, tiles(2, start=3, price=0))]})
    run_main(site)
    rec = L.read()[-1]
    assert rec["tile_reasons"] == {"tiles": 6, "kept": 5, "poa": 2, "unparsed": 1}


# --- catch-up rotation --------------------------------------------------------------------------------------
def _rec(source, outcome, pages):
    return {"source": source, "outcome": outcome, "pages": [{"url": u, "outcome": o} for u, o in pages]}


def test_resume_after_follows_the_last_saved_run_and_retries_refused_areas():
    urls = [f"{SITE}/for-sale/a{i}/t/gauteng/{i}?sp=x" for i in range(1, 7)]
    recs = [_rec("property24", "saved", [(urls[0], "ok"), (urls[1], "ok")]),
            _rec("property24-rents", "saved", [(urls[4], "ok")]),
            _rec("property24", "saved", [(urls[2].split("?")[0], "ok"), (urls[3], "refused")]),
            _rec("property24", "rejected", [(urls[5], "ok")])]
    assert run_scrape.resume_after(recs, "property24", urls) == 3, "after area 3; refused area 4 is asked for again"
    assert run_scrape.plan_pages(6, {"SCRAPE_PAGES": "4"}, resume_after=3) == [4, 5, 6, 1]
    assert run_scrape.resume_after(recs, "property24-rents", urls) == 5
    assert run_scrape.resume_after([], "property24", urls) is None
    assert run_scrape.resume_after([_rec("property24", "saved", [("gone", "ok")])], "property24", urls) is None
    assert run_scrape.plan_pages(6, {"SCRAPE_PAGES": "2", "SCRAPE_START_PAGE": "1"}, resume_after=3) == [1, 2]


def test_a_second_run_continues_where_the_first_stopped(workdir):
    site = FakeSite(pages={search_page(1): [Resp(200, tiles(22))], search_page(2): [Resp(200, tiles(22, start=22))]})
    f, _ = fetcher(site, respect_robots=False)
    with open("areas.csv", "w") as fh:
        fh.write("area_path\n" + "\n".join(AREA_PATHS) + "\n")
    run_scrape.main(fetcher=f, env={"SCRAPE_PAGES": "1", "SCRAPE_START_PAGE": "1"}, areas_path="areas.csv")
    f, _ = fetcher(site, respect_robots=False)
    run_scrape.main(fetcher=f, env={"SCRAPE_PAGES": "1"}, areas_path="areas.csv")
    assert [r["pages"][0]["url"] for r in L.read()] == [search_page(1), search_page(2)]


# --- capture and replay end to end --------------------------------------------------------------------------
def test_nightly_capture_replays_to_the_same_numbers_and_rows(workdir):
    site = FakeSite(pages={search_page(1): [Resp(200, tiles(14))], search_page(2): [Resp(200, tiles(9, start=14))]})
    assert run_main(site, env={"SCRAPE_RAW_DIR": "raw"}) == 0
    rec = L.read()[-1]
    assert [e["page"] for e in raw_store.manifest("raw", rec["run_id"])] == [1, 2]
    lines = []
    assert replay_raw.main(["--check", "--latest", "--raw-dir", "raw", "--ledger", L.LEDGER_FILE],
                           root=str(workdir), say=lines.append) == 0
    out = "\n".join(lines)
    assert "pages_stored: 2/2" in out and "saved_rows_differ: 0" in out and "problems: none" in out

    os.remove(os.path.join("raw", rec["run_id"], "page-02.html.gz"))
    lines = []
    assert replay_raw.main(["--check", "--run", rec["run_id"], "--raw-dir", "raw", "--ledger", L.LEDGER_FILE],
                           root=str(workdir), say=lines.append) == 1
    assert "page 2 was fetched but is damaged" in "\n".join(lines) or "not stored" in "\n".join(lines)


def test_a_failed_capture_never_fails_the_run(workdir):
    open("raw", "w").close()   # a file where the folder should be: every save fails
    site = FakeSite(pages={search_page(1): [Resp(200, tiles(12))], search_page(2): [Resp(200, tiles(10, start=12))]})
    assert run_main(site, env={"SCRAPE_RAW_DIR": "raw"}) == 0 and L.read()[-1]["outcome"] == "saved"


def test_replay_of_a_rent_run_compares_with_the_saved_rents(workdir, areas):
    url = f"{SITE}/to-rent/fleurhof/roodepoort/gauteng/1645"
    f, _ = fetcher(FakeSite(pages={url: [Resp(200, rent_tiles([1, 2, 3], dev=True))]}), respect_robots=False)
    os.makedirs("data", exist_ok=True)
    rent_file = os.path.join("data", "rent_listings.csv")
    assert C.main(fetcher=f, env={"RENT_PAGES": "1", "SCRAPE_RAW_DIR": "raw"}, ledger_path=L.LEDGER_FILE,
                  areas_path=areas, rent_file=rent_file) == 0
    rec = L.read()[-1]
    res = replay_raw.replay("raw", rec, root=str(workdir))
    assert res["problems"] == [] and res["saved_rows_differ"] == 0 and res["tile_reasons"] == rec["tile_reasons"]
    saved = pd.read_csv(rent_file)
    saved.loc[0, "rent"] = 1  # what the run saved no longer matches what the page says
    saved.to_csv(rent_file, index=False)
    assert replay_raw.replay("raw", rec, root=str(workdir))["saved_rows_differ"] == 2


def test_the_scheduler_knows_which_runs_it_made(monkeypatch, tmp_path):
    ledger = tmp_path / "runs.jsonl"
    ledger.write_text("\n".join(json.dumps({"run_id": r}) for r in ("a", "b", "c")) + "\n")
    monkeypatch.setattr(SCHED, "LEDGER", str(ledger))
    assert SCHED.new_run_ids(1) == ["b", "c"] and SCHED.new_run_ids(3) == []
