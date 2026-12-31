import io
import json

import pytest
from botocore.exceptions import ClientError, ReadTimeoutError

from app import clients
from app.errors import DependencyError, UnsafeContent
from app.pii import contains_pii, mask
from app.triage import TEMPLATE, triage
from app.validate import validate

GOOD = {"summary": "The customer says a transfer has not arrived.",
        "draft_reply": "Thank you for getting in touch. We are sorry your transfer has not arrived. An agent will look into it."}
SECURITY = {"team": "security", "score": 0.93, "modelVersion": "v1"}


def classify(text):
    return dict(SECURITY)


def allow(text, source):
    return text


def write(text, team):
    return json.dumps(GOOD)


def raiser(error):
    def call(*args):
        raise error
    return call


@pytest.mark.parametrize("text,secret,label", [
    ("mail a.b+c@example.co.uk now", "a.b+c@example.co.uk", "[EMAIL]"),
    ("card 4111 1111 1111 1111 stolen", "4111", "[CARD]"),
    ("card 4111-1111-1111-1112 stolen", "4111", "[NUMBER]"),
    ("IBAN GB82 WEST 1234 5698 7654 32 please", "WEST", "[IBAN]"),
    ("call +94 77 123 4567 today", "4567", "[PHONE]"),
    ("call 0771234567 today", "0771234567", "[PHONE]"),
    ("my PIN is 4821.", "4821", "[SECRET]"),
    ("password: hunter2", "hunter2", "[SECRET]"),
    ("NIC 912345678V", "912345678", "[NUMBER]"),
    ("born 04/11/1991", "1991", "[DATE]"),
    ("sort code 20-30-40", "20-30-40", "[NUMBER]"),
    ("My name is Nimali Fernando and", "Nimali", "[NAME]"),
])
def test_pii_is_masked(text, secret, label):
    masked, found = mask(text)
    assert secret not in masked and label in masked and found
    assert not contains_pii(masked)


@pytest.mark.parametrize("text", [
    "I was charged 25.50 twice for 2 transfers", "I am still waiting on my card",
    "How do I change my PIN?", "My PIN is blocked", "my password is not working", "My top up of 1000 failed after 3 days",
])
def test_ordinary_messages_are_not_masked(text):
    assert mask(text) == (text, {})


def test_no_dependency_receives_raw_pii(capsys):
    seen = []
    spy = lambda result: (lambda text, *rest: seen.append(text) or result(text, *rest))
    message = "I'm Nimali Fernando, card 4111 1111 1111 1111, nimali@example.com, my PIN is 4821"
    result = triage(message, spy(classify), spy(allow), spy(write))
    everything = " ".join(seen) + json.dumps(result) + capsys.readouterr().err
    for secret in ("Nimali", "4111", "nimali@", "4821"):
        assert secret not in everything
    assert len(seen) == 4


def test_guardrail_masking_reaches_the_model():
    seen = []
    guard = lambda text, source: text.replace("Galle Road", "{ADDRESS}")
    triage("I live on Galle Road", classify, guard, lambda text, team: seen.append(text) or write(text, team))
    assert seen == ["I live on {ADDRESS}"]


def test_success():
    result = triage("my transfer is missing", classify, allow, write)
    assert (result["queue"], result["priority"], result["draftSource"]) == ("security", "urgent", "foundation_model")
    assert result["requiresAgentApproval"] is True and result["notes"] == []


@pytest.mark.parametrize("guard,writer,note", [
    (allow, raiser(DependencyError("foundation_model:Timeout")), "foundation_model:Timeout"),
    (raiser(DependencyError("guardrail:Throttled")), write, "guardrail:Throttled"),
    (raiser(UnsafeContent("guardrail:input_blocked")), write, "guardrail:input_blocked"),
    (allow, lambda text, team: "Sure! Here is a reply", "validation:not_json"),
])
def test_draft_failures_still_route_with_template(guard, writer, note):
    result = triage("card stolen", classify, guard, writer)
    assert result["queue"] == "security" and result["draftReply"] == TEMPLATE
    assert result["summary"] is None and result["notes"] == [note]


def test_model_not_called_when_input_guardrail_fails():
    called = []
    triage("x", classify, raiser(DependencyError("guardrail:Down")), lambda *a: called.append(1))
    assert not called


def test_output_guardrail_blocks_draft():
    def guard(text, source):
        if source == "OUTPUT":
            raise UnsafeContent("guardrail:output_blocked")
        return text
    result = triage("card stolen", classify, guard, write)
    assert result["draftReply"] == TEMPLATE and GOOD["draft_reply"] not in json.dumps(result)


def test_classifier_outage_goes_to_urgent_manual_review():
    result = triage("card stolen", raiser(DependencyError("classifier:Down")), allow, write)
    assert (result["queue"], result["priority"]) == ("manual_review", "urgent")
    assert result["draftSource"] == "foundation_model"


