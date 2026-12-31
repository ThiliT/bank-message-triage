"""Train the team classifier. Runs unchanged on a laptop and as a SageMaker training job."""

import csv
import os
from pathlib import Path

import joblib
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

ROOT = Path(__file__).resolve().parents[1]


def load(path):
    with Path(path).open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    return [row["text"] for row in rows], [row["team"] for row in rows]


def build():
    # Balanced weights stop the smaller security class being traded away for accuracy.
    return Pipeline([
        ("tfidf", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)),
        ("classifier", LogisticRegression(max_iter=1000, C=5, class_weight="balanced", random_state=42)),
    ])


def main():
    data = os.environ.get("TRAIN_DATA", ROOT / "data/train.csv")
    out = Path(os.environ.get("MODEL_DIR", ROOT / "artifacts"))
    version = os.environ.get("MODEL_VERSION", "local-dev")
    texts, labels = load(data)
    model = build().fit(texts, labels)
    out.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, out / "classifier.joblib")
    (out / "model-version.txt").write_text(version + "\n")
    print(f"Trained {version} on {len(texts)} messages, teams: {list(model.classes_)}")


if __name__ == "__main__":
    main()
