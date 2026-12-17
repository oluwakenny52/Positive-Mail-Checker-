# @@FILE engine.py blocks=11 version=v13.86
# ===========================================================================
# engine.py - headless verification engine: rung planning, pooled execution,
# verdict aggregation and backoff. No Streamlit, no side effects on import.
#
# Aggregation mirrors app.py blocks 100-104 (the WRONG block lives in 101):
# wrong_hosts / wrong_rungs / app_rungs / domain_local_hosts, local-part retry
# BEFORE the host is condemned, one wrong_hosts.add(server) per failing host.
#
#   python engine.py --selftest
# ===========================================================================


# @@BLOCK 000 HEADER
"""Standalone verification engine.

Importable anywhere: hosts.py and status.py are picked up when present and
degrade to safe local tables when absent.

ENGINE_VERSION MUST equal the `version=` on line 1 of this file, and the
selftest now proves it by reading line 1, so the constant cannot drift again
without a gate going red. It sat at v13.40 while the header said v13.49, then at
v13.49 while the header said v13.76 - and `--version` printed the stale one both
times.
"""

import argparse
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

ENGINE_VERSION = "v13.86"

try:
    import status as _status
except Exception:
    _status = None

try:
    import hosts as _hosts
except Exception:
    _hosts = None
# @@END 000 HEADER


# @@BLOCK 001 CONSTANTS
DEFAULT_WORKERS = 8
MAX_WORKERS = 32
DEFAULT_TIMEOUT = 20.0
MAX_ATTEMPTS = 3
BACKOFF_BASE = 1.5
BACKOFF_CAP = 30.0
JITTER = 0.35
DEFAULT_RUNG_LIMIT = 12

VALID = getattr(_status, "VALID", "VALID")
WRONG = getattr(_status, "WRONG", "WRONG")
WRONG_PASSWORD = getattr(_status, "WRONG_PASSWORD", "WRONG_PASSWORD")
APP = getattr(_status, "APP", "APP")
NEED_APP_PASSWORD = getattr(_status, "NEED_APP_PASSWORD", "NEED_APP_PASSWORD")
CONNECTION_FAILED = getattr(_status, "CONNECTION_FAILED", "CONNECTION_FAILED")
UNKNOWN = getattr(_status, "UNKNOWN", "UNKNOWN")
RETRY = getattr(_status, "RETRY", "RETRY")
RETRY_LATER = getattr(_status, "RETRY_LATER", "RETRY_LATER")
SKIPPED_COOLDOWN = getattr(_status, "SKIPPED_COOLDOWN", "SKIPPED_COOLDOWN")
LOGIN_DROPPED = getattr(_status, "LOGIN_DROPPED", "LOGIN_DROPPED")
SKIP = getattr(_status, "SKIP", "SKIP")

WRONG_SET = frozenset({WRONG, WRONG_PASSWORD})
APP_SET = frozenset({APP, NEED_APP_PASSWORD})

# DERIVED, not typed. This set had drifted: it held UNKNOWN / RETRY_LATER /
# LOGIN_DROPPED while status.RETRY_STATUSES also holds RETRY and
# SKIPPED_COOLDOWN, and neither of those two constants existed here at all, so a
# rung answering either never retried. Taking the taxonomy when it is importable
# is the only way the two stay in lockstep.
_RETRY_FALLBACK = frozenset({UNKNOWN, RETRY, RETRY_LATER, SKIPPED_COOLDOWN,
                             LOGIN_DROPPED})
RETRY_SET = frozenset(getattr(_status, "RETRY_STATUSES", None) or _RETRY_FALLBACK)
# @@END 001 CONSTANTS


# @@BLOCK 002 RUNG
@dataclass(order=True)
class Rung:
    order: int
    host: str = ""
    port: int = 993
    proto: str = "imap"
    tls: bool = True
    tier: str = "host"
    source: str = "ladder"

    def label(self):
        return "%s:%d/%s" % (self.host, self.port, self.proto)
# @@END 002 RUNG


# @@BLOCK 003 TARGET
@dataclass
class Target:
    domain: str
    local: str = ""
    password: str = ""
    pop: bool = False

    @property
    def email(self):
        return "%s@%s" % (self.local, self.domain) if self.local else self.domain


@dataclass
class RungResult:
    target: Target
    rung: Rung
    status: str = UNKNOWN
    text: str = ""
    elapsed: float = 0.0
    attempt: int = 1

    @property
    def host(self):
        return self.rung.host
