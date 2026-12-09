"""Capacity and cost model for 5 lakh outlets a day (#44). Every number in docs/scale.md comes from here.

  python scripts/cost_model.py            # prints the markdown tables used in docs/scale.md

Change an assumption in ASSUMPTIONS and re-run. Prices are list prices found on 2026-12-09 (sources in scale.md);
enterprise volume pricing will be lower. All money in INR.
"""
from __future__ import annotations

A = dict(
    # volume and behaviour
    outlets_per_day=500_000,
    connect_rate=0.70,              # dials answered by the retailer (first attempt + retries combined)
    dials_per_outlet=1.3,           # average dial attempts per planned outlet (retries in another window)
    connected_min=3.0,              # average connected call length, minutes
    unanswered_billable_min=0.0,    # outbound pulses bill from answer, so unanswered dials cost ~0
    order_rate=0.60,                # connected calls that end with a confirmed order
    calling_hours=8,                # 4 windows x 2 h (10-12, 12-14, 15-17, 17-19)
    peak_window_share=0.40,         # 40% of retailers prefer 17:00-19:00 (dataset)
    peak_window_hours=2,
    # speech
    stt_inr_per_hour=30.0,          # Sarvam speech-to-text, retailer channel streamed for the whole call
    tts_chars_per_call=1_500,       # agent speaks ~45% of 3 min; Indic script ~11 chars/s
    tts_inr_per_10k_chars=30.0,     # Sarvam Bulbul v3 (v4 Flash listed at 10)
    # LLM (Gemini 2.5 Flash list price, standard tier)
    usd_inr=88.0,
    llm_calls_per_call=24,          # ~12 retailer turns x ~2 model calls (tool round + reply)
    input_tokens_per_llm_call=6_000,   # system prompt + brief + 22 tool schemas + history
    output_tokens_per_llm_call=150,
    usd_per_m_input=0.30,
    usd_per_m_cached_input=0.03,
    usd_per_m_output=2.50,
    cached_share=0.0,               # share of input tokens served from the prompt cache
    # telephony and infrastructure
    telephony_inr_per_min=0.90,     # Indian CPaaS outbound, 60 s pulse (estimate; negotiate at volume)
    infra_inr_per_call=0.30,        # voice workers, DB, logging, storage (estimate)
    # human baseline
    human_cost_per_month=30_000,    # fully loaded telecaller cost
    human_connected_calls_per_day=80,
    human_working_days=24,
)


def per_call(a: dict) -> dict[str, float]:
    """Cost per CONNECTED call, by component."""
    llm_in = a["llm_calls_per_call"] * a["input_tokens_per_llm_call"]
    llm_out = a["llm_calls_per_call"] * a["output_tokens_per_llm_call"]
    in_rate = (1 - a["cached_share"]) * a["usd_per_m_input"] + a["cached_share"] * a["usd_per_m_cached_input"]
    return {
        "Telephony": a["telephony_inr_per_min"] * a["connected_min"],
        "Speech-to-text": a["stt_inr_per_hour"] / 60 * a["connected_min"],
        "Text-to-speech": a["tts_chars_per_call"] / 10_000 * a["tts_inr_per_10k_chars"],
        "LLM": (llm_in / 1e6 * in_rate + llm_out / 1e6 * a["usd_per_m_output"]) * a["usd_inr"],
        "Infrastructure": a["infra_inr_per_call"],
    }


def summary(a: dict) -> dict[str, float]:
    c = per_call(a)
    connected = a["outlets_per_day"] * a["connect_rate"]
    total_call = sum(c.values())
    daily = total_call * connected
    orders = connected * a["order_rate"]
    minutes = connected * a["connected_min"]
    human_per_call = a["human_cost_per_month"] / (a["human_connected_calls_per_day"] * a["human_working_days"])
    llm_calls_per_s_peak = (a["outlets_per_day"] * a["connect_rate"] * a["peak_window_share"] * a["llm_calls_per_call"]
                            / (a["peak_window_hours"] * 3600))
    return dict(
        dials=a["outlets_per_day"] * a["dials_per_outlet"],
        connected=connected,
        call_minutes=minutes,
        avg_concurrency=minutes / (a["calling_hours"] * 60),
        peak_concurrency=connected * a["peak_window_share"] * a["connected_min"] / (a["peak_window_hours"] * 60),
        llm_calls_per_s_peak=llm_calls_per_s_peak,
        input_tokens_per_s_peak=llm_calls_per_s_peak * a["input_tokens_per_llm_call"],
        cost_per_call=total_call,
        cost_per_order=daily / orders,
        daily_cost=daily,
        orders=orders,
        human_cost_per_call=human_per_call,
        human_cost_per_order=human_per_call / a["order_rate"],
        human_telecallers_needed=connected / a["human_connected_calls_per_day"],
    )


