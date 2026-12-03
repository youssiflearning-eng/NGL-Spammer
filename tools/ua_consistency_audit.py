#!/usr/bin/env python3
"""Offline audit of header-consistency detection rules R1-R4.

Defensive test harness for SECURITY-ASSESSMENT.md (finding F3).

It does two things, entirely offline:

  1. POSITIVE CORPUS -- replays the user-agent pool in user-agents.txt against
     the client hints hardcoded by api/index.py, and reports what fraction of
     the pool the stateless rules flag.
  2. NEGATIVE CORPUS -- runs the same rules against genuine browser header sets
     (Chrome/Safari/Firefox, desktop and mobile) and asserts zero hits. This is
     the false-positive gate.

No network requests are made. No messages are sent. Nothing is submitted to
ngl.link or any other host. This is a pure string-analysis unit test.

Usage:
    python3 tools/ua_consistency_audit.py
    python3 tools/ua_consistency_audit.py --verbose

Exit status:
    0  positive coverage 100% AND zero false positives
    1  either gate failed
"""

import argparse
import os
import re
import sys
from collections import Counter

# Client hints hardcoded by the reviewed sender (api/index.py:90,94,96).
# These are constants in the tool; only the user-agent varies.
TOOL_HINTS = {
    "sec-ch-ua": '"Google Chrome";v="121", "Chromium";v="121", "Not-A.Brand";v="24"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
}

UA_FILE = os.path.join(os.path.dirname(__file__), "..", "user-agents.txt")


def platform_compatible(hint: str, ua_family: str) -> bool:
    """Whether a sec-ch-ua-platform value can coexist with a UA OS family."""
    hint = hint.strip().strip('"').lower()
    ua_family = ua_family.lower()
    equivalents = {
        "windows": {"windows"},
        "macos": {"macos"},
        "linux": {"linux"},
        "android": {"android"},
        "ios": {"ios"},
        # CrOS UAs carry X11/CrOS tokens; Chrome reports platform "Chrome OS".
        "chrome os": {"chrome os", "linux"},
    }
    return ua_family in equivalents.get(hint, {hint})


def ua_os_family(ua: str):
    if "Windows NT" in ua or "Windows Phone" in ua:
        return "Windows"
    if re.search(r"iPhone|iPad|iPod", ua):
        return "iOS"
    if "Android" in ua:
        return "Android"
    if "Macintosh" in ua:
        return "macOS"
    if "CrOS" in ua:
        return "Chrome OS"
    if re.search(r"Linux|X11", ua):
        return "Linux"
    return None


def header_consistency_rules(headers: dict) -> list:
    """Return violated browser invariants. Empty list => internally consistent.

    Real browsers derive client hints from the same build as the user agent,
    so these invariants cannot be violated by genuine traffic. A forged header
    set assembled from independent parts violates them readily.
    """
    ua = headers.get("user-agent", "") or ""
    ch = headers.get("sec-ch-ua")
    mob = headers.get("sec-ch-ua-mobile")
    plat = headers.get("sec-ch-ua-platform")
    hits = []

    chromium = ("Chrome/" in ua) or ("Chromium/" in ua)

    # R1: Safari and Firefox emit no sec-ch-ua. Its presence is contradictory.
    if ch and not chromium:
        hits.append("R1")

    # R2: hinted major version must equal the UA's major version.
    if ch and chromium:
        ua_major = re.search(r"(?:Chrome|Chromium)/(\d+)", ua)
        ch_major = re.search(r'"(?:Google Chrome|Chromium)";v="(\d+)"', ch)
        if ua_major and ch_major and ua_major.group(1) != ch_major.group(1):
            hits.append("R2")

    # R3: a mobile UA cannot report sec-ch-ua-mobile: ?0.
    if mob == "?0" and re.search(r"iPhone|iPad|iPod|Android|Mobile|Windows Phone", ua):
        hits.append("R3")

    # R4: platform hint must agree with the UA's OS family.
    if plat:
        family = ua_os_family(ua)
        if family and not platform_compatible(plat, family):
            hits.append("R4")

    return hits


