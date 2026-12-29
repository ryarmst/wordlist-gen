"""Public CLI contracts: reproducibility, no ambient state, and lossless asset names."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from wordlist_gen.db import PatternDB
from wordlist_gen.engine import generate_wordlist
from wordlist_gen.models import GenerationRequest


class AutomationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = {**os.environ, 'WORDLIST_GEN_HOME': str(self.root/'ambient'), 'WORDLISTS_REPO': str(self.root/'missing')}

    def cli(self, *args, env=None):
        return subprocess.run([sys.executable, str(ROOT/'wordlist-gen'), *map(str, args)], env=env or self.env, capture_output=True)

    def test_reproducible_across_processes_without_creating_user_state(self):
        manifest = self.root/'manifest.json'
        args = ['generate', '--automation', '--name', 'example', '--tier', 'medium', '--limit', '120', '--reference-date', '2026-12-29', '--manifest', str(manifest)]
        first = self.cli(*args, env={**self.env, 'PYTHONHASHSEED': '1'})
        self.assertEqual(first.returncode, 0, first.stderr)
        data = manifest.read_bytes()
        second = self.cli(*args, env={**self.env, 'PYTHONHASHSEED': '2'})
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(data, manifest.read_bytes())
        self.assertFalse((self.root/'ambient').exists())
        info = json.loads(data)
        self.assertEqual(info['entries'], 120)
        self.assertEqual(info['output_sha256'], hashlib.sha256(first.stdout).hexdigest())
        self.assertEqual(info['payload_sha256'], info['output_sha256'])
        self.assertTrue(info['pattern_files'])

    def test_quick_jsonl_matches_text_and_does_not_mutate_persistent_db(self):
        state = self.root/'ambient/data/patterns.db'
        with PatternDB(state) as db:
            db.ensure_initialized(ROOT/'patterns')
            db.conn.execute('UPDATE patterns SET enabled = 0')
            db.conn.commit()
        before = state.read_bytes()
        base = ['quick', 'example.test', '--automation', '--reference-date', '2026-12-29', '--limit', '25']
        plain = self.cli(*base)
        manifest = self.root/'manifest.json'
        structured = self.cli(*base, '--format', 'jsonl', '--manifest', manifest)
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertEqual(structured.returncode, 0, structured.stderr)
        self.assertEqual([json.loads(line)['word'] for line in structured.stdout.splitlines()], plain.stdout.decode().splitlines())
        self.assertEqual(json.loads(manifest.read_text())['payload_sha256'], hashlib.sha256(plain.stdout).hexdigest())
        self.assertEqual(state.read_bytes(), before)

    def test_invalid_requests_fail_without_emitting_or_writing_user_state(self):
        cases = [
            ['generate', '--automation', '--name', 'example'],
            ['generate', '--automation', '--name', 'example', '--reference-date', 'invalid'],
            ['--db', str(self.root/'user.db'), 'quick', 'example', '--automation', '--reference-date', '2026-12-29'],
            ['quick', 'example', '--automation', '--preview', '--reference-date', '2026-12-29'],
            ['quick', 'example', '--automation', '--exclude', str(self.root/'missing.txt'), '--reference-date', '2026-12-29'],
            ['quick', 'example', '--manifest', str(self.root/'m.json')],
        ]
        for args in cases:
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, b'')
        self.assertFalse((self.root/'ambient').exists())
        self.assertFalse((self.root/'user.db').exists())

    def test_missing_exclusions_fail_in_manual_generation_too(self):
        with PatternDB(self.root/'patterns.db') as db:
            db.ensure_initialized(ROOT/'patterns')
            with self.assertRaises(FileNotFoundError):
                generate_wordlist(db, GenerationRequest(names=['example'], exclude_files=[self.root/'missing']))

    def test_known_asset_separators_are_preserved_in_mutations(self):
        with PatternDB(self.root/'patterns.db') as db:
            db.ensure_initialized(ROOT/'patterns')
            result = generate_wordlist(db, GenerationRequest(mutate_paths=['api/customer__export.json', 'reports/build--report.json'], contexts=['path'], tier='medium', limit=200))
        words = {c.word for c in result.candidates}
        self.assertIn('api/customer__export.json.bak', words)
        self.assertIn('reports/build--report.json.bak', words)
        self.assertNotIn('api/build--report.json.bak', words)

    def test_cannot_overwrite_explicit_input(self):
        excluded = self.root/'exclude.txt'
        excluded.write_bytes(b'example.zip\n')
        result = self.cli('quick', 'example', '--automation', '--reference-date', '2026-12-29', '--exclude', excluded, '-o', excluded)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(excluded.read_bytes(), b'example.zip\n')


if __name__ == '__main__':
    unittest.main()
