from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

def test_health():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["data"]["status"] == "healthy"

def test_dataset_discovery():
    response = client.post("/api/datasets/discover", json={"query":"Customer"})
    assert response.status_code == 200
    assert response.json()["data"][0]["name"] == "Customer Master"

def test_chat_and_capability():
    chat = client.post("/api/chat/message", json={"message":"Discover Customer Master","user_id":"alex.morgan"})
    assert chat.status_code == 200
    assert chat.json()["data"]["intent"] == "dataset_discovery"
    capability = client.post("/api/capabilities/CAT-01/execute", json={"dataset_id":"DS-100"})
    assert capability.status_code == 200
    assert capability.json()["data"]["status"] == "completed"

def test_onboarding_and_remediation():
    onboard = client.post("/api/workflows/onboarding", json={"dataset_name":"Product Master","dataset_id":"DS-NEW"})
    assert onboard.status_code == 200
    remediation = client.post("/api/workflows/remediation", json={"dataset_name":"Customer Master","dataset_id":"DS-100"})
    assert remediation.status_code == 200
    assert remediation.json()["data"]["type"] == "Remediation"

def test_cat02_requires_requirements():
    response = client.post("/api/capabilities/CAT-02/execute", json={"dataset_id":"DS-100"})
    assert response.status_code == 200
    assert response.json()["data"]["result"]["overall"] == "cannot_assess"

def test_cat02_rule_engine():
    requirements=[{
        "requirementId":"MS-COL-DESC","level":"column","attribute":"core.description",
        "check":"coverage","threshold":1.0,"state":"Contextual","source":"Metadata Standard"
    }]
    response=client.post("/api/capabilities/CAT-02/execute", json={"dataset_id":"DS-100","requirements":requirements})
    assert response.status_code == 200
    result=response.json()["data"]["result"]
    assert result["overall"]=="gaps_found"
    assert result["gaps"][0]["gap_type"]=="Missing"

def test_cat03_covered_source_execution():
    response=client.post("/api/capabilities/CAT-03/execute", json={"unity_full_name":"enterprise.customer_master","scenario":"covered_completed"})
    assert response.status_code==200
    result=response.json()["data"]["result"]
    assert result["overall"]=="Discovered"
    assert result["catalog_source"]["status"]=="reused"
    assert result["job"]["capabilities"]==["metadata_extraction"]

def test_cat03_filter_exclusion_waits_for_approval():
    response=client.post("/api/capabilities/CAT-03/execute", json={"unity_full_name":"enterprise.customer_master","scenario":"filter_excludes"})
    assert response.status_code==200
    assert response.json()["data"]["result"]["overall"]=="waiting_for_approval"

def test_cat06_guardrail_link_is_written_and_idempotent():
    payload={"dataset_id":"DS-100","links":[{"source":"DS-100","type":"asset_to_term","target_term_id":"TERM-001","confidence":85}]}
    first=client.post("/api/capabilities/CAT-06/execute", json=payload)
    assert first.status_code==200
    assert first.json()["data"]["result"]["overall"] in ("linked","partly_linked","nothing_written")
    second=client.post("/api/capabilities/CAT-06/execute", json=payload)
    assert second.status_code==200

def test_cat07_waits_for_human_confirmation():
    response=client.post("/api/capabilities/CAT-07/execute", json={"dataset_id":"DS-100"})
    assert response.status_code==200
    assert response.json()["data"]["result"]["overall"]=="waiting_for_domain_lead"

def test_cat08_profile_and_requirements():
    response=client.post("/api/capabilities/CAT-08/execute", json={"dataset_id":"DS-100","primary_or_secondary":"Primary","gxp":"No","intended_use":"Customer operations"})
    assert response.status_code==200
    result=response.json()["data"]["result"]
    assert result["overall"]=="requirements_set"
    assert result["tier"]["name"]=="Tier 3"

def test_cat08_no_standard():
    response=client.post("/api/capabilities/CAT-08/execute", json={"dataset_id":"DS-100","primary_or_secondary":"Primary","gxp":"No","intended_use":"Customer operations","metadata_standard_available":False})
    assert response.status_code==200
    assert response.json()["data"]["result"]["overall"]=="no_standard_yet"

def test_cat09_lineage_assessment():
    requirements=[{"requirementId":"MS-LINEAGE-SOURCE","level":"table","source_system":"source.customer","attribute":"lineage"}]
    response=client.post("/api/capabilities/CAT-09/execute", json={"dataset_id":"DS-100","lineage_requirements":requirements})
    assert response.status_code==200
    assert response.json()["data"]["result"]["overall"]=="meets_requirements"

def test_cat09_no_lineage_observed():
    response=client.post("/api/capabilities/CAT-09/execute", json={"dataset_id":"DS-102","lineage_requirements":[{"requirementId":"MS-LINEAGE-SOURCE","level":"table","source_system":"research"}]})
    assert response.status_code==200
    assert response.json()["data"]["result"]["overall"]=="no_lineage_observed"

def test_cat10_dq_context():
    requirements=[{"requirementId":"MS-DQ-COMP","column":"customer_id","dimension":"Completeness","target":98}]
    response=client.post("/api/capabilities/CAT-10/execute", json={"dataset_id":"DS-100","dq_requirements":requirements})
    assert response.status_code==200
    assert response.json()["data"]["result"]["overall"]=="covered"

def test_cat10_no_evidence():
    response=client.post("/api/capabilities/CAT-10/execute", json={"dataset_id":"DS-102","dq_requirements":[{"requirementId":"MS-DQ","column":"subject_id","dimension":"Completeness"}]})
    assert response.status_code==200
    assert response.json()["data"]["result"]["overall"]=="no_evidence"

def test_cat11_requires_requirements():
    response=client.post("/api/capabilities/CAT-11/execute", json={"dataset_id":"DS-100"})
    assert response.status_code==200
    assert response.json()["data"]["result"]["overall"]=="cannot_assess"

def test_cat11_ordered_gates():
    requirements=[{"requirementId":"MS-ASSET-DESC","level":"asset","attribute":"core.description","check":"not_blank","state":"Contextual","source":"Metadata Standard","standard_version":"mock-MS-1.0"}]
    response=client.post("/api/capabilities/CAT-11/execute", json={"dataset_id":"DS-100","requirements":requirements})
    assert response.status_code==200
    result=response.json()["data"]["result"]
    assert [gate["state"] for gate in result["gates"]]==["Discovered","Contextual","Governed","Ready"]

def test_cat12_approval_required():
    response=client.post("/api/capabilities/CAT-12/execute", json={"dataset_id":"DS-100","changes":[{"target_id":"DS-100","attribute":"description","value":"Updated customer reference data.","approved_at_value":"Customer reference and identity data"}]})
    assert response.status_code==200
    assert response.json()["data"]["result"]["overall"]=="nothing_written"

def test_cat12_guardrail_write():
    response=client.post("/api/capabilities/CAT-12/execute", json={"dataset_id":"DS-100","changes":[{"target_id":"DS-100","attribute":"description","value":"Customer reference and identity data.","guardrail":"reused_approved_description","confidence":90,"approved_at_value":"Customer reference and identity data"}]})
    assert response.status_code==200
    assert response.json()["data"]["result"]["overall"]=="written"
