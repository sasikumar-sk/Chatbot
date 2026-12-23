from collections import Counter
from datetime import datetime, timezone

from cat02_assess_metadata_gaps import assess_metadata_gaps

STATE_ORDER = ["Discovered", "Contextual", "Governed", "Ready"]


def validate_metadata_readiness(asset_reference, requirements, standard_version, data, approved_exceptions=None, review_cadence=None):
    approved_exceptions = approved_exceptions or []
    gaps_result = assess_metadata_gaps(asset_reference, requirements, data)
    base = {
        "skill": "CAT-11 ValidateMetadataReadiness",
        "evidence_gathered_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "standard_version": standard_version,
        "exceptions": {"in_force": approved_exceptions, "requested": []},
        "review_cadence": review_cadence,
    }

    # the asset is not in CDGC, so no state can be judged
    if gaps_result["overall_result"] == "cannot_assess":
        gate_results = {
            state: {"status": "not_passed" if state == "Discovered" else "blocked", "passed": False,
                    "remaining_gaps": 0, "requirements_checked": 0}
            for state in STATE_ORDER
        }
        return {**base, "state_reached": None, "next_state": "Discovered", "gate_results": gate_results,
                "remaining_gaps": [], "later_gaps": [], "unchecked": [],
                "overall_result": "cannot_assess", "reason": gaps_result["reason"]}

    exception_ids = {item["requirementId"] for item in approved_exceptions if not item.get("expired", False)}
    effective_gaps = [gap for gap in gaps_result["gaps"] if gap["requirementId"] not in exception_ids]
    unchecked = gaps_result.get("unchecked", [])
    requirements_per_state = Counter(item["state"] for item in requirements)

    # gates run in order; one that does not pass blocks every gate above it
    gate_results, reached, blocked_by = {}, None, None
    for state in STATE_ORDER:
        state_gaps = [gap for gap in effective_gaps if gap["state"] == state]
        state_unchecked = [item for item in unchecked if item["state"] == state]
        checked = requirements_per_state.get(state, 0)
        if blocked_by:
            status = "blocked"
        elif checked == 0 or state_unchecked:
            status = "not_evaluated"        # no rule to judge this state by: never reported as Passed
        elif state_gaps:
            status = "not_passed"
        else:
            status = "passed"
        gate_results[state] = {
            "status": status,
            "passed": status == "passed",
            "remaining_gaps": len(state_gaps),
            "requirements_checked": checked,
            **({"blocked_by": blocked_by} if status == "blocked" else {}),
        }
        if status == "passed":
            reached = state
        elif not blocked_by:
            blocked_by = state

    next_state = blocked_by
    remaining = [gap for gap in effective_gaps if gap["state"] == next_state] if next_state else []
    later = [gap for gap in effective_gaps if next_state and STATE_ORDER.index(gap["state"]) > STATE_ORDER.index(next_state)]

    if not next_state:
        overall = "Ready" if review_cadence else "ready_pending_review_cadence"
    elif gate_results[next_state]["status"] == "not_evaluated":
        overall = "checks_not_evaluated"
    else:
        overall = "lower_state_with_gaps"

    return {
        **base,
        "state_reached": reached,
        "next_state": next_state,
        "gate_results": gate_results,
        "remaining_gaps": remaining,          # gaps that block the NEXT state only
        "later_gaps": later,                  # gaps waiting in higher states
        "unchecked": unchecked,
        "overall_result": overall,
    }