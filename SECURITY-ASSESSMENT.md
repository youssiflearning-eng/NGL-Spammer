# Anti-Abuse Assessment — NGL Submit Endpoint

**Subject:** abuse techniques exercised against `POST https://ngl.link/api/submit`, as implemented in this repository
**Method:** static code review + offline analysis of `user-agents.txt`
**Date:** 2026-12-03
**Classification:** defensive findings and remediations

---

## 1. Scope and method

Reviewed:

| File | Role |
|---|---|
| `api/index.py` | Web sender; `send_single_ngl()` builds and issues the submit request |
| `NGLSpamer.py` | CLI sender; adds proxy rotation and failure-triggered identity rotation |
| `user-agents.txt` | 1,000-entry user-agent rotation pool |
| `index.html` | Client-side batching / concurrency layer |

**What was done:** read the code, catalogued the anti-abuse controls it routes around, and measured offline how detectable its traffic is.

**What was not done:** no requests were sent to `ngl.link` or any other host. No changes were made to the sender. No volume caps were removed and no evasion behaviour was improved. Authorization to test against NGL was asserted in conversation but not verified; this document therefore stays entirely on the defensive side and requires no live traffic to act on.

**Audience:** whoever owns rate limiting and inbox integrity for the submit endpoint.

### Confidence and limitations

Read this before acting on any finding.

- **All server-side claims are inferred, not observed.** No traffic was generated, so the actual rate-limit keys, thresholds, and existing controls on the submit endpoint were never inspected. Findings describe what this client *contends with* and what it *does not bother to defeat* — which is evidence of a gap, not proof of one. Verify each against the real server configuration before treating it as confirmed.
- **F3 is the exception: it is measured, not inferred.** The 100% coverage figure comes from offline analysis of a file in this repository and is reproducible via `tools/ua_consistency_audit.py`. It describes a property of *this tool's* header sets. It says nothing about coverage of other abuse traffic.
- **Coverage is tool-specific.** 100% of this pool is detectable because this tool forges its hints carelessly. A more careful caller would reconcile them. F3 is a cheap win against the current threat, not a durable defence — which is why F1, F2 and F4 matter more long-term.
- **The false-positive gate is thin.** Eight synthetic browser samples is a floor. Real-world header variance (embedded webviews, in-app browsers, privacy extensions, corporate proxies) is much wider. Expand the negative corpus from your own traffic before enforcing.
- **Severity reflects user-facing harm**, assuming the inferred gaps are real. Re-rank after verification.

---

## 2. Executive summary

The submit endpoint's abuse controls appear to key on a **client-supplied `deviceId`**. That identifier is minted fresh by the caller on every request, so any limit bound to it is effectively unbounded. Everything else in this codebase — user-agent rotation, proxy rotation, forged browser headers, retry-on-429 — exists to keep that one weakness exploitable.

The most useful result is not the weakness itself but this: **the tool's traffic is trivially distinguishable from real browser traffic.** Four stateless header-consistency rules flag **1,000 of 1,000** user agents in its rotation pool (100.0%), with no expected false positives on genuine browsers. A single edge rule would neutralise this tool as written, without touching rate limits at all.

Two structural fixes matter more than any individual detection:

1. Stop treating a caller-supplied string as a rate-limit identity (F1).
2. Add **recipient-side** inbound velocity protection (F2). Sender-side limits cannot protect an inbox when sender identity is free to mint.

### Severity summary

| ID | Finding | Severity | Effort |
|---|---|---|---|
| F1 | Rate-limit identity is client-minted (`deviceId`) | **Critical** | M |
| F2 | No recipient-side inbound velocity protection | **Critical** | M |
| F3 | Header-set inconsistency undetected (100% coverage available) | **High** | S |
| F4 | No transport-layer fingerprint validation | **High** | M |
| F5 | `429` is a cheap, informative signal → rotate-and-retry | **High** | S |
| F6 | Per-session user-agent churn not scored | Medium | S |
| F7 | Identical-content bursts not deduplicated | Medium | S |
| F8 | No graduated challenge / cost imposition | Medium | M |
| F9 | IP and ASN reputation not applied | Medium | M |
| F10 | No abuse telemetry schema or attribution | Low | S |

