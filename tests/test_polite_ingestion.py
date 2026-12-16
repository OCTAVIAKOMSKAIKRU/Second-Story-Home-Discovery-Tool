"""Polite fetching, page rotation, the circuit breaker and the run ledger (scraper/fetch.py, scraper/ledger.py).

No network: a fake server answers from a script, and a fake clock advances only when the code sleeps,
so every wait the fetcher makes is measured exactly and the tests take milliseconds."""
import json
from datetime import date, datetime, timezone

import pytest

import run_scrape
from scraper import ledger as L
from scraper.fetch import (DISALLOWED, ERROR, NOT_ATTEMPTED, OK, REFUSED, USER_AGENT, FetchConfig,
                           PoliteFetcher, blocking_rule, retry_after_seconds, robots_rules)
from scraper.scraper import Property24Scraper
from scripts.check_data import _ledger_problems

NOW = datetime(2026, 12, 14, 22, 23, tzinfo=timezone.utc)
SITE = "https://www.property24.com"
SEARCH = SITE + "/for-sale/advanced-search/results?sp=x"


class Resp:
    def __init__(self, status=200, text="", headers=None):
        self.status_code, self.text, self.headers = status, text, headers or {}


class FakeSite:
    """Answers each URL from a list of responses (the last one repeats). Records every request."""
    def __init__(self, robots=Resp(200, "User-agent: *\nAllow: /\n"), pages=None, default=Resp(200, "")):
        self.robots, self.pages, self.default, self.calls = robots, pages or {}, default, []

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, headers))
        if url.endswith("/robots.txt"):
            r = self.robots
        else:
            script = self.pages.get(url) or [self.default]
            r = script.pop(0) if len(script) > 1 else script[0]
        if isinstance(r, Exception):
            raise r
        return r


class Clock:
    def __init__(self):
        self.t, self.sleeps = 0.0, []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


def fetcher(site, **cfg):
    clock = Clock()
    base = dict(delay_min_s=30, delay_max_s=60, max_retries=2, backoff_s=60, retry_after_cap_s=300,
                max_consecutive_refusals=2, timeout_s=20, budget_s=900)
    base.update(cfg)
    f = PoliteFetcher(FetchConfig(**base), session=site, sleep=clock.sleep, clock=clock, now=lambda: NOW,
                      uniform=lambda lo, hi: (lo + hi) / 2)
    return f, clock


def tiles(n, start=0, price=565_000):
    one = ('<div class="js_resultTile"><a href="/for-sale/little-falls/roodepoort/gauteng/736/{i}">x</a>'
           '<span class="p24_description">2 Bedroom Apartment in Little Falls</span>'
           '<span class="p24_price" content="{p}">R</span></div>')
    return "<html>" + "".join(one.format(i=100000 + start + k, p=price) for k in range(n)) + "</html>"


# --- configuration ------------------------------------------------------------------------------------
def test_config_reads_env_and_refuses_impolite_settings():
    cfg = FetchConfig.from_env({"SCRAPE_DELAY_MIN_S": "5", "SCRAPE_DELAY_MAX_S": "9", "SCRAPE_RESPECT_ROBOTS": "0",
                                "SCRAPE_MAX_RETRIES": ""})
    assert (cfg.delay_min_s, cfg.delay_max_s, cfg.respect_robots, cfg.max_retries) == (5, 9, False, 2)
    assert FetchConfig.from_env({}) == FetchConfig()
    with pytest.raises(ValueError):
        FetchConfig.from_env({"SCRAPE_DELAY_MIN_S": "10", "SCRAPE_DELAY_MAX_S": "1"})
    with pytest.raises(ValueError):
        FetchConfig.from_env({"SCRAPE_MAX_CONSECUTIVE_REFUSALS": "0"})


