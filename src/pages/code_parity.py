"""Code Parity Engine page: safe code ingestion, AST extraction, parity mapping, and traceability."""

import json
from pathlib import Path

import streamlit as st

from services.ast_analyzer import ASTAnalysisError, analyze_project_sources
from services.bdd_validator import QualityValidationError
from services.code_ingestion import (
    CodeIngestionError,
    ingest_python_files,
    ingest_zip_archive,
    load_sample_project_sources,
)
from services.code_parity_service import (
    CodeParityService,
    CodeParityValidationError,
    build_ast_summary_payload,
)
from services.gemini_service import (
    GeminiAPIError,
    GeminiConfigError,
    GeminiRateLimitError,
    GeminiResponseError,
)
from services.settings_service import get_effective_model_config
from src.config import DEFAULT_DB_PATH
from src.database.repository import (
    list_acceptance_criteria,
    list_approved_requirements,
    list_code_parity_results,
    list_code_parity_runs,
    list_gherkin_scenarios,
    list_projects,
    list_test_execution_results,
    save_code_parity_run,
)
from src.models.schemas import (
    CodeParityRecord,
    CodeParityRunRecord,
    ParsedSourceFile,
    Project,
    SavedRequirement,
)
from src.ui.components import (
    render_ai_status_banner,
    render_empty_card,
    render_metric_grid,
    render_page_header,
    select_workspace_project,
)

PARITY_STATUS_OPTIONS = [
    "All",
    "IMPLEMENTATION_EVIDENCE_FOUND",
    "PARTIAL_IMPLEMENTATION_EVIDENCE",
    "NO_IMPLEMENTATION_EVIDENCE_FOUND",
    "REQUIRES_MANUAL_REVIEW",
]


def _ingest_selected_source(mode: str) -> tuple[str, dict[str, str]] | None:
    if mode == "Select Sample Project (auth_app.py)":
        return load_sample_project_sources()

    if mode == "Upload Python Files (.py)":
        uploaded_py = st.file_uploader(
            "Upload one or more Python (.py) source files",
            type=["py"],
            accept_multiple_files=True,
            key="cp_py_uploader",
        )
        if not uploaded_py:
            return None
        file_pairs = [(f.name, f.getvalue()) for f in uploaded_py]
        project_label = file_pairs[0][0] if len(file_pairs) == 1 else f"{len(file_pairs)} Uploaded Python Files"
        return project_label, ingest_python_files(file_pairs)

    uploaded_zip = st.file_uploader(
        "Upload Python Project Archive (.zip)",
        type=["zip"],
        accept_multiple_files=False,
        key="cp_zip_uploader",
    )
    if uploaded_zip is None:
        return None
    return uploaded_zip.name, ingest_zip_archive(uploaded_zip.name, uploaded_zip.getvalue())


def _render_input_section(
    selected_project: Project,
    approved_reqs: list[SavedRequirement],
    parity_service: CodeParityService,
    db_path: Path,
) -> None:
    st.markdown(
        '<div class="sf-section-title">Source Code Ingestion &amp; AST Parity Audit</div>',
        unsafe_allow_html=True,
    )

    if not approved_reqs:
        render_empty_card(
            "This project has no approved requirements yet. Save approved requirements on the Requirements page first."
        )
        return

    mode = st.radio(
        "Source Code Input Mode",
        options=[
            "Select Sample Project (auth_app.py)",
            "Upload Python Files (.py)",
            "Upload Project ZIP (.zip)",
        ],
        horizontal=True,
        key="cp_input_mode",
    )

    ingested: tuple[str, dict[str, str]] | None = None
    try:
        ingested = _ingest_selected_source(mode)
    except CodeIngestionError as exc:
        st.error(str(exc))
        return

    if ingested is not None:
        label, files_dict = ingested
        st.caption(f"Ready to inspect `{label}` ({len(files_dict)} Python file(s)).")

    if st.button(
        "Run Code Parity Analysis",
        icon=":material/compare_arrows:",
        type="primary",
        key="cp_run_analysis_btn",
    ):
        if ingested is None:
            st.error("Select a sample project or upload valid Python source files first.")
            return

        uploaded_name, files_dict = ingested
        try:
            parsed_files: list[ParsedSourceFile] = analyze_project_sources(files_dict)
            approved_criteria = list_acceptance_criteria(
                project_id=selected_project.id,
                status="Approved",
                db_path=db_path,
            )
            with st.spinner("Running AST analysis and Gemini code parity mapping..."):
                response = parity_service.analyze_code_parity(
                    approved_requirements=approved_reqs,
                    approved_criteria=approved_criteria,
                    parsed_files=parsed_files,
                )

            req_lookup = {r.requirement_id.lower(): r for r in approved_reqs}
            ast_summary = build_ast_summary_payload(parsed_files)
            run_rec, _ = save_code_parity_run(
                project_id=selected_project.id,
                uploaded_project_name=uploaded_name,
                files_analyzed_count=len(parsed_files),
                ast_summary=ast_summary,
                mappings=response.mappings,
                requirements_by_id=req_lookup,
                db_path=db_path,
            )
            st.session_state["cp_latest_sources"] = {
                pf.file_path: pf.source_code for pf in parsed_files
            }
            st.session_state["cp_flash_message"] = (
                f"Code Parity run {run_rec.analysis_id} completed across "
                f"{len(parsed_files)} file(s) and {len(response.mappings)} requirement(s)."
            )
            st.rerun()
        except (
            CodeIngestionError,
            ASTAnalysisError,
            CodeParityValidationError,
            QualityValidationError,
            GeminiConfigError,
            GeminiRateLimitError,
            GeminiAPIError,
            GeminiResponseError,
            ValueError,
        ) as exc:
            st.error(str(exc))


