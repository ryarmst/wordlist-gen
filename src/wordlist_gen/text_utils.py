"""Text tokenization, casing transforms, and English noun inflection utilities."""

from __future__ import annotations

import re

_CAMEL_BOUNDARY_1 = re.compile(r"([A-Z]+)([A-Z][a-z])")
_CAMEL_BOUNDARY_2 = re.compile(r"([a-z0-9])([A-Z])")
_SPLIT_RE = re.compile(r"[^A-Za-z0-9]+")

IRREGULAR_PLURALS: dict[str, str] = {
    "person": "people",
    "child": "children",
    "man": "men",
    "woman": "women",
    "status": "statuses",
    "alias": "aliases",
    "index": "indices",
    "matrix": "matrices",
    "vertex": "vertices",
    "analysis": "analyses",
    "basis": "bases",
    "datum": "data",
    "media": "media",
    "info": "info",
    "staff": "staff",
    "feedback": "feedback",
    "auth": "auth",
    "access": "access",
    "news": "news",
    "series": "series",
    "species": "species",
    "bus": "buses",
    "quiz": "quizzes",
}

IRREGULAR_SINGULARS: dict[str, str] = {
    v: k for k, v in IRREGULAR_PLURALS.items() if k != v
}

UNCOUNTABLE_NOUNS: frozenset[str] = frozenset(
    {
        "data",
        "info",
        "metadata",
        "feedback",
        "auth",
        "access",
        "billing",
        "config",
        "settings",
        "analytics",
        "metrics",
        "status",
        "news",
        "staff",
        "software",
        "hardware",
        "cache",
        "health",
    }
)


def tokenize_identifier(text: str) -> list[str]:
    """Split camelCase, PascalCase, snake_case, kebab-case, or spaced text into lowercase tokens."""
    cleaned = text.strip()
    if not cleaned:
        return []
    # Split camel/Pascal boundaries before splitting punctuation
    spaced = _CAMEL_BOUNDARY_1.sub(r"\1 \2", cleaned)
    spaced = _CAMEL_BOUNDARY_2.sub(r"\1 \2", spaced)
    parts = [p.lower() for p in _SPLIT_RE.split(spaced) if p]
    return parts


def pluralize_word(word: str) -> str:
    """Convert a single lowercase English noun token to its common plural form."""
    w = word.lower().strip()
    if not w:
        return w
    if w in IRREGULAR_PLURALS:
        return IRREGULAR_PLURALS[w]
    if w in UNCOUNTABLE_NOUNS:
        return w
    if w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w
    if len(w) > 2 and w.endswith("y") and w[-2] not in "aeiou":
        return w[:-1] + "ies"
    if w.endswith(("s", "x", "z", "ch", "sh")):
        return w + "es"
    if w.endswith("fe") and len(w) > 2:
        return w[:-2] + "ves"
    if w.endswith("f") and len(w) > 2 and not w.endswith("ff"):
        # Keep common tech nouns like staff/proof/chief/brief/pdf safe
        if w in {"leaf", "shelf", "self", "wolf", "half", "calf", "loaf", "thief"}:
            return w[:-1] + "ves"
    return w + "s"


def singularize_word(word: str) -> str:
    """Convert a single lowercase English plural token back toward its singular form."""
    w = word.lower().strip()
    if not w:
        return w
    if w in IRREGULAR_SINGULARS:
        return IRREGULAR_SINGULARS[w]
    if w in UNCOUNTABLE_NOUNS:
        return w
    if len(w) > 3 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith(("ches", "shes", "sses", "xes", "zes")):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is", "as")):
        return w[:-1]
    return w


def pluralize_phrase(text: str) -> str:
    """Pluralize the final token of an identifier/phrase, preserving delimiter style."""
    tokens = tokenize_identifier(text)
    if not tokens:
        return text
    plural_tokens = [*tokens[:-1], pluralize_word(tokens[-1])]
    return _rejoin_like(text, plural_tokens)


def singularize_phrase(text: str) -> str:
    """Singularize the final token of an identifier/phrase, preserving delimiter style."""
    tokens = tokenize_identifier(text)
    if not tokens:
        return text
    singular_tokens = [*tokens[:-1], singularize_word(tokens[-1])]
    return _rejoin_like(text, singular_tokens)


def _rejoin_like(original: str, tokens: list[str]) -> str:
    if "_" in original:
        return "_".join(tokens)
    if "-" in original:
        return "-".join(tokens)
    if "." in original:
        return ".".join(tokens)
    if " " in original.strip():
        return " ".join(tokens)
    if any(ch.isupper() for ch in original):
        if original[0].isupper():
            return "".join(t.capitalize() for t in tokens)
        return tokens[0] + "".join(t.capitalize() for t in tokens[1:])
    return "".join(tokens)


def apply_modifier(value: str, modifier: str) -> str:
    """Apply a single DSL string transform modifier to a slot value."""
    if not value:
        return value

    if modifier == "lower":
        return value.lower()
    if modifier == "upper":
        return value.upper()
    if modifier == "plural":
        return pluralize_phrase(value)
    if modifier == "singular":
        return singularize_phrase(value)

    tokens = tokenize_identifier(value)
    if not tokens:
        return value

    if modifier == "snake":
        return "_".join(tokens)
    if modifier == "kebab":
        return "-".join(tokens)
    if modifier == "dot":
        return ".".join(tokens)
    if modifier == "compact":
        return "".join(tokens)
    if modifier == "pascal":
        return "".join(t.capitalize() for t in tokens)
    if modifier == "camel":
        return tokens[0] + "".join(t.capitalize() for t in tokens[1:])
    if modifier == "title":
        return " ".join(t.capitalize() for t in tokens)

    raise ValueError(f"Unknown DSL modifier: {modifier!r}")
