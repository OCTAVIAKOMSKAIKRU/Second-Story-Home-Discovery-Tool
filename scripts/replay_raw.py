"""Replay saved pages through today's parser and checks, without fetching anything (scraper/raw_store.py).

Use it to:
- check tonight's capture: every page the ledger says was fetched is stored intact, and re-parsing it gives the
  same tiles, rows and tile reasons the run recorded, and the same rows the run saved (the nightly runs this with
  --check on the runs it just made);
- backfill after a parser fix: replay past runs to see what the fixed parser would have read from the same pages
  (compare with the ledger; a parser_version bump says the numbers are expected to differ);
- answer questions like "why did half the rent tiles fail" from the pages themselves.

It only reads: no data file, ledger or warehouse table is changed.

Usage:
  python scripts/replay_raw.py --latest                 # the latest stored run of each source
  python scripts/replay_raw.py --run property24-rents-20261229T183126Z-6174f4
  python scripts/replay_raw.py --since-days 7
  python scripts/replay_raw.py --run <id> --check       # exit 1 when anything does not match
  SCRAPE_RAW_DIR   where pages are stored (default raw/)
"""
import argparse
import os
import sys
from datetime import datetime, timedelta, timezone

import pandas as pd
from bs4 import BeautifulSoup

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import run_scrape as S  # noqa: E402
from logic import rents as RENTS  # noqa: E402
from logic.availability import listing_key  # noqa: E402
from scraper import ledger as L  # noqa: E402
from scraper import raw_store  # noqa: E402
from scraper.scraper import Property24Scraper, add_crosscheck, crosscheck, crosscheck_problems  # noqa: E402
from scripts import collect_rents as C  # noqa: E402

DEFAULT_RAW_DIR = os.path.join(ROOT, "raw")


def parse_pages(texts):
    """(rows DataFrame, tiles seen, crosscheck) for page texts, exactly as Property24Scraper.scrape parses them."""
    p = Property24Scraper(base_url=S.SITE)
    rows, tiles_seen, checks = [], 0, {"checked": 0, "mismatched": 0, "no_microdata": 0, "examples": []}
    for text in texts:
        tiles = BeautifulSoup(text, "html.parser").select(".js_resultTile")
        tiles_seen += len(tiles)
        add_crosscheck(checks, crosscheck(tiles))
        rows += [r for r in (p.parse_listing(t) for t in tiles) if r]
    return pd.DataFrame(rows), tiles_seen, checks


def reasons_for(source, df, tiles_seen):
    """The tile_reasons the run would record for these rows (run_scrape.main / collect_rents.main)."""
    if source == "property24-rents":
        return C.breakdown(C.reasons(df), tiles_seen)
    unique = int(df["URL"].map(listing_key).nunique()) if len(df) else 0
    out = {"tiles": tiles_seen, "kept": unique, "duplicate": len(df) - unique,
           "poa": int((df["Price"] == 0).sum()) if len(df) else 0, "unparsed": tiles_seen - len(df)}
    return {k: v for k, v in out.items() if v or k in ("tiles", "kept")}


def _this_run(stamps, record):
    """Rows stamped by this run: between its start and its finish (seen_at is set after the pages are read)."""
    return (stamps >= record["started_at"]) & (stamps <= (record.get("finished_at") or record["started_at"]))


def saved_rows_differ(source, df, record, root=ROOT):
    """How many replayed rows differ from the rows this run saved, or None when the files on disk no longer hold
    them (a later run replaced the snapshot or re-saw every advert)."""
    if record.get("outcome") != "saved" or df.empty:
        return None
    if source == "property24-rents":
        path = os.path.join(root, RENTS.RENT_FILE)
        if not os.path.exists(path):
            return None
        saved = pd.read_csv(path)
        saved = saved[_this_run(saved["last_seen"].astype(str), record)]
        if saved.empty:
            return None
        mine = C.to_rows(df, "")
        cols = ["listing_id", "rent", "title"]
        a = set(map(tuple, saved[cols].astype(str).values))
        b = set(map(tuple, mine[mine["listing_id"].isin(saved["listing_id"])][cols].astype(str).values))
        return len(a ^ b)
    path = os.path.join(root, S.DATA_FILE)
    if not os.path.exists(path):
        return None
    snap = pd.read_csv(path)
    if "Scraped_At" not in snap or not _this_run(snap["Scraped_At"].astype(str), record).all():
        return None   # the snapshot on disk is another run's
    mine = df.assign(k=df["URL"].map(listing_key)).drop_duplicates("k")
    key = lambda d: set(zip(d["URL"].map(listing_key), d["Price"].astype(int), d["Title"]))  # noqa: E731
    return len(key(mine) ^ key(snap))


