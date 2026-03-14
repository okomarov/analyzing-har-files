#!/usr/bin/env python3
"""
HAR file analyzer — extracts structured summaries for LLM consumption.

Usage:
  parse-har.py <file> [options]
  parse-har.py <before.har> <after.har> --diff [options]

Modes (pick one, default is --summary):
  --summary          10-line overview: page timings, request count, total time, top bottlenecks
  --requests         Request table sorted by start time
  --chains           Sequential waterfall chains only
  --bottlenecks      Requests above threshold (default 500ms, set with --above)
  --duplicates       Repeated requests (same action/URL)
  --request N        Full detail for request #N
  --diff             Compare two HAR files, output only deltas

Filters:
  --filter PATTERN   Filter requests by URL or action name (substring match, case-insensitive)
  --method METHOD    Filter by HTTP method (GET, POST, etc.)
  --above MS         Duration threshold in ms (default 500 for --bottlenecks)
  --sort FIELD       Sort by: start (default), duration, size
  --page N           Select page index when HAR has multiple pages (default 0)
"""

import json
import re
import sys
import argparse
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse


def parse_datetime(dt_str: str) -> float:
    """Parse ISO datetime string to epoch ms."""
    dt_str = dt_str.replace("Z", "+00:00")
    dt = datetime.fromisoformat(dt_str)
    return dt.timestamp() * 1000


def get_duration_ms(entry: dict) -> float:
    """Get total duration from timings or fallback to time field."""
    timings = entry.get("timings", {})
    parts = ["blocked", "dns", "connect", "send", "wait", "receive", "ssl"]
    total = sum(max(0, timings.get(p, -1)) for p in parts)
    if total > 0:
        return total
    return max(0, entry.get("time", 0))


def get_server_wait_ms(entry: dict) -> float:
    return max(0, entry.get("timings", {}).get("wait", 0))


def get_response_size(entry: dict) -> int:
    resp = entry.get("response", {})
    content = resp.get("content", {})
    # Prefer transfer size, then content size, then body size
    size = resp.get("_transferSize", 0) or content.get("size", 0) or resp.get("bodySize", 0)
    return max(0, size or 0)


def format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes}B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f}KB"
    return f"{size_bytes / (1024 * 1024):.1f}MB"


def format_ms(ms: float) -> str:
    if ms < 1000:
        return f"{ms:.0f}ms"
    return f"{ms / 1000:.1f}s"


STATIC_ASSET_EXTENSIONS = {
    ".js", ".css", ".woff", ".woff2", ".ttf", ".eot", ".svg", ".png",
    ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".avif", ".map", ".json",
}

STATIC_PATH_PREFIXES = ("/_next/static/", "/_next/image", "/favicon")


def is_static_asset(entry: dict) -> bool:
    """Check if request is a static asset (JS/CSS/font/image chunks)."""
    url = entry.get("request", {}).get("url", "")
    parsed = urlparse(url)
    path = parsed.path

    # Check path prefixes
    for prefix in STATIC_PATH_PREFIXES:
        if path.startswith(prefix):
            return True

    # Check file extensions
    dot_idx = path.rfind(".")
    if dot_idx != -1:
        ext = path[dot_idx:].lower()
        # Strip hash suffixes like .abc123.js
        if ext in STATIC_ASSET_EXTENSIONS:
            return True

    # Check resource type
    rtype = entry.get("_resourceType", "")
    if rtype in ("script", "stylesheet", "font", "image"):
        return True

    return False


def get_action_name(entry: dict) -> str | None:
    """Extract Next.js server action name from headers."""
    headers = entry.get("request", {}).get("headers", [])
    for h in headers:
        if h.get("name", "").lower() == "next-action":
            return h.get("value", "")
    return None


def get_action_stable_label(entry: dict) -> str | None:
    """Extract a deploy-stable label for a server action.

    Action hashes change between deploys, so we derive a label from the
    request body (queryKey, function args) which stays the same.
    """
    body = get_request_body(entry)
    if not body:
        return "action(no-body)"

    # React Query patterns: body contains queryKey like ["contacts","crm"]
    qk_match = re.search(r'"queryKey"\s*:\s*(\[[^\]]*\])', body)
    if qk_match:
        return f"action(qk={qk_match.group(1)})"

    # Plain args like [1,100] or [{"offset":0,...}]
    # Truncate for readability
    clean = body.strip()
    if len(clean) <= 40:
        return f"action({clean})"
    return f"action({clean[:40]}...)"


