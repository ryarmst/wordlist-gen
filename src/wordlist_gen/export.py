"""Helper utilities for exporting wordlists and formatting reproducible CLI / ffuf commands."""

from __future__ import annotations

import json
import shlex
from datetime import date
from pathlib import Path

from wordlist_gen.db import PatternDB
from wordlist_gen.engine import GenerationResult
from wordlist_gen.models import GenerationRequest


def parse_date_range(raw: str) -> tuple[date, date]:
    """Parse 'YYYY-MM-DD:YYYY-MM-DD' into a (start, end) tuple."""
    text = raw.strip()
    if ":" not in text:
        raise ValueError("Date range must be 'YYYY-MM-DD:YYYY-MM-DD'")
    left, right = text.split(":", 1)
    start_d = date.fromisoformat(left.strip())
    end_d = date.fromisoformat(right.strip())
    return (start_d, end_d) if start_d <= end_d else (end_d, start_d)


def export_result(
    result: GenerationResult,
    output_path: Path,
    *,
    fmt: str = "txt",
    db: PatternDB | None = None,
) -> int:
    """Write generated candidates to .txt or .jsonl (UTF-8, LF) and record telemetry."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as fh:
        if fmt == "jsonl":
            for cand in result.candidates:
                fh.write(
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
                    + "\n"
                )
        else:
            for cand in result.candidates:
                fh.write(cand.word + "\n")

    if db is not None and result.pattern_hits:
        db.record_telemetry(generated_counts=result.pattern_hits)

    return len(result.candidates)


def build_cli_command(
    request: GenerationRequest,
    *,
    output_path: str | None = None,
    fmt: str = "txt",
    mutate_file: str | None = None,
) -> str:
    """Construct the exact non-interactive CLI command reproducing a GenerationRequest."""
    # Emit ultra-short `quick` syntax when running quick preset on simple target word(s)
    if (
        request.tags == ["quick"]
        and not request.mutate_paths
        and not mutate_file
        and not request.categories
        and request.date_range is None
        and request.recent_days is None
        and not request.exact_names
        and not request.with_leading_slash
        and ((request.names and not request.objects) or (request.objects and not request.names))
    ):
        words = request.names if request.names else request.objects
        parts = ["./wordlist-gen", "quick", *[shlex.quote(w) for w in words]]
        if request.techs:
            parts.extend(["--tech", shlex.quote(",".join(request.techs))])
        if request.contexts and request.contexts != ["path"]:
            parts.extend(["--context", shlex.quote(",".join(request.contexts))])
        if request.style != "auto":
            parts.extend(["--style", shlex.quote(request.style)])
        if request.limit is not None and request.limit != 100:
            parts.extend(["--limit", str(request.limit)])
        for ex in request.exclude_files:
            parts.extend(["--exclude", shlex.quote(str(ex))])
        if fmt != "txt":
            parts.extend(["--format", shlex.quote(fmt)])
        if output_path:
            parts.extend(["-o", shlex.quote(output_path)])
        return " ".join(parts)

    parts = ["./wordlist-gen", "generate"]
    for name in request.names:
        parts.extend(["--name", shlex.quote(name)])
    for obj in request.objects:
        parts.extend(["--object", shlex.quote(obj)])
    if mutate_file:
        parts.extend(["--mutate-paths", shlex.quote(mutate_file)])
    else:
        for mp in request.mutate_paths:
            parts.extend(["--mutate-url", shlex.quote(mp)])
    if not request.extract_objects:
        parts.append("--no-extract-objects")
    if request.techs:
        parts.extend(["--tech", shlex.quote(",".join(request.techs))])
    if request.contexts:
        parts.extend(["--context", shlex.quote(",".join(request.contexts))])
    if request.categories:
        parts.extend(["--categories", shlex.quote(",".join(request.categories))])
    for tag in request.tags:
        parts.extend(["--tag", shlex.quote(tag)])
    if request.style != "auto":
        parts.extend(["--style", shlex.quote(request.style)])
    parts.extend(["--tier", shlex.quote(request.tier)])
    if request.limit is not None:
        parts.extend(["--limit", str(request.limit)])
    if request.date_range is not None:
        s_d, e_d = request.date_range
        parts.extend(["--date-range", f"{s_d.isoformat()}:{e_d.isoformat()}"])
    if request.recent_days is not None:
        parts.extend(["--recent-days", str(request.recent_days)])
    if request.exact_names:
        parts.append("--exact-names")
    for ex in request.exclude_files:
        parts.extend(["--exclude", shlex.quote(str(ex))])
    if request.with_leading_slash:
        parts.append("--with-leading-slash")
    if fmt != "txt":
        parts.extend(["--format", shlex.quote(fmt)])
    if output_path:
        parts.extend(["-o", shlex.quote(output_path)])
    return " ".join(parts)


def build_ffuf_command(
    request: GenerationRequest,
    *,
    output_path: str | None = None,
    mutate_file: str | None = None,
) -> str:
    """Build a ready-to-adapt ffuf one-liner matching the selected context."""
    primary_ctx = request.contexts[0] if request.contexts else "path"
    if primary_ctx == "function":
        ffuf_tail = 'ffuf -u "https://target.example/api/?function=FUZZ"'
    elif primary_ctx == "param":
        ffuf_tail = 'ffuf -u "https://target.example/api/endpoint?FUZZ=1"'
    elif primary_ctx == "subdomain":
        ffuf_tail = 'ffuf -u "https://target.example" -H "Host: FUZZ.target.example"'
    elif primary_ctx == "auth":
        ffuf_tail = 'ffuf -u "https://target.example/login" -X POST -d "username=FUZZ&password=test"'
    else:
        ffuf_tail = 'ffuf -u "https://target.example/FUZZ"'

    if output_path:
        return f"{ffuf_tail} -w {shlex.quote(output_path)}"
    gen_cmd = build_cli_command(request, mutate_file=mutate_file)
    return f"{gen_cmd} | {ffuf_tail} -w -"
