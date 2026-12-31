# Architecture

## Model build and release

```mermaid
flowchart LR
  data[Banking77 CSV] --> s3[(S3)]
  subgraph SMP[SageMaker Pipeline]
    train[Train] --> eval[Evaluate on<br/>held-out test set] --> gate{Quality gate}
    gate -- fail --> reject[Fail step<br/>nothing registered]
  end
  s3 --> train
  ecr[(ECR images<br/>pinned by digest)] --> train
  gate -- pass --> registry[(Model Registry<br/>PendingManualApproval)]
  registry --> person([Person reviews<br/>and approves])
  person --> gha[GitHub Actions<br/>deploy-approved]
  gha -- OIDC, short-lived role --> cfn[CloudFormation]
  cfn --> endpoint[SageMaker<br/>serverless endpoint]
  gha -. verifies version,<br/>smoke tests, 403 .-> endpoint
```

## One customer message

```mermaid
flowchart TD
  msg[Customer message] --> mask[Mask PII locally]
  mask --> ml[SageMaker endpoint<br/>SigV4 signed]
  ml -- score at least 0.60 --> queue[Team queue]
  ml -- low score or outage --> manual[Manual review]
  mask --> gin[Bedrock Guardrail: input<br/>mask names, block attacks]
  gin --> fm[Bedrock Nova Lite<br/>summary and draft reply]
  fm --> val[Output validation<br/>format, facts, bank rules]
  val --> gout[Bedrock Guardrail: output]
  gout --> agent([Agent reviews draft])
  gin -- blocked or outage --> tmpl[Fixed template]
  fm -- outage --> tmpl
  val -- rejected --> tmpl
  gout -- blocked or outage --> tmpl
  tmpl --> agent
  queue --> agent
  manual --> agent
```

Raw messages never leave the application process. Every service receives masked text only.
