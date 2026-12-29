# Advanced Pentest Workflows

Once you move past an initial `quick` sweep, `wordlist-gen` shines on target-specific business logic, discovered endpoints, historical backups, and iterative feedback loops.

---

## 1. Domain-Object Function, RPC & API Fuzzing

Many web apps expose custom endpoints or query-routed handlers built around unique business nouns — e.g.:

```text
/api/?function=get_apple.php
/api/v1/invoices/export
/graphql -> mutation { deleteWorkOrder(...) }
```

Use **`--object` (`-O`)** to supply the domain nouns you observe in Burp traffic or JS bundles, and lock **`--style`** to the app's naming convention so you don't waste requests on mismatched casing:

```bash
# PHP query-routed script functions (?function=get_apple.php)
./wordlist-gen generate \
  -O apple -O "work order" \
  -t php -c function --style snake --tier small \
  | ffuf -u "https://target.example/api/?function=FUZZ" -w -

# GraphQL query/mutation & input names (camelCase + PascalCase)
./wordlist-gen generate -O apple -O invoice -t graphql -c function --tier medium

# ASP.NET WebForms / ASMX / ASHX handlers (PascalCase)
./wordlist-gen generate -O invoice -t iis-asp -c function,api --style pascal

# Object-scoped query/JSON parameter fuzzing (apple_id, appleId, selected_apple, apple_file)
./wordlist-gen generate -O apple -c param --style snake --tier medium
```

Multi-word objects (`"credit card"`, `"work order"`) are automatically singularized, pluralized (`credit_cards`, `CreditCards`), and decomposed into head nouns (`card`, `order`) as weighted fallbacks.

---

## 2. Mutating Discovered Paths & Auto-Extracting Sibling Objects

If you already crawled or fuzzed live endpoints (say from Burp sitemap, `katana`, or `ffuf`), pass them to `--mutate-paths` (file) or `--mutate-url` (inline):

```bash
./wordlist-gen generate \
  --mutate-paths discovered_urls.txt \
  -t php -c path,function --style snake --tier small
```

Two things happen automatically:

1. **Bound in-place file mutations (zero cross-contamination):**
   `admin/export_invoice.php` generates `admin/export_invoice.php.bak`, `admin/export_invoice.php~`, `admin/.export_invoice.php.swp`, `admin/export_invoice_old.php`, `admin/export_invoice_2026.php`, etc. Multiple files never cross-mix directories or extensions.
2. **Automatic `verb + object` extraction (including query parameters!):**
   Seeing `/api/?function=get_apple.php` or `admin/export_invoice.php` automatically extracts `apple` and `invoice` as domain objects — immediately generating sibling handlers (`delete_apple.php`, `update_apple.php`, `approve_invoice.php`, `list_apples.php`). Disable extraction with `--no-extract-objects` if you only want file-backup mutations.

---

## 3. Targeted Date Windows for Cron & Release Backups

When you know an app's deployment window, copyright year, or incident timeframe (e.g. from JS headers or `Last-Modified`), constrain `{date}` slots explicitly instead of guessing random dates:

```bash
./wordlist-gen generate \
  --name acme.com --name payhub \
  --categories backup,archive,database \
  --date-range 2025-10-01:2026-12-20 \
  --tier medium --limit 3000
```

Or check the last *N* days of nightly cron dumps:

```bash
./wordlist-gen generate --name billing --categories backup,database --recent-days 30 --tier medium
```

---

## 4. Companion Ecosystem Integration

### Subtracting Static Lists (`~/projects/wordlists`)
Avoid re-testing paths you already ran with a static wordlist by passing `--exclude` (repeatable):

```bash
./wordlist-gen generate \
  --name "Acme Billing" --tech spring --tier medium \
  --exclude ~/projects/wordlists/discovery/paths/medium.txt \
  -o rendered/acme-delta.txt
```

You can also sync extra tech extensions and AEM selectors from `~/projects/wordlists/discovery/tech/` into your local SQLite slots (merged into `medium`/`large` tiers so `small` stays lean):

```bash
./wordlist-gen db sync-wordlists
```

### Empirical Pattern Weight Tuning (`ffuf` + `wordlist-eval`)

**Deprecated compatibility workflow.** New integrations should keep scanner results
and confirmation outside this repository and use [offline automation](automation.md).
The commands below remain available for existing local workflows; automation does
not read their telemetry. Scanner matches alone do not establish confirmed findings.
Emit a `.jsonl` provenance file alongside your wordlist so real findings feed back into `pattern_telemetry` and organically boost patterns that actually hit in your engagements:

```bash
# 1. Generate with provenance metadata
./wordlist-gen generate --name acme.com -t php --tier medium --format jsonl -o rendered/acme.jsonl

# 2. Extract plain words for ffuf and save ffuf JSON results
python3 -c 'import json, sys; [print(json.loads(l)["word"]) for l in sys.stdin]' \
  < rendered/acme.jsonl \
  | ffuf -u "https://acme.com/FUZZ" -w - -of json -o rendered/ffuf.json

# 3. Feed hits back into SQLite pattern telemetry
./wordlist-gen feedback ingest --provenance rendered/acme.jsonl --ffuf rendered/ffuf.json
```

You can also ingest a simple newline-delimited list of confirmed hits with `--hits confirmed_hits.txt`.
