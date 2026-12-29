"""Weighted best-first priority-queue wordlist compiler."""

from __future__ import annotations

import heapq
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from wordlist_gen.db import PatternDB
from wordlist_gen.dsl import ParsedTemplate, SlotToken, parse_template
from wordlist_gen.models import (
    ASSET_SLOTS,
    TIER_ORDER,
    Candidate,
    DiscoveredPath,
    GenerationRequest,
    PatternRecord,
    WeightedValue,
)
from wordlist_gen.names import (
    expand_app_names,
    expand_domain_objects,
    parse_discovered_paths,
)
from wordlist_gen.slots import resolve_copy_slot, resolve_date_slot

_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,61}[a-z0-9])?$")
_BAD_JOIN_RE = re.compile(r"(__|--|//|\.\.|_\.|\-\.|\._|\.-|\s{2,})")


@dataclass
class _CompiledPattern:
    record: PatternRecord
    parsed: ParsedTemplate
    base_score: float
    # Each dimension holds a list of WeightedValue (or DiscoveredPath wrapped in WeightedValue)
    dimensions: list[list[WeightedValue]]
    # Maps token_index -> (dim_index, asset_attr_or_None)
    token_bindings: dict[int, tuple[int, str | None]]


@dataclass
class GenerationResult:
    candidates: list[Candidate]
    app_names: list[WeightedValue]
    domain_objects: list[WeightedValue]
    discovered_paths: list[DiscoveredPath]
    direct_techs: set[str]
    implied_techs: set[str]
    eligible_pattern_count: int
    excluded_count: int = 0
    pattern_hits: dict[str, int] = field(default_factory=dict)


def _telemetry_multiplier(rec: PatternRecord) -> float:
    """Bayesian smoothing multiplier from historical test/hit telemetry."""
    if rec.times_tested <= 0:
        return 1.0
    # Prior: 1 hit in 20 tests (5% baseline)
    rate = (rec.true_positives + 1.0) / (rec.times_tested + 20.0)
    mult = rate / 0.05
    return max(0.65, min(1.45, round(mult, 4)))


def _style_multiplier(
    pattern_style: str,
    requested_style: str,
    preferred_styles: set[str],
) -> float | None:
    """Return style weight multiplier, or None if pattern should be filtered out."""
    if requested_style == "all":
        return 1.0
    if requested_style != "auto":
        if pattern_style == requested_style:
            return 1.08
        if pattern_style == "any":
            return 0.96
        return None
    # Auto mode: boost stack's preferred convention while retaining alternatives
    if pattern_style == "any" or not preferred_styles:
        return 1.0
    if pattern_style in preferred_styles:
        return 1.10
    return 0.86


def _load_exclude_set(paths: list[Path]) -> set[str]:
    excluded: set[str] = set()
    for path in paths:
        if not path.is_file():
            raise FileNotFoundError(f"Exclude file not found: {path}")
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                s = line.strip()
                if s and not s.startswith("#"):
                    excluded.add(s)
                    excluded.add(s.lstrip("/"))
    return excluded