# Genuine browser header sets. Chromium browsers send hints; Safari and Firefox
# send none. Each set is internally consistent, as a real browser would emit.
NEGATIVE_CORPUS = [
    {
        "label": "Chrome 121 / Windows",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
        "sec-ch-ua": '"Google Chrome";v="121", "Chromium";v="121", "Not-A.Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
    },
    {
        "label": "Chrome 121 / macOS",
        "user-agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
        "sec-ch-ua": '"Google Chrome";v="121", "Chromium";v="121", "Not-A.Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"macOS"',
    },
    {
        "label": "Chrome 121 / Android",
        "user-agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/121.0.0.0 Mobile Safari/537.36",
        "sec-ch-ua": '"Google Chrome";v="121", "Chromium";v="121", "Not-A.Brand";v="24"',
        "sec-ch-ua-mobile": "?1",
        "sec-ch-ua-platform": '"Android"',
    },
    {
        "label": "Chrome 120 / ChromeOS",
        "user-agent": "Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "sec-ch-ua": '"Google Chrome";v="120", "Chromium";v="120", "Not-A.Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Chrome OS"',
    },
    {
        "label": "Safari 17 / macOS (no client hints)",
        "user-agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
                      "(KHTML, like Gecko) Version/17.2 Safari/605.1.15",
    },
    {
        "label": "Safari / iPhone (no client hints)",
        "user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) "
                      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Mobile/15E148 Safari/604.1",
    },
    {
        "label": "Firefox 121 / Windows (no client hints)",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
    },
    {
        "label": "Firefox 121 / Linux (no client hints)",
        "user-agent": "Mozilla/5.0 (X11; Linux x86_64; rv:121.0) Gecko/20100101 Firefox/121.0",
    },
]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--verbose", action="store_true", help="list unflagged UAs and FP detail")
    args = ap.parse_args()

    path = os.path.normpath(UA_FILE)
    if not os.path.exists(path):
        print(f"error: UA pool not found at {path}", file=sys.stderr)
        return 1

    with open(path, encoding="utf-8", errors="ignore") as f:
        pool = [line.strip() for line in f if line.strip()]

    if not pool:
        print("error: UA pool is empty", file=sys.stderr)
        return 1

    # --- positive corpus -------------------------------------------------
    counts = Counter()
    unflagged = []
    for ua in pool:
        hits = header_consistency_rules({**TOOL_HINTS, "user-agent": ua})
        if hits:
            counts.update(hits)
        else:
            unflagged.append(ua)

    flagged = len(pool) - len(unflagged)
    coverage = 100.0 * flagged / len(pool)

    chrome_majors = [int(m.group(1)) for ua in pool
                     if (m := re.search(r"Chrome/(\d+)", ua))]

    print("=" * 66)
    print("POSITIVE CORPUS -- tool UA pool vs. its own hardcoded client hints")
    print("=" * 66)
    print(f"total UAs: {len(pool)}")
    if chrome_majors:
        print(f"Chrome major range: {min(chrome_majors)}-{max(chrome_majors)}")
        claimed = re.search(r'"Google Chrome";v="(\d+)"', TOOL_HINTS["sec-ch-ua"])
        if claimed:
            matching = sum(1 for v in chrome_majors if v == int(claimed.group(1)))
            print(f"UAs matching claimed v{claimed.group(1)}: {matching}")
    print(f"flagged by >=1 stateless rule: {flagged}/{len(pool)} = {coverage:.1f}%")
    print(f"rule hit counts: {dict(sorted(counts.items()))}")

    if args.verbose and unflagged:
        print("\nunflagged UAs:")
        for ua in unflagged:
            print(f"  {ua}")

    # --- negative corpus -------------------------------------------------
    print()
    print("=" * 66)
    print("NEGATIVE CORPUS -- genuine browser header sets (false-positive gate)")
    print("=" * 66)
    false_positives = []
    for sample in NEGATIVE_CORPUS:
        headers = {k: v for k, v in sample.items() if k != "label"}
        hits = header_consistency_rules(headers)
        status = "FAIL " + ",".join(hits) if hits else "ok"
        print(f"  [{status:>12}] {sample['label']}")
        if hits:
            false_positives.append((sample["label"], hits))

    print()
    print("=" * 66)
    gate_coverage = not unflagged
    gate_fp = not false_positives
    print(f"coverage gate (expect 100%): {'PASS' if gate_coverage else 'FAIL'}")
    print(f"false-positive gate (expect 0): {'PASS' if gate_fp else 'FAIL'}")
    print("=" * 66)

    return 0 if (gate_coverage and gate_fp) else 1


if __name__ == "__main__":
    sys.exit(main())
