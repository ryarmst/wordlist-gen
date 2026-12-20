# wordlist-gen

Target-specific wordlist generator companion to [`~/projects/wordlists`](../wordlists). Builds ranked, budget-aware wordlists from **application names**, **domain objects/entities**, **discovered paths**, and **selected technology stacks** using a weighted SQLite pattern database.

Includes both an **interactive TUI** (live preview workbench + pattern explorer) and a **scriptable CLI** for piping straight into `ffuf` or exporting lists for Burp Intruder.

## Quick Start

```bash
cd ~/projects/wordlist-gen

# Launch the interactive TUI (auto-syncs patterns DB on first run)
./wordlist-gen

# Or generate directly from the CLI:
# 1) App-named backups & configs for a Spring app
./wordlist-gen generate --name "Acme Portal" --name acmepay --tech spring --context path --tier small

# 2) Function/action names for unique domain objects (e.g. /api/?function=get_apple.php)
./wordlist-gen generate --object apple --tech php --context function --style snake --tier small \
  | ffuf -u "https://target.example/api/?function=FUZZ" -w -

# 3) Mutate discovered paths & extract sibling verb/object functions
./wordlist-gen generate --mutate-paths discovered.txt --extract-objects --tech php --context path,function

# 4) Inspect ranked scores & pattern IDs before running
./wordlist-gen preview --name acme --object apple --tech php --context path,function --tier small
```

## Documentation
- Full architecture, DSL grammar, SQLite schema, and best-first algorithm: [`DESIGN.md`](DESIGN.md)