Effort: S ≈ days, M ≈ weeks.

---

## 3. Findings

### F1 — Rate-limit identity is client-minted · Critical

**Observation.** `generate_device_id()` (`api/index.py:53–60`) produces a random UUID-shaped string. It is called once per message inside `send_single_ngl()` (`api/index.py:86`) and sent as the `deviceId` form field (`api/index.py:107`). The CLI does the same (`NGLSpamer.py:96`).

**Why it works.** The server accepts an unauthenticated, caller-chosen value as the sender's identity. A caller can mint an unlimited number of identities at zero cost, so a limit of *N per device* imposes no ceiling on a sender willing to rotate. The identifier has the *shape* of a stable device token but none of the *properties* — it is not issued by the server, not signed, not bound to a session, and not persistent.

**Impact.** Complete bypass of per-device throttling. This is the root cause; F6, F9 and F5 are amplifiers of it.

**Remediation.**
- Issue the device/session token **server-side**: opaque, signed (HMAC), short-TTL, delivered on page load and required on submit. Reject submits with no valid token.
- Validate the signature and expiry before using the token as a limit key. Never use the raw client string as a key.
- Rate-limit **token issuance** itself, keyed on IP + ASN, so minting identities is not free.
- Treat first-seen tokens as low-trust: lower initial quota, ramp with observed legitimate behaviour.
- Keep the client-supplied `deviceId` only as a weak corroborating signal, never as an authoritative key.

---

### F2 — No recipient-side inbound velocity protection · Critical

**Observation.** Every request targets one `username` (`api/index.py:105`) in a tight loop (`api/index.py:208`), with the client layer adding parallel batches (`index.html`, `CONCURRENCY=4`). The resource exhausted is the **recipient's inbox**, not the sender's quota.

**Why it works.** All the throttling this code contends with is sender-scoped. Because sender identity is free (F1), an attacker distributes load across unlimited synthetic senders while the recipient remains a single fixed target. Sender-side limits, however well tuned, cannot bound inbound volume to one inbox under those conditions.

**Impact.** Unbounded flooding of a chosen account. This is the actual user-facing harm: NGL inboxes are commonly linked from Instagram and belong to a young user base, and anonymous flooding is a recognised harassment pattern — the recipient cannot identify the sender or make it stop.

**Remediation.**
- Enforce **per-recipient inbound velocity caps**, independent of sender identity: messages/minute and messages/hour per inbox, with burst detection on shorter windows.
- Above threshold, **quarantine rather than deliver** — hold in a review queue instead of dropping silently, so legitimate spikes (a viral story) are recoverable.
- Ship a recipient-facing control: *"pause my link"* / *"hold new messages"*, one tap, no support ticket. This is the single highest-value user-protection feature in this list.
- Notify the recipient when a burst is absorbed, so protection is visible rather than silent.
- Alert on inbound-volume anomalies across the fleet to surface coordinated campaigns.

---

### F3 — Header-set inconsistency undetected · High · *highest leverage*

**Observation.** `send_single_ngl()` hardcodes client hints while randomising the user agent independently:

| Header | Value | Source |
|---|---|---|
| `sec-ch-ua` | `"Google Chrome";v="121", "Chromium";v="121", …` | `api/index.py:90` |
| `sec-ch-ua-mobile` | `?0` | `api/index.py:94` |
| `sec-ch-ua-platform` | `"Windows"` | `api/index.py:96` |
| `user-agent` | random draw from 1,000 entries | `api/index.py:87, 95` |

The two are never reconciled. Measured across the full pool (`tools/ua_consistency_audit.py`):

```
total UAs ......................................... 1000
Chrome major version range ........................ 20–99
UAs matching the claimed v121 ..................... 0
non-Chromium UAs (send no sec-ch-ua at all) ....... 505  (50.5%)
mobile UAs (contradict sec-ch-ua-mobile ?0) ....... 217  (21.7%)
non-Windows UAs (contradict platform "Windows") ... 444  (44.4%)
UAs with no detectable OS family (R4 skips) ....... 3    (0.3%)

flagged by >= 1 stateless rule .................... 1000 / 1000  (100.0%)
```