def get_request_label(entry: dict) -> str:
    """Build a human-readable label for a request."""
    action = get_action_name(entry)
    url = entry.get("request", {}).get("url", "")

    if action:
        body = get_request_body(entry)
        # Use truncated hash + body preview for display
        label = f"action:{action[:12]}"
        if body:
            label += f" body={body[:60]}"
        return label

    # For non-action requests, use path
    parsed = urlparse(url)
    path = parsed.path
    query = parsed.query
    if query:
        path += f"?{query[:40]}"
    return path


def get_request_body(entry: dict) -> str:
    """Extract request body text."""
    post = entry.get("request", {}).get("postData", {})
    return post.get("text", "")


def get_resource_type(entry: dict) -> str:
    return entry.get("_resourceType", "other")


def parse_har(filepath: str) -> dict:
    """Parse HAR file and return structured data."""
    path = Path(filepath)
    if not path.exists():
        print(f"Error: file not found: {filepath}", file=sys.stderr)
        sys.exit(1)
    if path.stat().st_size == 0:
        print(f"Error: file is empty: {filepath}", file=sys.stderr)
        sys.exit(1)

    try:
        with open(filepath) as f:
            har = json.load(f)
    except json.JSONDecodeError as e:
        print(f"Error: invalid JSON in {filepath}: {e}", file=sys.stderr)
        sys.exit(1)

    log = har.get("log", har)
    pages = log.get("pages", [])
    entries = log.get("entries", [])

    if not entries:
        print(f"Warning: no entries found in {filepath}", file=sys.stderr)

    return {"pages": pages, "entries": entries}


def build_requests(har_data: dict, page_idx: int = 0) -> list[dict]:
    """Build structured request list relative to page start."""
    pages = har_data["pages"]
    entries = har_data["entries"]

    if not pages:
        # No page info — use first entry as reference
        page_start_ms = parse_datetime(entries[0]["startedDateTime"]) if entries else 0
        page_ref = None
        page_timings = {}
    else:
        page = pages[min(page_idx, len(pages) - 1)]
        page_start_ms = parse_datetime(page["startedDateTime"])
        page_ref = page.get("id")
        page_timings = page.get("pageTimings", {})

    requests = []
    for i, entry in enumerate(entries):
        # Filter to selected page
        if page_ref and entry.get("pageref") != page_ref:
            continue

        start_ms = parse_datetime(entry["startedDateTime"])
        relative_start = start_ms - page_start_ms
        duration = get_duration_ms(entry)
        server_wait = get_server_wait_ms(entry)
        size = get_response_size(entry)
        method = entry.get("request", {}).get("method", "?")
        status = entry.get("response", {}).get("status", 0)
        url = entry.get("request", {}).get("url", "")
        action = get_action_name(entry)
        label = get_request_label(entry)
        stable_label = get_action_stable_label(entry) if action else None
        resource_type = get_resource_type(entry)
        body = get_request_body(entry)
        static = is_static_asset(entry)

        # Detailed timing breakdown from HAR timings object
        raw_timings = entry.get("timings", {})
        timing_breakdown = {
            "blocked": max(0, raw_timings.get("blocked", -1)),
            "dns": max(0, raw_timings.get("dns", -1)),
            "connect": max(0, raw_timings.get("connect", -1)),
            "ssl": max(0, raw_timings.get("ssl", -1)),
            "send": max(0, raw_timings.get("send", -1)),
            "wait": max(0, raw_timings.get("wait", -1)),
            "receive": max(0, raw_timings.get("receive", -1)),
            "queueing": max(0, raw_timings.get("_blocked_queueing", -1)),
        }

        # Extract useful response headers
        resp_headers = {h["name"].lower(): h["value"] for h in entry.get("response", {}).get("headers", [])}
        vercel_id = resp_headers.get("x-vercel-id", "")
        vercel_cache = resp_headers.get("x-vercel-cache", "")
        server_timing = resp_headers.get("server-timing", "")

        requests.append({
            "index": len(requests),
            "method": method,
            "status": status,
            "url": url,
            "label": label,
            "stable_label": stable_label,
            "action": action,
            "body": body,
            "resource_type": resource_type,
            "static": static,
            "start": relative_start,
            "duration": duration,
            "end": relative_start + duration,
            "server_wait": server_wait,
            "size": size,
            "timing": timing_breakdown,
            "vercel_id": vercel_id,
            "vercel_cache": vercel_cache,
            "server_timing": server_timing,
        })

    requests.sort(key=lambda r: r["start"])
    # Re-index after sort
    for i, r in enumerate(requests):
        r["index"] = i

    return requests, page_timings, page_start_ms


