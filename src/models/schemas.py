"""Pydantic v2 schemas for projects, activity logs, and dashboard metrics."""

from typing import ClassVar, Literal
from pydantic import BaseModel, Field, field_validator, model_validator


ProjectStatus = Literal["Draft", "Active", "Completed", "Archived"]
AnalysisStatus = Literal["Pending", "Reviewed", "Approved"]
AmbiguitySeverity = Literal["High", "Medium", "Low"]
AmbiguityIssueStatus = Literal["Open", "Reviewed", "Resolved", "Superseded"]
CriterionPriority = Literal["High", "Medium", "Low"]
# T1: expanded from 5 to 9 categories
CriterionType = Literal[
    "Positive",
    "Negative",
    "Boundary",
    "Validation",
    "Error Handling",
    "Security",
    "Session",
    "Performance",
    "Regression",
]
ApprovalStatus = Literal["Draft", "Approved", "Rejected", "Requires Clarification"]
GherkinScenarioType = Literal["Scenario", "Scenario Outline"]
# T1: expanded from 3 to 9 categories
GherkinTestCategory = Literal[
    "Positive",
    "Negative",
    "Edge Case",
    "Security",
    "Session",
    "Performance",
    "Regression",
    "Boundary",
    "Validation",
]
TestExecutionStatus = Literal["Passed", "Failed", "Error", "Timeout", "Skipped"]
ParityStatus = Literal[
    "IMPLEMENTATION_EVIDENCE_FOUND",
    "PARTIAL_IMPLEMENTATION_EVIDENCE",
    "NO_IMPLEMENTATION_EVIDENCE_FOUND",
    "REQUIRES_MANUAL_REVIEW",
]
ConfidenceLevel = Literal["High", "Medium", "Low"]
# T1: user review status for ambiguity findings
UserReviewStatus = Literal[
    "Pending",
    "Accepted",
    "Rejected",
    "Requires Clarification",
    "Edited",
]


class RequirementIntelligenceItem(BaseModel):
    """A single structured intelligence item extracted from a requirement, with its source evidence."""

    value: str = Field(..., min_length=1, max_length=500)
    source_evidence: str = Field(default="", max_length=1000)

    @field_validator("value", "source_evidence")
    @classmethod
    def strip_text(cls, v: str) -> str:
        return v.strip()


class ProjectCreate(BaseModel):
    """Input payload validated when creating a new project."""

    name: str = Field(..., min_length=2, max_length=100)
    description: str = Field(default="", max_length=500)
    repository_url: str = Field(default="", max_length=300)
    spec_source: str = Field(default="Product Spec Document", max_length=120)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Project name must be at least 2 characters.")
        return cleaned

    @field_validator("description", "repository_url", "spec_source")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()


class Project(BaseModel):
    """Persisted project record retrieved from SQLite."""

    id: int
    project_uuid: str
    name: str
    description: str
    repository_url: str
    spec_source: str
    status: str
    requirements_count: int = 0
    acceptance_criteria_count: int = 0
    draft_criteria_count: int = 0
    approved_criteria_count: int = 0
    rejected_criteria_count: int = 0
    clarification_criteria_count: int = 0
    test_cases_count: int = 0
    tests_passed: int = 0
    tests_total: int = 0
    is_sample: bool = False
    archived: bool = False
    created_at: str


class AuditEventRecord(BaseModel):
    """Immutable audit log entry capturing status, override, and edit decisions."""

    id: int
    project_id: int
    entity_type: str
    entity_id: str
    action: str
    previous_status: str = ""
    new_status: str = ""
    reason: str = ""
    details: str = ""
    created_at: str


class ActivityLog(BaseModel):
    """Audit event displayed in the Dashboard Recent Activity feed."""

    id: int
    project_id: int | None = None
    project_name: str
    action: str
    details: str
    is_sample: bool = False
    created_at: str


class DashboardMetrics(BaseModel):
    """Aggregated workspace metrics derived from SQLite state."""

    total_projects: int
    requirements_analyzed: int
    generated_test_cases: int
    tests_passed: int
    tests_total: int
    total_criteria: int = 0
    draft_criteria: int = 0
    approved_criteria: int = 0
    rejected_criteria: int = 0
    clarification_criteria: int = 0

    @property
    def execution_status_label(self) -> str:
        if self.tests_total == 0:
            return "No Runs Yet"
        pass_rate = round((self.tests_passed / self.tests_total) * 100)
        return f"{self.tests_passed}/{self.tests_total} Passed ({pass_rate}%)"



