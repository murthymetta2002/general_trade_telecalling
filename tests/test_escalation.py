import pytest

from gtt.brain.escalation import RULES, Signal, evaluate, policy_table_markdown


def test_every_signal_has_a_rule():
    assert set(RULES) == set(Signal)


def test_human_request_never_obstructed():
    d = evaluate("HUMAN_REQUEST")
    assert d.escalate and d.priority == "HIGH" and d.action == "OFFER_HUMAN_CALLBACK_NOW"


def test_complaint_escalates_high():
    d = evaluate(Signal.COMPLAINT, detail="Last order short by 5 units")
    assert d.escalate and d.event_type == "COMPLAINT" and "short by 5" in d.reason


def test_discount_declined_and_logged():
    d = evaluate(Signal.DISCOUNT_REQUEST)
    assert d.event_type == "DISCOUNT_REQUEST" and d.action == "DECLINE_AND_LOG"
    assert "never promise" in d.guidance.lower()


@pytest.mark.parametrize("sig", [Signal.CLARIFICATION_FAILED, Signal.LOW_ASR_CONFIDENCE])
def test_clarification_threshold(sig):
    assert evaluate(sig, count=1) is None
    d = evaluate(sig, count=2)
    assert d.escalate and d.action == "SKIP_ITEM_AND_FLAG"


def test_order_value_high():
    assert evaluate(Signal.ORDER_VALUE_HIGH, value=3000, typical=1000) is None
    d = evaluate(Signal.ORDER_VALUE_HIGH, value=3001, typical=1000)
    assert d.action == "RECONFIRM_THEN_FLAG" and not d.escalate


def test_quantity_spike():
    assert evaluate(Signal.QUANTITY_SPIKE, qty=60, last_qty=12) is None
    assert evaluate(Signal.QUANTITY_SPIKE, qty=150, last_qty=12).action == "CONFIRM_QUANTITY"


@pytest.mark.parametrize("sig", [Signal.CREDIT_OR_SCHEME, Signal.ABUSIVE_OR_DISTRESSED,
                                 Signal.OUT_OF_SCOPE, Signal.DELIVERY_ISSUE])
def test_other_rules_escalate(sig):
    assert evaluate(sig).escalate


def test_policy_table_renders():
    md = policy_table_markdown()
    assert md.count("\n") == len(RULES) + 1
