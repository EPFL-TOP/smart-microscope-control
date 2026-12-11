"""The page's ``/smc-ui.json`` route: the tool names itself, and says nothing else (m5 section 32 D4, #949).

``GET /`` of the page is no identity (its title is ``Panel Application``), and a path no route
names answers 404: a launcher that must tell the operator's tool from another program on the
same port reads this route and nothing on ``/``. Through Tornado's own test server over the
handler ``serve`` passes to ``pn.serve`` as ``extra_patterns``, with a controller the page really
has, so that the body is the stand's name as the profile says it. What this cannot show is the
route behind a real ``pn.serve``: ``tests/test_tool_launcher_demo.py`` starts the real server.
"""

from __future__ import annotations

import asyncio
import functools
import json
import os
import re
from pathlib import Path

import pytest

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

import tornado.web
from tornado.testing import AsyncHTTPTestCase, gen_test

import smc
from smc.hardware.profile import Profile
from smc.launcher import IDENTITY_APP, IDENTITY_PATH, ToolProbe, probe_tool
from smc.ui.controller import PlatePage
from smc.ui.plate_page import ToolIdentityHandler

STAND = "identity-test-stand"


class IdentityTest(AsyncHTTPTestCase):
    """The handler over a page of the demo stand, wired as ``serve`` wires it."""

    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.run_doc = Path(self._tmp.name) / "run.json"
        # A name no other test or default uses: a body that is a constant cannot pass.
        profile = Profile.demo()
        profile.microscope.name = STAND
        self.page = PlatePage.closed(profile, self.run_doc)
        super().setUp()

    def tearDown(self) -> None:
        super().tearDown()
        self.page.close()
        self._tmp.cleanup()

    def get_app(self) -> tornado.web.Application:
        # Built by `setUp` before `super().setUp()` asks for it: the route as `serve` passes it.
        return tornado.web.Application(
            [(re.escape(IDENTITY_PATH), ToolIdentityHandler, {"page": self.page})]
        )

    def test_the_route_names_the_tool_its_stand_and_its_version(self) -> None:
        response = self.fetch(IDENTITY_PATH)
        assert response.code == 200
        assert response.headers["Content-Type"] == "application/json"
        assert json.loads(response.body) == {
            "app": IDENTITY_APP,
            "stand": STAND,
            "version": smc.__version__,
        }
        assert self.page.stand_name == STAND

    def test_the_route_is_not_cached(self) -> None:
        # A tool that was stopped and another started on the port must never answer with
        # the first one's name from a cache between the probe and the program.
        response = self.fetch(IDENTITY_PATH)
        assert response.headers["Cache-Control"] == "no-store"

    def test_the_body_holds_nothing_but_those_three_keys(self) -> None:
        # No path, no account, no host: it is read by whoever reaches the port, as the page is.
        body = json.loads(self.fetch(IDENTITY_PATH).body)
        assert sorted(body) == ["app", "stand", "version"]
        assert all(isinstance(value, str) for value in body.values())
        raw = self.fetch(IDENTITY_PATH).body.decode("utf-8")
        assert self._tmp.name not in raw
        assert str(Path.home()) not in raw

    def test_a_post_is_not_answered(self) -> None:
        response = self.fetch(IDENTITY_PATH, method="POST", body=b"")
        assert response.code == 405

    @gen_test
    async def test_the_probe_reads_what_the_route_serves(self) -> None:
        # The one test that crosses the two halves: the real handler behind the real probe, so
        # that a body the route writes and a body the probe accepts cannot drift apart. The
        # probe blocks, so it runs off the loop that serves it.
        loop = asyncio.get_running_loop()
        found = await loop.run_in_executor(
            None, functools.partial(probe_tool, self.get_http_port(), timeout_s=5.0)
        )
        assert found == ToolProbe("tool", STAND, smc.__version__)