def apply_filters(requests: list[dict], args) -> list[dict]:
    """Apply CLI filters to request list."""
    result = requests

    if args.filter:
        pattern = args.filter.lower()
        result = [r for r in result if pattern in r["label"].lower() or pattern in r["url"].lower()]

    if args.method:
        m = args.method.upper()
        result = [r for r in result if r["method"] == m]

    if hasattr(args, "above") and args.above is not None:
        threshold = args.above
        result = [r for r in result if r["duration"] >= threshold]

    return result


def sort_requests(requests: list[dict], sort_field: str) -> list[dict]:
    key_map = {
        "start": lambda r: r["start"],
        "duration": lambda r: -r["duration"],
        "size": lambda r: -r["size"],
    }
    key_fn = key_map.get(sort_field, key_map["start"])
    return sorted(requests, key=key_fn)


def detect_chains(requests: list[dict], gap_threshold_ms: float = 20) -> list[list[int]]:
    """Detect sequential chains (request N starts within gap_threshold of N-1 ending)."""
    if not requests:
        return []

    chains = []
    current_chain = [requests[0]["index"]]

    for i in range(1, len(requests)):
        prev = requests[i - 1]
        curr = requests[i]
        gap = curr["start"] - prev["end"]
        if 0 <= gap <= gap_threshold_ms:
            current_chain.append(curr["index"])
        else:
            if len(current_chain) >= 2:
                chains.append(current_chain)
            current_chain = [curr["index"]]

    if len(current_chain) >= 2:
        chains.append(current_chain)

    return chains


def detect_duplicates(requests: list[dict]) -> dict[str, list[int]]:
    """Group requests by action hash or URL+method, return groups with >1 entry."""
    groups: dict[str, list[int]] = {}
    for r in requests:
        if r["action"]:
            key = f"action:{r['action']}"
        else:
            key = f"{r['method']}:{r['url']}"
        groups.setdefault(key, []).append(r["index"])
    return {k: v for k, v in groups.items() if len(v) > 1}


def format_request_table(requests: list[dict]) -> str:
    """Format requests as an aligned table."""
    if not requests:
        return "  (no matching requests)"

    lines = []
    header = f"{'#':<4} {'Start':>8} {'Dur':>8} {'End':>8} {'Method':<6} {'Status':<6} {'Size':>8}  Label"
    lines.append(header)
    lines.append("-" * len(header) + "----------")

    for r in requests:
        flag = ""
        if r["duration"] >= 1000:
            flag = " !! SLOW"
        elif r["duration"] >= 500:
            flag = " ! slow"

        lines.append(
            f"{r['index']:<4} "
            f"{'+' + format_ms(r['start']):>8} "
            f"{format_ms(r['duration']):>8} "
            f"{'+' + format_ms(r['end']):>8} "
            f"{r['method']:<6} "
            f"{r['status']:<6} "
            f"{format_size(r['size']):>8}  "
            f"{r['label']}{flag}"
        )

    return "\n".join(lines)


