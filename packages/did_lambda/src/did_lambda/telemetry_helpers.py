"""Stateless extraction and sanitization helpers for Lambda telemetry."""

import re
from collections import defaultdict
from dataclasses import dataclass

from core import Change
from core.constants import NAMESPACES
from dibbs_ecr.rr import JurisdictionReportableConditions
from dibbs_ecr.rr.reportability import get_reportable_conditions_by_jurisdiction
from lxml.etree import ElementTree

_NUMERIC_POSITION_PREDICATE = re.compile(r"\[\d+\]")
_RR_CONDITION_OBSERVATION_TEMPLATE_ID = "2.16.840.1.113883.10.20.15.2.3.12"
_RR_CONDITION_VALUE_XPATH = (
    ".//hl7:observation[hl7:templateId[@root="
    f"'{_RR_CONDITION_OBSERVATION_TEMPLATE_ID}'"
    "]]/hl7:value"
)
_CONDITION_CODE_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_CODE_SYSTEM_OID_PATTERN = re.compile(r"\d+(?:\.\d+)+")
_MAX_CODE_SYSTEM_OID_LENGTH = 128
_ENCOUNTER_CODE_PATH = "hl7:componentOf/hl7:encompassingEncounter/hl7:code"
_ACT_ENCOUNTER_CODE_SYSTEM = "2.16.840.1.113883.5.4"
_PHIN_VADS_CODE_SYSTEM = "2.16.840.1.114222.4.5.274"
_ENCOUNTER_TYPES = {
    (_ACT_ENCOUNTER_CODE_SYSTEM, "AMB"): "ambulatory",
    (_ACT_ENCOUNTER_CODE_SYSTEM, "EMER"): "emergency",
    (_ACT_ENCOUNTER_CODE_SYSTEM, "IMP"): "inpatient",
    (_ACT_ENCOUNTER_CODE_SYSTEM, "ACUTE"): "inpatient",
    (_ACT_ENCOUNTER_CODE_SYSTEM, "NONAC"): "inpatient",
    (_ACT_ENCOUNTER_CODE_SYSTEM, "OBSENC"): "observation",
    (_ACT_ENCOUNTER_CODE_SYSTEM, "PRENC"): "preadmission",
    (_ACT_ENCOUNTER_CODE_SYSTEM, "SS"): "short_stay",
    (_ACT_ENCOUNTER_CODE_SYSTEM, "HH"): "home_health",
    (_ACT_ENCOUNTER_CODE_SYSTEM, "FLD"): "field",
    (_ACT_ENCOUNTER_CODE_SYSTEM, "VR"): "virtual",
    (_PHIN_VADS_CODE_SYSTEM, "PHC2237"): "external_historical",
}


@dataclass(frozen=True, order=True, slots=True)
class ConditionCode:
    """A condition code without document-identifying context."""

    code_system: str
    code: str


def change_path_for_logging(change: Change) -> str:
    """Return a structural change path without positional predicates."""
    return _NUMERIC_POSITION_PREDICATE.sub("", change.xpath)


def make_persistence_id_with_index(persistence_id: str, index: int) -> str:
    """Identify an entry by its manifest persistence ID and zero-based index."""
    return f"{persistence_id}:{index}"


def jurisdiction_condition_codes_from_rr(
    rr_tree: ElementTree,
) -> dict[str, set[str]]:
    """Return a set of unique condition codes grouped by jurisdiction from RR condition observations."""
    conditions_by_jurisdiction: list[JurisdictionReportableConditions] = (
        get_reportable_conditions_by_jurisdiction(root=rr_tree.getroot())
    )

    codes_by_jurisdiction: dict[str, set[str]] = defaultdict(set)
    for item in conditions_by_jurisdiction:
        codes_by_jurisdiction[item.jurisdiction].update(
            condition.code for condition in item.conditions
        )
    return dict(codes_by_jurisdiction)


def encounter_type_from_eicr(eicr_tree: ElementTree) -> str:
    """Return a bounded encounter type from the eICR header."""
    encounter_code = eicr_tree.getroot().find(
        _ENCOUNTER_CODE_PATH, namespaces=NAMESPACES
    )
    if encounter_code is None:
        return "unknown"

    code = encounter_code.get("code")
    code_system = encounter_code.get("codeSystem")
    if code is None or code_system is None:
        return "unknown"

    return _ENCOUNTER_TYPES.get((code_system.strip(), code.strip()), "other")
