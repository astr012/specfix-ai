"""Reporting aggregation, traceability matrix builder, filtering, and CSV export."""

import csv
import io
from pathlib import Path

from src.config import DEFAULT_DB_PATH
from src.database.repository import (
    list_acceptance_criteria,
    list_ambiguity_issues,
    list_code_parity_results,
    list_code_parity_runs,
    list_gherkin_scenarios,
    list_playwright_tests,
    list_projects,
    list_requirements,
    list_test_execution_results,
)
from src.models.schemas import (
    CodeParityRecord,
    ProjectReportSummary,
    RequirementTraceabilityRow,
)


def build_project_report(
    project_id: int,
    db_path: Path = DEFAULT_DB_PATH,
) -> tuple[ProjectReportSummary, list[RequirementTraceabilityRow]]:
    """Compute truthful project metrics and unified traceability rows from SQLite."""
    projects = list_projects(limit=200, db_path=db_path)
    project = next((p for p in projects if p.id == project_id), None)
    if project is None:
        raise ValueError(f"Project with id={project_id} does not exist.")

    reqs = list_requirements(project_id=project_id, limit=500, db_path=db_path)
    criteria = list_acceptance_criteria(project_id=project_id, limit=500, db_path=db_path)
    ambiguities = list_ambiguity_issues(project_id=project_id, limit=500, db_path=db_path)
    scenarios = list_gherkin_scenarios(project_id=project_id, limit=500, db_path=db_path)
    pw_tests = list_playwright_tests(project_id=project_id, limit=500, db_path=db_path)
    executions = list_test_execution_results(project_id=project_id, limit=500, db_path=db_path)
    parity_runs = list_code_parity_runs(project_id=project_id, limit=1, db_path=db_path)

    latest_parity_by_req: dict[str, CodeParityRecord] = {}
    has_parity_run = bool(parity_runs)
    if has_parity_run:
        parity_rows = list_code_parity_results(
            project_id=project_id,
            analysis_id=parity_runs[0].analysis_id,
            limit=500,
            db_path=db_path,
        )
        for p_row in parity_rows:
            latest_parity_by_req[p_row.requirement_id.lower()] = p_row

    rows: list[RequirementTraceabilityRow] = []
    reqs_with_criteria = 0
    fully_traced_reqs = 0
    incomplete_count = 0

    parity_found = 0
    parity_partial = 0
    parity_missing = 0
    parity_review = 0
    parity_not_analyzed = 0

    for req in reqs:
        key = req.requirement_id.lower()
        req_crits = [c for c in criteria if c.requirement_id.lower() == key]
        req_open_ambs = [a for a in ambiguities if a.requirement_id.lower() == key and a.status != "Resolved"]
        req_scns = [s for s in scenarios if s.requirement_id.lower() == key]
        req_pw = [t for t in pw_tests if t.requirement_id.lower() == key]
        req_execs = [e for e in executions if e.requirement_id.lower() == key]

        clar_crits = sum(1 for c in req_crits if c.status == "Requires Clarification")
        rej_crits = sum(1 for c in req_crits if c.status == "Rejected")

        if req_crits:
            reqs_with_criteria += 1

        passed_runs = sum(1 for e in req_execs if e.execution_status == "Passed")
        failed_runs = len(req_execs) - passed_runs
        latest_exec = req_execs[0].execution_status if req_execs else "Not Executed"

        parity_rec = latest_parity_by_req.get(key)
        if parity_rec is not None:
            p_status = parity_rec.parity_status
            p_file = parity_rec.source_file
            p_symbol = parity_rec.symbol_name
            p_lines = parity_rec.line_references
            p_conf = parity_rec.confidence
            p_evid = parity_rec.evidence_description
            p_expl = parity_rec.explanation

            if p_status == "IMPLEMENTATION_EVIDENCE_FOUND":
                parity_found += 1
            elif p_status == "PARTIAL_IMPLEMENTATION_EVIDENCE":
                parity_partial += 1
            elif p_status == "NO_IMPLEMENTATION_EVIDENCE_FOUND":
                parity_missing += 1
            elif p_status == "REQUIRES_MANUAL_REVIEW":
                parity_review += 1
        else:
            p_status = "Not Analyzed"
            p_file = "None"
            p_symbol = "None"
            p_lines = "N/A"
            p_conf = "N/A"
            p_evid = ""
            p_expl = ""
            parity_not_analyzed += 1

        gaps: list[str] = []
        if req.analysis_status != "Approved":
            gaps.append("Requirement Not Approved")
        if req_open_ambs:
            gaps.append(f"Unresolved Ambiguity ({len(req_open_ambs)})")
        if clar_crits:
            gaps.append(f"Criteria Clarification Needed ({clar_crits})")
        if not req_crits:
            gaps.append("Missing Acceptance Criteria")
        if not req_scns:
            gaps.append("Missing Gherkin Scenarios")
        if not req_pw:
            gaps.append("Missing Playwright Tests")
        if not req_execs:
            gaps.append("Not Executed in Browser")
        elif latest_exec != "Passed":
            gaps.append(f"Latest Execution {latest_exec}")

        if req_crits and req_scns and req_pw:
            fully_traced_reqs += 1

        completeness = "Complete" if not gaps else "Incomplete / Untested"
        if gaps:
            incomplete_count += 1

        rows.append(
            RequirementTraceabilityRow(
                requirement_id=req.requirement_id,
                title=req.title,
                requirement_category=req.requirement_category,
                analysis_status=req.analysis_status,
                requirement_description=req.requirement_description,
                criteria_count=len(req_crits),
                approved_criteria_count=sum(1 for c in req_crits if c.status == "Approved"),
                clarification_criteria_count=clar_crits,
                rejected_criteria_count=rej_crits,
                open_ambiguity_count=len(req_open_ambs),
                gherkin_count=len(req_scns),
                approved_gherkin_count=sum(1 for s in req_scns if s.status == "Approved"),
                playwright_count=len(req_pw),
                approved_playwright_count=sum(1 for t in req_pw if t.status == "Approved"),
                passed_runs=passed_runs,
                failed_runs=failed_runs,
                latest_execution_status=latest_exec,
                parity_status=p_status,
                parity_source_file=p_file,
                parity_symbol=p_symbol,
                parity_line_references=p_lines,
                parity_confidence=p_conf,
                parity_evidence=p_evid,
                parity_explanation=p_expl,
                completeness_status=completeness,
                gap_reasons="; ".join(gaps) if gaps else "None",
            )
        )

    total_reqs = len(reqs)
    coverage_pct = (
        round((fully_traced_reqs / total_reqs) * 100.0, 1)
        if total_reqs > 0
        else None
    )

    passed_exec_total = sum(1 for e in executions if e.execution_status == "Passed")
    failed_exec_total = len(executions) - passed_exec_total

    summary = ProjectReportSummary(
        project_id=project.id,
        project_name=project.name,
        total_requirements=total_reqs,
        approved_requirements=sum(1 for r in reqs if r.analysis_status == "Approved"),
        requirements_with_criteria=reqs_with_criteria,
        total_acceptance_criteria=len(criteria),
        draft_acceptance_criteria=sum(1 for c in criteria if c.status == "Draft"),
        approved_acceptance_criteria=sum(1 for c in criteria if c.status == "Approved"),
        rejected_acceptance_criteria=sum(1 for c in criteria if c.status == "Rejected"),
        clarification_acceptance_criteria=sum(
            1 for c in criteria if c.status == "Requires Clarification"
        ),
        unresolved_ambiguity_count=sum(1 for a in ambiguities if a.status != "Resolved"),
        total_gherkin_scenarios=len(scenarios),
        total_playwright_tests=len(pw_tests),
        executed_runs_total=len(executions),
        passed_executions=passed_exec_total,
        failed_executions=failed_exec_total,
        parity_evidence_found=parity_found,
        parity_partial_evidence=parity_partial,
        parity_missing_evidence=parity_missing,
        parity_manual_review=parity_review,
        parity_not_analyzed=parity_not_analyzed,
        incomplete_or_untested_count=incomplete_count,
        traceability_coverage_pct=coverage_pct,
        has_parity_run=has_parity_run,
    )
    return summary, rows


