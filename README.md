# AGLS Agentic Stewardship POC

Read-only skill that checks whether a dataset exists in CDGC and/or Unity Catalog.
Mock data lives in `cdgc_data.json` and `catalog_data.json` (no database to install).
No LLM, no API keys.
The POC implements the priority workflow in order:
CAT-01 DiscoverAssets -> CAT-08 AssessGovernanceRequirements -> CAT-02 AssessMetadataGaps -> CAT-11 ValidateMetadataReadiness.

## Files
| File | Purpose |
|---|---|
| `cat01_discover_assets.py` | The skill (normalize, search CDGC, search Unity Catalog, reconcile and score) |
| `cat08_assess_governance.py` | Builds the asset profile, tier and machine-readable requirements |
| `cat02_assess_metadata_gaps.py` | Applies CAT-08 requirements to CDGC and Unity Catalog metadata |
| `cat11_validate_metadata_readiness.py` | Evaluates the four readiness gates and returns the current state |
| `app.py` | FastAPI chatbot API wrapping the skill |
| `index.html` | Chat page (UI). Edit and refresh, no restart needed |
| `sample_data.json` | Mock CDGC assets + Unity Catalog tables, columns, tags, lineage |
| `sample_requests.json` | 7 test inputs for the command line |
| `requirements.txt` | fastapi, uvicorn |

## Setup (new environment, Python 3.9+)
Windows PowerShell:
    python -m venv venv
    venv\Scripts\Activate.ps1
    pip install -r requirements.txt

Mac/Linux:
    python3 -m venv venv
    source venv/bin/activate
    pip install -r requirements.txt

If PowerShell blocks activation, run once:  Set-ExecutionPolicy -Scope CurrentUser RemoteSigned

## Run option 1: command line (no install needed)
    python cat01_discover_assets.py                       # all 7 sample cases
    python cat01_discover_assets.py --case 3_unity_catalog_only
    python cat01_discover_assets.py --json "{\"object_name\":\"invoices\",\"source_system\":\"Databricks\"}"

## Run option 2: chatbot
    python -m uvicorn app:app --reload
Open http://127.0.0.1:8000 (chat page) or http://127.0.0.1:8000/docs (API).

API call:
    curl -X POST http://127.0.0.1:8000/chat -H "Content-Type: application/json" -d "{\"message\":\"cdgc-1001\"}"

## What to type
| Input | Result |
|---|---|
| cdgc-1001 | FOUND |
| sales_prod.curated.customer_orders | FOUND |
| customer_master databricks | FOUND |
| invoices databricks | FOUND (Unity Catalog only) |
| legacy_budget SAP | FOUND (CDGC only) |
| customer_master (name alone) | NEEDS A CHOICE |
| supplier_scorecard | NOT FOUND |

## Add your own data
Edit `sample_data.json` (re-read on every request). Add an asset under `cdgc_assets`
or a table under `unity_catalog.tables`. CDGC links to Unity Catalog through `uc_full_name`.

## Going live later
Only `CdgcClient` and `UnityCatalogClient` in `cat01_discover_assets.py` change
(CDGC Search REST API, Databricks SQL statements API). The skill logic stays the same.
