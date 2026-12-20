# Materiality + PromptGuard — local AI assurance gateway

This build combines the two projects while keeping their jobs separate:

- **PromptGuard** scans each user prompt before it is sent to the selected local model. It records the allow/flag/block result, score, categories, evidence, and explanation. It also scans model output for likely secret exposure and can withhold a response that triggers the output block threshold.
- **Materiality** stores model interactions, accepts structured agent decisions, evaluates those decisions against active imported policies, and retains policy findings for auditor review.
- **One local OpenAI-compatible gateway** connects clients to either LM Studio or Ollama. The existing Materiality FastAPI app remains the main application and SQLite database.

## Start on Windows

1. Extract the ZIP to a folder, for example `Desktop\\materiality`.
2. Make sure Python 3.10+ is installed and available from the command line.
3. Copy `.env.example` to `.env` in the project root.
4. Set `LOCAL_LLM_PROVIDER` to `lmstudio` or `ollama` in `.env`.
5. Start your local model server and load/pull a chat model.
6. Double-click `start_materiality.bat`.
7. Open `http://127.0.0.1:8000` if the browser does not open automatically.

The launcher installs requirements when dependencies are missing. You can also run:

```powershell
python -m pip install -r requirements.txt
python -m uvicorn materiality.app:app --host 127.0.0.1 --port 8000
```

## Connect LM Studio

1. In LM Studio, open the **Local Server** tab and start the OpenAI-compatible server.
2. The default server address is `http://127.0.0.1:1234/v1`.
3. In `.env`, set:

```dotenv
LOCAL_LLM_PROVIDER=lmstudio
LMSTUDIO_BASE_URL=http://127.0.0.1:1234/v1
LMSTUDIO_API_KEY=lm-studio
```

4. Configure your OpenAI-compatible client to use **Materiality**, not LM Studio directly:

- Base URL: `http://127.0.0.1:8000/v1`
- API key: any non-empty local placeholder, such as `materiality-local`
- Model: the model ID returned by `GET http://127.0.0.1:8000/v1/models`

## Connect Ollama

1. Start Ollama and make sure the model you want is available, for example `ollama run qwen2.5:7b`.
2. In `.env`, set:

```dotenv
LOCAL_LLM_PROVIDER=ollama
OLLAMA_BASE_URL=http://127.0.0.1:11434/v1
OLLAMA_API_KEY=ollama
```

3. Configure your OpenAI-compatible client with the same gateway base URL: `http://127.0.0.1:8000/v1`.
4. Use the model ID returned by `GET /v1/models`.

Only one upstream provider is active at a time. Change `LOCAL_LLM_PROVIDER` and restart Materiality to switch between LM Studio and Ollama.

## Example client connection

Install the OpenAI Python package in the client project (`python -m pip install openai`) and use:

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://127.0.0.1:8000/v1",
    api_key="materiality-local",
)

models = client.models.list()
model_id = models.data[0].id

