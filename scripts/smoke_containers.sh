#!/usr/bin/env bash
# Train, evaluate, gate and serve inside the real containers, laid out as SageMaker does.
set -euo pipefail
cd "$(dirname "$0")/.."
work="$PWD/artifacts/smoke"; mkdir -p "$work/model" "$work/report"
name="triage-smoke-$$"
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT
docker build -q --platform linux/amd64 --target training -t triage-train .
docker build -q --platform linux/amd64 --target serving -t triage-serve .
run=(docker run --rm --platform linux/amd64 --network none)
"${run[@]}" -v "$PWD/data:/opt/ml/input/data/train:ro" -v "$work/model:/opt/ml/model" -e MODEL_VERSION=smoke triage-train
tar -czf "$work/model.tar.gz" -C "$work/model" classifier.joblib model-version.txt
"${run[@]}" -v "$work:/in:ro" -v "$PWD/data:/data:ro" -v "$work/report:/out" --entrypoint python triage-train \
  /opt/program/evaluate.py --model /in/model.tar.gz --data /data/test.csv --report /out/evaluation.json >/dev/null
"${PYTHON:-python3}" pipeline/check_gate.py "$work/report/evaluation.json"
docker run -d --platform linux/amd64 --name "$name" -p 127.0.0.1:18080:8080 -v "$work/model:/opt/ml/model:ro" triage-serve >/dev/null
for _ in $(seq 60); do curl -fsS http://127.0.0.1:18080/ping 2>/dev/null && break; sleep 0.5; done
answer=$(curl -fsS -H 'Content-Type: application/json' -d '{"message":"My card was stolen"}' http://127.0.0.1:18080/invocations)
echo "$answer"; grep -q '"team": "security"' <<<"$answer"
bad=$(curl -s -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:18080/invocations)
[[ "$bad" == 400 ]] && echo "Malformed input rejected with 400"
