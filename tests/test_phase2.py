import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import httpx2

import menu
import run
from evaluate import TARGETS, aggregate, compare, norm


def truth(case="clean"):
    return run.read(run.DATA / f"{case}.json")["expected"]


class Extraction(unittest.TestCase):
    def setUp(self):
        env = patch.dict(
            os.environ, {"GEMINI_API_KEY": "offline-placeholder"}, clear=True
        )
        env.start()
        self.addCleanup(env.stop)
        transport = patch.object(httpx2.Client, "send", autospec=True)
        self.send = transport.start()
        self.addCleanup(transport.stop)
        self.path = run.DATA / "clean.png"

    def respond(self, code, body):
        self.send.side_effect = lambda client, request, **kw: httpx2.Response(
            code, json=body, request=request
        )

    def test_sdk(self):
        self.respond(
            200,
            {"candidates": [{"content": {"parts": [{"text": json.dumps(truth())}]}}]},
        )
        self.assertEqual(menu.extract(self.path).model_dump(), truth())
        self.send.assert_called_once()
        request = self.send.call_args.args[1]
        self.assertTrue(request.url.path.endswith(f"/{menu.MODEL}:generateContent"))
        data = json.loads(request.content)
        self.assertEqual(
            data["generationConfig"]["responseMimeType"], "application/json"
        )
        self.assertIn("responseJsonSchema", data["generationConfig"])
        self.assertIn("image/png", str(data["contents"]))

    def test_no_followup_on_continuation(self):
        partial = {
            "finishReason": "CONTINUATION",
            "continuationToken": "YWJj",
            "content": {"parts": [{"text": "{"}]},
        }
        self.send.side_effect = [
            httpx2.Response(200, json={"candidates": [partial]}),
            AssertionError("Unexpected follow-up request"),
        ]
        with self.assertRaisesRegex(menu.Failure, "Invalid Gemini"):
            menu.extract(self.path)
        self.send.assert_called_once()

    def test_credentials(self):
        os.environ.clear()
        with self.assertRaisesRegex(menu.Failure, "Missing GEMINI"):
            menu.extract(self.path)
        self.send.assert_not_called()

    def test_missing_image(self):
        with self.assertRaisesRegex(menu.Failure, "Missing image"):
            menu.extract(run.DATA / "absent.jpg")

    def test_invalid_image(self):
        with self.assertRaisesRegex(menu.Failure, "Invalid"):
            menu.extract(run.DATA / "clean.json")

    def test_api_errors_and_no_retries(self):
        for code, msg in [
            (401, "authentication"),
            (403, "permission_denied"),
            (429, "quota"),
            (500, "API request"),
        ]:
            with self.subTest(code=code):
                self.respond(
                    code, {"error": {"code": code, "message": "sensitive detail"}}
                )
                with self.assertRaisesRegex(menu.Failure, msg) as error:
                    menu.extract(self.path)
                self.assertNotIn("sensitive", str(error.exception))
        self.assertEqual(self.send.call_count, 4)

    def test_invalid_key_marker_preserves_http_status(self):
        self.respond(
            400, {"error": {"code": 400, "message": "API_KEY_INVALID private"}}
        )
        with self.assertRaises(menu.ApiFailure) as caught:
            menu.extract(self.path)
        self.assertEqual(
            str(caught.exception),
            "Gemini API request failed (HTTP 400, authentication)",
        )

    def test_api_status_is_sanitized(self):
        for code, category in [
            (400, "bad_request"),
            (503, "service_unavailable"),
            (504, "gateway_timeout"),
            (499, "client_error"),
        ]:
            with self.subTest(code=code):
                self.respond(
                    code,
                    {
                        "error": {
                            "code": 429,
                            "status": "private",
                            "message": "private URL and credentials",
                        }
                    },
                )
                with self.assertRaises(menu.ApiFailure) as caught:
                    menu.extract(self.path)
                self.assertEqual(caught.exception.http_status, code)
                self.assertEqual(caught.exception.category, category)
                self.assertNotIn("private", str(caught.exception))
        self.assertEqual(self.send.call_count, 4)

    def test_invalid_response(self):
        self.respond(200, {"candidates": []})
        with self.assertRaisesRegex(menu.Failure, "Invalid Gemini"):
            menu.extract(self.path)

    def test_fixtures(self):
        for case in run.DATA.glob("*.json"):
            path = case.with_suffix(".jpg" if case.stem == "photo" else ".png")
            self.assertIn(
                menu.image_part(path).inline_data.mime_type, ["image/jpeg", "image/png"]
            )
            menu.Menu.model_validate(truth(case.stem))


