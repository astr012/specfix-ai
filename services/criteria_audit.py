"""Deterministic quality, duplicate, ambiguity, and traceability auditing for acceptance criteria."""

from dataclasses import dataclass
import re

from src.models.schemas import (
    AcceptanceCriterionRecord,
    AmbiguityIssueRecord,
    GeneratedAcceptanceCriterion,
    SavedRequirement,
)

_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "before", "by", "can",
        "displays", "display", "displayed", "error", "errors", "field",
        "fields", "for", "form", "from", "if", "in", "input", "inputs",
        "into", "is", "it", "message", "messages", "must", "not", "of",
        "on", "or", "should", "shows", "show", "shown", "submitted",
        "submitting", "system", "that", "the", "their", "then", "to",
        "triggers", "trigger", "user", "users", "validation", "verify",
        "when", "with",
    }
)

_STEM_REPLACEMENTS = (
    ("entering", "enter"),
    ("inputting", "enter"),
    ("leaving", "leave"),
    ("triggers", "trigger"),
    ("blocks", "block"),
    ("blocking", "block"),
    ("prevents", "prevent"),
    ("preventing", "prevent"),
    ("normalizes", "normalize"),
    ("normalized", "normalize"),
    ("lowercased", "lowercase"),
    ("lowercasing", "lowercase"),
    ("whitespaces", "whitespace"),
    ("characters", "char"),
    ("character", "char"),
    ("spaces", "whitespace"),
    ("empty", "blank"),
    ("incomplete", "blank"),
    ("missing", "blank"),
    ("timed", "time"),
    ("times", "time"),
    ("thresholds", "threshold"),
    ("requests", "request"),
    ("responses", "response"),
    ("credentials", "credential"),
    ("emails", "email"),
    ("passwords", "password"),
)

# T4: measurable performance threshold patterns — number followed by a unit
_MEASURABLE_THRESHOLD_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:ms|milliseconds?|secs?|seconds?|s\b|mins?|minutes?|%|percent"
    r"|users?|requests?|rps|tps|qps)\b",
    re.I,
)
# T4: a threshold only counts as a performance threshold when the same clause
# also mentions performance behavior (latency, load, throughput, ...).
_PERF_CONTEXT_RE = re.compile(
    r"response|latenc|load|concurrent|throughput|performance|rps|tps|qps|p9\d|peak|scal",
    re.I,
)


def _has_measurable_performance_threshold(text: str) -> bool:
    """True when some clause pairs a number+unit with a performance keyword."""
    for clause in re.split(r"(?<=[.;\n])\s+", text or ""):
        if _PERF_CONTEXT_RE.search(clause) and _MEASURABLE_THRESHOLD_RE.search(clause):
            return True
    return False


_VAGUE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"\b(swiftly|quickly|fast|promptly|noticeable delay)\b", re.I),
        "Contains subjective speed wording without a numeric latency threshold.",
    ),
    (
        re.compile(r"\bacceptable (performance|peak[- ]load) (threshold|timeframe|timeframes|limit)\b", re.I),
        "References an undefined 'acceptable threshold/timeframe' instead of concrete bounds.",
    ),
    (
        re.compile(r"\b(remains secure and protected|handled securely|unauthorized access loops)\b", re.I),
        "States non-observable security outcome instead of exact redirect/status/session check.",
    ),
    (
        re.compile(r"\b(gracefully|unexpectedly|properly|appropriately)\b", re.I),
        "Uses vague behavioral adverb that cannot be asserted deterministically.",
    ),
)


@dataclass(frozen=True)
class CriterionAuditResult:
    """Audit outcome for a single acceptance criterion."""

    criterion_id: str
    requirement_id: str
    requires_clarification: bool
    clarification_reasons: list[str]
    quality_flags: list[str]
    overlap_with: str = ""


def _normalize_tokens(text: str) -> set[str]:
    lowered = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    tokens: set[str] = set()
    stem_map = dict(_STEM_REPLACEMENTS)
    for raw in lowered.split():
        tok = stem_map.get(raw, raw)
        if tok in _STOPWORDS or len(tok) <= 1:
            continue
        tokens.add(tok)
    return tokens


