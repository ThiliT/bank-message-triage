# Bank message triage

A small AWS prototype for a digital bank's support team. A custom model on SageMaker routes each customer message to one of five teams. A foundation model on Bedrock writes a summary and draft reply, which an agent reviews before anything is sent.

[Architecture](docs/architecture.md) · [Decision note](docs/decision-note.md) · [Reused code](NOTICE.md) · [Evidence](docs/evidence) · [Demo video](https://drive.google.com/file/d/1LRioYiXoCwqQbYl8ZsBBm1Ml7aRtKPAW/view)

| Folder | Contents |
|---|---|
| `model/` | Training, evaluation and the model server |
| `pipeline/` | SageMaker pipeline definition and local gate check |
| `app/` | Masking, guardrail and model calls, output validation, triage flow |
| `infra/` | CloudFormation templates |
| `scripts/` | Data preparation, cloud commands, release and verification |
| `config/` | Gate limits and the intent-to-team mapping |
| `data/`, `events/` | Public training data, and synthetic test messages with invented PII |

## Run locally (no AWS account)

Needs Python 3.12 or later. Docker is needed only for the last command.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q                 # tests
bash scripts/local_gate_demo.sh     # good model accepted, bad model rejected
bash scripts/smoke_containers.sh    # train, evaluate and serve in the real containers
```

To try the application, start the model server, then use a second terminal:

```bash
python model/serve.py serve --bind 127.0.0.1 --model-dir artifacts
python -m app.triage events/stolen_card_pii.json --local-url http://127.0.0.1:8080/invocations
```

Without AWS credentials the message is routed, and the draft falls back to the safe template.

## Run on AWS

You need Docker running, AWS CLI 2.32 or later, and an AWS account with SageMaker and Bedrock. The scripts default to `ap-south-1` (Mumbai) and the `apac.amazon.nova-lite-v1:0` model profile. For another Region, set `AWS_REGION` and `BEDROCK_MODEL_ID`.

```bash
aws configure set region ap-south-1 --profile bank-triage
aws login --profile bank-triage          # opens the browser
export AWS_PROFILE=bank-triage AWS_REGION=ap-south-1
python scripts/cloud.py preflight        # checks quotas and model access, creates nothing
```

If the training quota for `ml.m5.large` is 0, choose a type you do have, for example `export TRAINING_INSTANCE=ml.g5.xlarge`.

```bash
python scripts/cloud.py setup            # storage, registry, roles, guardrail
python scripts/cloud.py train v1         # run the pipeline and wait for it
python scripts/cloud.py releases         # list versions and ARNs
python scripts/cloud.py approve ARN --reason "Metrics reviewed"
```

Connect GitHub once. The command prints three values to add as repository **variables**:

```bash
python scripts/cloud.py github "repo:OWNER@OWNER_ID/NAME@REPO_ID:ref:refs/heads/main"
```

Both IDs are at `https://api.github.com/repos/OWNER/NAME` (`owner.id` and `id`). Repositories created before 15 July 2026 use `repo:OWNER/NAME:ref:refs/heads/main` instead.

Deploy from GitHub: **Actions > Deploy approved model > Run workflow**, and paste the approved ARN. Then:

```bash
eval "$(python scripts/cloud.py env)"
python scripts/release.py verify ARN
python -m app.triage events/payment.json
python -m app.triage events/payment.json --simulate-outage
python -m app.triage events/payment.json --replay-output events/unsafe_model_output.json
python scripts/cloud.py evidence
```

**Rollback:** run the same workflow with an earlier approved ARN.

## Cost and cleanup

Nothing here runs while idle: training and evaluation jobs stop by themselves, and the serverless endpoint charges per request. Small storage charges for images and files continue until you delete them. Once the evidence is saved:

```bash
python scripts/cloud.py destroy
```

Then check **Billing** a day later. The shared log groups `/aws/sagemaker/TrainingJobs` and `/aws/sagemaker/ProcessingJobs` can be deleted in CloudWatch.