def fmt(x: float, d: int = 0) -> str:
    return f"{x:,.{d}f}"


def markdown(a: dict = A) -> str:
    s = summary(a)
    out = ["### Load", "| Quantity | Value | How |", "|---|---|---|",
           f"| Outlets planned per day | {fmt(a['outlets_per_day'])} | target |",
           f"| Dial attempts | {fmt(s['dials'])} | × {a['dials_per_outlet']} attempts per outlet |",
           f"| Connected calls | {fmt(s['connected'])} | × {a['connect_rate']:.0%} connect rate |",
           f"| Connected call-minutes | {fmt(s['call_minutes'])} | × {a['connected_min']} min |",
           f"| Average concurrent calls | {fmt(s['avg_concurrency'])} | minutes ÷ {a['calling_hours']} h × 60 |",
           f"| Peak concurrent calls (17:00–19:00) | {fmt(s['peak_concurrency'])} | {a['peak_window_share']:.0%} of calls in a 2 h window |",
           f"| Peak LLM requests per second | {fmt(s['llm_calls_per_s_peak'])} | {a['llm_calls_per_call']} model calls per call |",
           f"| Peak LLM input tokens per second | {fmt(s['input_tokens_per_s_peak'] / 1e6, 1)} M | {fmt(a['input_tokens_per_llm_call'])} tokens per request |",
           "", "### Cost per connected call (list prices)", "| Component | ₹ per call | Basis |", "|---|---|---|"]
    basis = {
        "Telephony": f"₹{a['telephony_inr_per_min']}/min × {a['connected_min']} min",
        "Speech-to-text": f"₹{a['stt_inr_per_hour']:.0f}/hour × {a['connected_min']} min",
        "Text-to-speech": f"{fmt(a['tts_chars_per_call'])} chars at ₹{a['tts_inr_per_10k_chars']:.0f}/10K",
        "LLM": f"{a['llm_calls_per_call']} requests × {fmt(a['input_tokens_per_llm_call'])} in / {a['output_tokens_per_llm_call']} out tokens, no caching",
        "Infrastructure": "estimate",
    }
    for k, v in per_call(a).items():
        out.append(f"| {k} | {v:.2f} | {basis[k]} |")
    out += [f"| **Total per connected call** | **{s['cost_per_call']:.2f}** | |",
            f"| **Per confirmed order** | **{s['cost_per_order']:.2f}** | ÷ {a['order_rate']:.0%} order rate |",
            f"| Per day | ₹{fmt(s['daily_cost'] / 1e5, 1)} lakh | {fmt(s['orders'])} orders |",
            "", "### Sensitivity: what moves cost per order", "| Scenario | ₹ per call | ₹ per order |", "|---|---|---|"]
    scenarios = [
        ("Base (list prices, no caching)", {}),
        ("Prompt caching on 80% of input tokens", {"cached_share": 0.8}),
        ("+ Bulbul v4 Flash TTS (₹10/10K)", {"cached_share": 0.8, "tts_inr_per_10k_chars": 10.0}),
        ("+ telephony negotiated to ₹0.50/min", {"cached_share": 0.8, "tts_inr_per_10k_chars": 10.0,
                                                 "telephony_inr_per_min": 0.50}),
        ("Pessimistic: 4 min calls, 40% order rate", {"connected_min": 4.0, "order_rate": 0.40,
                                                      "llm_calls_per_call": 32}),
    ]
    for name, over in scenarios:
        ss = summary({**a, **over})
        out.append(f"| {name} | {ss['cost_per_call']:.2f} | {ss['cost_per_order']:.2f} |")
    out += ["", "### Human telecaller baseline", "| Quantity | Value |", "|---|---|",
            f"| Cost per connected call | ₹{s['human_cost_per_call']:.2f} (₹{fmt(a['human_cost_per_month'])}/month, "
            f"{a['human_connected_calls_per_day']} calls/day, {a['human_working_days']} days) |",
            f"| Cost per order | ₹{s['human_cost_per_order']:.2f} (same order rate) |",
            f"| Telecallers needed for the same volume | {fmt(s['human_telecallers_needed'])} |"]
    return "\n".join(out)


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    print(markdown())
