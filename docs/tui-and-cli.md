# Interactive TUI & CLI Reference

`wordlist-gen` offers both an interactive terminal workbench and a scriptable CLI backed by the exact same generation engine.

## Interactive TUI

Run `./wordlist-gen` with no arguments (or pre-populate fields with `./wordlist-gen ui --name acme.com --tech php`):

### Tab 1: `[1] Workbench`
Split-pane view: target configuration on the left, live ranked preview on the right.

| Key | Action |
| --- | --- |
| `↑` / `↓` or `j` / `k` | Move between config fields |
| `Enter` / `Space` | Edit or cycle highlighted field |
| `n` / `o` / `m` | Edit App/Domain names, Domain Objects, or Mutate Paths |
| `p` | Toggle **Quick-Hit preset** (`QUICK` vs `all patterns`) |
| `c` / `t` | Multi-select **Contexts** or **Tech Stack** (shows `[+]` implied stacks live) |
| `r` / `s` / `l` / `d` | Cycle Tier, cycle Naming Style, set Word Limit, set Date Range |
| `x` | Pick a static exclusion wordlist (auto-detects `~/projects/wordlists`) |
| `[` / `]` or `PgUp`/`PgDn` | Scroll live preview pane |
| `v` | Toggle scores & pattern IDs in preview |
| `e` | Export `.txt` or `.jsonl` provenance file |
| `g` | Show exact reproducible CLI & `ffuf` commands |

### Tab 2: `[2] Pattern DB`
Browse, search, toggle, and extend your SQLite pattern database without leaving the terminal.

| Key | Action |
| --- | --- |
| `/` | Live search across ID, template, category, and description |
| `p` / `c` / `t` / `f` | Filter by `quick` tag, context, tech, or enabled-only |
| `Space` | Toggle pattern enabled/disabled (saved in SQLite) |
| `Enter` | View pattern metadata, telemetry stats, and live samples |
| `a` / `D` | Add custom user pattern (with syntax check) / delete user pattern |
| `S` / `W` | Re-sync JSON packs / sync `~/projects/wordlists` extensions |

### Tab 3: `[3] Inspector`
Live breakdown of weighted **App Name** variants, **Domain Object** singular/plural/casing forms, and parsed **Mutate Paths** (with auto-extracted `verb + object` detections).

!!! note "Non-TTY fallback"
    If run over a dumb terminal or via `./wordlist-gen wizard`, a plain-text prompt wizard runs automatically.

---

## Scriptable CLI Reference

### `quick` (alias: `q`)
Single-word or single-domain high-yield generation using only `quick`-tagged patterns.

```bash
./wordlist-gen quick <target> [target ...] \
  [-t TECH] [-c CONTEXT] [--style STYLE] [--limit 100] \
  [--exact] [--exclude FILE] [--preview] [--top 40] \
  [-o FILE] [--format txt|jsonl]
```

### `generate` (alias: `gen`)
Full wordlist generator supporting every input dimension, tier, date window, and exclusion option.

```bash
./wordlist-gen generate \
  [-n NAME ...] [-O OBJECT ...] \
  [--mutate-paths FILE] [--mutate-url URL ...] [--no-extract-objects] \
  [-t TECH ...] [-c CONTEXT ...] [--categories CAT ...] [--tag TAG | --quick] \
  [--style auto|all|snake|camel|pascal|kebab|dot|flat] \
  [--tier small|medium|large] [--limit N] \
  [--date-range YYYY-MM-DD:YYYY-MM-DD] [--recent-days N] \
  [--exact-names] [--exclude FILE ...] [--with-leading-slash] \
  [--format txt|jsonl] [-o FILE]
```

**Default tier budgets:** `small` = 500, `medium` = 5,000, `large` = 25,000 (override anytime with `--limit`).

### `preview` & `names`
```bash
# Ranked table + active/implied tech summary + top contributing patterns
./wordlist-gen preview --name "Acme Portal" --tech spring --tier small --top 25

# Inspect expanded name variants and object inflections without generating
./wordlist-gen names --name app.acme.com --object "credit card" --tech spring
```

### `patterns`, `tech`, `db`, & `feedback`
```bash
./wordlist-gen tech list                                  # Registered stacks & implies
./wordlist-gen patterns list [--tag quick] [-c CTX] [-t TECH] [--search STR]
./wordlist-gen patterns show <pattern_id>
./wordlist-gen patterns enable|disable|delete <pattern_id>
./wordlist-gen patterns validate                          # Lint all templates & slots
./wordlist-gen db info                                    # DB counts by context
./wordlist-gen db sync                                    # Recompile patterns/*.json
./wordlist-gen db sync-wordlists                          # Import ~/projects/wordlists exts
./wordlist-gen feedback ingest --provenance FILE --ffuf FFUF_JSON
```
