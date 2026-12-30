"""The warehouse loader against a fake bq: validation, the shrink guard, retries, reconcile, the swap order, the
checks after the loads and the events they record."""
import json
import os
import shutil
import types

import pytest

from scripts import load_warehouse as L

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def repo(tmp_path):
    """A copy of the real data files and schemas, so tests can break them."""
    for d in ("data", "schemas"):
        os.makedirs(tmp_path / d)
    for t in L.TABLES:
        shutil.copy(os.path.join(ROOT, t.path), tmp_path / t.path)
        shutil.copy(os.path.join(ROOT, t.schema), tmp_path / t.schema)
    shutil.copy(os.path.join(ROOT, L.EVENTS_SCHEMA), tmp_path / L.EVENTS_SCHEMA)
    shutil.copytree(os.path.join(ROOT, L.ASSERTIONS_DIR), tmp_path / L.ASSERTIONS_DIR)
    return str(tmp_path)


class FakeBq:
    """Answers bq commands like BigQuery would after loading the given profiles."""

    def __init__(self, repo, loaded=None, fail=None, stage_skew=0, dataset=True, signed_in=True, events=False,
                 check_rows=(), broken=()):
        self.calls, self.repo, self.loaded = [], repo, loaded or {}
        self.fail, self.stage_skew, self.dataset, self.signed_in = list(fail or []), stage_skew, dataset, signed_in
        self.events, self.check_rows, self.broken, self.written = events, list(check_rows), set(broken), []

    def __call__(self, cmd):
        args = cmd[4:]  # after exe, --project_id, --location, --quiet
        self.calls.append(args)
        ok = types.SimpleNamespace(returncode=0, stdout="", stderr="")
        if not self.signed_in:
            return types.SimpleNamespace(returncode=1, stdout="", stderr="You do not currently have an active account "
                                                                         "selected. Run gcloud auth login")
        if self.fail:
            code = self.fail.pop(0)
            return types.SimpleNamespace(returncode=1, stdout="", stderr=code)
        if args[0] == "show":
            ref = args[-1].split(":")[1]
            there = (self.dataset if ref == L.DATASET else self.events if ref == f"{L.ASSERT_DATASET}.{L.EVENTS}"
                     else ref.split(".")[1] in self.loaded)
            return types.SimpleNamespace(returncode=0 if there else 2, stdout="", stderr="Not found")
        if args[0] == "query":
            sql = args[-1]
            if sql.startswith("MERGE"):
                return ok
            if " AS assertion" in sql:  # the checks: one UNION query, or one per assertion after it fails
                if any(f"{L.ASSERT_DATASET}.{b}`" in sql for b in self.broken):
                    return types.SimpleNamespace(returncode=1, stdout="", stderr="Not found: Table homes_assertions.x")
                rows = [r for r in self.check_rows if f"'{r['assertion']}'" in sql]
                return types.SimpleNamespace(returncode=0, stdout=json.dumps(rows), stderr="")
            if sql.startswith("SELECT COUNT(*) AS n"):
                name = sql.split(".")[-1].rstrip("`")
                return types.SimpleNamespace(returncode=0, stdout=json.dumps([{"n": str(self.loaded[name])}]), stderr="")
            name = sql.split("._stage_")[1].rstrip("`")
            t = next(t for t in L.TABLES if t.name == name)
            p = L.profile(t, self.repo)
            row = {"rows_": str(p.rows + self.stage_skew), "distinct_": str(p.distinct)}
            row.update({f"s_{c}": str(v) for c, v in p.sums.items()})
            return types.SimpleNamespace(returncode=0, stdout=json.dumps([row]), stderr="")
        if args[0] == "load" and args[-2].endswith(".jsonl") and f"{L.ASSERT_DATASET}.{L.EVENTS}" in args:
            with open(args[-2], encoding="utf-8") as f:
                self.written += [json.loads(l) for l in f]
        return ok


def verbs(fake):
    return [(a[0], a[-3] if a[0] == "load" else a[-1] if a[0] in ("rm", "update")
             else a[-1].split("`")[1].split(".", 1)[1] if a[0] == "query" else " ".join(a[-2:]))
            for a in fake.calls if a[0] in ("load", "cp", "rm", "update")
            or (a[0] == "query" and a[-1].startswith("MERGE"))]


def run(repo, fake, *argv, project="test-project", monkeypatch=None):
    monkeypatch.setenv("HOMES_GCP_PROJECT", project) if project else monkeypatch.delenv("HOMES_GCP_PROJECT", False)
    lines = []
    code = L.main(list(argv), runner=fake, root=repo, say=lines.append)
    return code, lines


