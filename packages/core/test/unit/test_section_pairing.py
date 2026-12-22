"""Section-scoped pairing (#168, ADR 0002 Phase 1a).

Sections pair on section <id>, then the set of co-asserted templateId roots,
then LOINC; today's matcher runs inside each section pair. Header
pseudo-sections (patient, encounter) always pair. The body always pairs.

Tests marked ``pending_168`` describe the target behavior and fail on today's
whole-document matcher. They are strict xfails: once the implementation makes
one pass, pytest reports XPASS as a failure, so remove the marker then.
"""

from pathlib import Path

import pytest
from core.diff_collector import collect_additions_updates_deletes
from core.paths import structural_xpath
from helpers import HL7_NAMESPACE, elem
from lxml import etree

pending_168 = pytest.mark.xfail(
    strict=True,
    reason="ticket #168: section pairing and header pseudo-sections not implemented yet",
)

LOINC = "2.16.840.1.113883.6.1"

# Real section templateId roots and LOINC codes, so the fixtures read like an eICR.
PLAN_OF_TREATMENT = ("2.16.840.1.113883.10.20.22.2.10", "18776-5")
ENCOUNTERS = ("2.16.840.1.113883.10.20.22.2.22.1", "46240-8")
PROBLEMS = ("2.16.840.1.113883.10.20.22.2.5.1", "11450-4")
RESULTS = ("2.16.840.1.113883.10.20.22.2.3.1", "30954-2")

REPO_ROOT = Path(__file__).resolve().parents[4]
EXAMPLE_DIR = REPO_ROOT / "assets" / "example"


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def entry(root: str, code: str = "1234-5") -> str:
    return f"""
        <entry>
          <observation classCode="OBS" moodCode="EVN">
            <id root="{root}"/>
            <code code="{code}" codeSystem="{LOINC}"/>
          </observation>
        </entry>"""


def section(
    kind: tuple[str, str],
    *,
    section_id: str | None = None,
    template_roots: tuple[str, ...] | None = None,
    body: str = "",
    section_id_null_flavor: str | None = None,
) -> str:
    """Return a <component><section> wrapper, as it sits under structuredBody."""
    default_root, loinc_code = kind
    roots = template_roots if template_roots is not None else (default_root,)
    template_ids = "".join(f'<templateId root="{root}"/>' for root in roots)
    id_root = f'root="{section_id}"' if section_id else ""
    null_flavor = (
        f'nullFlavor="{section_id_null_flavor}"' if section_id_null_flavor else ""
    )
    id_element = (
        f"<id {f'{id_root} {null_flavor}'}/>"
        if section_id or section_id_null_flavor
        else ""
    )
    return f"""
      <component>
        <section>
          {template_ids}
          {id_element}
          <code code="{loinc_code}" codeSystem="{LOINC}"/>
          {body}
        </section>
      </component>"""


def patient(
    ids: tuple[str, ...] = ("mrn-1",),
    birth_time: str = "19800101",
) -> str:
    id_elements = "".join(
        f'<id root="2.16.840.1.113883.19.5" extension="{i}"/>' for i in ids
    )
    return f"""
      <recordTarget>
        <patientRole>
          {id_elements}
          <patient>
            <name><given>Ada</given><family>Lovelace</family></name>
            <birthTime value="{birth_time}"/>
          </patient>
        </patientRole>
      </recordTarget>"""


def encounter(encounter_id: str = "enc-1", end: str = "20201110") -> str:
    return f"""
      <componentOf>
        <encompassingEncounter>
          <id root="2.16.840.1.113883.19" extension="{encounter_id}"/>
          <effectiveTime><low value="20201107"/><high value="{end}"/></effectiveTime>
        </encompassingEncounter>
      </componentOf>"""


