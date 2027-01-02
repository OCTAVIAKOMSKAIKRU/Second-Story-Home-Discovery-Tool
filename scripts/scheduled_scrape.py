"""Nightly scrape for a machine we control (a laptop, a container, later Cloud Run): the same steps as
.github/workflows/scrape.yml, which can no longer run the scrape on GitHub's servers.

Why: since 14 Dec 2026 Property24 answers requests from GitHub's servers with HTTP 503, while the same honest
request from other networks gets 200 (checked 16 Dec 2026). Nothing about the request changes here: same honest
User-Agent, robots.txt obeyed, 30-60 s between pages, stop after two refusals (scraper/fetch.py).

Steps, each must pass before the next:
  0. scripts/nightly_doctor.py   repair a failed push or a stopped run's leftovers; stop, saying why, on the rest
  1. git pull --ff-only          start from the latest main, never overwrite someone else's commit. When the pull
                                 changed this script, the run restarts once with the new version (--after-pull),
                                 in the same log, so a wrapper change takes effect the same night, not the next
  2. run_scrape.py               saves listings only when every gate passes; always appends a ledger record
  2b. scripts/collect_rents.py   advertised rents for the same areas (skip with --no-rents); a rejected rent run
                                 never blocks the listings, but makes the exit code 1 so it is noticed
  3. app.py                      the dashboard still loads the data
  4. scripts/check_data.py       data checks before anything is committed
  4b. scripts/replay_raw.py      validator: every page this run fetched was saved (redacted, raw/, git-ignored) and
                                 replaying it gives the tiles, reasons and rows the run recorded and saved; a
                                 mismatch makes the exit code 1 but never blocks the commit. Saved pages older
                                 than RAW_KEEP_DAYS (default 30) are then pruned.
  5. git commit + push           listings and rents (when saved) and the ledger (always)
  6. scripts/load_warehouse.py   BigQuery homes_raw, only when HOMES_GCP_PROJECT is set; a failed load makes the
                                 exit code 1 but never undoes the commit

Usage:
  python scripts/scheduled_scrape.py                 # pull, scrape, check, commit and push
  python scripts/scheduled_scrape.py --no-push       # commit locally only
  python scripts/scheduled_scrape.py --no-git        # scrape and check only, touch no git state
Exit code: 0 when the scrape (and the rent run and the load, unless skipped) succeeded, 1 when it was rejected, crashed or a step failed (so a scheduler can flag it).
Run it with the project's Python (the conda env with requirements.txt installed); a preflight step checks this.
Each run's output also goes to logs/scrape-<UTC time>.log (git-ignored).
"""
import argparse
import os
import json
import subprocess
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_PATHS = ["data/property24_listings.csv", "data/listing_history.csv", "data/rent_listings.csv", "data/scrape_runs.jsonl"]
LEDGER = os.path.join(ROOT, "data", "scrape_runs.jsonl")
REQUIRED_MODULES = "bs4, pandas, requests, streamlit"
# Streamlit prints this line dozens of times when app.py runs outside `streamlit run`; it says itself it is harmless.
BARE_MODE_NOISE = ("missing ScriptRunContext", "No runtime found, using MemoryCacheStorageManager")


def _log_line(log, text):
    print(text, flush=True)
    log.write(text + "\n")
    log.flush()


def step(log, name, cmd, env=None, hide=()):
    """Run one command from the repo root, streaming its output to the console and the log. Lines containing any
    of `hide` are counted, not shown. Returns the exit code."""
    _log_line(log, f"--- {name}: {' '.join(cmd)}")
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    hidden = 0
    for line in proc.stdout:
        if any(h in line for h in hide):
            hidden += 1
        else:
            _log_line(log, line.rstrip("\n"))
    code = proc.wait()
    _log_line(log, f"--- {name}: exit {code}" + (f" ({hidden} known-harmless lines hidden)" if hidden else ""))
    return code


