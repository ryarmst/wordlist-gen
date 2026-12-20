"""Comprehensive unit and integration tests for wordlist-gen."""

from __future__ import annotations

import json
import os
import pty
import select
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from wordlist_gen.cli import main as cli_main
from wordlist_gen.db import PatternDB
from wordlist_gen.dsl import TemplateSyntaxError, parse_template, validate_template
from wordlist_gen.engine import generate_wordlist
from wordlist_gen.export import build_cli_command, build_ffuf_command, export_result
from wordlist_gen.feedback import ingest_feedback
from wordlist_gen.models import GenerationRequest
from wordlist_gen.names import (
    expand_app_names,
    expand_domain_objects,
    extract_verb_object,
    parse_discovered_paths,
)
from wordlist_gen.slots import resolve_copy_slot, resolve_date_slot
from wordlist_gen.text_utils import apply_modifier, pluralize_phrase, singularize_phrase
from wordlist_gen.tui import WorkbenchState


class TestDSLAndTextUtils(unittest.TestCase):
    def test_pluralize_and_singularize(self) -> None:
        self.assertEqual(pluralize_phrase("apple"), "apples")
        self.assertEqual(pluralize_phrase("category"), "categories")
        self.assertEqual(pluralize_phrase("credit_card"), "credit_cards")
        self.assertEqual(pluralize_phrase("status"), "statuses")
        self.assertEqual(pluralize_phrase("person"), "people")
        self.assertEqual(singularize_phrase("apples"), "apple")
        self.assertEqual(singularize_phrase("categories"), "category")
        self.assertEqual(singularize_phrase("credit_cards"), "credit_card")

    def test_chained_dsl_modifiers(self) -> None:
        parsed = parse_template("{verb:read|camel}{obj|plural|pascal}.{tech_ext?}")
        self.assertEqual(len(parsed.slots), 3)
        rendered = parsed.render({0: "get_all", 1: "credit_card", 3: "php"})
        self.assertEqual(rendered, "getAllCreditCards.php")

    def test_escaped_braces_and_syntax_errors(self) -> None:
        parsed = parse_template("{{literal}}-{name}")
        self.assertEqual(parsed.render({1: "acme"}), "{literal}-acme")
        with self.assertRaises(TemplateSyntaxError):
            parse_template("{unclosed")
        with self.assertRaises(TemplateSyntaxError):
            parse_template("{name|nonexistent}")
        errs = validate_template("{unknown_slot}.bak", {"name", "bak_ext"})
        self.assertTrue(errs)


class TestNamesAndPaths(unittest.TestCase):
    def test_expand_app_names(self) -> None:
        expanded = expand_app_names(["Acme Billing Portal"], case_sensitive=True, tier="medium")
        vals = [v.value for v in expanded]
        self.assertIn("acme-billing-portal", vals)
        self.assertIn("acmebillingportal", vals)
        self.assertIn("acme_billing_portal", vals)
        self.assertIn("acme-billing", vals)
        self.assertIn("abp", vals)
        self.assertIn("AcmeBillingPortal", vals)

    def test_expand_domain_aware_names(self) -> None:
        expanded = expand_app_names(["app.acme.com"], tier="small")
        vals = [v.value for v in expanded]
        self.assertIn("app.acme.com", vals)
        self.assertIn("acme.com", vals)
        self.assertIn("acme", vals)
        self.assertIn("app", vals)
        self.assertIn("acme_com", vals)
        self.assertIn("acme-com", vals)
        self.assertIn("acmecom", vals)
        self.assertIn("app_acme_com", vals)
        dom_map = {v.value: bool(v.meta.get("is_domain_form")) for v in expanded}
        self.assertTrue(dom_map["app.acme.com"])
        self.assertTrue(dom_map["acme.com"])
        self.assertFalse(dom_map["acme"])
        self.assertFalse(dom_map["app"])

    def test_expand_domain_objects_and_verb_extraction(self) -> None:
        objs = expand_domain_objects(["apples", "Credit Card"], tier="small")
        vals = [o.value for o in objs]
        self.assertIn("apple", vals)
        self.assertIn("credit_card", vals)

        self.assertEqual(extract_verb_object("get_apple.php"), ("get", "apple"))
        self.assertEqual(extract_verb_object("ajax_delete_credit_cards.php"), ("delete", "credit_card"))
        self.assertEqual(extract_verb_object("ExportInvoices.aspx"), ("export", "invoice"))

    def test_parse_discovered_paths_with_query_function(self) -> None:
        parsed = parse_discovered_paths(
            [
                "https://target.example/api/?function=get_apple.php",
                "/admin/export_invoice.php",
            ]
        )
        filenames = [p.filename for p in parsed]
        self.assertIn("get_apple.php", filenames)
        self.assertIn("export_invoice.php", filenames)
        # Should NOT create a bogus bare 'api' filename from /api/?function=...
        self.assertNotIn("api", filenames)
        extracted = {(p.extracted_verb, p.extracted_obj) for p in parsed}
        self.assertIn(("get", "apple"), extracted)
        self.assertIn(("export", "invoice"), extracted)


