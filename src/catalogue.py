"""Loads the business catalogue (catalogue.yaml) and renders it as text for the LLM."""

import datetime as dt
import functools
from pathlib import Path
from typing import Any

import yaml

CATALOGUE_PATH = Path(__file__).with_name("catalogue.yaml")


@functools.cache
def load_catalogue() -> dict[str, Any]:
    """Read catalogue.yaml once per process.

    Returns:
        The parsed catalogue as a dictionary.
    """
    return yaml.safe_load(CATALOGUE_PATH.read_text())


def rule_assumptions() -> dict[str, str]:
    """Map each data rule id to the fixed assumption sentence reported when the rule is applied.

    Returns:
        Rule id -> assumption text, in catalogue order.
    """
    return {r["id"]: " ".join(r["assumption"].split()) for r in load_catalogue()["data_rules"]}


def _validated(as_of: str) -> str:
    """Return `as_of` if it is a real YYYY-MM-DD date, so it is safe to put inside SQL.

    Raises:
        ValueError: If `as_of` is not a valid ISO date.
    """
    return dt.date.fromisoformat(as_of).isoformat()


def base_ctes(as_of: str) -> str:
    """The standard WITH block (claim_latest, approved_claims) for the given as-of date.

    Args:
        as_of: Reference date, YYYY-MM-DD.

    Returns:
        SQL text starting with WITH, to be followed by the final SELECT.
    """
    return load_catalogue()["base_ctes"].replace("{as_of}", _validated(as_of)).strip()


def render_catalogue(as_of: str) -> str:
    """Render the whole catalogue as plain text for the system prompt or the catalogue tool.

    Args:
        as_of: Reference date, YYYY-MM-DD.

    Returns:
        Text with one heading per catalogue section.
    """
    cat = load_catalogue()
    parts: list[str] = [f"# Business notes\n{cat['business_notes'].strip()}"]

    conventions = "\n".join(f"- {c}" for c in cat["reporting_conventions"])
    parts.append(f"# Reporting conventions\n{conventions}")

    rules = [f"- [{r['id']}] {r['rule']}\n  Handling: {r['handling']}" for r in cat["data_rules"]]
    parts.append("# Data rules (found in the data)\n" + "\n".join(rules))

    parts.append(
        "# Base CTEs (start every claim measure from these)\n"
        f"```sql\n{base_ctes(as_of)}\n```"
    )

    tables = []
    for name, table in cat["tables"].items():
        cols = "\n".join(f"  - {col}: {desc}" for col, desc in table["columns"].items())
        tables.append(f"## {name}\n{table['description']}\n{cols}")
    parts.append("# Tables\n" + "\n".join(tables))

    parts.append(
        "# Dimensions (how to group safely)\n"
        + "\n".join(f"- {name}: {how}" for name, how in cat["dimensions"].items())
    )
    glossary = "\n".join(f"- {term}: {meaning}" for term, meaning in cat["glossary"].items())
    parts.append(f"# Glossary\n{glossary}")

    scope = cat["out_of_scope"]
    parts.append(
        "# Out of scope\n"
        + "Decline:\n"
        + "\n".join(f"- {item}" for item in scope["declined"])
        + "\nUnanswerable:\n"
        + "\n".join(f"- {item}" for item in scope["unanswerable"])
    )
    return "\n\n".join(parts)
