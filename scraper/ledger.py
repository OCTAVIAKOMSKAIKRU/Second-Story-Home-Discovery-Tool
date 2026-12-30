"""Run ledger: one record per scrape run that accounts for every page and every row.

Each stage must balance, like a book of accounts:
  pages:   planned  = ok + refused + error + disallowed + not_attempted
  tiles:   seen     = parsed + parse_failed
  rows:    parsed   = unique + duplicate
  history: unique   = new + updated            (only when the snapshot was saved)
A run whose ledger does not balance has lost or invented rows somewhere, and fails.

Records are appended to data/scrape_runs.jsonl, one JSON object per line: the same newline-delimited JSON
that BigQuery loads natively (schemas/scrape_runs.bq.json). This is the run history of
docs/PHASE3_DATA_STANDARDS.md section 4.1, the baseline later runs are compared against.
"""
import json
import os
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from scraper.fetch import DISALLOWED, ERROR, NOT_ATTEMPTED, OK, REFUSED

LEDGER_FILE = "data/scrape_runs.jsonl"
PARSER_VERSION = "p24-tiles-v1"   # bump when parse_listing changes what a row means
OUTCOMES = ("saved", "rejected", "error")


def _utc(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class PageRecord:
    page: int
    outcome: str
    status: int | None = None
    attempts: int = 0
    waited_s: float = 0.0
    tiles: int = 0
    note: str = ""
    url: str = ""       # the exact address asked for, so a page number never depends on a config file's order


@dataclass
class RunLedger:
    run_id: str
    source: str
    started_at: str
    search_url: str
    parser_version: str = PARSER_VERSION
    runner: str = ""                                # where the run executed: github, local, container (SCRAPE_RUNNER)
    config: dict = field(default_factory=dict)
    pages: list = field(default_factory=list)       # PageRecord, in the order they were planned
    stop_reason: str = ""
    requests: int = 0
    retries: int = 0
    waited_s: float = 0.0
    tiles_seen: int = 0
    rows_parsed: int = 0
    rows_parse_failed: int = 0
    rows_unique: int = 0
    rows_duplicate: int = 0
    rows_new: int = 0
    rows_updated: int = 0
    gate_problems: list = field(default_factory=list)
    # Why each tile did or did not become a row: {'tiles', 'kept', 'duplicate', 'unparsed', ...}. Rents add the
    # skip reasons of scripts/collect_rents.py (not_home, no_price, ...). Lost tiles are 'unparsed' + 'no_price';
    # the rest were skipped on purpose. Empty in records written before 30 Dec 2026.
    tile_reasons: dict = field(default_factory=dict)
    # Shown price against the page's schema.org price, over the run's regular tiles (scraper.scraper.crosscheck).
    crosscheck: dict = field(default_factory=dict)
    outcome: str = ""
    finished_at: str = ""

    @classmethod
    def start(cls, source, search_url, config, now=None):
        now = now or datetime.now(timezone.utc)
        # Time first so ids sort by start; a random suffix so two runs in the same second never collide.
        return cls(run_id=f"{source}-{now:%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:6]}", source=source, started_at=_utc(now),
                   search_url=search_url, config=dict(config))

    def count(self, outcome):
        return sum(1 for p in self.pages if p.outcome == outcome)

    def imbalances(self):
        """Every way this run's numbers fail to add up; empty means the ledger balances."""
        out = []
        accounted = sum(self.count(o) for o in (OK, REFUSED, ERROR, DISALLOWED, NOT_ATTEMPTED))
        if accounted != len(self.pages):
            out.append(f"pages: {len(self.pages)} planned but {accounted} with a known outcome")
        if sum(p.tiles for p in self.pages) != self.tiles_seen:
            out.append(f"tiles: pages report {sum(p.tiles for p in self.pages)}, run counted {self.tiles_seen}")
        if self.tiles_seen != self.rows_parsed + self.rows_parse_failed:
            out.append(f"tiles: {self.tiles_seen} seen != {self.rows_parsed} parsed + {self.rows_parse_failed} failed")
        if self.rows_parsed != self.rows_unique + self.rows_duplicate:
            out.append(f"rows: {self.rows_parsed} parsed != {self.rows_unique} unique + {self.rows_duplicate} duplicate")
        if self.outcome == "saved" and self.rows_unique != self.rows_new + self.rows_updated:
            out.append(f"history: {self.rows_unique} unique != {self.rows_new} new + {self.rows_updated} updated")
        if self.outcome and self.outcome not in OUTCOMES:
            out.append(f"outcome {self.outcome!r} not one of {OUTCOMES}")
        return out

    def finish(self, outcome, fetcher=None, now=None):
        self.outcome = outcome
        self.finished_at = _utc(now or datetime.now(timezone.utc))
        if fetcher is not None:
            self.requests, self.retries, self.waited_s = fetcher.requests, fetcher.retries, round(fetcher.waited_s, 1)
        return self

    def record(self):
        d = asdict(self)
        d["pages_ok"] = self.count(OK)
        d["pages_refused"] = self.count(REFUSED) + self.count(ERROR)
        d["balanced"] = not self.imbalances()
        return d


def append(ledger, path=LEDGER_FILE):
    """Append one record atomically: an interrupted write never leaves a half line in the history."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    existing = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(existing + json.dumps(ledger.record(), ensure_ascii=False, sort_keys=True) + "\n")
    os.replace(tmp, path)


def read(path=LEDGER_FILE):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]
