from core.constants import NAMESPACES, SDTC_NS
from core.paths import stable_xml_path, structural_xpath, xpath_with_predicates
from helpers import HL7_NAMESPACE, elem


def test_structural_xpath_locates_namespaced_element():
    root = elem(
        f"""
        <ClinicalDocument xmlns="{HL7_NAMESPACE}" xmlns:sdtc="{SDTC_NS}">
          <recordTarget>
            <patientRole>
              <patient>
                <name/>
                <name/>
                <sdtc:deceasedInd value="true"/>
              </patient>
            </patientRole>
          </recordTarget>
        </ClinicalDocument>
        """
    )
    second_name = root.xpath(
        ".//hl7:name[2]",
        namespaces=NAMESPACES,
    )[0]
    deceased_status = root.xpath(
        ".//sdtc:deceasedInd",
        namespaces=NAMESPACES,
    )[0]

    second_name_xpath = structural_xpath(second_name)
    deceased_status_xpath = structural_xpath(deceased_status)

    assert second_name_xpath.endswith("/hl7:name[2]")
    assert deceased_status_xpath.endswith("/sdtc:deceasedInd[1]")
    assert root.getroottree().xpath(
        second_name_xpath,
        namespaces=NAMESPACES,
    ) == [second_name]
    assert root.getroottree().xpath(
        deceased_status_xpath,
        namespaces=NAMESPACES,
    ) == [deceased_status]


def test_paths_include_all_direct_template_id_keys():
    root = elem(
        f"""
        <ClinicalDocument xmlns="{HL7_NAMESPACE}">
          <component>
            <observation classCode="OBS" moodCode="EVN">
              <templateId root="1"/>
              <templateId root="2" extension="b"/>
            </observation>
          </component>
        </ClinicalDocument>
        """
    )
    observation = root.xpath(
        ".//hl7:observation",
        namespaces={"hl7": HL7_NAMESPACE},
    )[0]

    xml_path = stable_xml_path(observation)
    x_path = xpath_with_predicates(observation)

    assert "observation[templates:root=1|root=2;extension=b]" in xml_path
    assert "hl7:templateId[@root='1' and (not(@extension) or @extension='')]" in x_path
    assert "hl7:templateId[@root='2' and @extension='b']" in x_path


def test_paths_include_direct_id_attribute_key():
    root = elem(
        f"""
        <ClinicalDocument xmlns="{HL7_NAMESPACE}">
          <component>
            <observation ID="target-observation"/>
          </component>
        </ClinicalDocument>
        """
    )
    observation = root.xpath(
        ".//hl7:observation",
        namespaces={"hl7": HL7_NAMESPACE},
    )[0]

    xml_path = stable_xml_path(observation)
    x_path = xpath_with_predicates(observation)

    assert "observation[attrs:ID=target-observation]" in xml_path
    assert "hl7:observation[@ID='target-observation']" in x_path


def test_paths_include_direct_code_element_key():
    root = elem(
        f"""
        <ClinicalDocument xmlns="{HL7_NAMESPACE}">
          <code code="55751-2" codeSystem="2.16.840.1.113883.6.1"/>
        </ClinicalDocument>
        """
    )
    code = root.xpath(
        "./hl7:code",
        namespaces={"hl7": HL7_NAMESPACE},
    )[0]

    xml_path = stable_xml_path(code)
    x_path = xpath_with_predicates(code)

    assert "code[code:code=55751-2;codeSystem=2.16.840.1.113883.6.1]" in xml_path
    assert "hl7:code[@code='55751-2' and @codeSystem='2.16.840.1.113883.6.1']" in x_path


def test_paths_include_direct_root_extension_key():
    root = elem(
        f"""
        <ClinicalDocument xmlns="{HL7_NAMESPACE}">
          <id root="document-id-root" extension="document-id-ext"/>
        </ClinicalDocument>
        """
    )
    document_id = root.xpath(
        "./hl7:id",
        namespaces={"hl7": HL7_NAMESPACE},
    )[0]

    xml_path = stable_xml_path(document_id)
    x_path = xpath_with_predicates(document_id)

    assert "id[id:root=document-id-root;extension=document-id-ext]" in xml_path
    assert "hl7:id[@root='document-id-root' and @extension='document-id-ext']" in x_path
