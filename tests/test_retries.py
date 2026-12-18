import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import menu
import run


class RetryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / "results"
        self.expected = run.read(run.DATA / "clean.json")["expected"]
        self.ok = json.dumps(self.expected)

    def simulate(self, responses):
        events = []

        def infer(path):
            events.append(path.stem)
            response = next(responses)
            if isinstance(response, int):
                raise menu.ApiFailure(response)
            if isinstance(response, Exception):
                raise response
            return response

        responses = iter(responses)
        with (
            patch.object(menu, "infer", side_effect=infer),
            patch.object(run.time, "sleep", side_effect=events.append),
            redirect_stdout(io.StringIO()),
        ):
            run.collect(self.out)
            code = run.score(self.out)
        report = run.read(self.out / "report.json")
        self.assertEqual(events[1::2], [61] * (len(events) // 2))
        self.assertEqual(report["attempt_count"], len(events[::2]))
        return code, report, events[::2]

    def test_recover_all_transient_codes(self):
        names = ["clean", "columns", "partial", "photo"]
        answers = [
            json.dumps(run.read(run.DATA / f"{n}.json")["expected"]) for n in names
        ]
        codes = [500, 502, 503, 504]
        code, report, calls = self.simulate(codes + answers)
        self.assertEqual(calls, names * 2)
        self.assertEqual(code, 0)
        self.assertEqual(report["overall"]["metrics"]["schema"]["total"], 4)
        for data in (report, run.read(self.out / "run.json")):
            for case, status in zip(data["cases"], codes, strict=True):
                self.assertEqual(case["initial"]["http_status"], status)
                self.assertEqual(case["retry"]["outcome"], "success")
                self.assertNotIn("error", case)
        self.assertIn("retry: success", (self.out / "summary.md").read_text())

    def test_preserve_success_and_keep_distinct_failures(self):
        code, report, calls = self.simulate([self.ok, 503, 403, 429, 502])
        self.assertEqual(calls, ["clean", "columns", "partial", "photo", "columns"])
        self.assertEqual(code, 2)
        self.assertEqual(run.read(self.out / "clean.json"), self.expected)
        case = report["cases"][1]
        self.assertEqual(case["initial"]["http_status"], 503)
        self.assertEqual(case["retry"]["http_status"], 502)
        self.assertEqual(case["http_status"], 502)

    def test_no_retry_for_other_failures(self):
        code, _, calls = self.simulate(
            [501, 400, menu.RequestFailure("timeout"), "invalid"]
        )
        self.assertEqual(code, 2)
        self.assertEqual(len(calls), 4)

    def test_invalid_retry_is_quality_failure(self):
        code, report, calls = self.simulate([503, self.ok, self.ok, self.ok, "invalid"])
        self.assertEqual(code, 3)
        self.assertEqual(len(calls), 5)
        self.assertEqual(report["cases"][0]["retry"]["outcome"], "invalid_response")
        self.assertEqual(report["overall"]["metrics"]["schema"]["hits"], 3)

    def test_larger_dataset_cannot_exceed_budget(self):
        data = self.out.parent / "dataset"
        data.mkdir()
        for i in range(6):
            run.save(data / f"{i}.json", dict(id=str(i), expected=self.expected))
            (data / f"{i}.png").touch()
        with patch.object(run, "DATA", data):
            code, report, calls = self.simulate([503] * 12)
        self.assertEqual(calls, list("01234501"))
        self.assertEqual(code, 2)
        self.assertEqual(
            report["cases"][2]["retry"]["outcome"], "skipped_attempt_limit"
        )
