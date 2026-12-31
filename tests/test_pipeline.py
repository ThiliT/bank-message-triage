import json

import pytest

import release
from pipeline.check_gate import decide
from pipeline.definition import GATE, build

DEFINITION = build(*["x"] * 8)
ARN = "arn:aws:sagemaker:us-east-1:123456789012:model-package/bank-triage-models/1"


def report(**changes):
    return {"metrics": {**{rule["metric"]: 0.95 for rule in GATE}, **changes}}


def test_good_model_is_registered_pending_approval():
    passed, step, _ = decide(DEFINITION, report())
    assert passed and step == "RegisterCandidate"
    register = DEFINITION["Steps"][2]["Arguments"]["IfSteps"][0]
    assert register["Arguments"]["ModelApprovalStatus"] == "PendingManualApproval"


@pytest.mark.parametrize("metric", [rule["metric"] for rule in GATE])
def test_each_rule_alone_rejects(metric):
    passed, step, _ = decide(DEFINITION, report(**{metric: 0.5}))
    assert not passed and step == "RejectCandidate"


def test_threshold_is_inclusive():
    assert decide(DEFINITION, report(**{rule["metric"]: rule["minimum"] for rule in GATE}))[0]


def test_registration_only_happens_behind_the_gate():
    assert [step["Type"] for step in DEFINITION["Steps"]] == ["Training", "Processing", "Condition"]
    json.dumps(DEFINITION)


class Registry:
    def __init__(self, approval="Approved", image="repo@sha256:abc"):
        self.package = {"ModelApprovalStatus": approval, "ModelPackageStatus": "Completed",
                        "InferenceSpecification": {"Containers": [{"Image": image}]},
                        "CustomerMetadataProperties": {"ReleaseVersion": "v1"}}

    def describe_model_package(self, ModelPackageName):
        return self.package


def test_only_approved_pinned_packages_deploy():
    assert release.approved_version(Registry(), ARN) == "v1"
    for registry in (Registry("PendingManualApproval"), Registry("Rejected"), Registry(image="repo:latest")):
        with pytest.raises(SystemExit, match="blocked"):
            release.approved_version(registry, ARN)
    with pytest.raises(SystemExit, match="Not a versioned"):
        release.approved_version(Registry(), ARN.replace("bank-triage-models", "other"))
