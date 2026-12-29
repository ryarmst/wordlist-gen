# wordlist-gen

Target-specific wordlist generator for web security testing. Builds ranked, budget-aware wordlists from **app names**, **domains**, **domain objects**, and **discovered paths** using a weighted SQLite pattern database — zero external dependencies (Python 3.10+ stdlib).

> **Full Documentation:** [`docs/`](docs/index.md) *(GitHub Pages: `https://ryarmst.github.io/wordlist-gen/`)*

## Quick Start

```bash
cd ~/projects/wordlist-gen

# 1. Interactive TUI (live ranked preview, tech multi-select, pattern browser)
./wordlist-gen

# 2. One-word / one-domain Quick-Hit (bounty-proven high-yield patterns only)
./wordlist-gen quick acme.com | ffuf -u "https://acme.com/FUZZ" -w -
./wordlist-gen quick someapp --preview

# 3. Domain-object function fuzzing (e.g. /api/?function=get_apple.php)
./wordlist-gen quick apple -c function -t php --style snake \
  | ffuf -u "https://target.example/api/?function=FUZZ" -w -
```

## Core Commands

| Command | Purpose |
| --- | --- |
| `./wordlist-gen` | Launch interactive 3-tab TUI (`[p]` toggles Quick-Hit mode) |
| `./wordlist-gen quick <word\|domain>` | Run curated high-yield patterns on a single word, domain, or object |
| `./wordlist-gen generate ...` | Full generator (`--name`, `--object`, `--mutate-paths`, `--tech`, `--tier`, `--exclude`) |
| `./wordlist-gen preview ...` | Inspect ranked scores, expanded names, and contributing patterns |
| `./wordlist-gen patterns list` | Browse/filter patterns (`--tag quick`, `--context`, `--tech`, `validate`) |

## Common Examples

```bash
# Quick-hit a WordPress target (auto-includes php + mysql patterns)
./wordlist-gen quick acme.com -t wordpress -o rendered/acme-quick.txt

# Deeper path hunt subtracting static ~/projects/wordlists entries
./wordlist-gen generate --name "Acme Billing" --tech spring --tier medium \
  --exclude ~/projects/wordlists/discovery/paths/medium.txt

# Mutate discovered URLs and extract sibling verb+object functions
./wordlist-gen generate --mutate-url "/api/?function=get_apple.php" --tech php -c path,function
```

## Documentation

- [Getting Started & Quick-Hit Guide](docs/quick-hits.md)
- [Interactive TUI & CLI Reference](docs/tui-and-cli.md)
- [Advanced Pentest Workflows](docs/advanced-workflows.md)
- [Pattern DSL & Custom Patterns](docs/pattern-dsl.md)
- [Architecture & Ranking Spec](DESIGN.md)
- [Deterministic offline automation and manifests](docs/automation.md)
