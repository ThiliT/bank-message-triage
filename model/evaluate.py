"""Score a packaged model on the held-out test split and write evaluation.json."""

import argparse
import csv
import json
from pathlib import Path
import tarfile
import tempfile

import joblib
from sklearn.metrics import classification_report


def evaluate(model, version, texts, labels):
    report = classification_report(labels, model.predict(texts), output_dict=True, zero_division=0)
    recall = {team: report[team]["recall"] for team in sorted(set(labels))}
    return {
        "modelVersion": version,
        "test_count": len(labels),
        "metrics": {
            "macro_f1": report["macro avg"]["f1-score"],
            "security_recall": recall["security"],
            "worst_team_recall": min(recall.values()),
        },
        "recall_by_team": recall,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True, help="model.tar.gz")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as directory:
        with tarfile.open(args.model, "r:gz") as archive:
            archive.extractall(directory, filter="data")
        model = joblib.load(Path(directory) / "classifier.joblib")
        version = (Path(directory) / "model-version.txt").read_text().strip()
    with args.data.open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    result = evaluate(model, version, [r["text"] for r in rows], [r["team"] for r in rows])
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
