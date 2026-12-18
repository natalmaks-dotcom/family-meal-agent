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
    )
    pause = False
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
        if pause:
            time.sleep(CASE_PAUSE_SECONDS)
        pause = True
        try:
            raw = menu.infer(images[0])
        except menu.Failure as exc:
            entry["error"] = str(exc)
            if isinstance(exc, menu.ApiFailure):
                entry.update(http_status=exc.http_status, category=exc.category)
            elif not isinstance(exc, menu.RequestFailure):
                # Local image and credentials checks failed before any request.
                pause = False
            print(case, entry["error"], flush=True)
        else:
            try:
                result = menu.Menu.model_validate_json(raw)
            except menu.ValidationError:
                (out / f"{case}.invalid.txt").write_text(raw, encoding="utf8")
            else:
                save(out / f"{case}.json", result.model_dump())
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
        cases.append(compare(case, entry["expected"], actual))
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
