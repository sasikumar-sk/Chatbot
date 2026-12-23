from collections import Counter
from datetime import datetime, timezone

from cat01_discover_assets import CdgcClient, UnityCatalogClient, uc_full


STATE_ORDER = ["Discovered", "Contextual", "Governed", "Ready"]

STANDARD = {
    "version": "poc-0.1",
    "intended_uses": ["reporting", "analytics", "ml", "regulatory"],
    "structured_asset_classes": ["Table", "View"],
    "unstructured_asset_classes": ["File", "Document"],
    "gxp_domains": ["Quality", "Clinical"],
    "tiers": [
        {"id": "TIER-RULE-1", "tier": "Tier 1", "when": {"any": [
            {"fact": "gxp", "equals": True},
            {"fact": "sensitivity_signal", "equals": True},
            {"fact": "intended_use", "in": ["regulatory"]},
        ]}},
        {"id": "TIER-RULE-2", "tier": "Tier 2", "when": {"any": [
            {"fact": "primary_or_secondary", "equals": "secondary"},
            {"fact": "intended_use", "in": ["analytics", "ml"]},
        ]}},
        {"id": "TIER-RULE-3", "tier": "Tier 3", "default": True},
    ],
    "classification_signals": {
        "pii_table_tag_keys": ["pii"],
        "pii_column_patterns": ["email", "phone", "ssn", "dob", "birth", "address", "full_name", "customer_name"],
        "cde_column_patterns": ["amount", "revenue", "price", "balance"],
        "confidence": {"table_tag": 0.9, "column_name": 0.6, "cde_column_name": 0.5},
    },
    "requirements": [
        {"requirementId": "MS-ASSET-NAME", "level": "asset", "attribute": "core.name", "check": "not_blank", "state": "Discovered"},
        {"requirementId": "MS-TECH-SYNC", "level": "asset", "attribute": "technical.columns", "check": "matches_unity_catalog", "state": "Discovered",
         "applies_when": {"all": [{"fact": "structure", "equals": "structured"}]}},
        {"requirementId": "MS-ASSET-DESC", "level": "asset", "attribute": "core.description", "check": "not_blank", "state": "Contextual"},
        {"requirementId": "MS-ASSET-DOMAIN", "level": "asset", "attribute": "link.domain", "check": "has_link", "state": "Contextual"},
        {"requirementId": "MS-ASSET-TERM", "level": "asset", "attribute": "link.glossaryTerm", "check": "has_link", "state": "Contextual",
         "applies_when": {"all": [{"fact": "tier", "in": ["Tier 1", "Tier 2"]}]}},
        {"requirementId": "MS-COL-DESC", "level": "column", "attribute": "core.description", "check": "coverage", "state": "Contextual",
         "threshold_by_tier": {"Tier 1": 1.0, "Tier 2": 0.8, "Tier 3": 0.5},
         "applies_when": {"all": [{"fact": "structure", "equals": "structured"}]}},
        {"requirementId": "MS-OWNER", "level": "asset", "attribute": "stakeholder.owner", "check": "not_blank", "state": "Governed"},
        {"requirementId": "MS-STEWARD", "level": "asset", "attribute": "stakeholder.steward", "check": "not_blank", "state": "Governed",
         "applies_when": {"all": [{"fact": "tier", "in": ["Tier 1", "Tier 2"]}]}},
        {"requirementId": "MS-CLASS-GOVERNED", "level": "asset", "attribute": "classification", "check": "approved_in_cdgc", "state": "Governed",
         "applies_when": {"all": [{"fact": "sensitivity_signal", "equals": True}]}},
        {"requirementId": "MS-VENDOR", "level": "asset", "attribute": "custom.vendor", "check": "not_blank", "state": "Governed",
         "applies_when": {"all": [{"fact": "primary_or_secondary", "equals": "secondary"}]}},
        {"requirementId": "MS-CONTRACT-ID", "level": "asset", "attribute": "custom.contractId", "check": "format", "pattern": "^CT-[0-9]{6}$", "state": "Governed",
         "applies_when": {"all": [{"fact": "primary_or_secondary", "equals": "secondary"}]}},
        {"requirementId": "MS-RETENTION", "level": "asset", "attribute": "custom.retentionPolicy", "check": "not_blank", "state": "Governed",
         "applies_when": {"all": [{"fact": "intended_use", "in": ["regulatory"]}]}},
    ],
}


