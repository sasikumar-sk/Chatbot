from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional, Any
from pathlib import Path
from datetime import datetime, timezone
from threading import RLock
import json, uuid

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
LOCK = RLock()

def now():
    return datetime.now(timezone.utc).isoformat()

def read_json(name):
    path = DATA_DIR / f"{name}.json"
    if not path.exists():
        with LOCK:
            path.write_text("[]", encoding="utf-8")
    with LOCK:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            backup = path.with_suffix(".corrupt.json")
            backup.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
            path.write_text("[]", encoding="utf-8")
            return []

def write_json(name, value):
    path = DATA_DIR / f"{name}.json"
    tmp = path.with_suffix(".json.tmp")
    with LOCK:
        tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

def audit(action, details, actor="demo-user"):
    rows = read_json("audit_logs")
    rows.append({"id": f"AU-{uuid.uuid4().hex[:8]}", "action": action, "details": details, "actor": actor, "timestamp": now()})
    write_json("audit_logs", rows)

def envelope(data=None, message="OK", success=True):
    return {"success": success, "message": message, "data": data, "error": None if success else message, "correlation_id": uuid.uuid4().hex, "timestamp": now()}

app = FastAPI(title="Takeda Data Product Agent", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

class ChatRequest(BaseModel):
    conversation_id: Optional[str] = None
    message: str
    user_id: str = "alex.morgan"
    context: dict[str, Any] = {}

class RequestCreate(BaseModel):
    name: str
    type: str = "Onboarding"
    dataset_name: str
    requester: str = "Alex Morgan"

class WorkflowCreate(BaseModel):
    dataset_id: Optional[str] = None
    dataset_name: str

class ApprovalAction(BaseModel):
    comments: str = ""

class IntegrationExecute(BaseModel):
    scenario: str = "success"

CAPABILITIES = {
    "CAT-01": "DiscoverAssets", "CAT-02": "AssessMetadataGaps", "CAT-03": "AcquireTechnicalMetadata",
    "CAT-04": "ReuseExistingMetadata", "CAT-05": "EnrichBusinessMetadata", "CAT-06": "AssociateBusinessContext",
    "CAT-07": "ResolveAssetOwnership", "CAT-08": "AssessGovernanceRequirements", "CAT-09": "AssessLineage",
    "CAT-10": "AssessDataQualityContext", "CAT-11": "ValidateMetadataReadiness", "CAT-12": "MaintainMetadata"
}

@app.get("/api/health")
def health():
    return envelope({"status":"healthy","mode":"SIMULATED","service":"Takeda Data Product Agent"}, "Backend healthy")

@app.get("/api/dashboard/summary")
def dashboard():
    datasets = read_json("datasets")
    return envelope({"datasets":len(datasets),"requests":len(read_json("requests")),"pending_approvals":sum(a["status"]=="Pending" for a in read_json("approvals")),"notifications":sum(not n["read"] for n in read_json("notifications"))})

@app.post("/api/chat/new")
def new_chat():
    cid = f"CONV-{uuid.uuid4().hex[:8]}"
    rows = read_json("conversations")
    rows.append({"id":cid,"title":"New conversation","messages":[],"context":{},"updated_at":now()})
    write_json("conversations", rows)
    audit("conversation_created", {"conversation_id":cid})
    return envelope({"conversation_id":cid})

def discover_assets(query):
    datasets = read_json("datasets")
    if isinstance(query, dict):
        request = query
    else:
        request = {"object_name": query or ""}

    full_name = str(request.get("unity_full_name") or request.get("full_name") or "").strip()
    asset_id = str(request.get("cdgc_asset_id") or request.get("asset_id") or "").strip()
    source = str(request.get("source") or "").strip()
    object_name = str(request.get("object_name") or request.get("name") or "").strip()
    asset_type = str(request.get("asset_type") or "").strip()
    column_name = str(request.get("column_name") or "").strip()

    # Step 1: normalize caller input into deterministic search keys.
    if not object_name and full_name:
        object_name = full_name.split(".")[-1]
    search_keys = {
        "unity_full_name": full_name or None,
        "cdgc_asset_id": asset_id or None,
        "source": source or None,
        "object_name": object_name or None,
        "asset_type": asset_type or None,
        "column_name": column_name or None,
    }
    evidence_time = now()
    q = object_name.lower()
    full = full_name.lower()
    broad_search = not any((full, asset_id, q, source, column_name))

    def score(dataset):
        name = str(dataset.get("name","")).lower()
        table = str(dataset.get("table","")).lower()
        if asset_id and dataset.get("id","").lower() == asset_id.lower():
            return "exact", 100, ["cdgc_asset_id"]
        if full and table == full:
            return "exact", 100, ["unity_full_name"]
        if q and name == q:
            return "exact", 100, ["object_name"]
        if source and source.lower() in str(dataset.get("system","")).lower():
            if q and q in name:
                return "strong", 90, ["source","object_name"]
        if q and q in name:
            return "strong", 85, ["object_name"]
        if full and full in table:
            return "strong", 85, ["unity_full_name"]
        if column_name:
            columns = [c.get("name","").lower() for c in dataset.get("technical_metadata",{}).get("columns",[])]
            if column_name.lower() in columns:
                return "strong", 80, ["column_name"]
        if q and (q in table or table.endswith(q)):
            return "candidate", 65, ["object_name"]
        return "candidate", 50, ["name_similarity"]

    cdgc_datasets = [d for d in datasets if d.get("system","").lower()=="cdgc"]
    unity_datasets = [d for d in datasets if d.get("technical_metadata")]
    cdgc_matches = []
    for dataset in cdgc_datasets:
        match_type, score_value, keys = score(dataset)
        if broad_search or (asset_id or q or source or column_name) and (
            (asset_id and dataset.get("id","").lower()==asset_id.lower()) or
            (q and (q in dataset.get("name","").lower() or q in dataset.get("table","").lower())) or
            (source and source.lower() in dataset.get("system","").lower()) or
            (column_name and any(c.get("name","").lower()==column_name.lower() for c in dataset.get("technical_metadata",{}).get("columns",[])))
        ):
            cdgc_matches.append({"source":"CDGC","asset_id":dataset["id"],"name":dataset["name"],
                "found":True,"identifier":dataset["id"],"match_type":match_type,"score":score_value,
                "metadata_references":{"domain":dataset.get("domain"),"owner":dataset.get("owner"),"glossary":[]},
                "evidence":{"keys":keys,"read_at":evidence_time}})
    unity_matches = []
    for dataset in unity_datasets:
        match_type, score_value, keys = score(dataset)
        if broad_search or (full or asset_id or q or source or column_name) and (
            (full and dataset.get("table","").lower()==full) or
            (q and (q in dataset.get("name","").lower() or q in dataset.get("table","").lower())) or
            (source and source.lower() in dataset.get("system","").lower()) or
            (column_name and any(c.get("name","").lower()==column_name.lower() for c in dataset.get("technical_metadata",{}).get("columns",[])))
        ):
            unity_matches.append({"source":"Unity Catalog","full_name":dataset.get("table"),"name":dataset["name"],
                "found":True,"identifier":dataset.get("table"),"match_type":match_type,"score":score_value,
                "technical_metadata":dataset.get("technical_metadata"),"owner":dataset.get("owner"),"tags":[],"has_lineage":False,
                "evidence":{"keys":keys,"read_at":evidence_time}})

    # Step 3: reconcile source hits and rank. CDGC is authoritative for governance decisions.
    ranked = sorted(cdgc_matches + unity_matches, key=lambda m: m["score"], reverse=True)
    unique_names = {m.get("name","").lower() for m in ranked}
    if len(ranked)==0:
        overall = "not_found"
    elif len(ranked)>1 and len(unique_names)>1:
        overall = "needs_choice"
    else:
        overall = "found"

    return {
        "search_keys":{k:v for k,v in search_keys.items() if v},
        "overall_result":overall,
        "cdgc":[{k:v for k,v in m.items() if k!="source"} for m in cdgc_matches],
        "unity_catalog":unity_matches,
        "ranked_matches":ranked,
        "cdgc_decides":True,
        "disclaimer":"SIMULATED read-only discovery; no metastore search.",
    }

def create_onboarding_workflow(name: str, dataset_id=None):
    rows = read_json("workflows")
    item = {"id":f"WF-{uuid.uuid4().hex[:8]}","type":"Onboarding","dataset_id":dataset_id,"dataset_name":name,
            "status":"In progress","stage":"Discovery","readiness":"Discovered" if dataset_id else "Not started",
            "history":[{"stage":"Discovery","status":"Started","timestamp":now()}],"updated_at":now()}
    rows.append(item)
    write_json("workflows", rows)
    audit("onboarding_started", item)
    return item

ONBOARDING_STAGES = [
    ("Discovery","CAT-01","Dataset discovery"),
    ("Discovered","CAT-03","Technical metadata acquired"),
    ("Profiled","CAT-08","Governance requirements identified"),
    ("Gap Assessment","CAT-02","Metadata gaps assessed"),
    ("Evidence","CAT-09/CAT-10","Lineage and data quality evidence collected"),
    ("Ownership","CAT-07","Ownership confirmed"),
    ("Contextual","CAT-04/CAT-05/CAT-06","Business context associated"),
    ("Governed","CAT-12","Governed classifications maintained"),
    ("Ready","CAT-11","Readiness validated"),
    ("Completed","Mirror","Enterprise Metastore mirror refreshed"),
]

def advance_onboarding(workflow):
    if workflow.get("status") in ("Cancelled","Completed","Failed","Waiting for setup","Waiting for approval"):
        return workflow
    stage = workflow.get("stage","Discovery")
    names = [s[0] for s in ONBOARDING_STAGES]
    try:
        index = names.index(stage)
    except ValueError:
        index = 0
    if index >= len(ONBOARDING_STAGES) - 1:
        workflow["stage"]="Completed"
        workflow["status"]="Completed"
        workflow["readiness"]="Ready"
    else:
        next_stage = ONBOARDING_STAGES[index + 1]
        workflow["stage"]=next_stage[0]
        workflow["readiness"]=next_stage[0]
        workflow["status"]="In progress"
        if next_stage[0]=="Discovery":
            workflow["status"]="In progress"
        if next_stage[0]=="Governed":
            workflow["status"]="Pending approval"
        elif next_stage[0]=="Ready":
            workflow["status"]="In progress"
        workflow.setdefault("stage_outputs",{})[next_stage[0]]={
            "capability":next_stage[1],
            "summary":next_stage[2],
            "timestamp":now(),
            "mode":"SIMULATED"
        }
    if workflow["stage"]=="Governed":
        workflow["next_action"]="Approve governed classifications in Approval Centre"
    elif workflow["stage"]=="Ready":
        workflow["next_action"]="Assign review cadence and approve any readiness exception"
    elif workflow["stage"]=="Completed":
        workflow["next_action"]="Open completed workflow and reports"
    else:
        workflow["next_action"]="Continue to the next onboarding stage"
    workflow["history"].append({"stage":workflow["stage"],"status":workflow["status"],"timestamp":now(),"capability":next((s[1] for s in ONBOARDING_STAGES if s[0]==workflow["stage"]),None)})
    workflow["updated_at"]=now()
    return workflow

REMEDIATION_STAGES = [
    ("Asset identified","CAT-01"),
    ("Gap Assessment","CAT-08/CAT-02"),
    ("Current Readiness","CAT-11"),
    ("Ownership","CAT-07"),
    ("Fix Preparation","CAT-04/CAT-05"),
    ("Approved Changes","CAT-06/CAT-12"),
    ("Recheck","CAT-11"),
    ("Completed","Mirror"),
]

def advance_remediation(workflow):
    if workflow.get("status") in ("Cancelled","Completed","Failed"):
        return workflow
    stage=workflow.get("stage","Gap Assessment")
    names=[s[0] for s in REMEDIATION_STAGES]
    try:
        index=names.index(stage)
    except ValueError:
        index=-1
    if index>=len(REMEDIATION_STAGES)-1:
        workflow["stage"]="Completed"
        workflow["status"]="Completed"
        workflow["readiness"]="Ready"
    else:
        next_stage=REMEDIATION_STAGES[index+1]
        workflow["stage"]=next_stage[0]
        workflow["status"]="In progress"
        workflow["readiness"]=next_stage[0]
        workflow.setdefault("stage_outputs",{})[next_stage[0]]={
            "capability":next_stage[1],
            "timestamp":now(),
            "mode":"SIMULATED"
        }
    if workflow["stage"]=="Approved Changes":
        workflow["next_action"]="Review and approve metadata fixes"
    elif workflow["stage"]=="Recheck":
        workflow["next_action"]="Recheck readiness and resolve remaining gaps"
    elif workflow["stage"]=="Completed":
        workflow["next_action"]="Refresh metastore mirror and notify reporter"
    else:
        workflow["next_action"]="Continue remediation"
    workflow["history"].append({"stage":workflow["stage"],"status":workflow["status"],"timestamp":now(),"capability":next((s[1] for s in REMEDIATION_STAGES if s[0]==workflow["stage"]),None)})
    workflow["updated_at"]=now()
    return workflow

def advance_workflow(workflow):
    if workflow.get("type")== "Remediation":
        return advance_remediation(workflow)
    return advance_onboarding(workflow)

def find_workflow(workflow_id):
    return next((w for w in read_json("workflows") if w["id"]==workflow_id),None)

def create_remediation_workflow(name: str, dataset_id=None):
    rows = read_json("workflows")
    item = {"id":f"WF-{uuid.uuid4().hex[:8]}","type":"Remediation","dataset_id":dataset_id,"dataset_name":name,
            "status":"In progress","stage":"Gap Assessment","readiness":"Remediation",
            "history":[{"stage":"Gap Assessment","status":"Started","timestamp":now()}],"updated_at":now()}
    rows.append(item)
    write_json("workflows", rows)
    audit("remediation_started", item)
    return item

@app.post("/api/chat/message")
def chat(req: ChatRequest):
    rows = read_json("conversations")
    cid = req.conversation_id
    conv = next((c for c in rows if c["id"] == cid), None)
    if not conv:
        cid = f"CONV-{uuid.uuid4().hex[:8]}"
        conv = {"id":cid,"title":"New conversation","messages":[],"context":{},"updated_at":now()}
        rows.append(conv)
    text = req.message.lower()
    intent = "general"
    structured = {}
    datasets = read_json("datasets")
    if any(word in text for word in ("continue","next","advance","resume")):
        intent="workflow_progress"
        rows=read_json("workflows")
        active=next((w for w in reversed(rows) if w["status"] not in ("Cancelled","Completed")),None)
        if active:
            if active.get("status")=="Pending approval":
                structured={"workflow":active,"approval_required":True}
                assistant=f"Workflow {active['id']} is waiting for governed classification approval; use Approval Centre."
            else:
                advance_workflow(active)
                write_json("workflows",rows)
                audit("workflow_advanced",{"workflow_id":active["id"],"stage":active["stage"]})
                structured={"workflow":active}
                assistant=f"Workflow {active['id']} is now at {active['stage']}. Status: {active['status']}."
        else:
            structured={}
            assistant="There is no active workflow to advance."
    elif "onboard" in text or "onboarding" in text:
        intent = "new_onboarding"
        name = next((d["name"] for d in datasets if d["name"].lower() in text), "New Dataset")
        match = next((d for d in datasets if d["name"].lower() in text), None)
        discovery = discover_assets(name)
        cdgc_matches=[m for m in discovery["cdgc"]]
        if cdgc_matches:
            workflow=create_remediation_workflow(name,match["id"] if match else None)
            structured={"dataset_name":name,"discovery":discovery,"workflow":workflow,"handover":"remediation"}
            assistant=f"CAT-01 found {name} in CDGC. New onboarding is stopped and handed over to existing dataset remediation."
        elif discovery["overall_result"]=="not_found":
            workflow=create_onboarding_workflow(name,None)
            workflow["status"]="Waiting for setup"; workflow["stage"]="Unity Catalog setup"; workflow["readiness"]="Waiting for setup"
            workflow["history"].append({"stage":"Unity Catalog setup","status":"Waiting for setup","timestamp":now()})
            rows=read_json("workflows"); rows[-1]=workflow; write_json("workflows",rows)
            structured={"dataset_name":name,"discovery":discovery,"workflow":workflow}
            assistant=f"No match was found in CDGC or Unity Catalog. The request is waiting for Databricks platform setup."
        else:
            workflow = create_onboarding_workflow(name, match["id"] if match else None)
            structured = {"dataset_name":name,"discovery":discovery,"workflow":workflow}
            assistant = f"I started onboarding for {name}. CAT-01 discovery is complete; review the CDGC and Unity Catalog evidence below."
    elif "remedi" in text:
        intent = "existing_dataset_remediation"
        structured = {"datasets":[d for d in datasets if d["status"] in ("Partial","Remediation")]}
        assistant = "I found datasets with metadata gaps. Select one to begin remediation."
    elif "discover" in text or "search" in text or "dataset" in text:
        intent = "dataset_discovery"
        term = next((d["name"] for d in datasets if d["name"].lower() in text), "")
        found = [d for d in datasets if term.lower() in d["name"].lower()] if term else datasets
        discovery = discover_assets(term or "")
        structured = {"datasets":found,"discovery":discovery}
        assistant = f"CAT-01 discovery returned {len(found)} local dataset candidate(s). The governed and Databricks views are shown side by side."
    elif "approval" in text:
        intent = "approval_management"
        structured = {"approvals":read_json("approvals")}
        assistant = "Here are the current approval tasks."
    elif "integration" in text:
        intent = "integration_monitoring"
        structured = {"integrations":read_json("integrations")}
        assistant = "Here is the integration centre status. All displayed integrations are simulated."
    else:
        assistant = "I can help with dataset discovery, onboarding, remediation, approvals, readiness, or integrations. What would you like to do?"
    conv["messages"].append({"role":"user","content":req.message,"timestamp":now()})
    conv["messages"].append({"role":"assistant","content":assistant,"timestamp":now(),"structured_response":structured,"intent":intent})
    conv["title"] = req.message[:60]
    conv["context"] = req.context
    conv["updated_at"] = now()
    write_json("conversations", rows)
    audit("chat_message", {"conversation_id":cid,"intent":intent})
    return envelope({"conversation_id":cid,"assistant_message":assistant,"intent":intent,"workflow_id":structured.get("workflow",{}).get("id"),"request_id":None,"execution_status":"completed","structured_response":structured,"available_actions":["Discover datasets","Start onboarding","View approvals"]})

@app.get("/api/chat/history/{conversation_id}")
def chat_history(conversation_id: str):
    conv = next((c for c in read_json("conversations") if c["id"] == conversation_id), None)
    if not conv: raise HTTPException(404, "Conversation not found")
    return envelope(conv)

@app.post("/api/requests")
def create_request(req: RequestCreate):
    rows = read_json("requests")
    item = {"id":f"REQ-{uuid.uuid4().hex[:8]}","name":req.name,"type":req.type,"dataset_name":req.dataset_name,"requester":req.requester,"status":"Submitted","created_at":now()}
    rows.append(item); write_json("requests", rows); audit("request_created", item)
    return envelope(item)

@app.get("/api/requests")
def requests(): return envelope(read_json("requests"))

@app.get("/api/requests/{request_id}")
def request_one(request_id: str):
    item = next((r for r in read_json("requests") if r["id"]==request_id), None)
    if not item: raise HTTPException(404,"Request not found")
    return envelope(item)

@app.get("/api/datasets")
def datasets(q: Optional[str]=Query(None)): 
    rows=read_json("datasets")
    return envelope([d for d in rows if not q or q.lower() in d["name"].lower() or q.lower() in d["table"].lower()])

@app.get("/api/datasets/{dataset_id}")
def dataset_one(dataset_id: str):
    item=next((d for d in read_json("datasets") if d["id"]==dataset_id),None)
    if not item: raise HTTPException(404,"Dataset not found")
    return envelope(item)

@app.post("/api/datasets/discover")
def discover(payload: dict):
    term=(payload.get("query") or "").lower()
    rows=[d for d in read_json("datasets") if term in d["name"].lower() or term in d["table"].lower()]
    audit("dataset_discovery",{"query":term,"count":len(rows)})
    return envelope(rows)

@app.post("/api/workflows/onboarding")
def onboarding(req: WorkflowCreate):
    rows=read_json("workflows")
    item={"id":f"WF-{uuid.uuid4().hex[:8]}","type":"Onboarding","dataset_id":req.dataset_id,"dataset_name":req.dataset_name,"status":"In progress","stage":"Discovery","history":[{"stage":"Discovery","status":"Started","timestamp":now()}],"updated_at":now()}
    rows.append(item); write_json("workflows",rows); audit("onboarding_started",item)
    return envelope(item)

@app.post("/api/workflows/remediation")
def remediation(req: WorkflowCreate):
    rows = read_json("workflows")
    item = {"id": f"WF-{uuid.uuid4().hex[:8]}", "type": "Remediation", "dataset_id": req.dataset_id,
            "dataset_name": req.dataset_name, "status": "In progress", "stage": "Gap Assessment",
            "history": [{"stage": "Gap Assessment", "status": "Started", "timestamp": now()}], "updated_at": now()}
    rows.append(item)
    write_json("workflows", rows)
    audit("remediation_started", item)
    return envelope(item)

@app.get("/api/workflows")
def workflows():
    return envelope(read_json("workflows"))

@app.get("/api/workflows/{workflow_id}")
def workflow_one(workflow_id:str):
    item=next((w for w in read_json("workflows") if w["id"]==workflow_id),None)
    if not item: raise HTTPException(404,"Workflow not found")
    return envelope(item)

@app.post("/api/workflows/{workflow_id}/advance")
def workflow_advance(workflow_id:str):
    rows=read_json("workflows")
    item=next((w for w in rows if w["id"]==workflow_id),None)
    if not item: raise HTTPException(404,"Workflow not found")
    if item["status"]=="Pending approval":
        return envelope(item,"Governed classification approval is required",False)
    advance_workflow(item)
    write_json("workflows",rows)
    audit("workflow_advanced",{"workflow_id":workflow_id,"stage":item["stage"]})
    return envelope(item)

@app.post("/api/workflows/{workflow_id}/resume")
def workflow_resume(workflow_id:str):
    rows=read_json("workflows"); item=next((w for w in rows if w["id"]==workflow_id),None)
    if not item: raise HTTPException(404,"Workflow not found")
    item["status"]="In progress"; item["history"].append({"stage":"Resumed","status":"Started","timestamp":now()}); write_json("workflows",rows)
    return envelope(item)

@app.post("/api/workflows/{workflow_id}/cancel")
def workflow_cancel(workflow_id:str):
    rows=read_json("workflows"); item=next((w for w in rows if w["id"]==workflow_id),None)
    if not item: raise HTTPException(404,"Workflow not found")
    item["status"]="Cancelled"; item["history"].append({"stage":"Cancelled","status":"Completed","timestamp":now()}); write_json("workflows",rows)
    return envelope(item)

def acquire_technical_metadata(payload):
    full_name=str(payload.get("unity_full_name") or payload.get("full_name") or "").strip()
    if not full_name:
        return {"overall":"failed","reason":"Unity Catalog full name is required","catalog_source":None,"approval":None,"job":None,"asset":None,"evidence":{"read_at":now()}}
    parts=full_name.lower().split(".")
    catalog=parts[0] if parts else ""
    schema=parts[1] if len(parts)>1 else ""
    sources=read_json("catalog_sources")
    covered=None
    for source in sources:
        if not source.get("approved"):
            continue
        for pattern in source.get("filters",[]):
            pattern_catalog=pattern.split(".")[0].lower()
            if pattern_catalog=="*" or pattern_catalog==catalog:
                covered=source
                break
        if covered:
            break

    scenario=str(payload.get("scenario") or "covered_completed").lower()
    if not covered:
        approval={"id":f"APR-SRC-{uuid.uuid4().hex[:8]}","type":"Catalog source or filter change","approver":"CDGC catalog admin","status":"Pending","created_at":now()}
        approvals=read_json("approvals")
        approvals.append({"id":approval["id"],"dataset_id":payload.get("dataset_id"),"dataset_name":payload.get("dataset_name") or full_name,
                          "type":approval["type"],"requested_by":"Data Product Agent","status":"Pending",
                          "summary":f"Approve Databricks catalog source/filter for {full_name}.","created_at":now()})
        write_json("approvals",approvals)
        return {"overall":"waiting_for_approval","catalog_source":None,"approval":approval,
                "job":None,"asset":None,"evidence":{"reason":"No approved covering catalog source","read_at":now()}}
    if scenario=="filter_excludes":
        approval={"id":f"APR-SRC-{uuid.uuid4().hex[:8]}","type":"Catalog source filter change","approver":"CDGC catalog admin","status":"Pending","created_at":now()}
        return {"overall":"waiting_for_approval","catalog_source":{"id":covered["id"],"name":covered["name"],"status":"Filter excludes object"},
                "approval":approval,"job":None,"asset":None,"evidence":{"full_name":full_name,"read_at":now()}}

    jobs=read_json("catalog_jobs")
    running=next((j for j in jobs if j.get("source_id")==covered["id"] and j.get("status")=="Running"),None)
    if running:
        job=running
    else:
        status_map={
            "covered_completed":"Completed",
            "completed":"Completed",
            "completed_with_errors":"Completed with Errors",
            "failed":"Failed",
            "canceled":"Canceled",
            "skipped":"Skipped",
        }
        job_status=status_map.get(scenario,"Completed")
        job={"id":f"JOB-{uuid.uuid4().hex[:8]}","source_id":covered["id"],"source_name":covered["name"],
             "status":job_status,"capabilities":["metadata_extraction"],"full_extraction":True,
             "counts":{"tables":1,"views":0,"columns":3},"started_at":now(),"finished_at":now() if job_status!="Running" else None,
             "log_reference":None if job_status=="Completed" else f"mock://jobs/{covered['id']}/{scenario}"}
        jobs.append(job)
        write_json("catalog_jobs",jobs)
        job=jobs[-1]

    dataset=next((d for d in read_json("datasets") if d.get("table","").lower()==full_name.lower()),None)
    if job["status"]=="Completed" and dataset:
        asset={"cdgc_asset_id":dataset["id"],"unity_full_name":full_name}
        overall="Discovered"
    elif job["status"]=="Completed":
        asset=None
        overall="not_landed"
    else:
        asset=None
        overall="failed" if job["status"] in ("Failed","Canceled","Skipped") else "not_landed"
    source_output={"id":covered["id"],"name":covered["name"],"status":"reused","approved":True}
    return {"overall":overall,"catalog_source":source_output,"approval":None,"job":job,"asset":asset,
            "evidence":{"full_name":full_name,"identity":"mock-read-write-service","read_at":now(),
                        "confirmation":"CDGC search" if asset else "No confirming CDGC asset"}}

def get_cdgc_value(dataset, attribute):
    aliases={
        "core.description":"description",
        "core.name":"name",
        "stakeholders.owner":"owner",
        "domain":"domain",
    }
    if attribute in aliases:
        return dataset.get(aliases[attribute])
    parts=attribute.split(".")
    value=dataset
    for part in parts:
        if isinstance(value, dict):
            value=value.get(part)
        else:
            return None
    return value

def assess_metadata_gaps(dataset_id, requirements):
    dataset=next((d for d in read_json("datasets") if d["id"]==dataset_id),None)
    if not dataset_id or not requirements:
        return {"overall":"cannot_assess","reason":"CDGC asset ID and CAT-08 requirements are required","gaps":[],"summary":{"by_type":{},"by_state":{}}}
    if not dataset:
        return {"overall":"cannot_assess","reason":"Asset not found in CDGC","gaps":[],"summary":{"by_type":{},"by_state":{}}}

    unity=dataset.get("technical_metadata") or {}
    unity_columns=unity.get("columns",[])
    gaps=[]
    read_at=now()
    for requirement in requirements:
        requirement_id=requirement.get("requirementId") or requirement.get("requirement_id")
        attribute=requirement.get("attribute")
        if not requirement_id or not attribute:
            continue
        level=requirement.get("level","asset")
        check=requirement.get("check")
        state=requirement.get("state","Contextual")
        source=requirement.get("source","Metadata Standard")
        cdgc_value=get_cdgc_value(dataset,attribute)
        unity_signal=None
        gap_type=None
        required_action=None
        if level=="column" and attribute=="core.description":
            cdgc_column_count=len(unity_columns)
            cdgc_described=sum(1 for c in unity_columns if c.get("description") or c.get("comment"))
            unity_described=sum(1 for c in unity_columns if c.get("comment"))
            unity_signal=f"{unity_described} of {len(unity_columns)} comments"
            threshold=float(requirement.get("threshold",1.0))
            if check=="coverage" and cdgc_column_count and cdgc_described/cdgc_column_count < threshold:
                gap_type="Incomplete" if cdgc_described>0 else "Missing"
                required_action="Complete the rest" if cdgc_described>0 else "Provide column descriptions"
        elif check=="not_blank":
            if cdgc_value is None or cdgc_value=="":
                gap_type="Missing"
                required_action="Provide a value"
        elif check=="coverage":
            threshold=float(requirement.get("threshold",1.0))
            if level=="asset" and (cdgc_value is None or cdgc_value==""):
                gap_type="Missing"
                required_action="Provide a value"
        elif check=="allowed_values":
            allowed=requirement.get("allowed_values",[])
            if cdgc_value not in allowed:
                gap_type="Invalid" if cdgc_value not in (None,"") else "Invalid"
                required_action="Correct the value"
        elif check=="has_link":
            links=dataset.get(requirement.get("link_attribute","links"),[]) if isinstance(dataset.get(requirement.get("link_attribute","links"),[]),list) else []
            if not links:
                gap_type="Missing"
                required_action="Associate the required link"
        elif check=="approved_in_cdgc":
            if not cdgc_value:
                gap_type="Unapproved"
                required_action="Approve or set it in CDGC"
        elif check=="matches_unity_catalog":
            cdgc_names=[c.get("name") for c in unity_columns]
            unity_names=[c.get("name") for c in unity_columns]
            if sorted(cdgc_names)!=sorted(unity_names):
                gap_type="Out of sync"
                required_action="Refresh technical metadata"
        if gap_type:
            gaps.append({
                "requirement":{"id":requirement_id,"source":source},
                "asset_id":dataset_id,
                "column":None if level!="column" else requirement.get("column"),
                "attribute":attribute,
                "gap_type":gap_type,
                "evidence":{"cdgc":cdgc_value,"unity_catalog":unity_signal,"read_at":read_at},
                "required_action":required_action,
                "readiness_state":state,
            })
    by_type={}
    by_state={}
    for gap in gaps:
        by_type[gap["gap_type"]]=by_type.get(gap["gap_type"],0)+1
        by_state[gap["readiness_state"]]=by_state.get(gap["readiness_state"],0)+1
    return {"overall":"no_gaps" if not gaps else "gaps_found","gaps":gaps,
            "summary":{"by_type":by_type,"by_state":by_state}}

def enrich_business_metadata(payload):
    dataset_id=payload.get("dataset_id")
    open_gaps=payload.get("open_gaps") or []
    dataset=next((d for d in read_json("datasets") if d["id"]==dataset_id),None)
    if not open_gaps:
        return {"overall":"nothing_to_suggest","suggestions":[],"context_pack":None,"reason":"No open CAT-02 gaps supplied"}
    if not dataset:
        return {"overall":"requester_input_needed","suggestions":[],"context_pack":None,"reason":"Asset is missing"}

    requester_context=payload.get("requester_context") or {}
    if not dataset.get("domain") or not requester_context.get("intended_use"):
        missing=[]
        if not dataset.get("domain"): missing.append("domain")
        if not requester_context.get("intended_use"): missing.append("intended_use")
        return {"overall":"requester_input_needed","suggestions":[],"context_pack":None,"missing_inputs":missing}

    unity=dataset.get("technical_metadata") or {}
    columns=unity.get("columns",[])
    approved_terms=read_json("glossary")
    context_pack={
        "asset":{"id":dataset_id,"name":dataset.get("name"),"domain":dataset.get("domain")},
        "technical_names":[c.get("name") for c in columns],
        "technical_types":[c.get("type") for c in columns],
        "unity_comments":[c.get("comment") for c in columns if c.get("comment")],
        "approved_terms":[t.get("name") for t in approved_terms],
        "requester_intake":requester_context,
        "lineage_neighbours":[],
        "rows_read":0,
    }

    suggestions=[]
    near_duplicates=[]
    for gap in open_gaps:
        attribute=gap.get("attribute") or gap.get("gap",{}).get("attribute")
        gap_column=gap.get("column")
        if attribute=="core.description" or not attribute:
            text=f"{dataset.get('name')} — governed business dataset for {requester_context.get('intended_use','the approved business purpose')}."
            suggestion_type="description"
        elif "glossary" in str(attribute).lower():
            text=f"{dataset.get('name')} Business Term"
            suggestion_type="new_term"
        else:
            text=dataset.get("name","Asset")
            suggestion_type="business_name"

        normalized=text.lower()
        prohibited=("ssn","social security","password","credit card number")
        near=next((term for term in approved_terms if str(term.get("name","")).lower()==normalized or str(term.get("name","")).lower() in normalized),None)
        checks={
            "naming_standard":3<=len(text)<=120 and text[:1].isupper(),
            "length":10<=len(text)<=500,
            "no_personal_data":not any(token in normalized for token in prohibited),
            "not_near_duplicate":near is None,
        }
        if near:
            near_duplicates.append({"gap":gap,"approved_term":near,"reason":"Near duplicate; route to CAT-04"})
        if not all(checks.values()):
            continue
        suggestions.append({
            "gap":gap,
            "column":gap_column,
            "type":suggestion_type,
            "text":text,
            "evidence":{"context_pack":context_pack,"inputs":"mock MEA metadata-only context"},
            "confidence":0.82,
            "checks":checks,
            "status":"Suggested",
            "definition":f"Approved business meaning for {dataset.get('name')}." if suggestion_type=="new_term" else None,
        })

    review_package={"dataset_id":dataset_id,"suggestions":suggestions,"near_duplicates":near_duplicates,
                    "mea_version":"mock-MEA-1.0","packaged_at":now(),"cdgc_writes":0}
    stewardship=read_json("stewardship_suggestions")
    stewardship=[r for r in stewardship if r.get("dataset_id")!=dataset_id]
    stewardship.append(review_package)
    write_json("stewardship_suggestions",stewardship)
    audit("cat05_suggestions_packaged",{"dataset_id":dataset_id,"count":len(suggestions)})
    overall="suggestions_ready" if suggestions else ("nothing_to_suggest" if not near_duplicates else "reuse_candidate")
    return {"overall":overall,"suggestions":suggestions,"near_duplicates":near_duplicates,
            "context_pack":context_pack,"review_package":review_package}

def associate_business_context(payload):
    dataset_id=payload.get("dataset_id")
    dataset=next((d for d in read_json("datasets") if d["id"]==dataset_id),None)
    links=payload.get("links") or []
    if not dataset:
        return {"overall":"nothing_written","links":[],"reason":"Asset not found"}
    if not links:
        return {"overall":"nothing_written","links":[],"reason":"No links supplied"}

    stored_links=read_json("business_metadata")
    approved=read_json("approvals")
    glossary=read_json("glossary")
    results=[]
    for link in links:
        target_term_id=link.get("target_term_id") or link.get("term_id")
        target_domain_id=link.get("target_domain_id") or link.get("domain_id")
        source=link.get("source") or dataset_id
        link_type=link.get("type") or ("asset_to_term" if target_term_id else "asset_to_domain")
        existing=next((r for r in stored_links if r.get("source")==source and r.get("target_term_id")==target_term_id and r.get("target_domain_id")==target_domain_id),None)
        if existing:
            results.append({"source":source,"target":{"term_id":target_term_id,"domain_id":target_domain_id},"status":"already_there","basis":existing.get("basis"),"approval_reference":existing.get("approval_reference"),"evidence":{"read_back":True,"timestamp":now()}})
            continue

        basis=None
        approval_reference=link.get("approval_reference")
        if link_type=="asset_to_term" and target_term_id:
            term=next((t for t in glossary if t.get("id")==target_term_id),None)
            if not term or term.get("lifecycle")!="Published":
                results.append({"source":source,"target":{"term_id":target_term_id},"status":"rejected_by_checks","basis":"Target is not an approved Published term","approval_reference":approval_reference,"evidence":{"read_back":False,"timestamp":now()}})
                continue
            same_domain=str(term.get("domain","")).lower()==str(dataset.get("domain","")).lower()
            confidence=float(link.get("confidence") or 0)
            if same_domain and confidence>=85:
                basis="guardrail: Published term, >=85%, same domain"
            else:
                approval=next((a for a in approved if a.get("id")==approval_reference and a.get("status")=="Approved"),None)
                if not approval:
                    results.append({"source":source,"target":{"term_id":target_term_id},"status":"rejected_by_checks","basis":"Recorded approval required","approval_reference":approval_reference,"evidence":{"read_back":False,"timestamp":now()}})
                    continue
                basis=f"recorded approval {approval_reference}"
        elif link_type=="asset_to_domain":
            approval=next((a for a in approved if a.get("id")==approval_reference and a.get("status")=="Approved"),None)
            if not approval:
                results.append({"source":source,"target":{"domain_id":target_domain_id},"status":"rejected_by_checks","basis":"Domain link requires recorded approval","approval_reference":approval_reference,"evidence":{"read_back":False,"timestamp":now()}})
                continue
            basis=f"recorded approval {approval_reference}"
        else:
            results.append({"source":source,"target":{"term_id":target_term_id,"domain_id":target_domain_id},"status":"rejected_by_checks","basis":"Unsupported link type","approval_reference":approval_reference,"evidence":{"read_back":False,"timestamp":now()}})
            continue

        record={"dataset_id":dataset_id,"source":source,"target_term_id":target_term_id,"target_domain_id":target_domain_id,
                "link_type":link_type,"basis":basis,"approval_reference":approval_reference,"written_at":now()}
        stored_links.append(record)
        read_back=next((r for r in stored_links if r.get("source")==source and r.get("target_term_id")==target_term_id and r.get("target_domain_id")==target_domain_id),None)
        results.append({"source":source,"target":{"term_id":target_term_id,"domain_id":target_domain_id},"status":"written" if read_back else "failed",
                        "basis":basis,"approval_reference":approval_reference,"evidence":{"read_back":bool(read_back),"timestamp":now(),"before":None,"after":record}})
    write_json("business_metadata",stored_links)
    audit("cat06_links_associated",{"dataset_id":dataset_id,"count":sum(r["status"]=="written" for r in results)})
    written=sum(r["status"]=="written" for r in results)
    overall="linked" if written==len(results) and written>0 else ("partly_linked" if written>0 or any(r["status"]=="already_there" for r in results) else "nothing_written")
    return {"overall":overall,"links":results}

def assess_lineage(payload):
    dataset_id=payload.get("dataset_id")
    requirements=payload.get("lineage_requirements") or [
        r for r in (payload.get("requirements") or [])
        if "lineage" in str(r.get("attribute","")).lower() or "lineage" in str(r.get("requirementId","")).lower()
    ]
    if not dataset_id or not requirements:
        return {"overall":"cannot_assess","reason":"Dataset ID and CAT-08 lineage requirements are required","evidence":{},"gaps":[]}
    record=next((r for r in read_json("lineage") if r.get("dataset_id")==dataset_id),None)
    if not record:
        return {"overall":"no_lineage_observed","evidence":{"cdgc":None,"unity_catalog":None},"gaps":[],"reason":"Neither source returned lineage evidence"}

    cdgc_path=record.get("cdgc_path") or []
    unity_path=record.get("unity_table_lineage") or []
    unity_columns=record.get("unity_column_lineage") or {}
    read_at=now()
    gaps=[]
    for requirement in requirements:
        requirement_id=requirement.get("requirementId") or requirement.get("requirement_id")
        level=requirement.get("level","table")
        source_system=requirement.get("source_system")
        column=requirement.get("column")
        met=False
        gap_type=None
        action=None
        if not cdgc_path and not unity_path:
            gap_type="No lineage observed"
            action="Confirm the source with the requester"
        elif unity_path and not cdgc_path:
            gap_type="Not in CDGC"
            action="Rescan through CAT-03"
        elif level=="column" and column and column not in unity_columns:
            gap_type="Column level missing"
            action="Add column lineage for the required column"
        elif source_system and not any(source_system.lower() in str(p).lower() for p in cdgc_path):
            gap_type="No upstream to source"
            action="Add lineage for the missing hop"
        elif cdgc_path and any(str(p).startswith("external://") or "outside" in str(p).lower() for p in cdgc_path):
            gap_type="Broken hop"
            action="Add external or custom lineage"
        else:
            met=True
        if not met:
            gaps.append({"requirement":requirement_id,"level":level,"column":column,"gap_type":gap_type,
                         "required_action":action,"evidence":{"cdgc_path":cdgc_path,"unity_path":unity_path,
                         "unity_last_event":record.get("last_event"),"read_at":read_at}})
    if not cdgc_path and not unity_path:
        overall="no_lineage_observed"
    elif gaps:
        overall="lineage_gaps"
    else:
        overall="meets_requirements"
    audit("cat09_lineage_assessed",{"dataset_id":dataset_id,"overall":overall})
    return {"overall":overall,"evidence":{"cdgc_path":cdgc_path,"unity_table_lineage":unity_path,
            "unity_column_lineage":unity_columns,"unity_last_event":record.get("last_event"),"read_at":read_at},
            "gaps":gaps}

def assess_dq_context(payload):
    dataset_id=payload.get("dataset_id")
    requirements=payload.get("dq_requirements") or [
        r for r in (payload.get("requirements") or [])
        if "quality" in str(r.get("attribute","")).lower() or "dq" in str(r.get("requirementId","")).lower()
    ]
    if not dataset_id or not requirements:
        return {"overall":"cannot_assess","reason":"Dataset ID and CAT-08 data quality requirements are required","evidence":[],"gaps":[]}
    record=next((r for r in read_json("dq_evidence") if r.get("dataset_id")==dataset_id),None)
    occurrences=(record or {}).get("rule_occurrences") or []
    external=(record or {}).get("external_evidence") or []
    if not record or (not occurrences and not external):
        return {"overall":"no_evidence","evidence":[],"gaps":[{"requirement":r.get("requirementId"),"gap_type":"No rule","required_action":"CDQ creates or assigns rules"} for r in requirements]}

    gaps=[]
    evidence=[]
    allowed_age=int(payload.get("allowed_age_days",30))
    for requirement in requirements:
        requirement_id=requirement.get("requirementId") or requirement.get("requirement_id")
        column=requirement.get("column")
        dimension=requirement.get("dimension")
        target=requirement.get("target")
        matching=[o for o in occurrences if (not column or o.get("column")==column)]
        if not matching:
            external_match=any(str(e.get("rule","")).lower().find(str(column or "").lower())>=0 for e in external) if column else bool(external)
            gap_type="Evidence outside CDGC" if external_match else "No rule"
            gaps.append({"requirement":requirement_id,"column":column,"dimension":dimension,"gap_type":gap_type,
                         "required_action":"Import evidence into CDGC" if external_match else "CDQ adds or assigns rules",
                         "rule_occurrences":[],"source":"DQF/BRMS" if external_match else "None"})
            continue
        if dimension and not any(o.get("dimension")==dimension for o in matching):
            gaps.append({"requirement":requirement_id,"column":column,"dimension":dimension,"gap_type":"Dimension not covered",
                         "required_action":"Add rule for required dimension","rule_occurrences":[o.get("id") for o in matching],"source":"CDGC"})
            continue
        for occurrence in matching:
            latest=occurrence.get("latest") or {}
            score=latest.get("score")
            effective_target=target if target is not None else occurrence.get("target")
            evidence.append({"requirement":requirement_id,"rule_occurrence":occurrence.get("id"),"column":occurrence.get("column"),
                             "dimension":occurrence.get("dimension"),"latest_score":score,"target":effective_target,
                             "total_rows":latest.get("total_rows"),"failed_rows":latest.get("failed_rows"),
                             "run_date":latest.get("run_date"),"source":latest.get("source","CDGC")})
            stale=False
            run_date=str(latest.get("run_date",""))
            if run_date:
                try:
                    run_time=datetime.fromisoformat(run_date.replace("Z","+00:00"))
                    stale=(datetime.now(timezone.utc)-run_time).days>allowed_age
                except ValueError:
                    stale=True
            if effective_target is not None and score is not None and score<effective_target:
                gaps.append({"requirement":requirement_id,"column":column,"dimension":dimension,"gap_type":"Below target",
                             "required_action":"Review with data quality team","rule_occurrences":[occurrence.get("id")],"source":latest.get("source","CDGC")})
            elif stale:
                gaps.append({"requirement":requirement_id,"column":column,"dimension":dimension,"gap_type":"Stale",
                             "required_action":"Rerun or refresh evidence","rule_occurrences":[occurrence.get("id")],"source":latest.get("source","CDGC")})
            elif dimension and occurrence.get("dimension")!=dimension:
                gaps.append({"requirement":requirement_id,"column":column,"dimension":dimension,"gap_type":"Dimension not covered",
                             "required_action":"Add rule for required dimension","rule_occurrences":[occurrence.get("id")],"source":latest.get("source","CDGC")})
    overall="covered" if not gaps else "data_quality_gaps"
    audit("cat10_dq_assessed",{"dataset_id":dataset_id,"overall":overall})
    return {"overall":overall,"evidence":evidence,"gaps":gaps,"certification":"Not performed"}

def resolve_asset_ownership(payload):
    dataset_id=payload.get("dataset_id")
    dataset=next((d for d in read_json("datasets") if d["id"]==dataset_id),None)
    if not dataset:
        return {"overall":"unresolved","roles":[],"reason":"Asset not found"}
    users=read_json("users")
    active={u["name"]:u for u in users if u.get("active")}
    requester=payload.get("requester") or "Alex Morgan"
    domain_lead=payload.get("domain_lead") or "Priya Shah"
    unity_owner=(dataset.get("technical_metadata") or {}).get("owner") or dataset.get("owner")
    candidates={
        "Owner":{"person":requester,"source":"Requester/data producer","account_status":"Active" if requester in active else "Unknown"},
        "Data steward":{"person":domain_lead,"source":"Domain appointed person","account_status":"Active" if domain_lead in active else "Unknown"},
        "Domain lead or trustee":{"person":domain_lead,"source":"Enterprise Data Governance/domain appointment","account_status":"Active" if domain_lead in active else "Unknown"},
    }
    decisions={d.get("role"):d for d in (payload.get("decisions") or [])}
    roles=[]
    for role,candidate in candidates.items():
        decision=decisions.get(role)
        roles.append({"role":role,"proposed_person":candidate["person"],"source":candidate["source"],
                      "unity_catalog_owner_signal":unity_owner if role=="Owner" else None,
                      "account_status":candidate["account_status"],"decision":decision.get("decision","Pending") if decision else "Pending",
                      "decided_by":decision.get("decided_by") if decision else None,"decided_at":decision.get("decided_at") if decision else None})
    inactive=[r for r in roles if r["account_status"]!="Active"]
    if inactive:
        return {"overall":"escalated","roles":roles,"escalation":"Enterprise Data Governance"}
    if all(r["decision"]=="Confirmed" for r in roles):
        return {"overall":"confirmed","roles":roles}
    unresolved=[r for r in roles if r["decision"]=="Rejected"]
    if unresolved:
        return {"overall":"unresolved","roles":roles}
    return {"overall":"waiting_for_domain_lead","roles":roles}

def assess_governance_requirements(payload):
    dataset_id=payload.get("dataset_id")
    dataset=next((d for d in read_json("datasets") if d["id"]==dataset_id),None)
    if not dataset:
        return {"overall":"profile_incomplete","missing_inputs":["asset"],"profile":{},"tier":None,"requirements":[],"classification_recommendations":[]}
    facts=payload.get("profile") or payload
    profile_facts={}
    profile_facts["structured_or_unstructured"]=facts.get("structured_or_unstructured") or ("structured" if dataset.get("technical_metadata",{}).get("columns") else "unstructured")
    profile_facts["primary_or_secondary"]=facts.get("primary_or_secondary")
    profile_facts["gxp"]=facts.get("gxp")
    profile_facts["intended_use"]=facts.get("intended_use")
    profile_facts["risk"]=facts.get("risk") or "not_provided"
    profile_facts["classification"]=facts.get("classification") or "not_provided"
    missing=[k for k,v in profile_facts.items() if k!="structured_or_unstructured" and v in (None,"")]
    missing=[k for k in missing if k not in ("risk","classification")]
    if missing:
        return {"overall":"profile_incomplete","missing_inputs":missing,
                "profile":{k:{"value":v,"source":"requester" if k!="structured_or_unstructured" else "CDGC/Unity Catalog"} for k,v in profile_facts.items()},
                "tier":None,"requirements":[],"classification_recommendations":[]}
    if facts.get("metadata_standard_available") is False:
        return {"overall":"no_standard_yet","profile":{k:{"value":v,"source":"requester" if k!="structured_or_unstructured" else "CDGC/Unity Catalog"} for k,v in profile_facts.items()},
                "tier":None,"requirements":[],"classification_recommendations":[],"reason":"Metadata Standard rules are unavailable for this profile"}

    gxp=str(profile_facts["gxp"]).lower() in ("true","yes","gxp")
    secondary=str(profile_facts["primary_or_secondary"]).lower()=="secondary"
    if gxp:
        tier="Tier 1"
        tier_rule="GxP data requires Tier 1"
    elif secondary:
        tier="Tier 2"
        tier_rule="Secondary data requires Tier 2"
    else:
        tier="Tier 3"
        tier_rule="Default primary data profile uses Tier 3"
    requirements=[
        {"requirementId":"MS-ASSET-DESC","level":"asset","attribute":"core.description","check":"not_blank","threshold":1.0,"state":"Contextual","source":"Metadata Standard","standard_version":"mock-MS-1.0"},
        {"requirementId":"MS-DOMAIN","level":"asset","attribute":"domain","check":"not_blank","state":"Contextual","source":"Metadata Standard","standard_version":"mock-MS-1.0"},
        {"requirementId":"MS-OWNER","level":"asset","attribute":"stakeholders.owner","check":"not_blank","state":"Governed","source":"Metadata Standard","standard_version":"mock-MS-1.0"},
        {"requirementId":"MS-COL-DESC","level":"column","attribute":"core.description","check":"coverage","threshold":1.0,"state":"Contextual","source":"Metadata Standard","standard_version":"mock-MS-1.0"},
    ]
    if secondary:
        requirements += [{"requirementId":"MS-CONTRACT","level":"asset","attribute":"contract_id","check":"not_blank","state":"Ready","source":"Metadata Standard","standard_version":"mock-MS-1.0"},
                         {"requirementId":"MS-VENDOR","level":"asset","attribute":"vendor","check":"not_blank","state":"Ready","source":"Metadata Standard","standard_version":"mock-MS-1.0"}]
    if gxp:
        requirements += [{"requirementId":"MS-GXP-CURATION","level":"asset","attribute":"gxp_curation","check":"not_blank","state":"Ready","source":"Metadata Standard","standard_version":"mock-MS-1.0"}]
    names=[c.get("name","").lower() for c in dataset.get("technical_metadata",{}).get("columns",[])]
    classifications=[]
    if any("email" in n or "ssn" in n or "patient" in n for n in names):
        classifications.append({"flag":"PII","recommendation":"Review for PII","evidence":"Sensitivity signal in technical column names","confidence":0.78})
    classifications.append({"flag":"candidate_CDE","recommendation":"Data steward review","evidence":"Profiled column names and asset domain","confidence":0.70})
    return {"overall":"requirements_set","profile":{k:{"value":v,"source":"requester" if k!="structured_or_unstructured" else "CDGC/Unity Catalog"} for k,v in profile_facts.items()},
            "tier":{"name":tier,"rule":tier_rule},"requirements":requirements,
            "classification_recommendations":classifications,"standard_version":"mock-MS-1.0"}

def validate_metadata_readiness(payload):
    dataset_id=payload.get("dataset_id")
    requirements=payload.get("requirements") or []
    dataset=next((d for d in read_json("datasets") if d["id"]==dataset_id),None)
    if not dataset_id or not requirements:
        return {"overall":"cannot_assess","reason":"Dataset ID and CAT-08 requirements are required","state":"Unknown","gates":[],"remaining_gaps":[],"exceptions":{"in_force":[],"requested":[]},"review_cadence":payload.get("review_cadence"),"standard_version":None,"evidence_gathered_at":now()}

    gap_assessment=assess_metadata_gaps(dataset_id,requirements)
    gaps=gap_assessment.get("gaps") or []
    evidence_gathered_at=now()
    stale=False
    asset_changed=payload.get("asset_last_changed_at")
    evidence_times=payload.get("evidence_timestamps") or {}
    if asset_changed:
        try:
            changed=datetime.fromisoformat(str(asset_changed).replace("Z","+00:00"))
            for timestamp in evidence_times.values():
                if timestamp:
                    evidence_time=datetime.fromisoformat(str(timestamp).replace("Z","+00:00"))
                    if evidence_time<changed:
                        stale=True
        except (TypeError,ValueError):
            stale=True

    exceptions=payload.get("exceptions") or []
    in_force=[]
    requested=[]
    now_dt=datetime.now(timezone.utc)
    for exception in exceptions:
        if exception.get("approved") is True:
            expiry=exception.get("expiry")
            unexpired=True
            if expiry:
                try:
                    unexpired=datetime.fromisoformat(str(expiry).replace("Z","+00:00"))>=now_dt
                except ValueError:
                    unexpired=False
            if unexpired:
                in_force.append(exception)
            else:
                requested.append(exception)
        else:
            requested.append(exception)
    exempt_requirements={e.get("requirement") for e in in_force}
    remaining=[g for g in gaps if g.get("requirement",{}).get("id") not in exempt_requirements]

    contextual_gaps=[g for g in remaining if g.get("readiness_state")=="Contextual"]
    governed_gaps=[g for g in remaining if g.get("readiness_state")=="Governed"]
    ready_gaps=[g for g in remaining if g.get("readiness_state")=="Ready"]
    links=read_json("business_metadata")
    has_context_links=any(l.get("dataset_id")==dataset_id for l in links)
    cat07=payload.get("cat07_result") or {}
    classification_applied=payload.get("governed_classification_applied") is True
    discovered=bool(dataset and dataset.get("technical_metadata")) and not stale
    contextual=discovered and has_context_links and not contextual_gaps
    governed=contextual and cat07.get("overall")=="confirmed" and classification_applied and not governed_gaps
    cadence=payload.get("review_cadence")
    ready=governed and not ready_gaps and bool(cadence)

    gate_results=[
        {"state":"Discovered","passed":discovered,"rule":"Asset is present in CDGC with technical metadata"},
        {"state":"Contextual","passed":contextual,"rule":"Domain and approved glossary associations are in place"},
        {"state":"Governed","passed":governed,"rule":"Owner/steward confirmed and governed classification applied"},
        {"state":"Ready","passed":ready,"rule":"No remaining gaps or approved exceptions and review cadence assigned"},
    ]
    if ready:
        state="Ready"
    elif governed:
        state="Governed"
    elif contextual:
        state="Contextual"
    elif discovered:
        state="Discovered"
    else:
        state="Discovered" if dataset else "Unknown"

    next_state="Contextual" if state=="Discovered" else ("Governed" if state=="Contextual" else ("Ready" if state=="Governed" else None))
    next_gaps=[g for g in remaining if g.get("readiness_state")==next_state] if next_state else []
    if requested and not ready:
        overall="exception_pending"
    elif state=="Ready":
        overall="Ready"
    else:
        overall="lower_state_with_gaps"
    standards={r.get("standard_version") for r in requirements if r.get("standard_version")}
    return {"overall":overall,"state":state,"gates":gate_results,"remaining_gaps":next_gaps,
            "exceptions":{"in_force":in_force,"requested":requested},"review_cadence":cadence,
            "metadata_standard_version":sorted(standards)[0] if len(standards)==1 else (sorted(standards) if standards else None),
            "evidence_gathered_at":evidence_gathered_at,"fresh_evidence":not stale,
            "certification":"Not performed","publication":"Not performed"}

def maintain_metadata(payload):
    changes=payload.get("changes") or []
    if not changes:
        return {"overall":"nothing_written","changes":[],"audit_evidence":[],"reassessment_triggers":[]}
    approvals=read_json("approvals")
    datasets=read_json("datasets")
    results=[]
    evidence=[]
    allowed_attributes={"description","name","domain","owner","steward","readiness_state","classification","contract_id","vendor"}
    for change in changes:
        target_id=change.get("target_id") or change.get("dataset_id")
        attribute=change.get("attribute")
        value=change.get("value")
        approval_reference=change.get("approval_reference")
        dataset=next((d for d in datasets if d["id"]==target_id),None)
        if not dataset:
            results.append({"target":target_id,"attribute":attribute,"status":"failed","reason":"Target not found","before":None,"after":None,"approval_reference":approval_reference})
            continue
        if attribute in ("core.description","core.name"):
            attribute={"core.description":"description","core.name":"name"}[attribute]
        if attribute not in allowed_attributes:
            results.append({"target":target_id,"attribute":attribute,"status":"rejected","reason":"Attribute is not an approved CAT-12 target","before":get_cdgc_value(dataset,attribute),"after":None,"approval_reference":approval_reference})
            continue
        if value is None or value=="":
            results.append({"target":target_id,"attribute":attribute,"status":"rejected","reason":"Silent deletes or empty writes require approval","before":dataset.get(attribute),"after":None,"approval_reference":approval_reference})
            continue
        guardrail=(change.get("guardrail")=="reused_approved_description" and float(change.get("confidence") or 0)>=85)
        readiness_guardrail=(change.get("guardrail")=="cat11_computed_readiness" and change.get("cat11_computed") is True)
        approval=next((a for a in approvals if a.get("id")==approval_reference and a.get("status")=="Approved"),None)
        if not (approval or guardrail or readiness_guardrail):
            results.append({"target":target_id,"attribute":attribute,"status":"rejected","reason":"Recorded approval or permitted guardrail missing","before":dataset.get(attribute),"after":None,"approval_reference":approval_reference})
            continue
        approved_at_value=change.get("approved_at_value")
        current=dataset.get(attribute)
        if approved_at_value is not None and current!=approved_at_value:
            results.append({"target":target_id,"attribute":attribute,"status":"stopped","reason":"Value changed since approval","before":current,"after":None,"approval_reference":approval_reference})
            continue
        before=current
        if dataset.get(attribute)==value:
            status="written"
        else:
            dataset[attribute]=value
            status="written"
        read_back=dataset.get(attribute)
        record={"target":target_id,"attribute":attribute,"status":status,"before":before,"after":read_back,
                "approval_reference":approval_reference,"basis":"guardrail" if (guardrail or readiness_guardrail) else f"approval {approval_reference}",
                "writer":"mock-cdgc-write-service","timestamp":now(),"request_id":payload.get("request_id")}
        results.append(record)
        evidence.append({"target":target_id,"attribute":attribute,"before":before,"after":read_back,
                         "approver":approval.get("requested_by") if approval else ("agent guardrail" if guardrail or readiness_guardrail else None),
                         "approval_reference":approval_reference,"writer":"mock-cdgc-write-service","timestamp":now(),"request_id":payload.get("request_id")})
    write_json("datasets",datasets)
    maintenance=read_json("metadata_maintenance")
    maintenance.extend(results)
    write_json("metadata_maintenance",maintenance)
    audit("cat12_metadata_maintained",{"count":len(results),"written":sum(r["status"]=="written" for r in results)})
    written=sum(r["status"]=="written" for r in results)
    overall="written" if written==len(results) and written>0 else ("partly_written" if written>0 else "nothing_written")
    return {"overall":overall,"changes":results,"audit_evidence":evidence,
            "reassessment_triggers":["CAT-02","CAT-11"] if written>0 else [],
            "write_identity":"mock-cdgc-write-service","metastore_writes":0,"unity_catalog_writes":0}

@app.post("/api/capabilities/{capability_name}/execute")
def capability(capability_name:str,payload:dict):
    key=capability_name.upper()
    if key not in CAPABILITIES: raise HTTPException(400,f"Unknown capability. Use CAT-01 through CAT-12.")
    dataset_id=payload.get("dataset_id")
    dataset=next((d for d in read_json("datasets") if d["id"]==dataset_id),None)
    query=payload.get("query") or (dataset or {}).get("name","")
    if key=="CAT-01":
        result={"capability":key,"name":CAPABILITIES[key],"status":"completed","dataset_id":dataset_id,
                "result":discover_assets(payload if any(payload.get(k) for k in ("object_name","name","full_name","unity_full_name","cdgc_asset_id","asset_id","source","column_name")) else query),"timestamp":now()}
    elif key=="CAT-03":
        cat03=acquire_technical_metadata(payload)
        cat03_status="waiting" if cat03["overall"]=="waiting_for_approval" else ("failed" if cat03["overall"]=="failed" else "completed")
        result={"capability":key,"name":CAPABILITIES[key],"status":cat03_status,"dataset_id":dataset_id,
                "result":cat03,"timestamp":now()}
    elif key=="CAT-02":
        assessed=assess_metadata_gaps(dataset_id,payload.get("requirements"))
        result={"capability":key,"name":CAPABILITIES[key],"status":"completed","dataset_id":dataset_id,"result":assessed,"timestamp":now()}
    elif key=="CAT-05":
        enriched=enrich_business_metadata(payload)
        result={"capability":key,"name":CAPABILITIES[key],"status":"completed","dataset_id":dataset_id,
                "result":enriched,"timestamp":now()}
    elif key=="CAT-06":
        associated=associate_business_context(payload)
        result={"capability":key,"name":CAPABILITIES[key],"status":"completed","dataset_id":dataset_id,
                "result":associated,"timestamp":now()}
    elif key=="CAT-07":
        resolved=resolve_asset_ownership(payload)
        result={"capability":key,"name":CAPABILITIES[key],"status":"completed","dataset_id":dataset_id,
                "result":resolved,"timestamp":now()}
    elif key=="CAT-08":
        assessed=assess_governance_requirements(payload)
        result={"capability":key,"name":CAPABILITIES[key],"status":"completed","dataset_id":dataset_id,
                "result":assessed,"timestamp":now()}
    elif key=="CAT-09":
        assessed=assess_lineage(payload)
        result={"capability":key,"name":CAPABILITIES[key],"status":"completed","dataset_id":dataset_id,
                "result":assessed,"timestamp":now()}
    elif key=="CAT-10":
        assessed=assess_dq_context(payload)
        result={"capability":key,"name":CAPABILITIES[key],"status":"completed","dataset_id":dataset_id,
                "result":assessed,"timestamp":now()}
    elif key=="CAT-11":
        validated=validate_metadata_readiness(payload)
        result={"capability":key,"name":CAPABILITIES[key],"status":"completed","dataset_id":dataset_id,
                "result":validated,"timestamp":now()}
    elif key=="CAT-12":
        maintained=maintain_metadata(payload)
        result={"capability":key,"name":CAPABILITIES[key],"status":"completed","dataset_id":dataset_id,
                "result":maintained,"timestamp":now()}
    else:
        result={"capability":key,"name":CAPABILITIES[key],"status":"completed","dataset_id":dataset_id,
                "result":{"recommendation":"Simulated AI recommendation","details":"Execution completed using mock integration adapters.","read_only":key not in ("CAT-06","CAT-12")},"timestamp":now()}
    audit("capability_executed",result)
    return envelope(result)

@app.get("/api/capabilities/history")
def capability_history(): return envelope([a for a in read_json("audit_logs") if a["action"]=="capability_executed"])

@app.get("/api/approvals")
def approvals(): return envelope(read_json("approvals"))

def approval_action(id,action,comments):
    rows=read_json("approvals"); item=next((a for a in rows if a["id"]==id),None)
    if not item: raise HTTPException(404,"Approval not found")
    if item["status"]!="Pending": raise HTTPException(409,"Approval is not pending")
    item["status"]=action; item["comments"]=comments; item["updated_at"]=now(); write_json("approvals",rows); audit(f"approval_{action.lower().replace(' ','_')}",{"approval_id":id})
    if action=="Approved":
        workflows=read_json("workflows")
        changed=False
        for workflow in workflows:
            if workflow.get("dataset_id")==item.get("dataset_id") and workflow.get("status")=="Pending approval":
                workflow["status"]="In progress"
                advance_onboarding(workflow)
                changed=True
        if changed:
            write_json("workflows",workflows)
    return envelope(item)

@app.post("/api/approvals/{approval_id}/approve")
def approve(approval_id:str, payload:ApprovalAction|None=None): return approval_action(approval_id,"Approved",payload.comments if payload else "")
@app.post("/api/approvals/{approval_id}/reject")
def reject(approval_id:str, payload:ApprovalAction|None=None): return approval_action(approval_id,"Rejected",payload.comments if payload else "")
@app.post("/api/approvals/{approval_id}/request-changes")
def changes(approval_id:str, payload:ApprovalAction|None=None): return approval_action(approval_id,"Changes Requested",payload.comments if payload else "")

@app.get("/api/readiness/{dataset_id}")
@app.post("/api/readiness/{dataset_id}/validate")
def readiness(dataset_id:str):
    ds=next((d for d in read_json("datasets") if d["id"]==dataset_id),None)
    if not ds: raise HTTPException(404,"Dataset not found")
    gates=[{"name":"Technical metadata","passed":bool(ds.get("technical_metadata"))},{"name":"Ownership","passed":bool(ds.get("owner"))},{"name":"Business definition","passed":ds["status"]!="Partial"},{"name":"DQ evidence","passed":dataset_id!="DS-102"}]
    return envelope({"dataset_id":dataset_id,"ready":all(g["passed"] for g in gates),"gates":gates})

@app.get("/api/metadata/gaps")
def metadata_gaps():
    return envelope([
        {"dataset_id":"DS-100","dataset_name":"Customer Master","requirement":"MS-ASSET-DESC","attribute":"core.description","gap_type":"Missing","state":"Contextual","required_action":"Provide a value"},
        {"dataset_id":"DS-102","dataset_name":"Clinical Trial Subjects","requirement":"MS-CLASS-PII","attribute":"classification.pii","gap_type":"Unapproved","state":"Governed","required_action":"Approve or set in CDGC"}
    ])

@app.get("/api/metadata")
def metadata():
    return envelope([{"dataset_id":d["id"],"dataset_name":d["name"],"description":d.get("description"),"owner":d.get("owner"),"status":d["status"]} for d in read_json("datasets")])

@app.get("/api/glossary")
def glossary():
    return envelope([
        {"id":"TERM-001","name":"Customer","lifecycle":"Published","domain":"Customer","definition":"A person or organization served by Takeda."},
        {"id":"TERM-002","name":"Trial Subject","lifecycle":"Published","domain":"Research","definition":"A participant enrolled in a clinical trial."}
    ])

@app.get("/api/ownership")
def ownership():
    return envelope([{"dataset_id":d["id"],"dataset_name":d["name"],"owner":d.get("owner"),"steward":"Data Steward Team","domain_lead":"Priya Shah","account_status":"Active"} for d in read_json("datasets")])

@app.get("/api/governance")
def governance():
    return envelope([
        {"dataset_id":"DS-100","dataset_name":"Customer Master","tier":"Tier 2","requirements":["Business description","Owner and steward","Classification review"],"status":"In review"},
        {"dataset_id":"DS-102","dataset_name":"Clinical Trial Subjects","tier":"Tier 1","requirements":["GxP curation","Owner and steward","PII review"],"status":"Incomplete"}
    ])

@app.get("/api/lineage")
def lineage():
    return envelope([
        {"dataset_id":"DS-100","dataset_name":"Customer Master","source":"Unity Catalog","path":["source.customer_raw","enterprise.customer_master"],"observed":"2026-12-17","status":"Available"},
        {"dataset_id":"DS-102","dataset_name":"Clinical Trial Subjects","source":"Unity Catalog","path":[],"observed":None,"status":"No lineage observed"}
    ])

@app.get("/api/dq")
def dq():
    return envelope([
        {"dataset_id":"DS-100","dataset_name":"Customer Master","rule":"Customer ID completeness","dimension":"Completeness","score":99.2,"target":98,"status":"Covered","source":"DQF"},
        {"dataset_id":"DS-102","dataset_name":"Clinical Trial Subjects","rule":None,"dimension":None,"score":None,"target":None,"status":"No evidence","source":"None"}
    ])

@app.get("/api/integrations")
def integrations(): return envelope(read_json("integrations"))

@app.post("/api/integrations/{integration_name}/test")
def integration_test(integration_name:str):
    if not any(i["name"].lower()==integration_name.lower() for i in read_json("integrations")): raise HTTPException(404,"Integration not found")
    log={"id":f"LOG-{uuid.uuid4().hex[:8]}","integration":integration_name,"operation":"test","status":"success","mode":"SIMULATED","timestamp":now()}
    rows=read_json("integration_logs"); rows.append(log); write_json("integration_logs",rows); audit("integration_test",log)
    return envelope(log)

@app.post("/api/integrations/{integration_name}/execute")
def integration_execute(integration_name:str,payload:IntegrationExecute):
    if payload.scenario not in ("success","failure","timeout","auth_failure","retry"): raise HTTPException(400,"Invalid scenario")
    status="success" if payload.scenario in ("success","retry") else "failed"
    log={"id":f"LOG-{uuid.uuid4().hex[:8]}","integration":integration_name,"operation":"execute","status":status,"scenario":payload.scenario,"mode":"SIMULATED","timestamp":now()}
    rows=read_json("integration_logs"); rows.append(log); write_json("integration_logs",rows); audit("integration_execute",log)
    return envelope(log, "Integration execution completed", status=="success")

@app.get("/api/integrations/{integration_name}/logs")
def integration_logs(integration_name:str):
    return envelope([l for l in read_json("integration_logs") if l["integration"].lower()==integration_name.lower()])

@app.get("/api/notifications")
def notifications(): return envelope(read_json("notifications"))
@app.get("/api/audit")
def audit_logs(): return envelope(read_json("audit_logs"))
@app.get("/api/reports")
def reports(): return envelope({"workflows":read_json("workflows"),"readiness":{d["id"]:("ready" if d["status"]!="Partial" else "at_risk") for d in read_json("datasets")},"audit_count":len(read_json("audit_logs"))})
