"""Raw capture: every page a run fetches, saved before it is parsed, so a parser fix or a new check can be replayed
over past nights without asking the site again (scripts/replay_raw.py). It is the only backfill this source allows:
a listing page shows what is advertised today, and a missed night cannot be fetched later.

What is kept, and where:
- raw/<run_id>/page-NN.html.gz, one per page fetched with HTTP 200, and raw/<run_id>/manifest.jsonl (page, url,
  fetched_at, bytes, sha256 of the stored text). The folder is git-ignored and stays on the machine that ran the
  scrape; it is never committed, uploaded or loaded into the warehouse.
- Pages are redacted first. Agent and agency names are personal information under POPIA and we do not collect them
  (docs/DATA_SOURCING.md), so every element whose class names an agent, agency, branding, logo, contact or promo
  block, every schema.org RealEstateAgent block, and every <script> is removed. The listing tiles the parser reads
  are untouched (tests/test_raw_store.py replays a page before and after redaction and gets the same rows).
- Kept for KEEP_DAYS (default 30, RAW_KEEP_DAYS), then pruned by scripts/scheduled_scrape.py.

Capture never fails a run: a disk error is logged and the scrape carries on without the copy.
"""
import gzip
import hashlib
import json
import logging
import os
import re
import shutil
from datetime import datetime, timedelta, timezone

from bs4 import BeautifulSoup

log = logging.getLogger("scrape")
KEEP_DAYS = 30
MANIFEST = "manifest.jsonl"
# Class names that mark who is selling, not what is for sale. Checked against the live sale and rental area pages
# on 30 Dec 2026: p24_branding, p24_brandingAgent(Name), p24_agencyBranding(Logo), js_p24_PremiumListingAgency,
# p24_contactText, p24_promoContact, p24_promoLogo, p24_logoContainer.
PERSONAL = re.compile(r"agent|agency|branding|contact|promo|logo", re.I)
_RUN_TIME = re.compile(r"(\d{8}T\d{6}Z)")


# What the parser reads. An element that is, or holds, one of these is never removed, even when a class name matches
# PERSONAL (a promoted listing's tile could be called p24_promoted...): losing a listing would be worse than keeping
# a name, and the nightly replay check (scripts/replay_raw.py) compares tile counts so a lost tile would show.
PARSED = ".js_resultTile, .p24_price, .p24_priceRange, .p24_title, .p24_description, [itemprop=price]"


def redact(html):
    """The page without agent, agency or contact details and without scripts; listing tiles are kept as they are."""
    soup = BeautifulSoup(html or "", "html.parser")
    doomed = soup.select("script, noscript, [itemtype*=RealEstateAgent]")
    doomed += [e for e in soup.find_all(class_=True) if any(PERSONAL.search(c) for c in e.get("class") or [])]
    for e in doomed:
        if e.decomposed or e.css.match(PARSED) or e.select_one(PARSED) is not None:
            continue
        e.decompose()
    return str(soup)


def run_dir(root, run_id):
    if not re.fullmatch(r"[\w.-]+", run_id or ""):
        raise ValueError(f"not a run id: {run_id!r}")
    return os.path.join(root, run_id)


def save(root, run_id, page, url, html, now=None):
    """Store one fetched page (redacted, gzipped) and add it to the run's manifest. Returns the file path."""
    folder = run_dir(root, run_id)
    os.makedirs(folder, exist_ok=True)
    text = redact(html)
    name = f"page-{int(page):02d}.html.gz"
    with gzip.open(os.path.join(folder, name), "wt", encoding="utf-8") as f:
        f.write(text)
    entry = {"page": int(page), "url": url, "file": name, "bytes": len(text.encode("utf-8")),
             "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
             "fetched_at": (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")}
    with open(os.path.join(folder, MANIFEST), "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
    return os.path.join(folder, name)


def manifest(root, run_id):
    path = os.path.join(run_dir(root, run_id), MANIFEST)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def read_page(root, run_id, entry):
    """The stored text of one manifest entry, or None when the file is missing or does not match its checksum."""
    path = os.path.join(run_dir(root, run_id), entry["file"])
    if not os.path.exists(path):
        return None
    with gzip.open(path, "rt", encoding="utf-8") as f:
        text = f.read()
    return text if hashlib.sha256(text.encode("utf-8")).hexdigest() == entry.get("sha256") else None


def runs(root):
    """Run ids with a stored copy, oldest first."""
    if not os.path.isdir(root):
        return []
    return sorted((d for d in os.listdir(root) if os.path.isfile(os.path.join(root, d, MANIFEST))),
                  key=lambda d: (_RUN_TIME.search(d).group(1) if _RUN_TIME.search(d) else "", d))


def run_time(run_id):
    m = _RUN_TIME.search(run_id or "")
    return datetime.strptime(m.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc) if m else None


def prune(root, keep_days=KEEP_DAYS, now=None):
    """Delete stored runs older than keep_days (by the time in the run id). Only run folders are touched: a folder
    whose name carries no run time is left alone. Returns the run ids removed."""
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=keep_days)
    gone = []
    for rid in runs(root):
        t = run_time(rid)
        if t and t < cutoff:
            shutil.rmtree(run_dir(root, rid))
            gone.append(rid)
    return gone
