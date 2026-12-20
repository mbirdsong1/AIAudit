import numpy as np
import pandas as pd

def draw_stratified_sample(df: pd.DataFrame, budget: int, seed: int = 7):
    rng = np.random.default_rng(seed)
    work = df.copy()
    # Strata are amount-risk bands; allocate at least one sample per non-empty stratum.
    strata = list(work["risk_band"].dropna().unique())
    counts = work["risk_band"].value_counts().to_dict()
    budget = min(budget, len(work))
    allocation = {s: 0 for s in strata}
    remaining = budget
    for s in strata:
        if counts[s] > 0 and remaining > 0:
            allocation[s] += 1
            remaining -= 1
    total = sum(counts.values())
    while remaining > 0:
        eligible = [s for s in strata if allocation[s] < counts[s]]
        if not eligible:
            break
        s = max(eligible, key=lambda x: counts[x] / max(allocation[x] + 1, 1))
        allocation[s] += 1
        remaining -= 1

    pieces = []
    for s in strata:
        group = work[work["risk_band"] == s]
        k = allocation[s]
        if k == 0:
            continue
        sampled = group.sample(n=k, random_state=int(rng.integers(0, 2**31 - 1)))
        sampled = sampled.copy()
        sampled["inclusion_probability"] = k / len(group)
        pieces.append(sampled)
    if not pieces:
        return work.head(0).assign(inclusion_probability=[])
    return pd.concat(pieces).sort_values("decision_id").reset_index(drop=True)
