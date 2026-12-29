"""Scriptable CLI and interactive TUI entry point for wordlist-gen."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from wordlist_gen import __version__
from wordlist_gen.automation import generate_automation
from wordlist_gen.db import (
    PatternDB,
    get_default_db_path,
    get_default_patterns_dir,
    get_default_wordlists_root,
)
from wordlist_gen.engine import generate_wordlist
from wordlist_gen.export import export_result, parse_date_range
from wordlist_gen.feedback import ingest_feedback
from wordlist_gen.models import (
    STYLE_MODES,
    TIERS,
    VALID_CONTEXTS,
    VALID_STYLES,
    GenerationRequest,
)
from wordlist_gen.names import (
    expand_app_names,
    expand_domain_objects,
    load_paths_from_file,
)
from wordlist_gen.text_utils import apply_modifier
from wordlist_gen.tui import WorkbenchState, launch_tui
from wordlist_gen.wizard import run_wizard


def _split_csv_list(items: list[str] | None) -> list[str]:
    out: list[str] = []
    for item in items or []:
        for part in item.split(","):
            s = part.strip()
            if s:
                out.append(s)
    return out


def _add_automation_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--automation", action="store_true", help="Generate from source packs in memory, ignoring user DB, telemetry and WORDLIST_GEN_HOME")
    parser.add_argument("--reference-date", help="Explicit YYYY-MM-DD reference date (required with --automation)")
    parser.add_argument("--patterns-dir", help="Explicit pattern pack directory for automation (default: packaged patterns)")
    parser.add_argument("--manifest", help="Write a versioned JSON manifest (requires --automation)")


def _add_generation_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-n",
        "--name",
        action="append",
        dest="names",
        default=[],
        help="App/service/brand name (repeatable or comma-separated)",
    )
    parser.add_argument(
        "-O",
        "--object",
        action="append",
        dest="objects",
        default=[],
        help="Domain object/noun (e.g. apple, invoice) for function/api/param patterns",
    )
    parser.add_argument(
        "--mutate-paths",
        metavar="FILE",
        help="File containing discovered URLs/paths to mutate in-place",
    )
    parser.add_argument(
        "--mutate-url",
        action="append",
        default=[],
        help="Inline discovered URL/path to mutate (repeatable, e.g. '/api/?function=get_apple.php')",
    )
    parser.add_argument(
        "--no-extract-objects",
        action="store_true",
        help="Disable automatic verb+object extraction from mutated URLs/paths",
    )
    parser.add_argument(
        "-t",
        "--tech",
        action="append",
        default=[],
        help="Technology stack(s), comma-separated or repeatable (e.g. php,wordpress,spring)",
    )
    parser.add_argument(
        "-c",
        "--context",
        action="append",
        default=[],
        help=f"Target context(s): {', '.join(VALID_CONTEXTS)} (default: path, or function if only --object given)",
    )
    parser.add_argument(
        "--categories",
        action="append",
        default=[],
        help="Restrict to specific pattern categories (e.g. backup,archive,config,rpc)",
    )
    parser.add_argument(
        "--tag",
        action="append",
        dest="tags",
        default=[],
        help="Restrict to patterns with tag(s), e.g. --tag quick",
    )
    parser.add_argument(
        "--quick",
        action="store_true",
        help="Shortcut for --tag quick (curated bounty high-yield patterns only)",
    )
    parser.add_argument(
        "--style",
        choices=STYLE_MODES,
        default="auto",
        help="Naming convention filter/preference (default: auto)",
    )
    parser.add_argument(
        "--tier",
        choices=TIERS,
        default="small",
        help="Budget & depth tier (default: small)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum output entries (default: 500 small / 5000 medium / 25000 large)",
    )
    parser.add_argument(
        "--date-range",
        default=None,
        help="Explicit date window YYYY-MM-DD:YYYY-MM-DD for dated patterns",
    )
    parser.add_argument(
        "--recent-days",
        type=int,
        default=None,
        help="Number of recent days to expand in {date:ymd} slots",
    )
    parser.add_argument(
        "--exact-names",
        action="store_true",
        help="Use supplied names/objects verbatim without expansion",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="FILE",
        help="Subtract words already present in a static wordlist file (repeatable)",
    )
    parser.add_argument(
        "--with-leading-slash",
        action="store_true",
        help="Prefix path/api outputs with '/' (default: no leading slash for ffuf/Burp)",
    )
    parser.add_argument(
        "--max-per-pattern",
        type=int,
        default=None,
        help="Override soft per-pattern diversity cap",
    )


def _request_from_args(args: argparse.Namespace) -> GenerationRequest:
    names = _split_csv_list(args.names)
    objects = _split_csv_list(args.objects)
    mutate_entries: list[str] = list(args.mutate_url or [])
    if args.mutate_paths:
        mp = Path(args.mutate_paths).expanduser()
        if not mp.is_file():
            raise FileNotFoundError(f"Mutate paths file not found: {mp}")
        mutate_entries.extend(load_paths_from_file(mp))

    raw_contexts = [c.lower() for c in _split_csv_list(args.context)]
    if not raw_contexts:
        if objects and not names and not mutate_entries:
            raw_contexts = ["function"]
        else:
            raw_contexts = ["path"]
    for c in raw_contexts:
        if c not in VALID_CONTEXTS:
            raise ValueError(f"Unknown context {c!r}; valid: {', '.join(VALID_CONTEXTS)}")

    date_range = parse_date_range(args.date_range) if args.date_range else None
    exclude_files = [Path(p).expanduser() for p in (args.exclude or [])]
    tags = [t.lower() for t in _split_csv_list(getattr(args, "tags", []))]
    if getattr(args, "quick", False) and "quick" not in tags:
        tags.append("quick")

    return GenerationRequest(
        names=names,
        objects=objects,
        mutate_paths=mutate_entries,
        extract_objects=not args.no_extract_objects,
        techs=[t.lower() for t in _split_csv_list(args.tech)],
        contexts=raw_contexts,
        categories=[cat.lower() for cat in _split_csv_list(args.categories)],
        tags=tags,
        style=args.style,
        tier=args.tier,
        limit=args.limit,
        date_range=date_range,
        recent_days=args.recent_days,
        exact_names=args.exact_names,
        exclude_files=exclude_files,
        with_leading_slash=args.with_leading_slash,
        max_per_pattern=args.max_per_pattern,
    )


def _cmd_generate(db: PatternDB | None, args: argparse.Namespace) -> int:
    req = _request_from_args(args)
    if args.automation:
        return generate_automation(req, args)
    assert db is not None
    res = generate_wordlist(db, req)

    if args.output:
        out_p = Path(args.output).expanduser()
        count = export_result(res, out_p, fmt=args.format, db=db)
        print(
            f"Wrote {count} candidates ({args.format}) to {out_p} "
            f"[{res.eligible_pattern_count} patterns"
            + (f", {res.excluded_count} excluded" if res.excluded_count else "")
            + "]",
            file=sys.stderr,
        )
        return 0

    if args.format == "jsonl":
        for cand in res.candidates:
            print(
                json.dumps(
                    {
                        "word": cand.word,
                        "score": cand.score,
                        "pattern_id": cand.pattern_id,
                        "context": cand.context,
                        "category": cand.category,
                        "style": cand.style,
                    },
                    ensure_ascii=False,
                )
            )
    else:
        for cand in res.candidates:
            print(cand.word)

    if res.pattern_hits:
        db.record_telemetry(generated_counts=res.pattern_hits)
    return 0


def _cmd_preview(db: PatternDB, args: argparse.Namespace) -> int:
    req = _request_from_args(args)
    res = generate_wordlist(db, req)

    print(f"Contexts:        {', '.join(req.contexts)}")
    print(f"Tier / Style:    {req.tier} (limit {req.effective_limit()}) / {req.style}")
    tech_desc = ", ".join(sorted(res.direct_techs)) or "universal"
    if res.implied_techs:
        tech_desc += f" (+ implied: {', '.join(sorted(res.implied_techs))})"
    print(f"Tech Stack:      {tech_desc}")
    if res.app_names:
        print(
            "App Names:       "
            + ", ".join(f"{v.value}({v.weight:.2f})" for v in res.app_names[:8])
        )
    if res.domain_objects:
        print(
            "Domain Objects:  "
            + ", ".join(f"{v.value}({v.weight:.2f})" for v in res.domain_objects[:8])
        )
    if res.discovered_paths:
        print(f"Mutate Paths:    {len(res.discovered_paths)} discovered entries")
    print(
        f"Active Patterns: {res.eligible_pattern_count}  |  Generated: {len(res.candidates)}"
        + (f"  |  Excluded: {res.excluded_count}" if res.excluded_count else "")
    )
    print()

    top_n = min(args.top, len(res.candidates))
    print(f"Top {top_n} Ranked Candidates:")
    print(f"{'#':>4s}  {'WORD':<42s} {'SCORE':>6s}  {'CTX':<9s} PATTERN")
    print("-" * 92)
    for idx, cand in enumerate(res.candidates[:top_n], start=1):
        print(f"{idx:4d}  {cand.word:<42s} {cand.score:6.3f}  {cand.context:<9s} {cand.pattern_id}")

    if res.pattern_hits:
        print("\nTop Contributing Patterns:")
        ranked_pats = sorted(res.pattern_hits.items(), key=lambda kv: (-kv[1], kv[0]))
        for pid, cnt in ranked_pats[:10]:
            print(f"  {cnt:4d}  {pid}")
    return 0


def _cmd_names(db: PatternDB, args: argparse.Namespace) -> int:
    _, _, _, case_sens, _ = db.resolve_technologies(_split_csv_list(args.tech))
    names = _split_csv_list(args.names)
    objects = _split_csv_list(args.objects)
    if names:
        print("Expanded App Names ({name}):")
        for item in expand_app_names(
            names, exact=args.exact_names, case_sensitive=case_sens, tier=args.tier
        ):
            print(f"  {item.weight:4.2f}  {item.value}")
    if objects:
        if names:
            print()
        print("Normalized Domain Objects ({obj}):")
        for item in expand_domain_objects(objects, exact=args.exact_names, tier=args.tier):
            plural = apply_modifier(item.value, "plural")
            camel = apply_modifier(item.value, "camel")
            pascal = apply_modifier(item.value, "pascal")
            kebab = apply_modifier(item.value, "kebab")
            print(
                f"  {item.weight:4.2f}  snake={item.value}  plural={plural}  "
                f"camel={camel}  pascal={pascal}  kebab={kebab}"
            )
    if not names and not objects:
        print("Pass at least one --name or --object to inspect.", file=sys.stderr)
        return 1
    return 0


def _cmd_quick(db: PatternDB | None, args: argparse.Namespace) -> int:
    """Single-word / single-domain high-yield bounty pattern generator."""
    words = _split_csv_list(args.targets)
    contexts = [c.lower() for c in _split_csv_list(args.context)] or ["path"]
    for c in contexts:
        if c not in VALID_CONTEXTS:
            raise ValueError(f"Unknown context {c!r}; valid: {', '.join(VALID_CONTEXTS)}")

    exclude_files = [Path(p).expanduser() for p in (args.exclude or [])]
    is_obj_primary = all(c in ("function", "api", "param") for c in contexts)

    req = GenerationRequest(
        names=[] if is_obj_primary else words,
        objects=words if is_obj_primary else [],
        techs=[t.lower() for t in _split_csv_list(args.tech)],
        contexts=contexts,
        tags=["quick"],
        style=args.style,
        tier="small",
        limit=args.limit,
        exact_names=args.exact,
        exclude_files=exclude_files,
        with_leading_slash=args.with_leading_slash,
    )
    if args.automation:
        return generate_automation(req, args)
    assert db is not None
    res = generate_wordlist(db, req)

    if args.preview:
        tech_desc = ", ".join(sorted(res.direct_techs)) or "universal"
        if res.implied_techs:
            tech_desc += f" (+ implied: {', '.join(sorted(res.implied_techs))})"
        print(f"Quick-Hit Preset | Targets: {', '.join(words)} | Context: {', '.join(contexts)} | Tech: {tech_desc}")
        if res.app_names and not is_obj_primary:
            print("Expanded:        " + ", ".join(f"{v.value}({v.weight:.2f})" for v in res.app_names[:10]))
        print(
            f"Active Patterns: {res.eligible_pattern_count}  |  Generated: {len(res.candidates)}"
            + (f"  |  Excluded: {res.excluded_count}" if res.excluded_count else "")
        )
        print()
        print(f"{'#':>4s}  {'WORD':<42s} {'SCORE':>6s}  PATTERN")
        print("-" * 82)
        for idx, cand in enumerate(res.candidates[: args.top], start=1):
            print(f"{idx:4d}  {cand.word:<42s} {cand.score:6.3f}  {cand.pattern_id}")
        return 0

    if args.output:
        out_p = Path(args.output).expanduser()
        count = export_result(res, out_p, fmt=args.format, db=db)
        print(
            f"Wrote {count} quick-hit candidates ({args.format}) to {out_p} "
            f"[{res.eligible_pattern_count} patterns]",
            file=sys.stderr,
        )
        return 0

    if args.format == "jsonl":
        for cand in res.candidates:
            print(
                json.dumps(
                    {
                        "word": cand.word,
                        "score": cand.score,
                        "pattern_id": cand.pattern_id,
                        "context": cand.context,
                        "category": cand.category,
                        "style": cand.style,
                    },
                    ensure_ascii=False,
                )
            )
    else:
        for cand in res.candidates:
            print(cand.word)

    if res.pattern_hits:
        db.record_telemetry(generated_counts=res.pattern_hits)
    return 0


def _cmd_ui(db: PatternDB, args: argparse.Namespace) -> int:
    initial = WorkbenchState(
        names=_split_csv_list(getattr(args, "names", [])),
        objects=_split_csv_list(getattr(args, "objects", [])),
        mutate_input=getattr(args, "mutate_paths", None)
        or ", ".join(getattr(args, "mutate_url", []) or []),
        techs=[t.lower() for t in _split_csv_list(getattr(args, "tech", []))],
        contexts=[c.lower() for c in _split_csv_list(getattr(args, "context", []))] or ["path"],
        quick_mode=bool(getattr(args, "quick", False) or "quick" in _split_csv_list(getattr(args, "tags", []))),
        style=getattr(args, "style", "auto") or "auto",
        tier=getattr(args, "tier", "small") or "small",
        limit=getattr(args, "limit", None),
    )
    if not sys.stdin.isatty() or not sys.stdout.isatty() or os.environ.get("TERM") in ("", "dumb"):
        return run_wizard(db)
    return launch_tui(db, initial=initial)


def _cmd_db(db: PatternDB, args: argparse.Namespace) -> int:
    if args.db_action == "sync":
        pdir = Path(args.patterns_dir).expanduser() if args.patterns_dir else get_default_patterns_dir()
        counts = db.sync_packs(pdir)
        print(
            f"Synced {pdir} -> {db.db_path}: "
            f"{counts['technologies']} technologies, {counts['slots']} slot entries, {counts['patterns']} patterns."
        )
        return 0
    if args.db_action == "sync-wordlists":
        wl = Path(args.wordlists_root).expanduser() if args.wordlists_root else get_default_wordlists_root()
        added = db.sync_wordlists_bridge(wl)
        print(f"Synced companion wordlists repo ({wl}): +{added} new tech extension/selector entries.")
        return 0
    if args.db_action == "info":
        st = db.stats()
        print(f"Database:       {st['db_path']}")
        print(f"Technologies:   {st['technologies']}")
        print(f"Slot Values:    {st['slot_values']} across {st['slot_groups']} slot groups")
        print(
            f"Patterns:       {st['patterns_enabled']} enabled / {st['patterns_total']} total "
            f"({st['patterns_user']} user-defined)"
        )
        print("By Context:     " + ", ".join(f"{k}={v}" for k, v in st["by_context"].items()))
        return 0
    return 1


def _cmd_patterns(db: PatternDB, args: argparse.Namespace) -> int:
    action = args.pat_action
    if action == "list":
        techs = None
        if args.tech:
            _, _, active, _, _ = db.resolve_technologies(_split_csv_list(args.tech))
            techs = active
        contexts = _split_csv_list(args.context) or None
        tags = _split_csv_list(args.tag) or None
        pats = db.list_patterns(
            contexts=contexts,
            techs=techs,
            tags=tags,
            tier=args.tier,
            enabled_only=args.enabled_only,
            search=args.search,
        )
        print(f"{'ON':3s} {'TAG':5s} {'CTX':9s} {'STYLE':6s} {'TIER':6s} {'WT':4s} {'PATTERN ID':32s} TEMPLATE")
        print("-" * 106)
        for p in pats:
            mark = "yes" if p.enabled else "no "
            tag_lbl = "quick" if "quick" in p.tags else (p.tags[0][:5] if p.tags else "-")
            print(
                f"{mark} {tag_lbl:<5s} {p.context:<9s} {p.style:<6s} {p.min_tier:<6s} "
                f"{p.base_weight:4.2f} {p.id:<32s} {p.template}"
            )
        print(f"\nTotal: {len(pats)} patterns")
        return 0

    if action == "show":
        pat = db.get_pattern(args.id)
        if not pat:
            print(f"Pattern not found: {args.id}", file=sys.stderr)
            return 1
        print(f"ID:          {pat.id}")
        print(f"Enabled:     {pat.enabled} (source={pat.source})")
        print(f"Context:     {pat.context} | Category: {pat.category} | Style: {pat.style}")
        print(f"Tier:        {pat.min_tier} | Base Weight: {pat.base_weight}")
        print(f"Techs:       {', '.join(f'{t}(x{b})' for t, b in pat.techs)}")
        print(f"Template:    {pat.template}")
        print(f"Tags:        {', '.join(pat.tags) or '-'}")
        print(f"Description: {pat.description}")
        print(f"Example:     {pat.example}")
        print(
            f"Telemetry:   generated={pat.times_generated} tested={pat.times_tested} hits={pat.true_positives}"
        )
        return 0

    if action == "add":
        errs = db.add_pattern(
            pattern_id=args.id,
            context=args.context,
            category=args.category,
            style=args.style,
            template=args.template,
            techs=_split_csv_list(args.tech) or ["universal"],
            base_weight=args.weight,
            min_tier=args.tier,
            description=args.description,
            example=args.example,
            tags=_split_csv_list(args.tag),
        )
        if errs:
            for e in errs:
                print(f"ERROR: {e}", file=sys.stderr)
            return 1
        print(f"Saved custom pattern '{args.id}'.")
        return 0

    if action in ("enable", "disable"):
        ok = db.set_pattern_enabled(args.id, action == "enable")
        if not ok:
            print(f"Pattern not found: {args.id}", file=sys.stderr)
            return 1
        print(f"{'Enabled' if action == 'enable' else 'Disabled'} pattern '{args.id}'.")
        return 0

    if action == "delete":
        ok = db.delete_pattern(args.id)
        if not ok:
            print(f"Pattern not found: {args.id}", file=sys.stderr)
            return 1
        print(f"Deleted pattern '{args.id}'.")
        return 0

    if action == "validate":
        issues = db.validate_all()
        if not issues:
            st = db.stats()
            print(f"OK: {st['patterns_total']} patterns validated with 0 errors.")
            return 0
        for pid, msg in issues:
            print(f"ERROR [{pid}]: {msg}", file=sys.stderr)
        return 1

    return 1


def _cmd_tech(db: PatternDB, _: argparse.Namespace) -> int:
    print(f"{'SLUG':<14s} {'CATEGORY':<11s} {'STYLE':<7s} {'CASE':<5s} {'IMPLIES':<18s} DESCRIPTION")
    print("-" * 100)
    for t in db.list_technologies():
        imp = ",".join(t.implies) if t.implies else "-"
        cs = "yes" if t.case_sensitive else "no"
        print(f"{t.slug:<14s} {t.category:<11s} {t.default_style:<7s} {cs:<5s} {imp:<18s} {t.description}")
    return 0


def _cmd_feedback(db: PatternDB, args: argparse.Namespace) -> int:
    print("WARNING: feedback ingest is deprecated; keep scanner results in the caller. Automation uses source-pack weights only.", file=sys.stderr)
    prov = Path(args.provenance).expanduser()
    ffuf_p = Path(args.ffuf).expanduser() if args.ffuf else None
    hits_p = Path(args.hits).expanduser() if args.hits else None
    if not ffuf_p and not hits_p:
        print("Specify --ffuf <ffuf.json> and/or --hits <hits.txt>", file=sys.stderr)
        return 1
    summary = ingest_feedback(db, provenance_path=prov, ffuf_path=ffuf_p, hits_path=hits_p)
    print(
        f"Ingested feedback: {summary['words_tested']} words across {summary['patterns_tested']} patterns; "
        f"recorded {summary['true_positives_recorded']} true positive(s) across {summary['patterns_with_hits']} pattern(s)."
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wordlist-gen",
        description="Target-specific, weighted pattern wordlist generator (interactive TUI + scriptable CLI).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--db",
        default=None,
        help=f"Override SQLite pattern database path (default: {get_default_db_path()})",
    )

    sub = parser.add_subparsers(dest="command")

    # quick (single-word / single-domain high-yield sniper)
    p_quick = sub.add_parser(
        "quick",
        aliases=["q"],
        help="Run curated bounty high-yield patterns on a single app name, domain, or object",
    )
    p_quick.add_argument(
        "targets",
        nargs="+",
        help="Single word, app name, domain (e.g. acme.com, app.acme.com), or object",
    )
    p_quick.add_argument("-t", "--tech", action="append", default=[], help="Optional tech stack(s)")
    p_quick.add_argument(
        "-c",
        "--context",
        action="append",
        default=[],
        help=f"Target context(s) (default: path; valid: {', '.join(VALID_CONTEXTS)})",
    )
    p_quick.add_argument("--style", choices=STYLE_MODES, default="auto")
    p_quick.add_argument("--limit", type=int, default=100, help="Max words (default: 100)")
    p_quick.add_argument("--exact", action="store_true", help="Do not expand/decompose target word")
    p_quick.add_argument("--exclude", action="append", default=[], metavar="FILE")
    p_quick.add_argument("--with-leading-slash", action="store_true")
    p_quick.add_argument("-o", "--output", default=None, help="Output file path (default: stdout)")
    p_quick.add_argument("--format", choices=("txt", "jsonl"), default="txt")
    p_quick.add_argument("--preview", action="store_true", help="Print ranked table with scores and pattern IDs")
    p_quick.add_argument("--top", type=int, default=40, help="Rows shown with --preview (default: 40)")
    _add_automation_args(p_quick)

    # ui
    p_ui = sub.add_parser("ui", help="Launch interactive curses TUI (default when run with no arguments)")
    _add_generation_args(p_ui)

    # wizard
    sub.add_parser("wizard", help="Launch plain-text interactive CLI wizard")

    # generate
    p_gen = sub.add_parser("generate", aliases=["gen"], help="Generate target-specific wordlist to stdout or file")
    _add_generation_args(p_gen)
    _add_automation_args(p_gen)
    p_gen.add_argument("-o", "--output", default=None, help="Output file path (default: stdout)")
    p_gen.add_argument(
        "--format",
        choices=("txt", "jsonl"),
        default="txt",
        help="Output format: txt (ffuf/Burp) or jsonl (provenance for feedback/wordlist-eval)",
    )

    # preview
    p_prev = sub.add_parser("preview", help="Preview top ranked candidates, scores, and pattern breakdown")
    _add_generation_args(p_prev)
    p_prev.add_argument("--top", type=int, default=30, help="Number of top candidates to display (default: 30)")

    # names
    p_names = sub.add_parser("names", help="Inspect weighted app-name and domain-object expansions")
    p_names.add_argument("-n", "--name", action="append", dest="names", default=[])
    p_names.add_argument("-O", "--object", action="append", dest="objects", default=[])
    p_names.add_argument("-t", "--tech", action="append", default=[])
    p_names.add_argument("--tier", choices=TIERS, default="small")
    p_names.add_argument("--exact-names", action="store_true")

    # tech
    p_tech = sub.add_parser("tech", help="List registered technology stacks and implied dependencies")
    p_tech.add_argument("tech_action", nargs="?", choices=("list",), default="list")

    # db
    p_db = sub.add_parser("db", help="Manage and sync the SQLite pattern database")
    db_sub = p_db.add_subparsers(dest="db_action", required=True)
    p_sync = db_sub.add_parser("sync", help="Compile patterns/*.json packs into SQLite")
    p_sync.add_argument("--patterns-dir", default=None)
    p_wl = db_sub.add_parser("sync-wordlists", help="Import tech extensions/selectors from ~/projects/wordlists")
    p_wl.add_argument("--wordlists-root", default=None)
    db_sub.add_parser("info", help="Show pattern database statistics")

    # patterns
    p_pat = sub.add_parser("patterns", help="Inspect, toggle, validate, or add patterns")
    pat_sub = p_pat.add_subparsers(dest="pat_action", required=True)
    p_pl = pat_sub.add_parser("list", help="List patterns matching optional filters")
    p_pl.add_argument("-c", "--context", action="append", default=[])
    p_pl.add_argument("-t", "--tech", action="append", default=[])
    p_pl.add_argument("--tag", action="append", default=[], help="Filter by tag (e.g. --tag quick)")
    p_pl.add_argument("--tier", choices=TIERS, default=None)
    p_pl.add_argument("--enabled-only", action="store_true")
    p_pl.add_argument("--search", default=None)

    p_ps = pat_sub.add_parser("show", help="Show full details for one pattern ID")
    p_ps.add_argument("id")

    p_pa = pat_sub.add_parser("add", help="Add a custom user pattern to SQLite")
    p_pa.add_argument("--id", required=True)
    p_pa.add_argument("--context", required=True, choices=VALID_CONTEXTS)
    p_pa.add_argument("--category", default="custom")
    p_pa.add_argument("--style", choices=VALID_STYLES, default="any")
    p_pa.add_argument("--template", required=True)
    p_pa.add_argument("--tech", action="append", default=[])
    p_pa.add_argument("--tier", choices=TIERS, default="small")
    p_pa.add_argument("--weight", type=float, default=0.88)
    p_pa.add_argument("--description", default="")
    p_pa.add_argument("--example", default="")
    p_pa.add_argument("--tag", action="append", default=[], help="Optional tag(s), e.g. --tag quick")

    for act in ("enable", "disable", "delete"):
        p_act = pat_sub.add_parser(act, help=f"{act.capitalize()} a pattern by ID")
        p_act.add_argument("id")

    pat_sub.add_parser("validate", help="Validate all pattern templates, slots, and technology links")

    # feedback
    p_fb = sub.add_parser("feedback", help="Deprecated: legacy scanner feedback ingestion (excluded from automation)")
    fb_sub = p_fb.add_subparsers(dest="fb_action", required=True)
    p_ing = fb_sub.add_parser("ingest", help="Ingest ffuf JSON or plain hit list against JSONL provenance")
    p_ing.add_argument("--provenance", required=True, help="JSONL file generated via `generate --format jsonl`")
    p_ing.add_argument("--ffuf", default=None, help="ffuf JSON report (`ffuf -of json`)")
    p_ing.add_argument("--hits", default=None, help="Plaintext file of matched true-positive words")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    db_path = Path(args.db).expanduser() if args.db else None

    try:
        if getattr(args, "automation", False):
            if args.db:
                raise ValueError("--automation uses source packs, not --db")
            # No persistent database is opened, even on invalid automation inputs.
            if args.command in ("quick", "q"):
                return _cmd_quick(None, args)
            return _cmd_generate(None, args)
        if args.command in ("generate", "gen", "quick", "q") and any(getattr(args, field, None) for field in ("manifest", "reference_date", "patterns_dir")):
            raise ValueError("--manifest, --reference-date and --patterns-dir require --automation")
        with PatternDB(db_path) as db:
            db.ensure_initialized()

            if args.command is None or args.command == "ui":
                return _cmd_ui(db, args)
            if args.command in ("quick", "q"):
                return _cmd_quick(db, args)
            if args.command == "wizard":
                return run_wizard(db)
            if args.command in ("generate", "gen"):
                return _cmd_generate(db, args)
            if args.command == "preview":
                return _cmd_preview(db, args)
            if args.command == "names":
                return _cmd_names(db, args)
            if args.command == "tech":
                return _cmd_tech(db, args)
            if args.command == "db":
                return _cmd_db(db, args)
            if args.command == "patterns":
                return _cmd_patterns(db, args)
            if args.command == "feedback":
                return _cmd_feedback(db, args)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