def _filler_sections() -> str:
    """Seven unchanging sections, each asserting two templateIds like real ones.

    Today's matcher keys the body on its sections' ids, then falls back to its
    sections' templateIds, but only while there are at most 12 distinct
    (root, extension) pairs (core/cda/root_extensions.py). Real eICRs are well
    past that, so a changed section id collapses the body. Without these, a
    small test document would pair on the templateId fallback and hide the bug.
    """
    return "".join(
        f"""
      <component>
        <section>
          <templateId root="filler-{n}"/>
          <templateId root="filler-{n}" extension="2015-08-01"/>
          <code code="{n}-0" codeSystem="{LOINC}"/>
        </section>
      </component>"""
        for n in range(1, 8)
    )


def document(*sections: str, header: str = "") -> etree._Element:
    """Return a ClinicalDocument whose body holds ``sections``, then filler."""
    header = header or patient() + encounter()
    return elem(
        f"""
        <ClinicalDocument xmlns="{HL7_NAMESPACE}">
          {header}
          <component>
            <structuredBody>
              {"".join(sections)}
              {_filler_sections()}
            </structuredBody>
          </component>
        </ClinicalDocument>
        """
    )


# ---------------------------------------------------------------------------
# Assertion helpers
# ---------------------------------------------------------------------------

BODY = "/hl7:ClinicalDocument[1]/hl7:component[1]/hl7:structuredBody[1]"


def diff(before: etree._Element, after: etree._Element) -> dict[str, list[str]]:
    """Run the collector and return xpaths by change classification."""
    added, updated, deleted = collect_additions_updates_deletes(before, after)
    return {
        "added": sorted(structural_xpath(node) for node in added),
        "updated": sorted(structural_xpath(after_node) for _, after_node in updated),
        "deleted": sorted(structural_xpath(node) for node in deleted),
    }


def in_section(n: int, rest: str = "") -> str:
    """XPath of the nth section, plus a suffix."""
    return f"{BODY}/hl7:component[{n}]/hl7:section[1]{rest}"


# ---------------------------------------------------------------------------
# Body collapse
# ---------------------------------------------------------------------------


def test_regenerated_section_id_does_not_collapse_body():
    """One section's <id> changes; an unrelated section gains an entry.

    Today the body's key is its sections' ids, so it collapses into one
    ADDED + one DELETED /ClinicalDocument/component and the new entry is lost.
    """
    before = document(
        section(PLAN_OF_TREATMENT, section_id="sec-plan", body=entry("obs-1")),
        section(ENCOUNTERS, section_id="sec-enc"),
        section(PROBLEMS, section_id="sec-prob"),
    )
    after = document(
        section(
            PLAN_OF_TREATMENT,
            section_id="sec-plan",
            body=entry("obs-1") + entry("obs-2"),
        ),
        section(ENCOUNTERS, section_id="sec-enc-REGENERATED"),
        section(PROBLEMS, section_id="sec-prob"),
    )

    assert diff(before, after) == {
        "added": [in_section(1, "/hl7:entry[2]"), in_section(2, "/hl7:id[1]")],
        "updated": [],
        "deleted": [in_section(2, "/hl7:id[1]")],
    }


def test_sections_pair_on_template_ids_when_every_section_id_is_regenerated():
    """All section ids change and the sections are reordered."""
    before = document(
        section(PLAN_OF_TREATMENT, section_id="a1", body=entry("obs-1")),
        section(ENCOUNTERS, section_id="b1"),
    )
    after = document(
        section(ENCOUNTERS, section_id="b2"),
        section(PLAN_OF_TREATMENT, section_id="a2", body=entry("obs-1", "9999-9")),
    )

    result = diff(before, after)

    # The changed code is found inside Plan of Treatment (now the 2nd section),
    # which means the two Plan of Treatment sections were paired.
    assert in_section(2, "/hl7:entry[1]/hl7:observation[1]/hl7:code[1]") in (
        result["updated"] + result["added"]
    )
    assert f"{BODY}/hl7:component[1]" not in result["added"]
    assert "/hl7:ClinicalDocument[1]/hl7:component[1]" not in result["added"]


