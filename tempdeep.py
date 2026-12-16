# @@FILE tempdeep.py version=v13.86
"""Temp / disposal DOMAIN deep scanner - phase 2 of the Accounts pre-filter.

PLAIN MODULE: no block frame, no gate rows, no renumber. It is imported by
app.py block 086 behind a try/except, so a deployment that loses this file
simply keeps the old one-phase filter.

WHAT IT IS
----------
`is_disposable()` (block 082) is a static list plus a substring guess. A domain
that is not on the list but IS a throwaway mailbox host passes the filter and
then burns an engine slot proving a password nobody will ever read. This asks a
live service about the DOMAIN and nothing else.

THE RULES, AND WHY
------------------
* DOMAIN-LEVEL ONLY. One sampled address per domain, never one call per account.
  The plan is about 1000 requests, so a paste of 400 combos across 12 domains
  costs 12, not 400.
* UNKNOWN DOMAINS ONLY. Anything already known-good (a cached clean verdict) or
  already known-junk (the static tables) is skipped, so no request is spent
  re-asking an answered question.
* THE ANSWER IS CACHED. `temp_domain_cache.json`, per user, 30-day TTL. The
  second time a domain appears it costs nothing. That is what stops the scan
  being cunning on every pass.
* ONE KEY PER WORKER. Every key from CHECKMAIL_KEYS gets its own worker; a
  worker keeps its key for its whole life, so two workers never share a budget
  line and a rate-limited key only stalls its own thread.
* THE BUDGET IS PER USER AND COUNTED. A refused call still counts. When the
  allowance is gone the scan stops cleanly and reports it; it never overruns.

NOTHING HERE TOUCHES STREAMLIT. Every path is passed in by the caller, already
resolved through user_file() on the script thread, so a worker cannot pick up
another session's prefix.
"""

import json
import os
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

API_URL = "https://api.check-mail.org/v2"
CACHE_SCHEMA = 1
TTL_SECONDS = 30 * 24 * 60 * 60
DEFAULT_CAP = 1000
MAX_WORKERS = 8
TIMEOUT = 12.0
MAX_PER_PASS = 400
SAVE_EVERY = 15

try:
    import requests as _requests
except Exception:
    _requests = None

_KEY_PREFIX = "cmapi_"


# --------------------------------------------------------------------------
# keys
# --------------------------------------------------------------------------
def parse_keys(raw=""):
    """Keys from a multi-line secret. One per line, blanks and # skipped."""
    out, seen = [], set()
    for line in str(raw or "").replace(",", "\n").splitlines():
        k = line.strip().strip('"').strip("'").strip()
        if not k or k.startswith("#"):
            continue
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def keys_from_env(env=None):
    """CHECKMAIL_KEYS as bridged to the environment by block 043."""
    _env = os.environ if env is None else env
    return parse_keys(_env.get("CHECKMAIL_KEYS", ""))


def keys_are_plausible(keys):
    """True when at least one key looks like a check-mail.org key."""
    return any(str(k).startswith(_KEY_PREFIX) for k in (keys or []))


# --------------------------------------------------------------------------
# cache
# --------------------------------------------------------------------------
def _empty_cache():
    return {"schema": CACHE_SCHEMA, "ver": 0, "domains": {},
            "usage": {"cap": DEFAULT_CAP, "used": 0, "reset_at": ""}}


def load_cache(path):
    """This user's cache. Never raises, always the full shape."""
    base = _empty_cache()
    try:
        if not path or not os.path.exists(path):
            return base
        with open(path, encoding="utf-8", errors="ignore") as fh:
            data = json.load(fh)
    except Exception:
        return base
    if not isinstance(data, dict):
        return base
    domains = data.get("domains")
    if isinstance(domains, dict):
        for dom, rec in domains.items():
            if not isinstance(rec, dict):
                continue
            try:
                base["domains"][str(dom).lower().strip()] = {
                    "d": bool(rec.get("d")),
                    "v": bool(rec.get("v")),
                    "b": bool(rec.get("b")),
                    "risk": int(rec.get("risk") or 0),
                    "ts": float(rec.get("ts") or 0.0),
                }
            except Exception:
                continue
    usage = data.get("usage")
    if isinstance(usage, dict):
        try:
            base["usage"]["cap"] = max(1, int(usage.get("cap") or DEFAULT_CAP))
        except Exception:
            pass
        try:
            base["usage"]["used"] = max(0, int(usage.get("used") or 0))
        except Exception:
            pass
        base["usage"]["reset_at"] = str(usage.get("reset_at") or "")
    try:
        base["ver"] = max(0, int(data.get("ver") or 0))
    except Exception:
        pass
    return base


