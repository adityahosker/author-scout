import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock

import requests
from src import inference_lab as lab
from src.local_probe import CASES as first
from src.prompt_lab import CASES as earlier, DEMOS

MODEL = "qwen3:1.7b"


def fake():
    s = Mock()
    s.get.return_value.status_code = 200
    s.get.return_value.json.return_value = {"models":[{"name":MODEL, "digest":"abc"}]}
    s.post.return_value.status_code = 200
    s.post.return_value.json.return_value = {
        "done":True, "message":{"content":'{"decision":"unknown"}', "thinking":"PRIVATE"}}
    return s


class Diagnostics(unittest.TestCase):
    def test_cases_and_jobs(self):
        texts = {t for t, _ in lab.CASES}
        self.assertEqual(len(texts), 9)
        self.assertFalse(texts.intersection(t for t, _ in earlier + DEMOS))
        self.assertFalse(texts.intersection(t for _, t, _ in first))
        self.assertEqual(len(dict(lab.plan(MODEL))), 45)
        for label in lab.CHOICES:
            self.assertEqual(sum(y == label for _, y in lab.CASES), 3)

    def test_control(self):
        control = lab.make_body(MODEL, "control", "sample")
        free = lab.make_body(MODEL, "free_json", "sample")
        self.assertEqual({**free, "format":control["format"]}, control)
        self.assertEqual(dict(control, think=True), lab.make_body(MODEL, "thinking", "sample"))
        lab.make_body(MODEL, "simple", "sample")
        self.assertEqual(control, lab.make_body(MODEL, "control", "sample"))
        self.assertEqual(control["format"]["properties"]["decision"]["enum"], lab.CHOICES)

    def test_short_labels(self):
        for word, label in lab.SIMPLE.items():
            reply = dict(done=True, message=dict(content=json.dumps({"decision":word})))
            self.assertEqual(lab.decode("simple", reply), label)
            self.assertEqual(lab.decode("control", reply), "invalid")

    def test_distinguish_failures(self):
        msg = {"done":True, "message":{"content":"Unknown."}}
        self.assertEqual(lab.decode("plain", msg), "unknown")
        self.assertEqual(lab.decode("free_json", msg), "invalid")
        self.assertEqual(lab.decode("plain", dict(msg, done_reason="length")), "truncated")
        with self.assertRaises(ValueError):
            lab.decode("plain", dict(msg, done=False))

    def test_narrow_rule(self):
        self.assertEqual(lab.rule("The original language of Lake is Spanish."), "confirmed")
        self.assertEqual(lab.rule("Originally written in German."), "contradicted")
        self.assertEqual(lab.rule("A Spanish bookshop."), "unknown")

    def test_resume_and_offline(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as console:
            path = Path(tmp) / "run.json"
            s = fake()
            reply = s.post.return_value
            s.post.side_effect = [reply, reply, requests.Timeout()]
            with self.assertRaises(requests.Timeout):
                lab.run(path, MODEL, s)
            self.assertEqual(len(lab.run(path, MODEL)["results"]), 1)
            s = fake()
            lab.run(path, MODEL, s)
            self.assertEqual(s.post.call_count, 45)
            before = path.read_bytes()
            lab.report(lab.run(path, MODEL))
            self.assertIn("hits=3/9", console.getvalue())
            self.assertNotIn(b"PRIVATE", before)
            self.assertEqual(before, path.read_bytes())

    def test_partial_report_no_writes(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as console:
            path = Path(tmp) / "run.json"
            lab.report(lab.run(path, MODEL))
            self.assertFalse(path.exists())
            self.assertIn("Partial", console.getvalue())
