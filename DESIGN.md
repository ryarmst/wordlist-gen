# wordlist-gen — Design Specification

A companion tool to [`~/projects/wordlists`](../wordlists) that generates **target-specific, ranked, budget-aware wordlists** from application names, domain objects/entities, discovered assets, and selected technology stacks using a weighted pattern database — accessible via both an **interactive TUI** and a **scriptable CLI**.

---

## 1. Problem Statement & Core Goals

Static wordlists (even curated 350k lists) cannot predict **target-specific identifiers**:

- **App-named backups, archives, & configs:** `acme-billing.bak`, `billing_20261201_2.sql.gz`, `application-acme.yml`, `wp-config-acme.php~`
- **Staging & internal clones:** `acme-portal-uat`, `api-payhub-dev`, `old-checkout/`
- **Domain-object functions, RPC actions, & handlers:** `/api/?function=get_apple.php`, `delete_apple.php`, `exportInvoices`, `UpdateOrder.aspx`, `apple.approve`, `ajax_load_apples.php`
- **Object-driven REST/GraphQL routes & parameters:** `api/v1/apples/export`, `admin/api/invoices/bulk_delete`, `apple_id`, `appleId`, `selected_apple`, `include_apples`
- **Tech-specific artifacts:** `acme-app.war`, `BillingService.asmx.bak`, `content/acme.infinity.json`, `acme.js.map`
- **Mutations of already-discovered endpoints:** `admin/export_apple.php` → `admin/.export_apple.php.swp`, `admin/export_apple_old.php`, `admin/export_apple - Copy.php` — plus **verb-swap discovery** (`get_apple.php` → `delete_apple.php`, `update_apple.php`, `export_apple.php`)

### Core Design Principles
1. **True-positive efficacy without combinatorial explosion:** A naive Cartesian product of `names × separators × dates × copies × extensions` produces millions of mostly useless strings. Every pattern and slot value carries a probability weight so generation uses **lazy best-first priority expansion**, emitting the highest-likelihood candidates first for any budget (`small`, `medium`, `large`, or `--limit N`).
2. **Two input dimensions — App Names *and* Domain Objects:** Applications have both *brand/service names* (`--name acme-portal`) and *business nouns/objects* (`--object apple --object invoice`). Separating them cleanly unlocks targeted function/action names, API routes, and object-scoped parameters alongside app backups and clones (with automatic fallback when only one is provided).
3. **Modular, zero-dependency pattern database:** Canonical patterns and slots live in clean, diffable, git-tracked **JSON packs** (`patterns/**/*.json`) compiled into a local **SQLite database** (`data/patterns.db`) for fast multi-dimensional filtering (`context`, `tech`, `style`, `tier`), interactive toggling/custom additions, and empirical hit-rate feedback. Pure Python 3.10+ stdlib — zero external runtime dependencies.
4. **Interactive TUI + Pipe-Friendly CLI:** Launch `wordlist-gen` for a live split-pane `curses` TUI workbench (live ranked preview, tech multi-select with implied stacks, interactive Pattern DB explorer/editor, instant `ffuf` command export) or invoke subcommands directly to pipe straight into `ffuf` or save files for Burp Intruder.
5. **Drop-in compatibility with `~/projects/wordlists`:** Matches formatting standards (UTF-8, LF, deduplicated, no leading `/` on paths by default), bridges tech extensions/selectors from `~/projects/wordlists/discovery/tech/`, and supports `--exclude` against static lists for 100% net-new delta output.

---

## 2. High-Level Architecture

```mermaid
flowchart LR
    subgraph Inputs
        A["App Names\n(--name acme-portal)"]
        O["Domain Objects\n(--object apple, invoice)"]
        B["Tech Stack & Style\n(--tech php,wordpress\n--style auto|snake|camel)"]
        C["Context & Budget\n(path, function, api, param,\nsubdomain, auth | tier)"]
        D["Discovered Paths\n(--mutate-paths found.txt)"]
    end

    subgraph Catalog["Pattern Database"]
        P1["Source Packs\npatterns/{universal,tech,slots}/*.json"] --> DB[("SQLite DB\ndata/patterns.db")]
        WL["~/projects/wordlists\n(tech extensions, AEM selectors)"] -.-> DB
    end

    subgraph Engine["Generation Pipeline"]
        N["1. Name & Object Expander\n(tokens, compounds, singular/plural,\ncasing, discovered verb+obj extraction)"]
        S["2. Slot Resolver\n(verbs, tech exts, smart dates,\ncopies, envs, seps)"]
        G["3. Best-First Compiler\n(lazy k-way priority queue\n+ diversity cap + dedupe + exclude)"]
    end

    subgraph UX["Interfaces & Outputs"]
        TUI["Interactive TUI (curses)\nWorkbench + Pattern DB + Inspector"]
        O1["Ready-to-run .txt / stdout\n(ffuf / Burp Intruder)"]
        O2["Provenance .jsonl\n(word, score, pattern_id)\n-> wordlist-eval feedback"]
    end

    A --> N
    O --> N
    D --> N
    B --> S
    DB --> S
    C --> G
    N --> G
    S --> G
    DB --> G
    G --> TUI
    G --> O1
    G --> O2
    O2 -. "hit telemetry\n(weight tuning)" .-> DB
```

