import io
import itertools
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock

import requests
from src import prompt_lab as lab
from src.local_probe import CASES as OLD, payload

MODEL = "qwen3:1.7b"


def client():
    api = Mock()
    api.get.return_value.status_code = 200
    api.get.return_value.json.return_value = {"models": [{"name": MODEL, "digest": "demo"}]}
    api.post.return_value.status_code = 200
    api.post.return_value.json.return_value = {
        "done": True, "message": {"content": '{"decision":"unknown"}'}}
    return api


class PromptLabTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "result.json"
        self.output = self.enterContext(redirect_stdout(io.StringIO()))

    def test_separate_cases(self):
        texts = {text for text, _ in lab.CASES}
        self.assertEqual(len(texts), 18)
        self.assertFalse(texts.intersection(t for t, _ in lab.DEMOS))
        self.assertFalse(texts.intersection(t for _, t, _ in OLD))

    def test_balanced_orders(self):
        jobs = list(lab.schedule(MODEL))
        self.assertEqual(len(jobs), 54)
        for label in lab.CHOICES:
            orders = [tuple(k[-2:] for k, _ in jobs[i*3:i*3+3])
                      for i, (_, y) in enumerate(lab.CASES) if label == y]
            self.assertCountEqual(orders, itertools.permutations(lab.VARIANTS))

    def test_same_settings(self):
        for text, _ in lab.CASES:
            original = payload(MODEL, text)
            self.assertEqual(lab.request_body(MODEL, "V1", text), original)
            for v in lab.VARIANTS:
                body = lab.request_body(MODEL, v, text)
                self.assertEqual(body["messages"][-1], original["messages"][-1])
                self.assertEqual(body["options"], original["options"])
                self.assertEqual(len(body["messages"]), 8 if v == "V3" else 2)

    def test_invalid_output_counted(self):
        api = client()
        api.post.return_value.json.return_value["message"]["content"] = "unsure"
        self.assertEqual(lab.infer(api, {})["answer"], "invalid")

    def test_resume(self):
        api = client()
        reply = api.post.return_value
        api.post.side_effect = [reply, reply, requests.Timeout()]
        with self.assertRaises(requests.Timeout):
            lab.run(self.path, MODEL, api)
        self.assertEqual(len(json.loads(self.path.read_text())["results"]), 1)
        api = client()
        lab.run(self.path, MODEL, api)
        self.assertEqual(api.post.call_count, 54)  # 53 remaining and one warmup
        lab.run(self.path, MODEL, api)
        self.assertEqual(api.post.call_count, 54)

    def test_all_unknown_is_not_perfect(self):
        lab.report(lab.run(self.path, MODEL, client()))
        self.assertEqual(self.output.getvalue().count("correct=6/18 unknown_recall=6/6"), 3)

    def test_preserve_mismatched_file(self):
        before = '{"signature":"old"}'
        self.path.write_text(before)
        with self.assertRaises(ValueError):
            lab.run(self.path, MODEL, client())
        self.assertEqual(self.path.read_text(), before)

    def test_report_only(self):
        lab.report(lab.run(self.path, MODEL))
        self.assertIn("Incomplete: 0/54", self.output.getvalue())
        self.assertFalse(self.path.exists())
