# Offline automation

`wordlist-gen` produces candidates from ordinary explicit names, objects, paths,
technologies and budgets. The caller owns WASMS interpretation, evidence,
request construction, scan execution, and result interpretation. This package
does not need to import a WASMS graph or traffic capture.

The existing CLI and TUI use the local pattern database. For reproducible machine
use, add `--automation` to `generate` or `quick`:

```bash
./wordlist-gen generate --automation --name example --tech php \
  --reference-date 2026-12-29 --tier medium --limit 100 \
  -o rendered/candidates.txt --manifest rendered/candidates.manifest.json

./wordlist-gen quick example.test --automation --reference-date 2026-12-29 \
  --format jsonl --limit 25
```

This mode:

- builds a fresh in-memory SQLite database from the packaged source patterns;
- ignores the user's database, toggles, custom records, feedback and generation
  counts, `WORDLIST_GEN_HOME`, and `WORDLISTS_REPO`;
- accepts `--patterns-dir` for an explicitly supplied alternative pattern tree;
- requires `--reference-date YYYY-MM-DD`, so date slots never depend on today;
- fails on missing exclusions, invalid packs and invalid automation options;
- writes only explicitly requested outputs/manifests, with no database mutation;
- emits only payloads/JSONL on stdout and diagnostics on stderr.

`--db` and interactive previews cannot be combined with automation. The
`--manifest`, `--patterns-dir`, and `--reference-date` generation options require
automation. Existing manual database-sync options are unchanged. If you need
custom patterns in automation, supply a complete, versioned pattern tree instead
of relying on a mutable database. The companion wordlists bridge is not implicitly
synced; pass static lists to `--exclude` or publish the desired slots in source packs.

Outputs retain ranking and exact case. Mutation generation preserves legitimate
`__` and `--` separators inside supplied asset names while still checking template
joins. Missing exclusion files now fail in manual generation too, rather than
silently allowing candidates the caller intended to omit.

## Manifest v1

The optional JSON manifest contains the normalized request, generator version and
source-code digest,
all source-pack relative paths and SHA-256 hashes, a combined pattern hash,
exclusion hashes, output format and entry count. It records two output hashes:

- `payload_sha256`: UTF-8 words joined with LF, with one final LF per word;
- `output_sha256`: exact emitted bytes, which differ for JSONL.

The manifest contains no timestamps or output paths. A repeated invocation with
the same explicit inputs, source packs and generator version produces identical
bytes, including across Python hash seeds. Input paths in the normalized request
remain caller-supplied paths. Keep the generator revision as well as its version
when pinning an unreleased checkout. This is not an engine-specific payload-set ID.

Requests and manifests may contain target-specific names and paths. Store them in
ignored `rendered/` or a caller-owned workspace, never in shared pattern packs.
Callers retain any original mutation input and exclusions for reproduction.

## Compatibility and ownership

The terminal UI, source-pack authoring, and normal generation commands remain
available. Scanner-specific `feedback ingest` is deprecated compatibility behavior;
new integrations should store observations, matches and confirmation in the caller,
not feed scanner reports into this repository. Automation never reads that state.
Shared ranking improvements should be reviewed, versioned pattern-weight changes,
not live engagement data. No network, scanner or WASMS dependency is added.