---

## 3. Core Components

### 3.1 Input, Name/Object Expansion & Discovered-Path Mutation (`names.py`)

#### App Names & Domains (`--name`, fills `{name}`)
Users supply one or more app/service names or domains (e.g., `--name "Acme Billing Portal"`, `--name acme.com`, `--name app.acme.com`).
- **Domain-aware expansion:** Host/domain inputs automatically emit real-world backup archive forms (`app.acme.com`, `acme.com`, `acme_com`, `acme-com`, `acmecom`) alongside core tokens (`acme`, `app`, `app-acme`). TLD-bearing variants are tagged `is_domain_form=True` so they rank highly for `path` backups/configs/logs while being automatically omitted from `subdomain`, `auth`, and `api` contexts.
- **Multi-token app expansion:** Derives weighted variants:

| Variant Class | Example (`"Acme Billing Portal"`) | Default Weight | Notes |
| --- | --- | ---: | --- |
| Primary kebab | `acme-billing-portal` | `1.00` | Base normalized slug |
| Concatenated | `acmebillingportal` | `0.90` | Common in DB/archive/config names |
| Underscore | `acme_billing_portal` | `0.88` | Common in PHP/Python/SQL dumps |
| Core tokens | `acme`, `billing`, `portal` | `0.85` | Generic noise words (`the`, `app`, `web`) down-weighted |
| Adjacent compounds | `acme-billing`, `acmebilling`, `billing-portal` | `0.82` | Captures internal service slugs |
| Stripped generic suffix | `acme-billing` (strips `-portal`, `-app`, `-svc`) | `0.86` | Root project identifier |
| Acronym / initials | `abp`, `bp` | `0.72` | Only if length ≥ 2 |
| Case variants | `AcmeBillingPortal`, `acmeBillingPortal` | `0.70` | Activated on case-sensitive stacks (Java, IIS, AEM) |

Use `--exact-names` to lock exact inputs without automatic decomposition.

#### Domain Objects (`--object`, fills `{obj}`)
Users supply domain nouns/entities observed in the target (e.g., `--object apple --object "credit card" --object invoice`):
- Stores canonical normalized tokens (`["credit", "card"]`) so DSL modifiers (`|snake`, `|camel`, `|pascal`, `|kebab`, `|compact`, `|plural`) format each object cleanly for any naming convention (`credit_card`, `creditCard`, `CreditCard`, `credit-cards`, `apples`, `invoices`).
- Includes an English singular/plural inflector (`apple` ↔ `apples`, `category` ↔ `categories`, `address` ↔ `addresses`, `status` ↔ `statuses`, `policy` ↔ `policies`, `person` ↔ `people`, `entry` ↔ `entries`, `batch` ↔ `batches`, etc.).
- **Smart Fallback:** If `--object` is omitted on `function`/`api`/`param` contexts, `--name` inputs automatically seed `{obj}` (and vice versa if only `--object` is given on `path`).

#### Discovered-Path Mutation & Object Extraction (`--mutate-paths`)
Reads discovered paths/URLs (e.g., `https://target/admin/export_apple.php` or `api/get_invoice.php`):
- Extracts `{dir}` (`admin`), `{stem}` (`export_apple`), `{orig_ext}` (`php`), `{filename}` (`export_apple.php`) for in-place backup/swap/copy mutations (`admin/.export_apple.php.swp`, `admin/export_apple_old.php`, `admin/export_apple - Copy.php`).
- Optionally detects `verb + object` stems (e.g., `get_apple.php` → verb=`get`, object=`apple`) to auto-seed `{obj}` for sibling function discovery (`delete_apple.php`, `update_apple.php`, `list_apples.php`, `export_apple.php`)!

---

### 3.2 Pattern Grammar & DSL (`dsl.py`)

```text
{slot(:filter)?(|mod1|mod2...)?(?)}
```

