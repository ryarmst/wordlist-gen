"""Pattern template DSL parser and validator.

Syntax:
    {slot}
    {slot?}
    {slot:filter}
    {slot|mod1|mod2}
    {slot:filter|mod1|mod2?}

Literal braces can be escaped as `{{` and `}}`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from wordlist_gen.text_utils import apply_modifier

VALID_MODIFIERS: frozenset[str] = frozenset(
    {
        "lower",
        "upper",
        "snake",
        "kebab",
        "dot",
        "camel",
        "pascal",
        "compact",
        "plural",
        "singular",
        "title",
    }
)

_SLOT_EXPR_RE = re.compile(
    r"^(?P<name>[a-z][a-z0-9_]*)"
    r"(?::(?P<filter>[a-z0-9_]+))?"
    r"(?P<mods>(?:\|[a-z]+)*)"
    r"(?P<opt>\?)?$"
)


@dataclass(frozen=True)
class LiteralToken:
    text: str


@dataclass(frozen=True)
class SlotToken:
    name: str
    filter_name: str | None = None
    modifiers: tuple[str, ...] = ()
    optional: bool = False
    raw: str = ""

    @property
    def slot_key(self) -> str:
        """Lookup key used for slot databases/resolvers (e.g. 'sep:file' or 'bak_ext')."""
        return f"{self.name}:{self.filter_name}" if self.filter_name else self.name


TemplateToken = LiteralToken | SlotToken


@dataclass(frozen=True)
class ParsedTemplate:
    raw: str
    tokens: tuple[TemplateToken, ...]

    @property
    def slots(self) -> tuple[SlotToken, ...]:
        return tuple(t for t in self.tokens if isinstance(t, SlotToken))

    def render(self, values: dict[int, str]) -> str:
        """Render the template given a mapping from token index -> raw slot value."""
        out: list[str] = []
        for idx, token in enumerate(self.tokens):
            if isinstance(token, LiteralToken):
                out.append(token.text)
            else:
                val = values.get(idx, "")
                if val:
                    for mod in token.modifiers:
                        val = apply_modifier(val, mod)
                out.append(val)
        return "".join(out)


class TemplateSyntaxError(ValueError):
    """Raised when a pattern template has invalid DSL syntax."""


def parse_template(template: str) -> ParsedTemplate:
    """Parse a DSL pattern string into typed tokens."""
    if not template:
        raise TemplateSyntaxError("Template cannot be empty")

    tokens: list[TemplateToken] = []
    buf: list[str] = []
    i = 0
    n = len(template)

    while i < n:
        ch = template[i]
        if ch == "{":
            if i + 1 < n and template[i + 1] == "{":
                buf.append("{")
                i += 2
                continue
            if buf:
                tokens.append(LiteralToken("".join(buf)))
                buf.clear()
            end = template.find("}", i + 1)
            if end == -1:
                raise TemplateSyntaxError(f"Unclosed '{{' in template: {template!r}")
            expr = template[i + 1 : end]
            match = _SLOT_EXPR_RE.match(expr)
            if not match:
                raise TemplateSyntaxError(
                    f"Invalid slot expression '{{{expr}}}' in template: {template!r}"
                )
            mods_raw = match.group("mods") or ""
            mods = tuple(m for m in mods_raw.split("|") if m)
            for mod in mods:
                if mod not in VALID_MODIFIERS:
                    raise TemplateSyntaxError(
                        f"Unknown modifier '{mod}' in '{{{expr}}}' (template: {template!r})"
                    )
            tokens.append(
                SlotToken(
                    name=match.group("name"),
                    filter_name=match.group("filter"),
                    modifiers=mods,
                    optional=bool(match.group("opt")),
                    raw=template[i : end + 1],
                )
            )
            i = end + 1
        elif ch == "}":
            if i + 1 < n and template[i + 1] == "}":
                buf.append("}")
                i += 2
                continue
            raise TemplateSyntaxError(f"Unmatched '}}' in template: {template!r}")
        else:
            buf.append(ch)
            i += 1

    if buf:
        tokens.append(LiteralToken("".join(buf)))

    return ParsedTemplate(raw=template, tokens=tuple(tokens))


def validate_template(
    template: str,
    known_slots: set[str] | frozenset[str] | None = None,
) -> list[str]:
    """Validate template syntax and optionally check all referenced slot names."""
    errors: list[str] = []
    try:
        parsed = parse_template(template)
    except TemplateSyntaxError as exc:
        return [str(exc)]

    if not parsed.slots:
        errors.append("Template contains no dynamic slots (static literal only)")

    if known_slots is not None:
        for slot in parsed.slots:
            if slot.slot_key not in known_slots and slot.name not in known_slots:
                errors.append(f"Unknown slot reference: {slot.raw}")

    return errors
