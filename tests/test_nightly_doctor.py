"""The nightly doctor on throwaway git repos: each known failure is detected, and only the safe ones are repaired."""
import json
import os
import subprocess
from datetime import date

import pytest

from scripts import nightly_doctor as D
from scripts import scheduled_scrape as S


def sh(cwd, *args):
    p = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    return p.stdout.strip()


def write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(text)


@pytest.fixture
def repos(tmp_path):
    """origin (bare), pc (the user's clone, on main) and other (someone else pushing to GitHub)."""
    origin, pc, other = str(tmp_path / "origin.git"), str(tmp_path / "pc"), str(tmp_path / "other")
    sh(tmp_path, "git", "init", "-q", "--bare", "-b", "main", origin)
    for clone in (pc, other):
        sh(tmp_path, "git", "clone", "-q", origin, clone)
        sh(clone, "git", "config", "user.email", "t@example.invalid")
        sh(clone, "git", "config", "user.name", "t")
        sh(clone, "git", "checkout", "-q", "-B", "main")
    write(pc, "data/scrape_runs.jsonl", "")
    write(pc, "app.py", "print('app')\n")
    sh(pc, "git", "add", ".")
    sh(pc, "git", "commit", "-q", "-m", "start")
    sh(pc, "git", "push", "-q", "origin", "main")
    sh(other, "git", "pull", "-q", "origin", "main")
    return origin, pc, other


def nightly_commit(root, line='{"run_id":"r"}\n'):
    write(root, "data/scrape_runs.jsonl", line)
    sh(root, "git", "add", "data/scrape_runs.jsonl")
    sh(root, "git", "commit", "-q", "-m", "Update listings 2026-12-20T18:30:00Z (scrape saved, rents saved, local)")


def codes(findings):
    return {f.code for f in findings}


def test_data_paths_match_the_scheduler():
    assert D.DATA_PATHS == S.DATA_PATHS


def test_clean_main_is_clear(repos):
    _, pc, _ = repos
    assert not [f for f in D.check_git(pc) if f.severity == "block"]


def test_failed_push_is_detected_and_pushed(repos):
    origin, pc, _ = repos
    nightly_commit(pc)
    found = D.check_git(pc)
    assert codes(found) == {"push_pending"} and found[0].repair
    assert D.repair(found, root=pc, say=lambda s: None) == ["push_pending"]
    assert sh(pc, "git", "rev-parse", "HEAD") == sh(origin, "git", "rev-parse", "main")
    assert not D.check_git(pc)


def test_someone_elses_unpushed_commit_is_not_pushed(repos):
    _, pc, _ = repos
    write(pc, "app.py", "# edit\n")
    sh(pc, "git", "commit", "-qam", "my own work")
    found = D.check_git(pc)
    assert codes(found) == {"push_pending"} and not found[0].repair


def test_diverged_on_different_files_is_rebased_and_pushed(repos):
    origin, pc, other = repos
    nightly_commit(pc)
    write(other, "app.py", "# a merged PR\n")
    sh(other, "git", "commit", "-qam", "Merge pull request #19")
    sh(other, "git", "push", "-q", "origin", "main")
    found = D.check_git(pc)
    assert codes(found) == {"diverged_data"}
    assert D.repair(found, root=pc, say=lambda s: None) == ["diverged_data", "push_pending"]
    log = sh(origin, "git", "log", "--format=%s", "main")
    assert log.splitlines()[:2] == ["Update listings 2026-12-20T18:30:00Z (scrape saved, rents saved, local)",
                                   "Merge pull request #19"]


def test_both_sides_changed_the_data_needs_a_person(repos):
    _, pc, other = repos
    nightly_commit(pc, '{"run_id":"pc"}\n')
    nightly_commit(other, '{"run_id":"other"}\n')
    sh(other, "git", "push", "-q", "origin", "main")
    found = D.check_git(pc)
    assert codes(found) == {"diverged_mixed"} and not found[0].repair
    head = sh(pc, "git", "rev-parse", "HEAD")
    assert D.repair(found, root=pc, say=lambda s: None) == []
    assert sh(pc, "git", "rev-parse", "HEAD") == head  # untouched


def test_unchecked_data_is_stashed_not_lost(repos):
    _, pc, _ = repos
    write(pc, "data/scrape_runs.jsonl", '{"run_id":"stopped"}\n')
    found = D.check_git(pc)
    assert codes(found) == {"dirty_data"} and found[0].repair
    assert D.repair(found, root=pc, say=lambda s: None) == ["dirty_data"]
    assert sh(pc, "git", "status", "--porcelain", "--untracked-files=no") == ""
    assert "nightly-doctor" in sh(pc, "git", "stash", "list")


