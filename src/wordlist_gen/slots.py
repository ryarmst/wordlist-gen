"""Dynamic slot resolvers (dates, copy/version counters) and ~/projects/wordlists bridge."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from wordlist_gen.models import TIER_ORDER, WeightedValue

DYNAMIC_SLOT_NAMES: frozenset[str] = frozenset(
    {
        "name",
        "obj",
        "dir_prefix",
        "dir",
        "filename",
        "stem",
        "orig_ext",
        "date",
        "date:year",
        "date:ym",
        "date:ymd",
        "date:short",
        "copy",
        "copy:short",
        "copy:num",
        "copy:win",
    }
)


def _subtract_months(ref: date, months: int) -> tuple[int, int]:
    total = ref.year * 12 + (ref.month - 1) - months
    return total // 12, (total % 12) + 1


def _add_unique(bucket: dict[str, float], value: str, weight: float) -> None:
    if not value:
        return
    prev = bucket.get(value)
    if prev is None or weight > prev:
        bucket[value] = round(weight, 4)


def resolve_date_slot(
    filter_name: str | None,
    *,
    tier: str = "small",
    reference_date: date | None = None,
    date_range: tuple[date, date] | None = None,
    recent_days: int | None = None,
) -> list[WeightedValue]:
    """Generate weighted date strings scaled cleanly to tier or explicit date range."""
    ref = reference_date or date.today()
    tier_idx = TIER_ORDER.get(tier, 0)
    bucket: dict[str, float] = {}

    if date_range is not None:
        start_d, end_d = date_range
        if start_d > end_d:
            start_d, end_d = end_d, start_d
        span_days = (end_d - start_d).days
        # Cap explicit daily expansion to 730 days to stay practical while keeping monthly/yearly
        step_days = 1 if span_days <= 180 or tier == "large" else 7
        seen_years: set[int] = set()
        seen_months: set[tuple[int, int]] = set()

        cur = end_d
        idx = 0
        while cur >= start_d:
            decay = max(0.35, 1.0 - (idx / max(1, (span_days // step_days) + 1)) * 0.55)
            seen_years.add(cur.year)
            seen_months.add((cur.year, cur.month))
            if filter_name in (None, "ymd"):
                _add_unique(bucket, cur.strftime("%Y%m%d"), 0.88 * decay)
                _add_unique(bucket, cur.strftime("%Y-%m-%d"), 0.86 * decay)
                if tier_idx >= 1:
                    _add_unique(bucket, cur.strftime("%Y_%m_%d"), 0.72 * decay)
                if tier_idx >= 2:
                    _add_unique(bucket, cur.strftime("%m%d%Y"), 0.58 * decay)
                    _add_unique(bucket, cur.strftime("%d%m%Y"), 0.55 * decay)
                    _add_unique(bucket, cur.strftime("%Y.%m.%d"), 0.52 * decay)
            if filter_name == "short":
                _add_unique(bucket, cur.strftime("%y%m%d"), 0.80 * decay)
                _add_unique(bucket, cur.strftime("%m%d"), 0.72 * decay)
            cur -= timedelta(days=step_days)
            idx += 1

        for y_idx, yr in enumerate(sorted(seen_years, reverse=True)):
            w = max(0.55, 1.0 - y_idx * 0.08)
            if filter_name in (None, "year"):
                _add_unique(bucket, f"{yr:04d}", w)
            if filter_name in ("year", "short"):
                _add_unique(bucket, f"{yr % 100:02d}", w * 0.78)

        for m_idx, (yr, mo) in enumerate(sorted(seen_months, reverse=True)):
            w = max(0.45, 0.94 - m_idx * 0.03)
            if filter_name in (None, "ym"):
                _add_unique(bucket, f"{yr:04d}{mo:02d}", w)
                _add_unique(bucket, f"{yr:04d}-{mo:02d}", w * 0.96)
                if tier_idx >= 1:
                    _add_unique(bucket, f"{yr:04d}_{mo:02d}", w * 0.84)
            if filter_name == "short":
                _add_unique(bucket, f"{yr % 100:02d}{mo:02d}", w * 0.82)
    else:
        # Tier-scaled smart date generation
        year_count = {0: 2, 1: 4, 2: 7}[tier_idx]
        month_count = {0: 3, 1: 12, 2: 24}[tier_idx]
        day_count = recent_days if recent_days is not None else {0: 4, 1: 14, 2: 45}[tier_idx]

        # Years
        if filter_name in (None, "year", "short"):
            for i in range(year_count):
                yr = ref.year - i
                w = max(0.50, 1.0 - i * 0.10)
                if filter_name in (None, "year"):
                    _add_unique(bucket, f"{yr:04d}", w)
                if filter_name in ("short", "year") and (i < 3 or tier_idx >= 1):
                    _add_unique(bucket, f"{yr % 100:02d}", w * 0.74)

        # Year-Months
        if filter_name in (None, "ym", "short"):
            for i in range(month_count):
                yr, mo = _subtract_months(ref, i)
                w = max(0.42, 0.92 - i * 0.04)
                if filter_name in (None, "ym"):
                    _add_unique(bucket, f"{yr:04d}{mo:02d}", w)
                    _add_unique(bucket, f"{yr:04d}-{mo:02d}", w * 0.96)
                    if tier_idx >= 1:
                        _add_unique(bucket, f"{yr:04d}_{mo:02d}", w * 0.84)
                if filter_name == "short":
                    _add_unique(bucket, f"{yr % 100:02d}{mo:02d}", w * 0.82)

        # Full YMD dates (recent days + recent month-starts / quarter-ends)
        if filter_name in (None, "ymd", "short"):
            for i in range(day_count):
                d = ref - timedelta(days=i)
                w = max(0.38, 0.86 - i * (0.35 / max(1, day_count)))
                if filter_name in (None, "ymd"):
                    _add_unique(bucket, d.strftime("%Y%m%d"), w)
                    _add_unique(bucket, d.strftime("%Y-%m-%d"), w * 0.97)
                    if tier_idx >= 1:
                        _add_unique(bucket, d.strftime("%Y_%m_%d"), w * 0.82)
                    if tier_idx >= 2:
                        _add_unique(bucket, d.strftime("%m%d%Y"), w * 0.65)
                        _add_unique(bucket, d.strftime("%d%m%Y"), w * 0.62)
                if filter_name == "short":
                    _add_unique(bucket, d.strftime("%y%m%d"), w * 0.84)
                    _add_unique(bucket, d.strftime("%m%d"), w * 0.72)

            # First-of-month & quarter snapshots (very common cron backup timestamps)
            if filter_name in (None, "ymd") and tier_idx >= 1:
                for m_back in range(min(month_count, 12)):
                    yr, mo = _subtract_months(ref, m_back)
                    first_d = date(yr, mo, 1)
                    w = max(0.45, 0.84 - m_back * 0.03)
                    _add_unique(bucket, first_d.strftime("%Y%m%d"), w)
                    _add_unique(bucket, first_d.strftime("%Y-%m-%d"), w * 0.96)

    ordered = sorted(bucket.items(), key=lambda kv: (-kv[1], kv[0]))
    return [WeightedValue(value=v, weight=w) for v, w in ordered]


def resolve_copy_slot(
    filter_name: str | None,
    *,
    tier: str = "small",
) -> list[WeightedValue]:
    """Generate weighted copy/version indicators scaled to tier."""
    tier_idx = TIER_ORDER.get(tier, 0)
    bucket: dict[str, float] = {}

    if filter_name in (None, "short"):
        small_items = [
            ("1", 0.96),
            ("2", 0.92),
            ("old", 0.95),
            ("bak", 0.93),
            ("orig", 0.88),
            ("copy", 0.86),
            ("v1", 0.85),
            ("v2", 0.84),
            ("new", 0.82),
        ]
        for val, w in small_items:
            _add_unique(bucket, val, w)

        if tier_idx >= 1:
            med_items = [
                ("0", 0.74),
                ("3", 0.76),
                ("4", 0.68),
                ("5", 0.64),
                ("01", 0.75),
                ("02", 0.72),
                ("v3", 0.72),
                ("backup", 0.80),
                ("tmp", 0.76),
                ("temp", 0.72),
                ("test", 0.74),
                ("dev", 0.74),
                ("final", 0.72),
                ("prev", 0.68),
                ("save", 0.66),
                ("dist", 0.68),
                ("sample", 0.66),
            ]
            for val, w in med_items:
                _add_unique(bucket, val, w)

        if tier_idx >= 2:
            for n in range(6, 16):
                _add_unique(bucket, str(n), max(0.38, 0.60 - (n - 6) * 0.02))
            for n in range(3, 13):
                _add_unique(bucket, f"{n:02d}", max(0.40, 0.62 - (n - 3) * 0.02))
            for lbl, w in [
                ("v1.0", 0.60),
                ("v2.0", 0.58),
                ("v3.0", 0.54),
                ("rev1", 0.54),
                ("rev2", 0.50),
                ("a", 0.52),
                ("b", 0.50),
                ("c", 0.46),
                ("archive", 0.62),
                ("legacy", 0.60),
            ]:
                _add_unique(bucket, lbl, w)

    elif filter_name == "num":
        max_n = {0: 3, 1: 6, 2: 15}[tier_idx]
        for n in range(1, max_n + 1):
            _add_unique(bucket, str(n), max(0.40, 0.98 - (n - 1) * 0.05))
        if tier_idx >= 1:
            _add_unique(bucket, "0", 0.74)
            for n in range(1, min(max_n, 10) + 1):
                _add_unique(bucket, f"{n:02d}", max(0.42, 0.76 - (n - 1) * 0.04))

    elif filter_name == "win":
        win_small = [
            (" - Copy", 0.95),
            (" (1)", 0.90),
            (" (2)", 0.85),
            ("_copy", 0.82),
        ]
        for val, w in win_small:
            _add_unique(bucket, val, w)
        if tier_idx >= 1:
            for n in range(2, 5):
                _add_unique(bucket, f" - Copy ({n})", max(0.55, 0.80 - (n - 2) * 0.08))
                _add_unique(bucket, f" ({n + 1})", max(0.55, 0.76 - (n - 2) * 0.08))

    ordered = sorted(bucket.items(), key=lambda kv: (-kv[1], kv[0]))
    return [WeightedValue(value=v, weight=w) for v, w in ordered]


def load_wordlists_bridge(wordlists_root: Path) -> list[dict[str, object]]:
    """Extract reusable tech extensions & AEM selectors from ~/projects/wordlists."""
    extracted: list[dict[str, object]] = []
    if not wordlists_root.exists():
        return extracted

    tech_ext_files: list[tuple[str, str, str]] = [
        ("discovery/tech/extensions/php.txt", "tech_ext", "php"),
        ("discovery/tech/extensions/aspx.txt", "tech_ext", "iis-asp"),
        ("discovery/tech/extensions/coldfusion.txt", "tech_ext", "coldfusion"),
        ("discovery/tech/extensions/windows.txt", "tech_ext", "windows"),
    ]

    for rel_path, slot_name, tech_slug in tech_ext_files:
        fpath = wordlists_root / rel_path
        if not fpath.is_file():
            continue
        lines = [
            ln.strip()
            for ln in fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        for idx, entry in enumerate(lines):
            clean = entry.lstrip(".")
            if not clean or "/" in clean or "~" in clean:
                continue
            # Keep single-dot or simple extensions cleanly ranked by position
            if clean.count(".") > 1:
                continue
            weight = round(max(0.40, 0.72 - idx * 0.015), 3)
            min_tier = "medium" if idx < 10 else "large"
            extracted.append(
                {
                    "slot_name": slot_name,
                    "value": clean,
                    "weight": weight,
                    "min_tier": min_tier,
                    "tech_slug": tech_slug,
                }
            )

    aem_sel_path = wordlists_root / "discovery/tech/selectors/aem.txt"
    if aem_sel_path.is_file():
        lines = [
            ln.strip()
            for ln in aem_sel_path.read_text(encoding="utf-8", errors="ignore").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        for idx, entry in enumerate(lines):
            clean = entry.lstrip(".")
            if not clean:
                continue
            weight = round(max(0.45, 0.90 - idx * 0.018), 3)
            min_tier = "small" if idx < 8 else ("medium" if idx < 22 else "large")
            extracted.append(
                {
                    "slot_name": "aem_selector",
                    "value": clean,
                    "weight": weight,
                    "min_tier": min_tier,
                    "tech_slug": "aem",
                }
            )

    return extracted