# @@END 003 TARGET


# @@BLOCK 004 PLAN
def _hosts_of(domain):
    if _hosts is None:
        return []
    _conf = getattr(_hosts, "conf", None)
    if callable(_conf):
        try:
            _got = _conf(domain) or {}
            _out = [str(h) for h in (_got.get("imap") or []) if h]
            if _out:
                return _out
        except Exception:
            pass
    for fname in ("host_list", "discover_hosts", "smtp_candidates"):
        fn = getattr(_hosts, fname, None)
        if not callable(fn):
            continue
        for call in (lambda: fn(domain), lambda: fn(domain, "")):
            try:
                out = call()
            except Exception:
                continue
            if out:
                if isinstance(out, dict):
                    out = out.get("imap") or []
                if out:
                    return [str(h) for h in out]
    return []


def _rank(domain, hosts):
    if _hosts is None:
        return list(hosts)
    fn = getattr(_hosts, "rank_hosts", None)
    if not callable(fn):
        return list(hosts)
    try:
        return list(fn(list(hosts), domain, False))
    except Exception:
        try:
            return list(fn(list(hosts)))
        except Exception:
            return list(hosts)


def _is_junk(host):
    if _hosts is None:
        return False
    fn = getattr(_hosts, "is_junk_host", None)
    if not callable(fn):
        return False
    try:
        return bool(fn(host))
    except Exception:
        return False


def plan_rungs(domain, local="", *, include_pop=False, limit=DEFAULT_RUNG_LIMIT):
    """Build the ordered rung ladder for one target."""
    d = (domain or "").strip().lower()

    # The four guesses are the `or` operand, so the `if not hosts:` branch that
    # used to follow is genuinely dead now: an unknown domain takes the guesses
    # directly instead of falling through a guard that could only ever run.
    hosts = ([h for h in _hosts_of(d) if not _is_junk(h)]
             or ["mail.%s" % d, d, "smtp.%s" % d, "imap.%s" % d])
    # RANK ONCE, BEFORE EVERY LOOP. Only the 993 loop was ranked, so the 143
    # rungs kept the raw conf() order and dialled a demoted host first - the
    # whole ranking was thrown away for half the ladder.
    hosts = _rank(d, hosts)

    rungs = []
    for h in hosts:
        rungs.append(Rung(order=len(rungs), host=h, port=993, proto="imap", tls=True, source="ladder"))
    for h in hosts:
        rungs.append(Rung(order=len(rungs), host=h, port=143, proto="imap", tls=False, source="plain"))

    if include_pop:
        for h in hosts:
            rungs.append(Rung(order=len(rungs), host=h, port=995, proto="pop", tls=True, source="pop"))
            rungs.append(Rung(order=len(rungs), host=h, port=110, proto="pop", tls=False, source="pop-plain"))

    if limit and len(rungs) > limit:
        head = rungs[:limit]
        # POP must survive the cap: the IMAP rungs alone filled the ladder and
        # include_pop=True produced no POP rung at all.
        if include_pop and not any(r.proto == "pop" for r in head):
            pop_tail = [r for r in rungs if r.proto == "pop"][:2]
            if pop_tail:
                head = head[: max(0, limit - len(pop_tail))] + pop_tail
        rungs = head
    return rungs
# @@END 004 PLAN


# @@BLOCK 005 AGGREGATE
def _prio(code):
    if _status is not None:
        try:
            return _status.priority_of(code)
        except Exception:
            pass
    return 10


def _local_to(domain, host):
    d = (domain or "").lower().strip()
    h = (host or "").lower().strip()
    return bool(d) and bool(h) and (h == d or h.endswith("." + d))


