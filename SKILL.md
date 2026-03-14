---
name: analyzing-har-files
description: Analyzes HAR (HTTP Archive) files exported from browser DevTools. Identifies request waterfalls, sequential chains, bottlenecks, duplicate requests, and compares before/after captures. Use when the user mentions HAR files, network traces, page load performance, or request waterfall analysis.
---

# HAR File Analyzer

Parses HAR files with a Python script (stdlib only, no dependencies) to produce compact summaries. Start with `--summary` and drill into specifics only as needed.

## Commands

All commands use the script at `parse-har.py` relative to this skill directory.

```bash
# Overview (default — always start here)
python parse-har.py <file.har>

# Drill into specifics
python parse-har.py <file.har> --bottlenecks          # Requests above 500ms
python parse-har.py <file.har> --bottlenecks --above 200  # Custom threshold
python parse-har.py <file.har> --chains                # Sequential waterfall chains
python parse-har.py <file.har> --duplicates            # Repeated requests
python parse-har.py <file.har> --request 3             # Full detail for request #3

# Full request table (higher token cost — use sparingly)
python parse-har.py <file.har> --requests
python parse-har.py <file.har> --requests --method POST
python parse-har.py <file.har> --requests --filter checkUserStatus
python parse-har.py <file.har> --requests --sort duration

# Compare two captures (static assets hidden by default)
python parse-har.py before.har after.har --diff
python parse-har.py before.har after.har --diff --include-assets
```

## Workflow

1. Run `--summary` first to get page timings, top bottlenecks, chains, and duplicates
2. If bottlenecks found, use `--request N` for detail on the slowest requests
3. If chains found, use `--chains` to see the full sequential waterfall
4. For before/after comparison, use `--diff` which hides static asset noise and uses deploy-stable labels (queryKey from body instead of action hashes)

## Interpretation notes

- **Sequential chains on localhost**: HTTP/1.1 has a 6-connection-per-host limit. Next.js server actions all POST to the same URL, so they serialize. Production HTTP/2 parallelizes these — flag this distinction.
- **Large payloads (>1MB)**: Suggest pagination or field selection.
- **High server wait (>500ms)**: Points to slow DB queries or upstream API calls, not network issues.
- **Duplicate requests**: Often fixable with request deduplication (e.g., React Query cache, refs).
