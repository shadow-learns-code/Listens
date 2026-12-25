from unittest.mock import Mock

import pytest

from listens_common.resilience import CircuitBreaker, CircuitOpenError, RetryPolicy
from listens_common.security import sign_payload, verify_signature


def test_retry_policy_uses_bounded_attempts_and_eventually_succeeds():
    fn = Mock(side_effect=[OSError("one"), OSError("two"), "ok"])
    assert RetryPolicy(max_attempts=3, initial_delay=0, jitter=0).call(fn) == "ok"
    assert fn.call_count == 3


def test_retry_policy_stops_after_max_attempts():
    fn = Mock(side_effect=OSError("down"))
    with pytest.raises(OSError):
        RetryPolicy(max_attempts=2, initial_delay=0, jitter=0).call(fn)
    assert fn.call_count == 2


def test_circuit_breaker_opens_and_rejects_calls():
    breaker = CircuitBreaker(failure_threshold=2, reset_timeout=60)
    with pytest.raises(OSError):
        breaker.call(Mock(side_effect=OSError("down")))
    with pytest.raises(OSError):
        breaker.call(Mock(side_effect=OSError("down")))
    with pytest.raises(CircuitOpenError):
        breaker.call(lambda: "should not run")


def test_hmac_signature_is_constant_time_compatible_and_detects_tampering():
    payload = b'{"event":"ready"}'
    signature = sign_payload("secret", payload)
    assert verify_signature("secret", payload, signature)
    assert not verify_signature("secret", payload + b"x", signature)
    assert not verify_signature("wrong", payload, signature)
