"""Collect responses once, then score saved responses offline."""

import argparse
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import menu
from evaluate import aggregate, compare, markdown

DATA = menu.ROOT / "dataset"
CASE_PAUSE_SECONDS = 61
MAX_ATTEMPTS = 8
RETRYABLE = {500, 502, 503, 504}


def save(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf8",
    )


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def commit():
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=menu.ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def collect(out):
    files = sorted(DATA.glob("*.json"))
    if not files:
        raise ValueError("No cases")
    out.mkdir(parents=True, exist_ok=False)
    meta = dict(
        run=uuid4().hex,
        utc=datetime.now(timezone.utc).isoformat(),
        model=menu.MODEL,
        prompt=menu.VERSION,
        commit=commit(),
        cases=[],
        attempt_count=0,
    )
    initial = []
    for path in files:
        case = path.stem
        truth = read(path)
        if truth["id"] != case:
            raise ValueError("Case identifier mismatch")
        expected = menu.Menu.model_validate(truth["expected"]).model_dump()
        images = [
            path.with_suffix(ext)
            for ext in (".png", ".jpg", ".jpeg")
            if path.with_suffix(ext).exists()
        ]
        if len(images) != 1:
            raise ValueError(f"Expected one image for {case}")
        entry = dict(id=case, expected=expected)
        meta["cases"].append(entry)
        initial.append((entry, images[0]))

    # Give every image its first chance before spending the remaining budget.
    retries = []
    pause = False
    for phase, batch in (("initial", initial), ("retry", retries)):
        for entry, image in batch:
            case = entry["id"]
            if meta["attempt_count"] >= MAX_ATTEMPTS:
                entry[phase] = {"outcome": "skipped_attempt_limit"}
                entry.setdefault("error", "Evaluation attempt limit reached")
                save(out / "run.json", meta)
                continue
            if pause:
                time.sleep(CASE_PAUSE_SECONDS)
            pause = True
            meta["attempt_count"] += 1
            try:
                raw = menu.infer(image)
            except menu.Failure as exc:
                failure = {"error": str(exc)}
                if isinstance(exc, menu.ApiFailure):
                    failure.update(http_status=exc.http_status, category=exc.category)
                    if phase == "initial" and exc.http_status in RETRYABLE:
                        retries.append((entry, image))
                elif not isinstance(exc, menu.RequestFailure):
                    # Local checks failed before sending a request.
                    pause = False
                    meta["attempt_count"] -= 1
                entry[phase] = dict(outcome="failed", **failure)
                print(phase, case, failure["error"], flush=True)
            else:
                failure = {}
                try:
                    result = menu.Menu.model_validate_json(raw)
                except menu.ValidationError:
                    (out / f"{case}.invalid.txt").write_text(raw, encoding="utf8")
                    entry[phase] = {"outcome": "invalid_response"}
                else:
                    save(out / f"{case}.json", result.model_dump())
                    entry[phase] = {"outcome": "success"}
                if phase == "retry":
                    print(phase, case, entry[phase]["outcome"], flush=True)

            # Only the final failure affects scoring. Keep both attempt records.
            for field in ("error", "http_status", "category"):
                entry.pop(field, None)
            entry.update(failure)
            save(out / "run.json", meta)


def reject_constant(value):
    raise ValueError("Non-standard JSON")


def score(out):
    report = read(out / "run.json")
    cases = []
    for entry in report["cases"]:
        if "error" in entry:
            cases.append(entry)
            continue
        case = entry["id"]
        invalid = out / f"{case}.invalid.txt"
        if invalid.exists():
            raw = invalid.read_text(encoding="utf8")
            try:
                actual = json.loads(raw, parse_constant=reject_constant)
            except ValueError:
                actual = raw
        else:
            actual = read(out / f"{case}.json")
        result = compare(case, entry["expected"], actual)
        for phase in ("initial", "retry"):
            if phase in entry:
                result[phase] = entry[phase]
        cases.append(result)
    execution = "API or input failure" if any("error" in c for c in cases) else "OK"
    report.update(
        cases=cases,
        overall=aggregate(cases),
        execution=execution,
        manual_review=[
            dict(case=c["id"], **item)
            for c in cases
            for item in c.get("manual_review", [])
        ],
    )
    save(out / "report.json", report)
    for name in ("report", "summary"):
        (out / f"{name}.md").write_text(
            markdown(report, brief=name == "summary"), encoding="utf8"
        )
    print(markdown(report, brief=True))
    if execution != "OK":
        return 2
    return 0 if report["overall"]["automated_pass"] else 3


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=["collect", "score"])
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    raise SystemExit((collect if args.step == "collect" else score)(args.directory))
