"""The owner's reference export of two positions in two wells, read against ``decode`` and ``encode`` (m3 §14, #973).

``tests/data/nis/nis-elements-6.20-multipoints-2wells-2positions.xml`` is the list NIS-Elements 6.20
wrote on the Ti2-E on 2026-12-11 for two positions taken in two different wells, with PFS on: 2100
bytes, ``bIncludeZ`` false, ``bPFSEnabled`` true, empty names, and a ``dZPosition`` that still holds
each position's Z under the false flag. The expected values are written here from the file's own text,
never taken from ``encode`` (FM-124); the doubles are the file's, not their shortest decimal
(``4092.600000000000364`` is the double ``4092.6000000000004``, not ``4092.6``).

These tests describe the reference, so they pass on the code that was there before #973: what changed
with it is the plugin's ``pfs-offset`` list, whose comparison with this file is
``tests/test_nis_export_demo.py``.
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from smc.plugins.nis_export.format import NisPosition, decode, encode

REFERENCE_PATH = (
    Path(__file__).parents[1]
    / "data"
    / "nis"
    / "nis-elements-6.20-multipoints-2wells-2positions.xml"
)
REFERENCE_SHA256 = "8b1cc425da81f67d89935d57b0d5c823889fbd3d435f307e743685fe64fd8f29"

#: The two positions as the file says them: no name, no Z (the flag is false), an offset each.
FIRST = NisPosition("", 11637.0, -15869.0, None, 17637.0)
SECOND = NisPosition("", 25898.5, -13610.300000000001, None, 17626.0)

#: The Z the file keeps under its false ``bIncludeZ``, and what ``encode`` writes there instead.
Z_FIRST = 'dZPosition runtype="double" value="4092.600000000000364"'
Z_SECOND = 'dZPosition runtype="double" value="4091.199999999999818"'
Z_ZERO = 'dZPosition runtype="double" value="0.000000000000000"'

#: What every ``value`` of the file may be: a flag, a number with fifteen decimals, or nothing.
ALLOWED_VALUE = re.compile(r"true|false|-?\d+\.\d{15}|")

HEAD_TAGS = ["variant", "no_name", "bIncludeZ", "bPFSEnabled"]
POINT_LEAVES = [
    "bChecked",
    "strName",
    "dXPosition",
    "dYPosition",
    "dZPosition",
    "dPFSOffset",
    "baUserData",
]


def _reference() -> bytes:
    return REFERENCE_PATH.read_bytes()


def _text() -> str:
    return _reference().decode("utf-16")


def _tags(data: bytes) -> list[str]:
    """Every element's tag, in document order."""
    return [element.tag for element in ET.fromstring(data).iter()]


def test_the_reference_is_the_nis_export_byte_for_byte() -> None:
    # FM-158: a text hook or a checkout that rewrites it fails here, by name.
    data = _reference()

    assert len(data) == 2100
    assert data.startswith(b"\xff\xfe<\x00")
    assert hashlib.sha256(data).hexdigest() == REFERENCE_SHA256
    text = _text()
    assert "\n" not in text
    assert "\r" not in text


def test_every_value_of_the_reference_is_a_flag_a_number_or_empty() -> None:
    """FM-50: the repository is public, so the file must hold nothing but coordinates."""
    root = ET.fromstring(_reference())
    leaves = [element for element in root.iter() if "value" in element.attrib]

    # 2 flags and 2 points of 7 leaves: the walk saw the whole file, not a part of it.
    assert len(leaves) == 2 + 2 * 7
    for leaf in leaves:
        assert ALLOWED_VALUE.fullmatch(leaf.attrib["value"]), (
            f"{leaf.tag}: {leaf.attrib['value']!r}"
        )
        assert sorted(leaf.attrib) == ["runtype", "value"]
    names = [leaf.attrib["value"] for leaf in leaves if leaf.tag == "strName"]
    user_data = [leaf.attrib["value"] for leaf in leaves if leaf.tag == "baUserData"]
    assert names == ["", ""]
    assert user_data == ["", ""]
    # No text and no attribute outside the leaves: nothing else could carry a path or a user.
    for element in root.iter():
        assert (element.text or "").strip() == ""
        assert (element.tail or "").strip() == ""
        if "value" not in element.attrib:
            expected = ["version"] if element is root else ["runtype"]
            assert sorted(element.attrib) == expected, element.tag
    assert root.attrib == {"version": "1.0"}
    # ElementTree drops a comment and a processing instruction, so they are looked for in the
    # text: the declaration is the only `<?` and there is no comment, doctype or CDATA.
    text = _text()
    assert text.count("<?") == 1
    assert text.startswith('<?xml version="1.0" encoding="UTF-16"?>')
    for markup in ("<!--", "<!DOCTYPE", "<![CDATA["):
        assert markup not in text


def test_the_reference_decodes_to_two_positions_with_an_offset_and_no_z() -> None:
    # bIncludeZ is false: the Z the file holds is not read back, and the offsets are (bPFSEnabled).
    assert decode(_reference()) == (FIRST, SECOND)


def test_the_reference_has_no_element_for_a_well_or_a_group() -> None:
    expected = [
        *HEAD_TAGS,
        "Point00000",
        *POINT_LEAVES,
        "Point00001",
        *POINT_LEAVES,
    ]

    assert _tags(_reference()) == expected
    # And `encode` writes the same elements for two positions: the structure needs no change.
    assert _tags(encode([FIRST, SECOND])) == expected


def test_encode_writes_the_reference_but_for_the_two_z_values_it_writes_as_zero() -> (
    None
):
    reference = _text()
    # So that the replacement below is not vacuous (FM-43): each Z is once in the file.
    assert reference.count(Z_FIRST) == 1
    assert reference.count(Z_SECOND) == 1
    expected = reference.replace(Z_FIRST, Z_ZERO).replace(Z_SECOND, Z_ZERO)
    assert expected.count(Z_ZERO) == 2

    written = encode([FIRST, SECOND]).decode("utf-16")

    assert written == expected
