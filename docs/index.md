# wordlist-gen

**Target-specific, ranked wordlist generation for web application security testing.**

Static wordlists cannot guess target-specific names: `acme.com.zip`, `application-payhub.yml`, `wp-config-acme.php.bak`, or `/api/?function=delete_apple.php`. `wordlist-gen` turns application names, domains, domain objects, and discovered URLs into compact, high-signal wordlists ranked by real-world likelihood.

## Why It's Fast to Use

- **Zero dependencies:** Pure Python 3.10+ stdlib (`sqlite3`, `curses`, `json`) — clone and run immediately.
- **One-word Quick-Hit mode:** `./wordlist-gen quick acme.com` runs only the highest-yield, bounty-proven patterns.
- **Interactive TUI + pipe-friendly CLI:** Explore and tweak live in the terminal UI, or pipe directly into `ffuf` and export clean UTF-8/LF files for Burp Intruder.
- **No combinatorial explosion:** A lazy best-first priority queue emits the highest-probability candidates first for any size budget (`small`, `medium`, `large`, or `--limit N`).

## 30-Second Quick Start

```bash
git clone git@github.com:ryarmst/wordlist-gen.git
cd wordlist-gen

# Interactive 3-tab TUI (auto-builds SQLite DB on first launch)
./wordlist-gen

# Single-domain high-yield backup/config sniper -> ffuf
./wordlist-gen quick acme.com | ffuf -u "https://acme.com/FUZZ" -w -

# Single-object function discovery (e.g. /api/?function=get_apple.php)
./wordlist-gen quick apple -c function -t php --style snake \
  | ffuf -u "https://target.example/api/?function=FUZZ" -w -
```

## Where to Go Next

- **[Quick-Hit Mode](quick-hits.md)** — Single-word/domain usage and the 14 bounty-proven core patterns.
- **[TUI & CLI Reference](tui-and-cli.md)** — Every TUI shortcut and CLI flag.
- **[Advanced Workflows](advanced-workflows.md)** — Domain-object RPC/API fuzzing, discovered-path mutation, date windows, static list exclusion, and `ffuf` hit feedback.
- **[Pattern DSL & Customizing](pattern-dsl.md)** — Writing and validating your own templates and slot packs.
- **[Architecture & Ranking](architecture.md)** — How lazy best-first expansion, tech implications, and SQLite telemetry work.
- **[Offline Automation](automation.md)** — Explicit inputs, reproducible source-pack generation, and manifests for external callers.
