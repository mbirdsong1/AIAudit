import math
import numpy as np
import pandas as pd
from scipy.stats import norm

def estimate_stratified(sample: pd.DataFrame, population: pd.DataFrame):
    # Stratified expansion estimator: each sampled stratum estimates its population total.
    rows = []
    total_n = len(population)
    estimated_violations = 0.0
    estimated_exposure = 0.0
    var_violations = 0.0
    var_exposure = 0.0

    for band, pop_g in population.groupby("risk_band", observed=False):
        samp_g = sample[sample["risk_band"] == band]
        N, n = len(pop_g), len(samp_g)
        if N == 0 or n == 0:
            continue
        y = samp_g["violation"].astype(float).to_numpy()
        x = samp_g["exposure"].astype(float).to_numpy()
        f = n / N
        ybar = float(np.mean(y))
        xbar = float(np.mean(x))
        sy2 = float(np.var(y, ddof=1)) if n > 1 else 0.0
        sx2 = float(np.var(x, ddof=1)) if n > 1 else 0.0
        estimated_violations += N * ybar
        estimated_exposure += N * xbar
        var_violations += (N**2) * (1-f) * sy2 / max(n, 1)
        var_exposure += (N**2) * (1-f) * sx2 / max(n, 1)
        rows.append({"risk_band": str(band), "population": N, "audited": n})
    z = norm.ppf(0.975)
    rate = estimated_violations / max(total_n, 1)
    rate_se = math.sqrt(var_violations) / max(total_n, 1)
    exp_se = math.sqrt(var_exposure)
    return {
        "population": total_n,
        "audited": len(sample),
        "estimated_violations": estimated_violations,
        "violation_rate": rate,
        "violation_ci_low": max(0.0, rate - z * rate_se),
        "violation_ci_high": min(1.0, rate + z * rate_se),
        "estimated_exposure": estimated_exposure,
        "exposure_ci_low": max(0.0, estimated_exposure - z * exp_se),
        "exposure_ci_high": estimated_exposure + z * exp_se,
        "strata": rows,
    }
