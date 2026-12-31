"""Triage one customer message: mask -> guardrail -> classify -> draft -> validate -> guardrail.

A customer message always ends up in a queue. When a service fails or content is unsafe, the
agent gets a fixed template and a reason instead of model text. Nothing is sent automatically.
"""

import argparse
import json
import os
from pathlib import Path
import sys

from app import clients
from app.errors import DependencyError, UnsafeContent
from app.pii import mask
from app.validate import validate

MINIMUM_SCORE = 0.60
MAX_CHARS = 4000
TEMPLATE = ("Thank you for contacting us. We have received your message and a member of our support "
            "team will review it. Please do not share your PIN, password or full card number.")


def log(event, **fields):
    print(json.dumps({"event": event, **fields}), file=sys.stderr)


def triage(message, classify, guard, write):
    if not isinstance(message, str) or not message.strip() or len(message) > MAX_CHARS:
        raise ValueError(f"message must be 1 to {MAX_CHARS} characters of text")
    notes = []
    text, found = mask(message)
    log("pii_masked", types=found)

    try:
        prediction = classify(text)
    except DependencyError as error:
        notes.append(str(error))
        prediction = {"team": None, "score": None, "modelVersion": None}
    confident = prediction["team"] is not None and prediction["score"] >= MINIMUM_SCORE
    if prediction["team"] and not confident:
        notes.append("classifier:low_score")
    # A possible security case stays urgent even when the score is too low to route on.
    result = {
        "queue": prediction["team"] if confident else "manual_review",
        "priority": "urgent" if prediction["team"] in ("security", None) else "normal",
        "prediction": prediction,
    }

    try:
        safe_text = guard(text, "INPUT")
        draft = validate(write(safe_text, result["queue"]), safe_text)
        guard(f"{draft['summary']}\n{draft['draft_reply']}", "OUTPUT")
        result.update(draftSource="foundation_model", summary=draft["summary"],
                      draftReply=draft["draft_reply"])
    except (DependencyError, UnsafeContent) as error:
        notes.append(str(error))
        result.update(draftSource="template", summary=None, draftReply=TEMPLATE)
    result.update(requiresAgentApproval=True, notes=notes)
    log("triaged", queue=result["queue"], priority=result["priority"],
        draftSource=result["draftSource"], modelVersion=prediction["modelVersion"], notes=notes)
    return result


def main():
    env = os.environ.get
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("event", type=Path, help='JSON file such as {"message": "..."}')
    parser.add_argument("--region", default=env("AWS_REGION", "ap-south-1"))
    parser.add_argument("--endpoint", default=env("TRIAGE_ENDPOINT", "bank-triage-endpoint"))
    parser.add_argument("--local-url", help="use a local model server instead of SageMaker")
    parser.add_argument("--model-id", default=env("BEDROCK_MODEL_ID", "apac.amazon.nova-lite-v1:0"))
    parser.add_argument("--guardrail-id", default=env("BEDROCK_GUARDRAIL_ID", "not-configured"))
    parser.add_argument("--guardrail-version", default=env("BEDROCK_GUARDRAIL_VERSION", "1"))
    demo = parser.add_mutually_exclusive_group()
    demo.add_argument("--simulate-outage", action="store_true",
                      help="send the Bedrock model call to an unreachable address")
    demo.add_argument("--replay-output", type=Path,
                      help="use this file as the model's output, to demonstrate the safety checks")
    args = parser.parse_args()

    try:
        message = json.loads(args.event.read_text()).get("message")
        classify = (clients.LocalClassifier(args.local_url) if args.local_url
                    else clients.SageMakerClassifier(args.endpoint, args.region))
        write = clients.BedrockWriter(args.model_id, args.region,
                                      "http://127.0.0.1:9" if args.simulate_outage else None)
        if args.replay_output:
            replay = args.replay_output.read_text()
            write = lambda text, team: replay  # noqa: E731
        guard = clients.BedrockGuardrail(args.guardrail_id, args.guardrail_version, args.region)
        print(json.dumps(triage(message, classify, guard, write), indent=2))
    except (OSError, ValueError, AttributeError) as error:
        parser.exit(2, f"Invalid input: {error}\n")


if __name__ == "__main__":
    main()
