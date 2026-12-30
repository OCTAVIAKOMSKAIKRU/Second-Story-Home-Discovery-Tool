"""Nightly doctor: find out why the nightly scrape did not land, and repair the cases that have a safe, mechanical fix.

Runs before each scheduled scrape (scripts/scheduled_scrape.py calls it with --repair) and by hand:

  python scripts/nightly_doctor.py              # diagnose only, change nothing
  python scripts/nightly_doctor.py --repair     # also apply the safe fixes below
  python scripts/nightly_doctor.py --no-fetch   # do not contact GitHub (offline diagnosis)

What it knows (code: what it means -> what --repair does):
  not_on_main      the repo is on another branch; the nightly commits only from main   -> nothing (it may be your work)
  dirty_code       uncommitted changes outside the data files                         -> nothing (it is your work)
  dirty_data       data files changed but not committed: the last run stopped after
                   scraping, before the commit (smoke test or data check failed)      -> stash them (kept, recoverable)
  push_pending     nightly commits are on this PC but not on GitHub (a push failed)   -> push them
  diverged_data    as above, and GitHub moved on too, but the two sides changed
                   different files                                                    -> rebase the nightly commits, push
  diverged_mixed   both sides changed the data files, or the local commits are not
                   the nightly's own                                                  -> nothing (needs a person)
  last_run_stopped the newest run log ends with a 'stopped:' or 'push failed' line     -> nothing (it is the reason)
  no_run_logs      no logs/scrape-*.log on this machine: the script never ran here    -> nothing (check Task Scheduler)
  ledger_bad_line  a line of data/scrape_runs.jsonl is not valid JSON                 -> nothing (loads would fail)
  ledger_dup_run   a run_id appears twice in the ledger                               -> nothing (the warehouse keeps one)
  missed_nights    nights with no ledger record (task did not run, or stopped before
                   the scrape) or only refused runs, since the last saved run         -> nothing (missed nights cannot be
                                                                                         backfilled: the site shows today)
  stale            a source's last saved run is older than STALE_DAYS                  -> nothing (it is the symptom)

Exit code: 0 when nothing blocks the next run, 1 when a blocking finding remains. Every line printed is key: value, and
the same lines go to the scheduled run's log. Nothing here prints data rows, tokens or environment values.
"""
import argparse
import glob
import json
import os
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# The files the nightly writes and commits; the same list as scheduled_scrape.DATA_PATHS (a test keeps them equal).
DATA_PATHS = ["data/property24_listings.csv", "data/listing_history.csv", "data/rent_listings.csv", "data/scrape_runs.jsonl"]
NIGHTLY_SUBJECT = "Update listings "  # every commit scheduled_scrape.py makes starts with this
STALE_DAYS = 2                        # the same threshold as warehouse assert_homes_fresh
SA = timezone(timedelta(hours=2))     # South Africa has no daylight saving


@dataclass
class Finding:
    code: str
    severity: str        # "block": the next run cannot succeed; "warn": it can, but something is wrong; "info"
    message: str
    repair: str = ""     # what --repair would do, "" when there is no safe fix

    def line(self):
        fix = f" | repair: {self.repair}" if self.repair else ""
        return f"{self.code} [{self.severity}]: {self.message}{fix}"


def git(*args, root=ROOT, check=False):
    p = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {p.stderr.strip()}")
    return p


# ---------- git state ----------

