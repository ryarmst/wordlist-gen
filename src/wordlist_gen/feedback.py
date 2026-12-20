"""Empirical feedback ingestion from ffuf JSON or plain hit lists into pattern_telemetry."""

from __future__ import annotations

import json
from pathlib import Path

from wordlist_gen.db import PatternDB


def _load_provenance(provenance_path: Path) -> tuple[dict[str, str], dict[str, int]]:
    """Read a JSONL provenance file mapping word -> pattern_id and counting tested patterns."""
    word_to_pattern: dict[str, str] = {}
    tested_counts: dict[str, int] = {}
    with provenance_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            item = json.loads(line)
            word = str(item.get("word", "")).strip()
            pid = str(item.get("pattern_id", "")).strip()
            if word and pid:
                word_to_pattern[word] = pid
                word_to_pattern[word.lstrip("/")] = pid
                tested_counts[pid] = tested_counts.get(pid, 0) + 1
    return word_to_pattern, tested_counts


def _extract_ffuf_hits(ffuf_path: Path) -> set[str]:
    """Extract matched FUZZ words from an ffuf `-of json` report."""
    data = json.loads(ffuf_path.read_text(encoding="utf-8"))
    hits: set[str] = set()
    for entry in data.get("results", []):
        inp = entry.get("input", {})
        if isinstance(inp, dict):
            for val in inp.values():
                if isinstance(val, str) and val.strip():
                    hits.add(val.strip())
                    hits.add(val.strip().lstrip("/"))
    return hits


def _extract_plain_hits(hits_path: Path) -> set[str]:
    hits: set[str] = set()
    with hits_path.open("r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            s = line.strip()
            if s and not s.startswith("#"):
                hits.add(s)
                hits.add(s.lstrip("/"))
    return hits


def ingest_feedback(
    db: PatternDB,
    *,
    provenance_path: Path,
    ffuf_path: Path | None = None,
    hits_path: Path | None = None,
) -> dict[str, int]:
    """Update pattern_telemetry from a JSONL provenance file and hit report."""
    word_to_pattern, tested_counts = _load_provenance(provenance_path)
    matched_words: set[str] = set()
    if ffuf_path is not None:
        matched_words |= _extract_ffuf_hits(ffuf_path)
    if hits_path is not None:
        matched_words |= _extract_plain_hits(hits_path)

    hit_counts: dict[str, int] = {}
    matched_hits = 0
    seen_words: set[str] = set()
    for w in matched_words:
        norm = w.lstrip("/")
        if norm in seen_words:
            continue
        pid = word_to_pattern.get(w) or word_to_pattern.get(norm)
        if pid:
            seen_words.add(norm)
            hit_counts[pid] = hit_counts.get(pid, 0) + 1
            matched_hits += 1

    db.record_telemetry(tested_counts=tested_counts, hit_counts=hit_counts)
    return {
        "patterns_tested": len(tested_counts),
        "words_tested": sum(tested_counts.values()),
        "true_positives_recorded": matched_hits,
        "patterns_with_hits": len(hit_counts),
    }
