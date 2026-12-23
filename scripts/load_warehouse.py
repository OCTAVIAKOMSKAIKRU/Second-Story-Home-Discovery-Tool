"""Load the nightly's three files into BigQuery `homes_raw`: validate, guard, stage, reconcile, then swap.

The files are the complete append-only history, so every load replaces the whole table (idempotent: running it twice
gives the same tables). It never writes anywhere but `homes_raw`, and never touches a table outside the three below.

  python scripts/load_warehouse.py --dry-run     # validate the files and print the plan; no BigQuery call
  python scripts/load_warehouse.py               # load (needs HOMES_GCP_PROJECT and a signed-in bq)

Sign-in: your own account (`gcloud auth login`) on the PC, or a service account's attached identity in a cloud job.
No key file, and the project id is read from the environment (HOMES_GCP_PROJECT), never written in this public repo.

Per table, each step must pass before the next:
  1. validate   header equals the schema; every value parses as its column type; ids present and unique
                (ledger: every line is JSON, run_ids unique); the file is not empty
  2. guard      the file has at least as many rows as the loaded table: the history only grows, so fewer rows means
                a truncated or reverted file (override with --allow-shrink once you know why)
  3. stage      bq load --replace into homes_raw._stage_<table>
  4. reconcile  the staged table's rows, distinct ids and sums equal the file's (computed here, in Python)
  5. swap       one MERGE that empties the table and inserts the staged rows (atomic), so the table keeps its
                partitioning, descriptions and labels; then remove the stage table this script made. A first load
                (no table yet) copies the stage table instead

After the loads (skip with --no-checks):
  6. checks     run every assertion in warehouse/definitions/assertions against the fresh data. homes_core and
                homes_marts are views, so they already reflect this load; nothing needs rebuilding
  7. events     append one row per table load and one per assertion to homes_assertions.warehouse_events: status,
                code, what the step checks, why it failed, failing ids, timestamps. homes_marts.homes_warehouse_status
                shows the latest of each

Known failures and what the loader does (code: cause -> action):
  config_missing      HOMES_GCP_PROJECT unset, or bq not installed          -> stop before any call; say how to fix
  not_signed_in       bq has no credentials                                  -> stop; say `gcloud auth login`
  dataset_missing     homes_raw does not exist                               -> stop (creating it is a one-off, §3)
  schema_drift        file header differs from schemas/*.bq.json             -> skip this table; others still load
  bad_value / bad_json / duplicate_id / empty_file                           -> skip this table; others still load
  shrink              file has fewer rows than the loaded table              -> skip this table unless --allow-shrink
  transient           BigQuery 5xx, rate limit, timeout, connection reset    -> retry 3 times with backoff
  reconcile_mismatch  staged table differs from the file                     -> no swap; the loaded table is unchanged
  check_failed        an assertion returned rows                             -> recorded with its reasons; exit 3
  check_error         an assertion could not run (missing or broken view)    -> recorded with the error; exit 3
  events_missing      homes_assertions.warehouse_events does not exist       -> loads and checks still run; nothing
                                                                                recorded (create it once, §3)
Exit code 0 when every table loaded and every check passed, 1 when a table failed to load, 3 when every table loaded
but a check failed or could not run. Output is key: value lines; no data rows, no credentials.
"""
import argparse
import csv
import glob
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATASET = "homes_raw"
ASSERT_DATASET = "homes_assertions"
EVENTS = "warehouse_events"
EVENTS_SCHEMA = "schemas/warehouse_events.bq.json"
ASSERTIONS_DIR = "warehouse/definitions/assertions"
LOCATION = "africa-south1"
TRANSIENT = re.compile(r"backendError|internalError|rateLimitExceeded|HTTP 5\d\d|\b50[0-4]\b|timed? ?out|"
                       r"Connection reset|ConnectionError|temporarily unavailable", re.I)
NOT_SIGNED_IN = re.compile(r"credential|not logged in|gcloud auth login|Reauthentication|invalid_grant", re.I)


@dataclass
class Table:
    name: str
    path: str        # relative to ROOT
    schema: str      # relative to ROOT
    fmt: str         # CSV or NEWLINE_DELIMITED_JSON
    key: str         # the id column
    sums: tuple      # numeric columns whose totals are reconciled


