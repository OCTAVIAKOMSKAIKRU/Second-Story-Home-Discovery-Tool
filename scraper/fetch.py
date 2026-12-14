"""Polite fetching for listing sources: paced, honest, and accountable.

Why: on 13-14 Dec 2026 Property24 answered page 1 and then refused pages 2-5 (HTTP 503) when we asked
about once a second from GitHub's servers. That pattern points to a burst limit. This module asks slowly,
backs off when told to, stops when refused repeatedly, and honours robots.txt. It never disguises the bot:
the User-Agent says who we are (docs/DATA_SOURCING.md). If a site still refuses, we ask it; we do not evade.

Every setting comes from the environment (FetchConfig.from_env), so the same code runs unchanged in GitHub
Actions today and as a Cloud Run job later, configured per deployment rather than per code change.
Time, sleep and randomness are injected so tests run instantly and deterministically.
"""
import email.utils
import logging
import os
import random
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from urllib import robotparser
from urllib.parse import urlsplit

import requests

log = logging.getLogger("scrape")

USER_AGENT = "SecondStoryHomeDiscovery/0.4 (research prototype; low-rate, cached)"
RETRY_STATUSES = frozenset({429, 503})  # "slow down" and "not now": worth one more polite try

# Outcomes of one page request. Every planned page ends in exactly one, which is what lets the run ledger balance.
OK, REFUSED, ERROR, DISALLOWED, NOT_ATTEMPTED = "ok", "refused", "error", "disallowed", "not_attempted"


def _env(env, name, default, cast):
    raw = env.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    if cast is bool:
        return str(raw).strip().lower() in {"1", "true", "yes", "on"}
    return cast(raw)


@dataclass(frozen=True)
class FetchConfig:
    delay_min_s: float = 30.0            # pause between requests, randomised in [min, max]
    delay_max_s: float = 60.0
    max_retries: int = 2                 # extra tries per page after a 429/503/network error
    backoff_s: float = 60.0              # first wait when the server gives no Retry-After; doubles each retry
    retry_after_cap_s: float = 300.0     # a longer Retry-After means "not today": give up the page, do not sleep
    max_consecutive_refusals: int = 2    # circuit breaker: stop the run after this many failed pages in a row
    timeout_s: float = 20.0
    budget_s: float = 900.0              # no new page is started after this much run time
    respect_robots: bool = True

    PREFIX = "SCRAPE_"

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        p, d = cls.PREFIX, cls()
        cfg = cls(
            delay_min_s=_env(env, p + "DELAY_MIN_S", d.delay_min_s, float),
            delay_max_s=_env(env, p + "DELAY_MAX_S", d.delay_max_s, float),
            max_retries=_env(env, p + "MAX_RETRIES", d.max_retries, int),
            backoff_s=_env(env, p + "BACKOFF_S", d.backoff_s, float),
            retry_after_cap_s=_env(env, p + "RETRY_AFTER_CAP_S", d.retry_after_cap_s, float),
            max_consecutive_refusals=_env(env, p + "MAX_CONSECUTIVE_REFUSALS", d.max_consecutive_refusals, int),
            timeout_s=_env(env, p + "TIMEOUT_S", d.timeout_s, float),
            budget_s=_env(env, p + "BUDGET_S", d.budget_s, float),
            respect_robots=_env(env, p + "RESPECT_ROBOTS", d.respect_robots, bool),
        )
        cfg.check()
        return cfg

    def check(self):
        """Refuse settings that would make us impolite or never finish."""
        problems = []
        if not 0 <= self.delay_min_s <= self.delay_max_s:
            problems.append("need 0 <= delay_min_s <= delay_max_s")
        if self.max_retries < 0 or self.max_consecutive_refusals < 1:
            problems.append("need max_retries >= 0 and max_consecutive_refusals >= 1")
        if min(self.backoff_s, self.retry_after_cap_s, self.timeout_s, self.budget_s) <= 0:
            problems.append("backoff, retry-after cap, timeout and budget must be positive")
        if problems:
            raise ValueError("invalid scrape config: " + "; ".join(problems))

    def as_dict(self):
        return asdict(self)


@dataclass
class FetchResult:
    url: str
    outcome: str            # OK, REFUSED, ERROR or DISALLOWED
    status: int | None      # last HTTP status; None for a network error or a robots refusal
    attempts: int
    waited_s: float         # pacing + backoff time spent on this page
    text: str | None = None
    note: str = ""


def retry_after_seconds(value, now):
    """Seconds a Retry-After header asks for (delta-seconds or HTTP-date), or None if absent/unreadable."""
    if value is None:
        return None
    value = str(value).strip()
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - now).total_seconds())


