from pydantic import BaseModel, Field

class SimulationRequest(BaseModel):
    n_decisions: int = Field(default=10000, ge=100, le=250000)
    audit_budget: int = Field(default=500, ge=20, le=25000)
    inject_drift: bool = False
    drift_strength: float = Field(default=0.15, ge=0.01, le=0.8)
    random_seed: int = 42