def test_real_files_validate():
    # The files grow every night, so no fixed totals here; the loader reconciles exact totals at load time.
    p = {t.name: L.profile(t) for t in L.TABLES}
    assert all(not x.problems for x in p.values()), {k: v.problems for k, v in p.items()}
    assert all(x.rows > 0 and x.rows == x.distinct for x in p.values())


def test_profile_totals_on_a_known_file(tmp_path):
    t = next(t for t in L.TABLES if t.name == "rent_listings")
    os.makedirs(tmp_path / "data")
    os.makedirs(tmp_path / "schemas")
    shutil.copy(os.path.join(ROOT, t.schema), tmp_path / t.schema)
    (tmp_path / t.path).write_text("listing_id,suburb_key,suburb,town,title,bedrooms,rent,first_seen,last_seen\n"
                                   "a,k,S,T,2 Bed Flat,2,7500,2026-12-19,2026-12-19\n"
                                   "b,k,S,T,House,,12000,2026-12-19,2026-12-20\n", encoding="utf-8")
    p = L.profile(t, str(tmp_path))
    assert (p.problems, p.rows, p.distinct, p.sums) == ([], 2, 2, {"rent": 19500.0})


def test_dry_run_makes_no_bq_call(repo, monkeypatch):
    fake = FakeBq(repo)
    code, lines = run(repo, fake, "--dry-run", monkeypatch=monkeypatch, project=None)
    assert code == 0 and fake.calls == [] and "dry run" in lines[-1]


def test_full_load_stages_reconciles_then_swaps(repo, monkeypatch):
    fake = FakeBq(repo, loaded={"scrape_runs": 20, "listing_history": 700, "rent_listings": 200})
    code, lines = run(repo, fake, monkeypatch=monkeypatch)
    assert code == 0, lines
    v = verbs(fake)
    for t in L.TABLES:
        i = v.index(("load", f"homes_raw._stage_{t.name}"))
        assert v[i + 1] == ("query", f"homes_raw.{t.name}")   # the MERGE into the existing table
        assert v[i + 2] == ("rm", f"homes_raw._stage_{t.name}")
    assert not any(x[0] == "cp" for x in v)  # never a copy job over an existing table
    assert all(a[0] != "load" or "--replace" in a for a in fake.calls)


def test_no_project_stops_before_any_call(repo, monkeypatch):
    fake = FakeBq(repo)
    code, lines = run(repo, fake, monkeypatch=monkeypatch, project="")
    assert code == 1 and fake.calls == [] and any("config_missing" in l for l in lines)


def test_not_signed_in_stops(repo, monkeypatch):
    code, lines = run(repo, FakeBq(repo, signed_in=False), monkeypatch=monkeypatch)
    assert code == 1 and any("not_signed_in" in l for l in lines)


def test_missing_dataset_is_not_created(repo, monkeypatch):
    fake = FakeBq(repo, dataset=False)
    code, lines = run(repo, fake, monkeypatch=monkeypatch)
    assert code == 1 and any("dataset_missing" in l for l in lines)
    assert not any(a[0] in ("mk", "load") for a in fake.calls)


def test_shrink_is_refused_unless_allowed(repo, monkeypatch):
    more = L.profile(L.TABLES[1], repo).rows + 100  # the loaded table holds more rows than the file
    fake = FakeBq(repo, loaded={"listing_history": more})
    code, lines = run(repo, fake, "--only", "listing_history", monkeypatch=monkeypatch)
    assert code == 1 and any("listing_history.shrink" in l for l in lines)
    assert not any(a[0] == "load" for a in fake.calls)
    fake = FakeBq(repo, loaded={"listing_history": more})
    code, _ = run(repo, fake, "--only", "listing_history", "--allow-shrink", monkeypatch=monkeypatch)
    assert code == 0


def test_reconcile_mismatch_keeps_the_loaded_table(repo, monkeypatch):
    fake = FakeBq(repo, stage_skew=-1)
    code, lines = run(repo, fake, "--only", "rent_listings", monkeypatch=monkeypatch)
    assert code == 1 and any("reconcile_mismatch" in l for l in lines)
    v = verbs(fake)
    assert not any(x[0] == "cp" for x in v) and v[-1] == ("rm", "homes_raw._stage_rent_listings")


def test_transient_errors_are_retried(repo, monkeypatch):
    monkeypatch.setattr(L.time, "sleep", lambda s: None)
    fake = FakeBq(repo, fail=["backendError: try again", "HTTP 503"])
    code, lines = run(repo, fake, "--only", "rent_listings", monkeypatch=monkeypatch)
    assert code == 0, lines