**Why it works — and why it is a defender's advantage.** Real browsers emit client hints that are *derived from* the same build as the user agent, so the two always agree. This tool forges them independently. Every draw is internally impossible:

- Safari and Firefox do not send `sec-ch-ua` at all — its presence alongside a non-Chromium UA is contradictory (505 UAs).
- A UA reporting Chrome 20–99 cannot coexist with hints claiming v121 (495 UAs).
- An iPhone or Android UA cannot coexist with `sec-ch-ua-mobile: ?0` (217 UAs).
- A macOS, Linux, or CrOS UA cannot coexist with `platform: "Windows"` (444 UAs).

The rotation pool is also roughly a decade stale (Chrome 20–99, ~2012–2021), which makes it additionally separable by version alone.

**Impact.** 100% of this tool's traffic is identifiable by a **stateless, per-request** check — no session state, no history, no machine learning. Expected false-positive rate on genuine browsers is effectively zero, because the rules encode invariants real browsers cannot violate.

**Remediation.** Deploy rules R1–R4 in §4 at the edge, in shadow mode first. This is the cheapest high-coverage control available and should ship before any rate-limit redesign.

---

### F4 — No transport-layer fingerprint validation · High

**Observation.** Requests are issued by Python `requests` (`api/index.py:112`, `NGLSpamer.py:102`) — OpenSSL TLS stack, HTTP/1.1, library-default header ordering. The headers claim Chrome on Windows.

**Why it works.** Application-layer headers are attacker-controlled, but the TLS ClientHello and HTTP/2 framing are produced by the HTTP client and are far harder to align with a claimed browser. A Chrome claim over a Python/OpenSSL JA3/JA4 fingerprint is a strong contradiction, and it survives user-agent rotation because rotation does not change the underlying stack.

**Impact.** A durable signal that persists even if the attacker fixes the header inconsistencies in F3.

**Remediation.**
- Capture JA3/JA4 and HTTP/2 SETTINGS fingerprints at the edge; compare against the expected fingerprint family for the claimed browser.
- Check header **order and casing** against the canonical order for the claimed browser; libraries emit distinctive orders.
- Flag HTTP/1.1 submissions from UAs claiming modern Chrome, which negotiates HTTP/2 or HTTP/3.
- Feed mismatches into the risk score (F8) rather than hard-blocking, to keep false positives manageable behind corporate TLS proxies.

---

### F5 — `429` is a cheap, informative signal · High

**Observation.** The web sender branches explicitly on `429` (`api/index.py:125–126`). The CLI counts consecutive failures and, at four, rotates device ID, user agent, and proxy (`NGLSpamer.py:108–116`).

**Why it works.** A `429` tells the caller precisely which key was throttled and that retrying under a new identity is worthwhile. Because a new identity is free (F1), the penalty for being caught is approximately zero — the limit functions as a speed bump, not a barrier. The tool's own retry logic is evidence that the current response shape is not a deterrent.

**Remediation.**
- Make the response **uninformative** about which key tripped. Return a generic challenge or hold, not a distinguishable rate-limit error.
- Escalate on **aggregate** behaviour across identities (per-recipient, per-ASN, per-fingerprint), so rotation does not reset the counter.
- Apply **progressive** cost: repeated abuse from the same fingerprint or ASN raises the challenge difficulty rather than resetting after a cool-down.
- Prefer silent quarantine (F2) over an explicit rejection — an attacker who cannot tell success from failure cannot tune against the boundary.

---

### F6 — Per-session user-agent churn not scored · Medium

**Observation.** `get_random_ua()` (`api/index.py:62–79`) draws independently per message, so one source IP emits many different user agents within seconds.

**Why it works.** A genuine user's UA is stable for the life of a session. High UA entropy from one IP or session is anomalous on its own, regardless of whether any individual UA is plausible. The rotation intended to blend in is itself the tell.