class TestDynamicSlots(unittest.TestCase):
    def test_date_range_and_tier_scaling(self) -> None:
        ref = date(2026, 12, 20)
        small_yr = [v.value for v in resolve_date_slot("year", tier="small", reference_date=ref)]
        self.assertIn("2026", small_yr)
        self.assertIn("2025", small_yr)

        ranged = [
            v.value
            for v in resolve_date_slot(
                "ymd",
                tier="medium",
                date_range=(date(2026, 12, 18), date(2026, 12, 20)),
            )
        ]
        self.assertIn("20261220", ranged)
        self.assertIn("2026-12-19", ranged)
        self.assertIn("20261218", ranged)

    def test_copy_slots(self) -> None:
        win = [v.value for v in resolve_copy_slot("win", tier="small")]
        self.assertIn(" - Copy", win)


class TestDBEngineAndFeedback(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "patterns.db"
        self.db = PatternDB(self.db_path)
        self.db.sync_packs(ROOT / "patterns")

    def tearDown(self) -> None:
        self.db.close()
        self.tmp.cleanup()

    def test_pack_validation_and_tech_implication(self) -> None:
        self.assertEqual(self.db.validate_all(), [])
        direct, implied, active, case_sens, styles = self.db.resolve_technologies(["wordpress"])
        self.assertEqual(direct, {"wordpress"})
        self.assertEqual(implied, {"php", "mysql"})
        self.assertIn("universal", active)
        self.assertFalse(case_sens)
        self.assertIn("snake", styles)

        _, sp_implied, _, sp_case, sp_styles = self.db.resolve_technologies(["spring"])
        self.assertIn("java", sp_implied)
        self.assertTrue(sp_case)
        self.assertIn("camel", sp_styles)

    def test_sync_preserves_user_patterns_and_toggles(self) -> None:
        errs = self.db.add_pattern(
            pattern_id="custom.apple_special",
            context="function",
            category="custom",
            style="snake",
            template="super_{verb:crud|snake}_{obj|snake}.php",
            techs=["php"],
            base_weight=0.99,
            min_tier="small",
        )
        self.assertEqual(errs, [])
        self.db.set_pattern_enabled("path.backup.direct", False)

        # Re-sync builtin packs
        self.db.sync_packs(ROOT / "patterns")
        self.assertIsNotNone(self.db.get_pattern("custom.apple_special"))
        toggled = self.db.get_pattern("path.backup.direct")
        self.assertIsNotNone(toggled)
        self.assertFalse(toggled.enabled)

    def test_php_function_generation_for_domain_object(self) -> None:
        req = GenerationRequest(
            objects=["apple"],
            techs=["php"],
            contexts=["function"],
            style="snake",
            tier="small",
            limit=120,
        )
        res = generate_wordlist(self.db, req)
        words = [c.word for c in res.candidates]
        self.assertIn("get_apple.php", words[:5])
        self.assertIn("delete_apple.php", words[:15])
        self.assertIn("list_apples.php", words[:30])
        # Snake filter should exclude CamelCase / PascalCase patterns
        self.assertNotIn("getApple", words)
        self.assertNotIn("GetApple", words)
        # Strictly unique outputs
        self.assertEqual(len(words), len(set(words)))

    def test_bound_path_mutation_has_no_cross_contamination(self) -> None:
        req = GenerationRequest(
            mutate_paths=["admin/export_apple.php", "billing/load_invoice.aspx"],
            extract_objects=False,
            techs=["windows"],
            contexts=["path"],
            categories=["mutation"],
            tier="small",
            limit=200,
        )
        res = generate_wordlist(self.db, req)
        words = set(c.word for c in res.candidates)
        self.assertIn("admin/export_apple.php.bak", words)
        self.assertIn("admin/.export_apple.php.swp", words)
        self.assertIn("billing/load_invoice - Copy.aspx", words)
        # Must NEVER cross-pair directory/stem/extension across files
        self.assertNotIn("admin/load_invoice.php.bak", words)
        self.assertNotIn("billing/export_apple.aspx", words)

    def test_static_exclusion_and_provenance_feedback(self) -> None:
        ex_file = Path(self.tmp.name) / "static.txt"
        ex_file.write_text("someapp.zip\nsomeapp.bak\n", encoding="utf-8")

        req = GenerationRequest(
            names=["someapp"],
            contexts=["path"],
            tier="small",
            limit=50,
            exclude_files=[ex_file],
        )
        res = generate_wordlist(self.db, req)
        words = [c.word for c in res.candidates]
        self.assertNotIn("someapp.zip", words)
        self.assertNotIn("someapp.bak", words)
        self.assertGreaterEqual(res.excluded_count, 2)

        prov_path = Path(self.tmp.name) / "prov.jsonl"
        export_result(res, prov_path, fmt="jsonl", db=self.db)

        first_word = res.candidates[0].word
        first_pid = res.candidates[0].pattern_id
        ffuf_path = Path(self.tmp.name) / "ffuf.json"
        ffuf_path.write_text(
            json.dumps({"results": [{"input": {"FUZZ": first_word}}]}),
            encoding="utf-8",
        )
        summary = ingest_feedback(self.db, provenance_path=prov_path, ffuf_path=ffuf_path)
        self.assertEqual(summary["true_positives_recorded"], 1)
        pat = self.db.get_pattern(first_pid)
        self.assertIsNotNone(pat)
        self.assertEqual(pat.true_positives, 1)

    def test_workbench_state_and_command_builders(self) -> None:
        st = WorkbenchState(
            names=["Acme Portal"],
            objects=["apple"],
            techs=["wordpress"],
            contexts=["function", "api"],
            style="snake",
            tier="small",
            limit=40,
        )
        res = st.generate(self.db)
        self.assertEqual(len(res.candidates), 40)
        req, mfile = st.to_request()
        cli_cmd = build_cli_command(req, mutate_file=mfile)
        ffuf_cmd = build_ffuf_command(req, mutate_file=mfile)
        self.assertIn("--object apple", cli_cmd)
        self.assertIn("--tech wordpress", cli_cmd)
        self.assertIn("?function=FUZZ", ffuf_cmd)

    def test_quick_preset_single_word_and_domain(self) -> None:
        # Domain input on path context produces FQDN + SLD + Fuzzuli backup variants
        out_dom = Path(self.tmp.name) / "quick_dom.txt"
        rc = cli_main(
            [
                "--db",
                str(self.db_path),
                "quick",
                "acme.com",
                "--limit",
                "80",
                "-o",
                str(out_dom),
            ]
        )
        self.assertEqual(rc, 0)
        dom_words = out_dom.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(dom_words), 80)
        self.assertIn("acme.com.zip", dom_words[:10])
        self.assertIn("acme.zip", dom_words[:10])
        self.assertIn("acme.com.sql", dom_words[:10])
        self.assertIn("acme-backup.zip", dom_words[:25])
        self.assertIn(".env.acme", dom_words[:25])

        # Subdomain context on acme.com excludes TLD-bearing forms like acme-com-staging
        sub_res = generate_wordlist(
            self.db,
            GenerationRequest(names=["acme.com"], contexts=["subdomain"], tags=["quick"], limit=30),
        )
        sub_words = [c.word for c in sub_res.candidates]
        self.assertIn("acme-staging", sub_words)
        self.assertNotIn("acme-com-staging", sub_words)

        # Quick-mode workbench emits clean short `./wordlist-gen quick ...` CLI command
        wb = WorkbenchState(names=["acme.com"], quick_mode=True)
        req, mfile = wb.to_request()
        self.assertEqual(req.tags, ["quick"])
        cli_cmd = build_cli_command(req, mutate_file=mfile)
        self.assertTrue(cli_cmd.startswith("./wordlist-gen quick acme.com"))

    def test_cli_end_to_end_and_tui_pty_smoke(self) -> None:
        out_txt = Path(self.tmp.name) / "out.txt"
        rc = cli_main(
            [
                "--db",
                str(self.db_path),
                "generate",
                "--object",
                "apple",
                "--tech",
                "php",
                "--context",
                "function",
                "--style",
                "snake",
                "--limit",
                "25",
                "-o",
                str(out_txt),
            ]
        )
        self.assertEqual(rc, 0)
        lines = out_txt.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 25)
        self.assertIn("get_apple.php", lines)

        # PTY smoke test of interactive curses TUI: launch, switch tabs 2 -> 3 -> 1, quit with 'q'
        master_fd, slave_fd = pty.openpty()
        env = dict(os.environ)
        env["TERM"] = "xterm-256color"
        env["LINES"] = "30"
        env["COLUMNS"] = "110"
        proc = subprocess.Popen(
            [
                str(ROOT / "wordlist-gen"),
                "--db",
                str(self.db_path),
                "ui",
                "--object",
                "apple",
                "--tech",
                "php",
                "--context",
                "function",
            ],
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            env=env,
        )
        os.close(slave_fd)
        try:
            time.sleep(0.35)
            os.write(master_fd, b"2")
            time.sleep(0.15)
            os.write(master_fd, b"3")
            time.sleep(0.15)
            os.write(master_fd, b"1")
            time.sleep(0.15)
            os.write(master_fd, b"q")
            out_chunks: list[bytes] = []
            deadline = time.time() + 4.0
            while proc.poll() is None and time.time() < deadline:
                rlist, _, _ = select.select([master_fd], [], [], 0.1)
                if rlist:
                    try:
                        chunk = os.read(master_fd, 4096)
                        if not chunk:
                            break
                        out_chunks.append(chunk)
                    except OSError:
                        break
            proc.wait(timeout=3.0)
            self.assertEqual(proc.returncode, 0)
            combined = b"".join(out_chunks).decode("utf-8", errors="ignore")
            self.assertIn("wordlist-gen", combined)
            self.assertIn("get_apple.php", combined)
        finally:
            os.close(master_fd)
            if proc.poll() is None:
                proc.kill()


if __name__ == "__main__":
    unittest.main()
