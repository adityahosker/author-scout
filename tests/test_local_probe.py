import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock

from src.local_probe import URL, metrics, parse, payload, run


def reply(value):
    return {"done": True, "message": {"content": '{"decision":"' + value + '"}'}}


class TestLocalProbe(unittest.TestCase):
    def test_local_models_only(self):
        for model in ("fake:cloud", "", None):
            with self.assertRaises(ValueError):
                payload(model, "test")

    def test_bad_json_or_extra_key(self):
        for content in ('{}', 'null', 'no', '{"decision":"yes"}',
                        '{"decision":"confirmed","other":1}'):
            with self.assertRaises(ValueError):
                parse({"done": True, "message": {"content": content}})

    def test_partial_or_truncated(self):
        for change in ({"done": False}, {"done_reason": "length"}, {"message": None}):
            with self.assertRaises(ValueError):
                parse({**reply("unknown"), **change})

    def test_units_and_missing_metrics(self):
        self.assertIsNone(metrics({}, 3)["generation_tokens_s"])
        self.assertIsNone(metrics({"eval_count": 3, "eval_duration": 0}, 1)["generation_tokens_s"])
        m = metrics({"eval_count": 10, "eval_duration": 2000000000, "load_duration": 500000000}, 3)
        self.assertEqual((m["generation_tokens_s"], m["load_s"]), (5, 0.5))

    def test_http_error_stops(self):
        client = Mock()
        client.post.return_value.status_code = 404
        client.post.return_value.text = "missing model"
        with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, "404"):
            run("qwen3:1.7b", client)
        self.assertEqual(client.post.call_count, 1)

    def test_repeated_case_counted_once(self):
        client = Mock()
        client.post.return_value.status_code = 200
        client.post.return_value.json.side_effect = [
            reply(v) for v in ("confirmed", "unknown", "contradicted", "unknown")]
        out = io.StringIO()
        with redirect_stdout(out):
            run("qwen3:1.7b", client)
        self.assertIn("agrees: False", out.getvalue())
        self.assertIn("matched: 3/3", out.getvalue())
        calls = client.post.call_args_list
        self.assertEqual(calls[0], calls[1])
        for call in calls:
            self.assertEqual(call.args[0], URL)
            self.assertFalse(call.kwargs["allow_redirects"])
            self.assertFalse(call.kwargs["json"]["stream"])