**Remediation.** Track distinct-UA count per IP and per session token over sliding windows; score entropy rather than matching individual strings. Combine with F3 — churn plus inconsistency is near-conclusive.

---

### F7 — Identical-content bursts not deduplicated · Medium

**Observation.** One `message` string is reused for every iteration (`api/index.py:106`, loop at `:208`). A campaign delivers byte-identical bodies to a single inbox.

**Why it works.** No content-level control appears to be exercised: the tool never varies its payload, implying duplicates are accepted and delivered individually.

**Remediation.**
- Hash normalised content (casefold, collapse whitespace, strip zero-width characters) and dedupe per recipient per window.
- Use SimHash/MinHash for near-duplicate detection against trivially mutated payloads.
- Collapse duplicates into one item with a count, or quarantine the burst — this alone removes most of the harassment impact even when submission is not blocked.

---

### F8 — No graduated challenge or cost imposition · Medium

**Observation.** The submit path is a single unauthenticated POST with no challenge step; the tool goes straight from form fields to `requests.post` (`api/index.py:104–112`).

**Why it works.** Submission cost is one HTTP request. Nothing forces the caller to expend work, hold state, or solve a challenge, so throughput is bounded only by network and by limits that F1 defeats.

**Remediation.** Tier by risk score, keeping the legitimate path frictionless:

| Risk | Response |
|---|---|
| Low | Pass through, no friction |
| Elevated | Invisible proof-of-work (small client-side compute) |
| High | Interactive challenge (CAPTCHA / Turnstile) |
| Severe | Quarantine to recipient review queue (F2) |

Bind challenge tokens to the session token from F1, single-use and short-TTL, so solving one challenge does not authorise a burst.

---

### F9 — IP and ASN reputation not applied · Medium

**Observation.** `Proxy()` (`NGLSpamer.py:29–41`) draws from `proxies.txt`; the file currently holds a single entry, and the code rotates on `ProxyError` (`NGLSpamer.py:120–123`).

**Why it works.** Per-IP limits are defeated by cycling source addresses. The shipped proxy is a datacenter host, and datacenter-origin traffic claiming to be a consumer browser is itself suspicious.

**Remediation.** Classify source IPs by ASN type (hosting/datacenter vs. residential/mobile); apply stricter quotas and lower challenge thresholds to hosting ranges. Cap per-ASN, not just per-IP, so adding addresses within one provider does not help. Maintain reputation decay so a flagged range stays flagged across rotations.

---

### F10 — No abuse telemetry schema or attribution · Low

**Observation.** Nothing in the reviewed code suggests the server records the signals needed to reconstruct a campaign; the tool's own accounting is client-side only (`api/index.py:217–241`).

**Impact.** Without structured logs, detections cannot be tuned, false positives cannot be investigated, and campaigns cannot be attributed after the fact.

**Remediation.** Log per submission: timestamp, recipient, session-token ID (not raw), IP + ASN, JA4, UA, client hints, rule hits, risk score, decision, content hash. Retain per policy with appropriate privacy review — these are abuse signals on a service used by minors, so minimise and protect the data.

---

## 4. Detection specification

### 4.1 Stateless rules (deploy first)

Encode browser invariants. Expected false positives on real browsers: ~zero.

