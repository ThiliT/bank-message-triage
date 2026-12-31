"""Deploy one approved model package and prove that it is the version being served.

GitHub Actions runs `deploy`. A rollback is the same command with an earlier approved ARN.
`verify` only checks the live endpoint and can be run by anyone with invoke permission.
"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import time

import boto3
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
PROJECT = os.environ.get("PROJECT", "bank-triage")
SMOKE_TESTS = [("My card was stolen, please help", "security"),
               ("When will my transfer arrive?", "payments")]


def approved_version(sagemaker, arn):
    """Return the release label, refusing anything that has not been approved."""
    if not re.fullmatch(rf"arn:aws[\w-]*:sagemaker:[\w-]+:\d{{12}}:model-package/{re.escape(PROJECT)}-models/\d+", arn):
        raise SystemExit(f"Not a versioned model package from {PROJECT}-models: {arn}")
    package = sagemaker.describe_model_package(ModelPackageName=arn)
    approval, status = package["ModelApprovalStatus"], package["ModelPackageStatus"]
    if approval != "Approved" or status != "Completed":
        raise SystemExit(f"Deployment blocked: approval={approval}, status={status}")
    if "@sha256:" not in package["InferenceSpecification"]["Containers"][0]["Image"]:
        raise SystemExit("Deployment blocked: the serving image is not pinned to a digest")
    return package["CustomerMetadataProperties"]["ReleaseVersion"]


def unsigned_status(region, endpoint):
    """Send the same kind of request without AWS credentials and return the HTTP status."""
    anonymous = boto3.client("sagemaker-runtime", region_name=region,
                             config=Config(signature_version=UNSIGNED))
    try:
        response = anonymous.invoke_endpoint(EndpointName=endpoint, ContentType="application/json",
                                             Body=b'{"message": "hello"}')
    except ClientError as error:
        response = error.response
    return response["ResponseMetadata"]["HTTPStatusCode"]


def verify(sagemaker, runtime, region, arn, version):
    endpoint = f"{PROJECT}-endpoint"
    details = sagemaker.describe_endpoint(EndpointName=endpoint)
    config = sagemaker.describe_endpoint_config(EndpointConfigName=details["EndpointConfigName"])
    model = sagemaker.describe_model(ModelName=config["ProductionVariants"][0]["ModelName"])
    container = model.get("PrimaryContainer") or model["Containers"][0]
    checks = [("endpoint is InService", details["EndpointStatus"], "InService"),
              ("deployed package is the approved one", container.get("ModelPackageName"), arn)]
    for message, team in SMOKE_TESTS:
        response = runtime.invoke_endpoint(EndpointName=endpoint, ContentType="application/json",
                                           Body=json.dumps({"message": message}))
        answer = json.loads(response["Body"].read())
        checks += [("signed request returns release", answer.get("modelVersion"), version),
                   (f"smoke test '{message}'", answer.get("team"), team)]
    checks.append(("unsigned request is refused", unsigned_status(region, endpoint), 403))
    failed = 0
    for name, actual, expected in checks:
        failed += actual != expected
        print(f"{'PASS' if actual == expected else 'FAIL'}  {name}: {actual}")
    if failed:
        raise SystemExit(f"{failed} check(s) failed. Redeploy the previous approved package.")


def deploy(region, arn, serving_role):
    command = ["aws", "cloudformation", "deploy", "--region", region,
               "--stack-name", f"{PROJECT}-endpoint", "--template-file", str(ROOT / "infra/endpoint.yaml"),
               "--no-fail-on-empty-changeset", "--parameter-overrides", f"Project={PROJECT}",
               f"ModelPackageArn={arn}", f"ServingRoleArn={serving_role}"]
    started = time.monotonic()
    subprocess.run(command, check=True)
    print(f"Deployment finished in {time.monotonic() - started:.0f}s")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["deploy", "verify"])
    parser.add_argument("package_arn")
    args = parser.parse_args()
    region = os.environ.get("AWS_REGION", "ap-south-1")
    sagemaker = boto3.client("sagemaker", region_name=region)
    runtime = boto3.client("sagemaker-runtime", region_name=region, config=Config(read_timeout=70))
    version = approved_version(sagemaker, args.package_arn)
    print(f"Approved release {version}: {args.package_arn}")
    if args.action == "deploy":
        deploy(region, args.package_arn, os.environ["SERVING_ROLE_ARN"])
    verify(sagemaker, runtime, region, args.package_arn, version)


if __name__ == "__main__":
    main()