def cmd_summary(requests: list[dict], page_timings: dict, args):
    """Print a compact summary."""
    if not requests:
        print("No requests found.")
        return

    total_time = max(r["end"] for r in requests) - min(r["start"] for r in requests)
    total_size = sum(r["size"] for r in requests)
    post_count = sum(1 for r in requests if r["method"] == "POST")
    get_count = sum(1 for r in requests if r["method"] == "GET")

    dcl = page_timings.get("onContentLoad", 0)
    onload = page_timings.get("onLoad", 0)

    print(f"Page timings: DOMContentLoaded={format_ms(dcl)}  onLoad={format_ms(onload)}")
    print(f"Requests: {len(requests)} total ({get_count} GET, {post_count} POST)  "
          f"Total size: {format_size(total_size)}")
    print(f"Waterfall: {format_ms(min(r['start'] for r in requests))} → "
          f"{format_ms(max(r['end'] for r in requests))} "
          f"({format_ms(total_time)} span)")
    print()

    # Top bottlenecks
    slow = sorted(requests, key=lambda r: -r["duration"])[:5]
    slow = [r for r in slow if r["duration"] >= 100]
    if slow:
        print("Top bottlenecks:")
        for r in slow:
            print(f"  #{r['index']} {format_ms(r['duration']):>8}  "
                  f"(wait: {format_ms(r['server_wait'])})  {r['label'][:70]}")
        print()

    # Chains
    chains = detect_chains(requests)
    if chains:
        print("Sequential chains:")
        for chain in chains:
            labels = " -> ".join(f"#{i}" for i in chain)
            chain_reqs = [r for r in requests if r["index"] in chain]
            chain_dur = max(r["end"] for r in chain_reqs) - min(r["start"] for r in chain_reqs)
            print(f"  {labels}  ({format_ms(chain_dur)})")
        print()

    # Duplicates
    dupes = detect_duplicates(requests)
    if dupes:
        print("Duplicates:")
        for key, indices in dupes.items():
            print(f"  {key[:60]}  called {len(indices)}x (#{', #'.join(str(i) for i in indices)})")


def cmd_requests(requests: list[dict], args):
    """Print full request table."""
    filtered = apply_filters(requests, args)
    sorted_reqs = sort_requests(filtered, args.sort)
    print(format_request_table(sorted_reqs))


def cmd_chains(requests: list[dict], args):
    """Print detected sequential chains with detail."""
    chains = detect_chains(requests)
    if not chains:
        print("No sequential chains detected (gap threshold: 20ms).")
        return

    for ci, chain in enumerate(chains):
        chain_reqs = [r for r in requests if r["index"] in chain]
        chain_dur = max(r["end"] for r in chain_reqs) - min(r["start"] for r in chain_reqs)
        print(f"Chain {ci + 1}: {len(chain)} requests, {format_ms(chain_dur)} total")
        for r in chain_reqs:
            prev = [rr for rr in chain_reqs if rr["index"] == r["index"] - 1]
            gap = ""
            if prev:
                g = r["start"] - prev[0]["end"]
                gap = f"  (gap: {format_ms(g)})"
            print(f"  #{r['index']} +{format_ms(r['start'])} {format_ms(r['duration']):>8}  "
                  f"{r['label'][:60]}{gap}")
        print()


def cmd_bottlenecks(requests: list[dict], args):
    """Print requests above duration threshold."""
    threshold = args.above or 500
    slow = [r for r in requests if r["duration"] >= threshold]
    slow.sort(key=lambda r: -r["duration"])

    if not slow:
        print(f"No requests above {threshold}ms.")
        return

    print(f"Requests above {threshold}ms ({len(slow)} found):\n")
    for r in slow:
        print(f"  #{r['index']} {format_ms(r['duration']):>8}  "
              f"wait={format_ms(r['server_wait'])}  "
              f"size={format_size(r['size'])}  "
              f"{r['label'][:60]}")


def cmd_duplicates(requests: list[dict], args):
    """Print duplicate request groups."""
    dupes = detect_duplicates(requests)
    if not dupes:
        print("No duplicate requests detected.")
        return

    for key, indices in dupes.items():
        reqs = [r for r in requests if r["index"] in indices]
        total_dur = sum(r["duration"] for r in reqs)
        print(f"{key[:70]}")
        print(f"  Called {len(indices)}x  Total duration: {format_ms(total_dur)}")
        for r in reqs:
            print(f"    #{r['index']} +{format_ms(r['start'])} {format_ms(r['duration']):>8}")
        print()


