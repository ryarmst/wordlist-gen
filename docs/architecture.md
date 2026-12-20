# Architecture & Best-First Ranking

## Avoiding Combinatorial Explosion

A naive Cartesian product across `names × separators × dates × copies × extensions` easily explodes past 10 million mostly low-value strings. `wordlist-gen` avoids materializing the Cartesian product altogether:

1. **Resolve Technologies:** Expands `--tech` transitively via `technologies.implies_json` (e.g. `wordpress → php, mysql`; `spring → java`; `iis-asp → windows`) and always activates `universal`.
2. **Compile Eligible Patterns:** Filters SQLite patterns by `context`, `categories`, `tags`, `style`, `min_tier <= tier`, `enabled = 1`, and active techs. Each slot dimension is pre-sorted descending by weight.
   - Repeated entity slots (`{name}`, `{obj}`) share a single dimension so `{name}/{name}.zip` produces `acme/acme.zip` instead of mismatched pairs.
   - Discovered-path slots (`{dir_prefix}`, `{stem}`, `{orig_ext}`) bind together per file so multiple discovered paths never cross-contaminate.
3. **Lazy K-Way Priority Queue (`heapq`):**
   - Each compiled pattern pushes only its highest-scoring index tuple `(0, 0, ..., 0)` into a global max-heap.
   - Candidate score:

     ```text
     score = base_weight × tech_boost × style_mult × telemetry_mult × Π(slot_weights)
     ```

   - Popping the globally highest-scoring candidate lazily pushes only its immediate next-index neighbors `(i0+1, ...), (i0, i1+1, ...)`.
4. **Soft Diversity Cap + Overflow Drain:**
   - Caps any single prolific pattern during pass 1 so `small` and `medium` budgets span multiple categories (archives, DBs, configs, clones, logs).
   - Overflow nodes are queued and drained seamlessly if needed to hit `--limit`.
5. **Hygiene, Deduplication & Static Exclusion:**
   - Rejects malformed separator joins (`_.`, `-.`, `..`, `__`, `--`) while preserving legitimate dotfiles (`.env.acme`, `.index.php.swp`) and Windows ` - Copy`.
   - Enforces context formatting (no leading `/` on paths by default, valid DNS labels for `subdomain`).
   - Deduplicates keeping first (highest-scoring) occurrence and subtracts any `--exclude` static lists.

## Telemetry Multiplier

Historical test/hit counts stored in `pattern_telemetry` apply a gentle Bayesian multiplier (clamped to `[0.65, 1.45]`):

```text
rate = (true_positives + 1.0) / (times_tested + 20.0)
telemetry_mult = clamp(rate / 0.05, 0.65, 1.45)
```

Untested patterns start at `1.0`. Confirmed hits nudge a pattern upward without starving newly added or rarely tested patterns.

## SQLite Schema

Compiled from `patterns/**/*.json` into gitignored `data/patterns.db`:

- `technologies(slug, category, case_sensitive, default_style, implies_json, description)`
- `slot_values(id, slot_name, value, weight, min_tier, tech_slug, source)`
- `patterns(id, context, category, style, template, base_weight, min_tier, source, enabled, description, example, tags_json)`
- `pattern_tech(pattern_id, tech_slug, weight_boost)`
- `pattern_telemetry(pattern_id, times_generated, times_tested, true_positives, last_hit_at)`
