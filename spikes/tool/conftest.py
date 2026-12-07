"""The tool spike's fixtures (#781): the repository's demo fixtures, NiceGUI's ``user``, and a stand store.

``pytest spikes/tool`` only, never in CI: the repository's ``testpaths`` is ``tests`` and CI
installs no NiceGUI. This folder's ``pytest.ini`` makes it its own rootdir, so the plugins are
loaded here, and ``main_file`` names the NiceGUI prototype that the ``user`` fixture runs.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

pytest_plugins = ["smc.testing.fixtures", "nicegui.testing.user_plugin"]


@pytest.fixture
def anyio_backend() -> str:
    """The ``anyio`` plugin that is already installed runs the async tests on asyncio only."""
    return "asyncio"


@pytest.fixture(scope="session")
def stand_data(
    mm_available: bool, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Path]:
    """``SMC_STAND_DATA`` is a folder of the session's own, holding the 10x's camera calibration.

    A calibration that succeeds is kept in the stand's store, which is ``~/.smc/stand-data``
    when the variable is unset: the spike must never write there (what ``make_page`` also
    guarantees). Skips without the Micro-Manager demo adapters.
    """
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    from common import keep_register_calibration

    root = tmp_path_factory.mktemp("stand-data")
    patch = pytest.MonkeyPatch()
    patch.setenv("SMC_STAND_DATA", str(root))
    try:
        keep_register_calibration()
        yield root
    finally:
        patch.undo()
