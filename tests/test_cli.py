import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from hotpart.cli import EXIT_CLEAN, EXIT_FINDINGS, EXIT_INPUT_ERROR, main

HERE = Path(__file__).resolve().parent.parent
SAMPLE = str(HERE / "samples" / "keyspace.json")


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


def clean_keyspace():
    handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump(
        {
            "growth_pct_per_month": 0.5,
            "horizon_months": 6,
            "tables": [
                {
                    "name": "t",
                    "partitions": [
                        {"id": "p0", "keys": 100, "capacity": 10000},
                        {"id": "p1", "keys": 100, "capacity": 10000},
                    ],
                }
            ],
        },
        handle,
    )
    handle.close()
    return handle.name


class SampleRunTests(unittest.TestCase):
    def test_the_sample_exits_two_on_high(self):
        code, out, _ = run(SAMPLE, "--fail-on", "high")
        self.assertEqual(code, EXIT_FINDINGS)
        self.assertIn("HPT001", out)

    def test_the_sample_exits_zero_without_a_gate(self):
        code, out, _ = run(SAMPLE)
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn("6 finding(s)", out)

    def test_the_table_names_the_growth_factor(self):
        _, out, _ = run(SAMPLE)
        self.assertIn("1.42 times its size now", out)

    def test_the_table_shows_the_rebalance(self):
        _, out, _ = run(SAMPLE)
        self.assertIn("rebalancing 7 move(s)", out)

    def test_json_output_parses(self):
        _, out, _ = run(SAMPLE, "--json")
        payload = json.loads(out)
        self.assertEqual(payload["counts"]["high"], 4)
        self.assertEqual(payload["tables"][0]["table"], "orders")

    def test_a_clean_keyspace_exits_zero_with_a_gate(self):
        code, out, _ = run(clean_keyspace(), "--fail-on", "low")
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn("no findings", out)


class ErrorTests(unittest.TestCase):
    def test_a_missing_file_exits_one(self):
        code, _, err = run("/tmp/definitely-not-here-keyspace.json")
        self.assertEqual(code, EXIT_INPUT_ERROR)
        self.assertIn("error:", err)

    def test_invalid_json_exits_one(self):
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        handle.write("{not json")
        handle.close()
        code, _, err = run(handle.name)
        self.assertEqual(code, EXIT_INPUT_ERROR)
        self.assertIn("not valid JSON", err)


if __name__ == "__main__":
    unittest.main()
