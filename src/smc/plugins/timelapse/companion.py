"""The OME companion of a time-lapse: XML text from the writer's records, pure (timelapse §2.8 D15).

A port of LiLiTTool's ``build_ome`` (``tracking_tools/ome_companion/companion.py``,
``zeiss`` branch), with the rules its tests pin and that Bio-Formats enforces:

* The file is named ``ome-tiff.companion.ome``: the ``.companion.ome`` suffix routes
  it to Bio-Formats' ``OMETiffReader``, the only reader that follows ``<TiffData><UUID
  FileName=...>``; the ``ome-tiff`` prefix is what ZEN's own TIFFs name.
* Inside ``<Image>``, ``<StageLabel>`` comes before ``<Pixels>``; inside ``<Pixels>``,
  ``Channel*`` then ``TiffData+`` (an ``xs:sequence``); no ``<Plane>`` element.
* Every ``<TiffData>`` has a ``<UUID>`` child with a real ``urn:uuid:`` (an absent or
  empty one makes Bio-Formats throw), and a ``FileName`` relative to the companion,
  with forward slashes (an absolute one is XSD-valid and fatal).
* A calibration is written only when known: no ``PhysicalSizeX`` without a pixel
  size, no ``PhysicalSizeZ`` for one plane, no ``TimeIncrement`` for one time point.
* Files of another shape split a position into several ``<Image>``: one ``<Pixels>``
  declares one size.

Two things differ, both decided in §2.8: the channels are in the plan's order (not
sorted), and **only complete time points are listed** (every channel's file of the
position written), so a visit cut short by a STOP leaves no hole that a reader would
fill with zeros. The text is built from the records the writer kept, never from
listing the folder: a stray file of a previous attempt is never indexed.
"""

from __future__ import annotations

import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

__all__ = [
    "COMPANION_NAME",
    "MICRON",
    "FileRecord",
    "build_ome",
    "images_of",
]

#: The only name Bio-Formats routes to the reader that follows the files.
COMPANION_NAME: Final = "ome-tiff.companion.ome"
#: U+00B5 MICRO SIGN, as OME's ``UnitsLength`` spells it: ``um`` is invalid there.
MICRON: Final = "µm"

_OME_NS = "http://www.openmicroscopy.org/Schemas/OME/2016-06"
_XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"

#: numpy's dtype name -> OME's ``PixelType``. A 64-bit type is refused, never narrowed.
_OME_TYPES: Final = {
    "int8": "int8",
    "int16": "int16",
    "int32": "int32",
    "uint8": "uint8",
    "uint16": "uint16",
    "uint32": "uint32",
    "float32": "float",
}

Vector3 = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class FileRecord:
    """One stack file the writer wrote: where it is and what it holds."""

    position: str
    t: int
    channel: str
    #: The file's name in its position's folder (``t0000_DAPI.tif``).
    name: str
    planes: int
    height: int
    width: int
    dtype: str

    @property
    def shape_key(self) -> tuple[int, int, int, str]:
        """Files share one ``<Image>`` only when these agree."""
        return (self.planes, self.height, self.width, self.dtype)


@dataclass
class Image:
    """One ``<Image>``: a position, or one shape of it."""

    position: str
    label: str
    records: list[FileRecord] = field(default_factory=list)


def images_of(
    records: Sequence[FileRecord], position: str, channels: Sequence[str]
) -> list[Image]:
    """``position``'s images, of its complete time points only (D15), split by shape.

    A time point is complete when every channel of ``channels`` has a file of the
    position. The largest group comes first, then the deepest, as LiLiTTool orders
    them, so that the real series is ``Image:0``.
    """
    mine = [r for r in records if r.position == position]
    by_t: dict[int, set[str]] = {}
    for record in mine:
        by_t.setdefault(record.t, set()).add(record.channel)
    complete = {t for t, seen in by_t.items() if seen.issuperset(channels)}
    kept = [r for r in mine if r.t in complete and r.channel in channels]
    by_shape: dict[tuple[int, int, int, str], list[FileRecord]] = {}
    for record in kept:
        by_shape.setdefault(record.shape_key, []).append(record)
    ordered = sorted(by_shape.values(), key=lambda g: (-len(g), -g[0].planes))
    return [
        Image(
            position=position,
            label=position if len(ordered) == 1 else f"{position} #{i}",
            records=group,
        )
        for i, group in enumerate(ordered)
    ]


