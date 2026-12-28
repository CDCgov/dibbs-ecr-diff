"""Pair before to after siblings with section-aware rules.

Pairing rules, in order:

1. Single units. The body (component/structuredBody), the patient
(recordTarget/patientRole), and the encounter (componentOf/
encompassingEncounter) appear once per document, so they pair directly when
there is exactly one on each side. Additionally matching a single section
wrapper <component> should match the single section within that.

2. Sections, at any depth, pair by a cascade of keys: section id, then the set
of templateId roots, then the section code (LOINC). The key pairs only when it
is unique on both sides, and each round sees only what earlier rounds left.

3. Everything else, and any section the cascade could not pair, goes to
today's matcher.

"""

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

# Body and header parent-child tags that appear exactly once per document
SINGLE_UNIT_CHILDREN = {
    (CLINICAL_DOCUMENT_TAG, COMPONENT_TAG),
    (CLINICAL_DOCUMENT_TAG, RECORD_TARGET_TAG),
    (CLINICAL_DOCUMENT_TAG, COMPONENT_OF_TAG),
    (RECORD_TARGET_TAG, PATIENT_ROLE_TAG),
    (COMPONENT_OF_TAG, ENCOMPASSING_ENCOUNTER_TAG),
    (COMPONENT_TAG, STRUCTURED_BODY_TAG),
    (COMPONENT_TAG, SECTION_TAG),
}


def pair_children(
    unmatched_before_sibling_elements: list[etree._Element],
    unmatched_after_sibling_elements: list[etree._Element],
    parent: _Element,
    child_tag: str,
) -> Iterator[tuple[etree._Element | None, etree._Element | None]]:
    """Pair elements w/ context: matches elements using known contexts.

    1. Pair single unit siblings: The set of SINGLE_UNIT_CHILDREN tuples lists those
    parent-child tag combinations that should be unique within a document.

    2. Pair identified sections: Match sections by cascading identifier:
    id, templateId, code

    3. Those elements that cannot be matched continue to generic matching
    """
    # Pair single unit siblings
    if (
        (parent.tag, child_tag) in SINGLE_UNIT_CHILDREN
        and len(unmatched_before_sibling_elements) == 1
        and len(unmatched_after_sibling_elements) == 1
    ):
        yield unmatched_before_sibling_elements[0], unmatched_after_sibling_elements[0]
        return

    # Pair identified sections
    if child_tag == COMPONENT_TAG and parent.tag in {STRUCTURED_BODY_TAG, SECTION_TAG}:
        yield from pair_section_components(
            unmatched_before_sibling_elements, unmatched_after_sibling_elements
        )
        return

    # Generic matcher
    yield from match_children_ignore_order(
        unmatched_before_sibling_elements, unmatched_after_sibling_elements
    )


def pair_section_components(
    before_components: list[etree._Element],
    after_components: list[etree._Element],
) -> Iterator[tuple[etree._Element | None, etree._Element | None]]:
    """Pair section components based on identifier.

    Loop through the identifier key functions (get_section_id_key,
    get_section_template_key,get_section_code_key) to find viable keys. Keys are
    compared between before and after components with keys only pairing when it's
    unique on both sides.

    Each subsequent loop only reviews those sections not matched by earlier rounds.
    This ensures sections cannot match to multiple other sections
    """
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
    """Return the section's code as (codeSystem, code), or None if it has none.

    The code (LOINC) is the last resort. A section with no id or templateId still pairs on it.
    """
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
    """Return the set of templateId roots the section asserts, or None if it has none.

    Roots only: an extension is the template's version, which changes when a sender
    upgrades without the section changing. A set, because the order of templateIds
    does not matter. Only the section's own templateIds count, not its entries'.
    """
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
    """Return the tuple of the section ID (root & extension) or None for none or nullFlavor.

    A nullFlavor id is "unknown", not an identity. Two unknowns could wrongly pair
    different sections.
    """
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
