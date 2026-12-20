"""Plain-text interactive CLI wizard fallback for non-curses terminals."""

from __future__ import annotations

from pathlib import Path

from wordlist_gen.db import PatternDB, get_default_wordlists_root, get_project_root
from wordlist_gen.engine import generate_wordlist
from wordlist_gen.export import (
    build_cli_command,
    build_ffuf_command,
    export_result,
    parse_date_range,
)
from wordlist_gen.models import STYLE_MODES, TIERS, VALID_CONTEXTS, GenerationRequest
from wordlist_gen.names import load_paths_from_file


def _prompt(label: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        raw = input(f"{label}{suffix}: ").strip()
    except EOFError:
        return default
    return raw if raw else default


def _split_csv(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def run_wizard(db: PatternDB) -> int:
    """Interactive prompt-driven generator wizard."""
    print("\n=== wordlist-gen Interactive Wizard ===")
    print("Leave optional prompts blank to skip. Ctrl+C to exit.\n")

    try:
        names_raw = _prompt("App / service names (comma-separated, e.g. Acme Portal, payhub)")
        objects_raw = _prompt("Domain objects / nouns (comma-separated, e.g. apple, invoice)")
        mutate_raw = _prompt(
            "Discovered paths file or URLs (optional, e.g. /api/?function=get_apple.php)"
        )

        print(f"\nAvailable contexts: {', '.join(VALID_CONTEXTS)}")
        default_ctx = "function" if (objects_raw and not names_raw) else "path"
        ctx_raw = _prompt("Contexts (comma-separated)", default_ctx)
        contexts = [c for c in _split_csv(ctx_raw.lower()) if c in VALID_CONTEXTS] or [default_ctx]

        techs = [t for t in db.list_technologies() if t.slug != "universal"]
        print("\nAvailable technologies:")
        print("  " + ", ".join(t.slug for t in techs))
        tech_raw = _prompt("Technologies (comma-separated, blank for universal)")
        selected_techs = _split_csv(tech_raw.lower())
        if selected_techs:
            direct, implied, _, _, _ = db.resolve_technologies(selected_techs)
            if implied:
                print(f"  -> Active: {', '.join(sorted(direct))} (+ implied: {', '.join(sorted(implied))})")

        tier = _prompt(f"Tier ({'/'.join(TIERS)})", "small").lower()
        if tier not in TIERS:
            tier = "small"

        style = _prompt(f"Naming style ({'/'.join(STYLE_MODES)})", "auto").lower()
        if style not in STYLE_MODES:
            style = "auto"

        limit_raw = _prompt("Word limit (blank = tier default)")
        limit = int(limit_raw) if limit_raw.isdigit() and int(limit_raw) > 0 else None

        date_raw = _prompt("Date range YYYY-MM-DD:YYYY-MM-DD (blank = smart tier dates)")
        date_range = None
        if date_raw:
            try:
                date_range = parse_date_range(date_raw)
            except ValueError as exc:
                print(f"  ! Ignoring invalid date range ({exc})")

        wl_root = get_default_wordlists_root()
        exclude_files: list[Path] = []
        if "path" in contexts and (wl_root / "discovery/paths/medium.txt").is_file():
            ex_choice = _prompt(
                "Exclude static paths wordlist? (none / small / medium / large / custom path)",
                "none",
            )
            if ex_choice in ("small", "medium", "large"):
                candidate_p = wl_root / f"discovery/paths/{ex_choice}.txt"
                if candidate_p.is_file():
                    exclude_files.append(candidate_p)
            elif ex_choice.lower() != "none":
                p = Path(ex_choice).expanduser()
                if p.is_file():
                    exclude_files.append(p)

        mutate_paths: list[str] = []
        mutate_file: str | None = None
        if mutate_raw:
            maybe_file = Path(mutate_raw).expanduser()
            if maybe_file.is_file():
                mutate_paths = load_paths_from_file(maybe_file)
                mutate_file = str(maybe_file)
            else:
                mutate_paths = _split_csv(mutate_raw)

        req = GenerationRequest(
            names=_split_csv(names_raw),
            objects=_split_csv(objects_raw),
            mutate_paths=mutate_paths,
            extract_objects=True,
            techs=selected_techs,
            contexts=contexts,
            style=style,
            tier=tier,
            limit=limit,
            date_range=date_range,
            exclude_files=exclude_files,
        )

        res = generate_wordlist(db, req)
        print(
            f"\nGenerated {len(res.candidates)} candidates from {res.eligible_pattern_count} active patterns"
            + (f" ({res.excluded_count} excluded via static list)" if res.excluded_count else "")
        )
        print("\nTop 20 ranked preview:")
        for idx, cand in enumerate(res.candidates[:20], start=1):
            print(f"  {idx:3d}. {cand.word:<42s} ({cand.score:.3f}  {cand.pattern_id})")

        if not res.candidates:
            print("\nNo candidates produced. Try adding app names, domain objects, or relaxing filters.")
            return 0

        slug_hint = (req.names[0] if req.names else (req.objects[0] if req.objects else "target"))
        slug_clean = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in slug_hint.lower()).strip("-") or "target"
        default_out = str(
            get_project_root() / "rendered" / f"{slug_clean}-{'-'.join(contexts)}-{tier}.txt"
        )
        save_ans = _prompt("\nSave wordlist to file? (path, or 'n' to skip)", default_out)
        saved_path: str | None = None
        if save_ans.lower() not in ("n", "no", "skip"):
            fmt = _prompt("Format (txt / jsonl)", "txt").lower()
            if fmt not in ("txt", "jsonl"):
                fmt = "txt"
            out_p = Path(save_ans).expanduser()
            n_written = export_result(res, out_p, fmt=fmt, db=db)
            saved_path = str(out_p)
            print(f"Saved {n_written} entries to {out_p}")

        print("\nReproducible CLI command:")
        print("  " + build_cli_command(req, output_path=saved_path, mutate_file=mutate_file))
        print("\nReady-to-adapt ffuf command:")
        print("  " + build_ffuf_command(req, output_path=saved_path, mutate_file=mutate_file))
        print()
        return 0
    except KeyboardInterrupt:
        print("\nCancelled.")
        return 130