def replay(raw_dir, record, root=ROOT):
    """Everything one stored run shows, and what does not match its ledger record."""
    rid, source = record["run_id"], record["source"]
    entries = {e["page"]: e for e in raw_store.manifest(raw_dir, rid)}
    fetched = [p["page"] for p in record.get("pages", []) if p.get("outcome") == "ok"]
    texts, problems = [], []
    for page in fetched:
        text = raw_store.read_page(raw_dir, rid, entries[page]) if page in entries else None
        if text is None:
            problems.append(f"raw: page {page} was fetched but is {'not stored' if page not in entries else 'damaged'}")
        else:
            texts.append(text)
    df, tiles, checks = parse_pages(texts)
    got = reasons_for(source, df, tiles)
    out = {"run": rid, "source": source, "outcome": record.get("outcome"), "pages_stored": f"{len(texts)}/{len(fetched)}",
           "tiles": tiles, "rows": len(df), "tile_reasons": got,
           "crosscheck": {k: checks[k] for k in ("checked", "mismatched", "no_microdata")}}
    same_parser = record.get("parser_version") == L.PARSER_VERSION
    if not problems and same_parser:
        # rents count parsed as kept + duplicate (scripts/collect_rents.py); listings count every row parsed
        parsed = got.get(C.KEPT, 0) + got.get("duplicate", 0) if source == "property24-rents" else len(df)
        if (tiles, parsed) != (record.get("tiles_seen"), record.get("rows_parsed")):
            problems.append(f"replay: {tiles} tiles, {parsed} parsed; the run recorded {record.get('tiles_seen')} "
                            f"tiles, {record.get('rows_parsed')} parsed")
        if record.get("tile_reasons") and record["tile_reasons"] != got:
            problems.append(f"replay: tile reasons {got} differ from the run's {record['tile_reasons']}")
        differ = saved_rows_differ(source, df, record, root)
        out["saved_rows_differ"] = "not comparable (replaced since)" if differ is None else differ
        if differ:
            problems.append(f"replay: {differ} rows differ from the rows this run saved")
    elif not same_parser:
        out["note"] = f"recorded with parser {record.get('parser_version')}, replayed with {L.PARSER_VERSION}"
    problems += crosscheck_problems(checks)
    out["problems"] = problems
    return out


def pick(records, stored, runs=None, latest=False, since_days=None, now=None):
    by_id = {r["run_id"]: r for r in records}
    if runs:
        return [by_id[r] for r in runs if r in by_id]
    have = [by_id[r] for r in stored if r in by_id]
    if since_days is not None:
        cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=since_days)
        return [r for r in have if raw_store.run_time(r["run_id"]) and raw_store.run_time(r["run_id"]) >= cutoff]
    if latest:
        last = {}
        for r in have:
            last[r["source"]] = r
        return list(last.values())
    return have


def main(argv=None, root=ROOT, say=print):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--run", action="append", help="run id to replay (repeatable)")
    ap.add_argument("--latest", action="store_true", help="the latest stored run of each source")
    ap.add_argument("--since-days", type=float, help="every stored run of the last N days")
    ap.add_argument("--check", action="store_true", help="exit 1 when a page is missing or a replay does not match")
    ap.add_argument("--raw-dir", default=os.environ.get("SCRAPE_RAW_DIR") or os.path.join(root, "raw"))
    ap.add_argument("--ledger", default=os.path.join(root, L.LEDGER_FILE))
    args = ap.parse_args(argv)
    records = L.read(args.ledger)
    chosen = pick(records, raw_store.runs(args.raw_dir), args.run, args.latest, args.since_days)
    missing = [r for r in (args.run or []) if r not in {c["run_id"] for c in chosen}]
    bad = 0
    for rid in missing:
        say(f"run: {rid}\n  problems: not in the ledger {args.ledger}")
        bad += 1
    if not chosen and not missing:
        say(f"replay: no stored runs in {args.raw_dir}")
    for rec in chosen:
        res = replay(args.raw_dir, rec, root)
        say(f"run: {res.pop('run')}")
        for k, v in res.items():
            if k != "problems":
                say(f"  {k}: {v}")
        say(f"  problems: {'; '.join(res['problems']) or 'none'}")
        bad += bool(res["problems"])
    return int(bool(bad) and args.check)


if __name__ == "__main__":
    sys.exit(main())