def _render_parity_dashboard_section(
    selected_project: Project,
    db_path: Path,
) -> CodeParityRunRecord | None:
    runs = list_code_parity_runs(project_id=selected_project.id, db_path=db_path)
    if not runs:
        render_empty_card(
            "No Code Parity analysis recorded for this project yet. Select a source above and run analysis."
        )
        return None

    run_map = {r.analysis_id: r for r in runs}
    selected_analysis_id = st.selectbox(
        "Parity Analysis Run",
        options=list(run_map.keys()),
        format_func=lambda aid: (
            f"{aid} — {run_map[aid].uploaded_project_name} ({run_map[aid].analyzed_at})"
        ),
        key="cp_selected_run_id",
    )
    active_run = run_map[selected_analysis_id]

    all_results = list_code_parity_results(
        project_id=selected_project.id,
        analysis_id=active_run.analysis_id,
        db_path=db_path,
    )

    found_cnt = sum(1 for r in all_results if r.parity_status == "IMPLEMENTATION_EVIDENCE_FOUND")
    partial_cnt = sum(1 for r in all_results if r.parity_status == "PARTIAL_IMPLEMENTATION_EVIDENCE")
    missing_cnt = sum(1 for r in all_results if r.parity_status == "NO_IMPLEMENTATION_EVIDENCE_FOUND")
    review_cnt = sum(1 for r in all_results if r.parity_status == "REQUIRES_MANUAL_REVIEW")

    st.markdown(
        '<div class="sf-section-title">Parity Overview</div>',
        unsafe_allow_html=True,
    )

    render_metric_grid(
        [
            ("Uploaded Project", active_run.uploaded_project_name, active_run.analysis_id),
            ("Files Analyzed", str(active_run.files_analyzed_count), "Parsed via Python AST"),
            ("Requirements Mapped", str(len(all_results)), "Approved specifications"),
            ("Evidence Found", str(found_cnt), "IMPLEMENTATION_EVIDENCE_FOUND"),
        ]
    )
    render_metric_grid(
        [
            ("Partial Evidence", str(partial_cnt), "PARTIAL_IMPLEMENTATION_EVIDENCE"),
            ("Missing Evidence", str(missing_cnt), "NO_IMPLEMENTATION_EVIDENCE_FOUND"),
            ("Manual Review", str(review_cnt), "REQUIRES_MANUAL_REVIEW"),
            ("Analyzed At", active_run.analyzed_at, "Persisted in SQLite"),
        ]
    )

    try:
        ast_stats = json.loads(active_run.ast_summary_json)
    except json.JSONDecodeError:
        ast_stats = []

    if ast_stats:
        with st.expander("AST Structural Summary per File", expanded=False):
            st.dataframe(ast_stats, width="stretch", hide_index=True)

    status_filter = st.selectbox(
        "Filter by Parity Status",
        options=PARITY_STATUS_OPTIONS,
        key="cp_status_filter",
    )

    filtered: list[CodeParityRecord] = list_code_parity_results(
        project_id=selected_project.id,
        analysis_id=active_run.analysis_id,
        parity_status=status_filter,
        db_path=db_path,
    )

    st.markdown(
        '<div class="sf-section-title">Requirement-to-Code Mapping</div>',
        unsafe_allow_html=True,
    )

    if not filtered:
        st.info("No parity findings match the selected status filter.")
        return active_run

    table_rows = [
        {
            "Requirement ID": rec.requirement_id,
            "Criterion ID": rec.criterion_id,
            "Source File": rec.source_file,
            "Function / Class": rec.symbol_name,
            "Lines": rec.line_references,
            "Parity Status": rec.parity_status,
            "Confidence": rec.confidence,
        }
        for rec in filtered
    ]
    st.dataframe(table_rows, width="stretch", hide_index=True)

    latest_sources: dict[str, str] = st.session_state.get("cp_latest_sources", {})
    for rec in filtered:
        header = (
            f"{rec.requirement_id} | {rec.parity_status} [{rec.confidence}] "
            f"— {rec.source_file} ({rec.symbol_name})"
        )
        with st.expander(header, expanded=(rec.parity_status != "IMPLEMENTATION_EVIDENCE_FOUND")):
            st.markdown(
                f"**Requirement ID:** `{rec.requirement_id}` &nbsp;|&nbsp; "
                f"**Acceptance Criterion ID:** `{rec.criterion_id}` &nbsp;|&nbsp; "
                f"**File:** `{rec.source_file}` &nbsp;|&nbsp; "
                f"**Symbol:** `{rec.symbol_name}` &nbsp;|&nbsp; "
                f"**Lines:** `{rec.line_references}`"
            )
            if rec.requirement_description:
                st.markdown("**Requirement Description**")
                st.write(rec.requirement_description)
            st.markdown("**Implementation Evidence**")
            st.write(rec.evidence_description)
            st.markdown("**Explanation**")
            st.write(rec.explanation)

            if rec.source_file in latest_sources:
                with st.expander(f"Inspect Source: {rec.source_file}", expanded=False):
                    st.code(latest_sources[rec.source_file], language="python")

    return active_run