def cmd_request_detail(requests: list[dict], index: int):
    """Print full detail for a single request."""
    matches = [r for r in requests if r["index"] == index]
    if not matches:
        print(f"Request #{index} not found (valid range: 0-{len(requests) - 1}).")
        return

    r = matches[0]
    print(f"Request #{r['index']}")
    print(f"  Method:      {r['method']}")
    print(f"  Status:      {r['status']}")
    print(f"  URL:         {r['url']}")
    print(f"  Label:       {r['label']}")
    print(f"  Type:        {r['resource_type']}")
    print(f"  Start:       +{format_ms(r['start'])}")
    print(f"  Duration:    {format_ms(r['duration'])}")
    print(f"  End:         +{format_ms(r['end'])}")
    print(f"  Size:        {format_size(r['size'])}")
    if r["action"]:
        print(f"  Action:      {r['action']}")
    if r["body"]:
        body = r["body"][:200]
        if len(r["body"]) > 200:
            body += "..."
        print(f"  Body:        {body}")

    # Timing breakdown
    t = r.get("timing", {})
    parts = []
    for key in ["queueing", "blocked", "dns", "connect", "ssl", "send", "wait", "receive"]:
        v = t.get(key, 0)
        if v > 0.5:  # Only show non-trivial phases
            parts.append(f"{key}={format_ms(v)}")
    if parts:
        print(f"  Timing:      {' → '.join(parts)}")

    # Infrastructure headers
    if r.get("vercel_id"):
        print(f"  Vercel ID:   {r['vercel_id']}")
    if r.get("vercel_cache"):
        print(f"  Vercel cache: {r['vercel_cache']}")
    if r.get("server_timing"):
        print(f"  Server-Timing: {r['server_timing']}")


def cmd_diff(file1: str, file2: str, args):
    """Compare two HAR files and output deltas."""
    har1 = parse_har(file1)
    har2 = parse_har(file2)
    reqs1, pt1, _ = build_requests(har1, args.page)
    reqs2, pt2, _ = build_requests(har2, args.page)

    include_assets = getattr(args, "include_assets", False)

    # Page timings
    dcl1 = pt1.get("onContentLoad", 0)
    dcl2 = pt2.get("onContentLoad", 0)
    ol1 = pt1.get("onLoad", 0)
    ol2 = pt2.get("onLoad", 0)

    print(f"{'':30} {'Before':>10} {'After':>10} {'Delta':>10}")
    print(f"{'DOMContentLoaded':30} {format_ms(dcl1):>10} {format_ms(dcl2):>10} {format_ms(dcl2 - dcl1):>10}")
    print(f"{'onLoad':30} {format_ms(ol1):>10} {format_ms(ol2):>10} {format_ms(ol2 - ol1):>10}")

    span1 = (max(r["end"] for r in reqs1) - min(r["start"] for r in reqs1)) if reqs1 else 0
    span2 = (max(r["end"] for r in reqs2) - min(r["start"] for r in reqs2)) if reqs2 else 0
    print(f"{'Waterfall span':30} {format_ms(span1):>10} {format_ms(span2):>10} {format_ms(span2 - span1):>10}")
    print(f"{'Request count':30} {len(reqs1):>10} {len(reqs2):>10} {len(reqs2) - len(reqs1):>+10}")

    total1 = sum(r["size"] for r in reqs1)
    total2 = sum(r["size"] for r in reqs2)
    print(f"{'Total size':30} {format_size(total1):>10} {format_size(total2):>10} {format_size(abs(total2 - total1)):>10}")

    if not include_assets:
        static1 = sum(1 for r in reqs1 if r["static"])
        static2 = sum(1 for r in reqs2 if r["static"])
        print(f"\n(Hiding {static1}/{static2} static assets. Use --include-assets to show all.)")
    print()

    # Group by stable key: stable_label for actions, method:path for others.
    # This survives deploy hash changes.
    def diff_key(r: dict) -> str:
        if r["stable_label"]:
            return r["stable_label"]
        parsed = urlparse(r["url"])
        return f"{r['method']}:{parsed.path}"

    def group_for_diff(reqs, skip_static: bool):
        groups: dict[str, list[dict]] = {}
        for r in reqs:
            if skip_static and r["static"]:
                continue
            key = diff_key(r)
            groups.setdefault(key, []).append(r)
        return groups

    g1 = group_for_diff(reqs1, not include_assets)
    g2 = group_for_diff(reqs2, not include_assets)
    all_keys = sorted(set(g1.keys()) | set(g2.keys()))

    changes = []
    for key in all_keys:
        r1 = g1.get(key, [])
        r2 = g2.get(key, [])
        count1, count2 = len(r1), len(r2)
        dur1 = sum(r["duration"] for r in r1)
        dur2 = sum(r["duration"] for r in r2)

        if count1 != count2 or abs(dur1 - dur2) > 50:
            changes.append((key[:55], count1, count2, dur1, dur2))

    if changes:
        print("Changed requests:")
        print(f"  {'Action/URL':<55} {'#Bef':>5} {'#Aft':>5} {'Dur Bef':>9} {'Dur Aft':>9} {'Delta':>9}")
        for key, c1, c2, d1, d2 in changes:
            delta = d2 - d1
            sign = "+" if delta > 0 else ""
            print(f"  {key:<55} {c1:>5} {c2:>5} {format_ms(d1):>9} {format_ms(d2):>9} {sign}{format_ms(delta):>8}")
    else:
        print("No significant changes in individual requests.")

    # Chain comparison (exclude static assets for cleaner output)
    non_static1 = [r for r in reqs1 if include_assets or not r["static"]]
    non_static2 = [r for r in reqs2 if include_assets or not r["static"]]
    chains1 = detect_chains(non_static1)
    chains2 = detect_chains(non_static2)
    print(f"\nSequential chains: {len(chains1)} before -> {len(chains2)} after")

    # Duplicate comparison (use stable keys)
    def detect_dupes_stable(reqs):
        groups: dict[str, list[int]] = {}
        for r in reqs:
            if not include_assets and r["static"]:
                continue
            key = diff_key(r)
            groups.setdefault(key, []).append(r["index"])
        return {k: v for k, v in groups.items() if len(v) > 1}

    dupes1 = detect_dupes_stable(reqs1)
    dupes2 = detect_dupes_stable(reqs2)
    if dupes1 or dupes2:
        print(f"Duplicate groups: {len(dupes1)} before -> {len(dupes2)} after")
        for key in sorted(set(dupes1.keys()) | set(dupes2.keys())):
            c1 = len(dupes1.get(key, []))
            c2 = len(dupes2.get(key, []))
            if c1 != c2:
                print(f"  {key[:55]}: {c1}x -> {c2}x")


