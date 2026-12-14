"""The time-lapse's files and their OME companions, ported from LiLiTTool's ``tests/test_ome_companion.py`` (timelapse §2.8, §5).

Each stack's pixels hold a value of its own, ``position * 100 + t * 10 + channel``, so a
read back proves that the right file landed at the right (T, C) index, not only that the
shape came out right. The companion is read by tifffile, as measured in §1: through the
position's companion, which names its files bare.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest
import tifffile

from smc.plugins.timelapse.companion import (
    COMPANION_NAME,
    FileRecord,
    build_ome,
    images_of,
)
from smc.plugins.timelapse.writer import LiLiTToolLayout

NS = {"ome": "http://www.openmicroscopy.org/Schemas/OME/2016-06"}
FOLDER = "timelapse/0123456789ab"
POSITIONS = ("B4_1", "C5_2")
CHANNELS = ("DAPI", "FITC")
BASELINES = {"B4_1": (100.0, -200.0, 12.5), "C5_2": (9100.0, -9200.0, 14.0)}


def _layout(
    run_dir: Path,
    *,
    channels: tuple[str, ...] = CHANNELS,
    pixel_size_um: float | None = 0.65,
    interval_s: float = 60.0,
) -> LiLiTToolLayout:
    return LiLiTToolLayout(
        run_dir,
        FOLDER,
        channels=channels,
        pixel_size_um=pixel_size_um,
        z_step_um=2.0,
        interval_s=interval_s,
        baselines_um=BASELINES,
    )


def _value(p: int, t: int, c: int) -> int:
    return p * 100 + t * 10 + c


def _write_all(
    layout: LiLiTToolLayout,
    *,
    time_points: int = 3,
    planes: int = 5,
    channels: tuple[str, ...] = CHANNELS,
) -> list[str]:
    written: list[str] = []
    for t in range(time_points):
        for p, position in enumerate(POSITIONS):
            for c, channel in enumerate(channels):
                stack = np.full((planes, 24, 32), _value(p, t, c), np.uint16)
                written.append(layout.write(position, t, channel, stack))
        layout.end_time_point(t)
    layout.close()
    return written


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_the_companion_is_named_ome_tiff_companion_ome() -> None:
    # The suffix routes the file to Bio-Formats' OMETiffReader; the prefix is ZEN's.
    assert COMPANION_NAME == "ome-tiff.companion.ome"


def test_the_files_are_lilittools_layout(tmp_path: Path) -> None:
    written = _write_all(_layout(tmp_path), time_points=1)
    assert written == [
        f"{FOLDER}/B4_1/t0000_DAPI.tif",
        f"{FOLDER}/B4_1/t0000_FITC.tif",
        f"{FOLDER}/C5_2/t0000_DAPI.tif",
        f"{FOLDER}/C5_2/t0000_FITC.tif",
    ]
    with tifffile.TiffFile(tmp_path / written[0]) as tiff:
        assert tiff.is_imagej
        assert tiff.imagej_metadata is not None
        assert tiff.imagej_metadata["spacing"] == 2.0
        assert tiff.imagej_metadata["unit"] == "um"
        x_resolution = tiff.pages[0].tags["XResolution"].value  # type: ignore[union-attr]
        assert x_resolution[1] / x_resolution[0] == pytest.approx(0.65, rel=1e-6)
        assert tiff.series[0].shape == (5, 24, 32)
        assert tiff.series[0].dtype == np.uint16


def test_companions_are_written_per_position_and_at_the_root(tmp_path: Path) -> None:
    layout = _layout(tmp_path)
    _write_all(layout)
    assert (layout.root / COMPANION_NAME).is_file()
    for position in POSITIONS:
        assert (layout.root / position / COMPANION_NAME).is_file()


def test_stage_label_precedes_pixels(tmp_path: Path) -> None:
    layout = _layout(tmp_path)
    _write_all(layout)
    text = _text(layout.root / "B4_1" / COMPANION_NAME)
    assert text.index("<StageLabel") < text.index("<Pixels")
    assert text.index("<Channel") < text.index("<TiffData")
    label = ET.fromstring(text).find("ome:Image/ome:StageLabel", NS)
    assert label is not None
    assert (label.get("X"), label.get("Y"), label.get("Z")) == (
        "100.0",
        "-200.0",
        "12.5",
    )
    assert label.get("XUnit") == "µm"


def test_tiffdata_carries_a_uuid_child(tmp_path: Path) -> None:
    layout = _layout(tmp_path)
    _write_all(layout)
    root = ET.fromstring(_text(layout.root / "B4_1" / COMPANION_NAME))
    assert root.get("UUID", "").startswith("urn:uuid:")
    assert root.get("Creator", "").startswith("smc ")
    datas = root.findall(".//ome:TiffData", NS)
    assert len(datas) == 6
    for data in datas:
        reference = data.find("ome:UUID", NS)
        assert reference is not None
        assert (reference.text or "").startswith("urn:uuid:")
        assert len(reference.text or "") == len("urn:uuid:") + 36


def test_file_names_are_relative_with_forward_slashes(tmp_path: Path) -> None:
    layout = _layout(tmp_path)
    _write_all(layout)
    for path in (layout.root / COMPANION_NAME, layout.root / "B4_1" / COMPANION_NAME):
        root = ET.fromstring(_text(path))
        names = [u.get("FileName", "") for u in root.findall(".//ome:UUID", NS)]
        assert names
        for name in names:
            assert not Path(name).is_absolute()
            assert not name.startswith("/")
            assert "\\" not in name
            assert ":" not in name


def test_no_plane_elements_are_written(tmp_path: Path) -> None:
    layout = _layout(tmp_path)
    _write_all(layout)
    assert "<Plane" not in _text(layout.root / COMPANION_NAME)
    assert "<Plane" not in _text(layout.root / "B4_1" / COMPANION_NAME)


def test_the_calibration_is_written_when_known(tmp_path: Path) -> None:
    layout = _layout(tmp_path)
    _write_all(layout)
    pixels = ET.fromstring(_text(layout.root / "B4_1" / COMPANION_NAME)).find(
        ".//ome:Pixels", NS
    )
    assert pixels is not None
    assert pixels.get("PhysicalSizeX") == "0.65"
    assert pixels.get("PhysicalSizeXUnit") == "µm"
    assert pixels.get("PhysicalSizeZ") == "2.0"
    assert pixels.get("TimeIncrement") == "60.0"
    assert pixels.get("TimeIncrementUnit") == "s"
    assert pixels.get("DimensionOrder") == "XYZCT"
    assert pixels.get("Type") == "uint16"
    assert [c.get("Name") for c in pixels.findall("ome:Channel", NS)] == list(CHANNELS)


def test_an_unknown_pixel_size_is_not_written(tmp_path: Path) -> None:
    layout = _layout(tmp_path, pixel_size_um=None)
    written = _write_all(layout, time_points=1)
    text = _text(layout.root / "B4_1" / COMPANION_NAME)
    assert "PhysicalSizeX=" not in text
    with tifffile.TiffFile(tmp_path / written[0]) as tiff:
        # tifffile writes a resolution of 1 anyway: with no unit, ImageJ reads pixels,
        # never 1 µm per pixel.
        assert tiff.imagej_metadata is not None
        assert "unit" not in tiff.imagej_metadata


def test_one_plane_has_no_z_spacing_and_one_time_point_no_increment(
    tmp_path: Path,
) -> None:
    layout = _layout(tmp_path)
    _write_all(layout, time_points=1, planes=1)
    pixels = ET.fromstring(_text(layout.root / "B4_1" / COMPANION_NAME)).find(
        ".//ome:Pixels", NS
    )
    assert pixels is not None
    assert pixels.get("SizeZ") == "1"
    assert pixels.get("SizeT") == "1"
    assert pixels.get("PhysicalSizeZ") is None
    assert pixels.get("TimeIncrement") is None


def test_each_position_reads_back_as_tczyx_with_each_file_at_its_index(
    tmp_path: Path,
) -> None:
    layout = _layout(tmp_path)
    _write_all(layout)
    for p, position in enumerate(POSITIONS):
        xml = _text(layout.root / position / COMPANION_NAME)
        member = layout.root / position / "t0000_DAPI.tif"
        with tifffile.TiffFile(member, omexml=xml, is_ome=True) as tiff:
            series = tiff.series[0]
            assert series.axes == "TCZYX"
            assert series.shape == (3, 2, 5, 24, 32)
            pixels = series.asarray()
        for t in range(3):
            for c in range(2):
                assert int(pixels[t, c, 0, 0, 0]) == _value(p, t, c), (position, t, c)
                assert int(pixels[t, c, 4, 23, 31]) == _value(p, t, c), (position, t, c)


def test_a_time_point_missing_a_channel_is_left_out(tmp_path: Path) -> None:
    # A STOP after time point 1's DAPI of B4_1: that time point lists no file of B4_1.
    layout = _layout(tmp_path)
    for t in range(2):
        for p, position in enumerate(POSITIONS):
            for c, channel in enumerate(CHANNELS):
                if (t, position, channel) == (1, "B4_1", "FITC"):
                    continue
                layout.write(
                    position, t, channel, np.full((3, 8, 8), _value(p, t, c), np.uint16)
                )
    layout.close()
    pixels = ET.fromstring(_text(layout.root / "B4_1" / COMPANION_NAME)).find(
        ".//ome:Pixels", NS
    )
    assert pixels is not None
    assert pixels.get("SizeT") == "1"
    names = [u.get("FileName") for u in pixels.findall(".//ome:UUID", NS)]
    assert names == ["t0000_DAPI.tif", "t0000_FITC.tif"]
    other = ET.fromstring(_text(layout.root / "C5_2" / COMPANION_NAME)).find(
        ".//ome:Pixels", NS
    )
    assert other is not None
    assert other.get("SizeT") == "2"


def test_the_root_companion_names_every_file_from_the_root(tmp_path: Path) -> None:
    layout = _layout(tmp_path)
    written = _write_all(layout)
    root = ET.fromstring(_text(layout.root / COMPANION_NAME))
    images = root.findall("ome:Image", NS)
    assert [image.get("Name") for image in images] == list(POSITIONS)
    names = sorted(u.get("FileName", "") for u in root.findall(".//ome:UUID", NS))
    assert names == sorted(w.removeprefix(f"{FOLDER}/") for w in written)
    for name in names:
        assert (layout.root / name).is_file()


def test_files_of_another_shape_split_a_position_into_two_images() -> None:
    records = [
        FileRecord("p", t, "current", f"t{t:04d}_current.tif", planes, 8, 8, "uint16")
        for t, planes in ((0, 5), (1, 5), (2, 9))
    ]
    images = images_of(records, "p", ("current",))
    assert [image.label for image in images] == ["p #0", "p #1"]
    assert [len(image.records) for image in images] == [2, 1]


def test_a_64_bit_type_and_no_image_are_refused() -> None:
    kwargs = {
        "channels": ("current",),
        "prefix": lambda _image: "",
        "baselines_um": {},
        "pixel_size_um": None,
        "z_step_um": 1.0,
        "interval_s": 0.0,
        "creator": "smc test",
    }
    with pytest.raises(ValueError, match="no image"):
        build_ome([], **kwargs)  # type: ignore[arg-type]
    record = FileRecord("p", 0, "current", "t0000_current.tif", 1, 8, 8, "float64")
    with pytest.raises(ValueError, match="float64"):
        build_ome(images_of([record], "p", ("current",)), **kwargs)  # type: ignore[arg-type]


def test_a_resume_restores_the_earlier_files_from_their_paths(tmp_path: Path) -> None:
    first = _layout(tmp_path)
    written = _write_all(first, time_points=2)
    again = _layout(tmp_path)
    assert (
        again.restore(
            [*written, f"{FOLDER}/B4_1/notes.txt", "elsewhere/t0000_DAPI.tif"]
        )
        == 8
    )
    for p, position in enumerate(POSITIONS):
        for c, channel in enumerate(CHANNELS):
            stack = np.full((5, 24, 32), _value(p, 2, c), np.uint16)
            again.write(position, 2, channel, stack)
    again.close()
    xml = _text(again.root / "B4_1" / COMPANION_NAME)
    with tifffile.TiffFile(
        again.root / "B4_1" / "t0000_DAPI.tif", omexml=xml, is_ome=True
    ) as tiff:
        assert tiff.series[0].shape == (3, 2, 5, 24, 32)
        assert int(tiff.series[0].asarray()[2, 1, 0, 0, 0]) == _value(0, 2, 1)