def save_cache(path, cache):
    """Atomic write. Bumps `ver` so the pre-filter cache fingerprint moves."""
    if not path:
        return False
    try:
        cache["ver"] = int(cache.get("ver") or 0) + 1
        tmp = str(path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cache, fh, indent=1, sort_keys=True)
        os.replace(tmp, str(path))
        return True
    except Exception:
        return False


def prune(cache, now=None):
    """Drop expired records. Returns how many went."""
    now = time.time() if now is None else now
    gone = 0
    for dom in list(cache.get("domains") or {}):
        rec = cache["domains"].get(dom) or {}
        if (now - float(rec.get("ts") or 0.0)) > TTL_SECONDS:
            cache["domains"].pop(dom, None)
            gone += 1
    return gone


def record_of(cache, domain):
    """A fresh record for this domain, or None."""
    rec = (cache.get("domains") or {}).get(str(domain or "").lower().strip())
    if not isinstance(rec, dict):
        return None
    if (time.time() - float(rec.get("ts") or 0.0)) > TTL_SECONDS:
        return None
    return rec


def is_known_temp(cache, domain):
    rec = record_of(cache, domain)
    return bool(rec and rec.get("d"))


def is_known_clean(cache, domain):
    rec = record_of(cache, domain)
    return bool(rec and not rec.get("d"))


# --------------------------------------------------------------------------
# budget
# --------------------------------------------------------------------------
def remaining(cache):
    usage = cache.get("usage") or {}
    try:
        return max(0, int(usage.get("cap") or DEFAULT_CAP) - int(usage.get("used") or 0))
    except Exception:
        return 0


def spend(cache, n=1):
    usage = cache.setdefault("usage", {"cap": DEFAULT_CAP, "used": 0, "reset_at": ""})
    try:
        usage["used"] = int(usage.get("used") or 0) + int(n)
    except Exception:
        usage["used"] = int(n)
    return remaining(cache)


def set_cap(cache, cap):
    usage = cache.setdefault("usage", {"cap": DEFAULT_CAP, "used": 0, "reset_at": ""})
    try:
        usage["cap"] = max(1, int(cap))
    except Exception:
        usage["cap"] = DEFAULT_CAP
    return cache


