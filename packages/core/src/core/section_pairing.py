from collections.abc import Iterator

from lxml import etree
from lxml.etree import _Element

from core.cda.tags import CLINICAL_DOCUMENT_TAG, COMPONENT_TAG
from core.matching import match_children_ignore_order


def pair_children(
    unmatched_before_sibling_elements: list[etree._Element],
    unmatched_after_sibling_elements: list[etree._Element],
    parent: _Element,
    child_tag: str,
) -> Iterator[tuple[etree._Element | None, etree._Element | None]]:
    """Doc string."""
    if (
        child_tag == COMPONENT_TAG
        and parent.tag == CLINICAL_DOCUMENT_TAG
        and len(unmatched_before_sibling_elements) == 1
        and len(unmatched_after_sibling_elements) == 1
    ):
        yield unmatched_before_sibling_elements[0], unmatched_after_sibling_elements[0]
        return

    yield from match_children_ignore_order(
        unmatched_before_sibling_elements, unmatched_after_sibling_elements
    )