def robots_rules(text, useragent):
    """(allow, path) rules from the robots.txt group(s) that apply to `useragent`, per RFC 9309 section 2.2.1:
    the group naming our product token (case-insensitive), else the "*" group.

    Used only to *explain* a decision (which rule, which paths); the decision itself is urllib.robotparser's
    can_fetch. Written out rather than read from RobotFileParser's internals, which differ between Python 3.11
    and 3.13 (found 14 Dec 2026)."""
    token = useragent.split("/")[0].strip().lower()
    groups, cur, reading_agents = [], None, False
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (x.strip() for x in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if not reading_agents:
                cur = {"agents": [], "rules": []}
                groups.append(cur)
                reading_agents = True
            cur["agents"].append(value.lower())
        else:
            reading_agents = False
            if key in ("allow", "disallow") and cur is not None and value:
                cur["rules"].append((key == "allow", value))
    mine = [g for g in groups if token in g["agents"]] or [g for g in groups if "*" in g["agents"]]
    return [r for g in mine for r in g["rules"]]


def _pattern(path):
    """A robots path as a regex: '*' matches anything, a trailing '$' anchors the end (RFC 9309 2.2.3)."""
    anchored = path.endswith("$")
    body = re.escape(path[:-1] if anchored else path).replace(r"\*", ".*")
    return re.compile(body + ("$" if anchored else ""))


def blocking_rule(rules, url):
    """The rule that disallows `url` under RFC 9309's longest-match rule (allow wins a tie), e.g.
    "Disallow: /for-sale/advanced-search", or "" when the URL is allowed."""
    parts = urlsplit(url)
    target = (parts.path or "/") + ("?" + parts.query if parts.query else "")
    matches = [(len(path), allow, path) for allow, path in rules if _pattern(path).match(target)]
    if not matches:
        return ""
    _, allow, path = max(matches, key=lambda m: (m[0], m[1]))
    return "" if allow else f"Disallow: {path}"


def disallowed_paths(rules):
    return [path for allow, path in rules if not allow]


class PoliteFetcher:
    def __init__(self, config=None, session=None, sleep=time.sleep, clock=time.monotonic,
                 now=lambda: datetime.now(timezone.utc), uniform=random.uniform):
        self.config = config or FetchConfig()
        self.session = session or requests.Session()
        self.headers = {"User-Agent": USER_AGENT}
        self._sleep, self._clock, self._now, self._uniform = sleep, clock, now, uniform
        self._started = clock()
        self._last_request = None
        self._robots = {}
        self.requests = 0
        self.retries = 0
        self.waited_s = 0.0

    # --- time -------------------------------------------------------------------------------------------
    def elapsed_s(self):
        return self._clock() - self._started

    def over_budget(self):
        return self.elapsed_s() >= self.config.budget_s

    def _wait(self, seconds):
        if seconds > 0:
            self._sleep(seconds)
            self.waited_s += seconds
        return max(0.0, seconds)

    def _pace(self):
        """Keep a randomised gap since the previous request; the first request goes straight away."""
        if self._last_request is None:
            return 0.0
        gap = self._uniform(self.config.delay_min_s, self.config.delay_max_s)
        return self._wait(gap - (self._clock() - self._last_request))

    # --- robots.txt (RFC 9309) ----------------------------------------------------------------------------
    def _robots_for(self, url):
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin in self._robots:
            return self._robots[origin]
        rp, rules = robotparser.RobotFileParser(), []
        try:
            resp = self.session.get(origin + "/robots.txt", headers=self.headers, timeout=self.config.timeout_s)
            self.requests += 1
            self._last_request = self._clock()
            status = resp.status_code
        except requests.RequestException as exc:
            status, resp = None, None
            log.warning("robots.txt for %s unreachable: %s", origin, exc)
        if status == 200:
            rp.parse(resp.text.splitlines())
            rules = robots_rules(resp.text, USER_AGENT)
            note = "robots.txt read"
            log.info("%s/robots.txt disallows for this bot: %s", origin, disallowed_paths(rules) or "nothing")
        elif status is not None and 400 <= status < 500:
            rp.allow_all = True           # RFC 9309 2.3.1.3: "unavailable" -> no restrictions
            note = f"robots.txt HTTP {status}: no restrictions"
        else:
            rp.disallow_all = True        # RFC 9309 2.3.1.4: "unreachable" (5xx/network) -> assume full disallow
            note = f"robots.txt unreachable ({status or 'network error'}): treated as disallow-all"
        log.info("%s: %s", origin, note)
        self._robots[origin] = (rp, note, rules)
        return self._robots[origin]

    def allowed(self, url):
        if not self.config.respect_robots:
            return True, "robots.txt not checked (SCRAPE_RESPECT_ROBOTS=0)"
        rp, note, rules = self._robots_for(url)
        ok = rp.can_fetch(USER_AGENT, url)
        if not ok:
            rule = blocking_rule(rules, url)
            note = f"{note}; {rule or 'disallowed'} applies to this URL"
        return ok, note

    # --- one page ---------------------------------------------------------------------------------------
    def get(self, url):
        ok, robots_note = self.allowed(url)
        if not ok:
            return FetchResult(url, DISALLOWED, None, 0, 0.0, note=robots_note)
        waited, status, note = 0.0, None, ""
        for attempt in range(self.config.max_retries + 1):
            waited += self._pace()
            self.requests += 1
            if attempt:
                self.retries += 1
            self._last_request = self._clock()
            try:
                resp = self.session.get(url, headers=self.headers, timeout=self.config.timeout_s)
                status = resp.status_code
            except requests.RequestException as exc:
                resp, status, note = None, None, f"{type(exc).__name__}"
            if status == 200:
                return FetchResult(url, OK, 200, attempt + 1, waited, text=resp.text)
            if status is not None and status not in RETRY_STATUSES:
                return FetchResult(url, ERROR, status, attempt + 1, waited, note=f"HTTP {status}, not retried")
            if attempt == self.config.max_retries:
                break
            asked = retry_after_seconds(resp.headers.get("Retry-After"), self._now()) if resp is not None else None
            backoff = asked if asked is not None else self.config.backoff_s * (2 ** attempt)
            if backoff > self.config.retry_after_cap_s:
                note = f"server asked to wait {backoff:.0f} s (cap {self.config.retry_after_cap_s:.0f} s): gave up"
                break
            log.info("page refused (%s); waiting %.0f s before retry %d", status or note, backoff, attempt + 1)
            waited += self._wait(backoff)
        return FetchResult(url, REFUSED, status, attempt + 1, waited, note=note or f"HTTP {status}")