def _render_traceability_integration(selected_project: Project, db_path: Path) -> None:
    st.markdown(
        '<div class="sf-section-title">End-to-End Traceability &amp; Execution Separation</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="sf-notice">'
        "<strong>Verification Boundary:</strong> Static AST Code Parity and Playwright E2E "
        "Execution measure distinct dimensions. A passing browser test does not guarantee "
        "complete code parity, and static AST presence does not guarantee runtime correctness."
        "</div>",
        unsafe_allow_html=True,
    )

    reqs = list_approved_requirements(project_id=selected_project.id, db_path=db_path)
    crits = list_acceptance_criteria(project_id=selected_project.id, db_path=db_path)
    scns = list_gherkin_scenarios(project_id=selected_project.id, db_path=db_path)
    execs = list_test_execution_results(project_id=selected_project.id, db_path=db_path)
    parity = list_code_parity_results(project_id=selected_project.id, db_path=db_path)

    trace_rows = []
    for req in reqs:
        req_crits = [c for c in crits if c.requirement_id.lower() == req.requirement_id.lower()]
        req_scns = [s for s in scns if s.requirement_id.lower() == req.requirement_id.lower()]
        req_execs = [e for e in execs if e.requirement_id.lower() == req.requirement_id.lower()]
        req_parity = [p for p in parity if p.requirement_id.lower() == req.requirement_id.lower()]

        latest_exec = req_execs[0].execution_status if req_execs else "Not Executed"
        latest_parity = req_parity[0].parity_status if req_parity else "Not Analyzed"

        trace_rows.append(
            {
                "Requirement ID": req.requirement_id,
                "Criteria": len(req_crits),
                "Gherkin Scenarios": len(req_scns),
                "Latest Playwright Result": latest_exec,
                "Latest Code Parity Status": latest_parity,
            }
        )

    if trace_rows:
        st.dataframe(trace_rows, width="stretch", hide_index=True)
    else:
        st.caption("Approve requirements first to populate end-to-end traceability.")


def render_code_parity(
    db_path: Path = DEFAULT_DB_PATH,
    parity_service: CodeParityService | None = None,
) -> None:
    """Render the Step 6 Code Parity Engine page."""
    render_page_header(
        "Code Parity",
        "Inspect Python source code via AST and map implementation evidence to approved requirements",
    )

    flash = st.session_state.pop("cp_flash_message", None)
    if flash:
        st.success(flash)

    active_service = (
        parity_service
        or st.session_state.get("code_parity_service")
        or CodeParityService(config=get_effective_model_config(db_path))
    )
    render_ai_status_banner(
        is_configured=active_service.is_configured(),
        model_name=active_service.config.model_name,
        configured_text="Code Parity Engine is ready. Uploaded code is parsed statically with Python AST and never executed.",
        missing_text="run semantic code parity mapping. Saved parity analyses remain visible below.",
    )

    projects = list_projects(limit=100, db_path=db_path)
    if not projects:
        st.warning("Create a project on the Dashboard before running Code Parity analysis.")
        return

    selected_project = select_workspace_project(projects, widget_key="cp_target_project_id")
    selected_project_id = selected_project.id
    approved_reqs = list_approved_requirements(project_id=selected_project_id, db_path=db_path)

    _render_input_section(
        selected_project=selected_project,
        approved_reqs=approved_reqs,
        parity_service=active_service,
        db_path=db_path,
    )
    _render_parity_dashboard_section(selected_project=selected_project, db_path=db_path)
    _render_traceability_integration(selected_project=selected_project, db_path=db_path)
