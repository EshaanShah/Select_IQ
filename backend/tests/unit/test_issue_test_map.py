"""B-08: the issue-to-test map must stay complete and must only cite tests that exist."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
MAP = ROOT / "docs" / "evaluation" / "ISSUE_TEST_MAP.md"
STORIES = ROOT / "SelectIQ_User_Stories.md"
# The map shortens paths to these prefixes (see its legend).
PREFIXES = {
    "unit/": "backend/tests/unit/",
    "contract/": "backend/tests/contract/",
    "integration/": "backend/tests/integration/",
    "web/": "frontend/src/",
    "e2e/": "tests/e2e/",
}
LEVELS = {
    "unit/": "Unit",
    "contract/": "Contract",
    "integration/": "Integration",
    "web/": "Frontend",
    "e2e/": "E2E",
}
STORY_IDS = [f"A-{number:02}" for number in range(1, 11)]
REFERENCE = re.compile(r"`([a-z0-9]+/)([^`:]+\.(?:py|tsx?))::([^`]+)`")


def map_text() -> str:
    return MAP.read_text(encoding="utf-8")


def stories() -> dict[str, list[str]]:
    """Acceptance criteria by story ID, exactly as the user stories word them."""
    found: dict[str, list[str]] = {}
    text = STORIES.read_text(encoding="utf-8")
    for section in re.split(r"^# (?=A-\d\d )", text, flags=re.MULTILINE)[1:]:
        block = section.split("## Acceptance criteria", 1)[1].split("\n## ", 1)[0]
        found[section[:4]] = re.findall(r"^- (.+)$", block, flags=re.MULTILINE)
    return found


def rows(section_id: str) -> list[list[str]]:
    section = re.search(rf"^## {section_id}\b.*?(?=^## |\Z)", map_text(), flags=re.MULTILINE | re.DOTALL)
    assert section, f"{section_id} has no section in the map"
    lines = [line for line in section.group(0).splitlines() if line.startswith("| ")]
    return [[cell.strip() for cell in line.strip("|").split(" | ")] for line in lines[1:]]


def test_every_story_is_represented() -> None:
    assert sorted(stories()) == STORY_IDS
    for story in STORY_IDS:
        assert rows(story)


@pytest.mark.parametrize("story", STORY_IDS)
def test_every_acceptance_criterion_has_evidence_or_an_explicit_gap(story: str) -> None:
    mapped = {row[0]: row for row in rows(story)}
    assert sorted(mapped) == sorted(stories()[story])
    for criterion, row in mapped.items():
        assert len(row) == 5, f"{story}: '{criterion}' must fill all five columns"
        _, level, evidence, _, gap = row
        assert all(row), f"{story}: '{criterion}' has an empty column"
        references = REFERENCE.findall(evidence)
        assert references or gap != "None", f"{story}: '{criterion}' has no evidence and no gap"
        for prefix, _, _ in references:
            assert LEVELS[prefix] in level, f"{story}: '{criterion}' omits level {LEVELS[prefix]}"


def test_every_cited_test_exists() -> None:
    references = REFERENCE.findall(map_text())
    assert len(references) > 100
    missing = []
    for prefix, path, name in references:
        source = ROOT / (PREFIXES[prefix] + path)
        if not source.is_file():
            missing.append(f"{prefix}{path} (no such file)")
            continue
        text = source.read_text(encoding="utf-8")
        declared = (
            re.search(rf"^\s*(?:async )?def {re.escape(name)}\(", text, flags=re.MULTILINE)
            if source.suffix == ".py"
            else re.search(rf"\b(?:it|test)\w*[^\n]*\(\s*[\"'`]{re.escape(name)}[\"'`]", text)
            # it.each(cases)("name", …) puts the name after the closing parenthesis of the cases.
            or re.search(rf"\)\(\s*[\"'`]{re.escape(name)}[\"'`]", text)
        )
        if not declared:
            missing.append(f"{prefix}{path}::{name}")
    assert missing == []


def test_the_map_is_discoverable_and_part_of_completing_an_issue() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    template = (ROOT / ".github" / "pull_request_template.md").read_text(encoding="utf-8")
    assert "docs/evaluation/ISSUE_TEST_MAP.md" in readme
    assert "docs/evaluation/ISSUE_TEST_MAP.md" in template


def test_the_map_lists_the_canonical_commands_and_prerequisites() -> None:
    text = map_text()
    for command in (
        "scripts/test.sh",
        "npx playwright test",
        "SELECTIQ_RUN_REAL_MODEL_TESTS=1",
        "SELECTIQ_RUN_REAL_LLM_TESTS=1",
        "SELECTIQ_E2E_REAL_AI=1",
        "SELECTIQ_E2E_SAMPLES=1",
        "SELECTIQ_FIXTURE_ROOT",
        "GROQ_API_KEY",
    ):
        assert command in text, f"The map does not mention {command}"
