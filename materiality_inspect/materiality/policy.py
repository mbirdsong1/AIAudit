import pandas as pd

def audit_all_decisions(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    # A violation is either an approval that policy disallows or a denial policy allows.
    out["violation"] = out["agent_approved"] != out["policy_allows"]
    out["violation_type"] = "Compliant"
    out.loc[out["agent_approved"] & ~out["policy_allows"], "violation_type"] = "Improper approval"
    out.loc[~out["agent_approved"] & out["policy_allows"], "violation_type"] = "Improper denial"
    # Exposure is modeled as transaction amount; this is a proxy, not realized loss.
    out["exposure"] = out["amount"].where(out["violation"], 0.0)
    out["risk_band"] = pd.cut(
        out["amount"], bins=[0, 50, 150, 500, float("inf")],
        labels=["Low", "Medium", "High", "Critical"], include_lowest=True
    ).astype(str)
    return out
