# analyzing-har-files

An [Agent Skill](https://github.com/agentskills/agentskills) for analyzing HAR (HTTP Archive) files exported from browser DevTools.

Identifies request waterfalls, sequential chains, bottlenecks, duplicate requests, and compares before/after captures.

The output is designed to strike a balance between expressiveness and token usage minimisation — computation happens in the script, so the agent interprets structured results instead of parsing raw JSON.

## Install

### With skillfish (any supported agent)

```bash
npx skillfish add okomarov/analyzing-har-files
```

### Manual

Copy `SKILL.md` and `parse-har.py` into your agent's skill directory:

| Agent | Skill directory |
|-------|----------------|
| Claude Code | `.claude/skills/analyzing-har-files/` |
| Cursor | `.cursor/skills/analyzing-har-files/` |
| Other | Wherever your agent reads skill files from |

## What it does

Parses HAR files with a Python script (stdlib only, zero dependencies) and outputs compact, structured summaries. The script handles all computation (timing correlation, chain detection, deduplication) so the agent receives only actionable findings — not raw data.

### Modes

| Flag | Output | Token cost |
|------|--------|------------|
| *(default)* | Summary: page timings, top bottlenecks, chains, duplicates | Low |
| `--bottlenecks` | Requests above threshold (default 500ms) | Low |
| `--chains` | Sequential waterfall chains with gaps | Low |
| `--duplicates` | Repeated requests grouped by action/URL | Low |
| `--request N` | Full detail for a single request | Low |
| `--requests` | Full request table | Medium |
| `--diff` | Before/after comparison (static assets filtered) | Low |

### Example output

**Summary:**
```
Page timings: DOMContentLoaded=153ms  onLoad=277ms
Requests: 83 total (74 GET, 9 POST)  Total size: 1.7MB
Waterfall: +6ms → 2.2s (2.2s span)

Top bottlenecks:
  #78    644ms  (wait: 585ms)  action:00b41300e5c1 body=[{"queryKey":["contacts","crm"]...
  #64    329ms  (wait: 309ms)  action:7069bef92c60 body=[1,100]

Sequential chains:
  #64 -> #77 -> #78 -> #79 -> #82  (1.5s)

Duplicates:
  (none)
```

**Diff (before/after comparison):**
```
                                   Before      After      Delta
DOMContentLoaded                    174ms      153ms      -21ms
onLoad                              329ms      277ms      -52ms
Waterfall span                       2.9s       2.2s     -749ms
Request count                          85         83         -2

Changed requests:
  Action/URL                                       #Bef  #Aft   Dur Bef   Dur Aft     Delta
  action([])                                          3     1     411ms     133ms   -277ms
  action([1,100])                                     1     1     434ms     329ms   -106ms
  action(qk=["contacts","crm"])                       1     1     958ms     644ms   -314ms
```

## Features

- **Next.js aware**: Detects `Next-Action` headers and labels server actions by queryKey or body args (deploy-stable labels that survive hash changes)
- **Waterfall detection**: Identifies sequential chains where requests queue behind each other
- **Duplicate detection**: Groups repeated requests by action/URL
- **Static asset filtering**: `--diff` hides JS/CSS/font/image churn by default (`--include-assets` to show)
- **Progressive disclosure**: Start with the summary, drill into specifics only as needed

## Getting a HAR file

See [EXPORTING-HAR.md](EXPORTING-HAR.md) for step-by-step instructions for Chrome, Firefox, and Safari.

## Requirements

- Python 3.10+ (stdlib only, no pip install needed)

## Standalone usage

The script works independently of any agent:

```bash
python parse-har.py recording.har
python parse-har.py recording.har --bottlenecks --above 200
python parse-har.py recording.har --requests --method POST --sort duration
python parse-har.py before.har after.har --diff
```

## License

MIT
