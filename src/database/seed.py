"""Idempotent seeding of clearly labelled sample projects and activity logs."""

from pathlib import Path
from uuid import uuid4

from src.config import DEFAULT_DB_PATH
from src.database.connection import get_connection


SAMPLE_PROJECTS = (
    {
        "name": "Auth & Session Service",
        "description": "Sample project: OAuth2 login, token rotation, and role-based session timeouts.",
        "repository_url": "https://github.com/example/auth-session-service",
        "spec_source": "PRD-Auth-v2.md (Sample)",
        "status": "Active",
        "requirements_count": 14,
        "test_cases_count": 28,
        "tests_passed": 26,
        "tests_total": 28,
        "created_at": "2026-12-03 09:15 UTC",
    },
    {
        "name": "E-Commerce Checkout Flow",
        "description": "Sample project: Cart validation, promo codes, tax calculation, and order confirmation.",
        "repository_url": "https://github.com/example/checkout-engine",
        "spec_source": "Checkout-Spec-v1.4.pdf (Sample)",
        "status": "Active",
        "requirements_count": 19,
        "test_cases_count": 36,
        "tests_passed": 32,
        "tests_total": 36,
        "created_at": "2026-12-04 14:30 UTC",
    },
    {
        "name": "Billing Webhook Parity",
        "description": "Sample project: Invoice lifecycle webhooks and idempotent retry handling.",
        "repository_url": "https://github.com/example/billing-webhooks",
        "spec_source": "OpenAPI-Billing-v3.yaml (Sample)",
        "status": "Completed",
        "requirements_count": 9,
        "test_cases_count": 18,
        "tests_passed": 18,
        "tests_total": 18,
        "created_at": "2026-12-05 11:05 UTC",
    },
)


def seed_sample_data(db_path: Path = DEFAULT_DB_PATH) -> bool:
    """Populate initial sample data if the projects table is currently empty."""
    with get_connection(db_path) as conn:
        existing_count = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        if existing_count > 0:
            return False

        inserted_ids: list[tuple[int, str]] = []
        for item in SAMPLE_PROJECTS:
            cursor = conn.execute(
                """
                INSERT INTO projects (
                    project_uuid,
                    name,
                    description,
                    repository_url,
                    spec_source,
                    status,
                    requirements_count,
                    test_cases_count,
                    tests_passed,
                    tests_total,
                    is_sample,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    str(uuid4()),
                    item["name"],
                    item["description"],
                    item["repository_url"],
                    item["spec_source"],
                    item["status"],
                    item["requirements_count"],
                    item["test_cases_count"],
                    item["tests_passed"],
                    item["tests_total"],
                    item["created_at"],
                ),
            )
            inserted_ids.append((int(cursor.lastrowid), item["name"]))

        sample_activities = (
            (
                inserted_ids[0][0],
                inserted_ids[0][1],
                "Sample Loaded",
                "Pre-loaded 14 sample requirements and 28 baseline test cases.",
                "2026-12-03 09:20 UTC",
            ),
            (
                inserted_ids[1][0],
                inserted_ids[1][1],
                "Sample Test Run",
                "Sample execution summary recorded: 32 of 36 checks passed.",
                "2026-12-04 15:10 UTC",
            ),
            (
                inserted_ids[2][0],
                inserted_ids[2][1],
                "Sample Parity Baseline",
                "Sample baseline verified: 18 of 18 webhook assertions matched.",
                "2026-12-05 11:30 UTC",
            ),
            (
                None,
                "SpecFix Workspace",
                "Database Initialized",
                "SQLite workspace initialized with clearly labelled sample records.",
                "2026-12-05 12:00 UTC",
            ),
        )

        for project_id, project_name, action, details, created_at in sample_activities:
            conn.execute(
                """
                INSERT INTO activity_logs (
                    project_id,
                    project_name,
                    action,
                    details,
                    is_sample,
                    created_at
                )
                VALUES (?, ?, ?, ?, 1, ?)
                """,
                (project_id, project_name, action, details, created_at),
            )

    return True