def test_retry_after_reads_seconds_and_http_dates():
    assert retry_after_seconds("120", NOW) == 120
    assert retry_after_seconds("Mon, 14 Dec 2026 22:25:00 GMT", NOW) == 120
    assert retry_after_seconds("Mon, 14 Dec 2026 22:00:00 GMT", NOW) == 0  # already past
    assert retry_after_seconds("soon", NOW) is None and retry_after_seconds(None, NOW) is None


# --- robots.txt (RFC 9309) ----------------------------------------------------------------------------
@pytest.mark.parametrize("robots, allowed", [
    (Resp(200, "User-agent: *\nDisallow: /for-sale/advanced-search\n"), False),
    (Resp(200, "User-agent: *\nDisallow: /private\n"), True),
    (Resp(404), True),                      # unavailable: no restrictions
    (Resp(503), False),                     # unreachable: assume complete disallow
    (ConnectionError("down"), False),
])
def test_robots_rules(robots, allowed):
    import requests
    if isinstance(robots, Exception):
        robots = requests.ConnectionError("down")
    site = FakeSite(robots=robots)
    f, _ = fetcher(site)
    r = f.get(SEARCH + "&Page=1")
    assert (r.outcome == OK) is allowed and (r.outcome == DISALLOWED) is (not allowed)
    assert sum(1 for u, _ in site.calls if u.endswith("robots.txt")) == 1
    f.get(SEARCH + "&Page=2")
    assert sum(1 for u, _ in site.calls if u.endswith("robots.txt")) == 1, "robots.txt is read once per site"


def test_robots_names_the_rule_and_lists_disallowed_paths():
    from scraper.fetch import blocking_rule, disallowed_paths, robots_rules
    text = ("User-agent: OtherBot\nDisallow: /\n\n"
            "User-agent: *\nDisallow: /for-sale/advanced-search\nDisallow: /*?print=\nDisallow: /account$\n"
            "Allow: /for-sale/advanced-search/help\nCrawl-delay: 10\n")
    rules = robots_rules(text, USER_AGENT)
    assert disallowed_paths(rules) == ["/for-sale/advanced-search", "/*?print=", "/account$"]
    assert blocking_rule(rules, SEARCH) == "Disallow: /for-sale/advanced-search"
    assert blocking_rule(rules, SITE + "/for-sale/johannesburg/gauteng/100") == ""
    assert blocking_rule(rules, SITE + "/for-sale/advanced-search/help") == "", "longer Allow wins"
    assert blocking_rule(rules, SITE + "/x?print=1") == "Disallow: /*?print="
    assert blocking_rule(rules, SITE + "/account") == "Disallow: /account$"
    assert blocking_rule(rules, SITE + "/accounts") == ""
    own = robots_rules("User-agent: SecondStoryHomeDiscovery\nDisallow: /private\n\nUser-agent: *\nDisallow: /\n", USER_AGENT)
    assert disallowed_paths(own) == ["/private"], "a group naming our bot replaces the * group"


def test_requests_identify_the_bot_honestly():
    site = FakeSite()
    f, _ = fetcher(site)
    f.get(SEARCH)
    assert all(h["User-Agent"] == USER_AGENT for _, h in site.calls)
    assert "SecondStory" in USER_AGENT and "Mozilla" not in USER_AGENT


# --- pacing, retries, backoff -------------------------------------------------------------------------
def test_requests_are_paced_with_a_randomised_gap():
    site = FakeSite()
    f, clock = fetcher(site, respect_robots=False)
    f.get(SEARCH + "&Page=1")
    assert clock.sleeps == []                      # first request goes straight away
    f.get(SEARCH + "&Page=2")
    assert clock.sleeps == [45]                    # midpoint of 30-60 s


def test_503_then_success_backs_off_then_reads_the_page():
    site = FakeSite(pages={SEARCH: [Resp(503), Resp(200, "ok")]})
    f, clock = fetcher(site, respect_robots=False)
    r = f.get(SEARCH)
    assert (r.outcome, r.attempts, r.text) == (OK, 2, "ok")
    assert clock.sleeps == [60] and f.retries == 1


