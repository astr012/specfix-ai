# SpecFix AI — Live Demonstration Script

**Target duration:** 5–7 minutes  
**Audience:** Technical and product stakeholders  
**Presenter note:** Read the Pre-Demo Checklist before opening your laptop in front of the room.

---

## Pre-Demo Checklist

Complete every item at least 10 minutes before the presentation begins.

- [ ] `python -m streamlit run app.py` is running and the browser tab is open at `http://localhost:8501`
- [ ] `.env` contains a valid `GEMINI_API_KEY` (verify on the **Settings** page — status shows **Configured**)
- [ ] `assets/demo/login_auth_requirements.txt` is accessible from your file manager or desktop for a quick upload
- [ ] `sample_app/auth_app.py` is present (bundled; no extra setup needed)
- [ ] Internet connection is live (Gemini API calls require outbound HTTPS)
- [ ] Browser zoom is set to 100 % — no toolbar menus hidden
- [ ] Close all unrelated browser tabs and notifications (focus mode / Do Not Disturb on)
- [ ] Run the full test suite once (`python -m pytest -v`) to confirm the environment is clean
- [ ] Have a plain `.py` file ready on your desktop for the Code Parity upload step (e.g., `sample_app/auth_app.py` saved as a copy, or any small Python module)

---

## Timing Guide

| Steps | Segment | Suggested time |
|-------|---------|---------------|
| 1–2 | Project creation + spec upload | ~45 s |
| 3 | Gemini requirement extraction | ~45 s |
| 4–5 | Ambiguity detection + resolution | ~45 s |
| 6–7 | Acceptance criteria | ~45 s |
| 8–9 | Gherkin + Playwright generation | ~60 s |
| 10–11 | Chromium test execution + results | ~60 s |
| 12–13 | Code Parity analysis | ~45 s |
| 14 | Report export | ~20 s |
| 15 | Restart + persistence check | ~20 s |
| **Total** | | **~6 min 5 s** |

Add 30 s of buffer for audience questions between steps 11 and 12.

---

## Step-by-Step Script

---

### Step 1 — Create a New Project `[💻 LOCAL ONLY]`

**What to do:**
1. Open the **Dashboard** page (default landing page).
2. Click the **New Project** button (top-right of the workspace area).
3. In the modal, type `Login Authentication System` as the project name.
4. Click **Create**.

**Expected result:** A new project card labeled "Login Authentication System" appears in the project grid. The activity feed at the bottom logs the creation event.

**Estimated time:** ~15 s

---

### Step 2 — Upload the Sample Requirements Document `[💻 LOCAL ONLY]`

**What to do:**
1. Click **Open** on the "Login Authentication System" project card — the **Requirements** page opens with that project pre-selected.
2. Under **Specification Input**, select the **Upload File** tab.
3. Click **Browse files** and select `assets/demo/login_auth_requirements.txt`.
4. Confirm the filename appears in the uploader and the text preview populates.

**Expected result:** The raw specification text — describing the login form, email validation, credential verification, dashboard, and logout — is visible in the preview area.

**Estimated time:** ~20 s

**📸 [SCREENSHOT] — Requirements page with uploaded spec text visible in preview**

---

### Step 3 — Extract Requirements Using Gemini AI `[🔑 REQUIRES GEMINI API KEY]`

**What to do:**
1. Click **Analyze Requirements**.
2. Wait for the spinner to resolve (typically 10–20 s).
3. Review the structured list of extracted requirements.
4. Click **Save Approved Requirements** to persist them.

**Expected result:** Gemini returns a numbered list of discrete, structured requirements (e.g., "Email field is required", "Session cookie must be HTTP-only", "Dashboard redirects unauthenticated users to /login"). Each item shows a title and description. The save button moves the project to **Approved** status.

**Estimated time:** ~40 s (including API latency)

---

### Step 4 — Run Ambiguity Detection `[🔑 REQUIRES GEMINI API KEY]`

**What to do:**
1. Navigate to **AI Analysis** using the sidebar.
2. Confirm **Login Authentication System** is selected in the **Target Project** dropdown.
3. Click **Run Ambiguity Analysis**.
4. Wait for results.

**Expected result:** A list of flagged ambiguities appears, each labeled **High**, **Medium**, or **Low** severity. Each entry includes a category, the ambiguous text excerpt, a clarifying question, and a suggested rewrite.

**Estimated time:** ~25 s

---