```python
def header_consistency_rules(headers):
    """Return list of violated invariants. Empty => consistent.
    Ref: F3. Measured coverage on this tool's UA pool: 1000/1000."""
    ua   = headers.get("user-agent", "")
    ch   = headers.get("sec-ch-ua")
    mob  = headers.get("sec-ch-ua-mobile")
    plat = headers.get("sec-ch-ua-platform")
    hits = []

    chromium = ("Chrome/" in ua) or ("Chromium/" in ua)

    # R1: non-Chromium browsers do not emit sec-ch-ua at all.
    if ch and not chromium:
        hits.append("R1_HINTS_ON_NON_CHROMIUM")

    # R2: hinted major version must match the UA's major version.
    if ch and chromium:
        ua_major = re.search(r"(?:Chrome|Chromium)/(\d+)", ua)
        ch_major = re.search(r'"(?:Google Chrome|Chromium)";v="(\d+)"', ch)
        if ua_major and ch_major and ua_major.group(1) != ch_major.group(1):
            hits.append("R2_VERSION_MISMATCH")

    # R3: a mobile UA cannot report sec-ch-ua-mobile: ?0.
    if mob == "?0" and re.search(r"iPhone|iPad|Android|Mobile|Windows Phone", ua):
        hits.append("R3_MOBILE_MISMATCH")

    # R4: platform hint must agree with the UA's OS family.
    if plat:
        p = plat.strip('"')
        os_family = ("Windows" if "Windows NT" in ua else
                     "macOS"   if "Macintosh"  in ua else
                     "Android" if "Android"    in ua else
                     "iOS"     if re.search(r"iPhone|iPad", ua) else
                     "Linux"   if re.search(r"Linux|X11|CrOS", ua) else None)
        if os_family and not platform_compatible(p, os_family):
            hits.append("R4_PLATFORM_MISMATCH")

    return hits
```

Reference implementation, including `platform_compatible()` and `ua_os_family()`,
is `tools/ua_consistency_audit.py` — that file is authoritative where this
excerpt is abridged.

Measured rule hits across the 1,000-entry pool: **R1 = 505, R2 = 495, R3 = 217, R4 = 444**; union = **1,000 (100.0%)**. R4 deliberately abstains on the 3 UAs with no detectable OS family rather than guessing — abstention keeps the false-positive rate at zero, and those 3 are already caught by R1/R2.

Rollout: log-only for one week → measure genuine-browser hit rate (expect ≈0) → enforce via graduated challenge, not hard block.

### 4.2 Stateful rules

| Rule | Signal | Window | Action |
|---|---|---|---|
| S1 | Distinct session tokens per IP above baseline | 5 min | Raise risk (F1) |
| S2 | Distinct UAs per IP or per token ≥ 3 | 5 min | Raise risk (F6) |
| S3 | Inbound messages per recipient above cap | 1 min / 1 h | Quarantine excess (F2) |
| S4 | Identical content hash per recipient ≥ 3 | 10 min | Collapse / quarantine (F7) |
| S5 | JA4 ↔ claimed browser family mismatch | per request | Raise risk (F4) |
| S6 | Submissions per ASN above cap | 10 min | Challenge (F9) |
| S7 | Token minted and used within < 1 s, repeatedly | 5 min | Raise risk (F1) |

### 4.3 Composition

Do not hard-block on any single stateful rule. Sum weighted signals into a risk score and route via the F8 tier table. Keep R1–R4 as high-weight inputs — they are near-deterministic — and let stateful rules supply corroboration. Log every decision with its contributing rules (F10) so thresholds stay tunable.

---

## 5. Rate-limit key redesign

Replace the single client-supplied key with a composite hierarchy. Limits should bind on keys the caller **cannot freely mint**.

| Key | Mintable by caller? | Limit scope | Notes |
|---|---|---|---|
| `deviceId` (raw, current) | **Yes — free** | — | Demote to weak signal only (F1) |
| Server-issued session token | Costly (issuance limited) | Per-token quota | Primary sender key (F1) |
| IP | Somewhat (proxies) | Per-IP quota | Backstop |
| ASN / provider | **No** | Per-ASN quota | Survives proxy rotation (F9) |
| JA4 fingerprint | **No** | Per-fingerprint quota | Survives UA rotation (F4) |
| **Recipient inbox** | **No** | **Inbound velocity** | **Protects the victim (F2)** |

The last row is the one that actually bounds user-facing harm. Sender-side keys raise attacker cost; the recipient-side cap guarantees a ceiling regardless of how many identities the attacker mints.

---

## 6. Safe validation plan

Validate detections without generating abuse against production or third-party accounts.