def new_run_ids(since):
    """run_ids of the ledger records after the first `since` ones: the runs this nightly made."""
    if not os.path.exists(LEDGER):
        return []
    with open(LEDGER, encoding="utf-8") as f:
        lines = [line for line in f if line.strip()]
    ids = []
    for line in lines[since:]:
        try:
            ids.append(json.loads(line)["run_id"])
        except (ValueError, KeyError):
            pass
    return ids


def prune_raw(log, raw_dir, keep_days):
    # Imported here, not at the top: raw_store needs bs4, and the preflight step is what reports a missing package.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        from scraper import raw_store
        gone = raw_store.prune(raw_dir, keep_days=keep_days)
    except (ImportError, OSError) as e:
        _log_line(log, f"raw prune failed: {e}")
        return
    _log_line(log, f"raw: {len(raw_store.runs(raw_dir))} runs kept in {os.path.relpath(raw_dir, ROOT)}, "
                   f"{len(gone)} older than {keep_days} days removed")


def _own_code():
    """This script's bytes: Python runs the copy it loaded at start, so a pull that changes the file only takes
    effect in a new process."""
    with open(os.path.abspath(__file__), "rb") as f:
        return f.read()


def restart_after_pull(argv, log_path):
    """Run the updated wrapper in a new process, skipping the doctor and the pull it already passed, writing to the
    same log. Its exit code is this run's exit code."""
    cmd = [sys.executable, os.path.abspath(__file__), *argv, "--after-pull", "--log", log_path]
    return subprocess.call(cmd, cwd=ROOT)