def test_code_edits_block_and_are_left_alone(repos):
    _, pc, _ = repos
    write(pc, "app.py", "# half-done edit\n")
    write(pc, "data/scrape_runs.jsonl", '{"run_id":"x"}\n')
    found = D.check_git(pc)
    assert {"dirty_code", "dirty_data"} <= codes(found)
    assert not any(f.repair for f in found)  # with code edits around, even the data is not touched


def test_other_branch_blocks(repos):
    _, pc, _ = repos
    sh(pc, "git", "checkout", "-q", "-b", "feature")
    assert codes(D.check_git(pc)) == {"not_on_main"}


def run(source, started, outcome):
    return {"run_id": f"{source}-{started}", "source": source, "started_at": started, "outcome": outcome}


def test_missed_and_refused_nights_are_named():
    recs = [run("property24", "2026-12-19T20:50:22Z", "saved"), run("property24", "2026-12-21T18:23:00Z", "rejected")]
    found = D.check_ledger(recs, [], today=date(2026, 12, 23))
    missed = [f for f in found if f.code == "missed_nights"][0].message
    assert "no record on 2026-12-20, 2026-12-22" in missed and "not saved on 2026-12-21" in missed
    assert "stale" in codes(found)


def test_fresh_ledger_is_quiet():
    recs = [run("property24", "2026-12-21T18:23:00Z", "saved")]
    assert D.check_ledger(recs, [], today=date(2026, 12, 22)) == []


def test_sa_date_is_used_for_late_utc_runs():
    # 22:30 UTC on the 20th is 00:30 on the 21st in South Africa: by SA dates, no night was missed by the 22nd
    recs = [run("property24", "2026-12-20T22:30:00Z", "saved")]
    assert D.check_ledger(recs, [], today=date(2026, 12, 22)) == []


def test_bad_ledger_line_blocks(tmp_path):
    p = tmp_path / "l.jsonl"
    p.write_text('{"run_id":"a"}\n{not json\n{"run_id":"a"}\n')
    recs, bad = D.read_ledger(str(p))
    found = D.check_ledger(recs, bad, today=date(2026, 12, 22))
    assert bad == [2]
    assert {"ledger_bad_line", "ledger_dup_run"} <= codes(found)


def test_logs_report_the_stop_reason(tmp_path):
    assert codes(D.check_logs(str(tmp_path))) == {"no_run_logs"}
    write(str(tmp_path), "logs/scrape-20261220T182300Z.log",
          "--- pull: exit 1\nstopped: could not fast-forward to origin/main; nothing scraped\n")
    f = D.check_logs(str(tmp_path))[0]
    assert f.code == "last_run_stopped" and "could not fast-forward" in f.message
    write(str(tmp_path), "logs/scrape-20261221T182300Z.log", "--- scrape: started\n")
    assert "no 'done:' line" in D.check_logs(str(tmp_path))[0].message


def test_logs_skip_the_calling_runs_own_log(tmp_path):
    # 22 Dec: the doctor read the log its own run had just opened and warned "no 'done:' line" on every run.
    write(str(tmp_path), "logs/scrape-20261221T182300Z.log", "done: scrape saved, rents saved, warehouse skipped\n")
    write(str(tmp_path), "logs/scrape-20261222T185106Z.log", "scheduled scrape on runner 'local'\n--- doctor: ...\n")
    f = D.check_logs(str(tmp_path), own_log="scrape-20261222T185106Z.log")
    assert [x.code for x in f] == ["last_run_ok"] and "20261221" in f[0].message
    only_own = tmp_path / "solo"
    write(str(only_own), "logs/scrape-20261222T185106Z.log", "scheduled scrape\n")
    assert codes(D.check_logs(str(only_own), own_log="scrape-20261222T185106Z.log")) == {"no_run_logs"}


def test_scheduler_tells_the_doctor_its_own_log(monkeypatch, tmp_path):
    cmds = {}
    monkeypatch.setattr(S, "ROOT", str(tmp_path))
    monkeypatch.setattr(S, "step", lambda log, name, cmd, env=None, hide=(): cmds.setdefault(name, cmd) and 0)
    monkeypatch.setattr(S.subprocess, "run", lambda *a, **k: type("P", (), {"returncode": 0})())
    monkeypatch.delenv("HOMES_GCP_PROJECT", raising=False)
    S.main([])
    own = cmds["doctor"][cmds["doctor"].index("--own-log") + 1]
    assert [os.path.basename(p) for p in (tmp_path / "logs").iterdir()] == [own]


