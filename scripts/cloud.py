"""Operator commands for the AWS side. Run `python scripts/cloud.py -h` for the list."""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import boto3
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.clients import BedrockGuardrail  # noqa: E402
from pipeline.definition import build  # noqa: E402

PROJECT = os.environ.get("PROJECT", "bank-triage")
REGION = os.environ.get("AWS_REGION", "ap-south-1")
MODEL_ID = os.environ.get("BEDROCK_MODEL_ID", "apac.amazon.nova-lite-v1:0")
TRAINING_INSTANCE = os.environ.get("TRAINING_INSTANCE", "ml.m5.large")
EVALUATION_INSTANCE = os.environ.get("EVALUATION_INSTANCE", "ml.t3.medium")
GROUP, PIPELINE = f"{PROJECT}-models", f"{PROJECT}-pipeline"


def client(name):
    return boto3.client(name, region_name=REGION)


def outputs(stack):
    found = client("cloudformation").describe_stacks(StackName=stack)["Stacks"][0]
    return {item["OutputKey"]: item["OutputValue"] for item in found.get("Outputs", [])}


def deploy_stack(name, template, **parameters):
    subprocess.run(["aws", "cloudformation", "deploy", "--region", REGION, "--stack-name", name,
                    "--template-file", str(ROOT / "infra" / template), "--capabilities", "CAPABILITY_IAM",
                    "--no-fail-on-empty-changeset", "--parameter-overrides",
                    *(f"{key}={value}" for key, value in parameters.items())], check=True)


def preflight(args):
    """Check sign-in, quotas and model access before anything is created."""
    print("Account:", client("sts").get_caller_identity()["Account"], "Region:", REGION)
    wanted = {f"{TRAINING_INSTANCE} for training job usage", f"{EVALUATION_INSTANCE} for processing job usage"}
    pages = client("service-quotas").get_paginator("list_service_quotas").paginate(ServiceCode="sagemaker")
    for quota in (q for page in pages for q in page["Quotas"]):
        if quota["QuotaName"] in wanted or "serverless" in quota["QuotaName"].lower():
            print(f"Quota {quota['Value']:>6.0f}  {quota['QuotaName']}  ({quota['QuotaCode']})")
    reply = client("bedrock-runtime").converse(
        modelId=MODEL_ID, messages=[{"role": "user", "content": [{"text": "Reply with OK"}]}],
        inferenceConfig={"maxTokens": 5})
    print("Bedrock", MODEL_ID, "answered:", reply["output"]["message"]["content"][0]["text"].strip())


def setup(args):
    """Create the bucket, image repository, registry, roles and guardrail."""
    deploy_stack(f"{PROJECT}-platform", "platform.yaml", Project=PROJECT)
    check_guardrail()
    show_env(args)


def check_guardrail():
    """Prove on the live guardrail that names and addresses are masked before the model sees them."""
    found = outputs(f"{PROJECT}-platform")
    guard = BedrockGuardrail(found["GuardrailId"], found["GuardrailVersion"], REGION)
    masked = guard("Hi, Kasun Perera here. I live at 12 Galle Road, Colombo and my card is late.", "INPUT")
    if "Perera" in masked or "Galle" in masked:
        raise SystemExit("The guardrail does not mask input. Do not use the application until this is fixed.")
    print("Guardrail masks input:", masked)


def show_env(args):
    """Print the settings the application needs."""
    found = outputs(f"{PROJECT}-platform")
    print(f"export AWS_REGION={REGION}\nexport TRIAGE_ENDPOINT={PROJECT}-endpoint")
    print(f"export BEDROCK_GUARDRAIL_ID={found['GuardrailId']}")
    print(f"export BEDROCK_GUARDRAIL_VERSION={found['GuardrailVersion']}")


def pipeline_exists(sagemaker):
    found = sagemaker.list_pipelines(PipelineNamePrefix=PIPELINE)["PipelineSummaries"]
    return any(item["PipelineName"] == PIPELINE for item in found)


def publish_image(target, tag, repository):
    subprocess.run(["docker", "buildx", "build", "--platform", "linux/amd64", "--provenance=false",
                    "--sbom=false", "--target", target, "--tag", f"{repository}:{tag}",
                    "--output", "type=registry,oci-mediatypes=false", str(ROOT)], check=True)
    image = client("ecr").describe_images(repositoryName=repository.split("/", 1)[1],
                                          imageIds=[{"imageTag": tag}])["imageDetails"][0]
    return f"{repository}@{image['imageDigest']}"