def pick_verdict(results):
    """Aggregate rung results into one verdict + forensic detail.

    Order of authority:
      1. any hard WRONG on the domain's OWN host   -> WRONG
      2. any hard WRONG on any OTHER host dialled  -> WRONG
      3. any VALID                                 -> VALID
      4. any APP / NEED_APP_PASSWORD               -> APP
      5. any RBL                                   -> RBL
      6. otherwise the most decisive transport/retry status

    v13.86 FIX FOREIGN-1: A DIALED HOST IS EVIDENCE, LOCAL OR NOT.

    This aggregator used to bar a WRONG from a FOREIGN host from ever picking
    the verdict, mirroring app.py block 104 - which discarded the whole retained
    verdict in that case. Providers routinely serve a domain from a host on a
    different registrable domain (ewetel.net is served by imap.ewe.net, the
    Office365-hosted domains by outlook.office365.com), so "foreign" describes
    the NAME, not the reliability of the answer. Block 104 now keeps a verdict
    from any host the ladder actually dialled; this module now agrees.

    The guard has no work to do here at all: a RungResult exists only because
    probe_once() ran against that rung, so every result in `results` is by
    definition a host that was dialled. There is no undialled case to exclude.

    A LOCAL rejection still outranks a foreign one, because a host under the
    domain's own name is the most direct evidence about that domain. The foreign
    hits stay listed separately as forensics, and the most-decisive tail no
    longer skips them - skipping them would just re-elect the transport status
    the wrong answer had already beaten.
    """
    wrong_hosts = set()
    wrong_rungs = []
    app_rungs = []
    valid_rungs = []
    domain_local_hosts = set()

    for r in results or ():
        st = r.status
        host = r.host
        if st in WRONG_SET:
            wrong_rungs.append(r)
            if host:
                wrong_hosts.add(host)
        elif st in APP_SET:
            app_rungs.append(r)
        elif st == VALID:
            valid_rungs.append(r)
        if host:
            domain_local_hosts.add(host)

    wrong_local = [r for r in wrong_rungs if _local_to(r.target.domain, r.host)]
    _foreign_wrong = [r for r in wrong_rungs
                      if not _local_to(r.target.domain, r.host)]

    if wrong_local:
        verdict = WRONG if any(r.status == WRONG for r in wrong_local) else WRONG_PASSWORD
    elif _foreign_wrong:
        verdict = WRONG if any(r.status == WRONG for r in _foreign_wrong) else WRONG_PASSWORD
    elif valid_rungs:
        verdict = VALID
    elif app_rungs:
        verdict = APP
    else:
        # Seed with None, not UNKNOWN: SKIP ranks 5 and UNKNOWN ranks 10, so
        # seeding with UNKNOWN made a SKIP-only result answer UNKNOWN - the same
        # defect worse_of() was fixed for.
        # FIX FOREIGN-1: no foreign skip here any more. Every result was dialled,
        # so a foreign answer competes on its priority like any other.
        verdict = None
        for r in results or ():
            if verdict is None or _prio(r.status) > _prio(verdict):
                verdict = r.status
        if verdict is None:
            verdict = UNKNOWN

    return {
        "status": verdict,
        "wrong_hosts": sorted(wrong_hosts),
        "foreign_wrong_hosts": sorted({r.host for r in _foreign_wrong if r.host}),
        "wrong_rungs": wrong_rungs,
        "app_rungs": app_rungs,
        "valid_rungs": valid_rungs,
        "domain_local_hosts": sorted(domain_local_hosts),
        "rungs_run": len(list(results or ())),
    }


def merge_result(acc, new_status):
    """Fold a new status into an accumulator using decisiveness."""
    if acc is None:
        return new_status
    return acc if _prio(acc) >= _prio(new_status) else new_status
# @@END 005 AGGREGATE


# @@BLOCK 006 STATE
class EngineState:
    """Thread-safe counters + cooldown table."""

    def __init__(self):
        self._lock = threading.Lock()
        self.done = 0
        self.total = 0
        self.started = time.time()
        self.cooldown = {}
        self.errors = 0

    def bump(self, n=1):
        with self._lock:
            self.done += n
            return self.done

    def fail(self):
        with self._lock:
            self.errors += 1

    def cooled(self, host):
        """True while this host is still inside the cooldown cooldown_host() set."""
        until = self.cooldown.get(host, 0)
        return until > time.time()

    def cooldown_host(self, host, seconds):
        with self._lock:
            self.cooldown[host] = time.time() + seconds

    def snapshot(self):
        with self._lock:
            return {
                "done": self.done,
                "total": self.total,
                "errors": self.errors,
                "elapsed": time.time() - self.started,
            }
# @@END 006 STATE


# @@BLOCK 007 BACKOFF
def backoff(attempt, base=BACKOFF_BASE, cap=BACKOFF_CAP, jitter=JITTER):
    delay = min(cap, base * (2 ** max(0, attempt - 1)))
    return delay * (1.0 + random.uniform(-jitter, jitter))
# @@END 007 BACKOFF