### Step 5 — Review and Resolve an Ambiguity `[💻 LOCAL ONLY]`

**What to do:**
1. Expand one **High** or **Medium** severity issue.
2. Read the clarification question and suggested rewrite aloud to the audience.
3. Click **Mark as Reviewed**, then **Mark as Resolved** on that issue.

**Expected result:** The issue status updates from **Open** → **Reviewed** → **Resolved** with a timestamp. The severity badge updates visually.

**Estimated time:** ~20 s

**📸 [SCREENSHOT] — AI Analysis page showing resolved ambiguity with status badge**

---

### Step 6 — Generate Acceptance Criteria `[🔑 REQUIRES GEMINI API KEY]`

**What to do:**
1. Navigate to **Test Cases** using the sidebar.
2. Click the **Acceptance Criteria** tab (first tab).
3. Click **Generate Acceptance Criteria**.
4. Wait for the structured criteria list to appear.

**Expected result:** Gemini returns testable, specific acceptance criteria derived from the approved requirements (e.g., "Given an empty email field, when the form is submitted, then the error 'Email is required.' is displayed.").

**Estimated time:** ~25 s

---

### Step 7 — Review and Approve Criteria `[💻 LOCAL ONLY]`

**What to do:**
1. Scroll through the criteria list.
2. Click **Approve All Criteria** (or approve individual items).

**Expected result:** All criteria flip to **Approved** status. The **Gherkin Scenarios** tab becomes active.

**Estimated time:** ~15 s

---

### Step 8 — Generate Gherkin Scenarios `[🔑 REQUIRES GEMINI API KEY]`

**What to do:**
1. Click the **Gherkin Scenarios** tab.
2. Click **Generate Gherkin Scenarios**.
3. Review the generated `.feature` file content.
4. Click **Approve Gherkin Scenarios**.
5. Optionally click **Download .feature File** to save the BDD spec.

**Expected result:** A complete Gherkin feature file appears with `Feature:`, `Scenario:`, `Given`, `When`, `Then` blocks covering login success, validation errors, and logout. Approval unlocks the **Generated Playwright Tests** tab.

**Estimated time:** ~25 s

**📸 [SCREENSHOT] — Gherkin tab showing generated scenarios with Approve button**

---

### Step 9 — Generate Playwright Tests `[🔑 REQUIRES GEMINI API KEY]`

**What to do:**
1. Click the **Generated Playwright Tests** tab.
2. Click **Generate Playwright Tests**.
3. Review the Python test script shown in the editor area.
4. Click **Approve Playwright Tests**.

**Expected result:** A valid Python `pytest` + Playwright script appears targeting `#email`, `#password`, `#login-button`, and `#error-message` selectors on the sample auth app. The AST validator confirms the script passes security checks (only `re`, `pytest`, `playwright.sync_api` imports allowed). Approval enables the **Execute Approved Playwright Tests** button.

**Estimated time:** ~25 s

---

### Step 10 — Execute Tests Using Chromium Browser `[💻 LOCAL ONLY]`

**What to do:**
1. Click **Execute Approved Playwright Tests**.
2. Watch the execution status indicator.

**Expected result:** SpecFix AI spins up the bundled FastAPI `sample_app/auth_app.py` on a free localhost port, runs `pytest` with the Playwright Chromium driver in a temporary sandbox directory, and streams status back to the UI. No manual server setup is required.

**Estimated time:** ~30–45 s (browser launch + test run)

> **💬 What to Say — Playwright Execution**
>
> *"What just happened is significant: SpecFix AI started a real web server, launched a headless Chromium browser, logged in with valid and invalid credentials, verified error messages, confirmed the redirect, and checked logout — all from a plain-English product spec. No test code was written by hand."*

---

### Step 11 — Display Actual Test Results `[💻 LOCAL ONLY]`

**What to do:**
1. Click the **Test Execution Results** tab (fourth tab in Test Cases).
2. Scroll through the result rows.

**Expected result:** Each test function is listed with its pass/fail status, execution duration in milliseconds, and — for any failures — the full traceback. A summary shows total passed / failed counts.

**Estimated time:** ~15 s

**📸 [SCREENSHOT] — Test Execution Results tab with pass/fail status and durations**

---

### Step 12 — Upload a Python Codebase for Code Parity Analysis `[💻 LOCAL ONLY]`

