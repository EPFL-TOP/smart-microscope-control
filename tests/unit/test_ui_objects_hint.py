"""What the page says of a selector that reads the objects of a detector: its table, its hint and its labels (#931).

The guide stays pure and does not import the algorithms, so ``SELECTOR_OBJECTS`` is a copy of
the detector's name and class; these tests pin the copy to the code, and the texts to what
``route`` parses. The page's use of them is ``test_plate_page_objects_view.py``.
"""

from __future__ import annotations

import pytest

from smc.plugins.params import parse_params
from smc.plugins.route.plugin import RouteParams
from smc.selection.dark_objects import DETECTOR, OBJECT_LABEL
from smc.selection.registry import selector_names
from smc.ui.guide import (
    OBJECTS_HINT,
    SELECTOR_OBJECTS,
    objects_hint,
    objects_labels,
)


def test_the_selectors_that_read_dark_objects_name_the_code_s_detector_and_class() -> (
    None
):
    assert SELECTOR_OBJECTS == {"low-mag-survey": (DETECTOR, OBJECT_LABEL)}
    # A name the registry does not hold would give a hint for a selector nobody can choose.
    assert "low-mag-survey" in selector_names()


@pytest.mark.parametrize("detector", ["", "model", "blobs"])
def test_the_hint_names_the_detector_when_the_selector_reads_it_and_the_detector_is_not_chosen(
    detector: str,
) -> None:
    text = objects_hint("low-mag-survey", detector)
    assert text == (
        "The route selects with low-mag-survey, which reads the objects that the "
        "detector dark-objects finds: set detector to dark-objects here before "
        "counting the cells."
    )
    assert text == OBJECTS_HINT.format(selector="low-mag-survey", detector=DETECTOR)


@pytest.mark.parametrize(
    ("selector", "detector"),
    [
        ("low-mag-survey", "dark-objects"),
        ("", ""),
        ("", "dark-objects"),
        ("most-cells", "blobs"),
        ("an-unknown-selector", ""),
    ],
)
def test_the_hint_is_empty_when_the_detector_is_chosen_or_the_selector_reads_none(
    selector: str, detector: str
) -> None:
    assert objects_hint(selector, detector) == ""


def test_the_hint_is_plain_text_whatever_the_names_hold() -> None:
    # A name from outside is never put in the text: only a key of the table is formatted.
    hostile = '<img src=x onerror="alert(1)">'
    assert objects_hint(hostile, hostile) == ""
    assert "<" not in objects_hint("low-mag-survey", hostile)


def test_the_labels_a_selector_reads_are_the_json_route_parses() -> None:
    text = objects_labels("low-mag-survey")
    assert text == '["dark-object"]'
    assert parse_params(RouteParams, [f"labels={text}"]).labels == (OBJECT_LABEL,)
    # A selector that reads no detector's objects has none to fill.
    assert objects_labels("most-cells") == ""
    assert objects_labels("") == ""
