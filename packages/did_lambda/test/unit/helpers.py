"""Shared builders and parsers for Lambda unit tests."""

import json
from collections import Counter
from uuid import UUID

import pytest
from core import Change, ChangeType
from did_lambda.models import DIDOutputFile
from did_lambda.telemetry import DocumentTelemetry, ManifestEntryResult


def make_change(
    change_type: ChangeType,
    xpath: str = "/ClinicalDocument/component",
    section_loinc_code: str | None = None,
    is_actionable: bool = True,
) -> Change:
    """Build a representative reported change."""
    return Change(
        changeType=change_type,
        xpath=xpath,
        xpathDocumentId="document-id",
        isActionable=is_actionable,
        actionabilityRuleId=UUID(int=0),
        actionabilityRuleDisplayName="test rule",
        section_loinc_code=section_loinc_code,
    )


def make_result(
    *changes: Change,
    encounter_type: str = "ambulatory",
    jurisdiction_condition_codes: dict[str, set[str]] | None = None,
    version_number: int = 1,
    input_set_id: str = "input-set-id",
    output_set_id: str = "output-set-id",
) -> ManifestEntryResult:
    """Build a representative successful manifest-entry result."""
    condition_codes = (
        {} if jurisdiction_condition_codes is None else jurisdiction_condition_codes
    )

    change_counts = Counter(change.changeType for change in changes)

    return ManifestEntryResult(
        output_file=DIDOutputFile(
            eicr="DIDOutputV2/2026/id/jurisdiction/eicr.xml",
            rr="DIDOutputV2/2026/id/jurisdiction/rr.xml",
            setId=input_set_id,
            versionNumber=version_number,
            jurisdictions=["TX"],
            is_actionable=True,
        ),
        changes=changes,
        telemetry=DocumentTelemetry(
            persistence_id_with_index="2026/id:0",
            input_set_id=input_set_id,
            output_set_id=output_set_id,
            version_number=version_number,
            jurisdiction_condition_codes=condition_codes,
            encounter_type=encounter_type,
            changes_added=change_counts[ChangeType.ADDED],
            changes_updated=change_counts[ChangeType.UPDATED],
            changes_deleted=change_counts[ChangeType.DELETED],
        ),
    )


def emitted_metrics(capsys: pytest.CaptureFixture[str]) -> list[dict]:
    """Return CloudWatch EMF objects emitted to standard output."""
    return [
        payload
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("{") and "_aws" in (payload := json.loads(line))
    ]