TABLES = [
    Table("scrape_runs", "data/scrape_runs.jsonl", "schemas/scrape_runs.bq.json", "NEWLINE_DELIMITED_JSON", "run_id",
          ("tiles_seen", "pages_ok")),
    Table("listing_history", "data/listing_history.csv", "schemas/listing_history.bq.json", "CSV", "listing_id",
          ("Price", "First_Price", "Bedrooms")),
    Table("rent_listings", "data/rent_listings.csv", "schemas/rent_listings.bq.json", "CSV", "listing_id", ("rent",)),
]


@dataclass
class Profile:
    """What the file holds, computed here; the staged table must show the same."""
    rows: int = 0
    distinct: int = 0
    sums: dict = field(default_factory=dict)
    problems: list = field(default_factory=list)   # (code, message)


class LoadError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


# ---------- 1. validate (no BigQuery) ----------

def _parses(value, typ, mode="NULLABLE"):
    """Would BigQuery accept this value for a column of this type and mode?"""
    if mode == "REPEATED":
        return value is None or isinstance(value, list)
    if value in ("", None):
        return mode != "REQUIRED"
    if isinstance(value, (list, dict)):
        return typ in ("RECORD", "JSON")
    if typ == "INTEGER":
        return not isinstance(value, bool) and bool(re.fullmatch(r"-?\d+", str(value)))
    if typ == "FLOAT":
        return not isinstance(value, bool) and bool(re.fullmatch(r"-?\d+(\.\d+)?([eE][-+]?\d+)?", str(value)))
    if typ == "BOOLEAN":
        return str(value).lower() in ("true", "false", "1", "0")
    if typ == "TIMESTAMP":
        return bool(re.fullmatch(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d:?\d\d| UTC)?", str(value)))
    return True


def _num(v):
    return float(v) if v not in ("", None) else 0.0


def profile(t: Table, root=ROOT) -> Profile:
    p = Profile(sums={c: 0.0 for c in t.sums})
    path = os.path.join(root, t.path)
    with open(os.path.join(root, t.schema), encoding="utf-8") as f:
        schema = json.load(f)
    types = {c["name"]: c["type"] for c in schema}
    modes = {c["name"]: c.get("mode", "NULLABLE") for c in schema}
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        p.problems.append(("empty_file", f"{t.path} is missing or empty"))
        return p
    ids, bad = set(), {}
    dup = 0
    with open(path, encoding="utf-8", newline="") as f:
        if t.fmt == "CSV":
            reader = csv.reader(f)
            header = next(reader, [])
            if header != [c["name"] for c in schema]:
                extra = [h for h in header if h not in types]
                gone = [n for n in types if n not in header]
                p.problems.append(("schema_drift", f"{t.path} header differs from {t.schema}"
                                   f" (new: {extra[:3]}, missing: {gone[:3]}, or a changed order)"))
                return p
            records = (dict(zip(header, r)) for r in reader if r)
        else:
            records = []
            for n, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    p.problems.append(("bad_json", f"{t.path} line {n} is not valid JSON"))
            if p.problems:
                return p
            unknown = sorted({k for r in records for k in r} - set(types))
            if unknown:
                p.problems.append(("schema_drift", f"{t.path} has fields not in {t.schema}: {unknown[:3]}"))
                return p
        for r in records:
            p.rows += 1
            for col, typ in types.items():
                if not _parses(r.get(col), typ, modes[col]):
                    bad.setdefault(col, r.get(col))
            k = r.get(t.key)
            if k in ("", None):
                p.problems.append(("duplicate_id", f"{t.path} has a row with no {t.key}"))
            elif k in ids:
                dup += 1
            ids.add(k)
            for c in t.sums:
                if _parses(r.get(c), types[c]):
                    p.sums[c] += _num(r.get(c))
    p.distinct = len(ids)
    if bad:
        col, val = next(iter(bad.items()))
        p.problems.append(("bad_value", f"{t.path}: {len(bad)} column(s) hold values BigQuery would refuse, "
                                        f"first {col}={str(val)[:30]!r} for {modes[col]} {types[col]}"))
    if dup:
        p.problems.append(("duplicate_id", f"{t.path}: {dup} repeated {t.key}(s); the file should hold one row each"))
    if not p.rows:
        p.problems.append(("empty_file", f"{t.path} has a header but no rows"))
    return p


# ---------- BigQuery through the bq CLI ----------

class Bq:
    def __init__(self, project, runner=None, sleep=None, retries=3):
        exe = shutil.which("bq")  # on Windows this finds bq.cmd
        if runner is None and not exe:
            raise LoadError("config_missing", "the bq command is not installed (Google Cloud SDK); nothing loaded")
        self.project, self.exe, self.retries = project, exe or "bq", retries
        self.sleep = sleep or (lambda s: time.sleep(s))
        self.runner = runner or (lambda cmd: subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT))

    def __call__(self, *args, ok_codes=(0,), not_found_ok=False):
        cmd = [self.exe, f"--project_id={self.project}", f"--location={LOCATION}", "--quiet", *args]
        for attempt in range(self.retries + 1):
            p = self.runner(cmd)
            err = (p.stderr or "") + (p.stdout or "")
            if p.returncode in ok_codes or (not_found_ok and re.search(r"Not found", err)):
                return p
            if NOT_SIGNED_IN.search(err):
                raise LoadError("not_signed_in", "bq is not signed in; run `gcloud auth login` (your own account) "
                                                 "and try again")
            if attempt < self.retries and TRANSIENT.search(err):
                self.sleep(5 * 2 ** attempt)
                continue
            raise LoadError("bq_failed", f"bq {args[0]} failed: {err.strip()[-300:]}")

    def query(self, sql, max_rows=10):
        p = self("query", "--nouse_legacy_sql", "--format=json", f"--max_rows={max_rows}", sql)
        return json.loads(p.stdout or "[]")

    def dml(self, sql):
        return self("query", "--nouse_legacy_sql", sql)

    def exists(self, ref):
        # Only "Not found" means absent. A sign-in or network error must not read as absent: that would skip the
        # shrink guard (a table that "does not exist" is a first load).
        return self("show", "--format=json", ref, not_found_ok=True).returncode == 0


