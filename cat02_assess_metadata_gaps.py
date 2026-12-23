import re
from collections import Counter
from datetime import datetime, timezone

from cat01_discover_assets import CdgcClient, UnityCatalogClient

SUPPORTED_CHECKS = {"not_blank", "has_link", "format", "approved_in_cdgc", "coverage", "matches_unity_catalog"}
KNOWN_ATTRIBUTES = {
    "core.name", "core.description", "link.domain", "link.glossaryTerm", "stakeholder.owner",
    "stakeholder.steward", "classification", "technical.columns",
}


def _blank(value):
    return value is None or (isinstance(value, str) and not value.strip())


def _cannot_assess(read_at, reason):
    return {
        "skill": "CAT-02 AssessMetadataGaps",
        "read_at": read_at,
        "gaps": [],
        "unchecked": [],
        "counts_by_type": {},
        "counts_by_state": {},
        "overall_result": "cannot_assess",
        "reason": reason,
    }


def assess_metadata_gaps(asset_reference, requirements, data):
    read_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if not asset_reference or not asset_reference.get("cdgc_asset_id"):
        return _cannot_assess(read_at, "This asset is not in CDGC yet. Bring it into CDGC first (CAT-03), then assess its gaps.")
    if requirements is None:
        return _cannot_assess(read_at, "The requirement list from CAT-08 is missing.")

    cdgc, uc = CdgcClient(data), UnityCatalogClient(data)
    cdgc_rows = cdgc.by_asset_id(asset_reference["cdgc_asset_id"].lower())
    cdgc_row = cdgc_rows[0] if cdgc_rows else None
    if not cdgc_row:
        return _cannot_assess(read_at, "The asset could not be resolved in CDGC.")

    full_name = asset_reference.get("unity_catalog_full_name") or cdgc_row.get("uc_full_name")
    uc_row = None
    if full_name:
        parts = full_name.lower().split(".")
        if len(parts) == 3:
            rows = uc.by_full_name(*parts)
            uc_row = rows[0] if rows else None

    gaps, unchecked = [], []

    def add_gap(requirement, gap_type, where, cdgc_value, uc_signal, action, columns=None):
        gap = {
            "requirementId": requirement["requirementId"],
            "source": requirement.get("source", "Metadata Standard"),
            "where": where,
            "attribute": requirement["attribute"],
            "gap_type": gap_type,
            "cdgc_value": cdgc_value,
            "unity_catalog_signal": uc_signal,
            "evidence": {"cdgc": cdgc_value, "unity_catalog": uc_signal, "read_at": read_at},
            "required_action": action,
            "state": requirement["state"],
        }
        if columns:
            gap["columns"] = columns
        gaps.append(gap)

    def add_unchecked(requirement, reason):
        unchecked.append({
            "requirementId": requirement["requirementId"],
            "state": requirement["state"],
            "check": requirement["check"],
            "reason": reason,
        })

    for requirement in requirements:
        check = requirement["check"]
        attribute = requirement["attribute"]

        # never pass a requirement silently when this skill cannot evaluate it
        if check not in SUPPORTED_CHECKS:
            add_unchecked(requirement, f"No handler for check '{check}' yet")
            continue
        if check != "coverage" and attribute not in KNOWN_ATTRIBUTES and not attribute.startswith("custom."):
            add_unchecked(requirement, f"Attribute '{attribute}' is not mapped to a CDGC field yet")
            continue

        gap = False
        where = cdgc_row["asset_id"]
        cdgc_value = None
        uc_signal = None
        gap_type = "Missing"
        action = "Provide a value"
        columns = None

        if attribute == "core.name":
            cdgc_value = cdgc_row.get("name")
        elif attribute == "core.description":
            cdgc_value = cdgc_row.get("description")
            uc_signal = uc_row.get("comment") if uc_row else None
        elif attribute == "link.domain":
            cdgc_value = cdgc_row.get("domain")
        elif attribute == "link.glossaryTerm":
            cdgc_value = cdgc_row.get("glossary_links", [])
        elif attribute == "stakeholder.owner":
            cdgc_value = cdgc_row.get("owner")
        elif attribute == "stakeholder.steward":
            cdgc_value = cdgc_row.get("steward")
        elif attribute == "classification":
            cdgc_value = cdgc_row.get("classifications", [])
            uc_signal = uc_row.get("tags", {}) if uc_row else {}
        elif attribute.startswith("custom."):
            key = attribute.split(".", 1)[1]
            cdgc_value = cdgc_row.get("custom_attributes", {}).get(key)
        elif attribute == "technical.columns":
            cdgc_value = cdgc_row.get("columns", [])
            uc_signal = [column["name"] for column in uc_row.get("columns", [])] if uc_row else []

        if check == "not_blank":
            gap = _blank(cdgc_value)
        elif check == "has_link":
            gap = not cdgc_value or (isinstance(cdgc_value, list) and len(cdgc_value) == 0)
        elif check == "format":
            gap = _blank(cdgc_value) or not re.match(requirement.get("pattern", ""), str(cdgc_value))
            if gap and not _blank(cdgc_value):
                gap_type = "Invalid"
                action = "Correct the value"
        elif check == "approved_in_cdgc":
            approved = cdgc_row.get("classifications", [])
            gap = not approved or "PII" not in [str(item).upper() for item in approved]
            if gap:
                gap_type = "Unapproved"
                action = "Approve or set it in CDGC"
        elif check == "coverage":
            uc_columns = uc_row.get("columns", []) if uc_row else []
            cdgc_columns = cdgc_row.get("columns") or []
            names = [column["name"] for column in (uc_columns or cdgc_columns)]
            if not names:
                add_unchecked(requirement, "No columns found in CDGC or Unity Catalog to measure coverage on")
                continue
            described_in_cdgc = {column["name"].lower() for column in cdgc_columns if not _blank(column.get("description"))}
            missing = [name for name in names if name.lower() not in described_in_cdgc]
            total = len(names)
            ratio = (total - len(missing)) / total
            gap = ratio < requirement.get("threshold", 1.0)
            cdgc_value = f"{total - len(missing)} of {total} columns described"
            if uc_row:
                uc_described = sum(1 for column in uc_columns if not _blank(column.get("comment")))
                uc_signal = f"{uc_described} of {total} comments present"
            else:
                uc_signal = "No Unity Catalog object"
            if gap:
                gap_type = "Incomplete"
                action = "Complete the rest"
                columns = missing
        elif check == "matches_unity_catalog":
            cdgc_names = {column["name"].lower() for column in cdgc_row.get("columns", [])}
            uc_names = {column["name"].lower() for column in uc_row.get("columns", [])} if uc_row else set()
            gap = cdgc_names != uc_names
            cdgc_value = sorted(cdgc_names)
            uc_signal = sorted(uc_names)
            if gap:
                gap_type = "Out of sync"
                action = "Refresh the technical metadata"

        if gap:
            add_gap(requirement, gap_type, where, cdgc_value, uc_signal, action, columns)

    return {
        "skill": "CAT-02 AssessMetadataGaps",
        "read_at": read_at,
        "gaps": gaps,
        "unchecked": unchecked,
        "counts_by_type": dict(Counter(gap["gap_type"] for gap in gaps)),
        "counts_by_state": dict(Counter(gap["state"] for gap in gaps)),
        "overall_result": "gaps_found" if gaps else "no_gaps",
    }