def _criterion_corpus(
    item: AcceptanceCriterionRecord | GeneratedAcceptanceCriterion,
) -> str:
    return " ".join(
        [
            item.title,
            item.description,
            item.expected_behavior,
            item.expected_outcome,
        ]
    )


def _extract_scenario_facets(text: str) -> set[str]:
    """Identify distinct behavioral facets so legitimate variants are never merged."""
    lower = (text or "").lower()
    facets: set[str] = set()
    if "whitespace" in lower or "white space" in lower or "only spaces" in lower:
        if "trailing" in lower or "leading" in lower:
            facets.add("trailing_whitespace")
        else:
            facets.add("whitespace_only")
    if ("both" in lower and ("empty" in lower or "blank" in lower)) or (
        "empty email and password" in lower
    ):
        facets.add("both_empty")
    if (
        re.search(r"\bonly\s+(?:the\s+)?email\b.*\b(?:empty|blank|missing)\b", lower)
        or re.search(r"\bempty\s+email\s+field\b", lower)
        or ("email" in lower and "empty" in lower and "password" not in lower and "whitespace" not in lower)
    ):
        facets.add("email_empty_only")
    if (
        re.search(r"\bonly\s+(?:the\s+)?password\b.*\b(?:empty|blank|missing)\b", lower)
        or re.search(r"\bempty\s+password\s+field\b", lower)
        or ("password" in lower and "empty" in lower and "email" not in lower and "whitespace" not in lower)
    ):
        facets.add("password_empty_only")
    if "mixed casing" in lower or "case-insensitive" in lower or "case insensitive" in lower or "lowercase" in lower:
        facets.add("mixed_casing")
    if "non-existent" in lower or "nonexistent" in lower or "unregistered" in lower:
        facets.add("non_existent_email")
    if "incorrect password" in lower or "wrong password" in lower or "mismatched" in lower:
        facets.add("incorrect_password")
    if "high concurrency" in lower or "peak concurrency" in lower or "peak load" in lower:
        facets.add("high_concurrency")
    elif "normal load" in lower or "normal network" in lower:
        facets.add("normal_load")
    if "post-logout" in lower or "after logging out" in lower or "after logout" in lower:
        facets.add("post_logout_back")
    elif "post-login" in lower or "after login" in lower:
        facets.add("post_login_back")
    return facets


def is_semantic_duplicate(
    first: AcceptanceCriterionRecord | GeneratedAcceptanceCriterion,
    second: AcceptanceCriterionRecord | GeneratedAcceptanceCriterion,
    threshold: float = 0.70,
) -> bool:
    """Return True when two criteria on the same requirement cover the same behavior."""
    if first.requirement_id.strip().lower() != second.requirement_id.strip().lower():
        return False

    first_corpus = _criterion_corpus(first)
    second_corpus = _criterion_corpus(second)

    first_title_norm = " ".join(first.title.lower().split())
    second_title_norm = " ".join(second.title.lower().split())
    if first_title_norm == second_title_norm:
        return True

    first_facets = _extract_scenario_facets(first_corpus)
    second_facets = _extract_scenario_facets(second_corpus)
    if first_facets and second_facets and first_facets != second_facets:
        return False

    tok_a = _normalize_tokens(first_corpus)
    tok_b = _normalize_tokens(second_corpus)
    if not tok_a or not tok_b:
        return False

    jaccard = len(tok_a & tok_b) / len(tok_a | tok_b)
    if first_facets and second_facets and first_facets == second_facets and jaccard >= 0.45:
        return True
    return jaccard >= threshold


def find_overlapping_criteria(
    criteria: list[AcceptanceCriterionRecord],
) -> dict[str, str]:
    """Map duplicate/overlapping criterion_id -> canonical earlier criterion_id."""
    ordered = sorted(criteria, key=lambda c: c.id)
    overlaps: dict[str, str] = {}
    canonical: list[AcceptanceCriterionRecord] = []

    for item in ordered:
        matched = next((prev for prev in canonical if is_semantic_duplicate(prev, item)), None)
        if matched is not None:
            overlaps[item.criterion_id] = matched.criterion_id
        else:
            canonical.append(item)
    return overlaps