def filter_traceability_rows(
    rows: list[RequirementTraceabilityRow],
    requirement_filter: str = "All",
    status_filter: str = "All",
) -> list[RequirementTraceabilityRow]:
    """Filter traceability rows by requirement ID/title and combined status."""
    filtered = rows
    if requirement_filter and requirement_filter != "All":
        filtered = [r for r in filtered if r.requirement_id == requirement_filter]

    if status_filter == "Complete":
        filtered = [r for r in filtered if r.completeness_status == "Complete"]
    elif status_filter == "Incomplete / Untested":
        filtered = [r for r in filtered if r.completeness_status == "Incomplete / Untested"]
    elif status_filter == "Passed Execution":
        filtered = [r for r in filtered if r.latest_execution_status == "Passed"]
    elif status_filter == "Failed Execution":
        filtered = [
            r
            for r in filtered
            if r.latest_execution_status in ("Failed", "Error", "Timeout")
        ]
    elif status_filter == "Not Executed":
        filtered = [r for r in filtered if r.latest_execution_status == "Not Executed"]
    elif status_filter in (
        "IMPLEMENTATION_EVIDENCE_FOUND",
        "PARTIAL_IMPLEMENTATION_EVIDENCE",
        "NO_IMPLEMENTATION_EVIDENCE_FOUND",
        "REQUIRES_MANUAL_REVIEW",
        "Not Analyzed",
    ):
        filtered = [r for r in filtered if r.parity_status == status_filter]

    return filtered


def build_traceability_csv(
    summary: ProjectReportSummary,
    rows: list[RequirementTraceabilityRow],
) -> str:
    """Serialize requirement traceability report rows into RFC-4180 CSV text."""
    output = io.StringIO()
    fieldnames = [
        "Project",
        "Requirement ID",
        "Title",
        "Category",
        "Analysis Status",
        "Acceptance Criteria",
        "Approved Criteria",
        "Gherkin Scenarios",
        "Approved Gherkin",
        "Playwright Tests",
        "Approved Playwright",
        "Passed Executions",
        "Failed Executions",
        "Latest Execution Status",
        "Code Parity Status",
        "Source File",
        "Symbol",
        "Line References",
        "Confidence",
        "Completeness",
        "Gaps",
    ]
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                "Project": summary.project_name,
                "Requirement ID": row.requirement_id,
                "Title": row.title,
                "Category": row.requirement_category,
                "Analysis Status": row.analysis_status,
                "Acceptance Criteria": row.criteria_count,
                "Approved Criteria": row.approved_criteria_count,
                "Gherkin Scenarios": row.gherkin_count,
                "Approved Gherkin": row.approved_gherkin_count,
                "Playwright Tests": row.playwright_count,
                "Approved Playwright": row.approved_playwright_count,
                "Passed Executions": row.passed_runs,
                "Failed Executions": row.failed_runs,
                "Latest Execution Status": row.latest_execution_status,
                "Code Parity Status": row.parity_status,
                "Source File": row.parity_source_file,
                "Symbol": row.parity_symbol,
                "Line References": row.parity_line_references,
                "Confidence": row.parity_confidence,
                "Completeness": row.completeness_status,
                "Gaps": row.gap_reasons,
            }
        )
    return output.getvalue()
