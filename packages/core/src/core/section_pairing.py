from collections.abc import Iterator

from lxml import etree
from lxml.etree import _Element

from core.cda.tags import (
    CLINICAL_DOCUMENT_TAG,
    COMPONENT_OF_TAG,
    COMPONENT_TAG,
    ENCOMPASSING_ENCOUNTER_TAG,
    PATIENT_ROLE_TAG,
    RECORD_TARGET_TAG,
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

    yield from match_children_ignore_order(
        unmatched_before_sibling_elements, unmatched_after_sibling_elements
    )