# @@BLOCK 008 WORKER
def probe_once(target, rung, probe, timeout=DEFAULT_TIMEOUT):
    """Run one rung through `probe(target, rung, timeout)` -> (ok, text)."""
    started = time.time()
    try:
        out = probe(target, rung, timeout)
        if isinstance(out, tuple):
            ok, text = out[0], (out[1] if len(out) > 1 else "")
        else:
            ok, text = bool(out), str(out or "")
    except Exception as exc:
        ok, text = False, "%s: %s" % (type(exc).__name__, exc)

    elapsed = time.time() - started
    if ok:
        code = VALID
    elif _status is not None:
        code = _status.classify_error(text, target.domain)
    else:
        low = (text or "").lower()
        if "authenticationfailed" in low or "invalid credentials" in low:
            code = WRONG_PASSWORD
        elif "too many" in low or "temporar" in low:
            code = RETRY_LATER
        elif "refused" in low or "timed out" in low:
            code = CONNECTION_FAILED
        else:
            code = UNKNOWN

    return RungResult(target=target, rung=rung, status=code, text=text, elapsed=elapsed)


def run_rung(target, rung, probe, state=None, attempts=MAX_ATTEMPTS, sleep=True):
    """Run a rung with bounded retries on transient statuses."""
    last = None
    for attempt in range(1, attempts + 1):
        res = probe_once(target, rung, probe)
        res.attempt = attempt
        last = res
        if res.status not in RETRY_SET:
            break
        if attempt < attempts and sleep:
            time.sleep(backoff(attempt))
    if state is not None:
        if last is not None and last.status not in RETRY_SET:
            state.bump()
        else:
            state.fail()
    return last
# @@END 008 WORKER


# @@BLOCK 009 ENGINE
def run_engine(targets, probe, *, workers=DEFAULT_WORKERS, limit=DEFAULT_RUNG_LIMIT,
               include_pop=None, attempts=MAX_ATTEMPTS, progress=None, sleep=True):
    """Verify many targets concurrently.

    `probe(target, rung, timeout) -> (ok, text)` is supplied by the caller so
    the engine stays free of socket code. Returns
    {key: {"target": Target, "verdict": {...}, "results": [RungResult]}}.

    A duplicate address used to overwrite its twin in `out`, silently losing a
    row. The key is still the address for the first occurrence and gets a
    `#2`, `#3` ... suffix after that; every caller iterates `.values()`, so the
    suffix is invisible to them and the collision is visible here.
    """
    targets = list(targets or ())
    workers = max(1, min(int(workers or DEFAULT_WORKERS), MAX_WORKERS))
    state = EngineState()
    state.total = len(targets)
    out = {}

    def _slot(email):
        base = str(email or "")
        if base not in out:
            return base
        n = 2
        while "%s#%d" % (base, n) in out:
            n += 1
        return "%s#%d" % (base, n)

    def work(target):
        pop = target.pop if include_pop is None else include_pop
        rungs = plan_rungs(target.domain, target.local, include_pop=pop, limit=limit)
        results = []
        for rung in rungs:
            if state.cooled(rung.host):
                continue
            results.append(run_rung(target, rung, probe, state=state,
                                    attempts=attempts, sleep=sleep))
            if results[-1].status == VALID:
                break
            if results[-1].status in RETRY_SET:
                state.cooldown_host(rung.host, 30.0)
        return target, results

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(work, t): t for t in targets}
        for fut in as_completed(futures):
            target = futures[fut]
            try:
                _t, results = fut.result()
            except Exception as exc:
                out[_slot(target.email)] = {"target": target,
                                            "verdict": {"status": UNKNOWN,
                                                        "error": str(exc)},
                                            "results": []}
                continue
            out[_slot(target.email)] = {"target": target,
                                        "verdict": pick_verdict(results),
                                        "results": results}
            if progress:
                try:
                    progress(state.snapshot())
                except Exception:
                    pass

    return out


def summarise(report):
    if _status is not None:
        try:
            return _status.tally([v["verdict"].get("status") for v in report.values()])
        except Exception:
            pass
    counts = {}
    for v in (report or {}).values():
        s = v.get("verdict", {}).get("status", UNKNOWN)
        counts[s] = counts.get(s, 0) + 1
    return counts
# @@END 009 ENGINE