def test_sections_pair_on_loinc_when_template_ids_are_replaced():
    """No section ids, and one section's templateId is swapped for another root.

    With no section ids the body has no key and pairs by tag, but the Results
    section's key is its templateIds. A replaced (not added) templateId breaks
    today's subset fallback, so the section is DELETED + ADDED and its new
    entry is lost. LOINC is fixed by the template, so it still pairs them.
    """
    before = document(
        section(RESULTS, template_roots=("1.1-results-root",), body=entry("obs-1")),
        section(PROBLEMS),
    )
    after = document(
        section(
            RESULTS,
            template_roots=("3.1.1-results-root",),
            body=entry("obs-1") + entry("obs-2"),
        ),
        section(PROBLEMS),
    )

    assert diff(before, after) == {
        "added": [in_section(1, "/hl7:entry[2]"), in_section(1, "/hl7:templateId[1]")],
        "updated": [],
        "deleted": [in_section(1, "/hl7:templateId[1]")],
    }


def test_nested_sections_pair_within_their_parent():
    """A nested section's id changes. Today the body key includes nested ids."""

    def with_child(child_id: str, child_body: str) -> str:
        return section(
            PROBLEMS,
            section_id="parent",
            body=f"""
            <component>
              <section>
                <templateId root="child-template"/>
                <id root="{child_id}"/>
                <code code="10164-2" codeSystem="{LOINC}"/>
                {child_body}
              </section>
            </component>""",
        )

    before = document(with_child("child-1", entry("obs-1")))
    after = document(with_child("child-REGENERATED", entry("obs-1") + entry("obs-2")))

    nested = in_section(1, "/hl7:component[1]/hl7:section[1]")
    assert diff(before, after) == {
        "added": [f"{nested}/hl7:entry[2]", f"{nested}/hl7:id[1]"],
        "updated": [],
        "deleted": [f"{nested}/hl7:id[1]"],
    }


def test_sections_do_not_pair_on_null_flavored_ids():
    """Problems and Results each carry an unknown id under the same root, in different versions.

    An unknown id isn't an identity, so each section pairs with its own kind; only the id moves.
    """

    before = document(
        section(PROBLEMS, section_id="sec-results", section_id_null_flavor="UNK"),
        section(RESULTS),
    )
    after = document(
        section(PROBLEMS),
        section(RESULTS, section_id="sec-results", section_id_null_flavor="UNK"),
    )

    assert diff(before, after) == {
        "added": [in_section(2, "/hl7:id[1]")],
        "updated": [],
        "deleted": [in_section(1, "/hl7:id[1]")],
    }


# ---------------------------------------------------------------------------
# Added and ambiguous sections
# ---------------------------------------------------------------------------


def test_section_with_key_on_one_side_only_is_added():
    """Guard: a new section is still one ADDED section wrapper."""
    before = document(section(PROBLEMS, section_id="sec-prob"))
    after = document(
        section(PROBLEMS, section_id="sec-prob"),
        section(RESULTS, section_id="sec-results", body=entry("obs-1")),
    )

    assert diff(before, after) == {
        "added": [f"{BODY}/hl7:component[2]"],
        "updated": [],
        "deleted": [],
    }


@pending_168
def test_ambiguous_sections_are_not_reported_as_added_wrappers():
    """Two sections share a key (same templateId set and LOINC, no ids).

    One gains an entry. Only that entry should be reported, not the whole
    section as DELETED + ADDED.
    """
    before = document(
        section(ENCOUNTERS, body=entry("obs-1")),
        section(ENCOUNTERS, body=entry("obs-2")),
    )
    after = document(
        section(ENCOUNTERS, body=entry("obs-1")),
        section(ENCOUNTERS, body=entry("obs-2") + entry("obs-3")),
    )

    assert diff(before, after) == {
        "added": [in_section(2, "/hl7:entry[2]")],
        "updated": [],
        "deleted": [],
    }


# ---------------------------------------------------------------------------
# Header pseudo-sections
# ---------------------------------------------------------------------------

PATIENT_ROLE = "/hl7:ClinicalDocument[1]/hl7:recordTarget[1]/hl7:patientRole[1]"
ENCOUNTER = "/hl7:ClinicalDocument[1]/hl7:componentOf[1]/hl7:encompassingEncounter[1]"