def check_git(root=ROOT, fetch=True):
    """Findings about the working copy and its relation to origin/main."""
    out = []
    branch = git("rev-parse", "--abbrev-ref", "HEAD", root=root).stdout.strip()
    if branch != "main":
        out.append(Finding("not_on_main", "block", f"the repo is on '{branch}', the nightly commits only from main; "
                                                    "switch with `git switch main` once your work there is saved"))
        return out  # the rest compares main with origin/main

    changed = [line[3:] for line in git("status", "--porcelain", "--untracked-files=no", root=root).stdout.splitlines()]
    data = [p for p in changed if p in DATA_PATHS]
    code = [p for p in changed if p not in DATA_PATHS]
    if code:
        out.append(Finding("dirty_code", "block", f"{len(code)} changed file(s) outside the data files "
                                                   f"({', '.join(code[:3])}); commit or stash them yourself"))
    if data:
        out.append(Finding("dirty_data", "block",
                           f"{len(data)} data file(s) changed but not committed: the last run stopped after scraping, "
                           "before the commit, so these rows never passed the data check",
                           repair="git stash push (kept as a stash named 'nightly-doctor', recoverable with git stash list)"
                           if not code else ""))

    if fetch:
        f = git("fetch", "--quiet", "origin", "main", root=root)
        if f.returncode != 0:
            out.append(Finding("fetch_failed", "warn", "could not reach GitHub to compare with origin/main "
                                                       f"({f.stderr.strip()[:120]}); the pull step will try again"))
            return out
    if git("rev-parse", "--verify", "--quiet", "origin/main", root=root).returncode != 0:
        return out
    ahead = git("rev-list", "--count", "origin/main..HEAD", root=root).stdout.strip() or "0"
    behind = git("rev-list", "--count", "HEAD..origin/main", root=root).stdout.strip() or "0"
    ahead, behind = int(ahead), int(behind)
    if not ahead:
        return out
    local_subjects = git("log", "--format=%s", "origin/main..HEAD", root=root).stdout.splitlines()
    nightly_only = all(s.startswith(NIGHTLY_SUBJECT) for s in local_subjects)
    if not behind:
        out.append(Finding("push_pending", "block",
                           f"{ahead} commit(s) on this PC are not on GitHub: an earlier push failed, so every later "
                           "run stops at the pull",
                           repair="git push origin HEAD:main" if nightly_only else ""))
        return out
    local_files = set(git("diff", "--name-only", "origin/main...HEAD", root=root).stdout.split())
    remote_files = set(git("diff", "--name-only", "HEAD...origin/main", root=root).stdout.split())
    clash = local_files & remote_files
    if nightly_only and local_files <= set(DATA_PATHS) and not clash:
        out.append(Finding("diverged_data", "block",
                           f"{ahead} nightly commit(s) here and {behind} new commit(s) on GitHub; they changed "
                           "different files, so the nightly commits can be replayed on top without a conflict",
                           repair="git rebase origin/main, then git push origin HEAD:main"))
    else:
        why = (f"both sides changed {', '.join(sorted(clash)[:3])}" if clash
               else "the local commits are not all the nightly's own")
        out.append(Finding("diverged_mixed", "block",
                           f"{ahead} commit(s) here and {behind} on GitHub, and {why}; merge them by hand "
                           "(git pull --rebase origin main, resolve, git push)"))
    return out


def repair(findings, root=ROOT, say=print):
    """Apply the safe fixes, in an order that keeps each step's assumptions true. Returns the codes repaired."""
    done = []
    codes = {f.code: f for f in findings}
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if "dirty_data" in codes and codes["dirty_data"].repair:
        # Only the changed data files: a pathspec for a file git does not track makes the whole stash fail.
        changed = [l[3:] for l in git("status", "--porcelain", "--untracked-files=no", root=root).stdout.splitlines()]
        p = git("stash", "push", "-m", f"nightly-doctor {stamp}: unchecked data from a stopped run", "--",
                *[c for c in changed if c in DATA_PATHS], root=root)
        say(f"repair dirty_data: {'stashed' if p.returncode == 0 else 'FAILED ' + p.stderr.strip()[:200]}")
        if p.returncode == 0:
            done.append("dirty_data")
    if "diverged_data" in codes:
        p = git("rebase", "origin/main", root=root)
        if p.returncode != 0:
            git("rebase", "--abort", root=root)
            say(f"repair diverged_data: FAILED, rebase aborted, nothing changed ({p.stderr.strip()[:200]})")
            return done
        say("repair diverged_data: nightly commits replayed on origin/main")
        codes["push_pending"] = Finding("push_pending", "block", "", repair="git push origin HEAD:main")
        done.append("diverged_data")
    if "push_pending" in codes and codes["push_pending"].repair:
        p = git("push", "origin", "HEAD:main", root=root)
        say(f"repair push_pending: {'pushed' if p.returncode == 0 else 'FAILED ' + p.stderr.strip()[:200]}")
        if p.returncode == 0:
            done.append("push_pending")
    return done


# ---------- evidence from this machine and the ledger ----------