def _ome_type(dtype: str) -> str:
    try:
        return _OME_TYPES[dtype]
    except KeyError:
        raise ValueError(
            f"OME has no pixel type smc writes for dtype {dtype!r}"
        ) from None


def _sub(parent: ET.Element, tag: str, **attrs: object) -> ET.Element:
    """A child element whose attributes that are ``None`` are left out."""
    return ET.SubElement(
        parent,
        f"{{{_OME_NS}}}{tag}",
        {key: _text(value) for key, value in attrs.items() if value is not None},
    )


def _text(value: object) -> str:
    # A float as Python writes it (``60.0``, ``0.65``): exact and short.
    return repr(value) if isinstance(value, float) else str(value)


def build_ome(
    images: Sequence[Image],
    *,
    channels: Sequence[str],
    prefix: Callable[[Image], str],
    baselines_um: Mapping[str, Vector3],
    pixel_size_um: float | None,
    z_step_um: float,
    interval_s: float,
    creator: str,
) -> str:
    """The companion's text for ``images``; ``prefix`` gives each image's folder relative to the companion.

    Raises:
        ValueError: No image (a companion with none crashes Bio-Formats); or a
            dtype OME has no type for.
    """
    if not images:
        raise ValueError("a companion with no image is not written")
    ET.register_namespace("", _OME_NS)
    ET.register_namespace("xsi", _XSI_NS)
    root = ET.Element(
        f"{{{_OME_NS}}}OME",
        {
            f"{{{_XSI_NS}}}schemaLocation": f"{_OME_NS} {_OME_NS}/ome.xsd",
            "UUID": f"urn:uuid:{uuid.uuid4()}",
            "Creator": creator,
        },
    )
    for index, image in enumerate(images):
        first = image.records[0]
        times = sorted({r.t for r in image.records})
        present = {r.channel for r in image.records}
        mine = [c for c in channels if c in present]
        element = _sub(root, "Image", ID=f"Image:{index}", Name=image.label)
        baseline = baselines_um.get(image.position)
        if baseline is not None:
            # Before <Pixels>: the schema's sequence.
            x_um, y_um, z_um = baseline
            _sub(
                element,
                "StageLabel",
                Name=image.position,
                X=float(x_um),
                XUnit=MICRON,
                Y=float(y_um),
                YUnit=MICRON,
                Z=float(z_um),
                ZUnit=MICRON,
            )
        known = pixel_size_um is not None
        stacked = first.planes > 1
        timed = len(times) > 1
        pixels = _sub(
            element,
            "Pixels",
            ID=f"Pixels:{index}",
            # Within a file the planes run over Z, and each file is one (T, C).
            DimensionOrder="XYZCT",
            Type=_ome_type(first.dtype),
            SizeX=first.width,
            SizeY=first.height,
            SizeZ=first.planes,
            SizeC=len(mine),
            SizeT=len(times),
            PhysicalSizeX=pixel_size_um if known else None,
            PhysicalSizeXUnit=MICRON if known else None,
            PhysicalSizeY=pixel_size_um if known else None,
            PhysicalSizeYUnit=MICRON if known else None,
            PhysicalSizeZ=float(z_step_um) if stacked else None,
            PhysicalSizeZUnit=MICRON if stacked else None,
            TimeIncrement=float(interval_s) if timed else None,
            TimeIncrementUnit="s" if timed else None,
        )
        for c_index, channel in enumerate(mine):
            _sub(
                pixels,
                "Channel",
                ID=f"Channel:{index}:{c_index}",
                Name=channel,
                SamplesPerPixel=1,
            )
        t_of = {t: i for i, t in enumerate(times)}
        c_of = {c: i for i, c in enumerate(mine)}
        folder = prefix(image)
        for record in sorted(image.records, key=lambda r: (r.t, c_of[r.channel])):
            data = _sub(
                pixels,
                "TiffData",
                FirstT=t_of[record.t],
                FirstC=c_of[record.channel],
                FirstZ=0,
                IFD=0,
                PlaneCount=record.planes,
            )
            reference = _sub(
                data, "UUID", FileName=f"{folder}{record.name}".replace("\\", "/")
            )
            reference.text = f"urn:uuid:{uuid.uuid4()}"
    ET.indent(root)
    body = ET.tostring(root, encoding="unicode")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + body + "\n"