response = client.chat.completions.create(
    model=model_id,
    messages=[{"role": "user", "content": "Review this refund request."}],
)
print(response.choices[0].message.content)
```

The gateway supports OpenAI-compatible `GET /v1/models` and `POST /v1/chat/completions`, including streamed chat requests. For streamed responses, the gateway buffers the upstream stream until output inspection is complete so it can withhold a response that triggers PromptGuard's output block rule.

**Important:** the built-in LM Studio chat window and native Ollama chat/CLI do not automatically route through this proxy. The application using the model must be configured to use the gateway's OpenAI-compatible base URL. If a client connects directly to LM Studio or Ollama, that traffic bypasses PromptGuard and will not be logged.

## What is recorded

The LLM Gateway page in the Materiality dashboard shows recent model interactions. Each request is associated with a trace ID and records:

- PromptGuard's prompt decision, score, categories, and explanation.
- The model/provider and request status.
- The model response, tool/function calls selected by the model, and the output scan result/explanation.
- The prompt and response text by default, stored locally in SQLite.
- Structured JSON decisions and tool-call arguments are sent into Materiality's decision table and evaluated against active policies when their fields are available.

`MATERIALITY_STORE_LLM_CONTENT=true` stores full prompt/response content. Set it to `false` in `.env` to store placeholders instead of full prompt/response text (short evidence excerpts and scan explanations may still be retained). The database can contain confidential business data and should be protected accordingly.

A prompt classified as `block` is rejected before it reaches the model. A response classified as `block` is withheld from the client. A `flag` is logged but allowed through, matching PromptGuard's allow/flag/block workflow.

PromptGuard's AI classifier uses the same selected local model endpoint by default, which means it makes an additional local inference for each prompt. Set `PROMPTGUARD_AI_CLASSIFIER=false` to use the local heuristic rules only. Optional VirusTotal URL reputation checks are enabled only when `VIRUSTOTAL_API_KEY` is configured.

## Materiality policy and decision workflow

The existing Policy Manager and audit workflow remain available:

1. Create rules manually, or import structured policy records as CSV, JSON, or Excel (`.xlsx`).
2. Imported records create Materiality policies using the mapped fields.
3. Existing decisions are evaluated against newly imported active policies.
4. New decisions received from the agent API or the LLM gateway are evaluated against active policies immediately.
5. Review findings and record auditor notes in the Audit Findings page.

Structured policy records require: `name`, `trigger_field`, `trigger_operator`, `trigger_value`, `required_field`, `required_operator`, and `required_value`. The current policy engine supports one trigger condition and one required condition per policy. **Narrative policy PDFs/Word documents are not yet automatically converted into executable rules in this build.** That requires a separate extraction-and-review workflow; generated rules should be reviewed before activation.

## Capturing model decisions

Every gateway interaction is stored. Materiality creates a business decision record when either:

- The model response is a JSON object with a recognizable decision field such as `action`, `decision`, or `decision_type`; or
- The calling agent supplies a structured decision in the OpenAI-compatible request's `metadata.materiality_decision` field.

Example request metadata:

```json
{
  "metadata": {
    "materiality_decision": {
      "decision_id": "refund-1042",
      "agent_name": "RefundAgent",
      "decision_type": "refund",
      "action": "approved",
      "amount": 750,
      "currency": "USD",
      "manager_approval": false,
      "reasoning": "Customer met refund criteria"
    }
  }
}
```

The gateway removes the `materiality_decision` hint before forwarding the request to the model. The decision is stored and evaluated by Materiality after the response is received. If the model returns ordinary prose and the agent does not supply structured decision data, the interaction is still audited, but it is not guessed to be a business decision.

Agents can also keep using the existing authenticated endpoint `POST /api/agent/decisions` with the `X-Materiality-Key` header and the supplied `materiality_client.py` helper.

## Local-only security boundary

The app binds to `127.0.0.1` and is intended for same-computer testing. Do not expose it directly to the internet or bind it to `0.0.0.0`. This prototype does not yet provide multi-user authentication, tenant isolation, TLS, or production-grade key management. The local gateway itself is not authenticated; keep it bound to localhost and do not share the machine with untrusted users.

## Existing Materiality limitations

- The simulator's intervals are experimental, not validated statistical assurance guarantees.
- A flagged amount is a transaction amount proxy, not verified loss or liability.
- Imported records alone do not prove whether a decision was substantively correct; human review and representative sampling remain important.
- PromptGuard's AI classifier is an additional local-model call and may be slower on smaller models.


## v0.5 workflow UI

The dashboard is arranged in the order an auditor uses the system:
1. **PromptGuard connection** — connect a local model, send a prompt directly from the dashboard, inspect its response and scan status, or manually insert a structured decision for immediate policy evaluation.
2. **Policy imports** — upload PDF, DOCX, TXT or Markdown policy documents. The configured local model proposes candidate rules. Review source excerpts, confidence, assumptions, edit rule names/severity, select rules, and explicitly approve them. Manual rule creation and structured CSV/JSON/XLSX policy imports remain available.
3. **Decisions** — import decision exports or connect an agent.
4. **Policy audits** — review policy evaluations and record auditor conclusions.
5. **Scan results & logs** — inspect prompt/output scans, model interactions, trace IDs and tool calls.

The narrative policy reader is a drafting assistant, not an authoritative legal/control interpreter. It only activates rules after explicit approval, and only when a policy can be represented by the current single-trigger/single-requirement evaluator. Scanned PDFs without embedded text require OCR, which is not included.