def check_logs(root=ROOT, own_log=None):
    """The newest run log, leaving out `own_log`: the scheduler opens its own log before it calls the doctor, so
    without the skip every run would read its own unfinished log as a stopped run."""
    logs = sorted(l for l in glob.glob(os.path.join(root, "logs", "scrape-*.log"))
                  if os.path.basename(l) != own_log)
    if not logs:
        return [Finding("no_run_logs", "warn", "no logs/scrape-*.log on this machine: the scheduled script has never "
                                               "run here; check the task in Task Scheduler (Last Run Result)")]
    newest = logs[-1]
    with open(newest, encoding="utf-8", errors="replace") as f:
        lines = [l.rstrip("\n") for l in f]
    reason = [l for l in lines if l.startswith(("stopped:", "push failed"))]
    name = os.path.basename(newest)
    if reason:
        return [Finding("last_run_stopped", "warn", f"{name}: {reason[-1][:240]}")]
    if not any(l.startswith("done:") for l in lines):
        return [Finding("last_run_stopped", "warn", f"{name} has no 'done:' line: the run was killed or the PC slept "
                                                    "or shut down mid-run")]
    return [Finding("last_run_ok", "info", f"{name}: {[l for l in lines if l.startswith('done:')][-1][:200]}")]


def read_ledger(path):
    """(records, bad line numbers). A record is the parsed JSON object."""
    records, bad = [], []
    if not os.path.exists(path):
        return records, bad
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                bad.append(n)
    return records, bad


def _sa_date(ts):
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone(SA).date()
    except ValueError:
        return None


def check_ledger(records, bad, today=None):
    today = today or datetime.now(SA).date()
    out = []
    if bad:
        out.append(Finding("ledger_bad_line", "block", f"data/scrape_runs.jsonl line(s) {bad[:5]} are not valid JSON; "
                                                       "the warehouse load would fail until they are fixed"))
    ids = defaultdict(int)
    for r in records:
        ids[r.get("run_id")] += 1
    dups = [k for k, v in ids.items() if v > 1]
    if dups:
        out.append(Finding("ledger_dup_run", "warn", f"{len(dups)} run_id(s) appear more than once ({dups[0]}); "
                                                     "the warehouse keeps the latest finish of each"))

    by_source = defaultdict(list)
    for r in records:
        d = _sa_date(r.get("started_at"))
        if d:
            by_source[r.get("source", "?")].append((d, r.get("outcome")))
    for source, runs in sorted(by_source.items()):
        saved = [d for d, o in runs if o == "saved"]
        if not saved:
            out.append(Finding("stale", "warn", f"{source}: no saved run in the ledger"))
            continue
        last = max(saved)
        age = (today - last).days
        if age > STALE_DAYS:
            out.append(Finding("stale", "warn", f"{source}: last saved run {last} SA time, {age} days ago"))
        nights = [last + timedelta(days=i) for i in range(1, age)]  # up to yesterday; tonight may still run
        seen = defaultdict(list)
        for d, o in runs:
            seen[d].append(o)
        none = [str(d) for d in nights if d not in seen]
        refused = [str(d) for d in nights if d in seen]
        if none or refused:
            parts = []
            if none:
                parts.append(f"no record on {', '.join(none)} (the task did not run, or stopped before the scrape)")
            if refused:
                parts.append(f"ran but not saved on {', '.join(refused)}")
            out.append(Finding("missed_nights", "warn", f"{source}: " + "; ".join(parts) +
                               ". Missed nights cannot be backfilled: the site only shows what is listed today. The area rotation "
                               "resumes after the last saved run's areas, so no area is skipped"))
    return out


def diagnose(root=ROOT, fetch=True, today=None, own_log=None):
    findings = check_git(root, fetch=fetch)
    findings += check_logs(root, own_log=own_log)
    records, bad = read_ledger(os.path.join(root, "data", "scrape_runs.jsonl"))
    findings += check_ledger(records, bad, today=today)
    return findings


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repair", action="store_true", help="apply the safe fixes, then diagnose again")
    ap.add_argument("--no-fetch", action="store_true", help="do not contact GitHub")
    ap.add_argument("--own-log", help="file name of the calling run's own log in logs/, which the check skips")
    ap.add_argument("--root", default=ROOT, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    findings = diagnose(args.root, fetch=not args.no_fetch, own_log=args.own_log)
    for f in findings:
        print(f.line())
    if args.repair and any(f.repair for f in findings):
        if repair(findings, root=args.root):
            findings = diagnose(args.root, fetch=not args.no_fetch, own_log=args.own_log)
            print("after repair:")
            for f in findings:
                print(f.line())
    blocks = [f.code for f in findings if f.severity == "block"]
    print(f"doctor: {'blocked by ' + ', '.join(blocks) if blocks else 'clear to run'}")
    return 1 if blocks else 0


if __name__ == "__main__":
    sys.exit(main())