def _normalize_word(
    raw: str,
    *,
    context: str,
    case_sensitive: bool,
    with_leading_slash: bool,
    literal_fragments: tuple[str, ...] = (),
) -> str | None:
    """Apply context-specific normalization & hygiene checks. Returns None to reject."""
    word = raw.strip()
    if not word:
        return None

    # Reject dangling separator artifacts from optional slots
    # Allow leading dot for hidden files (.env.app, .app.php.swp) and " - Copy"
    check_str = word
    # Preserve separators inside supplied asset names; still validate template joins.
    for fragment in sorted(set(literal_fragments), key=lambda s: (-len(s), s)):
        if fragment:
            check_str = check_str.replace(fragment, "literal")
    check_str = check_str[1:] if check_str.startswith(".") else check_str
    # Allow leading dot after directory slash (e.g. admin/.export.php.swp)
    check_str = check_str.replace("/.", "/")
    if _BAD_JOIN_RE.search(check_str):
        return None

    if context in ("path", "api"):
        word = word.lstrip("/")
        if not word or word.endswith((".", "_", "-")):
            return None
        if not case_sensitive and context == "path":
            # Keep exact case if pattern explicitly requested Pascal/Camel/Upper
            pass
        if with_leading_slash:
            word = "/" + word
        return word

    if context == "subdomain":
        word = word.lower().strip(".-")
        if not word or " " in word or "/" in word or "_" in word:
            return None
        if not _DNS_LABEL_RE.match(word):
            return None
        return word

    if context in ("function", "param"):
        if word.startswith(("_", "-", ".")) or word.endswith(("_", "-", ".")):
            return None
        return word

    if context == "auth":
        if word.startswith(("_", "-", ":", ".")) or word.endswith(("_", "-", ":")):
            return None
        return word

    return word


def _literal_fragments(cp: _CompiledPattern, indices: tuple[int, ...]) -> tuple[str, ...]:
    fragments = []
    for dimension, index in zip(cp.dimensions, indices):
        value = dimension[index]
        asset = value.meta.get("asset")
        if asset:
            fragments.extend((asset.directory, asset.filename, asset.stem))
    return tuple(fragments)


def _resolve_static_or_dynamic_slot(
    db: PatternDB,
    slot: SlotToken,
    *,
    context: str,
    active_techs: set[str],
    request: GenerationRequest,
    app_names: list[WeightedValue],
    domain_objects: list[WeightedValue],
) -> list[WeightedValue]:
    """Resolve a single non-asset slot into sorted WeightedValue entries."""
    if slot.name == "name":
        if context in ("subdomain", "auth", "api"):
            filtered = [v for v in app_names if not v.meta.get("is_domain_form")]
            vals = filtered if filtered else list(app_names)
        else:
            vals = list(app_names)
    elif slot.name == "obj":
        vals = list(domain_objects)
    elif slot.name == "date":
        vals = resolve_date_slot(
            slot.filter_name,
            tier=request.tier,
            reference_date=request.reference_date,
            date_range=request.date_range,
            recent_days=request.recent_days,
        )
    elif slot.name == "copy":
        vals = resolve_copy_slot(slot.filter_name, tier=request.tier)
    else:
        # Look up exact slot:filter first, then fallback to base slot name
        vals = db.get_slot_values(
            slot.slot_key, active_techs=active_techs, tier=request.tier
        )
        if not vals and slot.filter_name:
            vals = db.get_slot_values(
                slot.name, active_techs=active_techs, tier=request.tier
            )

    if slot.optional:
        # Omitted value carries weight 1.0; populated optional values scaled slightly
        optional_vals = [WeightedValue("", 1.0)]
        for v in vals:
            if v.value != "":
                optional_vals.append(WeightedValue(v.value, round(v.weight * 0.90, 4), v.meta))
        return optional_vals

    return vals