def _ambiguity_blocks_criterion(
    issue: AmbiguityIssueRecord,
    criterion: AcceptanceCriterionRecord | GeneratedAcceptanceCriterion,
) -> bool:
    """Return True if an unresolved ambiguity directly undermines this criterion's assumptions."""
    if issue.status == "Resolved" and issue.improvement_approved:
        return False
    if issue.status == "Resolved":
        return False

    issue_text = " ".join(
        [
            issue.issue_category,
            issue.explanation,
            issue.suggested_clarification_question,
            issue.original_requirement,
        ]
    ).lower()
    crit_text = _criterion_corpus(criterion).lower()

    # Performance / threshold ambiguities block performance criteria lacking concrete metrics
    perf_keywords = ("response time", "latency", "millisecond", "threshold", "quickly", "concurrency", "performance")
    if any(k in issue_text for k in perf_keywords) and any(k in crit_text for k in perf_keywords):
        return True

    # Email normalization ambiguities block criteria assuming trim / lowercase behavior
    norm_keywords = ("trim", "stripped", "whitespace", "lowercase", "casing", "normaliz", "case-insensitive")
    if any(k in issue_text for k in norm_keywords) and any(k in crit_text for k in norm_keywords):
        return True

    # Fallback: strong overlap between the clarification question and the criterion
    q_tokens = _normalize_tokens(issue.suggested_clarification_question)
    c_tokens = _normalize_tokens(crit_text)
    if len(q_tokens & c_tokens) >= 3:
        return True

    return False


