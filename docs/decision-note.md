# Technical decision note

**Use case.** A digital bank's support team receives short in-app messages. A custom model routes each one to security, cards, payments, fees or account. A foundation model writes a summary and draft reply for the agent. Missing a stolen-card message is the worst failure, because fraud continues while it waits in the wrong queue.

**Architecture.** AWS, following the workshop pattern. TF-IDF with logistic regression trains on a CPU in seconds, which suits an assessment of deployment, not modelling. The endpoint is serverless because traffic is occasional and idle time costs nothing. The trade-off is a slower first request. Training and deployment are separate so that a new model can never release itself.

**Registration criteria.** All must pass on 3,080 held-out messages: macro-F1 ≥ 0.90, security recall ≥ 0.90, worst-team recall ≥ 0.85. Accuracy alone was rejected because large teams would hide a weak security class. Limits were set from cross-validation on training data, before the test set was scored. The local result was 0.966, 0.950 and 0.950. A candidate trained on 60 rows scored 0.569 macro-F1 and was rejected.

**Release criteria.** A person reviews the evaluation report and approves one exact version. The workflow role can read an approval but not grant one. It then checks that the served package and version match, two smoke tests pass, and an unsigned request gets 403.

**Low confidence.** Scores under 0.60 go to manual review. On a split of the training data this automated 92% of messages at 97.8% accuracy.

**Foundation model safety.**
- *Input:* local patterns mask structured identifiers before any network call. A Bedrock guardrail then masks names and addresses and blocks prompt attacks, before the model sees the text. Live testing showed that the guardrail skipped input masking until it was enabled explicitly, so setup now proves it on every deployment.
- *Output:* code checks the JSON format, length, PII, links, numbers absent from the message, leaked masking labels, requests for secrets, and unauthorised promises. A guardrail then checks the text again.
- *Human control:* every reply is a draft. Nothing is sent automatically. Logs contain types and reasons, never message text.

**Failure handling.** Calls have short timeouts and at most three attempts. If Bedrock fails or its output is rejected, the message is still routed and the agent gets a fixed template. If the guardrail fails, the model is not called. If the classifier fails, the message goes to manual review as urgent.

**Rollback.** Run the deployment workflow with the previous approved package ARN. The registry keeps the image digest and model file, so nothing is rebuilt. SageMaker keeps the current version serving while it prepares the replacement. Verification is the same as for a release: the endpoint must be InService, the package ARN and `modelVersion` must be the previous ones, and smoke tests must pass. The faulty version is then marked Rejected so it cannot be deployed again. This was tested live: `v2` replaced `v1`, then the workflow restored and verified `v1`.

**Limits.** Pattern matching can miss unusual identifiers. The data is English and short, so performance on long or mixed-language messages is unknown. A production version would add drift monitoring and an audit log.
