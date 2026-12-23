import json
import re
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from cat01_discover_assets import discover_assets, load_sources
from cat02_assess_metadata_gaps import assess_metadata_gaps
from cat08_assess_governance import assess_governance_requirements
from cat11_validate_metadata_readiness import validate_metadata_readiness


BASE = Path(__file__).parent
app = FastAPI(title="AGLS Asset Governance POC")


def load_data():
    return load_sources()


FULL_NAME = re.compile(r"\b([A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+)\b")
ASSET_ID = re.compile(r"\b(cdgc-[A-Za-z0-9\-]+)\b", re.I)
ID_PHRASE = re.compile(r"\b(?:asset\s*)?id\s*[:=]?\s*([A-Za-z0-9\-_]+)", re.I)
ASSESS_WORDS = re.compile(r"\b(assess|requirements?|governance|govern|tier)\b", re.I)
STOPWORDS = {
    "find", "search", "check", "discover", "is", "does", "do", "exist", "exists", "the",
    "a", "an", "of", "table", "dataset", "asset", "named", "name", "called", "for",
    "in", "on", "from", "source", "system", "please", "show", "assess", "requirement",
    "requirements", "governance", "govern", "tier", "me", "id", "with", "and", "there",
    "any", "look", "up", "lookup", "my", "it", "to",
}


def parse_message(message, data):
    text = message.strip()
    req = {}
    full_name = FULL_NAME.search(text)
    if full_name:
        req["unity_catalog_full_name"] = full_name.group(1)
        return req | source_from_text(text, data)

    asset_id = ASSET_ID.search(text) or ID_PHRASE.search(text)
    if asset_id:
        req["asset_id"] = asset_id.group(1)
        return req

    req |= source_from_text(text, data)
    sources = {str(value).lower() for value in req.values()} | {"unity", "catalog"}
    tokens = [
        token for token in re.findall(r"[A-Za-z0-9_\-]+", text)
        if token.lower() not in STOPWORDS and token.lower() not in sources
    ]
    if tokens:
        req["object_name"] = next((token for token in tokens if "_" in token), tokens[-1])
    return req


def source_from_text(text, data):
    known = {asset["source_system"] for asset in data["cdgc_assets"]} | {"Databricks"}
    for source in known:
        if re.search(rf"\b{re.escape(source)}\b", text, re.I):
            return {"source_system": source}
    return {}


def describe(match):
    identifiers = match["identifiers"]
    presence = {
        "both": "in CDGC and Unity Catalog",
        "cdgc_only": "in CDGC only",
        "unity_catalog_only": "in Unity Catalog only (not in CDGC yet)",
    }[match["presence"]]
    lines = [
        f"Exists in: {' and '.join(match['exists_in'])}",
        f"{match['match_type']} match ({match['score']}), {presence}",
        f"   CDGC asset ID: {identifiers['cdgc_asset_id'] or '-'}",
        f"   Unity Catalog: {identifiers['unity_catalog_full_name'] or '-'}",
    ]
    if match["cdgc"]:
        metadata = match["cdgc"]["metadata_refs"]
        lines.append(
            f"   CDGC: domain {metadata['domain']}, owner {metadata['owner']}, "
            f"glossary {', '.join(metadata['glossary_links'])}"
        )
    if match["unity_catalog"]:
        metadata = match["unity_catalog"]["metadata_refs"]
        lines.append(
            f"   Unity Catalog: {metadata['column_count']} columns, owner {metadata['owner']}, "
            f"tags {metadata['tags'] or 'none'}, lineage {'yes' if metadata['has_lineage'] else 'no'}"
        )
    return "\n".join(lines)


def build_reply(result):
    status = result["overall_result"]
    matches = result["matches"]
    if status == "not_found":
        return "NOT FOUND\nNo match in CDGC or Unity Catalog."
    if status == "found":
        return "FOUND\n" + describe(matches[0])
    output = ["NEEDS A CHOICE", "Several possible matches. Send the full name or asset ID of the one you mean:"]
    output += [f"{match['rank']}. " + describe(match) for match in matches]
    return "\n".join(output)


class ChatIn(BaseModel):
    message: str


class AssessIn(BaseModel):
    asset: dict
    intake: dict = {}


class GapsIn(BaseModel):
    asset: dict
    requirements: list


class ReadinessIn(BaseModel):
    asset: dict
    requirements: list
    standard_version: str
    approved_exceptions: list = []
    review_cadence: Optional[str] = None


@app.post("/chat")
def chat(body: ChatIn):
    data = load_data()
    request = parse_message(body.message, data)
    if not request:
        return {
            "reply": "Send an asset name, a CDGC asset ID, or a full name like catalog.schema.table.",
            "overall_result": None,
            "request": {},
            "result": None,
            "asset": None,
            "intent": None,
        }
    result = discover_assets(request, data)
    asset = None
    if result["overall_result"] == "found":
        identifiers = result["matches"][0]["identifiers"]
        asset = {
            "cdgc_asset_id": identifiers["cdgc_asset_id"],
            "unity_catalog_full_name": identifiers["unity_catalog_full_name"],
        }
    intent = "assess" if ASSESS_WORDS.search(body.message) and asset else None
    return {
        "reply": build_reply(result),
        "overall_result": result["overall_result"],
        "request": request,
        "result": result,
        "asset": asset,
        "intent": intent,
    }


@app.post("/assess")
def assess(body: AssessIn):
    result = assess_governance_requirements(
        {"asset": body.asset, "intake": body.intake},
        load_data(),
    )
    if result["overall_result"] == "profile_incomplete":
        reply = "PROFILE INCOMPLETE\n" + "\n".join(
            "- " + question["question"] for question in result["questions"]
        )
    else:
        reply = (
            f"{result['overall_result'].upper().replace('_', ' ')}\n"
            f"{result['asset']['name']}: {result['tier']['value'] if result['tier'] else 'No tier'}, "
            f"{len(result['requirements'])} requirements"
        )
    return {**result, "reply": reply}


@app.post("/gaps")
def gaps(body: GapsIn):
    return assess_metadata_gaps(body.asset, body.requirements, load_data())


@app.post("/readiness")
def readiness(body: ReadinessIn):
    return validate_metadata_readiness(
        body.asset,
        body.requirements,
        body.standard_version,
        load_data(),
        body.approved_exceptions,
        body.review_cadence,
    )


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def home():
    return (BASE / "index.html").read_text(encoding="utf-8")