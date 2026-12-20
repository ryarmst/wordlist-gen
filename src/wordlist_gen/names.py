"""App name expansion, domain object normalization, and discovered-path parsing."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from wordlist_gen.models import DiscoveredPath, WeightedValue
from wordlist_gen.text_utils import singularize_phrase, tokenize_identifier

GENERIC_APP_SUFFIXES: frozenset[str] = frozenset(
    {
        "app",
        "web",
        "portal",
        "site",
        "svc",
        "service",
        "services",
        "api",
        "ui",
        "frontend",
        "backend",
        "platform",
        "system",
        "sys",
        "prod",
        "production",
        "dev",
        "stg",
        "staging",
        "uat",
        "qa",
        "test",
        "corp",
        "inc",
        "llc",
        "ltd",
        "io",
        "com",
        "net",
        "org",
    }
)

NOISE_TOKENS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "of",
        "my",
        "our",
        "new",
        "www",
        "http",
        "https",
        "com",
        "net",
        "org",
        "io",
        "co",
        "inc",
        "llc",
        "ltd",
    }
)

COMPOUND_EXTENSIONS: tuple[str, ...] = (
    "tar.gz",
    "tar.bz2",
    "tar.xz",
    "tar.zst",
    "sql.gz",
    "sql.bz2",
    "sql.zip",
    "js.map",
    "css.map",
    "php.bak",
    "config.bak",
    "xml.bak",
    "json.bak",
)

HANDLER_PREFIX_NOISE: frozenset[str] = frozenset(
    {"ajax", "api", "rpc", "admin", "internal", "do", "handle", "proc", "mod", "fn", "func"}
)

KNOWN_ACTION_VERBS: frozenset[str] = frozenset(
    {
        "get",
        "set",
        "add",
        "new",
        "create",
        "insert",
        "make",
        "put",
        "post",
        "edit",
        "update",
        "save",
        "modify",
        "patch",
        "change",
        "delete",
        "del",
        "remove",
        "rm",
        "destroy",
        "purge",
        "drop",
        "list",
        "all",
        "find",
        "search",
        "query",
        "filter",
        "lookup",
        "fetch",
        "load",
        "read",
        "view",
        "show",
        "open",
        "display",
        "check",
        "verify",
        "validate",
        "export",
        "import",
        "download",
        "upload",
        "sync",
        "copy",
        "clone",
        "duplicate",
        "move",
        "rename",
        "archive",
        "restore",
        "approve",
        "reject",
        "cancel",
        "close",
        "reopen",
        "lock",
        "unlock",
        "enable",
        "disable",
        "activate",
        "deactivate",
        "reset",
        "revoke",
        "grant",
        "assign",
        "unassign",
        "send",
        "notify",
        "publish",
        "unpublish",
        "submit",
        "process",
        "run",
        "exec",
        "execute",
        "preview",
        "print",
        "render",
        "generate",
        "count",
        "stats",
        "summary",
        "detail",
        "details",
        "info",
        "manage",
        "bulk",
        "batch",
        "merge",
        "split",
    }
)

ACTION_QUERY_PARAMS: frozenset[str] = frozenset(
    {
        "function",
        "func",
        "fn",
        "action",
        "act",
        "op",
        "operation",
        "method",
        "cmd",
        "command",
        "task",
        "do",
        "handler",
        "endpoint",
        "call",
        "proc",
        "page",
        "module",
        "view",
        "file",
    }
)


COMMON_TLDS: frozenset[str] = frozenset(
    {
        "com",
        "net",
        "org",
        "io",
        "co",
        "gov",
        "edu",
        "app",
        "dev",
        "ai",
        "uk",
        "us",
        "ca",
        "de",
        "fr",
        "eu",
        "au",
        "jp",
        "nl",
        "ch",
        "se",
        "in",
        "info",
        "biz",
        "me",
        "tv",
        "cloud",
        "tech",
        "xyz",
        "online",
        "site",
        "store",
        "local",
        "internal",
        "corp",
        "lan",
        "intranet",
    }
)


def _record(
    weights: dict[str, tuple[float, dict[str, object]]],
    value: str,
    weight: float,
    meta: dict[str, object] | None = None,
) -> None:
    if not value:
        return
    prev = weights.get(value)
    if prev is None or weight > prev[0]:
        weights[value] = (weight, dict(meta) if meta else {})


def _parse_domain_host(raw: str) -> list[str] | None:
    """If raw looks like a domain/URL (e.g. 'app.acme.com' or 'https://acme.com/'), return lowercase host labels."""
    text = raw.strip()
    if not text or " " in text:
        return None
    if "://" in text:
        parsed = urlsplit(text)
        host = (parsed.hostname or "").strip(".").lower()
    else:
        # Strip path/port if user passed 'acme.com/login' or 'acme.com:8443'
        host = text.split("/", 1)[0].split(":", 1)[0].strip(".").lower()
    if "." not in host:
        return None
    labels = [p for p in host.split(".") if p]
    if len(labels) < 2:
        return None
    if not all(all(ch.isalnum() or ch == "-" for ch in lbl) for lbl in labels):
        return None
    if labels[-1] not in COMMON_TLDS and len(labels[-1]) != 2:
        return None
    return labels


def expand_app_names(
    raw_names: list[str],
    *,
    exact: bool = False,
    case_sensitive: bool = False,
    tier: str = "small",
) -> list[WeightedValue]:
    """Expand raw application names or domains into weighted slug variants.

    Domain inputs (e.g. 'app.acme.com' or 'acme.com') emit both real-world
    Fuzzuli/Nuclei backup forms (FQDN, RDN, underscored/dashed/compact host)
    and clean core tokens (SLD, subdomain), tagging TLD-bearing forms with
    meta={'is_domain_form': True} so non-path contexts can filter them cleanly.
    """
    weights: dict[str, tuple[float, dict[str, object]]] = {}

    for idx, raw in enumerate(raw_names):
        cleaned = raw.strip()
        if not cleaned:
            continue
        order_factor = max(0.82, 1.0 - idx * 0.03)

        if exact:
            _record(weights, cleaned, round(1.0 * order_factor, 4))
            continue

        domain_labels = _parse_domain_host(cleaned)
        if domain_labels is not None:
            fqdn = ".".join(domain_labels)
            non_www = domain_labels[1:] if (domain_labels[0] == "www" and len(domain_labels) >= 3) else domain_labels
            # Detect multi-part ccTLD like co.uk / com.au
            if len(non_www) >= 3 and len(non_www[-1]) == 2 and non_www[-2] in {"co", "com", "org", "net", "gov", "edu"}:
                tld_len = 2
            else:
                tld_len = 1
            rdn_labels = non_www[-(tld_len + 1) :] if len(non_www) > tld_len else non_www
            rdn = ".".join(rdn_labels)
            sld = rdn_labels[0]
            sub_labels = non_www[: -(tld_len + 1)]

            dom_meta = {"is_domain_form": True}
            # 1. Full FQDN & RDN (e.g. app.acme.com, acme.com) — #1 real-world archive convention
            _record(weights, fqdn, round(1.00 * order_factor, 4), dom_meta)
            if rdn != fqdn:
                _record(weights, rdn, round(0.96 * order_factor, 4), dom_meta)
            # 2. Core domain brand / SLD & subdomain (non-domain-form so usable in ALL contexts)
            _record(weights, sld, round(0.98 * order_factor, 4))
            for sub in sub_labels:
                if len(sub) >= 2 and sub not in NOISE_TOKENS:
                    _record(weights, sub, round(0.92 * order_factor, 4))
            # 3. Subdomain + SLD compound (e.g. app-acme, app_acme)
            if sub_labels:
                core_parts = [*sub_labels, sld]
                _record(weights, "-".join(core_parts), round(0.88 * order_factor, 4))
                _record(weights, "_".join(core_parts), round(0.84 * order_factor, 4))
                _record(weights, "".join(core_parts), round(0.82 * order_factor, 4))
            # 4. Fuzzuli-style dot-replaced & dot-stripped domain forms (acme_com, acme-com, acmecom)
            _record(weights, rdn.replace(".", "_"), round(0.90 * order_factor, 4), dom_meta)
            _record(weights, rdn.replace(".", "-"), round(0.88 * order_factor, 4), dom_meta)
            _record(weights, rdn.replace(".", ""), round(0.84 * order_factor, 4), dom_meta)
            if fqdn != rdn:
                _record(weights, fqdn.replace(".", "_"), round(0.86 * order_factor, 4), dom_meta)
                _record(weights, fqdn.replace(".", "-"), round(0.84 * order_factor, 4), dom_meta)
                if tier != "small":
                    _record(weights, fqdn.replace(".", ""), round(0.78 * order_factor, 4), dom_meta)
            # Also split hyphenated SLD (e.g. acme-corp.com -> acme, acmecorp)
            sld_tokens = tokenize_identifier(sld)
            if len(sld_tokens) >= 2:
                _record(weights, "".join(sld_tokens), round(0.86 * order_factor, 4))
                _record(weights, "_".join(sld_tokens), round(0.84 * order_factor, 4))
                for tok in sld_tokens:
                    if len(tok) >= 2 and tok not in NOISE_TOKENS and tok not in GENERIC_APP_SUFFIXES:
                        _record(weights, tok, round(0.82 * order_factor, 4))
            continue

        tokens = tokenize_identifier(cleaned)
        if not tokens:
            continue

        if len(tokens) == 1:
            tok = tokens[0]
            _record(weights, tok, round(1.00 * order_factor, 4))
            if case_sensitive or tier == "large":
                cap = tok.capitalize()
                if cap != tok:
                    _record(weights, cap, round(0.72 * order_factor, 4))
            continue

        # Multi-token app name
        kebab = "-".join(tokens)
        compact = "".join(tokens)
        snake = "_".join(tokens)
        _record(weights, kebab, round(1.00 * order_factor, 4))
        _record(weights, compact, round(0.90 * order_factor, 4))
        _record(weights, snake, round(0.88 * order_factor, 4))

        # Strip trailing generic app suffixes (e.g. "acme-billing-portal" -> "acme-billing")
        core_tokens = list(tokens)
        while len(core_tokens) > 1 and core_tokens[-1] in GENERIC_APP_SUFFIXES:
            core_tokens.pop()
            if len(core_tokens) == 1:
                _record(weights, core_tokens[0], round(0.88 * order_factor, 4))
            else:
                _record(weights, "-".join(core_tokens), round(0.86 * order_factor, 4))
                _record(weights, "".join(core_tokens), round(0.82 * order_factor, 4))
                _record(weights, "_".join(core_tokens), round(0.80 * order_factor, 4))

        # Individual informative tokens
        for pos, tok in enumerate(tokens):
            if len(tok) < 2:
                continue
            if tok in NOISE_TOKENS:
                continue
            if tok in GENERIC_APP_SUFFIXES:
                if tier != "small":
                    _record(weights, tok, round(0.50 * order_factor, 4))
                continue
            pos_boost = 0.86 if pos == 0 else 0.80
            _record(weights, tok, round(pos_boost * order_factor, 4))

        # Adjacent 2-token compounds
        for i in range(len(tokens) - 1):
            pair = tokens[i : i + 2]
            if pair == tokens:
                continue
            if any(t in NOISE_TOKENS for t in pair):
                continue
            _record(weights, "-".join(pair), round(0.82 * order_factor, 4))
            _record(weights, "".join(pair), round(0.78 * order_factor, 4))
            if tier != "small":
                _record(weights, "_".join(pair), round(0.75 * order_factor, 4))

        # First + last compound for 3+ token names (e.g. "acme-billing-portal" -> "acme-portal")
        if len(tokens) >= 3 and tier != "small":
            fl = [tokens[0], tokens[-1]]
            _record(weights, "-".join(fl), round(0.74 * order_factor, 4))
            _record(weights, "".join(fl), round(0.70 * order_factor, 4))

        # Acronym (e.g. "Acme Billing Portal" -> "abp")
        sig_tokens = [t for t in tokens if t not in NOISE_TOKENS]
        if 2 <= len(sig_tokens) <= 6:
            acronym = "".join(t[0] for t in sig_tokens)
            if len(acronym) >= 2:
                _record(weights, acronym, round(0.72 * order_factor, 4))

        # Case-sensitive variants for Java/IIS/AEM
        if case_sensitive or tier == "large":
            pascal = "".join(t.capitalize() for t in tokens)
            camel = tokens[0] + "".join(t.capitalize() for t in tokens[1:])
            _record(weights, pascal, round(0.72 * order_factor, 4))
            _record(weights, camel, round(0.66 * order_factor, 4))

    ordered = sorted(weights.items(), key=lambda kv: (-kv[1][0], kv[0]))
    return [WeightedValue(value=v, weight=wm[0], meta=wm[1]) for v, wm in ordered]


def expand_domain_objects(
    raw_objects: list[str],
    *,
    exact: bool = False,
    tier: str = "small",
) -> list[WeightedValue]:
    """Normalize domain objects/entities into canonical singular base forms.

    Templates apply casing and pluralization modifiers ({obj|snake}, {obj|pascal},
    {obj|plural|kebab}), so each canonical object phrase is stored cleanly once.
    """
    weights: dict[str, tuple[float, dict[str, object]]] = {}

    for idx, raw in enumerate(raw_objects):
        cleaned = raw.strip()
        if not cleaned:
            continue
        order_factor = max(0.84, 1.0 - idx * 0.03)

        if exact:
            _record(weights, cleaned, round(1.0 * order_factor, 4))
            continue

        # If a domain like acme.com was passed as an object fallback, strip TLD cleanly
        dom_labels = _parse_domain_host(cleaned)
        if dom_labels is not None:
            core = [lbl for lbl in dom_labels[:-1] if lbl != "www"]
            tokens = []
            for lbl in core:
                tokens.extend(tokenize_identifier(lbl))
        else:
            tokens = tokenize_identifier(cleaned)
        if not tokens:
            continue

        canonical = singularize_phrase("_".join(tokens))
        _record(weights, canonical, round(1.00 * order_factor, 4))

        if len(tokens) > 1:
            # Head noun (last token, e.g. "credit_card" -> "card", "work_order" -> "order")
            head = singularize_phrase(tokens[-1])
            if len(head) >= 3 and head not in NOISE_TOKENS:
                _record(weights, head, round(0.74 * order_factor, 4))
            # Leading modifier noun on medium/large
            if tier != "small":
                for tok in tokens[:-1]:
                    s_tok = singularize_phrase(tok)
                    if len(s_tok) >= 3 and s_tok not in NOISE_TOKENS:
                        _record(weights, s_tok, round(0.62 * order_factor, 4))

    ordered = sorted(weights.items(), key=lambda kv: (-kv[1][0], kv[0]))
    return [WeightedValue(value=v, weight=wm[0], meta=wm[1]) for v, wm in ordered]


def _split_filename(filename: str) -> tuple[str, str]:
    """Split filename into (stem, ext_without_dot), preserving compound extensions."""
    lower = filename.lower()
    for comp in COMPOUND_EXTENSIONS:
        suffix = f".{comp}"
        if lower.endswith(suffix) and len(filename) > len(suffix):
            return filename[: -len(suffix)], filename[-len(comp) :]
    if "." in filename and not filename.startswith("."):
        stem, ext = filename.rsplit(".", 1)
        if stem and ext and len(ext) <= 12:
            return stem, ext
    return filename, ""


def extract_verb_object(identifier: str) -> tuple[str | None, str | None]:
    """Detect a (verb, object) pair from a handler/function/file stem like 'get_apple' or 'deleteOrder'."""
    stem, _ = _split_filename(identifier.strip())
    tokens = tokenize_identifier(stem)
    if len(tokens) < 2:
        return None, None

    # Strip leading transport prefixes like 'ajax', 'api', 'rpc', 'admin'
    trimmed = list(tokens)
    while len(trimmed) > 2 and trimmed[0] in HANDLER_PREFIX_NOISE:
        trimmed.pop(0)

    if len(trimmed) < 2:
        return None, None

    # Leading verb: get_apple, delete_credit_card, exportInvoices
    if trimmed[0] in KNOWN_ACTION_VERBS:
        obj_tokens = [t for t in trimmed[1:] if t not in {"by", "id", "all", "one", "single"}]
        if obj_tokens:
            obj = singularize_phrase("_".join(obj_tokens))
            if len(obj) >= 2 and obj not in KNOWN_ACTION_VERBS:
                return trimmed[0], obj

    # Trailing verb: apple_delete, invoice_export, orderList
    if trimmed[-1] in KNOWN_ACTION_VERBS:
        obj_tokens = trimmed[:-1]
        if obj_tokens:
            obj = singularize_phrase("_".join(obj_tokens))
            if len(obj) >= 2 and obj not in KNOWN_ACTION_VERBS:
                return trimmed[-1], obj

    return None, None


def parse_discovered_paths(raw_entries: list[str]) -> list[DiscoveredPath]:
    """Parse URLs/paths into structured DiscoveredPath entries for mutation & verb/obj extraction."""
    results: list[DiscoveredPath] = []
    seen: set[tuple[str, str]] = set()

    for idx, raw in enumerate(raw_entries):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue

        order_weight = max(0.75, 1.0 - idx * 0.015)
        parsed = urlsplit(line)
        path_part = parsed.path.strip("/")

        # Check action-style query parameters (e.g. /api/?function=get_apple.php)
        extracted_from_query = False
        if parsed.query:
            qs = parse_qs(parsed.query, keep_blank_values=False)
            for param_key, vals in qs.items():
                if param_key.lower() in ACTION_QUERY_PARAMS:
                    for val in vals:
                        val_clean = val.strip().strip("/")
                        if not val_clean:
                            continue
                        q_stem, q_ext = _split_filename(val_clean)
                        q_verb, q_obj = extract_verb_object(q_stem)
                        key = ("__query__", val_clean)
                        if key not in seen:
                            seen.add(key)
                            extracted_from_query = True
                            results.append(
                                DiscoveredPath(
                                    raw=line,
                                    directory="",
                                    filename=val_clean,
                                    stem=q_stem,
                                    ext=q_ext,
                                    weight=round(order_weight, 4),
                                    extracted_verb=q_verb,
                                    extracted_obj=q_obj,
                                )
                            )

        if not path_part or (extracted_from_query and parsed.path.endswith("/")):
            continue

        if "/" in path_part:
            directory, filename = path_part.rsplit("/", 1)
        else:
            directory, filename = "", path_part

        if not filename:
            continue

        stem, ext = _split_filename(filename)
        verb, obj = extract_verb_object(stem)
        key = (directory, filename)
        if key not in seen:
            seen.add(key)
            results.append(
                DiscoveredPath(
                    raw=line,
                    directory=directory,
                    filename=filename,
                    stem=stem,
                    ext=ext,
                    weight=round(order_weight, 4),
                    extracted_verb=verb,
                    extracted_obj=obj,
                )
            )

    return results


def load_paths_from_file(path: Path) -> list[str]:
    """Read non-empty, non-comment lines from a discovered paths file."""
    lines: list[str] = []
    with path.open("r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                lines.append(stripped)
    return lines
