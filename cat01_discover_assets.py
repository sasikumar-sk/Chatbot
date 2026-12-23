"""
CAT-01 DiscoverAssets  -  read-only. Searches CDGC + Unity Catalog, CDGC decides.

Steps: 1 normalize -> 2a search CDGC | 2b search Unity Catalog -> 3 reconcile & score.
Mock sources: cdgc_data.json (CDGC) and catalog_data.json (Unity Catalog). To go live, replace the bodies of the two client
classes with the CDGC REST / Databricks SQL calls (marked "LIVE:"). Skill logic is unchanged.

Usage:
  python cat01_discover_assets.py                      # run all sample cases
  python cat01_discover_assets.py --case 3_unity_catalog_only
  python cat01_discover_assets.py --json '{"object_name":"customer_master"}'
"""
import argparse, json
from pathlib import Path
from dataclasses import dataclass, field
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Optional

BASE = Path(__file__).parent
CDGC_FILE = BASE / "cdgc_data.json"
CATALOG_FILE = BASE / "catalog_data.json"

RANK = {"exact": 3, "strong": 2, "candidate": 1}
SCORE = {"exact": 1.0, "strong": 0.85}          # candidate score is computed from name similarity
CANDIDATE_MIN_SIM = 0.6
DATABRICKS_NAMES = {"databricks", "unity catalog", "unity_catalog"}


def load_sources(cdgc_file=CDGC_FILE, catalog_file=CATALOG_FILE) -> dict:
    """Two separate mock systems, two files: CDGC and Catalog (Unity Catalog)."""
    cdgc = json.loads(Path(cdgc_file).read_text(encoding="utf-8"))
    catalog = json.loads(Path(catalog_file).read_text(encoding="utf-8"))
    return {"cdgc_assets": cdgc["cdgc_assets"], "unity_catalog": catalog["unity_catalog"]}


# ---------- Step 1: normalize ------------------------------------------------
@dataclass
class SearchKeys:
    asset_id: Optional[str] = None
    full_name: Optional[str] = None
    catalog: Optional[str] = None
    schema: Optional[str] = None
    object_name: Optional[str] = None
    source_system: Optional[str] = None
    asset_type: Optional[str] = None
    column_names: list = field(default_factory=list)


def normalize(req: dict) -> SearchKeys:
    low = lambda v: v.strip().lower() if isinstance(v, str) and v.strip() else None
    k = SearchKeys(asset_id=low(req.get("asset_id")), full_name=low(req.get("unity_catalog_full_name")),
                   object_name=low(req.get("object_name")), source_system=low(req.get("source_system")),
                   asset_type=low(req.get("asset_type")),
                   column_names=[c.lower() for c in req.get("column_names", [])])
    if k.full_name:
        parts = k.full_name.split(".")
        if len(parts) != 3:
            raise ValueError("unity_catalog_full_name must be catalog.schema.table")
        k.catalog, k.schema, tbl = parts
        k.object_name = k.object_name or tbl
    if not any([k.asset_id, k.full_name, k.object_name, k.column_names]):
        raise ValueError("need at least one of: asset_id, unity_catalog_full_name, object_name, column_names")
    return k


# ---------- Source clients (read-only) --------------------------------------
class CdgcClient:
    """LIVE: POST {baseApiUrl}/data360/search/v1/assets?knowledgeQuery=...  and
             GET  {baseApiUrl}/data360/search/v1/assets/<assetID>?scheme=internal&segments=all"""
    def __init__(self, data): self.assets = data["cdgc_assets"]

    def by_asset_id(self, asset_id):
        return [a for a in self.assets if a["asset_id"].lower() == asset_id]
    def by_uc_full_name(self, full_name):
        return [a for a in self.assets if (a["uc_full_name"] or "").lower() == full_name]
    def by_source_and_name(self, src, name):
        return [a for a in self.assets if a["source_system"].lower() == src and a["name"].lower() == name]
    def by_name_or_description(self, name):
        return [a for a in self.assets if name in a["name"].lower() or name in (a["description"] or "").lower()]


class UnityCatalogClient:
    """LIVE: POST /api/2.0/sql/statements against system.information_schema.* and
             GET /api/2.1/unity-catalog/tables/<full_name>, under a read-only service principal."""
    def __init__(self, data):
        self.tables = data["unity_catalog"]["tables"]
        self.lineage = data["unity_catalog"]["lineage"]

    def by_full_name(self, c, s, t):
        return [x for x in self.tables if (x["catalog"].lower(), x["schema"].lower(), x["name"].lower()) == (c, s, t)]
    def by_catalog_schema_name(self, c, s, t):
        return [x for x in self.tables if x["name"].lower() == t
                and (c is None or x["catalog"].lower() == c) and (s is None or x["schema"].lower() == s)]
    def by_name_pattern(self, pattern):
        return [x for x in self.tables if pattern in x["name"].lower()]
    def by_column_names(self, cols):
        return [x for x in self.tables
                if any(col in c["name"].lower() for col in cols for c in x["columns"])]
    def technical_metadata(self, t):
        full = uc_full(t)
        return {"columns": [c["name"] for c in t["columns"]], "column_count": len(t["columns"]),
                "tags": t["tags"],
                "has_lineage": any(l["source"].lower() == full or l["target"].lower() == full for l in self.lineage)}


