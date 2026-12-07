# SpecFix AI

**Product-Specification to End-to-End Test Synthesizer & Static Code Parity Engine**

SpecFix AI is a local-first Streamlit and Python engineering workbench that converts unstructured product specifications (`.txt`, `.pdf`, `.docx`, or pasted text) into structured requirements, ambiguity audit reports, approval-gated acceptance criteria, Gherkin BDD scenarios, AST-validated Playwright Python tests, isolated Chromium execution results, and Python AST code parity traceability reports persisted in SQLite.

---

## Problem Statement

Product specifications frequently enter engineering workflows with vague language, conflicting rules, or missing boundary conditions. Translating specifications into structured acceptance criteria, BDD scenarios, automated browser tests, and source-code traceability matrices manually is slow and error-prone, and gaps between specified requirements, test execution, and implemented code often go unnoticed until late in delivery.

---

## Main Capabilities

| Module | Implemented Functionality |
| :--- | :--- |
| **Dashboard** | Workspace KPI summary, project creation modal (`New Project`), project cards, sample-data vs user-project labeling, and SQLite-backed activity feed |
| **Requirements** | Text, `.txt`, `.pdf`, and `.docx` specification ingestion; Gemini structured requirement extraction; interactive review/editing; SQLite persistence (`Approved` status gating) |
| **AI Analysis** | Ambiguity detection (`High`, `Medium`, `Low` severity; categorization; clarification questions; suggested rewrites), status workflow (`Open`, `Reviewed`, `Resolved`), and improvement approval |
| **Test Cases** | Four-tab pipeline gated on prior approvals: Acceptance Criteria synthesis, Gherkin BDD generation & `.feature` download, AST-guarded Playwright Python script synthesis, and isolated Chromium execution against `sample_app` |
| **Code Parity** | Non-executing Python AST extraction (`.py` uploads, guarded `.zip` uploads, or sample `auth_app.py`) paired with Gemini semantic requirement-to-code mapping (`IMPLEMENTATION_EVIDENCE_FOUND`, `PARTIAL_IMPLEMENTATION_EVIDENCE`, `NO_IMPLEMENTATION_EVIDENCE_FOUND`, `REQUIRES_MANUAL_REVIEW`) |
| **Reports** | Per-project traceability matrix combining requirements, criteria, Gherkin scenarios, Playwright tests, browser execution pass/fail counts, and Code Parity evidence with CSV export |
| **Settings** | Masked Gemini API key presence indicator, live connectivity verification, SQLite-persisted model/temperature/token/timeout configuration, and explicit confirmation guard before writing non-secret keys to `.env` |

---

## Architecture Overview

```mermaid
flowchart LR
    UI["Streamlit UI (app.py + src/pages/)"] --> Services["Domain Services (services/)"]
    Services --> Gemini["Google Gen AI SDK (Structured JSON + Pydantic)"]
    Services --> Parser["Document Parser (TXT / PDF / DOCX)"]
    Services --> PW["Playwright Runner (AST Guard + Chromium Pytest)"]
    PW --> SampleApp["Sample Auth Server (sample_app/auth_app.py)"]
    Services --> Parity["Code Ingestion + Python AST Analyzer"]
    UI --> Repo["SQLite Repositories (src/database/)"]
    Services --> Repo
    Repo --> DB[("SQLite (data/specfix.db)")]
```

---

## Technology Stack

- **UI Framework**: Streamlit (`>=1.38.0,<2.0.0`)
- **Validation & Schemas**: Pydantic v2 (`>=2.7.0,<3.0.0`)
- **LLM Integration**: `google-genai` (`>=1.0.0,<4.0.0`)
- **Document Parsing**: `pypdf` (`>=5.0.0,<8.0.0`), `python-docx` (`>=1.1.0,<2.0.0`)
- **Browser Automation & Test Runner**: `playwright` (`>=1.48.0,<2.0.0`), `pytest` (`>=8.0.0,<10.0.0`), `pytest-playwright` (`>=0.5.0,<1.0.0`)
- **Sample Target Web App**: FastAPI (`>=0.115.0,<1.0.0`), Uvicorn (`>=0.30.0,<1.0.0`)
- **Persistence**: Python standard-library `sqlite3`
- **Configuration**: `python-dotenv` (`>=1.0.0,<2.0.0`)