def test_retry_after_is_honoured_and_a_long_one_means_give_up():
    site = FakeSite(pages={SEARCH: [Resp(429, headers={"Retry-After": "7"}), Resp(200, "ok")]})
    f, clock = fetcher(site, respect_robots=False)
    assert f.get(SEARCH).outcome == OK and 7 in clock.sleeps

    site = FakeSite(pages={SEARCH: [Resp(503, headers={"Retry-After": "3600"})]})
    f, clock = fetcher(site, respect_robots=False)
    r = f.get(SEARCH)
    assert r.outcome == REFUSED and r.attempts == 1 and 3600 not in clock.sleeps
    assert "gave up" in r.note


def test_persistent_503_is_refused_after_exponential_backoff():
    site = FakeSite(pages={SEARCH: [Resp(503)]})
    f, clock = fetcher(site, respect_robots=False)
    r = f.get(SEARCH)
    assert (r.outcome, r.attempts, r.status) == (REFUSED, 3, 503)
    assert clock.sleeps == [60, 120]


def test_other_http_errors_are_not_retried_and_network_errors_are():
    import requests
    site = FakeSite(pages={SEARCH: [Resp(404)]})
    f, _ = fetcher(site, respect_robots=False)
    assert (f.get(SEARCH).outcome, f.requests) == (ERROR, 1)

    site = FakeSite(pages={SEARCH: [requests.ConnectionError("reset"), Resp(200, "ok")]})
    f, _ = fetcher(site, respect_robots=False)
    assert f.get(SEARCH).outcome == OK and f.retries == 1


# --- area list and rotation ---------------------------------------------------------------------------
def test_rotation_tiles_the_area_list_and_covers_every_area_every_ceil_n_over_k_days():
    seen = {}
    for d in range(6):                               # 59 areas, 10 a night: all covered in 6 nights
        for a in run_scrape.plan_pages(59, {}, today=date.fromordinal(739_000 + d)):
            seen.setdefault(a, d)
    assert sorted(seen) == list(range(1, 60))
    plan = run_scrape.plan_pages(59, {"SCRAPE_PAGES": "3", "SCRAPE_START_PAGE": "58"})
    assert plan == [58, 59, 1]
    assert run_scrape.plan_pages(2, {"SCRAPE_PAGES": "10"}, today=NOW.date()) in ([1, 2], [2, 1])
    with pytest.raises(ValueError):
        run_scrape.plan_pages(5, {"SCRAPE_START_PAGE": "9"})


def test_area_list_is_valid_robots_allowed_and_filtered(tmp_path):
    areas = run_scrape.load_areas()                  # the committed config/p24_areas.csv
    assert len(areas) == len(set(areas)) >= 1
    rules = robots_rules("User-agent: *\nDisallow: /for-sale/advanced-search\n", USER_AGENT)
    assert all(blocking_rule(rules, u) == "" for u in areas), "never list a page robots.txt disallows"
    assert all(u.endswith("?" + run_scrape.PRICE_FILTER) for u in areas)
    bad = tmp_path / "areas.csv"
    for body in ("area_path\n/for-sale/advanced-search/results\n", "area_path\n/for-sale/a/b/gauteng/1\n/for-sale/a/b/gauteng/1\n",
                 "area_path\n/for-sale/a/b/gauteng/1?x=1\n", "area_path\n"):
        bad.write_text(body)
        with pytest.raises(ValueError):
            run_scrape.load_areas(str(bad))


# --- the scrape loop: circuit breaker, robots stop, ledger --------------------------------------------
def page(n):
    return f"{SEARCH}&Page={n}"


def scrape(site, pages, **cfg):
    f, clock = fetcher(site, **cfg)
    run = L.RunLedger.start("property24", SEARCH, f.config.as_dict(), now=NOW)
    df = Property24Scraper(SEARCH, fetcher=f).scrape(pages, ledger=run)
    return df, run, clock