# ---------- Helpers ----------------------------------------------------------
def similarity(a, b): return SequenceMatcher(None, a or "", b or "").ratio()

def score_for(match_type, sim=0.0):
    return SCORE[match_type] if match_type in SCORE else round(0.3 + 0.35 * sim, 2)   # candidate stays below 0.7

def uc_full(t): return f"{t['catalog']}.{t['schema']}.{t['name']}".lower()

def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- Step 2a: search CDGC --------------------------------------------
def search_cdgc(cdgc: CdgcClient, k: SearchKeys):
    hits = {}   # asset_id -> hit, keep strongest basis

    def add(rows, match_type, basis):
        for r in rows:
            sim = similarity(k.object_name, r["name"].lower()) if k.object_name else 1.0
            cur = hits.get(r["asset_id"])
            if cur is None or RANK[match_type] > RANK[cur["match_type"]]:
                hits[r["asset_id"]] = {"row": r, "match_type": match_type, "score": score_for(match_type, sim),
                                       "matched_on": basis}
    if k.asset_id:    add(cdgc.by_asset_id(k.asset_id), "exact", ["asset_id"])
    if k.full_name:   add(cdgc.by_uc_full_name(k.full_name), "exact", ["unity_catalog_full_name"])
    if k.object_name and k.source_system:
        add(cdgc.by_source_and_name(k.source_system, k.object_name), "strong", ["source_system", "object_name"])
    if k.object_name:
        for r in cdgc.by_name_or_description(k.object_name):
            if similarity(k.object_name, r["name"].lower()) >= CANDIDATE_MIN_SIM or k.object_name in (r["description"] or "").lower():
                add([r], "candidate", ["name/description"])
    return list(hits.values())


# ---------- Step 2b: search Unity Catalog -----------------------------------
def search_uc(uc: UnityCatalogClient, k: SearchKeys):
    hits = {}   # full name -> hit

    def add(rows, match_type, basis):
        for r in rows:
            full = uc_full(r)
            sim = similarity(k.object_name, r["name"].lower()) if k.object_name else 0.0
            cur = hits.get(full)
            if cur is None or RANK[match_type] > RANK[cur["match_type"]]:
                hits[full] = {"row": r, "match_type": match_type, "score": score_for(match_type, sim), "matched_on": basis}
    if k.full_name:
        add(uc.by_full_name(k.catalog, k.schema, k.object_name), "exact", ["full_name"])
    if k.object_name and not k.full_name:
        constrained = k.catalog or k.schema or k.source_system in DATABRICKS_NAMES
        add(uc.by_catalog_schema_name(k.catalog, k.schema, k.object_name),
            "strong" if constrained else "candidate", ["object_name"] + (["source/catalog/schema"] if constrained else []))
        for r in uc.by_name_pattern(k.object_name):
            if similarity(k.object_name, r["name"].lower()) >= CANDIDATE_MIN_SIM:
                add([r], "candidate", ["similar name"])
    if k.column_names:
        add(uc.by_column_names(k.column_names), "candidate", ["column names"])
    return list(hits.values())