def _compile_pattern(
    db: PatternDB,
    rec: PatternRecord,
    *,
    active_techs: set[str],
    direct_techs: set[str],
    preferred_styles: set[str],
    request: GenerationRequest,
    app_names: list[WeightedValue],
    domain_objects: list[WeightedValue],
    discovered_paths: list[DiscoveredPath],
) -> _CompiledPattern | None:
    """Compile a PatternRecord into indexed slot dimensions for lazy heap expansion."""
    style_mult = _style_multiplier(rec.style, request.style, preferred_styles)
    if style_mult is None:
        return None

    # Compute strongest tech boost among active techs (clamped to avoid runaway stacking)
    tech_boost = 0.0
    matched_direct_tech = False
    for tslug, boost in rec.techs:
        if tslug in active_techs:
            if tslug in direct_techs:
                matched_direct_tech = True
                tech_boost = max(tech_boost, min(1.22, boost * 1.08))
            elif tslug != "universal":
                tech_boost = max(tech_boost, min(1.15, boost * 1.04))
            else:
                tech_boost = max(tech_boost, boost)
    if tech_boost <= 0.0:
        return None
    if matched_direct_tech and rec.context == "function":
        tech_boost = max(tech_boost, 1.12)
    if rec.category == "mutation" and discovered_paths:
        # User explicitly provided discovered assets to mutate; prioritize alongside tech patterns
        tech_boost = max(tech_boost, 1.12)

    parsed = parse_template(rec.template)
    dimensions: list[list[WeightedValue]] = []
    dim_index_by_key: dict[tuple[Any, ...], int] = {}
    token_bindings: dict[int, tuple[int, str | None]] = {}

    # Check if pattern uses discovered-path asset slots
    asset_slots_used = {t.name for t in parsed.slots if t.name in ASSET_SLOTS}
    if asset_slots_used:
        if not discovered_paths:
            return None
        needs_ext = "orig_ext" in asset_slots_used
        needs_dir = "dir" in asset_slots_used
        eligible_assets = [
            d
            for d in discovered_paths
            if (not needs_ext or d.ext) and (not needs_dir or d.directory)
        ]
        if not eligible_assets:
            return None
        asset_dim_idx = len(dimensions)
        dimensions.append(
            [
                WeightedValue(
                    value=d.filename,
                    weight=d.weight,
                    meta={"asset": d},
                )
                for d in eligible_assets
            ]
        )
        dim_index_by_key[("__asset__",)] = asset_dim_idx

    for tok_idx, token in enumerate(parsed.tokens):
        if not isinstance(token, SlotToken):
            continue

        if token.name in ASSET_SLOTS:
            token_bindings[tok_idx] = (dim_index_by_key[("__asset__",)], token.name)
            continue

        # Share a single dimension across repeated entity slots ({name}, {obj})
        # and repeated identical separator slots so a template binds consistently
        if token.name in ("name", "obj"):
            dim_key: tuple[Any, ...] = (token.name, token.optional)
        elif token.name == "sep":
            dim_key = ("sep", token.filter_name, token.optional)
        elif token.name == "verb":
            dim_key = ("verb", token.filter_name, token.optional)
        else:
            dim_key = (token.name, token.filter_name, token.optional, tok_idx)

        if dim_key not in dim_index_by_key:
            vals = _resolve_static_or_dynamic_slot(
                db,
                token,
                context=rec.context,
                active_techs=active_techs,
                request=request,
                app_names=app_names,
                domain_objects=domain_objects,
            )
            if not vals:
                return None
            dim_index_by_key[dim_key] = len(dimensions)
            dimensions.append(vals)

        token_bindings[tok_idx] = (dim_index_by_key[dim_key], None)

    if not dimensions:
        return None

    telem = _telemetry_multiplier(rec)
    base_score = rec.base_weight * tech_boost * style_mult * telem
    return _CompiledPattern(
        record=rec,
        parsed=parsed,
        base_score=base_score,
        dimensions=dimensions,
        token_bindings=token_bindings,
    )


def _render_compiled(cp: _CompiledPattern, indices: tuple[int, ...]) -> tuple[str, float]:
    """Render candidate string and compute exact multiplicative score for an index tuple."""
    score = cp.base_score
    for dim_idx, val_idx in enumerate(indices):
        score *= cp.dimensions[dim_idx][val_idx].weight

    token_values: dict[int, str] = {}
    for tok_idx, (dim_idx, asset_attr) in cp.token_bindings.items():
        wv = cp.dimensions[dim_idx][indices[dim_idx]]
        if asset_attr is not None:
            asset: DiscoveredPath = wv.meta["asset"]
            if asset_attr == "dir_prefix":
                token_values[tok_idx] = asset.dir_prefix
            elif asset_attr == "dir":
                token_values[tok_idx] = asset.directory
            elif asset_attr == "filename":
                token_values[tok_idx] = asset.filename
            elif asset_attr == "stem":
                token_values[tok_idx] = asset.stem
            elif asset_attr == "orig_ext":
                token_values[tok_idx] = asset.ext
        else:
            token_values[tok_idx] = wv.value

    return cp.parsed.render(token_values), round(score, 6)