def test_breaker_stops_after_two_refusals_in_a_row_and_keeps_what_it_has():
    site = FakeSite(pages={page(1): [Resp(200, tiles(22))], page(2): [Resp(503)], page(3): [Resp(503)],
                           page(4): [Resp(200, tiles(5))]}, default=Resp(503))
    df, run, _ = scrape(site, [1, 2, 3, 4, 5], respect_robots=False)
    assert len(df) == 22
    assert [p.outcome for p in run.pages] == [OK, REFUSED, REFUSED, NOT_ATTEMPTED, NOT_ATTEMPTED]
    assert "refused in a row" in run.stop_reason
    assert not any(u == page(4) for u, _ in site.calls), "stopped asking after the breaker tripped"
    run.rows_unique = len(df)                 # the dedup stage (run_scrape) fills this in
    assert run.imbalances() == []


def test_a_refusal_between_successes_does_not_trip_the_breaker():
    site = FakeSite(pages={page(1): [Resp(503)], page(2): [Resp(200, tiles(3))], page(3): [Resp(503)]},
                    default=Resp(200, tiles(2, start=50)))
    df, run, _ = scrape(site, [1, 2, 3, 4], respect_robots=False)
    assert [p.outcome for p in run.pages] == [REFUSED, OK, REFUSED, OK] and run.stop_reason == ""


def test_robots_disallow_stops_the_whole_run():
    site = FakeSite(robots=Resp(200, "User-agent: *\nDisallow: /for-sale/\n"))
    df, run, _ = scrape(site, [1, 2, 3])
    assert df.empty and [p.outcome for p in run.pages] == [DISALLOWED, NOT_ATTEMPTED, NOT_ATTEMPTED]
    assert run.stop_reason.startswith("robots.txt") and run.imbalances() == []
    assert "Disallow: /for-sale/" in run.pages[0].note, "the refusal names the rule that applied"
    assert [u for u, _ in site.calls] == [SITE + "/robots.txt"], "no search page requested"


def test_budget_stops_new_pages():
    site = FakeSite(default=Resp(200, tiles(1)))
    df, run, _ = scrape(site, [1, 2, 3, 4], respect_robots=False, budget_s=40)   # page 2 starts at 45 s
    assert [p.outcome for p in run.pages] == [OK, OK, NOT_ATTEMPTED, NOT_ATTEMPTED]
    assert "budget" in run.stop_reason


def test_ledger_counts_parse_failures_and_catches_lost_rows():
    broken = '<div class="js_resultTile"><span>no link</span></div>'
    site = FakeSite(pages={page(1): [Resp(200, tiles(3)[:-7] + broken + "</html>")]})
    df, run, _ = scrape(site, [1], respect_robots=False)
    assert (run.tiles_seen, run.rows_parsed, run.rows_parse_failed) == (4, 3, 1)
    run.rows_unique, run.rows_duplicate = 3, 0
    assert run.imbalances() == []
    run.rows_unique = 2                       # a row went missing between parsing and dedup
    assert any(m.startswith("rows:") for m in run.imbalances())


# --- end to end: run_scrape.main writes data and a balanced ledger --------------------------------------
@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    return tmp_path


AREA_PATHS = ["/for-sale/fleurhof/roodepoort/gauteng/1645", "/for-sale/ferndale/randburg/gauteng/4406"]


def run_main(site, env=None, **cfg):
    f, _ = fetcher(site, respect_robots=False, **cfg)
    env = {"SCRAPE_PAGES": "2", "SCRAPE_START_PAGE": "1", **(env or {})}
    areas = "areas.csv"
    with open(areas, "w") as fh:
        fh.write("area_path\n" + "\n".join(AREA_PATHS) + "\n")
    return run_scrape.main(fetcher=f, env=env, areas_path=areas)


def search_page(n):
    """The n-th area page the run asks for, as the site sees the address."""
    return f"{SITE}{AREA_PATHS[n - 1]}?{run_scrape.PRICE_FILTER}"