1. **Replay, don't send.** Build a fixture set of header sets from this repository and assert R1–R4 flag all 1,000. Pure offline unit test; `tools/ua_consistency_audit.py` is the reference implementation.
2. **Negative corpus.** Collect genuine browser header sets (Chrome/Safari/Firefox × desktop/mobile) from your own staging traffic and assert R1–R4 flag none. This is the false-positive gate.
3. **Staging only.** Exercise stateful rules against a staging deployment with synthetic recipient accounts you own, behind an explicit host allowlist that makes production unreachable from the harness.
4. **Shadow mode.** Run all rules log-only in production. Compare decisions against real traffic. Tune before enforcing.
5. **Recipient-side drill.** Simulate an inbound burst in staging and confirm quarantine, recipient notification, and the pause-link control all behave.

No step requires sending to a real third-party inbox.

---

## 7. Prioritised roadmap

| Phase | Work | Outcome |
|---|---|---|
| **1 — days** | R1–R4 in shadow mode (F3); abuse logging (F10) | Visibility; 100% coverage of this tool, measured not assumed |
| **2 — days** | Recipient inbound caps + pause-link control (F2); content dedupe (F7) | User-facing harm bounded immediately |
| **3 — weeks** | Server-issued signed session tokens; issuance limits (F1) | Root cause closed |
| **4 — weeks** | JA4 / H2 fingerprinting (F4); ASN reputation (F9); UA churn scoring (F6) | Rotation-resistant signals |
| **5 — weeks** | Risk score + graduated challenges (F8); opaque responses (F5) | Cost asymmetry favours the defender |

Phases 1–2 are low-effort and remove most of the practical harm. Phase 3 is the structural fix. Do not defer phase 2 behind phase 3 — recipient protection should not wait on an identity redesign.

---

## 8. Success criteria

- R1–R4 flag 100% of the fixture corpus and **0%** of the genuine-browser corpus.
- Inbound messages to any single inbox are bounded by the configured cap under synthetic burst load in staging.
- Minting a new device identity no longer resets any effective quota (verify per-ASN and per-fingerprint counters persist).
- Median added latency for legitimate submissions remains within budget; challenge rate on genuine traffic stays below the agreed threshold.
- Every enforcement decision is reconstructible from logs, with contributing rules recorded.

---

## 9. Note on this repository

This checkout is a public fork of a third-party spam tool (`LICENSE`: MIT, © 2023 MeMo; README points to `0MeMo07/NGL-Spammer`), deployed at a public, search-indexed URL per `sitemap.xml` and `robots.txt`. It is not internal security tooling.

If the goal is to harden the submit endpoint, the findings above are actionable without operating this sender at all. Operating a public, unlimited sender against production would deliver unsolicited messages to real third-party inboxes — that harm is not undone by taking the site down afterwards, and the deployment is not restricted to its operator once indexed.

Recommended disposition for the offensive components: keep them as a **read-only fixture source** for detection tests (§6.1), and remove the live send path and public deployment. The detection value is entirely in the header sets and request shapes, which can be tested offline.

---

## Appendix — reproducing the coverage measurement

```bash
python3 tools/ua_consistency_audit.py
```

Runs offline. Makes no network requests. Exit status `0` means both gates passed.

Expected output (abridged):

```
POSITIVE CORPUS -- tool UA pool vs. its own hardcoded client hints
total UAs: 1000
Chrome major range: 20-99
UAs matching claimed v121: 0
flagged by >=1 stateless rule: 1000/1000 = 100.0%
rule hit counts: {'R1': 505, 'R2': 495, 'R3': 217, 'R4': 444}

NEGATIVE CORPUS -- genuine browser header sets (false-positive gate)
  [ok] Chrome 121 / Windows      [ok] Safari 17 / macOS (no client hints)
  [ok] Chrome 121 / macOS        [ok] Safari / iPhone (no client hints)
  [ok] Chrome 121 / Android      [ok] Firefox 121 / Windows (no client hints)
  [ok] Chrome 120 / ChromeOS     [ok] Firefox 121 / Linux (no client hints)

coverage gate (expect 100%): PASS
false-positive gate (expect 0): PASS
```

The negative corpus is not decorative. During development it caught a genuine
bug in R4: ChromeOS was mismapped to Linux, which would have flagged real
Chromebook users. Extend `NEGATIVE_CORPUS` with header sets captured from your
own staging traffic before enforcing these rules — the eight samples here are
a floor, not sufficient coverage for production.
