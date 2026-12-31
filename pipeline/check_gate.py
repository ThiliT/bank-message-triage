"""Apply the pipeline's own gate conditions to an evaluation report, without AWS.

This walks the Condition step that SageMaker receives, so the local failure test
exercises the deployed rules rather than a second copy of them.
Exit code 0 means the candidate would be registered, 3 means rejected.
"""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline.definition import build  # noqa: E402


def decide(definition, report):
    defaults = {p["Name"]: p["DefaultValue"] for p in definition["Parameters"]}
    gate = next(s for s in definition["Steps"] if s["Type"] == "Condition")["Arguments"]
    checks = []
    for condition in gate["Conditions"]:
        if condition["Type"] != "GreaterThanOrEqualTo":
            raise ValueError(f"Unsupported condition {condition['Type']}")
        path = condition["LeftValue"]["Std:JsonGet"]["Path"]
        value = report
        for key in path.split("."):
            value = value[key]
        minimum = defaults[condition["RightValue"]["Get"].removeprefix("Parameters.")]
        checks.append((path, value, minimum, value >= minimum))
    passed = all(check[3] for check in checks)
    next_step = gate["IfSteps" if passed else "ElseSteps"][0]
    return passed, next_step["Name"], checks


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python pipeline/check_gate.py EVALUATION_JSON")
    definition = build(*["local"] * 8)
    passed, step, checks = decide(definition, json.loads(Path(sys.argv[1]).read_text()))
    for path, value, minimum, ok in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {path:28} {value:.3f}  (minimum {minimum:.2f})")
    print(f"Next pipeline step: {step}")
    raise SystemExit(0 if passed else 3)


if __name__ == "__main__":
    main()
