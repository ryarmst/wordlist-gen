"""Deterministic, offline candidate generation without persistent user state."""
from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import asdict
from datetime import date
from pathlib import Path

from wordlist_gen import __version__
from wordlist_gen.db import PatternDB
from wordlist_gen.engine import generate_wordlist
from wordlist_gen.models import GenerationRequest


def generate_automation(request: GenerationRequest, args) -> int:
    """Use only source packs and explicit inputs. Never open the user's database."""
    if not args.reference_date:
        raise ValueError("--automation requires --reference-date YYYY-MM-DD")
    if getattr(args, "preview", False):
        raise ValueError("--automation emits payloads; omit --preview")
    request.reference_date = date.fromisoformat(args.reference_date)
    if request.limit is not None and request.limit <= 0:
        raise ValueError("--limit must be positive in automation mode")
    if request.recent_days is not None and request.recent_days <= 0:
        raise ValueError("--recent-days must be positive")
    patterns = Path(args.patterns_dir) if args.patterns_dir else Path(__file__).resolve().parents[2] / "patterns"
    if not patterns.is_dir():
        raise FileNotFoundError(f"Pattern directory not found: {patterns}")
    pack_files = sorted(p for p in patterns.rglob("*") if p.suffix in {".json", ".yaml", ".yml"} and p.is_file())
    if not pack_files:
        raise ValueError(f"No pattern packs in {patterns}")
    versions = [{"path": p.relative_to(patterns).as_posix(), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in pack_files]
    excluded = []
    for path in request.exclude_files:
        if not path.is_file():
            raise FileNotFoundError(f"Exclude file not found: {path}")
        excluded.append({"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    output = Path(args.output) if args.output else None
    manifest_path = Path(args.manifest) if args.manifest else None
    destinations = [p for p in (output, manifest_path) if p is not None]
    inputs = pack_files + request.exclude_files
    if getattr(args, "mutate_paths", None):
        inputs.append(Path(args.mutate_paths))
    if len({p.resolve() for p in destinations}) != len(destinations) or any(p.resolve() == q.resolve() for p in destinations for q in inputs) or any(p.resolve().is_relative_to(patterns.resolve()) for p in destinations):
        raise ValueError("Output and manifest must be distinct and must not overwrite inputs or patterns")
    with PatternDB(Path(":memory:")) as db:
        db.sync_packs(patterns)
        errors = db.validate_all()
        if errors:
            raise ValueError(f"Pattern validation failed: {errors}")
        result = generate_wordlist(db, request)
    words = [c.word for c in result.candidates]
    if any(any(char in word for char in "\r\n\x00") for word in words):
        raise ValueError("Generated candidates must be single-line values without NUL bytes")
    payload_text = "".join(word + "\n" for word in words)
    text = payload_text if args.format == "txt" else "".join(json.dumps(asdict(c), ensure_ascii=False) + "\n" for c in result.candidates)
    manifest = {
        "schema_version": 1,
        "operation": "generate",
        "generator_version": __version__,
        "generator_sha256": hashlib.sha256(json.dumps([
            {"path": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            for path in sorted(Path(__file__).parent.glob("*.py"))
        ], sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
        "request": json.loads(json.dumps(asdict(request), default=str)),
        "pattern_files": versions,
        "patterns_sha256": hashlib.sha256(json.dumps(versions, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
        "exclusions": excluded,
        "format": args.format,
        "entries": len(words),
        "payload_sha256": hashlib.sha256(payload_text.encode("utf-8")).hexdigest(),
        "output_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }
    if manifest_path:
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_bytes((json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(text.encode("utf-8"))
        print(f"Wrote {len(words)} candidates to {output}", file=sys.stderr)
    else:
        if hasattr(sys.stdout, "buffer"):
            sys.stdout.buffer.write(text.encode("utf-8"))
        else:
            sys.stdout.write(text)
    return 0