# ---------- Step 3: reconcile & score ---------------------------------------
def reconcile(k, cdgc, uc, cdgc_hits, uc_hits):
    entities = {}   # key: UC full name if known, else CDGC asset id

    def ent(key):
        return entities.setdefault(key, {"cdgc": None, "uc": None, "evidence": []})

    for h in cdgc_hits:
        ent((h["row"]["uc_full_name"] or h["row"]["asset_id"]).lower())["cdgc"] = h
    for h in uc_hits:
        ent(uc_full(h["row"]))["uc"] = h

    # join across sources on the UC full name that CDGC records for the asset (assumed)
    for key, e in entities.items():
        if e["cdgc"] and e["cdgc"]["row"]["uc_full_name"] and not e["uc"]:
            c, s, t = e["cdgc"]["row"]["uc_full_name"].lower().split(".")
            rows = uc.by_full_name(c, s, t)
            if rows:
                e["uc"] = {"row": rows[0], "match_type": e["cdgc"]["match_type"], "score": e["cdgc"]["score"],
                           "matched_on": ["joined via CDGC uc_full_name"]}
            else:
                e["evidence"].append(f"CDGC references {e['cdgc']['row']['uc_full_name']} but Unity Catalog has no such object")
        if e["uc"] and not e["cdgc"]:
            rows = cdgc.by_uc_full_name(key)
            if rows:
                e["cdgc"] = {"row": rows[0], "match_type": e["uc"]["match_type"], "score": e["uc"]["score"],
                             "matched_on": ["joined via UC full name"]}

    matches = []
    for key, e in entities.items():
        parts = [p for p in (e["cdgc"], e["uc"]) if p]
        best = max(parts, key=lambda p: (RANK[p["match_type"]], p["score"]))
        presence = "both" if e["cdgc"] and e["uc"] else "cdgc_only" if e["cdgc"] else "unity_catalog_only"
        m = {"presence": presence, "match_type": best["match_type"], "score": best["score"],
             "exists_in": (["CDGC"] if e["cdgc"] else []) + (["Unity Catalog"] if e["uc"] else []),
             "identifiers": {"cdgc_asset_id": e["cdgc"]["row"]["asset_id"] if e["cdgc"] else None,
                             "unity_catalog_full_name": uc_full(e["uc"]["row"]) if e["uc"] else None},
             "cdgc": None, "unity_catalog": None, "evidence": list(e["evidence"])}
        if e["cdgc"]:
            r = e["cdgc"]["row"]
            m["cdgc"] = {"found": True, "match_type": e["cdgc"]["match_type"], "matched_on": e["cdgc"]["matched_on"],
                         "metadata_refs": {"domain": r["domain"], "owner": r["owner"], "asset_class": r["asset_class"],
                                           "source_system": r["source_system"], "glossary_links": r["glossary_links"]}}
        if e["uc"]:
            r = e["uc"]["row"]
            m["unity_catalog"] = {"found": True, "match_type": e["uc"]["match_type"], "matched_on": e["uc"]["matched_on"],
                                  "metadata_refs": {"owner": r["owner"], "table_type": r["table_type"],
                                                    **uc.technical_metadata(r)}}
        m["evidence"].insert(0, f"matched on: {sorted({x for p in parts for x in p['matched_on']})}")
        if presence == "cdgc_only" and not any("no such object" in x for x in m["evidence"]):
            m["evidence"].append("known to CDGC; no matching object in Databricks")
        if presence == "unity_catalog_only":
            m["evidence"].append("exists in Databricks but not in the governed catalog")
        matches.append(m)

    matches.sort(key=lambda m: (-RANK[m["match_type"]], -m["score"]))
    for i, m in enumerate(matches, 1):
        m["rank"] = i
    return matches


def overall(matches):
    if not matches:
        return "not_found"
    top = matches[0]
    strong_or_better = [m for m in matches if RANK[m["match_type"]] >= RANK["strong"]]
    if top["match_type"] == "exact" and sum(m["match_type"] == "exact" for m in matches) == 1:
        return "found"
    if len(strong_or_better) == 1:
        return "found"
    return "needs_choice"          # several candidates, or name-only matches: the requester confirms


# ---------- Skill entry point ------------------------------------------------
def discover_assets(request: dict, data: dict, requested_by: str = "analyst@corp.com") -> dict:
    keys = normalize(request)
    cdgc, uc = CdgcClient(data), UnityCatalogClient(data)
    cdgc_hits, uc_hits = search_cdgc(cdgc, keys), search_uc(uc, keys)       # 2a and 2b (parallel in production)
    matches = reconcile(keys, cdgc, uc, cdgc_hits, uc_hits)
    return {"skill": "CAT-01 DiscoverAssets", "requested_by": requested_by, "read_at": now(),
            "search_keys": {k: v for k, v in vars(keys).items() if v},
            "overall_result": overall(matches), "matches": matches}


# ---------- CLI --------------------------------------------------------------
def summary(res):
    lines = [f"  overall: {res['overall_result'].upper()}"]
    for m in res["matches"]:
        ids = m["identifiers"]
        lines.append(f"  #{m['rank']} {m['match_type']:<9} {m['score']:<5} exists in: {' + '.join(m['exists_in']):<22} "
                     f"CDGC={ids['cdgc_asset_id']}  UC={ids['unity_catalog_full_name']}")
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cdgc", default=str(CDGC_FILE))
    ap.add_argument("--catalog", default=str(CATALOG_FILE))
    ap.add_argument("--requests", default=str(BASE / "sample_requests.json"))
    ap.add_argument("--case", help="run one named case from the requests file")
    ap.add_argument("--json", help="run an ad-hoc request, e.g. '{\"object_name\":\"invoices\"}'")
    ap.add_argument("--full", action="store_true", help="print the full JSON contract")
    a = ap.parse_args()

    data = load_sources(a.cdgc, a.catalog)
    if a.json:
        cases = [{"case": "adhoc", **json.loads(a.json)}]
    else:
        cases = json.load(open(a.requests, encoding="utf-8"))
        if a.case:
            cases = [c for c in cases if c["case"] == a.case]
    for c in cases:
        req = {k: v for k, v in c.items() if k != "case"}
        res = discover_assets(req, data)
        print(f"\n[{c['case']}] input={json.dumps(req)}")
        print(json.dumps(res, indent=2) if (a.full or a.case or a.json) else summary(res))