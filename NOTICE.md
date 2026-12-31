# Reused material and own contributions

**Reused and adapted** from [rav94/sagemaker-ai-signal-to-action-workshop](https://github.com/rav94/sagemaker-ai-signal-to-action-workshop) (MIT, [licence](docs/workshop-LICENSE.txt)):

| File here | Source | Change |
|---|---|---|
| `model/serve.py` | `src/serve.py` | Field and file names only |
| `Dockerfile`, `requirements.txt` | same names | File names and variables |
| `pipeline/definition.py` | `scripts/pipeline-definition.py` | Separate test channel, multi-metric gate generated from config |
| `infra/platform.yaml`, `infra/github.yaml` | `bootstrap.yaml`, `pipeline.yaml`, `github-deploy-iam.yaml` | Merged and reduced, serving role and guardrail added |
| `.github/workflows/deploy-approved.yml` | same name | Rewritten around `scripts/release.py` |

**New in this project:** the use case and team mapping, data preparation, evaluation and gate criteria, local gate test, serverless endpoint tied to the registry version, release verification, and the whole foundation model application in `app/` with its tests.

**Dataset:** Banking77 by PolyAI, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Casanueva et al., [Efficient Intent Detection with Dual Sentence Encoders](https://arxiv.org/abs/2003.04807), 2020. The 77 intents were grouped into five teams and duplicate rows were removed.
