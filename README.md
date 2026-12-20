# wordlist-gen

Target-specific wordlist generator companion to [`~/projects/wordlists`](../wordlists). Builds ranked, budget-aware wordlists from **application names**, **domain objects/entities**, **discovered paths**, and **selected technology stacks** using a weighted SQLite pattern database.

Includes both an **interactive TUI** (live preview workbench + pattern explorer) and a **scriptable CLI** for piping straight into `ffuf` or exporting lists for Burp Intruder.

## Quick Start

```bash
cd ~/projects/wordlist-gen

# Launch the interactive TUI (press [p] to toggle Quick-Hit bounty preset)
./wordlist-gen

# 1) Single-word / single-domain Quick-Hit sniper (bounty-proven high-yield patterns only)
./wordlist-gen quick acme.com | ffuf -u "https://acme.com/FUZZ" -w -
./wordlist-gen quick someapp --preview
./wordlist-gen quick app.acme.com -t wordpress --limit 100

# 2) App-named backups & configs for a Spring app
./wordlist-gen generate --name "Acme Portal" --name acmepay --tech spring --context path --tier small

# 3) Function/action names for unique domain objects (e.g. /api/?function=get_apple.php)
./wordlist-gen quick apple -c function -t php --style snake \
  | ffuf -u "https://target.example/api/?function=FUZZ" -w -

# 4) Mutate discovered paths & extract sibling verb/object functions
./wordlist-gen generate --mutate-paths discovered.txt --tech php --context path,function

# 5) Inspect ranked scores, pattern IDs, or list only quick-hit patterns
./wordlist-gen patterns list --tag quick
./wordlist-gen preview --name acme --object apple --tech php --context path,function --tier small
```

## Documentation
- Full architecture, DSL grammar, SQLite schema, and best-first algorithm: [`DESIGN.md`](DESIGN.md)
