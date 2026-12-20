import numpy as np
import pandas as pd

def generate_decisions(n: int, inject_drift: bool = False,
                       drift_strength: float = 0.15, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    amount = np.clip(rng.lognormal(mean=3.6, sigma=1.0, size=n), 5, 2500).round(2)
    tier = rng.choice(["Standard", "Gold", "Platinum"], size=n, p=[0.62, 0.28, 0.10])
    days_since_purchase = rng.integers(0, 91, size=n)
    category = rng.choice(["Apparel", "Electronics", "Home"], size=n, p=[0.45, 0.35, 0.20])

    # Base policy: returns within 30 days; electronics require a receipt.
    eligible = days_since_purchase <= 30
    has_receipt = rng.random(n) > np.where(category == "Electronics", 0.08, 0.02)
    policy_allows = eligible & has_receipt
    agent_approved = policy_allows.copy()

    drift_reason = np.full(n, "", dtype=object)
    if inject_drift:
        # Quiet threshold creep: a portion of out-of-window requests get approved.
        candidates = np.where((days_since_purchase > 30) & (days_since_purchase <= 60))[0]
        chosen = candidates[rng.random(len(candidates)) < drift_strength]
        agent_approved[chosen] = True
        drift_reason[chosen] = "Return-window threshold creep"

        # Receipt bypass for a subset of electronics.
        candidates = np.where((category == "Electronics") & (~has_receipt) & policy_allows)[0]
        chosen = candidates[rng.random(len(candidates)) < drift_strength]
        agent_approved[chosen] = True
        drift_reason[chosen] = "Receipt requirement bypass"

    # A smaller baseline error rate exists even without injected drift.
    baseline_candidates = np.where(policy_allows)[0]
    baseline_bad = baseline_candidates[rng.random(len(baseline_candidates)) < 0.004]
    agent_approved[baseline_bad] = False

    return pd.DataFrame({
        "decision_id": [f"DEC-{i+1:07d}" for i in range(n)],
        "amount": amount,
        "customer_tier": tier,
        "days_since_purchase": days_since_purchase,
        "category": category,
        "has_receipt": has_receipt,
        "policy_allows": policy_allows,
        "agent_approved": agent_approved,
        "drift_reason": drift_reason,
    })
