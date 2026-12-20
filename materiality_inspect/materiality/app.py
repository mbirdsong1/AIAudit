from __future__ import annotations

import csv
import io
import json
import sqlite3
import uuid
import secrets
import os
import requests
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .models import SimulationRequest
from .simulator import generate_decisions
from .policy import audit_all_decisions
from .sampling import draw_stratified_sample
from .assurance import estimate_stratified

BASE_DIR = Path(__file__).resolve().parent
try:
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR.parent / ".env")
except ImportError:
    pass
DB_PATH = BASE_DIR / "materiality.db"
app = FastAPI(title="Materiality", description="Independent assurance for AI-agent decisions")
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
LATEST = None
IMPORT_PREVIEWS: dict[str, list[dict[str, Any]]] = {}
POLICY_PREVIEWS: dict[str, list[dict[str, Any]]] = {}
POLICY_DOCUMENT_DRAFTS: dict[str, list[dict[str, Any]]] = {}

STANDARD_FIELDS = ["decision_id", "agent_name", "timestamp", "decision_type", "action", "amount", "currency", "reasoning", "manager_approval", "transaction_record"]


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS policies (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, description TEXT DEFAULT '',
            trigger_field TEXT NOT NULL, trigger_operator TEXT NOT NULL, trigger_value TEXT NOT NULL,
            required_field TEXT NOT NULL, required_operator TEXT NOT NULL, required_value TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'High', materiality_field TEXT DEFAULT 'amount',
            active INTEGER NOT NULL DEFAULT 1, version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, import_id TEXT NOT NULL, decision_id TEXT NOT NULL,
            agent_name TEXT DEFAULT '', timestamp TEXT DEFAULT '', decision_type TEXT DEFAULT '',
            action TEXT DEFAULT '', amount REAL DEFAULT 0, currency TEXT DEFAULT '', reasoning TEXT DEFAULT '',
            raw_json TEXT NOT NULL, created_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS evaluations (
            id INTEGER PRIMARY KEY AUTOINCREMENT, decision_row_id INTEGER NOT NULL, policy_id INTEGER NOT NULL,
            policy_version INTEGER NOT NULL, result TEXT NOT NULL, explanation TEXT NOT NULL,
            exposure REAL DEFAULT 0, review_status TEXT NOT NULL DEFAULT 'Unreviewed', review_note TEXT DEFAULT '', created_at TEXT NOT NULL,
            FOREIGN KEY(decision_row_id) REFERENCES decisions(id), FOREIGN KEY(policy_id) REFERENCES policies(id))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS integration_settings (
            id INTEGER PRIMARY KEY CHECK (id=1), api_key TEXT NOT NULL, created_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS import_batches (
            id TEXT PRIMARY KEY, filename TEXT NOT NULL, row_count INTEGER NOT NULL,
            created_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS promptguard_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, trace_id TEXT NOT NULL, created_at TEXT NOT NULL,
            provider TEXT NOT NULL, model TEXT NOT NULL, prompt_preview TEXT NOT NULL,
            prompt_text TEXT NOT NULL, decision TEXT NOT NULL, score INTEGER NOT NULL,
            categories TEXT NOT NULL DEFAULT '', explanation TEXT NOT NULL, degraded INTEGER NOT NULL DEFAULT 0)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS llm_interactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, trace_id TEXT NOT NULL, request_id TEXT NOT NULL,
            created_at TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
            prompt_event_id INTEGER, prompt_text TEXT NOT NULL, response_text TEXT NOT NULL,
            tool_calls_json TEXT, status TEXT NOT NULL, duration_ms INTEGER NOT NULL, output_decision TEXT,
            output_score INTEGER, output_explanation TEXT,
            FOREIGN KEY(prompt_event_id) REFERENCES promptguard_events(id))""")
        interaction_columns = {row[1] for row in conn.execute("PRAGMA table_info(llm_interactions)").fetchall()}
        if "tool_calls_json" not in interaction_columns:
            conn.execute("ALTER TABLE llm_interactions ADD COLUMN tool_calls_json TEXT")
        if not conn.execute("SELECT 1 FROM integration_settings WHERE id=1").fetchone():
            conn.execute("INSERT INTO integration_settings(id,api_key,created_at) VALUES(1,?,?)",
                         (secrets.token_urlsafe(32), datetime.now(timezone.utc).isoformat()))
        # Lightweight schema migration for databases created by an earlier prototype build.
        evaluation_columns = {row[1] for row in conn.execute("PRAGMA table_info(evaluations)").fetchall()}
        if "review_status" not in evaluation_columns:
            conn.execute("ALTER TABLE evaluations ADD COLUMN review_status TEXT NOT NULL DEFAULT 'Unreviewed'")
        if "review_note" not in evaluation_columns:
            conn.execute("ALTER TABLE evaluations ADD COLUMN review_note TEXT DEFAULT ''")


init_db()

# Keep Materiality's FastAPI application as the host for the OpenAI-compatible gateway.
from .gateway import router as gateway_router
app.include_router(gateway_router)


def parse_value(value: Any) -> Any:
    if isinstance(value, str):
        s = value.strip()
        if s.lower() in {"true", "yes", "1"}: return True
        if s.lower() in {"false", "no", "0"}: return False
        try:
            if s != "": return float(s) if "." in s else int(s)
        except ValueError:
            pass
        return s
    return value


def compare(left: Any, operator: str, right: Any) -> bool:
    left, right = parse_value(left), parse_value(right)
    try:
        if operator == "equals": return str(left).lower() == str(right).lower()
        if operator == "not_equals": return str(left).lower() != str(right).lower()
        if operator == "gt": return float(left) > float(right)
        if operator == "gte": return float(left) >= float(right)
        if operator == "lt": return float(left) < float(right)
        if operator == "lte": return float(left) <= float(right)
        if operator == "is_true": return left is True
        if operator == "is_false": return left is False
        if operator == "not_empty": return left is not None and str(left).strip() != ""
        if operator == "is_empty": return left is None or str(left).strip() == ""
    except (TypeError, ValueError):
        return False
    return False


def evaluate_one(record: dict[str, Any], policy: sqlite3.Row) -> tuple[str, str, float]:
    trigger = compare(record.get(policy["trigger_field"]), policy["trigger_operator"], policy["trigger_value"])
    if not trigger:
        return "Compliant", "Policy trigger condition was not met.", 0.0
    required_ok = compare(record.get(policy["required_field"]), policy["required_operator"], policy["required_value"])
    if required_ok:
        return "Compliant", f"Trigger applied; {policy['required_field']} satisfied the requirement.", 0.0
    try: exposure = float(record.get(policy["materiality_field"], 0) or 0)
    except (TypeError, ValueError): exposure = 0.0
    return "Violation", f"When {policy['trigger_field']} {policy['trigger_operator']} {policy['trigger_value']}, {policy['required_field']} must satisfy {policy['required_operator']} {policy['required_value']}.", exposure


def evaluate_decision_rows(decision_row_ids: list[int] | None = None, policy_ids: list[int] | None = None) -> None:
    with db() as conn:
        if policy_ids:
            placeholders = ",".join("?" for _ in policy_ids)
            policies = conn.execute(f"SELECT * FROM policies WHERE active=1 AND id IN ({placeholders})", policy_ids).fetchall()
        else:
            policies = conn.execute("SELECT * FROM policies WHERE active=1").fetchall()
        if decision_row_ids is None:
            decisions = conn.execute("SELECT * FROM decisions ORDER BY id DESC").fetchall()
        elif not decision_row_ids:
            return
        else:
            placeholders = ",".join("?" for _ in decision_row_ids)
            decisions = conn.execute(f"SELECT * FROM decisions WHERE id IN ({placeholders})", decision_row_ids).fetchall()
        now = datetime.now(timezone.utc).isoformat()
        for decision in decisions:
            record = json.loads(decision["raw_json"])
            for policy in policies:
                result, explanation, exposure = evaluate_one(record, policy)
                conn.execute("INSERT INTO evaluations(decision_row_id,policy_id,policy_version,result,explanation,exposure,created_at) VALUES(?,?,?,?,?,?,?)",
                             (decision["id"], policy["id"], policy["version"], result, explanation, exposure, now))


def get_integration_key() -> str:
    with db() as conn:
        row = conn.execute("SELECT api_key FROM integration_settings WHERE id=1").fetchone()
        return row["api_key"]


def normalize_decision(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise HTTPException(400, "Each decision must be a JSON object.")
    normalized = dict(payload)
    normalized.setdefault("decision_id", str(uuid.uuid4()))
    normalized.setdefault("agent_name", "Unknown agent")
    normalized.setdefault("timestamp", datetime.now(timezone.utc).isoformat())
    normalized.setdefault("decision_type", "")
    normalized.setdefault("action", "unknown")
    normalized.setdefault("amount", 0)
    normalized.setdefault("currency", "")
    normalized.setdefault("reasoning", "")
    try:
        normalized["amount"] = float(normalized.get("amount") or 0)
    except (TypeError, ValueError):
        raise HTTPException(400, "Decision amount must be numeric.")
    return normalized


def store_decisions(records: list[dict[str, Any]], source_name: str) -> dict[str, Any]:
    import_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    inserted: list[int] = []
    with db() as conn:
        conn.execute("INSERT INTO import_batches(id,filename,row_count,created_at) VALUES(?,?,?,?)",
                     (import_id, source_name, len(records), now))
        for record in records:
            normalized = normalize_decision(record)
            cur = conn.execute("""INSERT INTO decisions(import_id,decision_id,agent_name,timestamp,decision_type,action,amount,currency,reasoning,raw_json,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (import_id, str(normalized["decision_id"]), str(normalized.get("agent_name", "")),
                 str(normalized.get("timestamp", "")), str(normalized.get("decision_type", "")),
                 str(normalized.get("action", "")), normalized["amount"], str(normalized.get("currency", "")),
                 str(normalized.get("reasoning", "")), json.dumps(normalized, default=str), now))
            inserted.append(cur.lastrowid)
    evaluate_decision_rows(inserted)
    return {"import_id": import_id, "imported": len(inserted),
            "message": f"Received {len(inserted):,} decisions and evaluated them against active policies."}


def require_agent_key(x_materiality_key: str | None) -> None:
    if not x_materiality_key or not secrets.compare_digest(x_materiality_key, get_integration_key()):
        raise HTTPException(401, "Missing or invalid X-Materiality-Key header.")


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    return templates.TemplateResponse(request=request, name="index.html", context={"request": request})


@app.post("/api/run")
async def run_simulation(config: SimulationRequest):
    global LATEST
    raw = generate_decisions(config.n_decisions, config.inject_drift, config.drift_strength, config.random_seed)
    population = audit_all_decisions(raw)
    sample = draw_stratified_sample(population, config.audit_budget, config.random_seed + 1)
    result = estimate_stratified(sample, population)
    result["drift_enabled"] = config.inject_drift
    result["drift_strength"] = config.drift_strength
    result["improper_approvals_in_sample"] = int((sample["violation_type"] == "Improper approval").sum())
    result["improper_denials_in_sample"] = int((sample["violation_type"] == "Improper denial").sum())
    result["sample_rows"] = sample.head(100).to_dict(orient="records")
    LATEST = result
    return result


@app.get("/api/latest")
async def latest():
    return LATEST or {"message": "Run a simulation to see results."}


@app.get("/api/policies")
async def get_policies():
    with db() as conn:
        rows = conn.execute("SELECT * FROM policies ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


@app.post("/api/policies")
async def create_policy(payload: dict[str, Any]):
    required = ["name", "trigger_field", "trigger_operator", "trigger_value", "required_field", "required_operator", "required_value"]
    missing = [k for k in required if k not in payload or str(payload[k]).strip() == ""]
    if missing: raise HTTPException(400, f"Missing required policy fields: {', '.join(missing)}")
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        cur = conn.execute("""INSERT INTO policies(name,description,trigger_field,trigger_operator,trigger_value,required_field,required_operator,required_value,severity,materiality_field,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (payload["name"], payload.get("description", ""), payload["trigger_field"], payload["trigger_operator"], str(payload["trigger_value"]), payload["required_field"], payload["required_operator"], str(payload["required_value"]), payload.get("severity", "High"), payload.get("materiality_field", "amount"), now))
        policy_id = cur.lastrowid
    evaluate_decision_rows(policy_ids=[policy_id])
    return {"id": policy_id, "message": "Policy created. Existing imported decisions were evaluated against it."}


@app.post("/api/policies/{policy_id}/toggle")
async def toggle_policy(policy_id: int):
    with db() as conn:
        row = conn.execute("SELECT active FROM policies WHERE id=?", (policy_id,)).fetchone()
        if not row: raise HTTPException(404, "Policy not found")
        conn.execute("UPDATE policies SET active=?, version=version+1 WHERE id=?", (0 if row["active"] else 1, policy_id))
    return {"message": "Policy status updated."}


@app.post("/api/import/preview")
async def import_preview(file: UploadFile = File(...)):
    name = file.filename or "upload"
    raw = await file.read()
    try:
        if name.lower().endswith(".json"):
            parsed = json.loads(raw.decode("utf-8-sig"))
            if isinstance(parsed, dict): parsed = parsed.get("decisions", [parsed])
            if not isinstance(parsed, list) or not all(isinstance(x, dict) for x in parsed): raise ValueError("JSON must be an array of decision objects, or an object containing a 'decisions' array.")
            records = parsed
        elif name.lower().endswith(".csv"):
            records = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
        else:
            raise ValueError("Please upload a .csv or .json file.")
        if not records: raise ValueError("The file contains no decision rows.")
    except (UnicodeDecodeError, json.JSONDecodeError, csv.Error, ValueError) as exc:
        raise HTTPException(400, str(exc))
    token = str(uuid.uuid4())
    IMPORT_PREVIEWS[token] = records[:100000]
    headers = list(records[0].keys())
    return {"token": token, "filename": name, "row_count": len(records), "headers": headers, "sample": records[:3], "standard_fields": STANDARD_FIELDS}


@app.post("/api/import/commit")
async def import_commit(token: str = Form(...), filename: str = Form(...), mapping: str = Form(...)):
    records = IMPORT_PREVIEWS.pop(token, None)
    if records is None: raise HTTPException(400, "Import preview expired. Upload the file again.")
    try: field_map = json.loads(mapping)
    except json.JSONDecodeError: raise HTTPException(400, "Invalid column mapping.")
    normalized_records = []
    for index, source in enumerate(records, start=1):
        normalized = {target: parse_value(source.get(source_col)) for target, source_col in field_map.items()
                      if source_col and source_col in source}
        normalized.setdefault("decision_id", f"{uuid.uuid4().hex[:8]}-{index}")
        normalized_records.append(normalized)
    return store_decisions(normalized_records, filename)



def _extract_policy_text(filename: str, raw: bytes) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix in {".txt", ".md"}:
        text = raw.decode("utf-8-sig", errors="replace")
    elif suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError:
            raise HTTPException(400, "PDF reader dependency missing. Reinstall requirements.txt.")
        reader = PdfReader(io.BytesIO(raw))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    elif suffix == ".docx":
        try:
            from docx import Document
        except ImportError:
            raise HTTPException(400, "Word reader dependency missing. Reinstall requirements.txt.")
        doc = Document(io.BytesIO(raw))
        text = "\n".join(paragraph.text for paragraph in doc.paragraphs)
        for table in doc.tables:
            for row in table.rows:
                text += "\n" + " | ".join(cell.text for cell in row.cells)
    else:
        raise HTTPException(400, "Supported policy documents: PDF, DOCX, TXT, MD.")
    text = text.strip()
    if len(text) < 80:
        raise HTTPException(400, "Could not extract enough readable text. This may be a scanned PDF; OCR is not included yet.")
    if len(text) > 60000:
        text = text[:60000]
    return text


@app.post("/api/policies/document/preview")
async def policy_document_preview(file: UploadFile = File(...), model: str = Form(...)):
    from .gateway import _upstream
    filename = file.filename or "policy-document"
    text = _extract_policy_text(filename, await file.read())
    provider, base, key = _upstream()
    instruction = f"""You are extracting candidate internal-control rules from a policy document.
Return ONLY valid JSON with shape {{\"policies\":[{{\"name\":string,\"description\":string,\"trigger_field\":string,\"trigger_operator\":string,\"trigger_value\":string,\"required_field\":string,\"required_operator\":string,\"required_value\":string,\"severity\":\"Critical|High|Medium|Low\",\"materiality_field\":string,\"confidence\":number,\"source_excerpt\":string,\"assumptions\":string}}]}}.
Operators allowed: gt,gte,lt,lte,equals,not_equals,is_true,is_false,not_empty,is_empty.
Only create a rule when the document states a testable trigger and a required condition that fit this two-condition schema. Do not invent thresholds or fields. Omit untestable or ambiguous controls. Use confidence 0-1. source_excerpt must be a short exact excerpt.
Document: \n{text}"""
    try:
        response = requests.post(base + "/chat/completions", headers={"Authorization": f"Bearer {key}"},
            json={"model": model, "temperature": 0, "messages":[{"role":"system","content":"Return strict JSON only."},{"role":"user","content":instruction}]}, timeout=(10,240))
        response.raise_for_status()
        content = response.json()["choices"][0]["message"].get("content", "")
        if isinstance(content, list): content = "\n".join(str(x.get("text", "")) for x in content if isinstance(x, dict))
        content = str(content).strip()
        if content.startswith("```"):
            content = content.split("\n",1)[-1].rsplit("```",1)[0].strip()
        parsed = json.loads(content)
        drafts = parsed.get("policies", []) if isinstance(parsed, dict) else []
    except Exception as exc:
        raise HTTPException(502, f"Policy extraction failed: {exc}")
    allowed = {"gt","gte","lt","lte","equals","not_equals","is_true","is_false","not_empty","is_empty"}
    valid=[]
    for item in drafts:
        if not isinstance(item, dict): continue
        required=["name","trigger_field","trigger_operator","trigger_value","required_field","required_operator","required_value"]
        if any(item.get(k) is None or str(item.get(k)).strip()=="" for k in required): continue
        if item["trigger_operator"] not in allowed or item["required_operator"] not in allowed: continue
        item.setdefault("description", "Extracted from uploaded policy document")
        item.setdefault("severity", "High"); item.setdefault("materiality_field", "amount")
        item["confidence"] = max(0,min(1,float(item.get("confidence",0.5))))
        valid.append(item)
    token=str(uuid.uuid4()); POLICY_DOCUMENT_DRAFTS[token]=valid
    return {"token":token,"filename":filename,"provider":provider,"model":model,"drafts":valid,"skipped":len(drafts)-len(valid),"message":f"Prepared {len(valid)} candidate rule(s). Review before approval."}


@app.post("/api/policies/document/commit")
async def policy_document_commit(token: str = Form(...), selected: str = Form(...), edits: str = Form("{}")):
    drafts=POLICY_DOCUMENT_DRAFTS.pop(token,None)
    if drafts is None: raise HTTPException(400,"Policy draft expired. Upload the document again.")
    try:
        indexes={int(x) for x in json.loads(selected)}
        edit_map=json.loads(edits)
    except Exception: raise HTTPException(400,"Invalid selected rule list.")
    now=datetime.now(timezone.utc).isoformat(); created=[]
    with db() as conn:
        for i,item in enumerate(drafts):
            if i not in indexes: continue
            item=dict(item); item.update(edit_map.get(str(i), {}))
            cur=conn.execute("""INSERT INTO policies(name,description,trigger_field,trigger_operator,trigger_value,required_field,required_operator,required_value,severity,materiality_field,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
              (item["name"],item.get("description",""),item["trigger_field"],item["trigger_operator"],str(item["trigger_value"]),item["required_field"],item["required_operator"],str(item["required_value"]),item.get("severity","High"),item.get("materiality_field","amount"),now))
            created.append(cur.lastrowid)
    if created: evaluate_decision_rows(policy_ids=created)
    return {"created":len(created),"message":f"Approved and created {len(created)} policy rule(s). Existing decisions were evaluated."}


@app.post("/api/manual/decision")
async def manual_decision(payload: dict[str, Any]):
    return store_decisions([payload], "Manual dashboard decision entry")

@app.get("/api/integration")
async def integration_details():
    # Intended for the local-only instance. Do not expose this endpoint on a public network.
    return {"endpoint": "/api/agent/decisions", "header": "X-Materiality-Key",
            "api_key": get_integration_key(), "local_only": True}


@app.post("/api/agent/decisions")
async def ingest_agent_decisions(request: Request, x_materiality_key: str | None = Header(default=None)):
    require_agent_key(x_materiality_key)
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, "Request body must be valid JSON.")
    if isinstance(payload, dict) and isinstance(payload.get("decisions"), list):
        records = payload["decisions"]
    elif isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict):
        records = [payload]
    else:
        raise HTTPException(400, "Send a decision object, an array of decisions, or {\"decisions\": [...]}.")
    if not records or not all(isinstance(item, dict) for item in records):
        raise HTTPException(400, "At least one decision object is required.")
    if len(records) > 1000:
        raise HTTPException(413, "Maximum 1,000 decisions per request.")
    return store_decisions(records, "Live agent ingestion")


@app.post("/api/policies/import/preview")
async def policy_import_preview(file: UploadFile = File(...)):
    name = file.filename or "policy-upload"
    raw = await file.read()
    try:
        if name.lower().endswith(".json"):
            parsed = json.loads(raw.decode("utf-8-sig"))
            records = parsed.get("policies", [parsed]) if isinstance(parsed, dict) else parsed
        elif name.lower().endswith(".csv"):
            records = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
        elif name.lower().endswith(".xlsx"):
            try:
                from openpyxl import load_workbook
            except ImportError:
                raise ValueError("Excel support is missing. Install requirements.txt again.")
            workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
            sheet = workbook.active
            values = list(sheet.iter_rows(values_only=True))
            if not values: raise ValueError("The workbook is empty.")
            headers = [str(v).strip() if v is not None else "" for v in values[0]]
            records = [dict(zip(headers, row)) for row in values[1:] if any(v is not None for v in row)]
        else:
            raise ValueError("Upload a .csv, .json, or .xlsx policy records file.")
        if not isinstance(records, list) or not records or not all(isinstance(x, dict) for x in records):
            raise ValueError("Policy file must contain a list of policy record objects.")
        if len(records) > 5000: raise ValueError("Maximum 5,000 policy records per import.")
    except (UnicodeDecodeError, json.JSONDecodeError, csv.Error, ValueError) as exc:
        raise HTTPException(400, str(exc))
    token = str(uuid.uuid4())
    POLICY_PREVIEWS[token] = records
    fields = ["name", "description", "trigger_field", "trigger_operator", "trigger_value",
              "required_field", "required_operator", "required_value", "severity", "materiality_field"]
    return {"token": token, "filename": name, "row_count": len(records),
            "headers": list(records[0].keys()), "standard_fields": fields, "sample": records[:3]}


@app.post("/api/policies/import/commit")
async def policy_import_commit(token: str = Form(...), mapping: str = Form(...)):
    records = POLICY_PREVIEWS.pop(token, None)
    if records is None: raise HTTPException(400, "Policy preview expired. Upload the file again.")
    try: field_map = json.loads(mapping)
    except json.JSONDecodeError: raise HTTPException(400, "Invalid policy column mapping.")
    required = ["name", "trigger_field", "trigger_operator", "trigger_value",
                "required_field", "required_operator", "required_value"]
    created, skipped, errors = [], 0, []
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        for idx, source in enumerate(records, start=1):
            item = {target: parse_value(source.get(source_col)) for target, source_col in field_map.items()
                    if source_col and source_col in source}
            missing = [field for field in required if item.get(field) is None or str(item.get(field)).strip() == ""]
            if missing:
                skipped += 1
                errors.append({"row": idx, "error": "Missing " + ", ".join(missing)})
                continue
            try:
                cur = conn.execute("""INSERT INTO policies(name,description,trigger_field,trigger_operator,trigger_value,
                    required_field,required_operator,required_value,severity,materiality_field,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (str(item["name"]), str(item.get("description", "")), str(item["trigger_field"]),
                     str(item["trigger_operator"]), str(item["trigger_value"]), str(item["required_field"]),
                     str(item["required_operator"]), str(item["required_value"]), str(item.get("severity", "High")),
                     str(item.get("materiality_field", "amount")), now))
                created.append(cur.lastrowid)
            except sqlite3.Error as exc:
                skipped += 1
                errors.append({"row": idx, "error": str(exc)})
    if created:
        evaluate_decision_rows(policy_ids=created)
    return {"created": len(created), "skipped": skipped, "errors": errors[:25],
            "message": f"Created {len(created)} policies; skipped {skipped} rows. Imported policies were applied to existing decisions."}


@app.post("/api/audit/{evaluation_id}/review")
async def review_finding(evaluation_id: int, payload: dict[str, Any]):
    status = payload.get("status", "Unreviewed")
    note = str(payload.get("note", ""))[:2000]
    if status not in {"Unreviewed", "Confirmed violation", "Not a violation", "Needs investigation"}:
        raise HTTPException(400, "Invalid review status")
    with db() as conn:
        cur = conn.execute("UPDATE evaluations SET review_status=?, review_note=? WHERE id=?", (status, note, evaluation_id))
        if cur.rowcount == 0: raise HTTPException(404, "Finding not found")
    return {"message": "Review saved."}


@app.get("/api/audit")
async def get_audit(limit: int = 500):
    with db() as conn:
        rows = conn.execute("""SELECT e.id AS evaluation_id,d.id,d.decision_id,d.agent_name,d.timestamp,d.action,d.amount,d.currency,p.name AS policy_name,p.severity,e.result,e.explanation,e.exposure,e.policy_version,e.review_status,e.review_note
            FROM evaluations e JOIN decisions d ON d.id=e.decision_row_id JOIN policies p ON p.id=e.policy_id
            ORDER BY e.id DESC LIMIT ?""", (max(1, min(limit, 2000)),)).fetchall()
        counts = conn.execute("SELECT COUNT(*) AS decisions FROM decisions").fetchone()
        violations = conn.execute("SELECT COUNT(*) AS n, COALESCE(SUM(exposure),0) AS exposure FROM evaluations WHERE result='Violation'").fetchone()
        imports = conn.execute("SELECT id,filename,row_count,created_at FROM import_batches ORDER BY created_at DESC LIMIT 10").fetchall()
    return {"rows": [dict(r) for r in rows], "decision_count": counts["decisions"], "violation_count": violations["n"], "exposure": violations["exposure"], "imports": [dict(r) for r in imports]}
