"""Core data structures and constants for wordlist-gen."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

TIER_ORDER: dict[str, int] = {"small": 0, "medium": 1, "large": 2}
TIERS: tuple[str, ...] = ("small", "medium", "large")
DEFAULT_LIMITS: dict[str, int] = {"small": 500, "medium": 5000, "large": 25000}

VALID_CONTEXTS: tuple[str, ...] = (
    "path",
    "function",
    "api",
    "param",
    "subdomain",
    "auth",
)

VALID_STYLES: tuple[str, ...] = (
    "any",
    "snake",
    "camel",
    "pascal",
    "kebab",
    "dot",
    "flat",
)

STYLE_MODES: tuple[str, ...] = (
    "auto",
    "all",
    "snake",
    "camel",
    "pascal",
    "kebab",
    "dot",
    "flat",
)

ASSET_SLOTS: frozenset[str] = frozenset(
    {"dir_prefix", "dir", "filename", "stem", "orig_ext"}
)


@dataclass(frozen=True)
class WeightedValue:
    """A single slot candidate with a normalized probability weight in (0, 1]."""

    value: str
    weight: float
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DiscoveredPath:
    """A parsed existing URL/path discovered on a target for mutation & extraction."""

    raw: str
    directory: str
    filename: str
    stem: str
    ext: str
    weight: float = 1.0
    extracted_verb: str | None = None
    extracted_obj: str | None = None

    @property
    def dir_prefix(self) -> str:
        return f"{self.directory}/" if self.directory else ""


@dataclass(frozen=True)
class Technology:
    """Technology definition registered in the pattern database."""

    slug: str
    category: str
    case_sensitive: bool = False
    default_style: str = "any"
    implies: tuple[str, ...] = ()
    description: str = ""


@dataclass(frozen=True)
class PatternRecord:
    """A pattern template stored in the pattern database."""

    id: str
    context: str
    category: str
    style: str
    template: str
    base_weight: float
    min_tier: str
    source: str = "builtin"
    enabled: bool = True
    description: str = ""
    example: str = ""
    techs: tuple[tuple[str, float], ...] = ()
    tags: tuple[str, ...] = ()
    times_generated: int = 0
    times_tested: int = 0
    true_positives: int = 0


@dataclass
class GenerationRequest:
    """Complete parameter set for a wordlist generation run."""

    names: list[str] = field(default_factory=list)
    objects: list[str] = field(default_factory=list)
    mutate_paths: list[str] = field(default_factory=list)
    extract_objects: bool = True
    techs: list[str] = field(default_factory=list)
    contexts: list[str] = field(default_factory=lambda: ["path"])
    categories: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    style: str = "auto"
    tier: str = "small"
    limit: int | None = None
    date_range: tuple[date, date] | None = None
    recent_days: int | None = None
    exact_names: bool = False
    exclude_files: list[Path] = field(default_factory=list)
    with_leading_slash: bool = False
    reference_date: date | None = None
    max_per_pattern: int | None = None

    def effective_limit(self) -> int:
        if self.limit is not None and self.limit > 0:
            return self.limit
        return DEFAULT_LIMITS.get(self.tier, 500)


@dataclass(frozen=True)
class Candidate:
    """A single ranked output word with provenance metadata."""

    word: str
    score: float
    pattern_id: str
    context: str
    category: str
    style: str
