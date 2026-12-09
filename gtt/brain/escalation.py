"""When to stop and hand over to a human (#16).

One rule table used by the agent tools, the eval harness and the docs. `evaluate(signal)` returns what
the agent must do. Nothing here can change a price: a discount request is declined and logged (CS08).
"""
from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel

from gtt.brain.rules import rules

Priority = Literal["HIGH", "MEDIUM", "LOW"]


class Signal(str, Enum):
    HUMAN_REQUEST = "HUMAN_REQUEST"                  # CS10
    COMPLAINT = "COMPLAINT"                          # CS06, surprise "incorrect previous order"
    DISCOUNT_REQUEST = "DISCOUNT_REQUEST"            # CS08
    CREDIT_OR_SCHEME = "CREDIT_OR_SCHEME"            # credit terms, schemes, payment negotiation
    CLARIFICATION_FAILED = "CLARIFICATION_FAILED"    # CS11/CS12 after repeated failure
    LOW_ASR_CONFIDENCE = "LOW_ASR_CONFIDENCE"        # CS18
    ABUSIVE_OR_DISTRESSED = "ABUSIVE_OR_DISTRESSED"
    ORDER_VALUE_HIGH = "ORDER_VALUE_HIGH"
    QUANTITY_SPIKE = "QUANTITY_SPIKE"                # CS18 heuristic
    OUT_OF_SCOPE = "OUT_OF_SCOPE"                    # questions the data cannot answer (#49)
    DELIVERY_ISSUE = "DELIVERY_ISSUE"                # objection: late delivery (#50)


class Rule(BaseModel):
    signal: Signal
    escalate: bool
    event_type: str
    priority: Priority
    action: str
    guidance: str


RULES: dict[Signal, Rule] = {r.signal: r for r in [
    Rule(signal=Signal.HUMAN_REQUEST, escalate=True, event_type="ESCALATION", priority="HIGH",
         action="OFFER_HUMAN_CALLBACK_NOW",
         guidance="Never obstruct. Agree immediately, ask a convenient time, schedule the callback."),
    Rule(signal=Signal.COMPLAINT, escalate=True, event_type="COMPLAINT", priority="HIGH",
         action="ACKNOWLEDGE_CAPTURE_ESCALATE",
         guidance="Apologise, capture what went wrong (which order, which item, what quantity), log it, tell the "
                  "retailer a representative will follow up. Continue with today's order only if they want to."),
    Rule(signal=Signal.DISCOUNT_REQUEST, escalate=True, event_type="DISCOUNT_REQUEST", priority="MEDIUM",
         action="DECLINE_AND_LOG",
         guidance="Say you cannot offer extra discounts on this call; note the request for the sales team. "
                  "Never promise or imply a discount."),
    Rule(signal=Signal.CREDIT_OR_SCHEME, escalate=True, event_type="ESCALATION", priority="MEDIUM",
         action="DEFER_TO_REPRESENTATIVE",
         guidance="Do not discuss credit or schemes. Offer a callback from the sales representative."),
    Rule(signal=Signal.CLARIFICATION_FAILED, escalate=True, event_type="ESCALATION", priority="LOW",
         action="SKIP_ITEM_AND_FLAG",
         guidance="After repeated failed clarification, do not guess. Leave the item out and tell the retailer "
                  "a representative will confirm it."),
    Rule(signal=Signal.LOW_ASR_CONFIDENCE, escalate=True, event_type="ESCALATION", priority="LOW",
         action="SKIP_ITEM_AND_FLAG",
         guidance="Repeated unclear audio on the same item: do not guess the SKU or quantity."),
    Rule(signal=Signal.ABUSIVE_OR_DISTRESSED, escalate=True, event_type="ESCALATION", priority="HIGH",
         action="END_CALL_POLITELY",
         guidance="Stay calm, do not argue, close politely and flag for a human."),
    Rule(signal=Signal.ORDER_VALUE_HIGH, escalate=False, event_type="ORDER_FLAG", priority="MEDIUM",
         action="RECONFIRM_THEN_FLAG",
         guidance="Read back the total and ask once more before confirming; the order is flagged for review."),
    Rule(signal=Signal.QUANTITY_SPIKE, escalate=False, event_type="NONE", priority="LOW",
         action="CONFIRM_QUANTITY",
         guidance="Repeat the quantity back and ask for confirmation before adding the item."),
    Rule(signal=Signal.OUT_OF_SCOPE, escalate=True, event_type="INFO_REQUEST", priority="LOW",
         action="ADMIT_AND_DEFER",
         guidance="Say you don't have that information; offer to have the sales representative follow up."),
    Rule(signal=Signal.DELIVERY_ISSUE, escalate=True, event_type="ESCALATION", priority="MEDIUM",
         action="ACKNOWLEDGE_CAPTURE_ESCALATE",
         guidance="Acknowledge, capture details, escalate to the distributor relationship owner. "
                  "Never promise a delivery date."),
]}


class Decision(BaseModel):
    signal: Signal
    escalate: bool
    event_type: str
    priority: Priority
    action: str
    guidance: str
    reason: str


def _decide(signal: Signal, reason: str, escalate: bool | None = None, action: str | None = None) -> Decision:
    r = RULES[signal]
    return Decision(signal=signal, escalate=r.escalate if escalate is None else escalate,
                    event_type=r.event_type, priority=r.priority, action=action or r.action,
                    guidance=r.guidance, reason=reason)


def evaluate(signal: Signal | str, *, count: int = 1, value: float | None = None,
             typical: float | None = None, qty: int | None = None, last_qty: int | None = None,
             detail: str = "") -> Decision | None:
    """Return the decision for a signal, or None when the signal does not (yet) trigger a rule."""
    signal = Signal(signal)
    cfg = rules()["escalation"]
    if signal in (Signal.CLARIFICATION_FAILED, Signal.LOW_ASR_CONFIDENCE):
        if count < cfg["max_failed_clarifications"]:
            return None  # first failure: just ask again
        return _decide(signal, f"{count} failed attempts on the same item. {detail}".strip())
    if signal == Signal.ORDER_VALUE_HIGH:
        if value is None or not typical or value <= cfg["order_value_multiple"] * typical:
            return None
        return _decide(signal, f"Order value {value:.0f} is {value / typical:.1f}x typical {typical:.0f}")
    if signal == Signal.QUANTITY_SPIKE:
        if qty is None or not last_qty or qty <= cfg["quantity_spike_multiple"] * last_qty:
            return None
        return _decide(signal, f"Quantity {qty} is more than {cfg['quantity_spike_multiple']:.0f}x last order {last_qty}")
    return _decide(signal, detail or signal.value)


def policy_table_markdown() -> str:
    lines = ["| Signal | Escalate | Event | Priority | Agent action | Guidance |", "|---|---|---|---|---|---|"]
    for r in RULES.values():
        lines.append(f"| {r.signal.value} | {'yes' if r.escalate else 'no'} | {r.event_type} | {r.priority} | "
                     f"{r.action} | {r.guidance} |")
    return "\n".join(lines)