#### Syntax Elements
- **`{slot}`** — Required slot (`name`, `obj`, `verb`, `sep`, `date`, `copy`, `env`, `bak_ext`, `archive_ext`, `config_ext`, `tech_ext`, `backup_dir`, `api_ver`, `func_prefix`, `func_suffix`, `param_suffix`, `aem_selector`, `dir`, `stem`, `orig_ext`, `filename`).
- **`{slot?}`** — Optional slot: expands to `""` (weight `1.0`) and slot values (scaled by `0.92`).
- **`{slot:filter}`** — Sub-slot selector (e.g., `{date:year}`, `{date:ym}`, `{date:ymd}`, `{sep:file}`, `{sep:dns}`, `{verb:crud}`, `{verb:read}`, `{verb:write}`, `{verb:admin}`, `{verb:transfer}`, `{copy:short}`).
- **`{slot|mod}`** — Chainable value transforms: `lower`, `upper`, `snake`, `kebab`, `camel`, `pascal`, `compact`, `plural`, `singular` (e.g., `{obj|plural|pascal}` → `CreditCards`).
- **Naming style tag (`style`):** Each pattern declares `any`, `snake`, `camel`, `pascal`, `kebab`, `dot`, or `flat` so `--style snake` restricts function/API/param generation to match the target's observed convention.

#### Example Patterns Across Contexts

| Context | Tech | Pattern Template | Style | Tier | Sample Outputs |
| --- | --- | --- | --- | --- | --- |
| `path` | `universal` | `{name}.{archive_ext}` | `any` | `small` | `someapp.zip`, `someapp.tar.gz` |
| `path` | `universal` | `{name}{sep:file}{date:ymd}{sep:file?}{copy?}.{bak_ext}` | `any` | `medium` | `someapp_20261201_2.bak` |
| `path` | `php` | `{name}.php.{bak_ext}` / `.{name}.php.swp` | `any` | `small` | `someapp.php.bak`, `.someapp.php.swp` |
| `path` | `wordpress` | `wp-config-{name}.php{bak_suffix?}` | `any` | `small` | `wp-config-someapp.php.bak` |
| `path` | `java`, `spring` | `{name}.war` / `application-{name}.yml` | `any` | `small` | `someapp.war`, `application-someapp.yml` |
| `path` | `iis-asp` | `{name|pascal}.config.bak` / `{name} - Copy ({copy}).aspx` | `pascal` | `medium` | `Someapp.config.bak` |
| `path` | `aem` | `content/{name}.{aem_selector}` | `any` | `small` | `content/someapp.infinity.json` |
| `function` | `universal` | `{verb|snake}_{obj|snake}` | `snake` | `small` | `get_apple`, `delete_apple`, `export_apple` |
| `function` | `universal` | `{verb|camel}{obj|pascal}` | `camel` | `small` | `getApple`, `deleteApple`, `listApple` |
| `function` | `universal` | `{verb:read|camel}{obj|plural|pascal}` | `camel` | `small` | `listApples`, `getApples`, `searchApples` |
| `function` | `php` | `{verb|snake}_{obj|snake}.php` | `snake` | `small` | `get_apple.php`, `delete_apple.php`, `edit_apple.php` |
| `function` | `php` | `ajax_{verb|snake}_{obj|snake}.php` | `snake` | `medium` | `ajax_get_apple.php`, `ajax_delete_apple.php` |
| `function` | `iis-asp` | `{verb|pascal}{obj|pascal}.{tech_ext}` | `pascal` | `small` | `GetApple.aspx`, `DownloadApple.ashx` |
| `function` | `java`, `spring` | `{verb|camel}{obj|pascal}.do` / `{obj|pascal}Controller` | `camel` | `medium` | `deleteApple.do`, `AppleController` |
| `function` | `coldfusion` | `{verb|snake}_{obj|snake}.cfm` / `{obj|pascal}.cfc` | `snake` | `small` | `get_apple.cfm`, `Apple.cfc` |
| `function` | `graphql` | `{verb:crud|camel}{obj|pascal}` / `{obj|camel}ById` | `camel` | `small` | `createApple`, `deleteApple`, `appleById` |
| `api` | `universal` | `api/{api_ver}/{obj|plural|kebab}/{verb:action|kebab}` | `kebab` | `small` | `api/v1/apples/export`, `api/v2/apples/approve` |
| `api` | `php` | `api/{verb|snake}_{obj|snake}.php` | `snake` | `small` | `api/get_apple.php`, `api/delete_apple.php` |
| `param` | `universal` | `{obj|snake}_{param_suffix}` / `{obj|camel}{param_suffix|pascal}` | `snake` | `small` | `apple_id`, `appleId`, `apple_status`, `selected_apple` |
| `subdomain` | `universal` | `{name}-{env}` / `{env}-{name}` / `{name}-api` | `kebab` | `small` | `someapp-staging`, `dev-someapp` |
| `auth` | `universal` | `{name}_admin`, `{name}_svc`, `svc_{name}` | `snake` | `small` | `someapp_admin`, `someapp_svc` |