**What to do:**
1. Navigate to **Code Parity** using the sidebar.
2. Under **Source Input**, choose **Select Sample Project (auth_app.py)** (this loads the bundled `sample_app/auth_app.py` without any upload). Alternatively, choose **Upload .py File** and select any small Python module from your desktop.
3. Click **Analyze Source Code** (or the equivalent parse button) to trigger AST extraction.

**Expected result:** The AST analyzer extracts all classes, functions, route handlers, and decorators from the uploaded Python files without executing any code. A summary shows file names, symbol counts, and line ranges.

**Estimated time:** ~15 s

---

### Step 13 — Display Requirement-to-Code Traceability `[🔑 REQUIRES GEMINI API KEY]`

**What to do:**
1. Click **Run Code Parity Analysis**.
2. Wait for Gemini to map each approved requirement against the extracted AST.

**Expected result:** A traceability table appears with one row per requirement. Each row shows the requirement title, parity status (`IMPLEMENTATION_EVIDENCE_FOUND`, `PARTIAL_IMPLEMENTATION_EVIDENCE`, `NO_IMPLEMENTATION_EVIDENCE_FOUND`, or `REQUIRES_MANUAL_REVIEW`), the matching source file and function name, relevant line numbers, confidence level, and a brief rationale.

**Estimated time:** ~25 s

**📸 [SCREENSHOT] — Code Parity traceability table with status badges and line numbers**

> **💬 What to Say — Code Parity**
>
> *"This is a pure static analysis pass — no code runs, nothing executes. SpecFix AI reads the Python AST, identifies which route handlers and conditional branches exist, then uses the LLM to reason about which product requirements those structures implement. The result is an auditable traceability matrix that would otherwise take hours to maintain by hand."*

---

### Step 14 — Generate and Export a Report (CSV) `[💻 LOCAL ONLY]`

**What to do:**
1. Navigate to **Reports** using the sidebar.
2. Confirm **Login Authentication System** is selected.
3. Review the unified traceability matrix — requirements, criteria counts, Gherkin scenario counts, Playwright test counts, execution pass/fail totals, and Code Parity statuses in one table.
4. Click **Export CSV**.

**Expected result:** A `.csv` file download begins. The file contains one row per requirement with all pipeline columns. The on-screen table updates with the current run's data.

**Estimated time:** ~20 s

**📸 [SCREENSHOT] — Reports page with full traceability matrix visible before CSV export**

---

### Step 15 — Restart Streamlit and Verify Data Persistence `[💻 LOCAL ONLY]`

**What to do:**
1. In your terminal, press `Ctrl+C` to stop the Streamlit process.
2. Run `python -m streamlit run app.py` again.
3. Navigate to the **Dashboard**.
4. Click **Open** on the "Login Authentication System" project card.
5. Navigate through **Requirements**, **AI Analysis**, and **Reports** briefly.

**Expected result:** All data — project, requirements, ambiguities, criteria, Gherkin scenarios, Playwright scripts, execution results, and Code Parity mappings — are restored exactly from `data/specfix.db`. Nothing is held in memory; SQLite is the single source of truth.

**Estimated time:** ~20 s

**📸 [SCREENSHOT] — Dashboard after restart showing "Login Authentication System" project card with full metrics intact**

---

## Quick Reference — Labels at a Glance

| Label | Meaning |
|-------|---------|
| `[🔑 REQUIRES GEMINI API KEY]` | Step makes an outbound call to the Gemini API. Requires a valid key in `.env` and internet access. |
| `[💻 LOCAL ONLY]` | Step is entirely local — SQLite reads/writes, subprocess execution, or UI navigation. Works offline. |
| `[📸 SCREENSHOT]` | Recommended moment to capture a screenshot for slides or documentation. |

---

## Troubleshooting Quick-Reference

| Symptom | Likely cause | Fix |
|---------|-------------|-----|
| Gemini spinner runs > 30 s | API key invalid or quota exhausted | Check **Settings** → **Verify Connectivity** |
| Playwright execution returns 0 tests | Gherkin not yet approved | Go back to Gherkin tab and click **Approve** |
| Playwright execution fails with import error | AST validator blocked a disallowed import | Regenerate tests; the LLM occasionally adds `requests` or `os` |
| Code Parity table empty | Requirements not approved | Return to Requirements tab and save with Approved status |
| Streamlit shows blank page on restart | Port conflict | Kill old process: `Get-Process python | Stop-Process` |
| `watchdog` semaphore error on Python 3.14 | Known Windows/Python 3.14 issue | Use `python -m streamlit run app.py --server.fileWatcherType poll` |