def audit_criterion_against_requirement(
    criterion: AcceptanceCriterionRecord | GeneratedAcceptanceCriterion,
    requirement: SavedRequirement | None,
    open_issues: list[AmbiguityIssueRecord],
    overlap_with: str = "",
) -> CriterionAuditResult:
    """Evaluate traceability, ambiguity gating, vague wording, and unsupported claims."""
    clarification_reasons: list[str] = []
    quality_flags: list[str] = []

    if requirement is None:
        clarification_reasons.append(
            f"Linked requirement '{criterion.requirement_id}' does not exist in SQLite."
        )
        quality_flags.append("Orphaned parent requirement reference.")

    req_issues = [
        iss
        for iss in open_issues
        if iss.requirement_id.strip().lower() == criterion.requirement_id.strip().lower()
        and iss.status != "Resolved"
    ]

    for issue in req_issues:
        if _ambiguity_blocks_criterion(issue, criterion):
            clarification_reasons.append(
                f"Blocked by unresolved {issue.issue_id} ({issue.issue_category}): "
                f"{issue.suggested_clarification_question}"
            )
            quality_flags.append(f"Assumes unconfirmed behavior questioned by {issue.issue_id}.")

    corpus = _criterion_corpus(criterion)
    has_numeric_bound = bool(re.search(r"\b\d+\s*(ms|millisecond|second|sec|s|%|http\s*\d{3})\b", corpus, re.I))

    # T4: Performance criteria must trace to a measurable threshold + unit in the parent requirement.
    if getattr(criterion, "scenario_type", "") == "Performance":
        criterion_has_threshold = _has_measurable_performance_threshold(corpus)
        if requirement is not None:
            req_perf_corpus = " ".join(
                [
                    requirement.title,
                    requirement.requirement_description,
                    *requirement.functional_requirements,
                    *requirement.non_functional_requirements,
                    *requirement.business_rules,
                    *requirement.acceptance_conditions,
                ]
            )
            if not _has_measurable_performance_threshold(req_perf_corpus):
                msg = (
                    f"Performance criterion requires an explicit measurable threshold and unit "
                    f"(e.g. 'within 500 ms', 'at least 100 concurrent users') in parent "
                    f"requirement {requirement.requirement_id}; none was found."
                )
                quality_flags.append(msg)
                if msg not in clarification_reasons:
                    clarification_reasons.append(msg)
            elif not criterion_has_threshold:
                msg = (
                    "Performance criterion does not restate the measurable threshold and unit "
                    "from its parent requirement, so the expected outcome is not testable."
                )
                quality_flags.append(msg)
                if msg not in clarification_reasons:
                    clarification_reasons.append(msg)
        elif criterion_has_threshold is False:
            msg = (
                "Performance criterion lacks a measurable threshold and unit, and its parent "
                "requirement cannot be resolved to supply one."
            )
            quality_flags.append(msg)
            if msg not in clarification_reasons:
                clarification_reasons.append(msg)

    for pattern, message in _VAGUE_PATTERNS:
        if pattern.search(corpus):
            if "latency" in message and has_numeric_bound:
                continue
            quality_flags.append(message)
            if "threshold" in message or "latency" in message or "observable" in message:
                clarification_reasons.append(message)

    if requirement is not None:
        req_core = " ".join(
            [
                requirement.title,
                requirement.requirement_description,
                *requirement.functional_requirements,
                *requirement.business_rules,
            ]
        ).lower()
        crit_lower = corpus.lower()

        # Flag criteria introducing high-concurrency / peak load claims absent from core requirement
        if ("high concurrency" in crit_lower or "peak concurrency" in crit_lower) and "concurrency" not in req_core:
            msg = (
                f"Introduces concurrency load assumption not defined in {requirement.requirement_id} core requirements."
            )
            quality_flags.append(msg)
            if msg not in clarification_reasons:
                clarification_reasons.append(msg)

        # Flag back-button / post-logout conflation on non-logout requirements
        if (
            "unauthenticated bypass" in crit_lower or "session remains secure" in crit_lower
        ) and "logout" not in req_core and "redirect" in req_core:
            msg = (
                f"Expected outcome is vague and conflates post-login navigation ({requirement.requirement_id}) "
                "with unauthenticated session protection."
            )
            quality_flags.append(msg)
            if msg not in clarification_reasons:
                clarification_reasons.append(msg)

    if overlap_with:
        quality_flags.append(f"Overlaps/duplicates {overlap_with}.")

    dedup_clar = list(dict.fromkeys(clarification_reasons))
    dedup_flags = list(dict.fromkeys(quality_flags))
    return CriterionAuditResult(
        criterion_id=criterion.criterion_id,
        requirement_id=criterion.requirement_id,
        requires_clarification=bool(dedup_clar),
        clarification_reasons=dedup_clar,
        quality_flags=dedup_flags,
        overlap_with=overlap_with,
    )


def audit_requirement_coverage(
    requirements: list[SavedRequirement],
    criteria: list[AcceptanceCriterionRecord],
) -> list[str]:
    """Identify explicit requirement clauses or edge cases lacking criterion coverage."""
    gaps: list[str] = []
    for req in requirements:
        req_crits = [
            c
            for c in criteria
            if c.requirement_id.strip().lower() == req.requirement_id.strip().lower()
            and c.status != "Rejected"
        ]
        if not req_crits:
            gaps.append(f"{req.requirement_id}: No active acceptance criteria defined.")
            continue

        crit_facets: set[str] = set()
        for c in req_crits:
            crit_facets.update(_extract_scenario_facets(_criterion_corpus(c)))

        for edge in req.edge_cases:
            edge_low = edge.lower()
            if "only email" in edge_low and "empty" in edge_low and "email_empty_only" not in crit_facets:
                gaps.append(f"{req.requirement_id}: Missing coverage for edge case '{edge}'.")
            elif "only password" in edge_low and "empty" in edge_low and "password_empty_only" not in crit_facets:
                gaps.append(f"{req.requirement_id}: Missing coverage for edge case '{edge}'.")
            elif "both fields" in edge_low and "empty" in edge_low and "both_empty" not in crit_facets:
                gaps.append(f"{req.requirement_id}: Missing coverage for edge case '{edge}'.")
            elif "whitespace" in edge_low and "only" in edge_low and "whitespace_only" not in crit_facets:
                gaps.append(f"{req.requirement_id}: Missing coverage for edge case '{edge}'.")
    return gaps