---

## Project Directory Structure

```text
specfix-ai/
├── app.py                        # Streamlit entrypoint and page router
├── requirements.txt              # Runtime and test dependencies
├── .env.example                  # Environment variable template (placeholders only)
├── .gitignore                    # Git exclusion rules (.env, *.db, caches, logs)
├── .streamlit/
│   └── config.toml               # Streamlit light theme and client settings
├── assets/
│   └── screenshots/              # Verified UI screenshots
├── data/
│   └── .gitkeep                  # Placeholder for runtime data/specfix.db
├── sample_app/
│   └── auth_app.py               # Dedicated FastAPI authentication target app
├── services/
│   ├── ambiguity_service.py      # Ambiguity audit engine
│   ├── ast_analyzer.py           # Static Python AST extractor
│   ├── bdd_validator.py          # Criteria and Gherkin validation rules
│   ├── code_ingestion.py         # Guarded .py / .zip / sample source loader
│   ├── code_parity_service.py    # Requirement-to-AST mapping service
│   ├── document_parser.py        # TXT / PDF / DOCX text extraction
│   ├── gemini_service.py         # Base Gemini client and requirement analyzer
│   ├── playwright_service.py     # Playwright synthesizer and isolated runner
│   ├── playwright_validator.py   # AST security and snake_case API validator
│   ├── reporting_service.py      # Traceability aggregation and CSV builder
│   ├── settings_service.py       # Configuration persistence and connectivity check
│   └── test_synthesis_service.py # Acceptance criteria and Gherkin generators
├── src/
│   ├── config.py                 # Paths, limits, model defaults, theme tokens, nav config
│   ├── database/                 # SQLite schema, connection manager, seed, repositories
│   ├── models/
│   │   └── schemas.py            # Pydantic request, response, and record models
│   ├── pages/                    # Dashboard, Requirements, AI Analysis, Test Cases, Code Parity, Reports, Settings
│   └── ui/                       # Shared components, sidebar navigation, global CSS
└── tests/                        # Unit, security, integration, Playwright, and AppTest suites
```

---

## Prerequisites

- **Operating System**: Windows 10/11 (tested on Windows with Python 3.14)
- **Python**: Python 3.11+
- **Browser Engine**: Chromium installed via Playwright
- **API Key**: A valid Google Gemini API key (`GEMINI_API_KEY`) for live AI analysis and test synthesis

---

## Installation Instructions for Windows

### 1. Clone the Repository

```powershell
git clone https://github.com/astr012/specfix-ai.git
cd specfix-ai
```

### 2. Virtual Environment Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Playwright Browser Setup

Install the Chromium binary required for isolated Playwright test execution:

```powershell
python -m playwright install chromium
```

### 4. Environment Variable Configuration & Gemini API Key Setup

Copy `.env.example` to `.env` and add your Gemini API key:

```powershell
Copy-Item .env.example .env
```

Edit `.env`:

```ini
GEMINI_API_KEY=your_actual_gemini_api_key
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_TEMPERATURE=0.2
GEMINI_MAX_OUTPUT_TOKENS=4096
```

- Never commit `.env` to version control (`.env` is excluded in `.gitignore`).
- The Settings page masks key presence (`Configured` / `Not Configured`) and never prints or logs secret values.

### 5. Database Initialization

No separate migration command is required. On first launch (`app.py`), SpecFix AI automatically initializes `data/specfix.db` and seeds 3 labeled sample baseline projects (`is_sample=1`).

---

## Application Launch Command

Standard launch:

```powershell
python -m streamlit run app.py
```

If running on Windows with Python 3.14 and you observe `watchdog` file-watcher semaphore errors when browser tabs disconnect, use polling mode:

```powershell
python -m streamlit run app.py --server.fileWatcherType poll
```

---

## Test Execution Command