def test_patient_pairs_when_every_patient_id_changes():
    """All patient ids change and the birth time changes.

    Today patientRole is keyed on its ids, so it collapses and the birth time
    change (a baseline header rule) is never seen as an update.
    """
    sections = section(PROBLEMS, section_id="sec-prob")
    before = document(sections, header=patient(("mrn-1",), "19800101") + encounter())
    after = document(sections, header=patient(("mrn-NEW",), "19800102") + encounter())

    result = diff(before, after)

    assert f"{PATIENT_ROLE}/hl7:patient[1]/hl7:birthTime[1]" in result["updated"]
    assert PATIENT_ROLE not in result["added"]
    assert PATIENT_ROLE not in result["deleted"]


def test_encounter_pairs_when_encounter_id_changes():
    """Only the encounter id changes; the end time does not.

    Today the encounter collapses, and because the end-time rule is checked
    against everything inside an ADDED element, did-encounter-closeTime fires
    without the end time changing.
    """
    sections = section(PROBLEMS, section_id="sec-prob")
    before = document(sections, header=patient() + encounter("enc-1"))
    after = document(sections, header=patient() + encounter("enc-2"))

    assert diff(before, after) == {
        "added": [f"{ENCOUNTER}/hl7:id[1]"],
        "updated": [],
        "deleted": [f"{ENCOUNTER}/hl7:id[1]"],
    }


def test_patient_with_stable_ids_reports_birth_time_update():
    """Guard: today's header behavior where ids are stable must not change."""
    sections = section(PROBLEMS, section_id="sec-prob")
    before = document(sections, header=patient(birth_time="19800101") + encounter())
    after = document(sections, header=patient(birth_time="19800102") + encounter())

    assert diff(before, after) == {
        "added": [],
        "updated": [f"{PATIENT_ROLE}/hl7:patient[1]/hl7:birthTime[1]"],
        "deleted": [],
    }


# ---------------------------------------------------------------------------
# Real fixture: the collapse experiment from assets/example
# ---------------------------------------------------------------------------

FOLLOW_UP_VISIT = in_section(1, "/hl7:entry[7]")

SECTION_IDS = {
    "Plan of Treatment": "sec-plan-of-treatment",
    "Encounters": "sec-encounters",
    "History of Present Illness": "sec-hpi",
    "Medications Administered": "sec-meds-administered",
    "MEDICATIONS": "sec-medications",
}


def load_example(version: int) -> etree._Element:
    parser = etree.XMLParser(remove_blank_text=True)
    return etree.parse(EXAMPLE_DIR / f"{version}_eICR.xml", parser).getroot()


def add_section_ids(root: etree._Element, ids_by_title: dict[str, str]) -> None:
    """Insert <id root=...> before <code> in each top-level section named by title.

    Five sections only: today's matcher drops the section-id key above 12
    distinct ids, which would hide the collapse.
    """
    ns = {"hl7": HL7_NAMESPACE}
    for title, root_value in ids_by_title.items():
        (found,) = root.xpath(
            "hl7:component/hl7:structuredBody/hl7:component/hl7:section"
            "[hl7:title=$title]",
            namespaces=ns,
            title=title,
        )
        found.find("hl7:code", ns).addprevious(
            etree.Element(f"{{{HL7_NAMESPACE}}}id", root=root_value)
        )


def test_example_v2_to_v3_with_one_regenerated_section_id_still_finds_follow_up_visit():
    """The collapse experiment: Encounters' id changes, nothing else does."""
    before, after = load_example(2), load_example(3)
    add_section_ids(before, SECTION_IDS)
    add_section_ids(after, {**SECTION_IDS, "Encounters": "sec-encounters-REGENERATED"})

    result = diff(before, after)

    assert "/hl7:ClinicalDocument[1]/hl7:component[1]" not in result["added"]
    assert "/hl7:ClinicalDocument[1]/hl7:component[1]" not in result["deleted"]
    assert FOLLOW_UP_VISIT in result["added"]