---

### 3.3 Smart Dynamic Slots (`slots.py`)
- **Dates (`{date}`):**
  - `small`: current & prior year (`2026`, `2025`), 2-digit years (`26`, `25`), current + prior 2 months (`202612`, `2026-12`, `202611`).
  - `medium`: last 4 years, last 12 months (`YYYYMM`, `YYYY-MM`), month-starts/quarter-ends, last 14 days (`YYYYMMDD`, `YYYY-MM-DD`).
  - `large`: configurable `--date-range START:END` or `--recent-days N` across ISO, compact, dotted, US, and EU formats.
- **Copy / Version numbers (`{copy}`):**
  - `small`: `1`, `2`, `old`, `bak`, `orig`, `copy`, `v1`, `v2`, `new`.
  - `medium`: `0`–`5`, `01`–`05`, `(1)`, `(2)`, `v1`–`v3`, `final`, `tmp`, `backup`, `test`, ` - Copy`.
  - `large`: `0`–`15`, `01`–`12`, `v1.0`–`v3.0`, `rev1`–`rev5`, `a`–`c`.
- **Action Verbs (`{verb}`):** Grouped by intent (`crud`, `read`, `write`, `transfer`, `admin`, `action`) so patterns can target specific verb classes (`{verb:read}` for `list`/`get`/`fetch`/`search`/`view`, `{verb:transfer}` for `export`/`import`/`download`/`upload`, `{verb:admin}` for `approve`/`reject`/`impersonate`/`purge`/`reset`/`sync`).
- **Wordlists Repo Bridge:** `wordlist-gen db sync-wordlists` imports tech extensions from [`~/projects/wordlists/discovery/tech/extensions/`](../wordlists/discovery/tech/extensions/) and AEM selectors from [`discovery/tech/selectors/aem.txt`](../wordlists/discovery/tech/selectors/aem.txt).

---

### 3.4 SQLite Pattern Database (`db.py`)

Source packs under `patterns/` (`technologies.json`, `slots/*.json`, `universal/*.json`, `tech/*.json`) compile cleanly into `data/patterns.db`:

- `technologies(slug, category, case_sensitive, default_style, implies_json, description)`
- `slot_values(id, slot_name, value, weight, min_tier, tech_slug, source)`
- `patterns(id, context, category, style, template, base_weight, min_tier, source, enabled, description, example, tags_json)`
- `pattern_tech(pattern_id, tech_slug, weight_boost)`
- `pattern_telemetry(pattern_id, times_generated, times_tested, true_positives, last_hit_at)`

Patterns support lightweight tags (`tags_json`, e.g. `["quick"]` for curated bounty-proven high-yield patterns invoked via `wordlist-gen quick <word>` or `--quick`). Syncing from source packs updates `builtin` records cleanly while **preserving** user-created patterns (`source='user'`), user enable/disable preferences, and `pattern_telemetry` hit statistics.

---

### 3.5 Weighted Best-First Generation Algorithm (`engine.py`)

1. **Resolve active technologies** via transitive `implies_json` expansion (`wordpress` → `php` + `mysql` + `universal`, `spring` → `java` + `universal`, `laravel` → `php` + `universal`, `nextjs` → `node` + `universal`).
2. **Filter eligible patterns** by `context`, `categories`, `style`, `min_tier <= tier`, `enabled = 1`, and active `tech_slug`s.
3. **Resolve & sort slot lists** descending by weight (applying tech boost, style boost, tier caps, and dynamic date/copy ranges).
4. **Lazy Best-First Frontier (Max-Heap over Index Tuples):**
   - Each pattern with $k$ slots initializes at $(0, \dots, 0)$ with score:
     $$\text{score} = w_{\text{pattern}} \times w_{\text{tech}} \times w_{\text{style}} \times w_{\text{telemetry}} \times \prod_{i=1}^{k} w_{\text{slot}_i}$$
   - Pops the globally highest-scoring candidate across all active patterns and pushes immediate next-index neighbors lazily (`visited` set per pattern).
   - Never materializes the full Cartesian product.
5. **Diversity Cap, Normalization, Deduplication & Static Exclusion:**
   - Enforces a per-pattern cap scaled to budget so no single prolific pattern crowds out others.
   - Applies context normalization (no leading `/` on `path`/`api`, DNS-safe lowercasing on `subdomain`, URL-safe/case-preserving rules on `function`/`param`).
   - Deduplicates keeping highest score and subtracts any `--exclude` static wordlist.

