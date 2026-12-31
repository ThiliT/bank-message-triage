"""Build the SageMaker Pipelines graph: train -> evaluate -> gate -> register (or fail).

Job settings follow scripts/pipeline-definition.py in the workshop repository. The separate
test channel and the multi-metric gate generated from config/gate.json are new here.
"""

import argparse
import json
from pathlib import Path

GATE = json.loads((Path(__file__).resolve().parents[1] / "config/gate.json").read_text())


def s3_source(uri):
    return {"S3Uri": uri, "S3DataType": "S3Prefix", "S3DataDistributionType": "FullyReplicated"}


def processing_input(name, uri):
    return {"InputName": name, "S3Input": {
        **s3_source(uri), "LocalPath": f"/opt/ml/processing/{name}", "S3InputMode": "File"}}


def build(bucket, train_uri, test_uri, training_image, serving_image, job_role, package_group,
          version, training_type="ml.m5.large", evaluation_type="ml.t3.medium"):
    model_uri = {"Get": "Steps.TrainModel.ModelArtifacts.S3ModelArtifacts"}
    report_dir = [f"s3://{bucket}/evaluation-output", {"Get": "Execution.PipelineExecutionId"}]

    def join(*parts):
        return {"Std:Join": {"On": "/", "Values": list(parts)}}

    train = {"Name": "TrainModel", "Type": "Training", "Arguments": {
        "RoleArn": job_role,
        "AlgorithmSpecification": {"TrainingImage": training_image, "TrainingInputMode": "File"},
        "InputDataConfig": [{"ChannelName": "train", "DataSource": {"S3DataSource": s3_source(train_uri)}}],
        "OutputDataConfig": {"S3OutputPath": f"s3://{bucket}/training-output"},
        "ResourceConfig": {"InstanceType": training_type, "InstanceCount": 1, "VolumeSizeInGB": 5},
        "StoppingCondition": {"MaxRuntimeInSeconds": 600},
        "Environment": {"MODEL_VERSION": version},
        "EnableNetworkIsolation": True,
    }}
    evaluate = {"Name": "EvaluateModel", "Type": "Processing",
        "PropertyFiles": [{"PropertyFileName": "EvaluationReport", "OutputName": "evaluation",
                           "FilePath": "evaluation.json"}],
        "Arguments": {
            "RoleArn": job_role,
            "AppSpecification": {
                "ImageUri": training_image,
                "ContainerEntrypoint": ["python", "/opt/program/evaluate.py"],
                "ContainerArguments": [
                    "--model", "/opt/ml/processing/model/model.tar.gz",
                    "--data", "/opt/ml/processing/test/test.csv",
                    "--report", "/opt/ml/processing/evaluation/evaluation.json"]},
            "ProcessingInputs": [processing_input("model", model_uri), processing_input("test", test_uri)],
            "ProcessingResources": {"ClusterConfig": {
                "InstanceCount": 1, "InstanceType": evaluation_type, "VolumeSizeInGB": 5}},
            "ProcessingOutputConfig": {"Outputs": [{"OutputName": "evaluation", "S3Output": {
                "S3Uri": join(*report_dir), "LocalPath": "/opt/ml/processing/evaluation",
                "S3UploadMode": "EndOfJob"}}]},
            "NetworkConfig": {"EnableNetworkIsolation": True},
            "StoppingCondition": {"MaxRuntimeInSeconds": 600},
        }}
    register = {"Name": "RegisterCandidate", "Type": "RegisterModel", "Arguments": {
        "ModelPackageGroupName": package_group,
        "ModelPackageDescription": f"Bank message triage release {version}",
        "ModelApprovalStatus": "PendingManualApproval",
        "SkipModelValidation": "All",
        "CustomerMetadataProperties": {"ReleaseVersion": version},
        "InferenceSpecification": {
            "Containers": [{"Image": serving_image, "ModelDataUrl": model_uri}],
            "SupportedContentTypes": ["application/json"],
            "SupportedResponseMIMETypes": ["application/json"],
        },
        "ModelMetrics": {"ModelQuality": {"Statistics": {
            "ContentType": "application/json", "S3Uri": join(*report_dir, "evaluation.json")}}},
    }}
    gate = {"Name": "QualityGate", "Type": "Condition", "Arguments": {
        "Conditions": [{
            "Type": "GreaterThanOrEqualTo",
            "LeftValue": {"Std:JsonGet": {
                "PropertyFile": {"Get": "Steps.EvaluateModel.PropertyFiles.EvaluationReport"},
                "Path": f"metrics.{rule['metric']}"}},
            "RightValue": {"Get": f"Parameters.{rule['name']}"},
        } for rule in GATE],
        "IfSteps": [register],
        "ElseSteps": [{"Name": "RejectCandidate", "Type": "Fail", "Arguments": {
            "ErrorMessage": "Candidate failed the quality gate and was not registered."}}],
    }}
    return {
        "Version": "2020-12-01",
        "Parameters": [{"Name": r["name"], "Type": "Float", "DefaultValue": r["minimum"]} for r in GATE],
        "Steps": [train, evaluate, gate],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("bucket", "train-uri", "test-uri", "training-image", "serving-image", "job-role",
                 "package-group", "version", "training-type", "evaluation-type"):
        parser.add_argument(f"--{name}", required=True)
    print(json.dumps(build(**vars(parser.parse_args())), indent=2))


if __name__ == "__main__":
    main()