def _fq(t):
    return f"`{t}`"


def stage_stats_sql(project, t: Table, table):
    sums = ", ".join(f"SUM(SAFE_CAST({c} AS FLOAT64)) AS s_{c}" for c in t.sums)
    return (f"SELECT COUNT(*) AS rows_, COUNT(DISTINCT {t.key}) AS distinct_, {sums} "
            f"FROM {_fq(f'{project}.{DATASET}.{table}')}")


def swap_sql(project, t: Table, root=ROOT):
    """One atomic statement that replaces every row of the table with the staged rows. Columns are named from the
    schema file, so a table whose columns are in another order still gets each value in the right column."""
    with open(os.path.join(root, t.schema), encoding="utf-8") as f:
        cols = ", ".join(f"`{c['name']}`" for c in json.load(f))
    return (f"MERGE {_fq(f'{project}.{DATASET}.{t.name}')} t "
            f"USING {_fq(f'{project}.{DATASET}._stage_{t.name}')} s ON FALSE "
            f"WHEN NOT MATCHED BY SOURCE THEN DELETE "
            f"WHEN NOT MATCHED THEN INSERT ({cols}) VALUES ({cols})")


def reconcile(t: Table, expected: Profile, got: dict, tol=0.01):
    """Problems as text; empty when the staged table equals the file."""
    out = []
    if int(got["rows_"]) != expected.rows:
        out.append(f"rows file {expected.rows} vs staged {got['rows_']}")
    if int(got["distinct_"]) != expected.distinct:
        out.append(f"distinct {t.key} file {expected.distinct} vs staged {got['distinct_']}")
    for c in t.sums:
        staged = float(got.get(f"s_{c}") or 0)
        if abs(staged - expected.sums[c]) > tol:
            out.append(f"sum {c} file {expected.sums[c]:.2f} vs staged {staged:.2f}")
    return out


