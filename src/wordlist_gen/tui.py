"""Interactive curses TUI for wordlist-gen (Workbench, Pattern DB Explorer, Inspector)."""

from __future__ import annotations

import curses
from dataclasses import dataclass, field
from pathlib import Path

from wordlist_gen.db import (
    PatternDB,
    get_default_wordlists_root,
    get_project_root,
)
from wordlist_gen.dsl import validate_template
from wordlist_gen.engine import GenerationResult, generate_wordlist
from wordlist_gen.export import (
    build_cli_command,
    build_ffuf_command,
    export_result,
    parse_date_range,
)
from wordlist_gen.models import (
    DEFAULT_LIMITS,
    STYLE_MODES,
    TIERS,
    VALID_CONTEXTS,
    VALID_STYLES,
    GenerationRequest,
    PatternRecord,
    Technology,
)
from wordlist_gen.names import load_paths_from_file


def _split_csv(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


@dataclass
class WorkbenchState:
    """Pure-Python state model backing the TUI so logic is cleanly unit-testable."""

    names: list[str] = field(default_factory=list)
    objects: list[str] = field(default_factory=list)
    mutate_input: str = ""
    extract_objects: bool = True
    techs: list[str] = field(default_factory=list)
    contexts: list[str] = field(default_factory=lambda: ["path"])
    categories: list[str] = field(default_factory=list)
    quick_mode: bool = False
    style: str = "auto"
    tier: str = "small"
    limit: int | None = None
    date_range_str: str = ""
    exact_names: bool = False
    exclude_path: str = ""
    with_leading_slash: bool = False
    show_scores: bool = True
    preview_offset: int = 0
    status_msg: str = "Ready. Press [n] App/Domain, [p] Quick-Hit Preset, [o] Objects, [t] Techs, [e] Export."

    # Pattern DB tab state
    pat_search: str = ""
    pat_context_filter: str = "all"
    pat_tech_filter: str = "all"
    pat_tag_filter: str = "all"
    pat_enabled_only: bool = False
    pat_cursor: int = 0
    pat_scroll: int = 0

    def to_request(self) -> tuple[GenerationRequest, str | None]:
        mutate_paths: list[str] = []
        mutate_file: str | None = None
        if self.mutate_input.strip():
            maybe = Path(self.mutate_input.strip()).expanduser()
            if maybe.is_file():
                mutate_paths = load_paths_from_file(maybe)
                mutate_file = str(maybe)
            else:
                mutate_paths = _split_csv(self.mutate_input)

        date_range = None
        if self.date_range_str.strip():
            try:
                date_range = parse_date_range(self.date_range_str)
            except ValueError:
                date_range = None

        exclude_files: list[Path] = []
        if self.exclude_path.strip():
            ep = Path(self.exclude_path.strip()).expanduser()
            if ep.is_file():
                exclude_files.append(ep)

        eff_limit = self.limit
        if eff_limit is None and self.quick_mode:
            eff_limit = 100

        req = GenerationRequest(
            names=list(self.names),
            objects=list(self.objects),
            mutate_paths=mutate_paths,
            extract_objects=self.extract_objects,
            techs=list(self.techs),
            contexts=list(self.contexts) or ["path"],
            categories=list(self.categories),
            tags=["quick"] if self.quick_mode else [],
            style=self.style,
            tier="small" if self.quick_mode else self.tier,
            limit=eff_limit,
            date_range=date_range,
            exact_names=self.exact_names,
            exclude_files=exclude_files,
            with_leading_slash=self.with_leading_slash,
        )
        return req, mutate_file

    def generate(self, db: PatternDB) -> GenerationResult:
        req, _ = self.to_request()
        return generate_wordlist(db, req)

    def default_export_path(self, fmt: str = "txt") -> Path:
        base = (
            self.names[0]
            if self.names
            else (self.objects[0] if self.objects else "target")
        )
        slug = (
            "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in base.lower()).strip("-")
            or "target"
        )
        ctx_part = "-".join(self.contexts) if self.contexts else "path"
        ext = "jsonl" if fmt == "jsonl" else "txt"
        return get_project_root() / "rendered" / f"{slug}-{ctx_part}-{self.tier}.{ext}"

    def cycle_tier(self) -> None:
        idx = TIERS.index(self.tier) if self.tier in TIERS else 0
        self.tier = TIERS[(idx + 1) % len(TIERS)]
        self.preview_offset = 0

    def cycle_style(self) -> None:
        idx = STYLE_MODES.index(self.style) if self.style in STYLE_MODES else 0
        self.style = STYLE_MODES[(idx + 1) % len(STYLE_MODES)]
        self.preview_offset = 0

    def toggle_tech(self, slug: str) -> None:
        if slug in self.techs:
            self.techs.remove(slug)
        else:
            self.techs.append(slug)
        self.preview_offset = 0

    def toggle_context(self, ctx: str) -> None:
        if ctx in self.contexts:
            if len(self.contexts) > 1:
                self.contexts.remove(ctx)
        else:
            self.contexts.append(ctx)
        self.preview_offset = 0

    def filtered_patterns(self, db: PatternDB) -> list[PatternRecord]:
        contexts = None if self.pat_context_filter == "all" else [self.pat_context_filter]
        techs = None if self.pat_tech_filter == "all" else {self.pat_tech_filter}
        tags = None if self.pat_tag_filter == "all" else [self.pat_tag_filter]
        return db.list_patterns(
            contexts=contexts,
            techs=techs,
            tags=tags,
            enabled_only=self.pat_enabled_only,
            search=self.pat_search or None,
        )


# ---------------------------------------------------------------------------
# Safe curses drawing primitives
# ---------------------------------------------------------------------------
def _safe_addnstr(
    win: curses.window, y: int, x: int, text: str, max_w: int, attr: int = 0
) -> None:
    h, w = win.getmaxyx()
    if y < 0 or y >= h or x < 0 or x >= w or max_w <= 0:
        return
    avail = min(max_w, w - x)
    if y == h - 1 and x + avail >= w:
        avail = max(0, w - x - 1)
    if avail <= 0:
        return
    clipped = text[:avail]
    try:
        win.addnstr(y, x, clipped, avail, attr)
    except curses.error:
        pass


def _draw_box(win: curses.window, y: int, x: int, h: int, w: int, title: str = "", attr: int = 0) -> None:
    max_h, max_w = win.getmaxyx()
    if h < 3 or w < 4 or y + h > max_h or x + w > max_w:
        return
    horiz = "-" * (w - 2)
    _safe_addnstr(win, y, x, "+" + horiz + "+", w, attr)
    for row in range(y + 1, y + h - 1):
        _safe_addnstr(win, row, x, "|", 1, attr)
        _safe_addnstr(win, row, x + w - 1, "|", 1, attr)
    _safe_addnstr(win, y + h - 1, x, "+" + horiz + "+", w, attr)
    if title:
        label = f" {title} "
        _safe_addnstr(win, y, x + 2, label, w - 4, attr | curses.A_BOLD)


def _init_colors() -> dict[str, int]:
    palette = {
        "header": curses.A_REVERSE | curses.A_BOLD,
        "tab_active": curses.A_REVERSE | curses.A_BOLD,
        "tab_idle": curses.A_DIM,
        "selected": curses.A_REVERSE,
        "accent": curses.A_BOLD,
        "muted": curses.A_DIM,
        "ok": curses.A_BOLD,
        "warn": curses.A_BOLD,
        "border": curses.A_NORMAL,
    }
    if curses.has_colors():
        curses.start_color()
        try:
            curses.use_default_colors()
            bg = -1
        except curses.error:
            bg = curses.COLOR_BLACK
        curses.init_pair(1, curses.COLOR_BLACK, curses.COLOR_CYAN)
        curses.init_pair(2, curses.COLOR_CYAN, bg)
        curses.init_pair(3, curses.COLOR_GREEN, bg)
        curses.init_pair(4, curses.COLOR_YELLOW, bg)
        curses.init_pair(5, curses.COLOR_RED, bg)
        curses.init_pair(6, curses.COLOR_WHITE, curses.COLOR_BLUE)
        curses.init_pair(7, curses.COLOR_MAGENTA, bg)

        palette["header"] = curses.color_pair(6) | curses.A_BOLD
        palette["tab_active"] = curses.color_pair(1) | curses.A_BOLD
        palette["tab_idle"] = curses.color_pair(6)
        palette["selected"] = curses.color_pair(1)
        palette["accent"] = curses.color_pair(2) | curses.A_BOLD
        palette["ok"] = curses.color_pair(3) | curses.A_BOLD
        palette["warn"] = curses.color_pair(4) | curses.A_BOLD
        palette["err"] = curses.color_pair(5) | curses.A_BOLD
        palette["tag"] = curses.color_pair(7)
    else:
        palette["err"] = curses.A_BOLD
        palette["tag"] = curses.A_NORMAL
    return palette


class WordlistGenTUI:
    """Interactive multi-tab curses application."""

    WORKBENCH_FIELDS: list[tuple[str, str, str]] = [
        ("names", "n", "App / Domain"),
        ("objects", "o", "Domain Objects"),
        ("preset", "p", "Pattern Preset"),
        ("mutate", "m", "Mutate Paths"),
        ("contexts", "c", "Contexts"),
        ("techs", "t", "Tech Stack"),
        ("tier", "r", "Tier"),
        ("style", "s", "Naming Style"),
        ("limit", "l", "Word Limit"),
        ("date_range", "d", "Date Range"),
        ("exclude", "x", "Static Exclude"),
        ("categories", "a", "Categories"),
        ("extract", "f", "Extract Objs"),
        ("exact", "k", "Exact Names"),
    ]

    def __init__(self, stdscr: curses.window, db: PatternDB, initial: WorkbenchState | None = None) -> None:
        self.stdscr = stdscr
        self.db = db
        self.state = initial or WorkbenchState()
        self.palette = _init_colors()
        self.active_tab = 0  # 0=Workbench, 1=Pattern DB, 2=Inspector
        self.wb_cursor = 0
        self._cached_result: GenerationResult | None = None
        self._dirty = True
        self._technologies: list[Technology] = self.db.list_technologies()
        self._patterns_cache: list[PatternRecord] = []
        self._patterns_dirty = True

    def _invalidate(self) -> None:
        self._dirty = True

    def _invalidate_patterns(self) -> None:
        self._patterns_dirty = True
        self._dirty = True

    def _get_result(self) -> GenerationResult:
        if self._dirty or self._cached_result is None:
            self._cached_result = self.state.generate(self.db)
            self._dirty = False
        return self._cached_result

    def _get_patterns(self) -> list[PatternRecord]:
        if self._patterns_dirty:
            self._patterns_cache = self.state.filtered_patterns(self.db)
            self._patterns_dirty = False
            if self.state.pat_cursor >= len(self._patterns_cache):
                self.state.pat_cursor = max(0, len(self._patterns_cache) - 1)
        return self._patterns_cache

    # ------------------------------------------------------------------
    # Modal dialogs
    # ------------------------------------------------------------------
    def _prompt_text(self, title: str, initial: str = "", hint: str = "") -> str | None:
        h, w = self.stdscr.getmaxyx()
        box_w = min(w - 4, 78)
        box_h = 7 if hint else 6
        by = max(1, (h - box_h) // 2)
        bx = max(2, (w - box_w) // 2)

        buf = list(initial)
        cursor = len(buf)
        try:
            curses.curs_set(1)
        except curses.error:
            pass

        try:
            while True:
                # Clear modal area
                for r in range(by, by + box_h):
                    _safe_addnstr(self.stdscr, r, bx, " " * box_w, box_w, curses.A_NORMAL)
                _draw_box(self.stdscr, by, bx, box_h, box_w, title, self.palette["accent"])
                if hint:
                    _safe_addnstr(self.stdscr, by + 1, bx + 2, hint, box_w - 4, self.palette["muted"])
                input_y = by + (3 if hint else 2)
                inner_w = box_w - 4
                text = "".join(buf)
                # Scroll input window horizontally if longer than modal width
                start = max(0, cursor - inner_w + 2)
                visible = text[start : start + inner_w]
                _safe_addnstr(self.stdscr, input_y, bx + 2, " " * inner_w, inner_w, curses.A_REVERSE)
                _safe_addnstr(self.stdscr, input_y, bx + 2, visible, inner_w, curses.A_REVERSE)
                _safe_addnstr(
                    self.stdscr,
                    by + box_h - 2,
                    bx + 2,
                    "[Enter] Save   [Esc] Cancel   [Ctrl+U] Clear",
                    box_w - 4,
                    self.palette["muted"],
                )
                try:
                    self.stdscr.move(input_y, bx + 2 + min(inner_w - 1, cursor - start))
                except curses.error:
                    pass
                self.stdscr.refresh()

                ch = self.stdscr.getch()
                if ch in (27,):  # Esc
                    return None
                if ch in (10, 13, curses.KEY_ENTER):
                    return "".join(buf).strip()
                if ch in (curses.KEY_BACKSPACE, 127, 8):
                    if cursor > 0:
                        buf.pop(cursor - 1)
                        cursor -= 1
                elif ch == curses.KEY_DC:
                    if cursor < len(buf):
                        buf.pop(cursor)
                elif ch == curses.KEY_LEFT:
                    cursor = max(0, cursor - 1)
                elif ch == curses.KEY_RIGHT:
                    cursor = min(len(buf), cursor + 1)
                elif ch in (curses.KEY_HOME, 1):
                    cursor = 0
                elif ch in (curses.KEY_END, 5):
                    cursor = len(buf)
                elif ch == 21:  # Ctrl+U
                    buf.clear()
                    cursor = 0
                elif 32 <= ch <= 126:
                    buf.insert(cursor, chr(ch))
                    cursor += 1
        finally:
            try:
                curses.curs_set(0)
            except curses.error:
                pass

    def _show_message_modal(self, title: str, lines: list[str]) -> None:
        h, w = self.stdscr.getmaxyx()
        box_w = min(w - 4, max(54, max((len(ln) for ln in lines), default=40) + 6))
        box_h = min(h - 4, len(lines) + 5)
        by = max(1, (h - box_h) // 2)
        bx = max(2, (w - box_w) // 2)
        scroll = 0
        body_h = max(1, box_h - 4)

        while True:
            for r in range(by, by + box_h):
                _safe_addnstr(self.stdscr, r, bx, " " * box_w, box_w, curses.A_NORMAL)
            _draw_box(self.stdscr, by, bx, box_h, box_w, title, self.palette["accent"])
            for idx in range(body_h):
                li = scroll + idx
                if li < len(lines):
                    _safe_addnstr(self.stdscr, by + 1 + idx, bx + 2, lines[li], box_w - 4)
            _safe_addnstr(
                self.stdscr,
                by + box_h - 2,
                bx + 2,
                "[↑/↓] Scroll   [Enter/Esc/q] Close",
                box_w - 4,
                self.palette["muted"],
            )
            self.stdscr.refresh()
            ch = self.stdscr.getch()
            if ch in (27, 10, 13, ord("q"), ord(" ")):
                return
            if ch in (curses.KEY_DOWN, ord("j")):
                if scroll + body_h < len(lines):
                    scroll += 1
            elif ch in (curses.KEY_UP, ord("k")):
                scroll = max(0, scroll - 1)

    def _modal_select_contexts(self) -> None:
        h, w = self.stdscr.getmaxyx()
        box_w = min(w - 4, 58)
        box_h = min(h - 4, len(VALID_CONTEXTS) + 6)
        by = max(1, (h - box_h) // 2)
        bx = max(2, (w - box_w) // 2)
        cursor = 0
        descs = {
            "path": "App backups, archives, DB dumps, configs, clones, mutations",
            "function": "Object+verb RPC/action/script names (get_apple.php)",
            "api": "REST/RPC/AJAX routes (api/v1/apples/export)",
            "param": "Object-scoped query/JSON params (apple_id, appleId)",
            "subdomain": "App + env/role subdomains & vhosts (acme-staging)",
            "auth": "App service accounts & usernames (acme_admin, svc_acme)",
        }

        while True:
            for r in range(by, by + box_h):
                _safe_addnstr(self.stdscr, r, bx, " " * box_w, box_w)
            _draw_box(self.stdscr, by, bx, box_h, box_w, "Select Contexts", self.palette["accent"])
            for idx, ctx in enumerate(VALID_CONTEXTS):
                mark = "[x]" if ctx in self.state.contexts else "[ ]"
                line = f"{mark} {ctx:<10s} {descs.get(ctx, '')}"
                attr = self.palette["selected"] if idx == cursor else curses.A_NORMAL
                _safe_addnstr(self.stdscr, by + 2 + idx, bx + 2, line, box_w - 4, attr)
            _safe_addnstr(
                self.stdscr,
                by + box_h - 2,
                bx + 2,
                "[Space] Toggle   [Enter/Esc] Done",
                box_w - 4,
                self.palette["muted"],
            )
            self.stdscr.refresh()
            ch = self.stdscr.getch()
            if ch in (27, 10, 13, ord("q")):
                self._invalidate()
                return
            if ch in (curses.KEY_UP, ord("k")):
                cursor = (cursor - 1) % len(VALID_CONTEXTS)
            elif ch in (curses.KEY_DOWN, ord("j")):
                cursor = (cursor + 1) % len(VALID_CONTEXTS)
            elif ch == ord(" "):
                self.state.toggle_context(VALID_CONTEXTS[cursor])

    def _modal_select_techs(self) -> None:
        techs = [t for t in self._technologies if t.slug != "universal"]
        h, w = self.stdscr.getmaxyx()
        box_w = min(w - 4, 76)
        box_h = min(h - 4, len(techs) + 7)
        by = max(1, (h - box_h) // 2)
        bx = max(2, (w - box_w) // 2)
        list_h = max(3, box_h - 5)
        cursor = 0
        scroll = 0

        while True:
            direct, implied, _, case_sens, pref_styles = self.db.resolve_technologies(self.state.techs)
            for r in range(by, by + box_h):
                _safe_addnstr(self.stdscr, r, bx, " " * box_w, box_w)
            _draw_box(
                self.stdscr,
                by,
                bx,
                box_h,
                box_w,
                "Select Technologies ([x]=Direct, [+]=Implied)",
                self.palette["accent"],
            )
            summary = (
                f"Active: {', '.join(sorted(direct)) or 'universal only'}"
                + (f"  | Implied: {', '.join(sorted(implied))}" if implied else "")
            )
            _safe_addnstr(self.stdscr, by + 1, bx + 2, summary, box_w - 4, self.palette["ok"])

            if cursor < scroll:
                scroll = cursor
            elif cursor >= scroll + list_h:
                scroll = cursor - list_h + 1

            for row_i in range(list_h):
                idx = scroll + row_i
                if idx >= len(techs):
                    break
                tech = techs[idx]
                if tech.slug in direct:
                    mark = "[x]"
                elif tech.slug in implied:
                    mark = "[+]"
                else:
                    mark = "[ ]"
                imp_txt = f" (->{','.join(tech.implies)})" if tech.implies else ""
                line = f"{mark} {tech.slug:<12s} [{tech.category:<10s}] {tech.description}{imp_txt}"
                attr = self.palette["selected"] if idx == cursor else (
                    self.palette["ok"] if tech.slug in implied else curses.A_NORMAL
                )
                _safe_addnstr(self.stdscr, by + 2 + row_i, bx + 2, line, box_w - 4, attr)

            _safe_addnstr(
                self.stdscr,
                by + box_h - 2,
                bx + 2,
                "[Space] Toggle   [C] Clear all   [Enter/Esc] Done",
                box_w - 4,
                self.palette["muted"],
            )
            self.stdscr.refresh()

            ch = self.stdscr.getch()
            if ch in (27, 10, 13, ord("q")):
                self._invalidate()
                return
            if ch in (curses.KEY_UP, ord("k")):
                cursor = (cursor - 1) % len(techs)
            elif ch in (curses.KEY_DOWN, ord("j")):
                cursor = (cursor + 1) % len(techs)
            elif ch == ord(" "):
                self.state.toggle_tech(techs[cursor].slug)
            elif ch in (ord("C"), ord("c")):
                self.state.techs.clear()
                self.state.preview_offset = 0

    def _modal_select_exclude(self) -> None:
        wl_root = get_default_wordlists_root()
        options: list[tuple[str, str]] = [("None (no static exclusion)", "")]
        for tier_name in ("small", "medium", "large"):
            p = wl_root / f"discovery/paths/{tier_name}.txt"
            if p.is_file():
                options.append((f"~/projects/wordlists paths/{tier_name}.txt", str(p)))
        options.append(("Custom file path...", "__custom__"))

        h, w = self.stdscr.getmaxyx()
        box_w = min(w - 4, 64)
        box_h = len(options) + 5
        by = max(1, (h - box_h) // 2)
        bx = max(2, (w - box_w) // 2)
        cursor = 0

        while True:
            for r in range(by, by + box_h):
                _safe_addnstr(self.stdscr, r, bx, " " * box_w, box_w)
            _draw_box(self.stdscr, by, bx, box_h, box_w, "Exclude Static Wordlist", self.palette["accent"])
            for idx, (label, val) in enumerate(options):
                cur_mark = "*" if val == self.state.exclude_path else " "
                attr = self.palette["selected"] if idx == cursor else curses.A_NORMAL
                _safe_addnstr(self.stdscr, by + 2 + idx, bx + 2, f"{cur_mark} {label}", box_w - 4, attr)
            _safe_addnstr(
                self.stdscr,
                by + box_h - 2,
                bx + 2,
                "[Enter] Select   [Esc] Cancel",
                box_w - 4,
                self.palette["muted"],
            )
            self.stdscr.refresh()
            ch = self.stdscr.getch()
            if ch in (27, ord("q")):
                return
            if ch in (curses.KEY_UP, ord("k")):
                cursor = (cursor - 1) % len(options)
            elif ch in (curses.KEY_DOWN, ord("j")):
                cursor = (cursor + 1) % len(options)
            elif ch in (10, 13):
                _, val = options[cursor]
                if val == "__custom__":
                    entered = self._prompt_text(
                        "Custom Exclude File Path",
                        self.state.exclude_path,
                        "Path to static wordlist to subtract from output",
                    )
                    if entered is not None:
                        self.state.exclude_path = entered
                        self._invalidate()
                else:
                    self.state.exclude_path = val
                    self._invalidate()
                return

    def _modal_export(self) -> None:
        res = self._get_result()
        if not res.candidates:
            self.state.status_msg = "Nothing to export — add app names, domain objects, or paths first."
            return

        fmt_raw = self._prompt_text(
            "Export Format",
            "txt",
            "Enter 'txt' (ffuf/Burp ready) or 'jsonl' (provenance for wordlist-eval/feedback)",
        )
        if fmt_raw is None:
            return
        fmt = "jsonl" if fmt_raw.lower().strip() == "jsonl" else "txt"
        default_p = str(self.state.default_export_path(fmt))
        out_raw = self._prompt_text("Export Destination Path", default_p, "Parent directories are created automatically")
        if not out_raw:
            return
        out_path = Path(out_raw).expanduser()
        count = export_result(res, out_path, fmt=fmt, db=self.db)
        req, mutate_file = self.state.to_request()
        ffuf_cmd = build_ffuf_command(req, output_path=str(out_path), mutate_file=mutate_file)
        cli_cmd = build_cli_command(req, output_path=str(out_path), fmt=fmt, mutate_file=mutate_file)
        self.state.status_msg = f"Exported {count} words -> {out_path}"
        self._show_message_modal(
            "Export Complete",
            [
                f"Wrote {count} entries ({fmt}) to:",
                f"  {out_path}",
                "",
                "Reproducible CLI command:",
                f"  {cli_cmd}",
                "",
                "ffuf command:",
                f"  {ffuf_cmd}",
            ],
        )

    def _modal_show_commands(self) -> None:
        req, mutate_file = self.state.to_request()
        cli_cmd = build_cli_command(req, mutate_file=mutate_file)
        ffuf_cmd = build_ffuf_command(req, mutate_file=mutate_file)
        self._show_message_modal(
            "Equivalent CLI & ffuf Commands",
            [
                "CLI (stdout):",
                f"  {cli_cmd}",
                "",
                "Pipe directly into ffuf:",
                f"  {ffuf_cmd}",
            ],
        )

    def _modal_add_pattern(self) -> None:
        pid = self._prompt_text("New Pattern ID", "custom.", "Stable unique ID, e.g. custom.php_export_handler")
        if not pid:
            return
        ctx = self._prompt_text("Context", "path", f"One of: {', '.join(VALID_CONTEXTS)}")
        if not ctx or ctx not in VALID_CONTEXTS:
            self.state.status_msg = f"Invalid context: {ctx!r}"
            return
        template = self._prompt_text(
            "Pattern Template",
            "{name}.{bak_ext}" if ctx == "path" else "{verb|snake}_{obj|snake}",
            "Slots: {name}, {obj}, {verb}, {sep:file}, {date:ymd}, {copy}, {bak_ext}, {tech_ext}...",
        )
        if not template:
            return
        errs = validate_template(template, self.db.list_known_slots())
        if errs:
            self._show_message_modal("Template Validation Errors", errs)
            return
        category = self._prompt_text("Category", "custom", "e.g. backup, archive, rpc, config, custom") or "custom"
        style = self._prompt_text("Style", "any", f"One of: {', '.join(VALID_STYLES)}") or "any"
        tier = self._prompt_text("Min Tier", "small", "small | medium | large") or "small"
        tech_raw = self._prompt_text("Technologies (comma-separated)", "universal", "e.g. universal, php, spring, iis-asp") or "universal"
        wt_raw = self._prompt_text("Base Weight (0.01 - 1.00)", "0.90") or "0.90"
        desc = self._prompt_text("Description", "", "Short note on what this pattern targets") or ""

        try:
            weight = float(wt_raw)
        except ValueError:
            weight = 0.85

        add_errs = self.db.add_pattern(
            pattern_id=pid,
            context=ctx,
            category=category,
            style=style,
            template=template,
            techs=_split_csv(tech_raw.lower()),
            base_weight=weight,
            min_tier=tier,
            description=desc,
        )
        if add_errs:
            self._show_message_modal("Could Not Add Pattern", add_errs)
        else:
            self._invalidate_patterns()
            self.state.status_msg = f"Added custom pattern '{pid}'."

    def _modal_pattern_detail(self, pat: PatternRecord) -> None:
        # Generate live samples using current Workbench inputs (or defaults)
        sample_names = self.state.names or ["someapp"]
        sample_objs = self.state.objects or ["apple"]
        sample_mutate = (
            _split_csv(self.state.mutate_input)
            if self.state.mutate_input and not Path(self.state.mutate_input).expanduser().is_file()
            else ["admin/export_apple.php"]
        )
        tech_slugs = [t for t, _ in pat.techs if t != "universal"]
        sample_req = GenerationRequest(
            names=sample_names,
            objects=sample_objs,
            mutate_paths=sample_mutate,
            techs=tech_slugs,
            contexts=[pat.context],
            categories=[pat.category],
            style="all",
            tier=pat.min_tier,
            limit=30,
        )
        res = generate_wordlist(self.db, sample_req)
        samples = [c.word for c in res.candidates if c.pattern_id == pat.id][:8]

        tech_str = ", ".join(
            f"{slug} (x{boost:.2f})" if boost != 1.0 else slug for slug, boost in pat.techs
        )
        lines = [
            f"ID:          {pat.id}",
            f"Status:      {'ENABLED' if pat.enabled else 'DISABLED'}   (source: {pat.source})",
            f"Context:     {pat.context}   | Category: {pat.category}   | Style: {pat.style}",
            f"Tier:        {pat.min_tier}   | Base Weight: {pat.base_weight:.2f}   | Tags: {', '.join(pat.tags) or '-'}",
            f"Techs:       {tech_str}",
            f"Template:    {pat.template}",
            f"Description: {pat.description or '-'}",
            f"Telemetry:   generated={pat.times_generated}  tested={pat.times_tested}  hits={pat.true_positives}",
            "",
            "Live Sample Outputs:",
        ]
        if samples:
            for s in samples:
                lines.append(f"  - {s}")
        else:
            lines.append(f"  (example: {pat.example or 'n/a'})")
        self._show_message_modal(f"Pattern Detail — {pat.id}", lines)

    def _modal_help(self) -> None:
        self._show_message_modal(
            "Keyboard Shortcuts",
            [
                "Global:",
                "  1 / 2 / 3 or Tab   Switch tabs (Workbench / Pattern DB / Inspector)",
                "  ?                  Show this help screen",
                "  q                  Quit",
                "",
                "Tab 1 — Workbench:",
                "  ↑/↓ or j/k         Move field cursor",
                "  Enter / Space      Edit or cycle highlighted field",
                "  n / o / m          Edit App Names / Domain Objects / Mutate Paths",
                "  c / t / x          Multi-select Contexts / Tech Stack / Static Exclude",
                "  r / s / l / d      Cycle Tier / Style / Set Limit / Set Date Range",
                "  [ / ] or PgUp/Dn   Scroll live ranked preview pane",
                "  v                  Toggle scores & pattern IDs in preview",
                "  e                  Export wordlist (.txt or .jsonl)",
                "  g                  Show equivalent CLI & ffuf commands",
                "",
                "Tab 2 — Pattern DB Explorer:",
                "  ↑/↓ or j/k         Navigate patterns",
                "  Space              Toggle pattern enabled/disabled (saved to SQLite)",
                "  Enter              Inspect pattern metadata & live samples",
                "  /                  Search patterns",
                "  c / t / f          Cycle Context / Tech / Enabled-only filters",
                "  a / D              Add custom pattern / Delete user pattern",
                "  S / W              Sync JSON packs / Sync ~/projects/wordlists extensions",
            ],
        )

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------
    def _draw_header_and_footer(self, h: int, w: int) -> None:
        _safe_addnstr(self.stdscr, 0, 0, " " * w, w, self.palette["header"])
        _safe_addnstr(self.stdscr, 0, 1, "wordlist-gen", 14, self.palette["header"])

        tabs = [" [1] Workbench ", " [2] Pattern DB ", " [3] Inspector "]
        col = 16
        for idx, label in enumerate(tabs):
            attr = self.palette["tab_active"] if idx == self.active_tab else self.palette["tab_idle"]
            _safe_addnstr(self.stdscr, 0, col, label, len(label), attr)
            col += len(label) + 1

        stats = self.db.stats()
        right_txt = f"DB: {stats['patterns_enabled']}/{stats['patterns_total']} patterns  [?] Help  [q] Quit "
        if w - len(right_txt) > col + 1:
            _safe_addnstr(self.stdscr, 0, w - len(right_txt), right_txt, len(right_txt), self.palette["header"])

        # Footer status line + keybind hint
        _safe_addnstr(self.stdscr, h - 2, 0, " " * w, w, curses.A_NORMAL)
        _safe_addnstr(self.stdscr, h - 2, 1, self.state.status_msg, w - 2, self.palette["ok"])

        if self.active_tab == 0:
            bar = " [n]App/Dom [o]Objects [p]QuickPreset [c]Ctx [t]Tech [r]Tier [s]Style [e]Export [g]CLI [q]Quit"
        elif self.active_tab == 1:
            bar = " [Space]Toggle [Enter]Detail [/]Search [p]QuickOnly [c]Ctx [t]Tech [f]Enabled [a]Add [S]Sync [q]Quit"
        else:
            bar = " [1]Workbench [2]Pattern DB [n]Edit Names [o]Edit Objects [m]Edit Mutate [q]Quit"
        _safe_addnstr(self.stdscr, h - 1, 0, " " * (w - 1), w - 1, self.palette["header"])
        _safe_addnstr(self.stdscr, h - 1, 0, bar, w - 1, self.palette["header"])

    def _field_display_value(self, key: str) -> str:
        if key == "names":
            return ", ".join(self.state.names) if self.state.names else "(none)"
        if key == "objects":
            return ", ".join(self.state.objects) if self.state.objects else "(none)"
        if key == "preset":
            return "QUICK (bounty high-yield)" if self.state.quick_mode else "all patterns"
        if key == "mutate":
            return self.state.mutate_input or "(none)"
        if key == "contexts":
            return ", ".join(self.state.contexts)
        if key == "techs":
            if not self.state.techs:
                return "universal"
            direct, implied, _, _, _ = self.db.resolve_technologies(self.state.techs)
            txt = ", ".join(sorted(direct))
            if implied:
                txt += f" (+{','.join(sorted(implied))})"
            return txt
        if key == "tier":
            return f"{self.state.tier} (default {DEFAULT_LIMITS[self.state.tier]})"
        if key == "style":
            return self.state.style
        if key == "limit":
            if self.state.limit:
                return str(self.state.limit)
            return "auto (100 quick)" if self.state.quick_mode else f"auto ({DEFAULT_LIMITS[self.state.tier]})"
        if key == "date_range":
            return self.state.date_range_str or "auto (tier window)"
        if key == "exclude":
            return Path(self.state.exclude_path).name if self.state.exclude_path else "(none)"
        if key == "categories":
            return ", ".join(self.state.categories) if self.state.categories else "all"
        if key == "extract":
            return "ON (auto verb+obj)" if self.state.extract_objects else "OFF"
        if key == "exact":
            return "ON (no expansion)" if self.state.exact_names else "OFF"
        return ""

    def _draw_workbench(self, h: int, w: int) -> None:
        body_y = 1
        body_h = max(6, h - 3)
        left_w = max(34, min(52, int(w * 0.44)))
        right_x = left_w
        right_w = max(20, w - left_w)

        _draw_box(self.stdscr, body_y, 0, body_h, left_w, "Target Configuration", self.palette["accent"])
        for idx, (key, shortcut, label) in enumerate(self.WORKBENCH_FIELDS):
            row = body_y + 1 + idx
            if row >= body_y + body_h - 1:
                break
            val = self._field_display_value(key)
            prefix = f"[{shortcut}] {label:<14s}: "
            is_sel = idx == self.wb_cursor
            attr = self.palette["selected"] if is_sel else curses.A_NORMAL
            _safe_addnstr(self.stdscr, row, 2, " " * (left_w - 4), left_w - 4, attr)
            _safe_addnstr(self.stdscr, row, 2, prefix + val, left_w - 4, attr)

        # Quick tips under config fields if vertical space permits
        tip_y = body_y + 2 + len(self.WORKBENCH_FIELDS)
        if tip_y + 3 < body_y + body_h - 1:
            _safe_addnstr(self.stdscr, tip_y, 2, "Tip: Combine [o] Domain Objects", left_w - 4, self.palette["muted"])
            _safe_addnstr(self.stdscr, tip_y + 1, 2, "e.g. 'apple' + [c] function + [t] php", left_w - 4, self.palette["muted"])
            _safe_addnstr(self.stdscr, tip_y + 2, 2, "-> get_apple.php, delete_apple.php", left_w - 4, self.palette["muted"])

        # Right pane: Live Ranked Preview
        res = self._get_result()
        title = f"Live Preview ({len(res.candidates)} words | {res.eligible_pattern_count} patterns)"
        _draw_box(self.stdscr, body_y, right_x, body_h, right_w, title, self.palette["accent"])

        inner_w = right_w - 4
        list_h = max(1, body_h - 3)

        if not res.candidates:
            msgs = [
                "No candidates yet.",
                "",
                "Try one of these:",
                "  1) Press [n] and enter app names (e.g. Acme Portal, payhub)",
                "  2) Press [o] and enter domain objects (e.g. apple, invoice)",
                "     then press [c] -> toggle 'function' or 'api'",
                "  3) Press [m] and paste /api/?function=get_apple.php",
            ]
            for i, line in enumerate(msgs):
                if i < list_h:
                    _safe_addnstr(self.stdscr, body_y + 2 + i, right_x + 2, line, inner_w, self.palette["muted"])
            return

        # Summary header inside right pane
        ex_note = f" | -{res.excluded_count} excluded" if res.excluded_count else ""
        meta_line = f"Showing {self.state.preview_offset + 1}-{min(len(res.candidates), self.state.preview_offset + list_h)} of {len(res.candidates)}{ex_note}   ([ / ] scroll, [v] detail)"
        _safe_addnstr(self.stdscr, body_y + 1, right_x + 2, meta_line, inner_w, self.palette["muted"])

        max_off = max(0, len(res.candidates) - list_h)
        if self.state.preview_offset > max_off:
            self.state.preview_offset = max_off

        for i in range(list_h):
            ci = self.state.preview_offset + i
            if ci >= len(res.candidates):
                break
            cand = res.candidates[ci]
            if self.state.show_scores and inner_w >= 48:
                word_w = max(18, inner_w - 38)
                line = f"{ci + 1:4d}  {cand.word:<{word_w}s} {cand.score:5.3f}  {cand.pattern_id}"
            else:
                line = f"{ci + 1:4d}  {cand.word}"
            _safe_addnstr(self.stdscr, body_y + 2 + i, right_x + 2, line, inner_w)

    def _draw_pattern_db(self, h: int, w: int) -> None:
        body_y = 1
        body_h = max(6, h - 3)
        pats = self._get_patterns()

        title = f"Pattern Database Explorer ({len(pats)} matching)"
        _draw_box(self.stdscr, body_y, 0, body_h, w, title, self.palette["accent"])

        filter_line = (
            f"Search: {self.state.pat_search or '*'}  |  "
            f"Tag: {self.state.pat_tag_filter}  |  "
            f"Ctx: {self.state.pat_context_filter}  |  "
            f"Tech: {self.state.pat_tech_filter}  |  "
            f"Enabled-only: {'YES' if self.state.pat_enabled_only else 'NO'}"
        )
        _safe_addnstr(self.stdscr, body_y + 1, 2, filter_line, w - 4, self.palette["warn"])
        hdr = f"{'ON':3s} {'CTX':9s} {'STYLE':6s} {'TIER':6s} {'WT':4s} {'PATTERN ID':30s} TEMPLATE"
        _safe_addnstr(self.stdscr, body_y + 2, 2, hdr, w - 4, curses.A_BOLD | curses.A_UNDERLINE)

        list_h = max(1, body_h - 4)
        if self.state.pat_cursor < self.state.pat_scroll:
            self.state.pat_scroll = self.state.pat_cursor
        elif self.state.pat_cursor >= self.state.pat_scroll + list_h:
            self.state.pat_scroll = self.state.pat_cursor - list_h + 1

        for row_i in range(list_h):
            idx = self.state.pat_scroll + row_i
            if idx >= len(pats):
                break
            pat = pats[idx]
            mark = "[x]" if pat.enabled else "[ ]"
            src_tag = "*" if pat.source == "user" else ("Q" if "quick" in pat.tags else " ")
            line = (
                f"{mark}{src_tag}{pat.context:<9s} {pat.style:<6s} {pat.min_tier:<6s} "
                f"{pat.base_weight:4.2f} {pat.id:<30s} {pat.template}"
            )
            is_sel = idx == self.state.pat_cursor
            attr = self.palette["selected"] if is_sel else (
                curses.A_NORMAL if pat.enabled else self.palette["muted"]
            )
            _safe_addnstr(self.stdscr, body_y + 3 + row_i, 2, " " * (w - 4), w - 4, attr)
            _safe_addnstr(self.stdscr, body_y + 3 + row_i, 2, line, w - 4, attr)

    def _draw_inspector(self, h: int, w: int) -> None:
        body_y = 1
        body_h = max(6, h - 3)
        res = self._get_result()
        col_w = max(24, w // 3)

        # Panel 1: App Names
        _draw_box(
            self.stdscr,
            body_y,
            0,
            body_h,
            col_w,
            f"App Names ({len(res.app_names)})",
            self.palette["accent"],
        )
        for i, item in enumerate(res.app_names[: body_h - 3]):
            _safe_addnstr(self.stdscr, body_y + 1 + i, 2, f"{item.weight:4.2f}  {item.value}", col_w - 4)

        # Panel 2: Domain Objects
        _draw_box(
            self.stdscr,
            body_y,
            col_w,
            body_h,
            col_w,
            f"Domain Objects ({len(res.domain_objects)})",
            self.palette["accent"],
        )
        from wordlist_gen.text_utils import apply_modifier

        for i, item in enumerate(res.domain_objects[: body_h - 3]):
            plural = apply_modifier(item.value, "plural")
            pascal = apply_modifier(item.value, "pascal")
            _safe_addnstr(
                self.stdscr,
                body_y + 1 + i,
                col_w + 2,
                f"{item.weight:4.2f}  {item.value} / {plural} / {pascal}",
                col_w - 4,
            )

        # Panel 3: Discovered Paths + Extracted verb/object
        p3_x = col_w * 2
        p3_w = w - p3_x
        _draw_box(
            self.stdscr,
            body_y,
            p3_x,
            body_h,
            p3_w,
            f"Mutate Paths ({len(res.discovered_paths)})",
            self.palette["accent"],
        )
        for i, dp in enumerate(res.discovered_paths[: body_h - 3]):
            ext_info = f" -> ({dp.extracted_verb} + {dp.extracted_obj})" if dp.extracted_obj else ""
            label = f"{dp.dir_prefix}{dp.filename}{ext_info}"
            _safe_addnstr(self.stdscr, body_y + 1 + i, p3_x + 2, label, p3_w - 4)

    # ------------------------------------------------------------------
    # Input handlers
    # ------------------------------------------------------------------
    def _edit_workbench_field(self, key: str) -> None:
        if key == "names":
            val = self._prompt_text(
                "App Names or Domains",
                ", ".join(self.state.names),
                "Comma-separated names/domains, e.g. acme.com, app.acme.com, payhub",
            )
            if val is not None:
                self.state.names = _split_csv(val)
                self.state.preview_offset = 0
                self._invalidate()
        elif key == "preset":
            self.state.quick_mode = not self.state.quick_mode
            self.state.preview_offset = 0
            self.state.status_msg = (
                "Switched to QUICK preset (bounty high-yield patterns)."
                if self.state.quick_mode
                else "Switched to all matching patterns."
            )
            self._invalidate()
        elif key == "objects":
            val = self._prompt_text(
                "Domain Objects / Business Nouns",
                ", ".join(self.state.objects),
                "Comma-separated nouns, e.g. apple, invoice, work order",
            )
            if val is not None:
                self.state.objects = _split_csv(val)
                self.state.preview_offset = 0
                self._invalidate()
        elif key == "mutate":
            val = self._prompt_text(
                "Discovered Paths (File Path or Comma-Separated URLs)",
                self.state.mutate_input,
                "e.g. discovered.txt OR /api/?function=get_apple.php, admin/export.php",
            )
            if val is not None:
                self.state.mutate_input = val
                self.state.preview_offset = 0
                self._invalidate()
        elif key == "contexts":
            self._modal_select_contexts()
        elif key == "techs":
            self._modal_select_techs()
        elif key == "tier":
            self.state.cycle_tier()
            self._invalidate()
        elif key == "style":
            self.state.cycle_style()
            self._invalidate()
        elif key == "limit":
            cur = str(self.state.limit) if self.state.limit else ""
            val = self._prompt_text("Custom Word Limit", cur, "Leave blank for tier default")
            if val is not None:
                self.state.limit = int(val) if val.isdigit() and int(val) > 0 else None
                self.state.preview_offset = 0
                self._invalidate()
        elif key == "date_range":
            val = self._prompt_text(
                "Explicit Date Range",
                self.state.date_range_str,
                "YYYY-MM-DD:YYYY-MM-DD (leave blank for smart tier window)",
            )
            if val is not None:
                if val == "":
                    self.state.date_range_str = ""
                    self._invalidate()
                else:
                    try:
                        parse_date_range(val)
                        self.state.date_range_str = val
                        self._invalidate()
                    except ValueError as exc:
                        self.state.status_msg = f"Invalid date range: {exc}"
        elif key == "exclude":
            self._modal_select_exclude()
        elif key == "categories":
            val = self._prompt_text(
                "Filter Categories",
                ", ".join(self.state.categories),
                "Blank = all; or comma-separated (backup, archive, config, rpc, rest...)",
            )
            if val is not None:
                self.state.categories = _split_csv(val.lower())
                self.state.preview_offset = 0
                self._invalidate()
        elif key == "extract":
            self.state.extract_objects = not self.state.extract_objects
            self._invalidate()
        elif key == "exact":
            self.state.exact_names = not self.state.exact_names
            self._invalidate()

    def _handle_workbench_key(self, ch: int) -> None:
        if ch in (curses.KEY_UP, ord("k")):
            self.wb_cursor = (self.wb_cursor - 1) % len(self.WORKBENCH_FIELDS)
        elif ch in (curses.KEY_DOWN, ord("j")):
            self.wb_cursor = (self.wb_cursor + 1) % len(self.WORKBENCH_FIELDS)
        elif ch in (10, 13, ord(" ")):
            self._edit_workbench_field(self.WORKBENCH_FIELDS[self.wb_cursor][0])
        elif ch == ord("v"):
            self.state.show_scores = not self.state.show_scores
        elif ch in (ord("["), curses.KEY_PPAGE):
            self.state.preview_offset = max(0, self.state.preview_offset - 12)
        elif ch in (ord("]"), curses.KEY_NPAGE):
            self.state.preview_offset += 12
        elif ch == ord("e"):
            self._modal_export()
        elif ch == ord("g"):
            self._modal_show_commands()
        else:
            for idx, (key, shortcut, _) in enumerate(self.WORKBENCH_FIELDS):
                if ch == ord(shortcut):
                    self.wb_cursor = idx
                    self._edit_workbench_field(key)
                    return

    def _handle_pattern_db_key(self, ch: int) -> None:
        pats = self._get_patterns()
        if ch in (curses.KEY_UP, ord("k")) and pats:
            self.state.pat_cursor = max(0, self.state.pat_cursor - 1)
        elif ch in (curses.KEY_DOWN, ord("j")) and pats:
            self.state.pat_cursor = min(len(pats) - 1, self.state.pat_cursor + 1)
        elif ch == curses.KEY_PPAGE and pats:
            self.state.pat_cursor = max(0, self.state.pat_cursor - 15)
        elif ch == curses.KEY_NPAGE and pats:
            self.state.pat_cursor = min(len(pats) - 1, self.state.pat_cursor + 15)
        elif ch == ord(" ") and pats:
            pat = pats[self.state.pat_cursor]
            self.db.set_pattern_enabled(pat.id, not pat.enabled)
            self._invalidate_patterns()
            self.state.status_msg = f"{'Disabled' if pat.enabled else 'Enabled'} pattern '{pat.id}'"
        elif ch in (10, 13) and pats:
            self._modal_pattern_detail(pats[self.state.pat_cursor])
        elif ch == ord("/"):
            val = self._prompt_text("Search Patterns", self.state.pat_search, "Matches ID, template, category, description")
            if val is not None:
                self.state.pat_search = val
                self.state.pat_cursor = 0
                self.state.pat_scroll = 0
                self._invalidate_patterns()
        elif ch == ord("p"):
            self.state.pat_tag_filter = "quick" if self.state.pat_tag_filter == "all" else "all"
            self.state.pat_cursor = 0
            self.state.pat_scroll = 0
            self._invalidate_patterns()
        elif ch == ord("c"):
            choices = ["all", *VALID_CONTEXTS]
            idx = choices.index(self.state.pat_context_filter) if self.state.pat_context_filter in choices else 0
            self.state.pat_context_filter = choices[(idx + 1) % len(choices)]
            self.state.pat_cursor = 0
            self.state.pat_scroll = 0
            self._invalidate_patterns()
        elif ch == ord("t"):
            choices = ["all", *[t.slug for t in self._technologies]]
            idx = choices.index(self.state.pat_tech_filter) if self.state.pat_tech_filter in choices else 0
            self.state.pat_tech_filter = choices[(idx + 1) % len(choices)]
            self.state.pat_cursor = 0
            self.state.pat_scroll = 0
            self._invalidate_patterns()
        elif ch == ord("f"):
            self.state.pat_enabled_only = not self.state.pat_enabled_only
            self.state.pat_cursor = 0
            self.state.pat_scroll = 0
            self._invalidate_patterns()
        elif ch == ord("a"):
            self._modal_add_pattern()
        elif ch == ord("D") and pats:
            pat = pats[self.state.pat_cursor]
            if pat.source != "user":
                self.state.status_msg = "Builtin patterns cannot be deleted — press [Space] to disable instead."
            else:
                self.db.delete_pattern(pat.id)
                self._invalidate_patterns()
                self.state.status_msg = f"Deleted user pattern '{pat.id}'"
        elif ch == ord("S"):
            counts = self.db.sync_packs()
            self._technologies = self.db.list_technologies()
            self._invalidate_patterns()
            self.state.status_msg = f"Synced packs: {counts['patterns']} patterns, {counts['slots']} slots."
        elif ch == ord("W"):
            added = self.db.sync_wordlists_bridge()
            self._invalidate_patterns()
            self.state.status_msg = f"Synced ~/projects/wordlists bridge: +{added} slot entries."

    def run(self) -> int:
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        self.stdscr.keypad(True)

        while True:
            self.stdscr.erase()
            h, w = self.stdscr.getmaxyx()
            if h < 12 or w < 60:
                _safe_addnstr(self.stdscr, 0, 0, "Terminal too small (need >= 60x12). Resize or press 'q'.", w)
                self.stdscr.refresh()
                ch = self.stdscr.getch()
                if ch in (ord("q"), ord("Q")):
                    return 0
                continue

            self._draw_header_and_footer(h, w)
            if self.active_tab == 0:
                self._draw_workbench(h, w)
            elif self.active_tab == 1:
                self._draw_pattern_db(h, w)
            else:
                self._draw_inspector(h, w)
            self.stdscr.refresh()

            ch = self.stdscr.getch()
            if ch in (ord("q"), ord("Q")):
                return 0
            if ch == ord("?"):
                self._modal_help()
            elif ch == ord("1"):
                self.active_tab = 0
            elif ch == ord("2"):
                self.active_tab = 1
            elif ch == ord("3"):
                self.active_tab = 2
            elif ch == 9:  # Tab
                self.active_tab = (self.active_tab + 1) % 3
            elif self.active_tab == 0:
                self._handle_workbench_key(ch)
            elif self.active_tab == 1:
                self._handle_pattern_db_key(ch)
            else:
                if ch in (ord("n"), ord("o"), ord("m")):
                    key_map = {ord("n"): "names", ord("o"): "objects", ord("m"): "mutate"}
                    self._edit_workbench_field(key_map[ch])


def launch_tui(db: PatternDB, initial: WorkbenchState | None = None) -> int:
    """Launch the interactive curses TUI."""
    def _runner(stdscr: curses.window) -> int:
        app = WordlistGenTUI(stdscr, db, initial=initial)
        return app.run()

    return curses.wrapper(_runner)