def generate_wordlist(db: PatternDB, request: GenerationRequest) -> GenerationResult:
    """Run lazy weighted best-first wordlist generation for a GenerationRequest."""
    direct_techs, implied_techs, active_techs, case_sensitive, preferred_styles = (
        db.resolve_technologies(request.techs)
    )

    discovered = parse_discovered_paths(request.mutate_paths)

    # Combine explicit objects with optional verb+object extractions from discovered paths
    combined_objects = list(request.objects)
    if request.extract_objects:
        for d in discovered:
            if d.extracted_obj and d.extracted_obj not in combined_objects:
                combined_objects.append(d.extracted_obj)

    app_names = expand_app_names(
        request.names,
        exact=request.exact_names,
        case_sensitive=case_sensitive,
        tier=request.tier,
    )
    domain_objects = expand_domain_objects(
        combined_objects,
        exact=request.exact_names,
        tier=request.tier,
    )

    # Smart bidirectional fallback when the user provides only one input type
    effective_names = app_names
    effective_objects = domain_objects
    if not effective_objects and request.names:
        effective_objects = expand_domain_objects(
            request.names, exact=request.exact_names, tier=request.tier
        )
    if not effective_names and combined_objects:
        effective_names = expand_app_names(
            combined_objects,
            exact=request.exact_names,
            case_sensitive=case_sensitive,
            tier=request.tier,
        )

    raw_patterns = db.list_patterns(
        contexts=request.contexts or ["path"],
        techs=active_techs,
        categories=request.categories or None,
        tags=request.tags or None,
        tier=request.tier,
        enabled_only=True,
    )

    compiled: list[_CompiledPattern] = []
    for rec in raw_patterns:
        cp = _compile_pattern(
            db,
            rec,
            active_techs=active_techs,
            direct_techs=direct_techs,
            preferred_styles=preferred_styles,
            request=request,
            app_names=effective_names,
            domain_objects=effective_objects,
            discovered_paths=discovered,
        )
        if cp is not None:
            compiled.append(cp)

    limit = request.effective_limit()
    exclude_set = _load_exclude_set(request.exclude_files)

    if not compiled:
        return GenerationResult(
            candidates=[],
            app_names=effective_names,
            domain_objects=effective_objects,
            discovered_paths=discovered,
            direct_techs=direct_techs,
            implied_techs=implied_techs,
            eligible_pattern_count=0,
        )

    # Diversity cap per pattern so no single prolific pattern swamps the top budget
    if request.max_per_pattern is not None and request.max_per_pattern > 0:
        per_pattern_cap = request.max_per_pattern
    elif len(compiled) <= 2:
        per_pattern_cap = limit
    else:
        ratio = {"small": 0.22, "medium": 0.18, "large": 0.15}.get(request.tier, 0.20)
        floor = {"small": 12, "medium": 40, "large": 100}.get(request.tier, 12)
        per_pattern_cap = max(floor, int(limit * ratio))

    # Global max-heap (negated score) + soft overflow heap for capped patterns
    # Heap item: (-score, pattern_idx, idx_tuple)
    heap: list[tuple[float, int, tuple[int, ...]]] = []
    overflow_heap: list[tuple[float, int, tuple[int, ...]]] = []
    visited: list[set[tuple[int, ...]]] = [set() for _ in compiled]
    emitted_per_pattern: list[int] = [0] * len(compiled)

    def _tuple_score(p_idx: int, indices: tuple[int, ...]) -> float:
        cp = compiled[p_idx]
        s = cp.base_score
        for d_idx, v_idx in enumerate(indices):
            s *= cp.dimensions[d_idx][v_idx].weight
        return s

    for p_idx, cp in enumerate(compiled):
        zero = (0,) * len(cp.dimensions)
        visited[p_idx].add(zero)
        heapq.heappush(heap, (-_tuple_score(p_idx, zero), p_idx, zero))

    candidates: list[Candidate] = []
    seen_words: set[str] = set()
    excluded_count = 0
    pattern_hits: dict[str, int] = {}

    def _push_neighbors(
        target_heap: list[tuple[float, int, tuple[int, ...]]],
        p_idx: int,
        indices: tuple[int, ...],
    ) -> None:
        cp = compiled[p_idx]
        vis = visited[p_idx]
        for dim_idx, val_idx in enumerate(indices):
            nxt = val_idx + 1
            if nxt < len(cp.dimensions[dim_idx]):
                neighbor = indices[:dim_idx] + (nxt,) + indices[dim_idx + 1 :]
                if neighbor not in vis:
                    vis.add(neighbor)
                    heapq.heappush(target_heap, (-_tuple_score(p_idx, neighbor), p_idx, neighbor))

    # Phase 1: Diverse best-first expansion respecting soft per-pattern cap
    while heap and len(candidates) < limit:
        neg_score, p_idx, indices = heapq.heappop(heap)
        if emitted_per_pattern[p_idx] >= per_pattern_cap:
            heapq.heappush(overflow_heap, (neg_score, p_idx, indices))
            continue

        _push_neighbors(heap, p_idx, indices)

        cp = compiled[p_idx]
        raw_word, score = _render_compiled(cp, indices)
        word = _normalize_word(
            raw_word,
            context=cp.record.context,
            case_sensitive=case_sensitive,
            with_leading_slash=request.with_leading_slash,
            literal_fragments=_literal_fragments(cp, indices),
        )
        if not word:
            continue
        if word in seen_words:
            continue
        if exclude_set and (word in exclude_set or word.lstrip("/") in exclude_set):
            excluded_count += 1
            continue

        seen_words.add(word)
        emitted_per_pattern[p_idx] += 1
        pattern_hits[cp.record.id] = pattern_hits.get(cp.record.id, 0) + 1
        candidates.append(
            Candidate(
                word=word,
                score=score,
                pattern_id=cp.record.id,
                context=cp.record.context,
                category=cp.record.category,
                style=cp.record.style,
            )
        )

    # Phase 2: If diverse pass ended below limit, drain overflow heap smoothly
    while overflow_heap and len(candidates) < limit:
        _, p_idx, indices = heapq.heappop(overflow_heap)
        _push_neighbors(overflow_heap, p_idx, indices)

        cp = compiled[p_idx]
        raw_word, score = _render_compiled(cp, indices)
        word = _normalize_word(
            raw_word,
            context=cp.record.context,
            case_sensitive=case_sensitive,
            with_leading_slash=request.with_leading_slash,
            literal_fragments=_literal_fragments(cp, indices),
        )
        if not word or word in seen_words:
            continue
        if exclude_set and (word in exclude_set or word.lstrip("/") in exclude_set):
            excluded_count += 1
            continue

        seen_words.add(word)
        emitted_per_pattern[p_idx] += 1
        pattern_hits[cp.record.id] = pattern_hits.get(cp.record.id, 0) + 1
        candidates.append(
            Candidate(
                word=word,
                score=score,
                pattern_id=cp.record.id,
                context=cp.record.context,
                category=cp.record.category,
                style=cp.record.style,
            )
        )

    return GenerationResult(
        candidates=candidates,
        app_names=effective_names,
        domain_objects=effective_objects,
        discovered_paths=discovered,
        direct_techs=direct_techs,
        implied_techs=implied_techs,
        eligible_pattern_count=len(compiled),
        excluded_count=excluded_count,
        pattern_hits=pattern_hits,
    )