def load_table(bq: Bq, t: Table, prof: Profile, allow_shrink=False, root=ROOT, say=print):
    project = bq.project
    final, stage = f"{DATASET}.{t.name}", f"{DATASET}._stage_{t.name}"
    first = not bq.exists(f"{project}:{final}")
    if not first:
        loaded = int(bq.query(f"SELECT COUNT(*) AS n FROM {_fq(f'{project}.{final}')}")[0]["n"])
        if prof.rows < loaded and not allow_shrink:
            raise LoadError("shrink", f"{t.path} has {prof.rows} rows but {final} holds {loaded}; the history only "
                                      "grows, so the file looks truncated or reverted (rerun with --allow-shrink "
                                      "once you know why)")
        say(f"{t.name}.guard: file {prof.rows} >= loaded {loaded}" if prof.rows >= loaded else
            f"{t.name}.guard: SHRINK allowed, file {prof.rows} < loaded {loaded}")
    else:
        say(f"{t.name}.guard: first load")
    fmt = ["--source_format=CSV", "--skip_leading_rows=1"] if t.fmt == "CSV" else [f"--source_format={t.fmt}"]
    bq("load", "--replace", *fmt, stage, os.path.join(root, t.path), os.path.join(root, t.schema))
    try:
        got = bq.query(stage_stats_sql(project, t, f"_stage_{t.name}"))[0]
        diff = reconcile(t, prof, got)
        if diff:
            raise LoadError("reconcile_mismatch", f"{t.name}: staged table differs from the file ({'; '.join(diff)}); "
                                                  f"{final} left unchanged")
        say(f"{t.name}.reconcile: rows {prof.rows}, distinct {prof.distinct}, sums equal")
        if first:
            bq("cp", "-f", stage, final)
            bq("update", "--set_label=brand:homes", "--set_label=layer:raw", final)
        else:
            # Not `bq cp -f`: a copy from the unpartitioned stage would drop scrape_runs' partitioning (or fail).
            bq.dml(swap_sql(project, t, root))
        say(f"{t.name}.swap: {final} replaced")
    finally:
        try:
            bq("rm", "-f", "-t", stage, not_found_ok=True)
        except LoadError as e:  # a leftover stage table is harmless: the next run replaces it
            say(f"{t.name}.cleanup: could not remove {stage} ({e})")


# ---------- 6. checks and 7. events ----------

def _now():
    return datetime.now(timezone.utc)