def _scheduler_steps(monkeypatch, env, results=None, argv=(), tmp=None):
    names, results = [], results or {}
    # Logs go to a temporary folder: a test log in the real logs/ would hide the last real run from the doctor.
    monkeypatch.setattr(S, "ROOT", tmp)
    monkeypatch.setattr(S, "step", lambda log, name, cmd, env=None, hide=(): names.append(name) or results.get(name, 0))
    monkeypatch.setattr(S.subprocess, "run", lambda *a, **k: type("P", (), {"returncode": 0})())  # nothing staged
    monkeypatch.delenv("HOMES_GCP_PROJECT", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return S.main(list(argv)), names


def test_scheduler_runs_the_doctor_first_and_the_load_last(monkeypatch, tmp_path):
    code, names = _scheduler_steps(monkeypatch, {"HOMES_GCP_PROJECT": "test-project"}, tmp=str(tmp_path))
    assert code == 0
    assert names[:2] == ["doctor", "pull"] and names[-1] == "warehouse load"


def test_scheduler_stops_when_the_doctor_blocks(monkeypatch, tmp_path):
    code, names = _scheduler_steps(monkeypatch, {}, results={"doctor": 1}, tmp=str(tmp_path))
    assert code == 1 and names == ["doctor"]


def test_scheduler_skips_the_load_without_a_project_and_flags_a_failed_one(monkeypatch, tmp_path):
    code, names = _scheduler_steps(monkeypatch, {}, tmp=str(tmp_path))
    assert code == 0 and "warehouse load" not in names
    code, names = _scheduler_steps(monkeypatch, {"HOMES_GCP_PROJECT": "p"}, results={"warehouse load": 1}, tmp=str(tmp_path))
    assert code == 1 and names[-1] == "warehouse load"


def test_scheduler_reports_loaded_but_checks_failed(monkeypatch, tmp_path):
    code, names = _scheduler_steps(monkeypatch, {"HOMES_GCP_PROJECT": "p"}, results={"warehouse load": 3},
                                   tmp=str(tmp_path))
    log = open(next((tmp_path / "logs").iterdir()), encoding="utf-8").read()
    assert code == 1 and "warehouse loaded, checks failed" in log


# --- a pull that changes the wrapper restarts it once (30 Dec 2026: the night PR #28 merged ran the old wrapper,
# so raw capture and the replay check waited a day) ---------------------------------------------------------------
def test_a_pull_that_changes_the_wrapper_restarts_it_once_in_the_same_log(monkeypatch, tmp_path):
    versions = iter([b"old", b"new"])
    monkeypatch.setattr(S, "_own_code", lambda: next(versions))
    calls = []
    monkeypatch.setattr(S, "restart_after_pull", lambda argv, log_path: calls.append((argv, log_path)) or 7)
    code, names = _scheduler_steps(monkeypatch, {}, argv=["--no-rents"], tmp=str(tmp_path))
    assert code == 7, "the restarted run's exit code is the run's exit code"
    assert names == ["doctor", "pull"], "nothing after the pull runs on the old code"
    (argv, log_path), = calls
    assert argv == ["--no-rents"] and os.path.dirname(log_path) == str(tmp_path / "logs")
    assert "restarting with the new version" in open(log_path, encoding="utf-8").read()


def test_the_restarted_run_skips_the_doctor_and_the_pull_and_appends_to_the_log(monkeypatch, tmp_path):
    log = tmp_path / "logs" / "scrape-20261231T182300Z.log"
    log.parent.mkdir()
    log.write_text("first part\n", encoding="utf-8")
    monkeypatch.setattr(S, "restart_after_pull", lambda *a: pytest.fail("restarted twice"))
    code, names = _scheduler_steps(monkeypatch, {}, argv=["--after-pull", "--log", str(log)], tmp=str(tmp_path))
    assert code == 0 and "doctor" not in names and "pull" not in names and names[0] == "preflight"
    text = log.read_text(encoding="utf-8")
    assert text.startswith("first part\n") and "restarted with the updated" in text and "\ndone:" in text
    assert [p.name for p in log.parent.iterdir()] == [log.name], "one log per night"


def test_an_unchanged_wrapper_is_not_restarted(monkeypatch, tmp_path):
    monkeypatch.setattr(S, "restart_after_pull", lambda *a: pytest.fail("restarted without a change"))
    code, names = _scheduler_steps(monkeypatch, {}, tmp=str(tmp_path))
    assert code == 0 and names[:3] == ["doctor", "pull", "preflight"]


def test_restart_runs_this_script_with_the_flag(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(S.subprocess, "call", lambda cmd, cwd=None: seen.setdefault("cmd", cmd) and 5)
    assert S.restart_after_pull(["--no-push"], "logs/x.log") == 5
    assert seen["cmd"][1].endswith("scheduled_scrape.py") and seen["cmd"][2:] == ["--no-push", "--after-pull", "--log", "logs/x.log"]