def ledger_lines():
    if not os.path.exists(LEDGER):
        return 0
    with open(LEDGER, encoding="utf-8") as f:
        return sum(1 for line in f if line.strip())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--no-push", action="store_true", help="commit locally but do not push")
    ap.add_argument("--no-git", action="store_true", help="do not pull, commit or push")
    ap.add_argument("--no-rents", action="store_true", help="skip the rent collection step")
    ap.add_argument("--no-warehouse", action="store_true", help="skip the BigQuery load (it also skips itself when "
                                                                  "HOMES_GCP_PROJECT is not set)")
    ap.add_argument("--runner", default=os.environ.get("SCRAPE_RUNNER", "local"),
                    help="label recorded in the ledger (default: local)")
    ap.add_argument("--after-pull", action="store_true", help=argparse.SUPPRESS)   # set by restart_after_pull
    ap.add_argument("--log", help=argparse.SUPPRESS)                             # the restarted run's log
    argv = list(sys.argv[1:] if argv is None else argv)
    args = ap.parse_args(argv)

    started = datetime.now(timezone.utc)
    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    log_path = args.log or os.path.join(ROOT, "logs", f"scrape-{started:%Y%m%dT%H%M%SZ}.log")
    py = sys.executable
    raw_dir = os.environ.get("SCRAPE_RAW_DIR") or os.path.join(ROOT, "raw")
    env = {**os.environ, "SCRAPE_RUNNER": args.runner, "SCRAPE_RAW_DIR": raw_dir}

    with open(log_path, "a" if args.after_pull else "w", encoding="utf-8") as log:
        if args.after_pull:
            _log_line(log, f"restarted with the updated {os.path.basename(__file__)} after the pull, "
                           f"{started:%Y-%m-%dT%H:%M:%SZ}")
        else:
            _log_line(log, f"scheduled scrape on runner '{args.runner}', {started:%Y-%m-%dT%H:%M:%SZ}")
        # The doctor repairs the known safe cases (a failed push, a stopped run's unchecked data, nightly commits
        # behind a merged PR) and stops on the rest, saying why, before the pull would fail without a reason.
        code_at_start = _own_code()
        if not args.no_git and not args.after_pull and step(log, "doctor", [py, "scripts/nightly_doctor.py", "--repair",
                                                     "--own-log", os.path.basename(log_path)]) != 0:
            _log_line(log, "stopped: the doctor found a problem it cannot repair safely (see above); nothing scraped")
            return 1
        if not args.no_git and not args.after_pull:
            if step(log, "pull", ["git", "pull", "--ff-only", "origin", "main"]) != 0:
                _log_line(log, "stopped: could not fast-forward to origin/main; nothing scraped")
                return 1
            if _own_code() != code_at_start:
                # Once only: the restarted run has --after-pull, so it neither pulls nor restarts again.
                _log_line(log, f"the pull changed {os.path.basename(__file__)}: restarting with the new version")
                log.flush()
                return restart_after_pull(argv, log_path)

        if step(log, "preflight", [py, "-c", f"import {REQUIRED_MODULES}"]) != 0:
            _log_line(log, f"stopped: {py} lacks the project's packages ({REQUIRED_MODULES}). Run this script with "
                           "the project's Python, e.g. `conda run -n homes python scripts/scheduled_scrape.py`, or "
                           "install them with `pip install -r requirements.txt`. Nothing scraped.")
            return 1

        first = before = ledger_lines()
        scrape = step(log, "scrape", [py, "-u", "run_scrape.py"], env)
        if scrape != 0 and ledger_lines() == before:
            # run_scrape.py always appends a ledger record when it runs; no record means it crashed first.
            _log_line(log, "stopped: the scrape crashed before writing a ledger record (see the traceback above); "
                           "nothing committed")
            return 1
        outcome = "saved" if scrape == 0 else "rejected"
        rents = "skipped"
        if not args.no_rents:
            before = ledger_lines()
            code = step(log, "rents", [py, "-u", "scripts/collect_rents.py"], env)
            rents = "saved" if code == 0 else "rejected" if ledger_lines() > before else "crashed"
        for name, cmd in (("dashboard smoke test", [py, "app.py"]), ("data check", [py, "scripts/check_data.py"])):
            if step(log, name, cmd, hide=BARE_MODE_NOISE) != 0:
                _log_line(log, f"stopped: {name} failed; nothing committed")
                return 1
        replay = "skipped"
        runs = new_run_ids(first)
        if runs:
            cmd = [py, "scripts/replay_raw.py", "--check", "--raw-dir", raw_dir] + [a for r in runs for a in ("--run", r)]
            replay = "ok" if step(log, "replay check", cmd) == 0 else "problems (see above)"
        prune_raw(log, raw_dir, int(os.environ.get("RAW_KEEP_DAYS") or 30))

        if not args.no_git:
            existing = [p for p in DATA_PATHS if os.path.exists(os.path.join(ROOT, p))]
            if step(log, "stage", ["git", "add", "--", *existing]) != 0:
                return 1
            if subprocess.run(["git", "diff", "--staged", "--quiet"], cwd=ROOT).returncode != 0:
                msg = f"Update listings {datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ} (scrape {outcome}, rents {rents}, {args.runner})"
                if step(log, "commit", ["git", "commit", "-m", msg]) != 0:
                    return 1
                if not args.no_push and step(log, "push", ["git", "push", "origin", "HEAD:main"]) != 0:
                    _log_line(log, "push failed: the commit is kept locally; the next run stops at the pull until it is pushed or resolved")
                    return 1
            else:
                _log_line(log, "nothing to commit")
        warehouse = "skipped"
        if args.no_warehouse or not os.environ.get("HOMES_GCP_PROJECT"):
            _log_line(log, "warehouse load skipped" + ("" if args.no_warehouse else ": HOMES_GCP_PROJECT is not set"))
        else:
            # After the commit: the files are already safe in git, so a failed load costs nothing but a retry tomorrow.
            # 0 loaded and every check passed; 3 loaded but a check failed (see homes_marts.homes_warehouse_status)
            code = step(log, "warehouse load", [py, "scripts/load_warehouse.py"])
            warehouse = {0: "loaded", 3: "loaded, checks failed"}.get(code, "failed")
        _log_line(log, f"done: scrape {outcome}, rents {rents}, replay {replay}, warehouse {warehouse}; "
                       f"log {os.path.relpath(log_path, ROOT)}")
    return (scrape or int(rents not in ("saved", "skipped")) or int(warehouse != "loaded" and warehouse != "skipped")
            or int(replay not in ("ok", "skipped")))


if __name__ == "__main__":
    sys.exit(main())
