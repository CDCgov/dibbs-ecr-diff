from collections.abc import Callable, Hashable, Iterator

from lxml import etree
from lxml.etree import _Element

from core.cda.tags import (
    CLINICAL_DOCUMENT_TAG,
    CODE_TAG,
    COMPONENT_OF_TAG,
    COMPONENT_TAG,
    ENCOMPASSING_ENCOUNTER_TAG,
    ID_TAG,
    PATIENT_ROLE_TAG,
    RECORD_TARGET_TAG,
    SECTION_TAG,
    STRUCTURED_BODY_TAG,
    TEMPLATE_ID_TAG,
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
    unpaired_before = list(before_components)
    unpaired_after = list(after_components)

    for key_function in [
        get_section_id_key,
        get_section_template_key,
        get_section_code_key,
    ]:
        keyed_before_components = find_single_section_keyed_components(
            unpaired_before, key_function
        )
        keyed_after_components = find_single_section_keyed_components(
            unpaired_after, key_function
        )

        paired_before = []
        paired_after = []
        for key, keyed_before_component in keyed_before_components.items():
            if key in keyed_after_components:
                paired_before.append(keyed_before_component)
                paired_after.append(keyed_after_components[key])
                yield keyed_before_component, keyed_after_components[key]

        unpaired_before = [c for c in unpaired_before if c not in paired_before]
        unpaired_after = [c for c in unpaired_after if c not in paired_after]

    yield from match_children_ignore_order(unpaired_before, unpaired_after)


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


def get_section_template_key(
    element: _Element,
) -> frozenset[str] | None:
    """Get section template IDs."""
    section = element.find(SECTION_TAG)
    if section is None:
        return None
    section_template_ids = section.findall(TEMPLATE_ID_TAG)

    roots_with_none = [template.get("root") for template in section_template_ids]
    roots = {root for root in roots_with_none if root is not None}

    if not roots:
        return None

    return frozenset(roots)


def get_section_id_key(
    element: _Element,
) -> tuple[str, str | None] | None:
    """Get section id."""
    section = element.find(SECTION_TAG)
    if section is None:
        return None
    section_id = section.find(ID_TAG)
    if section_id is None:
        return None
    null_flavor = section_id.get("nullFlavor")
    if null_flavor is not None:
        return None
    root = section_id.get("root")
    if root is None:
        return None
    extension = section_id.get("extension")

    return root, extension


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