---

## 4. Interactive TUI & Scriptable CLI

### Interactive TUI (`wordlist-gen` or `wordlist-gen ui`)
Zero-dependency `curses` split-pane terminal application with three tabs:
1. **`[1] Workbench`:** Edit App Names, Domain Objects, Discovered Paths file, Contexts, Tech Stacks (with live `[+]` implied indicators), Tier, Style, Limit, Date Range, and Static Exclude file — with a **live ranked preview pane** on the right, one-key Export (`.txt` / `.jsonl`), and one-key reproducible CLI / `ffuf` command viewer.
2. **`[2] Pattern DB`:** Live search/filter across all patterns, toggle enabled/disabled in SQLite, inspect full metadata + live samples, add new custom patterns with live template validation, and trigger `db sync`.
3. **`[3] Inspector`:** Inspect weighted Name expansions, Domain Object singular/plural/casing forms, and parsed Discovered Paths (including auto-extracted `verb` + `object` pairs).

### Scriptable CLI
```bash
# 1. Interactive TUI (default on a TTY) or plain-text wizard
./wordlist-gen
./wordlist-gen wizard

# 2. Single-word / single-domain Quick-Hit (curated bounty-proven patterns only)
./wordlist-gen quick acme.com | ffuf -u "https://acme.com/FUZZ" -w -
./wordlist-gen quick someapp --preview
./wordlist-gen quick apple -c function -t php --style snake

# 3. Target-specific function names for `/api/?function=get_apple.php`
./wordlist-gen generate \
  --object apple --object invoice \
  --tech php \
  --context function \
  --style snake \
  --tier small \
  | ffuf -u "https://target.example/api/?function=FUZZ" -w -

# 4. App-named backups & configs with date window, excluding static medium list
./wordlist-gen generate \
  --name "Acme Billing" --name acmepay \
  --tech java,spring \
  --context path \
  --categories backup,archive,config \
  --date-range 2025-01-01:2026-12-20 \
  --tier medium \
  --exclude ~/projects/wordlists/discovery/paths/medium.txt \
  -o rendered/acme-paths.txt

# 5. Mutate discovered endpoints AND auto-extract sibling objects/verbs
./wordlist-gen generate \
  --mutate-paths discovered.txt \
  --tech php \
  --context path,function \
  --tier small

# 6. Pattern DB management & empirical feedback
./wordlist-gen db sync
./wordlist-gen db sync-wordlists
./wordlist-gen patterns list --tag quick
./wordlist-gen patterns validate
./wordlist-gen feedback ingest --provenance acme.jsonl --ffuf ffuf-results.json
```

---

## 5. Repository Layout

```text
~/projects/wordlist-gen/
├── README.md
├── DESIGN.md
├── mkdocs.yml                # GitHub Pages (MkDocs Material) configuration
├── pyproject.toml
├── wordlist-gen              # Executable CLI/TUI entry script
├── .github/workflows/
│   ├── ci.yml                # Pattern validation + unit test suite
│   └── pages.yml             # GitHub Pages docs build & deploy
├── docs/                     # Long-form documentation site
├── patterns/
│   ├── technologies.json     # Tech registry, implied stacks, case/style defaults
│   ├── slots/                # Universal & tech-scoped weighted slot packs
│   ├── universal/            # path, function, api, param, subdomain, auth, mutate
│   └── tech/                 # php_cms, dotnet_windows, java_jvm, modern_web
├── src/wordlist_gen/
│   ├── __init__.py
│   ├── models.py             # Core dataclasses & constants
│   ├── text_utils.py         # Tokenization, casing transforms, English pluralizer
│   ├── dsl.py                # Pattern parser, modifiers, validator
│   ├── names.py              # Domain-aware name/object expander & path mutator
│   ├── slots.py              # Dynamic date/copy slots + wordlists repo bridge
│   ├── db.py                 # SQLite schema, JSON pack sync, tags, CRUD, telemetry
│   ├── engine.py             # Lazy best-first compiler + diversity cap + dedupe
│   ├── export.py             # .txt/.jsonl export & CLI/ffuf command builders
│   ├── feedback.py           # ffuf / hit-list provenance ingestion -> telemetry
│   ├── tui.py                # Interactive curses TUI (Workbench, Pattern DB, Inspector)
│   ├── wizard.py             # Plain-text interactive fallback wizard
│   ├── cli.py                # Scriptable argparse CLI (`quick`, `generate`, etc.)
│   └── __main__.py
├── tests/
└── data/                     # Gitignored compiled patterns.db
```
