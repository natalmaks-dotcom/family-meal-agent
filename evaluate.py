"""Offline comparison. No network calls or credentials required."""

import json
import re
import unicodedata
from collections import Counter, defaultdict
from html import escape

from pydantic import ValidationError

from menu import ROOT, Menu

TARGETS = json.loads((ROOT / "thresholds.json").read_text())
METRICS = ("weekday", "exact", "complete", "schema", "uncertainty")


def norm(value):
    if not isinstance(value, str):
        return ""
    return " ".join(
        re.sub(r"[\W_]+", " ", unicodedata.normalize("NFC", value).casefold()).split()
    )


def summary(counts, targets, executed=True):
    metrics = {}
    for name, (hits, total) in counts.items():
        score = hits / total if total else None
        metrics[name] = dict(
            hits=hits,
            total=total,
            value=score,
            target=targets[name],
            passed=score >= targets[name] if total else None,
        )
    passed = all(m["passed"] is not False for m in metrics.values())
    return dict(
        metrics=metrics,
        automated_pass=passed if executed else None,
        confirmed_hallucinations=None,
        manual_limit=targets["max_confirmed_hallucinations"],
    )


def compare(case, expected, actual, targets=TARGETS):
    truth = Menu.model_validate(expected).meals
    issues = []
    review = []

    def issue(kind, day, want, got, manual=False):
        item = dict(kind=kind, day=day, expected=want, actual=got)
        issues.append(item)
        if manual:
            review.append(item)

    try:
        Menu.model_validate(actual)
        valid = True
    except ValidationError as exc:
        valid = False
        issue("invalid schema", None, "valid menu", [e["type"] for e in exc.errors()])

    groups = defaultdict(list)
    rows = actual.get("meals") if isinstance(actual, dict) else None
    days = {m.day for m in truth}
    for row in rows if isinstance(rows, list) else []:
        day = row.get("day") if isinstance(row, dict) else None
        if not isinstance(day, str) or day not in days:
            issue("unexpected entry", day, None, row, True)
        else:
            groups[day].append(row)

    counts = {name: [0, 0] for name in METRICS}
    counts["schema"] = [int(valid), 1]

    def mark(name, ok):
        counts[name][0] += int(ok)
        counts[name][1] += 1

    for meal in truth:
        day = meal.day
        entries = groups[day]
        unique = len(entries) == 1
        mark("weekday", unique)
        if not unique:
            issue(
                "duplicate weekday" if entries else "missing weekday",
                day,
                meal.model_dump(),
                entries,
                True,
            )
        row = entries[0] if unique else {}
        want, got = norm(meal.text), norm(row.get("text"))
        if want:
            mark("exact", want == got)
            mark("complete", Counter(want.split()) <= Counter(got.split()))
        if meal.status != "readable":
            mark(
                "uncertainty",
                row.get("status") == meal.status
                and want == got
                and (bool(want) or row.get("ingredients") == [])
                and isinstance(row.get("text"), str),
            )
        if not unique:
            continue
        if row.get("status") != meal.status:
            issue("status", day, meal.status, row.get("status"), True)
        if want != got:
            kind = (
                "missing meal"
                if not got
                else "unexpected meal"
                if not want
                else "wording or content"
            )
            if got and any(
                norm(other.text) == got for other in truth if other.day != day
            ):
                kind = "possible wrong weekday"
            issue(kind, day, meal.text, row.get("text"), bool(got))
        ingredients = row.get("ingredients")
        if not isinstance(ingredients, list) or sorted(
            map(norm, ingredients)
        ) != sorted(map(norm, meal.ingredients)):
            issue(
                "check missing or unsupported ingredients",
                day,
                meal.ingredients,
                ingredients,
                True,
            )
    return dict(
        id=case,
        expected=expected,
        actual=actual,
        discrepancies=issues,
        manual_review=review,
        **summary(counts, targets),
    )


def aggregate(cases, targets=TARGETS):
    counts = {
        k: [
            sum(c["metrics"][k][field] for c in cases if "metrics" in c)
            for field in ("hits", "total")
        ]
        for k in METRICS
    }
    return summary(counts, targets, bool(cases) and all("metrics" in c for c in cases))


def status(item):
    return {True: "PASS", False: "FAIL", None: "INCOMPLETE"}[item["automated_pass"]]


def table(item):
    lines = [
        "Metric | Correct / eligible | Score | Minimum | Result",
        "---|---|---|---|---",
    ]
    for name, m in item["metrics"].items():
        value = "—" if m["value"] is None else f"{m['value']:.2%}"
        result = {True: "PASS", False: "FAIL", None: "N/A"}[m["passed"]]
        lines.append(
            f"{name} | {m['hits']}/{m['total']} | {value} | {m['target']:.2%} | {result}"
        )
    return lines


def markdown(report, brief=False):
    overall = report["overall"]
    lines = [
        "# Kindergarten menu evaluation",
        f"Run {report['run']} · {report['utc']} · {report['model']} · {report['prompt']} · {report['commit']}",
        "",
        f"Execution: {report['execution']} · Automated quality: {status(overall)}",
        "",
        f"Manual review required: {len(report['manual_review'])} flagged differences. Confirmed hallucinations unassessed (maximum {overall['manual_limit']}). Check all meals against images.",
        "",
        "Scores cover returned responses only.",
        "",
        *table(overall),
    ]
    if "attempt_count" in report:
        lines.extend(["", f"Inference attempts: {report['attempt_count']}"])
        for case in report["cases"]:
            if "retry" in case:
                retry = case["retry"]
                lines.append(
                    f"- {case['id']} initial: {case['initial']['error']} · "
                    f"retry: {retry.get('error', retry['outcome'])}"
                )
    if brief:
        for case in report["cases"]:
            if "error" in case:
                lines.extend(["", f"- {case['id']}: {case['error']}"])
    if not brief:
        for case in report["cases"]:
            lines += ["", f"## {case['id']}"]
            if "error" in case:
                lines += ["", case["error"]]
                continue
            lines += ["", status(case), "", *table(case), ""]
            for item in case["discrepancies"]:
                tag = "Manual review" if item in case["manual_review"] else "Detected"
                detail = json.dumps(item, ensure_ascii=False)
                lines.append(f"- {tag} <code>{escape(detail)}</code>")
    return "\n".join(lines) + "\n"