def test_main_saves_snapshot_history_and_a_balanced_ledger_and_replays_without_duplicates(workdir):
    site = FakeSite(pages={search_page(1): [Resp(200, tiles(22))], search_page(2): [Resp(503)]})
    assert run_main(site) == 0
    runs = L.read()
    assert len(runs) == 1 and runs[0]["outcome"] == "saved" and runs[0]["balanced"]
    assert runs[0]["runner"] in ("github", "local")
    assert [p["url"] for p in runs[0]["pages"]] == [search_page(1), search_page(2)], "each page names its address"
    assert not any("advanced-search" in u for u, _ in site.calls)
    assert (runs[0]["rows_new"], runs[0]["rows_updated"], runs[0]["pages_ok"], runs[0]["pages_refused"]) == (22, 0, 1, 1)

    site = FakeSite(pages={search_page(1): [Resp(200, tiles(22))], search_page(2): [Resp(200, tiles(4, start=22))]})
    assert run_main(site) == 0
    second = L.read()[-1]
    assert (second["rows_new"], second["rows_updated"]) == (4, 22), "re-seen listings update, never duplicate"
    import pandas as pd
    hist = pd.read_csv("data/listing_history.csv")
    assert len(hist) == 26 and hist["listing_id"].is_unique
    assert _ledger_problems("data", datetime.now(timezone.utc)) == []   # main() stamps records with the real clock


def test_main_rejects_an_empty_scrape_keeps_old_data_and_still_records_the_run(workdir):
    site = FakeSite(default=Resp(503))
    assert run_main(site) == 1
    r = L.read()[-1]
    assert r["outcome"] == "rejected" and r["rows_unique"] == 0 and r["gate_problems"]
    assert not (workdir / "data" / "property24_listings.csv").exists()


def test_ledger_check_flags_bad_records(tmp_path):
    good = {"run_id": "a", "started_at": "2026-12-14T22:23:00Z", "outcome": "saved", "balanced": True}
    lines = [good, dict(good), {**good, "run_id": "b", "balanced": False},
             {**good, "run_id": "c", "started_at": "2030-01-01T00:00:00Z"}, {**good, "run_id": "d", "outcome": "?"}]
    (tmp_path / "scrape_runs.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\nnot json\n")
    msgs = " | ".join(_ledger_problems(str(tmp_path), NOW))
    for want in ("appears twice", "does not balance", "not a past timestamp", "outcome '?'", "not JSON"):
        assert want in msgs


# --- the BigQuery schema stays in step with the code ----------------------------------------------------
BQ_TYPES = {"STRING": str, "INTEGER": int, "FLOAT": (int, float), "BOOLEAN": bool, "TIMESTAMP": str, "JSON": dict}


def test_ledger_record_matches_the_bigquery_schema(workdir):
    schema = json.load(open(run_scrape.os.path.join(run_scrape.os.path.dirname(run_scrape.__file__),
                                                    "schemas", "scrape_runs.bq.json")))
    site = FakeSite(pages={search_page(1): [Resp(200, tiles(22))], search_page(2): [Resp(503)]})
    run_main(site)
    rec = L.read()[-1]
    assert {f["name"] for f in schema} == set(rec), "schema and ledger record have the same top-level fields"

    def check(fields, row):
        for f in fields:
            v = row.get(f["name"])
            if v is None:
                assert f["mode"] != "REQUIRED", f["name"]
                continue
            items = v if f["mode"] == "REPEATED" else [v]
            for item in items:
                if f["type"] == "RECORD":
                    assert {g["name"] for g in f["fields"]} == set(item)
                    check(f["fields"], item)
                else:
                    assert isinstance(item, BQ_TYPES[f["type"]]), f["name"]
    check(schema, rec)


def test_runner_label_for_the_ledger():
    assert run_scrape.runner({"SCRAPE_RUNNER": "container"}) == "container"
    assert run_scrape.runner({"GITHUB_ACTIONS": "true"}) == "github"
    assert run_scrape.runner({}) == "local"