def reset_budget(cache):
    usage = cache.setdefault("usage", {"cap": DEFAULT_CAP, "used": 0, "reset_at": ""})
    usage["used"] = 0
    usage["reset_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    return cache


# --------------------------------------------------------------------------
# transport
# --------------------------------------------------------------------------
def _http_post(email, key, timeout=TIMEOUT):
    """(status, body_text). Never raises."""
    headers = {"Authorization": "Bearer " + str(key), "Accept": "application/json",
               "Content-Type": "application/x-www-form-urlencoded",
               "User-Agent": "PositiveMailChecker/tempdeep"}
    if _requests is not None:
        try:
            r = _requests.post(API_URL, data={"email": email}, headers=headers,
                               timeout=timeout)
            return (int(getattr(r, "status_code", 0) or 0),
                    str(getattr(r, "text", "") or ""))
        except Exception as exc:
            return 0, "%s: %s" % (type(exc).__name__, exc)
    body = urllib.parse.urlencode({"email": email}).encode("utf-8")
    req = urllib.request.Request(API_URL, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return (int(getattr(resp, "status", 200) or 200),
                    resp.read(65536).decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        try:
            return int(exc.code), exc.read(65536).decode("utf-8", "replace")
        except Exception:
            return int(getattr(exc, "code", 0) or 0), ""
    except Exception as exc:
        return 0, "%s: %s" % (type(exc).__name__, exc)


def _flag(value):
    """A JSON boolean-ish as a bool. Strings, ints and null all handled."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    s = str(value or "").strip().lower()
    return s in ("1", "true", "yes", "y", "on")


def _risk(value):
    try:
        return max(0, min(100, int(float(value))))
    except Exception:
        return 0


def parse_response(status, text):
    """One response body -> a cache record, or (None, reason)."""
    if status in (401, 403):
        return None, "key"
    if status == 429:
        return None, "rate"
    if status == 402:
        return None, "plan"
    if status == 0:
        return None, "net"
    if status >= 500:
        return None, "server"
    if status != 200:
        return None, "http%d" % status
    try:
        data = json.loads(text or "{}")
    except Exception:
        return None, "json"
    if not isinstance(data, dict):
        return None, "json"
    return {"d": _flag(data.get("disposable")),
            "v": _flag(data.get("valid")),
            "b": _flag(data.get("block")),
            "risk": _risk(data.get("risk")),
            "ts": time.time()}, ""


# --------------------------------------------------------------------------
# scan
# --------------------------------------------------------------------------
class _Keys:
    """Hands each worker its own key and retires keys this pass refused.

    The dead set is per instance, so a transient 403 costs one call on this
    pass and nothing on the next one - it does not poison the key for the
    life of the process.
    """

    def __init__(self, keys):
        self._q = queue.Queue()
        for k in keys or []:
            self._q.put(k)
        self._dead = set()
        self._lock = threading.Lock()
        self.total = len(keys or [])

    def take(self):
        """The next live key, or "" when none is left. Cannot spin."""
        while True:
            try:
                k = self._q.get_nowait()
            except queue.Empty:
                return ""
            with self._lock:
                if k not in self._dead:
                    return k

    def retire(self, key):
        with self._lock:
            self._dead.add(key)

    def spare(self):
        with self._lock:
            return max(0, self.total - len(self._dead))


def _worker(jobs, sample_for, cache, cache_path, lock, out, stats, keys):
    """One thread, one key, its own slice of the queue."""
    key = keys.take()
    if not key:
        return
    done_here = 0
    while True:
        with lock:
            if not jobs:
                return
            dom = jobs.pop(0)
        try:
            sample = sample_for(dom)
        except Exception:
            sample = ""
        if not sample:
            continue
        with lock:
            if remaining(cache) <= 0:
                stats["budget_hit"] = True
                jobs.insert(0, dom)
                return
            spend(cache, 1)
        status, text = _http_post(sample, key)
        rec, why = parse_response(status, text)
        if rec is None and why == "key":
            keys.retire(key)
            key = keys.take()
            if not key:
                with lock:
                    jobs.insert(0, dom)
                    stats["no_key"] = True
                return
            status, text = _http_post(sample, key)
            rec, why = parse_response(status, text)
        if rec is None and why == "rate":
            # Back off, and move to a spare key rather than hammering this one.
            time.sleep(1.5)
            if keys.spare() > 0:
                keys.retire(key)
                key = keys.take() or key
        with lock:
            stats["calls"] += 1
            stats["last"] = why or "ok"
            if rec is not None:
                cache.setdefault("domains", {})[dom] = rec
                out[dom] = rec
                stats["answered"] += 1
                if rec.get("d"):
                    stats["flagged"] += 1
            else:
                stats["failed"] += 1
            done_here += 1
            if done_here % SAVE_EVERY == 0:
                save_cache(cache_path, cache)


def classify_domains(domains, sample_for, cache_path, cache=None, keys=None,
                     force=False, progress=None):
    """Ask the service about these domains, one sampled address each.

    `sample_for(domain)` returns the address to submit. `progress(done, total)`
    is optional. Returns (cache, stats). The cache is saved before returning on
    every path, including the early ones.
    """
    cache = cache if isinstance(cache, dict) else load_cache(cache_path)
    cache.setdefault("domains", {})
    stats = {"total": 0, "calls": 0, "answered": 0, "flagged": 0, "failed": 0,
             "skipped": 0, "budget_hit": False, "no_key": False, "last": "",
             "keys": 0}
    keys = list(keys or [])
    stats["keys"] = len(keys)

    prune(cache)

    queue_domains = []
    seen = set()
    for dom in domains or []:
        d = str(dom or "").lower().strip()
        if not d or d in seen:
            continue
        seen.add(d)
        if not force:
            rec = record_of(cache, d)
            if rec is not None:
                stats["skipped"] += 1
                continue
        queue_domains.append(d)

    if len(queue_domains) > MAX_PER_PASS:
        stats["skipped"] += len(queue_domains) - MAX_PER_PASS
        queue_domains = queue_domains[:MAX_PER_PASS]
    stats["total"] = len(queue_domains)

    if not queue_domains or not keys:
        save_cache(cache_path, cache)
        return cache, stats
    if remaining(cache) <= 0:
        stats["budget_hit"] = True
        save_cache(cache_path, cache)
        return cache, stats

    lock = threading.Lock()
    out = {}
    # ONE shared key queue, built before any thread exists, so each worker
    # draws a different key. Building it per thread gave every worker the
    # same first key.
    shared = _Keys(keys)
    workers = max(1, min(MAX_WORKERS, len(keys), len(queue_domains)))
    threads = []
    for i in range(workers):
        t = threading.Thread(target=_worker,
                             args=(queue_domains, sample_for, cache, cache_path,
                                   lock, out, stats, shared),
                             daemon=True, name="tempdeep-%d" % i)
        threads.append(t)
    for t in threads:
        t.start()
    last_done = 0
    while any(t.is_alive() for t in threads):
        time.sleep(0.2)
        with lock:
            done = stats["answered"] + stats["failed"]
        if progress is not None and done != last_done:
            last_done = done
            try:
                progress(done, stats["total"])
            except Exception:
                pass
    for t in threads:
        t.join(timeout=1.0)

    save_cache(cache_path, cache)
    return cache, stats