def _ts(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def assertions(root=ROOT):
    """(name, description) for every assertion in the Dataform project: the repository is the list of checks."""
    out = []
    for path in sorted(glob.glob(os.path.join(root, ASSERTIONS_DIR, "*.sqlx"))):
        with open(path, encoding="utf-8") as f:
            m = re.search(r'description:\s*"((?:[^"\\]|\\.)*)"', f.read())
        out.append((os.path.splitext(os.path.basename(path))[0], m.group(1) if m else ""))
    return out


def check_sql(project, name):
    """Every assertion returns `id` and `problem` (the reason); a passing one returns no rows."""
    return (f"SELECT '{name}' AS assertion, problem, COUNT(*) AS n, "
            f"ARRAY_AGG(CAST(id AS STRING) IGNORE NULLS ORDER BY CAST(id AS STRING) LIMIT 5) AS ids "
            f"FROM {_fq(f'{project}.{ASSERT_DATASET}.{name}')} GROUP BY problem")


def run_checks(bq: Bq, load_id, runner, root=ROOT, say=print):
    """One query for all assertions; if it fails, one per assertion, so a broken view is named, not hidden."""
    checks = assertions(root)
    started = _now()
    by_name, errors = {n: [] for n, _ in checks}, {}
    try:
        rows = bq.query(" UNION ALL ".join(check_sql(bq.project, n) for n, _ in checks), max_rows=1000)
        for r in rows:
            by_name[r["assertion"]].append(r)
    except LoadError:
        for n, _ in checks:
            try:
                by_name[n] = bq.query(check_sql(bq.project, n), max_rows=1000)
            except LoadError as e:
                errors[n] = str(e)
    events = []
    for name, desc in checks:
        rows = by_name[name]
        failing = sum(int(r["n"]) for r in rows)
        if name in errors:
            status, code, reason = "error", "check_error", errors[name][:1000]
        elif failing:
            status, code = "fail", "check_failed"
            reason = "; ".join(f"{r['problem']} (x{r['n']})" for r in sorted(rows, key=lambda r: -int(r["n"])))[:1000]
        else:
            status, code, reason = "pass", "", ""
        say(f"{name}.check: {status}" + (f": {reason}" if reason else ""))
        events.append(dict(event_at=_ts(_now()), load_id=load_id, kind="assertion", object=name, status=status,
                           code=code, description=desc, reason=reason, failing_rows=failing,
                           started_at=_ts(started), runner=runner,
                           details={"problems": [{"problem": r["problem"], "n": int(r["n"]), "ids": r.get("ids") or []}
                                                 for r in rows]}))
    return events


def write_events(bq: Bq, events, root=ROOT, say=print):
    """Append the events with a load job (no SQL built from values). Never fails the load: it only reports."""
    if not events:
        return True
    target = f"{ASSERT_DATASET}.{EVENTS}"
    try:
        if not bq.exists(f"{bq.project}:{target}"):
            say(f"events.events_missing: {target} does not exist; nothing recorded (create it once, docs/WAREHOUSE.md §3)")
            return False
        fd, path = tempfile.mkstemp(suffix=".jsonl")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                for e in events:
                    f.write(json.dumps(e) + "\n")
            bq("load", "--noreplace", "--source_format=NEWLINE_DELIMITED_JSON", target, path,
               os.path.join(root, EVENTS_SCHEMA))
        finally:
            os.remove(path)
    except LoadError as e:
        say(f"events.write_failed: {e}")
        return False
    say(f"events: {len(events)} recorded in {target}")
    return True


def load_event(load_id, runner, t: Table, started, status, code="", reason="", prof: Profile = None):
    return dict(event_at=_ts(_now()), load_id=load_id, kind="load", object=t.name, status=status, code=code,
                description=f"{t.path} validated (schema, types, unique {t.key}), not shrunk, staged and reconciled "
                            f"(rows, distinct ids, sums of {', '.join(t.sums)}) before an atomic swap into "
                            f"{DATASET}.{t.name}",
                reason=reason[:1000], rows_loaded=prof.rows if prof and status == "ok" else None,
                started_at=_ts(started), runner=runner,
                details={"rows": prof.rows, "distinct": prof.distinct, "sums": prof.sums} if prof else None)


def main(argv=None, runner=None, root=ROOT, say=print):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="validate the files and print the plan only")
    ap.add_argument("--allow-shrink", action="store_true", help="load even when a file has fewer rows than its table")
    ap.add_argument("--only", choices=[t.name for t in TABLES], action="append", help="load only this table")
    ap.add_argument("--no-checks", action="store_true", help="skip the assertions and the events after the loads")
    args = ap.parse_args(argv)
    started = _now()
    load_id = f"load-{started:%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}"
    where = os.environ.get("SCRAPE_RUNNER", "local")
    tables = [t for t in TABLES if not args.only or t.name in args.only]

    profiles, failed = {}, []
    for t in tables:
        p = profiles[t.name] = profile(t, root)
        for code, msg in p.problems:
            say(f"{t.name}.{code}: {msg}")
        if p.problems:
            failed.append(t.name)
        else:
            say(f"{t.name}.validate: rows {p.rows}, distinct {t.key} {p.distinct}, "
                + ", ".join(f"sum {c} {v:.2f}" for c, v in p.sums.items()))
    if args.dry_run:
        say(f"plan: {'load ' + ', '.join(t.name for t in tables if t.name not in failed) or 'nothing to load'}"
            f"{'; skip ' + ', '.join(failed) if failed else ''} (dry run, no BigQuery call)")
        return 1 if failed else 0

    project = os.environ.get("HOMES_GCP_PROJECT", "").strip()
    try:
        if not project:
            raise LoadError("config_missing", "HOMES_GCP_PROJECT is not set; set it to your GCP project id "
                                              "(an environment variable, never committed)")
        bq = Bq(project, runner=runner)
        if not bq.exists(f"{project}:{DATASET}"):
            raise LoadError("dataset_missing", f"dataset {DATASET} does not exist; create it once (docs/WAREHOUSE.md §3)")
    except LoadError as e:
        say(f"load.{e.code}: {e}")
        return 1
    events = []
    for t in tables:
        prof, t0 = profiles[t.name], _now()
        if t.name in failed:
            code, msg = prof.problems[0]
            events.append(load_event(load_id, where, t, t0, "skipped", code,
                                     "; ".join(m for _, m in prof.problems), prof))
            continue
        try:
            load_table(bq, t, prof, args.allow_shrink, root, say)
            events.append(load_event(load_id, where, t, t0, "ok", prof=prof))
        except LoadError as e:
            say(f"{t.name}.{e.code}: {e}")
            failed.append(t.name)
            events.append(load_event(load_id, where, t, t0, "failed", e.code, str(e), prof))
            if e.code == "not_signed_in":
                break
    say(f"load: {'failed ' + ', '.join(failed) if failed else 'all tables loaded'}")
    bad_checks = []
    if not args.no_checks:
        if any(e["code"] == "not_signed_in" for e in events):
            say("checks: skipped (not signed in)")
        else:
            try:
                checks = run_checks(bq, load_id, where, root, say)
            except LoadError as e:
                say(f"checks.{e.code}: {e}")
                checks = []
            events += checks
            bad_checks = [c["object"] for c in checks if c["status"] != "pass"]
            say(f"checks: {'failed ' + ', '.join(bad_checks) if bad_checks else f'all {len(checks)} passed'}")
            write_events(bq, events, root, say)
    return 1 if failed else 3 if bad_checks else 0


if __name__ == "__main__":
    sys.exit(main())
