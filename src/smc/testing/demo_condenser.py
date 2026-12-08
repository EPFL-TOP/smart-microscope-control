"""A condenser for the demo stand: a ``DemoCamera`` state device with the Ti2-E's labels (m2 §14.7).

The demo configuration has no condenser, so the turn that sets one (m2 §14.5),
``smc condenser`` and the page's control could not be seen working without a
microscope. ``DemoCamera``'s ``DStateDevice``, loaded after the demo
configuration, takes its place: measured on 2026-12-02 (m2 §14.1), its
``Number of positions`` is set before ``initializeDevice``, each label is then
defined, ``setStateLabel`` returns at once and the label reads back at once,
and the demo's other roles do not change with it loaded.

``Microscope.from_core`` imports this module inside the call, for a profile
whose ``[sample]`` lists a ``condenser``, and loads it **before** the facade
resolves its roles, so the device fills the ``condenser`` role. A test that
needs a condenser on another demo core calls :func:`load_demo_condenser`. On a
``FakeCore`` (a demo-sample profile under the page's tests) the same device is
a ``FakeDevice``, so the stand's roles are the same over the fake.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING

from pymmcore_plus import DeviceType

from smc.testing.fakes import FakeCore, FakeDevice

if TYPE_CHECKING:
    from pymmcore_plus import CMMCorePlus

__all__ = ["DEMO_CONDENSER_LABEL", "DEMO_CONDENSER_LABELS", "load_demo_condenser"]

log = logging.getLogger("smc.testing.demo_condenser")

#: The device's label: the role heuristics take a State device named for a condenser.
DEMO_CONDENSER_LABEL = "Condenser"
#: The Ti2-E's ``CondenserTurret`` labels, as session 0 read them (#126).
DEMO_CONDENSER_LABELS = ("1-OPEN", "2-Ph1", "3-", "4-", "5-", "6-Shutter", "7-N2")


def load_demo_condenser(
    core: CMMCorePlus, labels: Sequence[str] = DEMO_CONDENSER_LABELS
) -> str:
    """Load the demo condenser into ``core`` with ``labels``; return the device's label.

    A core that already has a device labelled ``Condenser`` is left as it is:
    the contract fixtures build a second facade over one core, and a second
    ``loadDevice`` of the same label would fail. It loads a device and moves
    nothing, so it runs in a dry run too.

    Raises:
        ValueError: ``labels`` is empty.
        RuntimeError: Micro-Manager refused to load or set up the device (the
            ``DemoCamera`` adapter is not installed).
    """
    if not labels:
        raise ValueError("a demo condenser needs at least one position label")
    if DEMO_CONDENSER_LABEL in core.getLoadedDevices():
        return DEMO_CONDENSER_LABEL
    # A FakeCore stands in for a CMMCorePlus structurally (the facade casts it):
    # seen as an object, so that the check is not "unreachable" to mypy.
    held: object = core
    if isinstance(held, FakeCore):
        # A demo-sample profile over a FakeCore (the page's tests): the same
        # device, without Micro-Manager, so the roles are the demo's.
        held.load_state_device(
            FakeDevice(
                DEMO_CONDENSER_LABEL,
                DeviceType.State,
                library="DemoCamera",
                name="DStateDevice",
                state_labels=tuple(labels),
            )
        )
        return DEMO_CONDENSER_LABEL
    core.loadDevice(DEMO_CONDENSER_LABEL, "DemoCamera", "DStateDevice")
    # Before initializeDevice: the adapter reads the count once, there.
    core.setProperty(DEMO_CONDENSER_LABEL, "Number of positions", len(labels))
    core.initializeDevice(DEMO_CONDENSER_LABEL)
    for position, label in enumerate(labels):
        core.defineStateLabel(DEMO_CONDENSER_LABEL, position, label)
    log.info(
        "demo condenser %r loaded with %d positions: %s",
        DEMO_CONDENSER_LABEL,
        len(labels),
        ", ".join(labels),
    )
    return DEMO_CONDENSER_LABEL
