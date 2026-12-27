"""Measure answer-level precision and recall of offline citation report checks."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from shoin.citation import make_report

FIXTURES = Path(__file__).resolve().parents[1] / "docs" / "citation-fixtures"
CHECKS = (
    "confirmed", "misattributed", "quote_mismatch", "numeric_mismatch",
    "unit_mismatch", "negation_mismatch", "uncited_supported",
    "uncited_unsupported", "self_contradiction",
)


def main() -> None:
    suites = {
        "cases": CHECKS, "numeric": ("numeric_mismatch",), "units": ("unit_mismatch",),
        "contradictions": ("self_contradiction",), "grounding": ("confirmed",),
        "rounding": ("numeric_mismatch",), "paraphrase-transfer": ("confirmed",),
        "nominalization": ("confirmed",),
        "contradiction-transfer": ("self_contradiction",),
        "converted-rounding": ("numeric_mismatch", "unit_mismatch"),
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=tuple(suites), default="cases")
    parser.add_argument("--fingerprints", action="store_true", help="hash complete citation reports")
    args = parser.parse_args()
    cases = json.loads((FIXTURES / f"{args.suite}.json").read_text(encoding="utf-8"))
    sources = {path.stem: path.read_text(encoding="utf-8") for path in FIXTURES.glob("*.txt")}
    checks = suites[args.suite]
    counts = {check: [0, 0, 0] for check in checks}
    digest = hashlib.sha256()
    for label, names, answer, expected_labels, *prior in cases:
        expected = set(expected_labels)
        per_citation = checks == ("confirmed",)
        valid_labels = set(range(1, len(names) + 1)) if per_citation else counts.keys()
        if not expected <= valid_labels:
            raise ValueError(f"{label}: invalid labels {expected - valid_labels}")
        report = make_report(
            answer, names, source_bodies=[sources[name] for name in names],
            history=prior[0] if prior else "",
        )
        if args.fingerprints:
            digest.update(json.dumps([label, report], sort_keys=True, ensure_ascii=False).encode())
        if per_citation:
            confirmed = set(report.get("confirmed", []))
            for idx, outcomes in enumerate((expected & confirmed, confirmed - expected,
                                            expected - confirmed)):
                counts["confirmed"][idx] += len(outcomes)
            if expected != confirmed:
                print(f"{label}: unexpected={sorted(confirmed - expected)} "
                      f"missed={sorted(expected - confirmed)}")
            continue
        actual = {check for check in checks if report.get(check)}
        if "uncited_unsupported" in counts and (
            set(report.get("uncited", [])) - set(report.get("uncited_supported", []))
        ):
            actual.add("uncited_unsupported")
        for idx, outcomes in enumerate((expected & actual, actual - expected, expected - actual)):
            for check in outcomes:
                counts[check][idx] += 1
        if expected != actual:
            print(f"{label}: unexpected={sorted(actual - expected)} missed={sorted(expected - actual)}")
    print(f"answers={len(cases)}")
    if args.fingerprints:
        print(f"citation-report SHA256: {digest.hexdigest()}")
    for check, (tp, fp, fn) in counts.items():
        precision = f"{tp / (tp + fp):.4f}" if tp + fp else "n/a"
        recall = f"{tp / (tp + fn):.4f}" if tp + fn else "n/a"
        print(f"{check:20} TP={tp:2} FP={fp:2} FN={fn:2} precision={precision:6} recall={recall}")


if __name__ == "__main__":
    main()