def leaf(condition, facts):
    value = facts.get(condition["fact"])
    if "equals" in condition:
        return value == condition["equals"]
    if "in" in condition:
        return value in condition["in"]
    return False


def matches(condition, facts):
    if not condition:
        return True
    return all(leaf(item, facts) for item in condition.get("all", [])) and any(
        leaf(item, facts) for item in condition["any"]
    ) if "any" in condition else all(leaf(item, facts) for item in condition.get("all", []))


def to_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("true", "yes", "y"):
            return True
        if normalized in ("false", "no", "n"):
            return False
    return None


def resolve_asset(reference, cdgc, uc):
    asset_id = str(reference.get("cdgc_asset_id") or "").strip().lower()
    full_name = str(reference.get("unity_catalog_full_name") or "").strip().lower()
    cdgc_row = uc_row = None
    if asset_id:
        rows = cdgc.by_asset_id(asset_id)
        cdgc_row = rows[0] if rows else None
    if not full_name and cdgc_row and cdgc_row.get("uc_full_name"):
        full_name = cdgc_row["uc_full_name"].lower()
    if full_name and len(full_name.split(".")) == 3:
        uc_row = uc.by_full_name(*full_name.split("."))[0:1]
        uc_row = uc_row[0] if uc_row else None
        if not cdgc_row:
            rows = cdgc.by_uc_full_name(full_name)
            cdgc_row = rows[0] if rows else None
    return cdgc_row, uc_row


def classification_signals(cdgc_row, uc_row, standard):
    recommendations = []
    signals = standard["classification_signals"]
    confidence = signals["confidence"]
    if uc_row:
        full_name = uc_full(uc_row)
        for key, value in uc_row.get("tags", {}).items():
            if key.lower() in signals["pii_table_tag_keys"] and str(value).lower() in ("true", "yes", "1"):
                recommendations.append({
                    "classification": "PII", "scope": "table", "target": full_name,
                    "evidence": [f"Unity Catalog tag {key}={value} (signal only, not governed)"],
                    "confidence": confidence["table_tag"],
                })
        for column in uc_row.get("columns", []):
            name = column["name"].lower()
            if any(pattern in name for pattern in signals["pii_column_patterns"]):
                recommendations.append({
                    "classification": "PII", "scope": "column",
                    "target": f"{uc_full(uc_row)}.{column['name']}",
                    "evidence": ["column name matches a PII pattern"], "confidence": confidence["column_name"],
                })
            if any(pattern in name for pattern in signals["cde_column_patterns"]):
                recommendations.append({
                    "classification": "Candidate CDE", "scope": "column",
                    "target": f"{uc_full(uc_row)}.{column['name']}",
                    "evidence": ["column name matches a CDE pattern"], "confidence": confidence["cde_column_name"],
                })
    if cdgc_row:
        for classification in cdgc_row.get("classifications", []):
            if str(classification).upper() == "PII":
                recommendations.append({
                    "classification": "PII", "scope": "table", "target": cdgc_row["asset_id"],
                    "evidence": ["existing CDGC classification"], "confidence": 0.95,
                })
    unique = []
    seen = set()
    for recommendation in recommendations:
        key = (recommendation["classification"], recommendation["scope"], recommendation["target"])
        if key not in seen:
            seen.add(key)
            unique.append(recommendation)
    return unique


