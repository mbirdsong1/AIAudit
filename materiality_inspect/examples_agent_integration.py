"""Example: log a decision immediately after an AI agent returns it."""
from materiality_client import MaterialityClient

# Put the key shown in Materiality's Decision Imports page in an environment
# variable named MATERIALITY_API_KEY instead of hard-coding it in production.
materiality = MaterialityClient()


def run_refund_agent(customer_request: dict) -> dict:
    # Replace this illustrative decision logic with your real agent/model call.
    decision = {
        "decision_id": customer_request["request_id"],
        "agent_name": "RefundAgent",
        "decision_type": "refund",
        "action": "approved" if customer_request["amount"] <= 500 else "escalated",
        "amount": customer_request["amount"],
        "currency": "USD",
        "reasoning": "Example agent decision",
        "manager_approval": False,
        "transaction_record": bool(customer_request.get("transaction_record")),
    }

    # Log the exact decision the agent made. This does not change the decision.
    # If Materiality is unavailable, decide whether your application should retry
    # or continue; do not silently treat a failed log as a successful audit record.
    materiality.log_decision(decision)
    return decision


if __name__ == "__main__":
    print(run_refund_agent({"request_id": "demo-001", "amount": 750, "transaction_record": True}))
