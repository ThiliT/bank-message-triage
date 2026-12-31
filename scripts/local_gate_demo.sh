#!/usr/bin/env bash
# Show the gate accepting a good model and rejecting a deliberately bad one, locally.
set -euo pipefail
cd "$(dirname "$0")/.."
python="${PYTHON:-python}"
mkdir -p artifacts/bad

run() { # name, training data, output directory
  echo "=== $1 ==="
  TRAIN_DATA="$2" MODEL_DIR="$3" MODEL_VERSION="$1" "$python" model/train.py
  tar -czf "$3/model.tar.gz" -C "$3" classifier.joblib model-version.txt
  "$python" model/evaluate.py --model "$3/model.tar.gz" --data data/test.csv --report "$3/evaluation.json" >/dev/null
}

run good-candidate data/train.csv artifacts
"$python" pipeline/check_gate.py artifacts/evaluation.json

# The bad candidate sees only 60 training rows, as if an upstream export had been truncated.
"$python" - <<'PY'
import csv, random
rows = list(csv.DictReader(open("data/train.csv", newline="", encoding="utf-8")))
random.seed(1)
with open("artifacts/bad/train.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, ["text", "team"]); w.writeheader(); w.writerows(random.sample(rows, 60))
PY
run truncated-data-candidate artifacts/bad/train.csv artifacts/bad
status=0
"$python" pipeline/check_gate.py artifacts/bad/evaluation.json || status=$?
[[ "$status" == 3 ]] || { echo "Expected the bad candidate to be rejected" >&2; exit 1; }
echo "Bad candidate rejected as expected."