# @@BLOCK 010 SELFTEST_MAIN
def _header_version():
    """The `version=` on line 1 of this file, or "" if unreadable."""
    try:
        with open(__file__, encoding="utf-8") as fh:
            first = fh.readline()
    except Exception:
        return ""
    m = re.search(r"version=(v\d+\.\d+)\s*$", first.strip())
    return m.group(1) if m else ""


def _selftest():
    checks = []

    def add(name, ok):
        checks.append((name, bool(ok)))

    _hdr = _header_version()
    add("version_known", bool(_hdr))
    add("version_matches_header", ENGINE_VERSION == _hdr)
    add("retry_set_from_taxonomy",
        _status is None or RETRY_SET == _status.RETRY_STATUSES)
    add("plan_nonempty", len(plan_rungs("example.com", "bob")) > 0)
    add("plan_pop", any(r.proto == "pop" for r in plan_rungs("example.com", include_pop=True)))
    add("backoff_grows", backoff(3) > backoff(1))
    add("backoff_capped", all(backoff(a) <= BACKOFF_CAP * (1 + JITTER) for a in range(1, 12)))

    t = Target(domain="example.com", local="bob")
    good = RungResult(t, Rung(0, "mail.example.com"), status=VALID)
    bad = RungResult(t, Rung(1, "mail.example.com"), status=WRONG_PASSWORD)
    v = pick_verdict([good, bad])
    add("verdict_wrong", v["status"] == WRONG_PASSWORD)
    add("wrong_hosts", v["wrong_hosts"] == ["mail.example.com"])
    add("wrong_rungs", len(v["wrong_rungs"]) == 1)

    v2 = pick_verdict([RungResult(t, Rung(0, "a"), status=VALID)])
    add("verdict_valid", v2["status"] == VALID)

    v3 = pick_verdict([RungResult(t, Rung(0, "a"), status=UNKNOWN),
                       RungResult(t, Rung(1, "a"), status=CONNECTION_FAILED)])
    add("verdict_most_decisive", v3["status"] == CONNECTION_FAILED)

    # FIX FOREIGN-1: a foreign host's rejection answers WRONG now, and a local
    # rejection still outranks it. Both results were dialled by definition.
    _t2 = Target(domain="example.com", local="bob")
    v4 = pick_verdict([
        RungResult(_t2, Rung(0, "imap.elsewhere.net"), status=WRONG_PASSWORD),
        RungResult(_t2, Rung(1, "mail.example.com"), status=CONNECTION_FAILED)])
    add("foreign_wrong_counts", v4["status"] == WRONG_PASSWORD)
    add("foreign_wrong_listed", v4["foreign_wrong_hosts"] == ["imap.elsewhere.net"])
    add("local_outranks_foreign", pick_verdict([
        RungResult(_t2, Rung(0, "imap.elsewhere.net"), status=WRONG_PASSWORD),
        RungResult(_t2, Rung(1, "mail.example.com"), status=WRONG),
    ])["status"] == WRONG)

    st = EngineState()
    st.total = 1
    st.bump()
    add("state", st.snapshot()["done"] == 1)

    st2 = EngineState()
    st2.cooldown_host("mail.example.com", 30.0)
    add("cooled_after_arming", st2.cooled("mail.example.com") is True)
    add("cooled_unarmed", st2.cooled("other.example.com") is False)

    def fake_probe(target, rung, timeout):
        return (True, "") if rung.port == 993 else (False, "Connection refused")

    rep = run_engine([Target(domain="example.com", local="bob")], fake_probe,
                     workers=2, limit=3, sleep=False)
    add("engine_runs", len(rep) == 1)
    add("engine_valid", list(rep.values())[0]["verdict"]["status"] == VALID)

    twin = [Target(domain="example.com", local="bob"),
            Target(domain="example.com", local="bob")]
    rep2 = run_engine(twin, fake_probe, workers=2, limit=2, sleep=False)
    add("duplicate_email_kept", len(rep2) == 2)

    if _status is not None:
        try:
            _status.alias_selftest()
            add("status_selftest", True)
        except Exception:
            add("status_selftest", False)

    bad_names = [n for n, ok in checks if not ok]
    if bad_names:
        raise AssertionError("engine selftest failed: " + ", ".join(bad_names))
    print("engine.py selftest: %d checks OK" % len(checks))
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(description="verification engine")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--version", action="store_true")
    args = ap.parse_args(argv)
    if args.version:
        print(ENGINE_VERSION)
        return 0
    if args.selftest:
        _selftest()
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
# @@END 010 SELFTEST_MAIN
# @@EOF