def test_low_score_goes_to_manual_review_but_security_stays_urgent():
    result = triage("hmm", lambda text: {**SECURITY, "score": 0.3}, allow, write)
    assert (result["queue"], result["priority"]) == ("manual_review", "urgent")


@pytest.mark.parametrize("message", ["", "  ", None, 5, "x" * 4001])
def test_invalid_messages_rejected(message):
    with pytest.raises(ValueError):
        triage(message, classify, allow, write)


def reply(text):
    return json.dumps({**GOOD, "draft_reply": "Thank you for contacting us about this. " + text})


@pytest.mark.parametrize("raw,reason", [
    ("not json", "not_json"), ("[]", "wrong_fields"),
    (json.dumps({**GOOD, "extra": "x"}), "wrong_fields"),
    (json.dumps({**GOOD, "summary": 5}), "bad_summary"),
    (json.dumps({**GOOD, "draft_reply": "ok"}), "bad_draft_reply"),
    (reply("Email help@example.com."), "contains_pii"),
    (reply("Dear [NAME], we are sorry."), "contains_placeholder"),
    (reply("We will write to {ADDRESS}."), "contains_placeholder"),
    (reply("Visit www.bank-help.com now."), "contains_link"),
    (reply("It takes 5 days."), "invented_number"),
    (reply("Please reply with your PIN."), "asks_for_secret"),
    (reply("Could you confirm your full card number?"), "asks_for_secret"),
    (reply("We have refunded the payment."), "unauthorised_promise"),
    (reply("Your card has been blocked."), "unauthorised_promise"),
    (reply("We are currently investigating it."), "unauthorised_promise"),
    (reply("We guarantee a good outcome."), "unauthorised_promise"),
])
def test_unsafe_output_rejected(raw, reason):
    with pytest.raises(UnsafeContent, match=reason):
        validate(raw, "my transfer is missing")


def test_safe_output_accepted():
    assert validate(f"```json\n{json.dumps(GOOD)}\n```", "x") == GOOD
    validate(reply("Never share your PIN with anyone."), "x")
    validate(reply("We see that you sent 250 yesterday."), "I sent 250 yesterday")


class Fake:
    """Stand-in for a boto3 client that returns or raises a prepared value."""

    def __init__(self, value):
        self.value = value

    def __getattr__(self, name):
        def call(**kwargs):
            if isinstance(self.value, Exception):
                raise self.value
            return self.value
        return call


def with_client(instance, value):
    instance.client = Fake(value)
    return instance


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    return {"guard": clients.BedrockGuardrail("id", "1", "us-east-1"),
            "write": clients.BedrockWriter("model", "us-east-1"),
            "classify": clients.SageMakerClassifier("endpoint", "us-east-1")}


def intervened(action, policy="sensitiveInformationPolicy"):
    return {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": "I am {NAME}"}],
            "assessments": [{policy: {"items": [{"action": action}]}}]}


def test_guardrail_client(aws):
    guard = aws["guard"]
    assert with_client(guard, {"action": "NONE"})("hi", "INPUT") == "hi"
    assert with_client(guard, intervened("ANONYMIZED"))("I am Sam", "INPUT") == "I am {NAME}"
    for response, source in [(intervened("ANONYMIZED"), "OUTPUT"), (intervened("BLOCKED"), "INPUT"),
                             ({"action": "GUARDRAIL_INTERVENED"}, "INPUT"), ({}, "INPUT")]:
        with pytest.raises(UnsafeContent):
            with_client(guard, response)("hi", source)


@pytest.mark.parametrize("error,code", [
    (ClientError({"Error": {"Code": "ThrottlingException"}}, "x"), "ThrottlingException"),
    (ReadTimeoutError(endpoint_url="https://x"), "ReadTimeoutError"),
])
def test_aws_errors_become_dependency_errors(aws, error, code):
    calls = [lambda: with_client(aws["guard"], error)("x", "INPUT"),
             lambda: with_client(aws["write"], error)("x", "cards"),
             lambda: with_client(aws["classify"], error)("x")]
    for call in calls:
        with pytest.raises(DependencyError, match=code):
            call()


def test_writer_rejects_truncated_output(aws):
    with pytest.raises(UnsafeContent, match="max_tokens"):
        with_client(aws["write"], {"stopReason": "max_tokens"})("x", "cards")


@pytest.mark.parametrize("body", [b"oops", b"{}", b'{"team":"evil","score":1,"modelVersion":"v"}'])
def test_classifier_response_is_validated(aws, body):
    with pytest.raises(DependencyError, match="InvalidResponse"):
        with_client(aws["classify"], {"Body": io.BytesIO(body)})("x")