class AnalyzedRequirement(BaseModel):
    """Structured requirement extracted by the Gemini Requirement Analyzer."""

    requirement_id: str = Field(..., min_length=1, max_length=60)
    title: str = Field(..., min_length=2, max_length=200)
    description: str = Field(..., min_length=5, max_length=3000)
    category: str = Field(default="Functional", max_length=80)
    user_story: str = Field(default="", max_length=1500)
    functional_requirements: list[str] = Field(default_factory=list)
    non_functional_requirements: list[str] = Field(default_factory=list)
    acceptance_conditions: list[str] = Field(default_factory=list)
    business_rules: list[str] = Field(default_factory=list)
    edge_cases: list[str] = Field(default_factory=list)
    # T1: structured intelligence fields — populated by T2 Gemini extraction
    keywords: list[RequirementIntelligenceItem] = Field(default_factory=list)
    actors: list[RequirementIntelligenceItem] = Field(default_factory=list)
    entities: list[RequirementIntelligenceItem] = Field(default_factory=list)
    actions: list[RequirementIntelligenceItem] = Field(default_factory=list)
    conditions: list[RequirementIntelligenceItem] = Field(default_factory=list)
    constraints: list[RequirementIntelligenceItem] = Field(default_factory=list)
    outcomes: list[RequirementIntelligenceItem] = Field(default_factory=list)
    dependencies: list[RequirementIntelligenceItem] = Field(default_factory=list)
    missing_information: list[RequirementIntelligenceItem] = Field(default_factory=list)
    contradictions: list[RequirementIntelligenceItem] = Field(default_factory=list)

    @field_validator("requirement_id", "title", "description", "category", "user_story")
    @classmethod
    def clean_scalar_text(cls, value: str) -> str:
        return value.strip()

    @field_validator(
        "functional_requirements",
        "non_functional_requirements",
        "acceptance_conditions",
        "business_rules",
        "edge_cases",
    )
    @classmethod
    def clean_list_items(cls, values: list[str]) -> list[str]:
        return [item.strip() for item in values if item and item.strip()]


class RequirementAnalysisResponse(BaseModel):
    """Top-level Pydantic contract expected from Gemini JSON output."""

    summary: str = Field(default="", max_length=2000)
    requirements: list[AnalyzedRequirement] = Field(..., min_length=1)

    @field_validator("summary")
    @classmethod
    def clean_summary(cls, value: str) -> str:
        return value.strip()