def train(args):
    """Publish images and data, update the pipeline and start one execution."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,60}", args.version):
        raise SystemExit("Use letters, digits, dots and hyphens for the version")
    found, sagemaker, s3 = outputs(f"{PROJECT}-platform"), client("sagemaker"), client("s3")
    bucket, repository = found["ArtifactBucket"], found["ImageRepositoryUri"]

    token = client("ecr").get_authorization_token()["authorizationData"][0]["authorizationToken"]
    password = base64.b64decode(token).decode().split(":", 1)[1]
    subprocess.run(["docker", "login", "--username", "AWS", "--password-stdin", repository.split("/")[0]],
                   input=password.encode(), check=True)
    images = [publish_image(t, f"{t}-{args.version}", repository) for t in ("training", "serving")]

    uris = []
    for name in ("train", "test"):  # content-addressed, so every model traces back to its data
        body = (ROOT / f"data/{name}.csv").read_bytes()
        key = f"data/{hashlib.sha256(body).hexdigest()}/{name}.csv"
        s3.put_object(Bucket=bucket, Key=key, Body=body)
        uris.append(f"s3://{bucket}/{key}")

    definition = json.dumps(build(bucket, *uris, *images, found["JobRoleArn"], GROUP, args.version,
                                  TRAINING_INSTANCE, EVALUATION_INSTANCE))
    settings = dict(PipelineName=PIPELINE, PipelineDefinition=definition, RoleArn=found["PipelineRoleArn"])
    if pipeline_exists(sagemaker):
        sagemaker.update_pipeline(**settings)
    else:
        sagemaker.create_pipeline(**settings)
    started = sagemaker.start_pipeline_execution(PipelineName=PIPELINE,
                                                 PipelineExecutionDescription=f"Release {args.version}")
    print("Started", started["PipelineExecutionArn"])
    status(args)


def status(args):
    """Wait for the latest pipeline execution and print each step."""
    sagemaker = client("sagemaker")
    latest = sagemaker.list_pipeline_executions(PipelineName=PIPELINE, SortBy="CreationTime",
                                                SortOrder="Descending", MaxResults=1)
    arn = latest["PipelineExecutionSummaries"][0]["PipelineExecutionArn"]
    seen = {}
    while True:
        state = sagemaker.describe_pipeline_execution(PipelineExecutionArn=arn)
        steps = sagemaker.list_pipeline_execution_steps(PipelineExecutionArn=arn, SortOrder="Ascending")
        for step in steps["PipelineExecutionSteps"]:
            if seen.get(step["StepName"]) != step["StepStatus"]:
                seen[step["StepName"]] = step["StepStatus"]
                print(f"{step['StepName']:20} {step['StepStatus']} {step.get('FailureReason', '')}", flush=True)
        if state["PipelineExecutionStatus"] not in ("Executing", "Stopping"):
            print("Pipeline:", state["PipelineExecutionStatus"], state.get("FailureReason", ""))
            return
        time.sleep(15)


def packages(sagemaker):
    pages = sagemaker.get_paginator("list_model_packages").paginate(
        ModelPackageGroupName=GROUP, SortBy="CreationTime", SortOrder="Descending")
    return [item for page in pages for item in page["ModelPackageSummaryList"]]


def releases(args):
    """List registered versions, their approval status and ARNs."""
    for item in packages(client("sagemaker")):
        print(f"v{item['ModelPackageVersion']}  {item['ModelApprovalStatus']:22} "
              f"{item.get('ModelPackageDescription', '')}\n    {item['ModelPackageArn']}")


def approve(args):
    """Show the evaluation report of one version, then record a human approval."""
    sagemaker = client("sagemaker")
    package = sagemaker.describe_model_package(ModelPackageName=args.package_arn)
    bucket, key = package["ModelMetrics"]["ModelQuality"]["Statistics"]["S3Uri"][5:].split("/", 1)
    print(client("s3").get_object(Bucket=bucket, Key=key)["Body"].read().decode())
    if input("Type 'approve' to approve this version: ").strip() != "approve":
        raise SystemExit("Not approved")
    sagemaker.update_model_package(ModelPackageArn=args.package_arn, ModelApprovalStatus="Approved",
                                   ApprovalDescription=args.reason)
    print("Approved", args.package_arn)


def github(args):
    """Create the deployment role and print the GitHub repository variables."""
    role = outputs(f"{PROJECT}-platform")["ServingRoleArn"]
    deploy_stack(f"{PROJECT}-github", "github.yaml", Project=PROJECT, GitHubSubject=args.subject,
                 ServingRoleArn=role)
    print("Add these under Settings > Secrets and variables > Actions > Variables:")
    print(f"AWS_REGION={REGION}\nAWS_DEPLOY_ROLE_ARN={outputs(f'{PROJECT}-github')['DeployRoleArn']}")
    print(f"SERVING_ROLE_ARN={role}")


def evidence(args):
    """Save pipeline, registry and endpoint state to docs/evidence with the account ID removed."""
    sagemaker, account = client("sagemaker"), client("sts").get_caller_identity()["Account"]
    executions = sagemaker.list_pipeline_executions(PipelineName=PIPELINE)["PipelineExecutionSummaries"]
    record = {
        "pipeline_executions": [{**e, "steps": sagemaker.list_pipeline_execution_steps(
            PipelineExecutionArn=e["PipelineExecutionArn"])["PipelineExecutionSteps"]} for e in executions],
        "model_packages": [sagemaker.describe_model_package(ModelPackageName=p["ModelPackageArn"])
                           for p in packages(sagemaker)],
    }
    try:
        endpoint = sagemaker.describe_endpoint(EndpointName=f"{PROJECT}-endpoint")
        config = sagemaker.describe_endpoint_config(EndpointConfigName=endpoint["EndpointConfigName"])
        model = sagemaker.describe_model(ModelName=config["ProductionVariants"][0]["ModelName"])
        record.update(endpoint=endpoint, endpoint_config=config, model=model)
    except ClientError as error:
        record["endpoint"] = error.response["Error"]["Message"]
    (ROOT / "docs/evidence").mkdir(parents=True, exist_ok=True)
    for name, value in record.items():
        text = json.dumps(value, indent=2, default=str).replace(account, "<account-id>")
        text = re.sub(r'\n\s*"(CreatedBy|LastModifiedBy)": \{[^{}]*(\{[^{}]*\}[^{}]*)*\},?', "", text)
        (ROOT / f"docs/evidence/{name}.json").write_text(text + "\n")
        print("Saved", f"docs/evidence/{name}.json")


def delete_stack(name):
    cloudformation = client("cloudformation")
    cloudformation.delete_stack(StackName=name)
    cloudformation.get_waiter("stack_delete_complete").wait(StackName=name, WaiterConfig={"Delay": 10})
    print("Deleted stack", name)


def destroy(args):
    """Delete everything this project created, after confirmation."""
    print(f"This deletes all {PROJECT} models, data, images and stacks in "
          f"{client('sts').get_caller_identity()['Account']} / {REGION}.")
    if input(f"Type {PROJECT} to continue: ").strip() != PROJECT:
        raise SystemExit("Nothing deleted")
    sagemaker = client("sagemaker")
    delete_stack(f"{PROJECT}-endpoint")
    delete_stack(f"{PROJECT}-github")
    try:
        bucket = outputs(f"{PROJECT}-platform")["ArtifactBucket"]
    except ClientError:
        raise SystemExit("Platform stack not found, so there is nothing else to delete") from None
    if pipeline_exists(sagemaker):
        sagemaker.delete_pipeline(PipelineName=PIPELINE)
    for item in packages(sagemaker):
        sagemaker.delete_model_package(ModelPackageName=item["ModelPackageArn"])
    boto3.resource("s3", region_name=REGION).Bucket(bucket).objects.all().delete()
    delete_stack(f"{PROJECT}-platform")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for function in (preflight, setup, show_env, train, status, releases, approve, github, evidence, destroy):
        name = "env" if function is show_env else function.__name__
        command = commands.add_parser(name, help=function.__doc__)
        command.set_defaults(run=function)
        if name == "train":
            command.add_argument("version", help="new release label, for example v1")
        elif name == "approve":
            command.add_argument("package_arn")
            command.add_argument("--reason", required=True)
        elif name == "github":
            command.add_argument("subject", help="repo:OWNER/NAME:ref:refs/heads/main")
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