Run the automated unit, security, database, Playwright, and Streamlit `AppTest` regression suite:

```powershell
python -m pytest -v
```

*(Note: Individual tests that require live external network connectivity are isolated cleanly; live Gemini connectivity and browser execution can also be verified inside the running app via **Settings** and **Test Cases**.)*

---

## Sample Workflow

1. Open **Dashboard** and click **New Project** to create an isolated project in SQLite.
2. Open the project in **Requirements**, paste a specification or upload a `.txt` / `.pdf` / `.docx` file, run **Analyze Requirements**, review extracted items, and click **Save Approved Requirements**.
3. Open **AI Analysis**, select the project under **Target Project**, run **Run Ambiguity Analysis**, and review/resolve detected issues.
4. Open **Test Cases**:
   - **Acceptance Criteria**: Generate and approve criteria.
   - **Gherkin Scenarios**: Generate, edit, export `.feature`, and approve scenarios.
   - **Generated Playwright Tests**: Generate Python Playwright scripts, approve tests, and click **Execute Approved Playwright Tests** to run them in headless Chromium against `sample_app/auth_app.py`.
   - **Test Execution Results**: Inspect execution durations, status, and failure tracebacks.
5. Open **Code Parity**, choose `Select Sample Project (auth_app.py)` or upload `.py` / `.zip` Python source files, and click **Run Code Parity Analysis**.
6. Open **Reports** to review unified requirement traceability metrics and export the CSV traceability report.

---

## Security Limitations

- **Single-Tenant Local Workbench**: SpecFix AI has no user authentication, session authorization, or role-based access control and is intended for local single-user execution, not multi-tenant internet exposure.
- **Playwright Script Execution Boundary**: Generated Playwright tests are AST-validated to allow only `re`, `pytest`, and `playwright.sync_api` imports targeting `localhost` / `127.0.0.1` inside a temporary directory with stripped LLM API keys; however, execution runs in a local Python `pytest` subprocess rather than an OS/container sandbox.
- **Code Parity Scope**: Uploaded `.py` and `.zip` files (guarded against path traversal, symlinks, excessive archive depth, and oversized payloads) are parsed strictly with `ast.parse` and never executed; only Python source files are supported.
- **Local `.env` Handling**: `GEMINI_API_KEY` is read from `.env`/environment and excluded from `app_settings` SQLite records and child Playwright processes.

---

## Current Known Limitations

- **Python Target Only for Code Parity**: Static AST analysis (`services/ast_analyzer.py`) inspects Python (`.py`) files only.
- **Sample App Target for Browser Runs**: Generated Playwright scripts execute against the bundled FastAPI `sample_app/auth_app.py` contract (or an approved localhost target URL).
- **LLM Output Variance**: Structured Gemini outputs for Playwright selectors/assertions vary across runs and may require user review/editing in **Generated Playwright Tests** prior to approval.
- **Cross-Page Project Sync Quirks on Sidebar Navigation**: Direct selection via the `Target Project` dropdown works on every page, and clicking **Open \<project\>** on the Dashboard opens **Requirements** with that project selected; however, navigating immediately via sidebar buttons to subsequent pages in live Streamlit `1.56.0` sessions can display the first dropdown project until `Target Project` is selected on that page.
- **Python 3.14 `watchdog` Teardown Issue**: On Windows Python 3.14, Streamlit's default `fileWatcherType=auto` can raise a `watchdog` semaphore crash when closing WebSocket connections (`--server.fileWatcherType poll` avoids this).
- **No PDF Export**: Reports support CSV download; PDF generation is not included.

---

## Screenshots

### Dashboard (Desktop)
![SpecFix AI Dashboard Desktop](assets/screenshots/dashboard_desktop.png)

### Dashboard (Mobile `<480px`)
![SpecFix AI Dashboard Mobile](assets/screenshots/dashboard_mobile.png)

### Playwright Browser Execution Results
![SpecFix AI Playwright Execution Results](assets/screenshots/test_execution_desktop.png)

### Unified Traceability Reports
![SpecFix AI Traceability Reports](assets/screenshots/reports_desktop.png)