def build_profile(request, cdgc, uc, standard):
    cdgc_row, uc_row = resolve_asset(request.get("asset", {}), cdgc, uc)
    if not cdgc_row and not uc_row:
        return None, None, None, [{
            "fact": "asset",
            "question": "No such asset in CDGC or Unity Catalog. Run CAT-01 first.",
            "options": [],
        }]
    intake = request.get("intake", {})
    facts, source, questions = {}, {}, []

    if uc_row:
        facts["structure"], source["structure"] = "structured", f"Unity Catalog table type {uc_row['table_type']}"
    elif cdgc_row and cdgc_row["asset_class"] in standard["structured_asset_classes"]:
        facts["structure"], source["structure"] = "structured", f"CDGC asset class {cdgc_row['asset_class']}"
    elif cdgc_row and cdgc_row["asset_class"] in standard["unstructured_asset_classes"]:
        facts["structure"], source["structure"] = "unstructured", f"CDGC asset class {cdgc_row['asset_class']}"
    else:
        questions.append({"fact": "structure", "question": "Is this asset structured or unstructured?", "options": ["structured", "unstructured"]})

    primary_secondary = str(intake.get("primary_or_secondary", "")).strip().lower()
    if primary_secondary in ("primary", "secondary"):
        facts["primary_or_secondary"], source["primary_or_secondary"] = primary_secondary, "requester"
    else:
        questions.append({"fact": "primary_or_secondary", "question": "Is this primary data or secondary data from a vendor?", "options": ["primary", "secondary"]})

    gxp = to_bool(intake.get("gxp"))
    domain = cdgc_row["domain"] if cdgc_row else None
    if gxp is not None:
        facts["gxp"], source["gxp"] = gxp, "requester"
    elif domain in standard["gxp_domains"]:
        facts["gxp"], source["gxp"] = True, f"domain rule ({domain})"
    else:
        questions.append({"fact": "gxp", "question": "Is this data used in a GxP-regulated process?", "options": ["yes", "no"]})

    intended_use = str(intake.get("intended_use", "")).strip().lower()
    if intended_use in standard["intended_uses"]:
        facts["intended_use"], source["intended_use"] = intended_use, "requester"
    else:
        questions.append({"fact": "intended_use", "question": "What will this data be used for?", "options": standard["intended_uses"]})

    recommendations = classification_signals(cdgc_row, uc_row, standard)
    facts["sensitivity_signal"] = any(item["classification"] == "PII" for item in recommendations)
    source["sensitivity_signal"] = "Unity Catalog tags, column names and CDGC classifications"
    asset = {
        "cdgc_asset_id": cdgc_row["asset_id"] if cdgc_row else None,
        "unity_catalog_full_name": uc_full(uc_row) if uc_row else None,
        "name": cdgc_row["name"] if cdgc_row else uc_row["name"],
        "domain": domain,
    }
    profile = {key: {"value": value, "source": source[key]} for key, value in facts.items()}
    return asset, profile, recommendations, questions


def set_tier(facts, standard):
    for tier in standard["tiers"]:
        if tier.get("default") or matches(tier["when"], facts):
            return {"value": tier["tier"], "rule": tier["id"]}
    return None


def select_requirements(facts, tier, standard):
    facts = {**facts, "tier": tier["value"]}
    output = []
    for requirement in standard["requirements"]:
        if not matches(requirement.get("applies_when"), facts):
            continue
        rule = {key: value for key, value in requirement.items() if key not in ("applies_when", "threshold_by_tier")}
        if "threshold_by_tier" in requirement:
            threshold = requirement["threshold_by_tier"].get(tier["value"])
            if threshold is None:
                continue
            rule["threshold"] = threshold
        rule["source"] = "Metadata Standard"
        output.append(rule)
    output.sort(key=lambda rule: STATE_ORDER.index(rule["state"]))
    return output


def assess_governance_requirements(request, data, standard=None):
    standard = standard or STANDARD
    cdgc, uc = CdgcClient(data), UnityCatalogClient(data)
    asset, profile, recommendations, questions = build_profile(request, cdgc, uc, standard)
    result = {
        "skill": "CAT-08 AssessGovernanceRequirements",
        "read_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "standard_version": standard["version"],
        "asset": asset,
        "profile": profile,
        "tier": None,
        "requirements": [],
        "counts_by_state": {},
        "classification_recommendations": recommendations or [],
        "questions": questions,
    }
    if questions:
        result["overall_result"] = "profile_incomplete"
        return result
    facts = {key: value["value"] for key, value in profile.items()}
    result["tier"] = set_tier(facts, standard)
    result["requirements"] = select_requirements(facts, result["tier"], standard)
    result["counts_by_state"] = dict(Counter(item["state"] for item in result["requirements"]))
    result["overall_result"] = "requirements_set" if result["requirements"] else "no_standard_yet"
    return result