class Metrics(unittest.TestCase):
    def setUp(self):
        self.expected = truth()
        self.actual = deepcopy(self.expected)
        self.rows = self.actual["meals"]

    def result(self, **changes):
        return compare("clean", self.expected, self.actual, TARGETS | changes)

    def test_schema(self):
        for fields in [
            dict(status="unknown"),
            dict(text=""),
            dict(day="Sonntag"),
            dict(extra=True),
            dict(ingredients="Reis"),
        ]:
            self.rows[0] = self.expected["meals"][0] | fields
            self.assertEqual(self.result()["metrics"]["schema"]["value"], 0)

    def test_normalization(self):
        self.assertEqual(norm("  KÄSE,\n & Brot! "), norm("Käse Brot"))

    def test_missing(self):
        self.rows.pop()
        result = self.result()
        for key in ["exact", "weekday", "complete"]:
            self.assertEqual(result["metrics"][key]["value"], 0.8)
        self.assertFalse(result["automated_pass"])

    def test_duplicate(self):
        self.rows.append(self.rows[0])
        self.assertIn("duplicate weekday", str(self.result()["discrepancies"]))
        self.assertEqual(self.result()["metrics"]["weekday"]["hits"], 4)

    def test_unexpected(self):
        self.rows.append(dict(day="Samstag"))
        self.assertIn("unexpected entry", str(self.result()["manual_review"]))
        self.assertFalse(self.result()["automated_pass"])

    def test_swapped(self):
        self.rows[0]["day"], self.rows[1]["day"] = (
            self.rows[1]["day"],
            self.rows[0]["day"],
        )
        self.assertIn("wrong weekday", str(self.result()["discrepancies"]))
        self.assertEqual(self.result()["metrics"]["exact"]["hits"], 3)

    def test_partial_text(self):
        self.rows[0]["text"] = "Reis"
        self.assertEqual(self.result()["metrics"]["complete"]["hits"], 4)

    def test_threshold_and_review(self):
        self.rows[0]["text"] += " und Salz"
        self.assertFalse(self.result()["automated_pass"])
        self.assertTrue(self.result(exact=0.8)["automated_pass"])
        self.assertTrue(self.result()["manual_review"])
        self.assertIsNone(self.result()["confirmed_hallucinations"])

    def test_ingredient(self):
        self.rows[0]["ingredients"].append("Öl")
        self.assertTrue(self.result()["manual_review"])

    def test_uncertainty(self):
        ref = truth("partial")
        actual = deepcopy(ref)
        actual["meals"][1]["text"] = "Gnocchi mit Pilzen"
        case = compare("partial", ref, actual)
        self.assertEqual(case["metrics"]["uncertainty"]["value"], 0.5)
        self.assertFalse(case["automated_pass"])
        self.assertIn("unexpected meal", str(case["manual_review"]))
        combined = aggregate([case, self.result()])
        self.assertEqual(combined["metrics"]["exact"]["total"], 8)
        self.assertEqual(combined["metrics"]["uncertainty"]["total"], 2)


class Pipeline(unittest.TestCase):
    def simulate(self, failure=None):
        def fake(path):
            if path.stem == "clean" and failure:
                return failure()
            return json.dumps(truth(path.stem))

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(menu, "infer", side_effect=fake) as mock,
            patch.object(run.time, "sleep") as sleep,
            redirect_stdout(io.StringIO()),
        ):
            out = Path(tmp) / "run"
            run.collect(out)
            if not failure:
                self.assertEqual([c.args for c in sleep.call_args_list], [(61,)] * 3)
            code = run.score(out)
            self.assertEqual(mock.call_count, 4)
            self.assertTrue((out / "summary.md").exists())
            return code, run.read(out / "report.json"), (out / "report.md").read_text()

    def test_two_api_failures_with_safe_diagnostics(self):
        def fake(path):
            if path.stem in ("clean", "partial"):
                raise menu.ApiFailure(503)
            return json.dumps(truth(path.stem))

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(menu, "infer", side_effect=fake) as mock,
            patch.object(run.time, "sleep") as sleep,
            redirect_stdout(io.StringIO()) as log,
        ):
            out = Path(tmp) / "run"
            run.collect(out)
            self.assertEqual(run.score(out), 2)
            self.assertEqual(mock.call_count, 6)
            self.assertEqual([c.args for c in sleep.call_args_list], [(61,)] * 5)
            report = run.read(out / "report.json")
            self.assertIsNone(report["overall"]["automated_pass"])
            self.assertEqual(report["overall"]["metrics"]["uncertainty"]["total"], 0)
            for name in ("run.json", "report.json"):
                failures = [c for c in run.read(out / name)["cases"] if "error" in c]
                self.assertEqual([c["id"] for c in failures], ["clean", "partial"])
                for case in failures:
                    self.assertEqual(case["http_status"], 503)
                    self.assertEqual(case["category"], "service_unavailable")
                    self.assertIn(case["id"] + " " + case["error"], log.getvalue())
                    self.assertIn(
                        case["id"] + ": " + case["error"],
                        (out / "summary.md").read_text(),
                    )

    def test_reports(self):
        code, data, text = self.simulate()
        self.assertEqual(code, 0)
        self.assertEqual(data["overall"]["metrics"]["exact"]["hits"], 18)
        self.assertIn("PASS", text)
        self.assertEqual(data["cases"][0]["actual"], truth())

    def test_quality_failure(self):
        code, data, text = self.simulate(lambda: "not json")
        self.assertEqual(code, 3)
        self.assertIn("invalid schema", text)
        self.assertEqual(data["execution"], "OK")

    def test_api_failure(self):
        def fail():
            raise menu.Failure("API rate or quota limit")

        code, data, text = self.simulate(fail)
        self.assertEqual(code, 2)
        self.assertIn("INCOMPLETE", text)
        self.assertIsNone(data["overall"]["automated_pass"])