def test_a_hard_error_is_not_retried(repo, monkeypatch):
    fake = FakeBq(repo, fail=["Access Denied: Permission bigquery.datasets.get denied"])
    code, lines = run(repo, fake, monkeypatch=monkeypatch)
    assert code == 1 and len(fake.calls) == 1


def test_schema_drift_skips_only_that_table(repo, monkeypatch):
    path = os.path.join(repo, "data/rent_listings.csv")
    text = open(path, encoding="utf-8").read().replace("rent,first_seen", "monthly_rent,first_seen", 1)
    open(path, "w", encoding="utf-8").write(text)
    fake = FakeBq(repo)
    code, lines = run(repo, fake, monkeypatch=monkeypatch)
    assert code == 1 and any("rent_listings.schema_drift" in l for l in lines)
    loads = [a[-3] for a in fake.calls if a[0] == "load"]
    assert loads == ["homes_raw._stage_scrape_runs", "homes_raw._stage_listing_history"]


def test_bad_values_and_ids_are_caught(repo):
    t = next(t for t in L.TABLES if t.name == "rent_listings")
    path = os.path.join(repo, t.path)
    lines = open(path, encoding="utf-8").read().splitlines()
    first = lines[1].split(",")
    lines.append(",".join([first[0]] + first[1:6] + ["R7 500"] + first[7:]))
    open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    codes = {c for c, _ in L.profile(t, repo).problems}
    assert codes == {"bad_value", "duplicate_id"}


def test_ledger_bad_json_and_unknown_field(repo):
    t = L.TABLES[0]
    path = os.path.join(repo, t.path)
    with open(path, "a", encoding="utf-8") as f:
        f.write("{broken\n")
    assert [c for c, _ in L.profile(t, repo).problems] == ["bad_json"]
    lines = open(path, encoding="utf-8").read().splitlines()[:-1]
    rec = json.loads(lines[-1])
    rec["new_field"] = 1
    lines[-1] = json.dumps(rec)
    open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    assert [c for c, _ in L.profile(t, repo).problems] == ["schema_drift"]


def test_required_and_repeated_modes():
    assert not L._parses(None, "STRING", "REQUIRED")
    assert L._parses(None, "INTEGER")
    assert L._parses([{"a": 1}], "RECORD", "REPEATED") and not L._parses("x", "STRING", "REPEATED")
    assert L._parses("2026-12-19T20:50:22Z", "TIMESTAMP") and not L._parses("19 Dec", "TIMESTAMP")


def test_an_error_on_show_never_reads_as_a_missing_table(repo, monkeypatch):
    # If a failed `bq show` read as "not found", the table would look like a first load and skip the shrink guard.
    fake = FakeBq(repo, loaded={"listing_history": 900}, fail=["Access Denied: bigquery.tables.get"])
    fake.fail = []
    real = fake.__call__

    def flaky(cmd):
        if cmd[4] == "show" and cmd[-1].endswith("homes_raw.listing_history"):
            return types.SimpleNamespace(returncode=1, stdout="", stderr="Access Denied: bigquery.tables.get")
        return real(cmd)
    code, lines = run(repo, flaky, "--only", "listing_history", monkeypatch=monkeypatch)
    assert code == 1 and any("bq_failed" in l for l in lines)
    assert not any(a[0] == "load" for a in fake.calls)


def test_first_load_copies_and_labels(repo, monkeypatch):
    fake = FakeBq(repo)  # no tables yet
    code, lines = run(repo, fake, "--only", "rent_listings", monkeypatch=monkeypatch)
    assert code == 0, lines
    assert [x[0] for x in verbs(fake)] == ["load", "cp", "update", "rm"]


def test_swap_sql_names_every_column_and_is_one_statement():
    t = next(t for t in L.TABLES if t.name == "scrape_runs")
    sql = L.swap_sql("p", t)
    cols = [c["name"] for c in json.load(open(os.path.join(ROOT, t.schema)))]
    assert sql.startswith("MERGE `p.homes_raw.scrape_runs` t USING `p.homes_raw._stage_scrape_runs` s ON FALSE")
    assert "WHEN NOT MATCHED BY SOURCE THEN DELETE" in sql and ";" not in sql
    assert sql.count("`run_id`") == 2 and all(f"`{c}`" in sql for c in cols)


ALL_LOADED = {"scrape_runs": 1, "listing_history": 1, "rent_listings": 1}