def main():
    parser = argparse.ArgumentParser(
        description="HAR file analyzer for LLM consumption",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("file", help="HAR file to analyze")
    parser.add_argument("file2", nargs="?", help="Second HAR file for --diff")

    # Modes
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--summary", action="store_true", default=True, help="Summary overview (default)")
    mode.add_argument("--requests", action="store_true", help="Full request table")
    mode.add_argument("--chains", action="store_true", help="Sequential chains")
    mode.add_argument("--bottlenecks", action="store_true", help="Slow requests")
    mode.add_argument("--duplicates", action="store_true", help="Duplicate requests")
    mode.add_argument("--request", type=int, metavar="N", help="Detail for request #N")
    mode.add_argument("--diff", action="store_true", help="Compare two HAR files")

    # Filters
    parser.add_argument("--filter", help="Filter by URL/action substring")
    parser.add_argument("--method", help="Filter by HTTP method")
    parser.add_argument("--above", type=float, help="Duration threshold in ms")
    parser.add_argument("--sort", choices=["start", "duration", "size"], default="start")
    parser.add_argument("--page", type=int, default=0, help="Page index for multi-page HARs")
    parser.add_argument("--include-assets", action="store_true",
                        help="Include static assets (JS/CSS/fonts/images) in diff output")

    args = parser.parse_args()

    if args.diff:
        if not args.file2:
            parser.error("--diff requires two HAR files")
        cmd_diff(args.file, args.file2, args)
        return

    har_data = parse_har(args.file)
    requests, page_timings, _ = build_requests(har_data, args.page)

    if args.request is not None:
        cmd_request_detail(requests, args.request)
    elif args.chains:
        cmd_chains(requests, args)
    elif args.bottlenecks:
        cmd_bottlenecks(requests, args)
    elif args.duplicates:
        cmd_duplicates(requests, args)
    elif args.requests:
        cmd_requests(requests, args)
    else:
        cmd_summary(requests, page_timings, args)


if __name__ == "__main__":
    main()
