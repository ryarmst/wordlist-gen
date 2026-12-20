# Pattern DSL & Customizing

All built-in patterns are authored in human-readable JSON packs under `patterns/` and compiled into `data/patterns.db`. You can add custom patterns via the TUI, CLI, or your own JSON packs.

## Template Syntax

```text
{slot(:filter)?(|mod1|mod2...)?(?)}
```

- **`{slot}`** — Required slot (`{name}`, `{obj}`, `{archive_ext}`).
- **`{slot:filter}`** — Narrow sub-slot (`{date:year}`, `{date:ymd}`, `{sep:file}`, `{verb:crud}`, `{verb:read}`, `{verb:admin}`, `{verb:transfer}`, `{verb:action}`, `{copy:win}`).
- **`{slot|mod}`** — Chainable string modifiers applied at render time:

| Modifier | Example (`"credit_card"`) |
| --- | --- |
| `lower` / `upper` | `credit_card` / `CREDIT_CARD` |
| `snake` / `kebab` / `dot` / `compact` | `credit_card`, `credit-card`, `credit.card`, `creditcard` |
| `camel` / `pascal` / `title` | `creditCard`, `CreditCard`, `Credit Card` |
| `plural` / `singular` | `credit_cards` / `credit_card` |

Modifiers chain left-to-right: `{obj|plural|pascal}` turns `"credit card"` into `CreditCards`.

- **`{slot?}`** — Optional slot: expands both omitted (`""`, weight `1.0`) and populated (`weight × 0.90`). Hygiene rules automatically drop malformed artifacts like dangling `_.` or `-.`.
- **Literal braces:** Escape literal `{` or `}` as `{{` and `}}`.

## Built-In Slot Reference

### Dynamic & Input Slots
| Slot | Source |
| --- | --- |
| `{name}` | Weighted app name / domain variants (`--name`) |
| `{obj}` | Canonical singular domain objects (`--object`, or fallback from `--name` / extracted paths) |
| `{dir_prefix}`, `{dir}`, `{filename}`, `{stem}`, `{orig_ext}` | Bound per-file components from `--mutate-paths` / `--mutate-url` |
| `{date}`, `{date:year}`, `{date:ym}`, `{date:ymd}`, `{date:short}` | Tier-scaled or `--date-range` / `--recent-days` dates |
| `{copy}`, `{copy:short}`, `{copy:num}`, `{copy:win}` | Copy/version counters (`1`, `2`, `old`, `v2`, ` - Copy`) |

### Database Slot Groups (`patterns/slots/*.json`)
`sep:file`, `sep:func`, `sep:dns`, `archive_ext`, `bak_ext`, `bak_suffix`, `db_ext`, `config_ext`, `doc_ext`, `tech_ext`, `aem_selector`, `backup_dir`, `env`, `region`, `api_ver`, `sub_role`, `auth_role`, `verb`, `verb:crud`, `verb:read`, `verb:write`, `verb:transfer`, `verb:admin`, `verb:action`, `func_prefix`, `func_suffix`, `param_prefix`, `param_suffix`.

---

## Adding Custom Patterns

### Option 1: Interactive TUI
Run `./wordlist-gen` → press **`2`** (`Pattern DB`) → press **`a`** (`Add`). Templates are validated live against known slots before saving.

### Option 2: CLI (`patterns add`)
```bash
./wordlist-gen patterns add \
  --id custom.k8s_app_configmap \
  --context path \
  --category config \
  --style kebab \
  --tech k8s \
  --tier small \
  --weight 0.92 \
  --tag quick \
  --template "{name|kebab}-configmap.yaml" \
  --description "Kubernetes ConfigMap manifest named after app"
```

User-defined patterns (`source='user'`), enable/disable toggles, and telemetry are **preserved** across `./wordlist-gen db sync`.

### Option 3: Git-Tracked JSON Pack
Drop a `.json` file into `patterns/universal/` or `patterns/tech/` following this schema:

```json
{
  "patterns": [
    {
      "id": "tech.mytool.path.export",
      "context": "path",
      "category": "export",
      "style": "snake",
      "template": "exports/{name|snake}_{date:ymd}.csv",
      "base_weight": 0.90,
      "min_tier": "small",
      "techs": ["universal"],
      "tags": ["quick"],
      "description": "Dated CSV export named after app",
      "example": "exports/someapp_20261220.csv"
    }
  ]
}
```

Then compile and validate:

```bash
./wordlist-gen db sync
./wordlist-gen patterns validate
```
