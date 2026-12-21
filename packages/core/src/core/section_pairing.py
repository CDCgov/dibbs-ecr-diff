from collections.abc import Callable, Hashable, Iterator

from lxml import etree
from lxml.etree import _Element

from core.cda.tags import (
    CLINICAL_DOCUMENT_TAG,
    CODE_TAG,
    COMPONENT_OF_TAG,
    COMPONENT_TAG,
    ENCOMPASSING_ENCOUNTER_TAG,
    PATIENT_ROLE_TAG,
    RECORD_TARGET_TAG,
    SECTION_TAG,
    STRUCTURED_BODY_TAG,
)
from core.matching import match_children_ignore_order

SINGLE_UNIT_CHILDREN = {
    (CLINICAL_DOCUMENT_TAG, COMPONENT_TAG),
    (CLINICAL_DOCUMENT_TAG, RECORD_TARGET_TAG),
    (CLINICAL_DOCUMENT_TAG, COMPONENT_OF_TAG),
    (RECORD_TARGET_TAG, PATIENT_ROLE_TAG),
    (COMPONENT_OF_TAG, ENCOMPASSING_ENCOUNTER_TAG),
    (COMPONENT_TAG, STRUCTURED_BODY_TAG),
}


def pair_children(
    unmatched_before_sibling_elements: list[etree._Element],
    unmatched_after_sibling_elements: list[etree._Element],
    parent: _Element,
    child_tag: str,
) -> Iterator[tuple[etree._Element | None, etree._Element | None]]:
    """Pair same-tag siblings.

    Children that are always single units pair directly without matching, others go to
    the matcher.
    """
    if (
        (parent.tag, child_tag) in SINGLE_UNIT_CHILDREN
        and len(unmatched_before_sibling_elements) == 1
        and len(unmatched_after_sibling_elements) == 1
    ):
        yield unmatched_before_sibling_elements[0], unmatched_after_sibling_elements[0]
        return

    if child_tag == COMPONENT_TAG and parent.tag in {STRUCTURED_BODY_TAG, SECTION_TAG}:
        yield from pair_section_components(
            unmatched_before_sibling_elements, unmatched_after_sibling_elements
        )
        return

    yield from match_children_ignore_order(
        unmatched_before_sibling_elements, unmatched_after_sibling_elements
    )


def pair_section_components(
    before_components: list[etree._Element],
    after_components: list[etree._Element],
) -> Iterator[tuple[etree._Element | None, etree._Element | None]]:
    """Pair section components."""
    keyed_before_components = find_single_section_keyed_components(
        before_components, get_section_code_key
    )
    keyed_after_components = find_single_section_keyed_components(
        after_components, get_section_code_key
    )

    paired_before = []
    paired_after = []
    for key, keyed_before_component in keyed_before_components.items():
        if key in keyed_after_components:
            paired_before.append(keyed_before_component)
            paired_after.append(keyed_after_components[key])
            yield keyed_before_component, keyed_after_components[key]

    unpaired_before_section = [c for c in before_components if c not in paired_before]
    unpaired_after_section = [c for c in after_components if c not in paired_after]

    yield from match_children_ignore_order(
        unpaired_before_section, unpaired_after_section
    )


def get_section_code_key(
    element: _Element,
) -> tuple[str, str] | None:
    """Get section code system and code."""
    section = element.find(SECTION_TAG)
    if section is None:
        return None
    section_code = section.find(CODE_TAG)
    if section_code is None:
        return None
    code = section_code.get("code")
    if code is None:
        return None
    code_system = section_code.get("codeSystem")
    if code_system is None:
        return None
    return code_system, code


def find_single_section_keyed_components(
    components: list[etree._Element],
    key_function: Callable[[_Element], Hashable | None],
) -> dict[Hashable, _Element]:
    """Map each key that occurs exactly once among components to its component."""
    section_keyed_components = []
    for component in components:
        section_key_component = key_function(component), component
        if section_key_component[0] is not None:
            section_keyed_components.append(section_key_component)

    keys = [key for key, component in section_keyed_components]
    single_section_keyed_components = {
        k: v for k, v in section_keyed_components if keys.count(k) == 1
    }

    return single_section_keyed_components