def test_checks_pass_and_every_step_is_recorded(repo, monkeypatch):
    fake = FakeBq(repo, loaded=ALL_LOADED, events=True)
    code, lines = run(repo, fake, monkeypatch=monkeypatch)
    assert code == 0, lines
    assert "checks: all 5 passed" in lines and "events: 8 recorded in homes_assertions.warehouse_events" in lines
    loads = [e for e in fake.written if e["kind"] == "load"]
    checks = [e for e in fake.written if e["kind"] == "assertion"]
    assert [(e["object"], e["status"]) for e in loads] == [(t.name, "ok") for t in L.TABLES]
    assert {e["status"] for e in checks} == {"pass"} and all(e["description"] for e in fake.written)
    assert len({e["load_id"] for e in fake.written}) == 1
    assert all(e["event_at"].endswith("Z") and e["started_at"] <= e["event_at"] for e in fake.written)
    with open(os.path.join(ROOT, L.EVENTS_SCHEMA)) as f:
        cols = {c["name"] for c in json.load(f)}
    assert all(set(e) <= cols for e in fake.written)  # nothing BigQuery would refuse as an unknown field


def test_a_failing_check_is_recorded_with_its_reasons_and_exits_3(repo, monkeypatch):
    rows = [{"assertion": "assert_homes_fresh", "problem": "property24: no saved run since 2026-12-19 22:50 SAST",
             "n": "1", "ids": ["property24"]},
            {"assertion": "assert_homes_data", "problem": "listing: no suburb_key in URL", "n": "2", "ids": ["a", "b"]},
            {"assertion": "assert_homes_data", "problem": "rent: unparseable last_seen", "n": "5", "ids": ["c"]}]
    fake = FakeBq(repo, loaded=ALL_LOADED, events=True, check_rows=rows)
    code, lines = run(repo, fake, monkeypatch=monkeypatch)
    assert code == 3, lines
    data = next(e for e in fake.written if e["object"] == "assert_homes_data")
    assert (data["status"], data["code"], data["failing_rows"]) == ("fail", "check_failed", 7)
    assert data["reason"] == "rent: unparseable last_seen (x5); listing: no suburb_key in URL (x2)"
    assert data["details"]["problems"][0]["ids"] == ["a", "b"]
    assert "checks: failed assert_homes_data, assert_homes_fresh" in lines


def test_a_broken_check_is_named_not_hidden(repo, monkeypatch):
    fake = FakeBq(repo, loaded=ALL_LOADED, events=True, broken={"assert_homes_runs"})
    code, lines = run(repo, fake, monkeypatch=monkeypatch)
    assert code == 3
    status = {e["object"]: (e["status"], e["code"]) for e in fake.written if e["kind"] == "assertion"}
    assert status == {"assert_homes_data": ("pass", ""), "assert_homes_fresh": ("pass", ""),
                      "assert_homes_nightly": ("pass", ""), "assert_homes_parse": ("pass", ""),
                      "assert_homes_runs": ("error", "check_error")}


def test_a_skipped_or_failed_table_is_recorded_with_code_and_reason(repo, monkeypatch):
    with open(os.path.join(repo, "data/rent_listings.csv"), "a", encoding="utf-8") as f:
        f.write("x,k,S,T,Flat,two,7500,2026-12-19,2026-12-19\n")
    fake = FakeBq(repo, loaded=ALL_LOADED, events=True, stage_skew=1)
    code, lines = run(repo, fake, monkeypatch=monkeypatch)
    assert code == 1
    ev = {e["object"]: e for e in fake.written if e["kind"] == "load"}
    assert (ev["rent_listings"]["status"], ev["rent_listings"]["code"]) == ("skipped", "bad_value")
    assert ev["scrape_runs"]["code"] == "reconcile_mismatch" and "left unchanged" in ev["scrape_runs"]["reason"]
    assert ev["scrape_runs"]["rows_loaded"] is None


def test_no_events_table_still_loads_and_checks(repo, monkeypatch):
    fake = FakeBq(repo, loaded=ALL_LOADED)
    code, lines = run(repo, fake, monkeypatch=monkeypatch)
    assert code == 0 and any(l.startswith("events.events_missing") for l in lines)


def test_no_checks_flag(repo, monkeypatch):
    fake = FakeBq(repo, loaded=ALL_LOADED, events=True)
    code, lines = run(repo, fake, "--no-checks", monkeypatch=monkeypatch)
    assert code == 0 and not fake.written and not any("AS assertion" in a[-1] for a in fake.calls)


def test_every_assertion_returns_id_and_problem():
    for name, desc in L.assertions():
        with open(os.path.join(ROOT, L.ASSERTIONS_DIR, name + ".sqlx"), encoding="utf-8") as f:
            sql = f.read().split("}", 1)[1] if name != "assert_homes_fresh" else f.read()
        assert desc, name
        assert " AS id" in sql or "AS id," in sql, f"{name} must name its first column id"
        assert "problem" in sql, f"{name} must return a problem (the reason)"
