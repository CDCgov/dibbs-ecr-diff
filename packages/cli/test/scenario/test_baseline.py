import pytest
from cli.main import run_diff
from core.configurations import load_configuration
from core.models import ChangeType, DiffingOptions
from lxml import etree

from e2e.helpers import FIXTURE_DIR, Pair
from packages.cli.src.cli.main import DEFAULT_CONFIGURATION_FILE


@pytest.mark.parametrize(
    ("setting", "expect_entry_authors"), [("true", True), ("false", False)]
)
def test_baseline_refined_pairs_produce_expected_changes(
    monkeypatch: pytest.MonkeyPatch, setting: str, expect_entry_authors: bool
):
    monkeypatch.setenv("DID_ENTRY_AUTHORS_ENABLED", setting)
    file_1 = (Pair(eicr=f"{FIXTURE_DIR}/1_eICR.xml", rr=f"{FIXTURE_DIR}/1_RR.xml"),)
    file_2 = (Pair(eicr=f"{FIXTURE_DIR}/2_eICR.xml", rr=f"{FIXTURE_DIR}/2_RR.xml"),)
    file_3 = (Pair(eicr=f"{FIXTURE_DIR}/3_eICR.xml", rr=f"{FIXTURE_DIR}/3_RR.xml"),)
    file_4 = (Pair(eicr=f"{FIXTURE_DIR}/4_eICR.xml", rr=f"{FIXTURE_DIR}/4_RR.xml"),)

    default_config = load_configuration(DEFAULT_CONFIGURATION_FILE)
    file_1_vs_file_2 = DiffingOptions(
        file1=file_1[0].eicr,
        file2=file_2[0].eicr,
    )
    parser = etree.XMLParser(remove_blank_text=True, huge_tree=True)
    ns: dict[str, str] = {"hl7": "urn:hl7-org:v3"}
    body_authors_xpath = (
        "./hl7:component/hl7:structuredBody//hl7:author["
        "hl7:assignedAuthor/hl7:assignedAuthoringDevice/"
        "hl7:softwareName[@code='document-differencing']]"
    )

    v1_vs_v2 = run_diff(opts=file_1_vs_file_2, config=default_config)
    assert (
        bool(v1_vs_v2.eicr_root.xpath(body_authors_xpath, namespaces=ns))
        is expect_entry_authors
    )
    assert len(v1_vs_v2.diff_output.changes) == 1
    change_v1_vs_v2 = v1_vs_v2.diff_output.changes[0]
    assert change_v1_vs_v2.changeType == ChangeType.UPDATED
    assert change_v1_vs_v2.isActionable

    file_1_tree = etree.parse(file_1[0].eicr, parser=parser)
    file_2_tree = etree.parse(file_2[0].eicr, parser=parser)

    original_nodes = file_1_tree.xpath(change_v1_vs_v2.xpath, namespaces=ns)
    update_nodes = file_2_tree.xpath(change_v1_vs_v2.xpath, namespaces=ns)
    # value of the the family name in the author node Nightingale --> Nightingale (UPDATE)
    assert original_nodes[0].text == "Nightingale"
    assert update_nodes[0].text == "Nightingale (UPDATE)"

    file_2_vs_file_3 = DiffingOptions(
        file1=file_2[0].eicr,
        file2=file_3[0].eicr,
    )
    v2_vs_v3 = run_diff(opts=file_2_vs_file_3, config=default_config)
    assert (
        bool(v2_vs_v3.eicr_root.xpath(body_authors_xpath, namespaces=ns))
        is expect_entry_authors
    )
    assert len(v2_vs_v3.diff_output.changes) == 1
    change_v2_vs_v3 = v2_vs_v3.diff_output.changes[0]

    assert change_v2_vs_v3.changeType == ChangeType.ADDED
    assert change_v2_vs_v3.isActionable
    # an extra entry representing a followup visit
    file_3_tree = etree.parse(file_3[0].eicr, parser=parser)

    # use the expected change XPath to scope to the relevant node
    update_nodes = file_3_tree.xpath(change_v2_vs_v3.xpath, namespaces=ns)

    # spot check some expected values
    encounter = update_nodes[0].find("hl7:encounter", ns)
    assert encounter is not None

    template_root = next(
        el.get("root") for el in encounter.findall("hl7:templateId", ns)
    )
    id_root = next(el.get("root") for el in encounter.findall("hl7:id", ns))
    code_el = encounter.find("hl7:code", ns)
    status_el = encounter.find("hl7:statusCode", ns)

    assert template_root == "2.16.840.1.113883.10.20.22.4.40"  # Planned Encounter
    assert id_root == "5a784260-6856-4f38-9638-80c751aff2fb"
    assert code_el is not None and (
        code_el.get("code") == "270427003"
    )  # Provider-initiated encounter (procedure)
    assert code_el.get("codeSystem") == "2.16.840.1.113883.6.96"  # SNOMED
    assert status_el is not None and status_el.get("code") == "active"

    file_3_vs_file_4 = DiffingOptions(
        file1=file_3[0].eicr,
        file2=file_4[0].eicr,
    )
    # should have no changes
    v3_vs_v4 = run_diff(opts=file_3_vs_file_4, config=default_config)
    assert len(v3_vs_v4.diff_output.changes) == 0
    assert not v3_vs_v4.eicr_root.xpath(body_authors_xpath, namespaces=ns)