class RequirementSubmission(BaseModel):
    """Validated user submission combining pasted specs, user stories, and uploads."""

    project_id: int = Field(..., gt=0)
    requirements_text: str = Field(default="", max_length=40000)
    user_stories_text: str = Field(default="", max_length=20000)
    uploaded_text: str = Field(default="", max_length=40000)
    source_filename: str = Field(default="", max_length=255)

    @field_validator(
        "requirements_text",
        "user_stories_text",
        "uploaded_text",
        "source_filename",
    )
    @classmethod
    def strip_inputs(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def validate_non_empty_content(self) -> "RequirementSubmission":
        raw_total = (
            len(self.requirements_text)
            + len(self.user_stories_text)
            + len(self.uploaded_text)
        )
        if raw_total < 15:
            raise ValueError(
                "Provide at least 15 characters of requirements, user stories, or uploaded document text."
            )
        return self

    def build_combined_text(self) -> str:
        """Assemble non-empty input sections into a structured specification prompt."""
        sections: list[str] = []
        if self.requirements_text:
            sections.append(f"## Product Requirements\n{self.requirements_text}")
        if self.user_stories_text:
            sections.append(f"## User Stories\n{self.user_stories_text}")
        if self.uploaded_text:
            label = self.source_filename or "Uploaded Document"
            sections.append(f"## Document Content ({label})\n{self.uploaded_text}")
        return "\n\n".join(sections).strip()


class SavedRequirementCreate(BaseModel):
    """Validated record persisted to the SQLite requirements table."""

    project_id: int = Field(..., gt=0)
    requirement_id: str = Field(..., min_length=1, max_length=60)
    title: str = Field(..., min_length=2, max_length=200)
    requirement_description: str = Field(..., min_length=5, max_length=3000)
    requirement_category: str = Field(default="Functional", max_length=80)
    user_story: str = Field(default="", max_length=1500)
    functional_requirements: list[str] = Field(default_factory=list)
    non_functional_requirements: list[str] = Field(default_factory=list)
    acceptance_conditions: list[str] = Field(default_factory=list)
    business_rules: list[str] = Field(default_factory=list)
    edge_cases: list[str] = Field(default_factory=list)
    analysis_status: AnalysisStatus = Field(default="Approved")
    # T1: immutable original text + intelligence fields
    original_text: str = Field(default="", max_length=40000)
    keywords: list[RequirementIntelligenceItem] = Field(default_factory=list)
    actors: list[RequirementIntelligenceItem] = Field(default_factory=list)
    entities: list[RequirementIntelligenceItem] = Field(default_factory=list)
    actions: list[RequirementIntelligenceItem] = Field(default_factory=list)
    conditions: list[RequirementIntelligenceItem] = Field(default_factory=list)
    constraints: list[RequirementIntelligenceItem] = Field(default_factory=list)
    outcomes: list[RequirementIntelligenceItem] = Field(default_factory=list)
    dependencies: list[RequirementIntelligenceItem] = Field(default_factory=list)
    missing_information: list[RequirementIntelligenceItem] = Field(default_factory=list)
    contradictions: list[RequirementIntelligenceItem] = Field(default_factory=list)

    @field_validator("requirement_id", "title", "requirement_description", "requirement_category", "user_story")
    @classmethod
    def clean_fields(cls, value: str) -> str:
        cleaned = value.strip()
        return cleaned


class SavedRequirement(BaseModel):
    """Requirement record retrieved from SQLite."""

    id: int
    project_id: int
    project_name: str = ""
    requirement_id: str
    title: str
    requirement_description: str
    requirement_category: str
    user_story: str = ""
    functional_requirements: list[str] = Field(default_factory=list)
    non_functional_requirements: list[str] = Field(default_factory=list)
    acceptance_conditions: list[str] = Field(default_factory=list)
    business_rules: list[str] = Field(default_factory=list)
    edge_cases: list[str] = Field(default_factory=list)
    analysis_status: str
    created_at: str
    # T1: immutable original text + intelligence fields (default-safe for legacy rows)
    original_text: str = ""
    keywords: list[RequirementIntelligenceItem] = Field(default_factory=list)
    actors: list[RequirementIntelligenceItem] = Field(default_factory=list)
    entities: list[RequirementIntelligenceItem] = Field(default_factory=list)
    actions: list[RequirementIntelligenceItem] = Field(default_factory=list)
    conditions: list[RequirementIntelligenceItem] = Field(default_factory=list)
    constraints: list[RequirementIntelligenceItem] = Field(default_factory=list)
    outcomes: list[RequirementIntelligenceItem] = Field(default_factory=list)
    dependencies: list[RequirementIntelligenceItem] = Field(default_factory=list)
    missing_information: list[RequirementIntelligenceItem] = Field(default_factory=list)
    contradictions: list[RequirementIntelligenceItem] = Field(default_factory=list)



class DetectedAmbiguityIssue(BaseModel):
    """Single ambiguity finding produced by Gemini and validated by Pydantic."""

    issue_id: str = Field(..., min_length=1, max_length=60)
    requirement_id: str = Field(..., min_length=1, max_length=60)
    original_requirement: str = Field(..., min_length=3, max_length=3000)
    issue_category: str = Field(..., min_length=2, max_length=100)
    severity: AmbiguitySeverity
    explanation: str = Field(..., min_length=5, max_length=2500)
    why_clarification_needed: str = Field(..., min_length=5, max_length=2000)
    suggested_clarification_question: str = Field(..., min_length=5, max_length=1500)
    improved_requirement_example: str = Field(..., min_length=5, max_length=3000)
    # T1: explainability fields — populated by T3 Gemini extraction
    source_evidence: str = Field(default="", max_length=2000)
    confidence_estimate: Literal["High", "Medium", "Low"] = Field(default="Medium")
    # T3: explainable findings fields
    potential_impact: str = Field(default="", max_length=2000)
    recommended_action: str = Field(default="", max_length=2000)

    @field_validator("severity", mode="before")
    @classmethod
    def normalize_severity(cls, value: str) -> str:
        if isinstance(value, str):
            normalized = value.strip().capitalize()
            if normalized in ("High", "Medium", "Low"):
                return normalized
        return value

    @field_validator("confidence_estimate", mode="before")
    @classmethod
    def normalize_confidence_estimate(cls, value: str) -> str:
        if isinstance(value, str):
            norm = value.strip().capitalize()
            if norm in ("High", "Medium", "Low"):
                return norm
        return value

    @field_validator(
        "issue_id",
        "requirement_id",
        "original_requirement",
        "issue_category",
        "explanation",
        "why_clarification_needed",
        "suggested_clarification_question",
        "improved_requirement_example",
        "source_evidence",
        "potential_impact",
        "recommended_action",
    )
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        return value.strip()


class AmbiguityAnalysisResponse(BaseModel):
    """Top-level Gemini ambiguity analysis output with deduplication."""

    summary: str = Field(default="", max_length=2000)
    issues: list[DetectedAmbiguityIssue] = Field(default_factory=list)

    @field_validator("summary")
    @classmethod
    def strip_summary(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def deduplicate_issues(self) -> "AmbiguityAnalysisResponse":
        seen: set[tuple[str, str, str]] = set()
        unique_issues: list[DetectedAmbiguityIssue] = []
        for issue in self.issues:
            fingerprint = (
                " ".join(issue.requirement_id.lower().split()),
                " ".join(issue.issue_category.lower().split()),
                " ".join(issue.explanation.lower().split()),
            )
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            unique_issues.append(issue)
        self.issues = unique_issues
        return self


class AmbiguityIssueCreate(BaseModel):
    """Validated ambiguity issue payload ready for SQLite persistence."""

    project_id: int = Field(..., gt=0)
    requirement_db_id: int | None = Field(default=None, gt=0)
    issue_id: str = Field(..., min_length=1, max_length=60)
    requirement_id: str = Field(..., min_length=1, max_length=60)
    original_requirement: str = Field(..., min_length=3, max_length=3000)
    issue_category: str = Field(..., min_length=2, max_length=100)
    severity: AmbiguitySeverity
    explanation: str = Field(..., min_length=5, max_length=2500)
    why_clarification_needed: str = Field(..., min_length=5, max_length=2000)
    suggested_clarification_question: str = Field(..., min_length=5, max_length=1500)
    improved_requirement_example: str = Field(..., min_length=5, max_length=3000)
    status: AmbiguityIssueStatus = Field(default="Open")
    # T1: explainability fields
    source_evidence: str = Field(default="", max_length=2000)
    confidence_estimate: Literal["High", "Medium", "Low"] = Field(default="Medium")
    user_review_status: UserReviewStatus = Field(default="Pending")
    user_review_notes: str = Field(default="", max_length=2000)
    # T3: explainable findings fields
    potential_impact: str = Field(default="", max_length=2000)
    recommended_action: str = Field(default="", max_length=2000)


class AmbiguityIssueRecord(BaseModel):
    """Persisted ambiguity issue record retrieved from SQLite."""

    id: int
    project_id: int
    project_name: str = ""
    requirement_db_id: int | None = None
    issue_id: str
    requirement_id: str
    original_requirement: str
    issue_category: str
    severity: AmbiguitySeverity
    explanation: str
    why_clarification_needed: str
    suggested_clarification_question: str
    improved_requirement_example: str
    status: AmbiguityIssueStatus
    improvement_approved: bool = False
    created_at: str
    updated_at: str
    # T1: explainability fields (default-safe for legacy rows)
    source_evidence: str = ""
    confidence_estimate: str = "Medium"
    user_review_status: str = "Pending"
    user_review_notes: str = ""
    # T3: explainable findings fields (default-safe for legacy rows)
    potential_impact: str = ""
    recommended_action: str = ""
    # T7: reviewer content edits keyed by field name (default-safe for legacy rows)
    edited_finding: dict[str, str] = Field(default_factory=dict)



_CRITERION_TYPE_ALIASES: dict[str, str] = {
    "positive": "Positive",
    "negative": "Negative",
    "boundary": "Boundary",
    "boundary condition": "Boundary",
    "boundary conditions": "Boundary",
    "validation": "Validation",
    "error handling": "Error Handling",
    "error-handling": "Error Handling",
    "error": "Error Handling",
    # T1: new category aliases
    "security": "Security",
    "auth": "Security",
    "authentication": "Security",
    "authorization": "Security",
    "session": "Session",
    "session management": "Session",
    "session lifecycle": "Session",
    "performance": "Performance",
    "load": "Performance",
    "throughput": "Performance",
    "latency": "Performance",
    "regression": "Regression",
    "regression test": "Regression",
}


class GeneratedAcceptanceCriterion(BaseModel):
    """Structured acceptance criterion extracted from an approved requirement."""

    criterion_id: str = Field(..., min_length=1, max_length=60)
    requirement_id: str = Field(..., min_length=1, max_length=60)
    title: str = Field(..., min_length=2, max_length=200)
    description: str = Field(..., min_length=5, max_length=3000)
    preconditions: list[str] = Field(default_factory=list)
    expected_behavior: str = Field(..., min_length=5, max_length=2000)
    expected_outcome: str = Field(..., min_length=5, max_length=2000)
    priority: CriterionPriority
    scenario_type: CriterionType = Field(default="Positive")
    # T1: traceable criterion fields
    test_objective: str = Field(default="", max_length=500)
    source_requirement_ref: str = Field(default="", max_length=60)

    @field_validator("priority", mode="before")
    @classmethod
    def normalize_priority(cls, value: str) -> str:
        if isinstance(value, str):
            norm = value.strip().capitalize()
            if norm in ("High", "Medium", "Low"):
                return norm
        return value

    @field_validator("scenario_type", mode="before")
    @classmethod
    def normalize_scenario_type(cls, value: str) -> str:
        if isinstance(value, str):
            mapped = _CRITERION_TYPE_ALIASES.get(value.strip().lower())
            if mapped:
                return mapped
        return value

    @field_validator(
        "criterion_id",
        "requirement_id",
        "title",
        "description",
        "expected_behavior",
        "expected_outcome",
    )
    @classmethod
    def strip_required(cls, value: str) -> str:
        return value.strip()

    @field_validator("preconditions")
    @classmethod
    def clean_preconditions(cls, values: list[str]) -> list[str]:
        return [item.strip() for item in values if item and item.strip()]

    @field_validator("test_objective", "source_requirement_ref")
    @classmethod
    def strip_optional_text(cls, value: str) -> str:
        return value.strip()


class AcceptanceCriteriaGenerationResponse(BaseModel):
    """Top-level Gemini acceptance criteria generation payload with deduplication."""

    summary: str = Field(default="", max_length=2000)
    criteria: list[GeneratedAcceptanceCriterion] = Field(..., min_length=1)

    @field_validator("summary")
    @classmethod
    def strip_summary(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def deduplicate_criteria(self) -> "AcceptanceCriteriaGenerationResponse":
        seen_ids: set[str] = set()
        seen_signatures: set[tuple[str, str]] = set()
        unique: list[GeneratedAcceptanceCriterion] = []
        for item in self.criteria:
            cid_key = item.criterion_id.lower()
            sig = (
                " ".join(item.requirement_id.lower().split()),
                " ".join(item.title.lower().split()),
            )
            if cid_key in seen_ids or sig in seen_signatures:
                continue
            seen_ids.add(cid_key)
            seen_signatures.add(sig)
            unique.append(item)
        self.criteria = unique
        return self


class AcceptanceCriterionRecord(BaseModel):
    """Persisted acceptance criterion stored in SQLite."""

    id: int
    project_id: int
    project_name: str = ""
    requirement_db_id: int | None = None
    criterion_id: str
    requirement_id: str
    title: str
    description: str
    preconditions: list[str] = Field(default_factory=list)
    expected_behavior: str
    expected_outcome: str
    priority: CriterionPriority
    scenario_type: str
    status: ApprovalStatus
    clarification_reason: str = ""
    manual_override_reason: str = ""
    quality_flags: list[str] = Field(default_factory=list)
    overlap_with: str = ""
    created_at: str
    updated_at: str
    # T1: traceable criterion fields (default-safe for legacy rows)
    test_objective: str = ""
    source_requirement_ref: str = ""


class GeneratedGherkinScenario(BaseModel):
    """Structured Gherkin BDD scenario linked to requirement and criterion IDs."""

    scenario_id: str = Field(..., min_length=1, max_length=60)
    requirement_id: str = Field(..., min_length=1, max_length=60)
    criterion_id: str = Field(..., min_length=1, max_length=60)
    feature_title: str = Field(..., min_length=2, max_length=200)
    scenario_title: str = Field(..., min_length=2, max_length=250)
    scenario_type: GherkinScenarioType = Field(default="Scenario")
    test_category: GherkinTestCategory = Field(default="Positive")
    gherkin_text: str = Field(..., min_length=15, max_length=8000)

    @field_validator("scenario_type", mode="before")
    @classmethod
    def normalize_gherkin_type(cls, value: str) -> str:
        if isinstance(value, str):
            cleaned = " ".join(value.strip().lower().split())
            if cleaned == "scenario outline":
                return "Scenario Outline"
            if cleaned == "scenario":
                return "Scenario"
        return value

    @field_validator("test_category", mode="before")
    @classmethod
    def normalize_test_category(cls, value: str) -> str:
        if isinstance(value, str):
            cleaned = " ".join(value.strip().lower().split())
            mapping = {
                "positive": "Positive",
                "negative": "Negative",
                "edge case": "Edge Case",
                "edge-case": "Edge Case",
                "boundary": "Edge Case",
            }
            if cleaned in mapping:
                return mapping[cleaned]
        return value

    @field_validator(
        "scenario_id",
        "requirement_id",
        "criterion_id",
        "feature_title",
        "scenario_title",
        "gherkin_text",
    )
    @classmethod
    def strip_fields(cls, value: str) -> str:
        return value.strip()


class GherkinGenerationResponse(BaseModel):
    """Top-level Gemini Gherkin BDD generation payload with deduplication."""

    feature_name: str = Field(..., min_length=2, max_length=200)
    scenarios: list[GeneratedGherkinScenario] = Field(..., min_length=1)

    @field_validator("feature_name")
    @classmethod
    def strip_feature_name(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def deduplicate_scenarios(self) -> "GherkinGenerationResponse":
        seen_ids: set[str] = set()
        seen_sigs: set[tuple[str, str, str]] = set()
        unique: list[GeneratedGherkinScenario] = []
        for scn in self.scenarios:
            sid_key = scn.scenario_id.lower()
            sig = (
                " ".join(scn.requirement_id.lower().split()),
                " ".join(scn.criterion_id.lower().split()),
                " ".join(scn.scenario_title.lower().split()),
            )
            if sid_key in seen_ids or sig in seen_sigs:
                continue
            seen_ids.add(sid_key)
            seen_sigs.add(sig)
            unique.append(scn)
        self.scenarios = unique
        return self


class GherkinScenarioRecord(BaseModel):
    """Persisted Gherkin BDD scenario stored in SQLite."""

    id: int
    project_id: int
    project_name: str = ""
    requirement_db_id: int | None = None
    criterion_db_id: int | None = None
    scenario_id: str
    requirement_id: str
    criterion_id: str
    feature_title: str
    scenario_title: str
    scenario_type: str
    test_category: str
    gherkin_text: str
    status: ApprovalStatus
    created_at: str
    updated_at: str
    # T10: re-analysis annotation (default-safe for legacy rows)
    reanalysis_note: str = ""



class GeneratedPlaywrightTest(BaseModel):
    """Single executable Playwright Pytest script linked to requirement/criterion/scenario."""

    test_id: str = Field(..., min_length=1, max_length=60)
    requirement_id: str = Field(..., min_length=1, max_length=60)
    criterion_id: str = Field(..., min_length=1, max_length=60)
    scenario_id: str = Field(..., min_length=1, max_length=60)
    test_description: str = Field(..., min_length=5, max_length=1000)
    assertions: list[str] = Field(..., min_length=1)
    script_code: str = Field(..., min_length=20, max_length=15000)

    @field_validator(
        "test_id",
        "requirement_id",
        "criterion_id",
        "scenario_id",
        "test_description",
        "script_code",
    )
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("assertions")
    @classmethod
    def clean_assertions(cls, values: list[str]) -> list[str]:
        cleaned = [item.strip() for item in values if item and item.strip()]
        if not cleaned:
            raise ValueError("At least one assertion description is required.")
        return cleaned


class PlaywrightGenerationResponse(BaseModel):
    """Top-level Gemini Playwright test generation payload with deduplication."""

    summary: str = Field(default="", max_length=2000)
    tests: list[GeneratedPlaywrightTest] = Field(..., min_length=1)

    @field_validator("summary")
    @classmethod
    def strip_summary(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def deduplicate_tests(self) -> "PlaywrightGenerationResponse":
        seen_ids: set[str] = set()
        seen_sigs: set[tuple[str, str]] = set()
        unique: list[GeneratedPlaywrightTest] = []
        for item in self.tests:
            tid_key = item.test_id.lower()
            sig = (item.scenario_id.lower(), " ".join(item.test_description.lower().split()))
            if tid_key in seen_ids or sig in seen_sigs:
                continue
            seen_ids.add(tid_key)
            seen_sigs.add(sig)
            unique.append(item)
        self.tests = unique
        return self


class PlaywrightTestRecord(BaseModel):
    """Persisted Playwright test script stored in SQLite."""

    id: int
    project_id: int
    project_name: str = ""
    requirement_db_id: int | None = None
    scenario_db_id: int | None = None
    test_id: str
    requirement_id: str
    criterion_id: str
    scenario_id: str
    test_description: str
    assertions: list[str] = Field(default_factory=list)
    script_code: str
    status: ApprovalStatus
    created_at: str
    updated_at: str
    # T10: re-analysis annotation (default-safe for legacy rows)
    reanalysis_note: str = ""


class TestExecutionRecord(BaseModel):
    """Persisted Playwright browser execution result stored in SQLite."""

    __test__: ClassVar[bool] = False

    id: int
    project_id: int
    project_name: str = ""
    playwright_test_db_id: int | None = None
    test_id: str
    requirement_id: str
    scenario_id: str
    execution_status: TestExecutionStatus
    duration_ms: int = 0
    error_message: str = ""
    stdout_summary: str = ""
    target_url: str = ""
    executed_at: str
    # T1: execution enrichment fields (default-safe for legacy rows)
    test_objective: str = ""
    expected_result: str = ""
    actual_result: str = ""
    relevant_assertion: str = ""
    browser_evidence: str = ""
    ai_diagnosis: str = ""
    # T8: structured failure details (default-safe for legacy rows)
    failure_category: str = ""
    stack_trace: str = ""
    failed_step: str = ""
    likely_root_cause: str = ""
    recommended_action: str = ""



class ASTSymbolInfo(BaseModel):
    """Static AST metadata for a Python function, method, or class."""

    kind: Literal["class", "function", "method"]
    name: str
    qualified_name: str
    arguments: list[str] = Field(default_factory=list)
    start_line: int
    end_line: int
    conditionals_count: int = 0
    loops_count: int = 0
    returns_count: int = 0
    exception_handlers_count: int = 0


class ParsedSourceFile(BaseModel):
    """Structured AST extraction output for a single Python source file."""

    file_path: str
    line_count: int
    imports: list[str] = Field(default_factory=list)
    classes: list[ASTSymbolInfo] = Field(default_factory=list)
    functions: list[ASTSymbolInfo] = Field(default_factory=list)
    methods: list[ASTSymbolInfo] = Field(default_factory=list)
    conditionals: list[str] = Field(default_factory=list)
    loops: list[str] = Field(default_factory=list)
    returns: list[str] = Field(default_factory=list)
    exception_handlers: list[str] = Field(default_factory=list)
    source_code: str = ""


class ParityMappingItem(BaseModel):
    """Single requirement-to-code parity finding generated from AST evidence."""

    requirement_id: str = Field(..., min_length=1, max_length=60)
    criterion_id: str = Field(default="N/A", max_length=60)
    related_source_file: str = Field(default="None", max_length=300)
    related_symbol: str = Field(default="None", max_length=200)
    relevant_line_numbers: str = Field(default="N/A", max_length=100)
    implementation_evidence: str = Field(..., min_length=5, max_length=2500)
    parity_status: ParityStatus
    confidence_level: ConfidenceLevel
    explanation: str = Field(..., min_length=5, max_length=2500)

    @field_validator("confidence_level", mode="before")
    @classmethod
    def normalize_confidence(cls, value: str) -> str:
        if isinstance(value, str):
            norm = value.strip().capitalize()
            if norm in ("High", "Medium", "Low"):
                return norm
        return value

    @field_validator("parity_status", mode="before")
    @classmethod
    def normalize_parity_status(cls, value: str) -> str:
        if isinstance(value, str):
            norm = value.strip().upper().replace(" ", "_")
            valid = {
                "IMPLEMENTATION_EVIDENCE_FOUND",
                "PARTIAL_IMPLEMENTATION_EVIDENCE",
                "NO_IMPLEMENTATION_EVIDENCE_FOUND",
                "REQUIRES_MANUAL_REVIEW",
            }
            if norm in valid:
                return norm
        return value

    @field_validator(
        "requirement_id",
        "criterion_id",
        "related_source_file",
        "related_symbol",
        "relevant_line_numbers",
        "implementation_evidence",
        "explanation",
    )
    @classmethod
    def strip_text_fields(cls, value: str) -> str:
        return value.strip()


class CodeParityResponse(BaseModel):
    """Top-level Gemini semantic parity analysis output."""

    summary: str = Field(default="", max_length=2000)
    mappings: list[ParityMappingItem] = Field(..., min_length=1)

    @field_validator("summary")
    @classmethod
    def strip_summary(cls, value: str) -> str:
        return value.strip()


class CodeParityRunRecord(BaseModel):
    """Persisted metadata for a single Code Parity analysis run."""

    id: int
    analysis_id: str
    project_id: int
    project_name: str = ""
    uploaded_project_name: str
    files_analyzed_count: int
    ast_summary_json: str = "[]"
    analyzed_at: str


class CodeParityRecord(BaseModel):
    """Persisted requirement-to-code parity record stored in SQLite."""

    id: int
    analysis_id: str
    project_id: int
    project_name: str = ""
    requirement_db_id: int | None = None
    requirement_id: str
    requirement_description: str = ""
    criterion_id: str
    source_file: str
    symbol_name: str
    line_references: str
    evidence_description: str
    parity_status: ParityStatus
    confidence: ConfidenceLevel
    explanation: str
    analyzed_at: str



class AppSettingsConfig(BaseModel):
    """Validated non-secret runtime settings persisted in SQLite."""

    gemini_model: str = Field(default="gemini-3.5-flash-lite", min_length=3, max_length=100)
    gemini_temperature: float = Field(default=0.2, ge=0.0, le=1.0)
    gemini_max_output_tokens: int = Field(default=4096, ge=256, le=8192)
    playwright_timeout_seconds: int = Field(default=30, ge=5, le=120)

    @field_validator("gemini_model")
    @classmethod
    def validate_model_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("Model name must be at least 3 characters.")
        if any(ch.isspace() for ch in cleaned):
            raise ValueError("Model name cannot contain whitespace.")
        return cleaned


class ConnectivityCheckResult(BaseModel):
    """Result of verifying Gemini API connectivity without exposing secrets."""

    ok: bool
    model_name: str
    latency_ms: int = 0
    message: str


class RequirementTraceabilityRow(BaseModel):
    """Unified requirement-to-test-to-code traceability entry for Reports."""

    requirement_id: str
    title: str
    requirement_category: str
    analysis_status: str
    requirement_description: str
    criteria_count: int = 0
    approved_criteria_count: int = 0
    clarification_criteria_count: int = 0
    rejected_criteria_count: int = 0
    open_ambiguity_count: int = 0
    gherkin_count: int = 0
    approved_gherkin_count: int = 0
    playwright_count: int = 0
    approved_playwright_count: int = 0
    passed_runs: int = 0
    failed_runs: int = 0
    latest_execution_status: str = "Not Executed"
    parity_status: str = "Not Analyzed"
    parity_source_file: str = "None"
    parity_symbol: str = "None"
    parity_line_references: str = "N/A"
    parity_confidence: str = "N/A"
    parity_evidence: str = ""
    parity_explanation: str = ""
    completeness_status: str = "Incomplete / Untested"
    gap_reasons: str = ""
    # T1: separate spec readiness from test coverage (final approval adjustment)
    spec_readiness_status: str = "Not Ready"   # "Ready" | "Partial" | "Not Ready"
    spec_readiness_gaps: str = ""              # semicolon-separated list of readiness blockers


class ProjectReportSummary(BaseModel):
    """Aggregated project reporting metrics strictly derived from stored SQLite records."""

    project_id: int
    project_name: str
    total_requirements: int = 0
    approved_requirements: int = 0
    requirements_with_criteria: int = 0
    total_acceptance_criteria: int = 0
    draft_acceptance_criteria: int = 0
    approved_acceptance_criteria: int = 0
    rejected_acceptance_criteria: int = 0
    clarification_acceptance_criteria: int = 0
    unresolved_ambiguity_count: int = 0
    total_gherkin_scenarios: int = 0
    total_playwright_tests: int = 0
    executed_runs_total: int = 0
    passed_executions: int = 0
    failed_executions: int = 0
    parity_evidence_found: int = 0
    parity_partial_evidence: int = 0
    parity_missing_evidence: int = 0
    parity_manual_review: int = 0
    parity_not_analyzed: int = 0
    incomplete_or_untested_count: int = 0
    traceability_coverage_pct: float | None = None
    has_parity_run: bool = False
    # T1: separate spec readiness from test coverage (final approval adjustment)
    spec_readiness_count: int = 0        # requirements with no open ambiguities and no clarification criteria
    fully_spec_ready_count: int = 0      # spec-ready AND fully test-covered
