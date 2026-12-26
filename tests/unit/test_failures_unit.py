"""How a run ended, read from its log: a gateway status against any other 502, and a refused subscription."""

from __future__ import annotations

import pytest

from phasekit import limits
from phasekit.failures import test_transient_failure as is_transient

BILLING = ("Claude Code can't use your Claude subscription, usually because a payment is past due · Pay or renew "
           "at https://claude.ai/settings/billing (if you just paid, try again shortly), or use an Anthropic API "
           "key instead")


@pytest.mark.parametrize("text", [
    '{"timings":{"resume_live_check_ms":502,"x":1}}',
    '{"timings": {"resume_live_check_ms": 503, "x": 1}}',
    '  "resume_live_check_ms":504,',
    r'{"result":"{\"wait_ms\":502}"}',
    '{"usage":{"input_tokens":502}}',
    '{"zip_code":502}',
    "the check took 502 ms",
    "fed2c591-4503-4504-9502-0123456789ab",
    BILLING,
])
def test_a_number_that_is_no_status_is_not_the_network(text: str) -> None:
    assert not is_transient(text)
    assert limits.stop_reason(text) != "transient"


@pytest.mark.parametrize("text", [
    "API Error: 502",
    "HTTP 502",
    "status 503",
    "502 Bad Gateway",
    '  "status":502,',
    '  "api_error_status": 503,',
    '  "statusCode":504}',
    "upstream answered (504)",
    "Overloaded",
])
def test_a_gateway_status_is_the_network(text: str) -> None:
    assert is_transient(text)
    assert limits.stop_reason(text) == "transient"


@pytest.mark.parametrize("text", [
    BILLING,
    BILLING.replace("can't", "can\u2019t"),
    BILLING.replace("can't", "cannot"),
])
def test_a_refused_subscription_is_a_reason_of_its_own(text: str) -> None:
    assert limits.stop_reason(text) == "billing"


def test_prose_about_billing_is_not_a_refusal() -> None:
    said = '{"type":"assistant","message":{"content":[{"type":"text","text":"%s"}]}}' % BILLING
    assert limits.stop_reason(said) == "stop"
    assert limits.stop_reason("Add the billing page: a payment past due shows a banner") == "stop"
