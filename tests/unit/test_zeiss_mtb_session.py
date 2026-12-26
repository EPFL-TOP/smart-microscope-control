"""The process's one MTB session: one login, a logout only at exit, after the light (m4 §6, §8)."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from log_lines import records_of
from smc.hardware import Microscope
from smc.hardware.backends.zeiss_mtb import session
from smc.hardware.backends.zeiss_mtb.api import MTBError, MTBSessionError
from smc.hardware.core import close_core, open_core
from smc.hardware.errors import CoreError
from smc.hardware.profile import Profile
from smc.testing.fake_mtb import (
    UNREACHABLE_TEXT,
    FakeLED,
    FakeMTB,
    fake_stand_config,
)

CFG = Path(__file__).resolve().parents[2] / "profiles" / "zeiss-observer7.cfg"


PROFILES = CFG.parent


def _record_connect(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[list[Path], list[Path | None]]:
    """``dotnet.connect`` replaced by a recorder: the DLLs and the runtime configs it is asked for."""
    from smc.hardware.backends.zeiss_mtb import dotnet

    asked: list[Path] = []
    configs: list[Path | None] = []

    def connect(
        dll: Path = dotnet.DEFAULT_MTB_API, runtime_config: Path | None = None
    ) -> FakeMTB:
        asked.append(dll)
        configs.append(runtime_config)
        return FakeMTB()

    monkeypatch.setattr(dotnet, "connect", connect)
    return asked, configs


def test_the_default_factory_connects_to_the_dll_the_profile_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    asked, _ = _record_connect(monkeypatch)
    dll = tmp_path / "MTB 2011 - 3.14.10.0" / "MTB Server Console" / "MTBApi.dll"
    session.set_api_dll(dll)
    session._default_factory()
    assert asked == [dll]


def test_without_a_dll_set_the_default_factory_uses_the_2_12_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from smc.hardware.backends.zeiss_mtb.dotnet import DEFAULT_MTB_API

    asked, _ = _record_connect(monkeypatch)
    session.set_api_dll(None)
    session._default_factory()
    assert asked == [DEFAULT_MTB_API]
    assert "MTB 2011 - 2.12.0.7" in str(DEFAULT_MTB_API)


def test_a_dll_set_after_login_warns_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # One login per process (m4 §1.1): the DLL a process loaded is the one it
    # keeps, and a profile that names another one is told so, not obeyed.
    first = tmp_path / "3.14" / "MTBApi.dll"
    other = tmp_path / "2.12" / "MTBApi.dll"
    fake = FakeMTB()
    with session.use_api_factory(lambda: fake):
        session.set_api_dll(first)
        session.shared()
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="smc.hardware.zeiss_mtb"):
            session.set_api_dll(first)
            assert records_of(caplog, "smc.hardware.zeiss_mtb") == []
            session.set_api_dll(other)
        [warning] = records_of(caplog, "smc.hardware.zeiss_mtb")
        assert warning.levelno == logging.WARNING
        assert str(first) in warning.getMessage()
        assert str(other) in warning.getMessage()
        asked, _ = _record_connect(monkeypatch)
        session._default_factory()
        assert asked == [first]


def test_unsetting_the_dll_after_login_warns_and_changes_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # Unset (None) after login: still "another path than the one in use", and
    # the warning names both, the default by its words, never as "None".
    fake = FakeMTB()
    dll = tmp_path / "MTBApi.dll"
    with session.use_api_factory(lambda: fake):
        session.set_api_dll(dll)
        session.shared()
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="smc.hardware.zeiss_mtb"):
            session.set_api_dll(None)
        assert session._api_dll == dll
    [warning] = [r for r in records_of(caplog, "smc") if r.levelno == logging.WARNING]
    assert str(dll) in warning.getMessage()
    assert "mtb_api_dll (the default MTBApi.dll) takes effect" in warning.getMessage()


def test_a_dll_named_after_a_login_on_the_default_warns_naming_the_default(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # The likeliest way to meet the warning: the process logged in under a
    # profile without the key, then a profile with one opens.
    other = tmp_path / "MTBApi.dll"
    with session.use_api_factory(FakeMTB):
        session.shared()
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="smc.hardware.zeiss_mtb"):
            session.set_api_dll(other)
        assert session._api_dll is None
    [warning] = [r for r in records_of(caplog, "smc") if r.levelno == logging.WARNING]
    assert "MTB already runs on the default MTBApi.dll" in warning.getMessage()
    assert str(other) in warning.getMessage()
    assert "None" not in warning.getMessage()


def test_a_dll_set_after_a_failed_login_warns_since_net_keeps_the_first(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The stand was off: connect loaded the DLL into .NET, then the login
    # failed and left no session. .NET does not unload an assembly, so the
    # next login runs on the first DLL whatever the profile now says.
    from smc.hardware.backends.zeiss_mtb import dotnet

    first = tmp_path / "3.14" / "MTBApi.dll"
    other = tmp_path / "2.12" / "MTBApi.dll"
    asked: list[Path] = []

    def connect(
        dll: Path = dotnet.DEFAULT_MTB_API, runtime_config: Path | None = None
    ) -> FakeMTB:
        asked.append(dll)
        fake = FakeMTB()
        fake.fail_next_login = True
        return fake

    monkeypatch.setattr(dotnet, "connect", connect)
    session.set_api_dll(first)
    with pytest.raises(MTBError, match="the stand is off"):
        session.shared()
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="smc.hardware.zeiss_mtb"):
        session.set_api_dll(other)
    [warning] = records_of(caplog, "smc.hardware.zeiss_mtb")
    assert str(first) in warning.getMessage()
    assert str(other) in warning.getMessage()
    assert session._api_dll == first


def test_a_dll_that_was_not_found_can_still_be_corrected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # connect refused a missing file before loading anything: the operator
    # fixes the key and the same process may try the right one.
    from smc.hardware.backends.zeiss_mtb import dotnet

    def missing(
        dll: Path = dotnet.DEFAULT_MTB_API, runtime_config: Path | None = None
    ) -> FakeMTB:
        raise MTBSessionError(f"MTBApi.dll was not found at {dll}")

    monkeypatch.setattr(dotnet, "connect", missing)
    session.set_api_dll(tmp_path / "typo" / "MTBApi.dll")
    with pytest.raises(MTBSessionError, match="was not found"):
        session.shared()
    right = tmp_path / "MTBApi.dll"
    session.set_api_dll(right)
    assert session._api_dll == right


def test_a_profile_without_the_key_sets_the_default_back_before_a_login(
    tmp_path: Path,
) -> None:
    # A Zeiss profile's open failed before the login; a profile without the
    # key then opens in the same process and must not run on the other's DLL.
    from smc.hardware.profile import Profile, ZeissSection

    keyed = Profile.demo().model_copy(
        update={"zeiss": ZeissSection(mtb_api_dll=str(tmp_path / "MTBApi.dll"))}
    )
    stop = RuntimeError("stopped before the core")

    def no_core(*args: object, **kwargs: object) -> None:
        raise stop

    import smc.hardware.microscope as microscope_module

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(microscope_module, "open_core", no_core)
        with pytest.raises(RuntimeError):
            Microscope.open(keyed)
        assert session._api_dll == tmp_path / "MTBApi.dll"
        with pytest.raises(RuntimeError):
            Microscope.open(Profile.demo())
    assert session._api_dll is None


def test_use_api_factory_forgets_the_dll_set_in_its_block(tmp_path: Path) -> None:
    with session.use_api_factory(FakeMTB):
        session.set_api_dll(tmp_path / "MTBApi.dll")
    assert session._api_dll is None


def test_the_default_factory_passes_the_runtime_config_the_profile_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # MTB 3.14 needs coreclr: connect gets the file the profile named, with
    # the DLL, in the same call, so that the runtime loads before clr does.
    asked, configs = _record_connect(monkeypatch)
    dll = tmp_path / "MTB Server Console" / "MTBApi.dll"
    config = tmp_path / "MTB Server Console" / "MTBService.runtimeconfig.json"
    session.set_api_dll(dll)
    session.set_runtime_config(config)
    session._default_factory()
    assert (asked, configs) == ([dll], [config])


def test_without_a_runtime_config_the_default_factory_asks_for_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # MTB 2.12 runs on .NET Framework: connect must not be told to load a
    # runtime, or every 2.12 stand would be moved to coreclr.
    _, configs = _record_connect(monkeypatch)
    session.set_runtime_config(None)
    session._default_factory()
    assert configs == [None]


def test_a_runtime_config_set_after_the_dll_loaded_warns_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # pythonnet loads one runtime per process and .NET does not unload it
    # (FM-315, applied to the runtime): once connect returned, even when the
    # login after it failed because the stand was off, another file is told
    # so, not obeyed.
    from smc.hardware.backends.zeiss_mtb import dotnet

    first = tmp_path / "MTB 3.14" / "MTBService.runtimeconfig.json"
    other = tmp_path / "MTB 3.15" / "MTBService.runtimeconfig.json"
    configs: list[Path | None] = []

    def connect(
        dll: Path = dotnet.DEFAULT_MTB_API, runtime_config: Path | None = None
    ) -> FakeMTB:
        configs.append(runtime_config)
        fake = FakeMTB()
        fake.fail_next_login = True
        return fake

    monkeypatch.setattr(dotnet, "connect", connect)
    session.set_runtime_config(first)
    with pytest.raises(MTBError, match="the stand is off"):
        session.shared()
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="smc.hardware.zeiss_mtb"):
        session.set_runtime_config(first)
        assert records_of(caplog, "smc.hardware.zeiss_mtb") == []
        session.set_runtime_config(other)
    [warning] = records_of(caplog, "smc.hardware.zeiss_mtb")
    assert warning.levelno == logging.WARNING
    assert str(first) in warning.getMessage()
    assert str(other) in warning.getMessage()
    assert session._runtime_config == first
    session._default_factory()
    assert configs[-1] == first


def test_a_runtime_config_named_after_a_login_on_the_default_runtime_warns_naming_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # The likeliest way to meet the warning: the process logged in under a
    # profile without the key (.NET Framework), then a profile with one opens.
    other = tmp_path / "MTBService.runtimeconfig.json"
    with session.use_api_factory(FakeMTB):
        session.shared()
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="smc.hardware.zeiss_mtb"):
            session.set_runtime_config(other)
        assert session._runtime_config is None
    [warning] = [r for r in records_of(caplog, "smc") if r.levelno == logging.WARNING]
    assert "MTB already runs on the default .NET runtime" in warning.getMessage()
    assert str(other) in warning.getMessage()
    assert "None" not in warning.getMessage()


def test_unsetting_the_runtime_config_after_login_warns_and_changes_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config = tmp_path / "MTBService.runtimeconfig.json"
    with session.use_api_factory(FakeMTB):
        session.set_runtime_config(config)
        session.shared()
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="smc.hardware.zeiss_mtb"):
            session.set_runtime_config(None)
        assert session._runtime_config == config
    [warning] = [r for r in records_of(caplog, "smc") if r.levelno == logging.WARNING]
    assert str(config) in warning.getMessage()
    assert "mtb_runtime_config (the default .NET runtime) takes effect" in (
        warning.getMessage()
    )


def test_use_api_factory_forgets_the_runtime_config_set_in_its_block(
    tmp_path: Path,
) -> None:
    with session.use_api_factory(FakeMTB):
        session.set_runtime_config(tmp_path / "MTBService.runtimeconfig.json")
    assert session._runtime_config is None


def test_use_api_factory_puts_the_dll_state_back_as_it_found_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # A failed real login left the DLL loaded (.NET does not unload one): a `[fake_mtb]`
    # stand's block, entered afterwards, must not reset what that login set (FM-315, #902).
    dll = tmp_path / "MTBApi.dll"
    config = tmp_path / "MTBService.runtimeconfig.json"
    monkeypatch.setattr(session, "_dll_loaded", True)
    monkeypatch.setattr(session, "_api_dll", dll)
    monkeypatch.setattr(session, "_runtime_config", config)

    with session.use_api_factory(FakeMTB):
        session.shared()

    assert session._dll_loaded is True
    assert session._api_dll == dll
    assert session._runtime_config == config


def test_use_api_factory_forgets_what_its_block_set_over_what_it_found(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The block is given back as found, not as set: a path set inside it goes, the one
    # found on entry returns.
    found = tmp_path / "found" / "MTBApi.dll"
    monkeypatch.setattr(session, "_api_dll", found)

    with session.use_api_factory(FakeMTB):
        monkeypatch.setattr(session, "_api_dll", tmp_path / "set" / "MTBApi.dll")

    assert session._api_dll == found


def test_a_profile_without_the_runtime_config_sets_it_back_before_a_login(
    tmp_path: Path,
) -> None:
    # A Zeiss profile's open failed before the login; a profile without the
    # key then opens in the same process and must not load the other's runtime.
    from smc.hardware.profile import Profile, ZeissSection

    config = tmp_path / "MTBService.runtimeconfig.json"
    keyed = Profile.demo().model_copy(
        update={"zeiss": ZeissSection(mtb_runtime_config=str(config))}
    )

    def no_core(*args: object, **kwargs: object) -> None:
        raise RuntimeError("stopped before the core")

    import smc.hardware.microscope as microscope_module

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(microscope_module, "open_core", no_core)
        with pytest.raises(RuntimeError):
            Microscope.open(keyed)
        assert session._runtime_config == config
        with pytest.raises(RuntimeError):
            Microscope.open(Profile.demo())
    assert session._runtime_config is None


def test_microscope_open_hands_the_profiles_dll_over_before_the_cfg_logs_in(
    tmp_path: Path,
) -> None:
    # unicore initialises the Python devices while the .cfg loads, and the
    # first one logs in: the DLL (#873) and the .NET runtime it runs on (#878)
    # must be set by then.
    from smc.hardware.profile import Profile, ZeissSection

    folder = tmp_path / "MTB 2011 - 3.14.10.0" / "MTB Server Console"
    dll = folder / "MTBApi.dll"
    config = folder / "MTBService.runtimeconfig.json"
    profile = Profile.load(PROFILES / "zeiss-observer7.toml")
    stand_cfg = fake_stand_config(CFG, tmp_path)
    fake_profile = profile.model_copy(
        update={
            "micromanager": profile.micromanager.model_copy(
                update={"config": str(stand_cfg)}
            ),
            "zeiss": ZeissSection(mtb_api_dll=str(dll), mtb_runtime_config=str(config)),
        }
    )
    fake = FakeMTB()
    at_login: list[tuple[Path | None, Path | None]] = []

    def factory() -> FakeMTB:
        at_login.append((session._api_dll, session._runtime_config))
        return fake

    with session.use_api_factory(factory):
        microscope = Microscope.open(fake_profile)
        microscope.close()
    assert at_login == [(dll, config)]


def test_a_profile_without_zeiss_imports_nothing_of_the_zeiss_backend(
    tmp_path: Path,
) -> None:
    # A Nikon PC has no pythonnet and no MTB: its profile must not reach them.
    script = tmp_path / "open_nikon.py"
    script.write_text(
        "import sys\n"
        "import smc.hardware.microscope as m\n"
        "from smc.hardware.errors import CoreError\n"
        "def stop(*args, **kwargs):\n"
        # A CoreError: the failed load reads the MTB diagnosis (#967), and a
        # Nikon stand's must not import the Zeiss backend to look for one.
        "    raise CoreError('stopped before the core')\n"
        "m.open_core = stop\n"
        "try:\n"
        f"    m.Microscope.open({str(PROFILES / 'nikon-ti2.toml')!r})\n"
        "except CoreError:\n"
        "    pass\n"
        "loaded = [n for n in sys.modules if n.startswith('smc.hardware.backends.zeiss_mtb')]\n"
        "print(loaded)\n",
        encoding="utf-8",
    )
    done = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"


def test_a_profile_naming_only_a_runtime_config_still_reaches_the_session(
    tmp_path: Path,
) -> None:
    # In a fresh process the session module is not imported yet, and the
    # hand-over skips it for a profile with no Zeiss key at all. A profile with
    # the runtime config alone is a Zeiss profile: dropping it there would
    # leave MTB 3.14 on .NET Framework, with the TypeLoadException of #878.
    config = tmp_path / "MTBService.runtimeconfig.json"
    profile = tmp_path / "only-runtime.toml"
    profile.write_text(
        f'[microscope]\nname = "t"\n[zeiss]\nmtb_runtime_config = "{config.as_posix()}"\n',
        encoding="utf-8",
    )
    script = tmp_path / "open_it.py"
    script.write_text(
        "import sys\n"
        "import smc.hardware.microscope as m\n"
        "def stop(*args, **kwargs):\n"
        "    raise RuntimeError('stopped before the core')\n"
        "m.open_core = stop\n"
        "try:\n"
        f"    m.Microscope.open({str(profile)!r})\n"
        "except RuntimeError:\n"
        "    pass\n"
        "from smc.hardware.backends.zeiss_mtb import session\n"
        "print(session._runtime_config)\n",
        encoding="utf-8",
    )
    # The child prints a path built from tmp_path: a Windows child writes the
    # ANSI code page to a pipe, which this parent's strict UTF-8 read cannot
    # decode when the user name has an accent (FM-20).
    done = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == str(config)


def test_shared_logs_in_once_per_process() -> None:
    fake = FakeMTB()
    with session.use_api_factory(lambda: fake):
        first = session.shared()
        assert session.shared() is first
        first.axis("MTBFocus")
        session.shared().changer("MTBObjectiveChanger")
        assert fake.logins == 1
        assert fake.logouts == 0
    assert fake.logouts == 1


def test_components_are_looked_up_once_and_cached() -> None:
    fake = FakeMTB()
    with session.use_api_factory(lambda: fake):
        mtb = session.shared()
        assert mtb.axis("MTBFocus") is mtb.axis("MTBFocus")
        assert mtb.changer("MTBTLShutter") is mtb.changer("MTBTLShutter")
        assert mtb.led_controller("MTBFLLEDController") is mtb.led_controller(
            "MTBFLLEDController"
        )
        assert mtb.focus_stabilizer("MTBFocusStabilizer2") is mtb.focus_stabilizer(
            "MTBFocusStabilizer2"
        )


def test_an_absent_focus_stabilizer_is_an_mtb_error_naming_it() -> None:
    # A stand without DF2: its device fails initialize() with this text (m4 §11.3).
    fake = FakeMTB()
    fake.absent.add("MTBFocusStabilizer2")
    with (
        session.use_api_factory(lambda: fake),
        pytest.raises(MTBError, match="'MTBFocusStabilizer2' is absent"),
    ):
        session.shared().focus_stabilizer("MTBFocusStabilizer2")


def test_concurrent_first_calls_log_in_once() -> None:
    fake = FakeMTB()
    barrier = threading.Barrier(8)
    found: list[session.MTBSession] = []
    errors: list[BaseException] = []

    def first_call() -> None:
        try:
            barrier.wait(timeout=10)
            found.append(session.shared())
        except BaseException as exc:  # reported below, never lost in the thread
            errors.append(exc)

    with session.use_api_factory(lambda: fake):
        threads = [threading.Thread(target=first_call) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
            assert not thread.is_alive()
        assert errors == []
        assert len(found) == 8
        assert all(s is found[0] for s in found)
        assert fake.logins == 1


def test_a_failed_login_leaves_no_session_and_the_next_call_tries_again() -> None:
    fake = FakeMTB()
    fake.fail_next_login = True
    with session.use_api_factory(lambda: fake):
        with pytest.raises(MTBError, match="the stand is off"):
            session.shared()
        assert fake.logins == 0
        assert session.shared() is not None
        assert fake.logins == 1


def test_a_login_failure_that_is_no_mtb_error_is_a_session_error() -> None:
    def broken() -> FakeMTB:
        raise OSError("the DLL would not load")

    with (
        session.use_api_factory(broken),
        pytest.raises(MTBSessionError, match="the DLL would not load"),
    ):
        session.shared()


def test_closing_the_microscope_does_not_log_out(
    zeiss_fake_microscope: Microscope, fake_mtb: FakeMTB
) -> None:
    zeiss_fake_microscope.close()
    assert fake_mtb.logins == 1
    assert fake_mtb.logouts == 0
    # Connect again in the same process: the session still serves.
    session.shared().axis("MTBFocus").position_um()
    assert fake_mtb.logins == 1


def test_after_logout_every_call_is_refused_with_a_session_error() -> None:
    fake = FakeMTB()
    with session.use_api_factory(lambda: fake):
        mtb = session.shared()
        axis = mtb.axis("MTBFocus")
        changer = mtb.changer("MTBTLShutter")
        led = mtb.led_controller("MTBFLLEDController").leds()[0]
        df2 = mtb.focus_stabilizer("MTBFocusStabilizer2")
        mtb._close_at_exit()
        assert fake.logouts == 1
        for call in (
            session.shared,
            lambda: mtb.axis("MTBFocus"),
            axis.position_um,
            lambda: axis.move_um(1.0, 1000),
            changer.position,
            led.is_on,
            lambda: led.set_on(True, 1000),
            lambda: mtb.focus_stabilizer("MTBFocusStabilizer2"),
            lambda: df2.stabilize_now(1000),
            lambda: df2.stop(1000),
            df2.periodic,
        ):
            with pytest.raises(MTBSessionError, match="cannot log in twice"):
                call()
        assert fake.logins == 1


def test_measurement_origin_is_refused_once_logged_out() -> None:
    fake = FakeMTB(focus_origin_um=6251.949)
    with session.use_api_factory(lambda: fake):
        mtb = session.shared()
        axis = mtb.axis("MTBFocus")
        assert axis.measurement_origin_um() == 6251.949
        mtb._close_at_exit()
        with pytest.raises(MTBSessionError, match="cannot log in twice"):
            axis.measurement_origin_um()
    origin_reads = [c for c in fake.calls if c[1] == "measurement_origin_um"]
    assert len(origin_reads) == 1  # the refused read never reached MTB


def test_use_api_factory_refuses_while_another_session_exists() -> None:
    first, second = FakeMTB(), FakeMTB()
    with session.use_api_factory(lambda: first):
        session.shared()
        with (
            pytest.raises(MTBSessionError, match="another factory"),
            session.use_api_factory(lambda: second),
        ):
            pass  # pragma: no cover - the block must not be entered
        assert second.logins == 0
    # The first block's exit forgot its session: the next one starts clean.
    with session.use_api_factory(lambda: second):
        session.shared()
        assert second.logins == 1


def test_use_api_factory_leaves_no_exit_handler_behind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registered: list[object] = []
    monkeypatch.setattr(session.atexit, "register", registered.append)
    monkeypatch.setattr(session.atexit, "unregister", registered.remove)
    with session.use_api_factory(FakeMTB):
        session.shared()
        assert len(registered) == 1
    assert registered == []


def test_the_exit_handler_runs_every_darkener_even_when_one_fails_then_logs_out(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FakeMTB()
    ran: list[str] = []

    def fails() -> None:
        ran.append("fails")
        raise MTBError("the shutter did not move")

    with session.use_api_factory(lambda: fake):
        mtb = session.shared()
        mtb.register_darkener("A", fails)
        mtb.register_darkener("B", lambda: ran.append("B"))
        controller = mtb.led_controller("MTBFLLEDController")
        fake.colibri.led_list[2].on = True
        fake.colibri.led_list[0].fail_off = True
        with caplog.at_level(logging.ERROR, logger="smc.hardware.zeiss_mtb"):
            mtb._close_at_exit()
    assert ran == ["fails", "B"]
    assert fake.colibri.lit() == []
    assert controller is not None
    errors = [
        r.getMessage() for r in records_of(caplog, "smc") if r.levelno == logging.ERROR
    ]
    assert any(
        "LIGHT MAY STILL BE ON: A: the shutter did not move" in e for e in errors
    )
    assert any("LIGHT MAY STILL BE ON" in e and "385" in e for e in errors)
    calls = fake.calls
    logout = calls.index(("FakeMTB", "logout"))
    switched_off = [
        i for i, c in enumerate(calls) if c[1] == "set_on" and c[2] is False
    ]
    assert len(switched_off) == 6
    assert max(switched_off) < logout


def test_exit_closes_a_tl_shutter_left_open_through_its_own_darkener(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    fake = FakeMTB()
    with session.use_api_factory(lambda: fake):
        core = open_core(fake_stand_config(CFG, tmp_path))
        core.setShutterOpen("TLShutter", True)
        core.setProperty("Colibri", "LED", "475nm")
        core.setShutterOpen("Colibri", True)
        with caplog.at_level(logging.ERROR, logger="smc.hardware.zeiss_mtb"):
            session.shared()._close_at_exit()
        assert fake.changers["MTBTLShutter"].position() == 2
        assert fake.colibri.lit() == []
        assert not [r for r in records_of(caplog, "smc") if r.levelno >= logging.ERROR]
    close_core(core)


def test_a_ctrl_c_in_a_darkener_still_cuts_the_light_and_logs_out_then_goes_on() -> (
    None
):
    fake = FakeMTB()
    ran: list[str] = []

    def interrupted() -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):  # noqa: PT012, SIM117 - the block's exit raises it
        with session.use_api_factory(lambda: fake):
            mtb = session.shared()
            mtb.led_controller("MTBFLLEDController")
            fake.colibri.led_list[3].on = True
            mtb.register_darkener("A", interrupted)
            mtb.register_darkener("B", lambda: ran.append("B"))
    assert ran == ["B"]
    assert fake.colibri.lit() == []
    assert fake.logouts == 1
    # The block's exit forgot the session even though it raised.
    with session.use_api_factory(FakeMTB):
        session.shared()


def test_an_unregistered_darkener_does_not_run_at_exit() -> None:
    ran: list[str] = []
    with session.use_api_factory(FakeMTB):
        mtb = session.shared()
        mtb.register_darkener("A", lambda: ran.append("A"))
        mtb.unregister_darkener("A")
        mtb.unregister_darkener("never registered")
    assert ran == []


#: Seconds after which the child dumps every thread's stack and exits (#538):
#: below the parent's own bound, so a hang names its stuck thread in the
#: failure instead of a bare ``TimeoutExpired``.
_CHILD_DUMP_AFTER_S = 45

_CHILD = (
    f"""
import faulthandler

faulthandler.dump_traceback_later({_CHILD_DUMP_AFTER_S}, exit=True)
"""
    + """
import atexit
import json
import sys
from pathlib import Path

from smc.hardware import Microscope
from smc.hardware.backends.zeiss_mtb import session
from smc.hardware.profile import Profile
from smc.testing.fake_mtb import FakeMTB, fake_stand_config

out = Path(sys.argv[1])
fake = FakeMTB()


def dump():
    out.write_text(json.dumps([list(map(str, c)) for c in fake.calls]), encoding="utf-8")


# Registered before the first login, so atexit's LIFO order runs it last.
atexit.register(dump)
swap = session.use_api_factory(lambda: fake)
swap.__enter__()  # never left: the process exits with the session open
profile = Profile.load(Path(sys.argv[2]))
cfg = fake_stand_config(profile.config_path(), out.parent)
mm = profile.micromanager.model_copy(update={"config": str(cfg)})
stand = Microscope.open(profile.model_copy(update={"micromanager": mm}))
stand.core.setProperty("Colibri", "LED", "475nm")
stand.core.setShutterOpen("Colibri", True)
stand.core.setShutterOpen("TLShutter", True)
assert fake.colibri.lit() == [475], fake.colibri.lit()
assert fake.changers["MTBTLShutter"].position() == 1  # "Open"
"""
)


def _run_exit_child(tmp_path: Path, source: str) -> tuple[int, str, Path]:
    """Run ``source`` as a child process on the Zeiss profile; its exit code, its stderr, and the calls file it was given.

    The child is given the calls file's path and the profile's. It is killed at
    the parent's bound, and a hang then fails the test with the child's own
    ``faulthandler`` dump of every thread (#538).
    """
    script = tmp_path / "child.py"
    script.write_text(source, encoding="utf-8")
    calls_file = tmp_path / "calls.json"
    profile = Path(__file__).resolve().parents[2] / "profiles" / "zeiss-observer7.toml"
    stdout, stderr = tmp_path / "stdout.txt", tmp_path / "stderr.txt"
    with stdout.open("wb") as out, stderr.open("wb") as err:
        child = subprocess.Popen(
            [sys.executable, str(script), str(calls_file), str(profile)],
            stdout=out,
            stderr=err,
        )
        try:
            code = child.wait(timeout=60)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=10)
            raise
    return code, stderr.read_text(encoding="utf-8", errors="replace"), calls_file


def _assert_dark_before_the_logout(calls_file: Path) -> None:
    """Every LED was switched off, and the TL shutter closed, after they were lit and before the logout."""
    import json

    calls = [tuple(c) for c in json.loads(calls_file.read_text(encoding="utf-8"))]
    logout = calls.index(("FakeMTB", "logout"))
    lit = max(i for i, c in enumerate(calls) if c == ("LED475", "set_on", "True"))
    for nm in (385, 430, 475, 511, 567, 630):
        offs = [i for i, c in enumerate(calls) if c == (f"LED{nm}", "set_on", "False")]
        assert any(lit < i < logout for i in offs), (
            f"LED {nm} not switched off before logout"
        )
    opened = calls.index(("MTBTLShutter", "move", "1", "30000"))
    closed = [
        i for i, c in enumerate(calls) if c == ("MTBTLShutter", "move", "2", "30000")
    ]
    assert any(opened < i < logout for i in closed), (
        "TL shutter not closed before logout"
    )


def test_process_exit_darkens_the_light_then_logs_out(tmp_path: Path) -> None:
    code, stderr, calls_file = _run_exit_child(tmp_path, _CHILD)
    assert code == 0, stderr
    _assert_dark_before_the_logout(calls_file)
    # The darkeners worked: nothing says the light may still be on.
    assert "LIGHT MAY STILL BE ON" not in stderr


#: A child whose MTB logout never returns, as the stand's did (#967, F8). Its
#: logout writes the calls file itself, since ``os._exit`` skips the ``atexit``
#: handler that ``_CHILD`` writes it from; the bound is 0.5 s, not 20.
_CHILD_HANGING_LOGOUT = (
    f"""
import faulthandler

faulthandler.dump_traceback_later({_CHILD_DUMP_AFTER_S}, exit=True)
"""
    + """
import json
import sys
import threading
from pathlib import Path

from smc.hardware import Microscope
from smc.hardware.backends.zeiss_mtb import session
from smc.hardware.profile import Profile
from smc.testing.fake_mtb import FakeMTB, fake_stand_config

out = Path(sys.argv[1])


class HangingLogout(FakeMTB):
    def logout(self):
        super().logout()
        out.write_text(
            json.dumps([list(map(str, c)) for c in self.calls]), encoding="utf-8"
        )
        threading.Event().wait()  # MTB's never returned


fake = HangingLogout()
swap = session.use_api_factory(lambda: fake)
swap.__enter__()  # never left: the process exits with the session open
session.LOGOUT_TIMEOUT_S = 0.5
profile = Profile.load(Path(sys.argv[2]))
cfg = fake_stand_config(profile.config_path(), out.parent)
mm = profile.micromanager.model_copy(update={"config": str(cfg)})
stand = Microscope.open(profile.model_copy(update={"micromanager": mm}))
stand.core.setProperty("Colibri", "LED", "475nm")
stand.core.setShutterOpen("Colibri", True)
stand.core.setShutterOpen("TLShutter", True)
assert fake.colibri.lit() == [475], fake.colibri.lit()
assert fake.changers["MTBTLShutter"].position() == 1  # "Open"
"""
)

#: A child that has printed its result to a redirected stdout (block-buffered)
#: and ends through ``_end_process``: ``os._exit`` skips the flush that the
#: interpreter's own exit makes. Called directly, not from ``atexit``: CPython
#: 3.13 already flushed the streams by the time its ``atexit`` handlers ran
#: (measured), and the older ones do not.
_CHILD_END_PROCESS = """
from smc.hardware.backends.zeiss_mtb import session

print("the command's result line")
session._end_process()
"""


def test_process_whose_logout_hangs_ends_with_an_error_after_the_light_is_cut(
    tmp_path: Path,
) -> None:
    code, stderr, calls_file = _run_exit_child(tmp_path, _CHILD_HANGING_LOGOUT)
    assert code == 1, stderr
    assert "MTB's logout did not return within 0.5 s" in stderr
    assert "Stop-Process -Name ZISProtocolServerx64" in stderr
    assert "ending the process without MTB's logout" in stderr
    assert "LIGHT MAY STILL BE ON" not in stderr
    _assert_dark_before_the_logout(calls_file)


def test_the_process_that_ends_without_the_logout_does_not_lose_what_it_printed(
    tmp_path: Path,
) -> None:
    code, stderr, _ = _run_exit_child(tmp_path, _CHILD_END_PROCESS)
    assert code == 1, stderr
    assert "ending the process without MTB's logout (exit code 1)" in stderr
    stdout = (tmp_path / "stdout.txt").read_text(encoding="utf-8", errors="replace")
    assert stdout == "the command's result line\n"


class _FailingLogout(FakeMTB):
    def logout(self) -> None:
        super().logout()
        raise MTBError("the logout was refused (fake)")


@pytest.fixture
def process_end(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the exit handler did to end the process, in order, instead of ending pytest (#967).

    A test that reaches ``MTBSession._at_interpreter_exit`` with a logout that
    does not return would end the pytest process with ``os._exit``, so every
    such test takes this fixture. It also cuts the bound to 0.2 s, for the tests
    whose logout hangs on purpose (a test whose logout returns sets a long one:
    a thread late by 0.2 s on a loaded runner would read as stuck, FM-44), and
    keeps ``logging.shutdown`` from closing pytest's own handlers.
    """
    events: list[str] = []
    monkeypatch.setattr(
        session, "_hard_exit", lambda code: events.append(f"exit {code}")
    )
    monkeypatch.setattr(
        session.logging, "shutdown", lambda: events.append("logging.shutdown")
    )
    monkeypatch.setattr(session, "LOGOUT_TIMEOUT_S", 0.2)
    return events


def _errors(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage() for r in records_of(caplog, "smc") if r.levelno == logging.ERROR
    ]


def _switched_off_before_the_logout(fake: FakeMTB) -> bool:
    calls = fake.calls
    logout = calls.index(("FakeMTB", "logout"))
    off = [i for i, c in enumerate(calls) if c[1] == "set_on" and c[2] is False]
    return len(off) == 6 and max(off) < logout


def _the_exit_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> list[Callable[[], None]]:
    """What ``shared()`` registers with ``atexit``, kept instead of registered: the test calls it."""
    registered: list[Callable[[], None]] = []
    monkeypatch.setattr(session.atexit, "register", registered.append)
    monkeypatch.setattr(session.atexit, "unregister", registered.remove)
    return registered


def test_a_logout_that_does_not_return_ends_the_process_after_the_darkeners(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
) -> None:
    fake = FakeMTB()
    fake.logout_hangs = True
    registered = _the_exit_handler(monkeypatch)
    try:
        with session.use_api_factory(lambda: fake):
            mtb = session.shared()
            mtb.led_controller("MTBFLLEDController")
            fake.colibri.led_list[2].on = True
            with caplog.at_level(logging.ERROR, logger="smc.hardware.zeiss_mtb"):
                registered[0]()
    finally:
        fake.logout_released.set()
    assert process_end == ["logging.shutdown", "exit 1"]
    assert _switched_off_before_the_logout(fake)
    hung, ending = _errors(caplog)
    assert "MTB's logout did not return within 0.2 s" in hung
    assert session.MTB_RECOVERY in hung
    assert "The light was switched off before the logout" in hung
    assert "ending the process without MTB's logout (exit code 1)" in ending


def _led_that_will_not_switch_off(fake: FakeMTB, mtb: session.MTBSession) -> None:
    fake.colibri.led_list[2].fail_off = True


def _darkener_that_fails(fake: FakeMTB, mtb: session.MTBSession) -> None:
    def fails() -> None:
        raise MTBError("the shutter did not move")

    mtb.register_darkener("TLShutter", fails)


def _darkener_that_is_interrupted(fake: FakeMTB, mtb: session.MTBSession) -> None:
    def interrupted() -> None:
        raise KeyboardInterrupt

    mtb.register_darkener("TLShutter", interrupted)


def _controller_that_cannot_list_its_leds(
    fake: FakeMTB, mtb: session.MTBSession
) -> None:
    def cannot() -> tuple[FakeLED, ...]:
        raise MTBError("the controller does not answer (fake)")

    fake.colibri.leds = cannot  # type: ignore[method-assign]


def _led_switch_off_that_is_interrupted(fake: FakeMTB, mtb: session.MTBSession) -> None:
    def interrupted(on: bool, timeout_ms: int) -> None:
        raise KeyboardInterrupt

    fake.colibri.led_list[2].set_on = interrupted  # type: ignore[method-assign]


@pytest.mark.parametrize(
    ("break_the_light", "interrupted"),
    [
        (_led_that_will_not_switch_off, False),
        (_darkener_that_fails, False),
        (_darkener_that_is_interrupted, True),
        (_led_switch_off_that_is_interrupted, True),
        (_controller_that_cannot_list_its_leds, False),
    ],
)
def test_a_logout_that_hangs_after_a_failed_switch_off_does_not_say_the_light_is_off(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    break_the_light: Callable[[FakeMTB, session.MTBSession], None],
    interrupted: bool,
) -> None:
    fake = FakeMTB()
    fake.logout_hangs = True
    registered = _the_exit_handler(monkeypatch)
    try:
        with session.use_api_factory(lambda: fake):
            mtb = session.shared()
            mtb.led_controller("MTBFLLEDController")
            fake.colibri.led_list[2].on = True
            break_the_light(fake, mtb)
            with caplog.at_level(logging.ERROR, logger="smc.hardware.zeiss_mtb"):
                if interrupted:
                    # The stop is raised after the logout; the process still ends.
                    with pytest.raises(KeyboardInterrupt):
                        registered[0]()
                else:
                    registered[0]()
    finally:
        fake.logout_released.set()
    assert process_end == ["logging.shutdown", "exit 1"]
    hung = next(e for e in _errors(caplog) if "did not return" in e)
    assert "The light was switched off" not in hung
    assert "The light may NOT be off" in hung
    assert "LIGHT MAY STILL BE ON" in hung


def test_a_logout_that_returns_does_not_end_the_process(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
) -> None:
    fake = FakeMTB()
    registered = _the_exit_handler(monkeypatch)
    # A logout that returns ends the wait at once: a long bound costs nothing,
    # and a thread late by 0.2 s on a loaded runner must not read as stuck.
    monkeypatch.setattr(session, "LOGOUT_TIMEOUT_S", 30.0)
    with session.use_api_factory(lambda: fake):
        session.shared()
        with caplog.at_level(logging.INFO, logger="smc.hardware.zeiss_mtb"):
            registered[0]()
    assert process_end == []
    assert fake.logouts == 1
    assert _errors(caplog) == []
    assert any(
        r.levelno == logging.INFO and r.getMessage() == "MTB logged out"
        for r in caplog.records
    )


def test_a_logout_that_fails_is_an_error_and_does_not_end_the_process(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
) -> None:
    fake = _FailingLogout()
    registered = _the_exit_handler(monkeypatch)
    monkeypatch.setattr(session, "LOGOUT_TIMEOUT_S", 30.0)  # it returns at once
    with session.use_api_factory(lambda: fake):
        session.shared()
        with caplog.at_level(logging.ERROR, logger="smc.hardware.zeiss_mtb"):
            registered[0]()
    assert process_end == []
    assert _errors(caplog) == [
        "MTB logout failed at exit: the logout was refused (fake)"
    ]


def test_closing_a_fake_stand_whose_logout_hangs_does_not_end_the_process(
    caplog: pytest.LogCaptureFixture, process_end: list[str]
) -> None:
    fake = FakeMTB()
    fake.logout_hangs = True
    try:
        with caplog.at_level(logging.ERROR, logger="smc.hardware.zeiss_mtb"):  # noqa: SIM117 - the block's exit logs
            with session.use_api_factory(lambda: fake):
                session.shared()
    finally:
        fake.logout_released.set()
    assert process_end == []
    (hung,) = _errors(caplog)
    assert "MTB's logout did not return within 0.2 s" in hung
    # The block forgot the session: the next one starts clean.
    second = FakeMTB()
    with session.use_api_factory(lambda: second):
        session.shared()
        assert second.logins == 1


def test_a_ctrl_c_during_the_logout_wait_is_raised_after_the_error_and_still_ends_the_process(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
) -> None:
    fake = FakeMTB()
    fake.logout_hangs = True
    registered = _the_exit_handler(monkeypatch)

    def interrupted(done: threading.Event, timeout_s: float) -> bool:
        raise KeyboardInterrupt

    monkeypatch.setattr(session, "_wait_for_logout", interrupted)
    try:
        with session.use_api_factory(lambda: fake):
            session.shared().led_controller("MTBFLLEDController")
            fake.colibri.led_list[0].on = True
            with (
                caplog.at_level(logging.ERROR, logger="smc.hardware.zeiss_mtb"),
                pytest.raises(KeyboardInterrupt),
            ):
                registered[0]()
    finally:
        fake.logout_released.set()
    assert process_end == ["logging.shutdown", "exit 1"]
    assert _switched_off_before_the_logout(fake)
    hung = _errors(caplog)[0]
    assert "MTB's logout was interrupted after" in hung
    # A healthy logout can be interrupted too: no fault is asserted.
    assert "may be stuck" in hung
    assert "is stuck" not in hung
    assert session.MTB_RECOVERY in hung


def test_a_logout_thread_the_interpreter_refuses_runs_the_logout_inline(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
) -> None:
    fake = FakeMTB()
    registered = _the_exit_handler(monkeypatch)

    def refused(self: threading.Thread) -> None:
        raise RuntimeError("can't create new thread at interpreter shutdown")

    with session.use_api_factory(lambda: fake):
        session.shared()
        with monkeypatch.context() as patch:
            patch.setattr(session.threading.Thread, "start", refused)
            with caplog.at_level(logging.WARNING, logger="smc.hardware.zeiss_mtb"):
                registered[0]()
    assert fake.logouts == 1
    assert process_end == []
    warnings = [
        r.getMessage()
        for r in records_of(caplog, "smc")
        if r.levelno == logging.WARNING
    ]
    assert len(warnings) == 1
    assert "could not start a thread for MTB's logout" in warnings[0]
    assert "can't create new thread at interpreter shutdown" in warnings[0]
    assert "it runs without a bound" in warnings[0]


def test_a_login_mtb_server_refuses_is_one_line_without_the_dotnet_trace(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FakeMTB()
    fake.unreachable = True
    with (
        session.use_api_factory(lambda: fake),
        caplog.at_level(logging.DEBUG, logger="smc.hardware.zeiss_mtb"),
        pytest.raises(MTBError) as caught,
    ):
        session.shared()
    text = str(caught.value)
    assert "\n" not in text
    assert "--->" not in text
    assert "Not possible to connect to MTB server" in text
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__
    assert fake.logins == 0
    assert any(
        r.levelno == logging.DEBUG and UNREACHABLE_TEXT in r.getMessage()
        for r in caplog.records
    )


def test_a_login_refused_for_another_reason_is_raised_as_it_is() -> None:
    fake = FakeMTB()
    fake.fail_next_login = True
    with session.use_api_factory(lambda: fake):
        with pytest.raises(MTBError, match="the stand is off"):
            session.shared()
        assert session.take_unreachable_diagnosis() is None


def _fake_zeiss_profile(tmp_path: Path) -> Profile:
    """The ``zeiss-observer7`` profile on its own ``.cfg`` without the PVCAM camera, as ``zeiss_fake_microscope`` builds it."""
    profile = Profile.load("zeiss-observer7")
    cfg = profile.config_path()
    assert cfg is not None
    stand_cfg = fake_stand_config(cfg, tmp_path)
    return profile.model_copy(
        update={
            "micromanager": profile.micromanager.model_copy(
                update={"config": str(stand_cfg)}
            )
        }
    )


def test_a_load_where_mtb_accepts_no_client_names_the_cause_and_the_recovery_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    profile = _fake_zeiss_profile(tmp_path)
    fake = FakeMTB()
    fake.unreachable = True
    with (
        session.use_api_factory(lambda: fake),
        caplog.at_level(logging.ERROR, logger="smc.hardware.zeiss_mtb"),
        pytest.raises(CoreError) as caught,
    ):
        Microscope.open(profile)
    message = str(caught.value)
    for label in (
        "XYStage",
        "Focus",
        "Piezo",
        "Objective",
        "Reflector",
        "Sideport",
        "Condenser",
        "TLShutter",
        "Colibri",
        "DefiniteFocus",
    ):
        assert label in message
    # The diagnosis is one line, with the recovery block on the lines after it
    # (#1039): once, however many devices failed.
    assert message.count(session.MTB_RECOVERY) == 1
    first, _, block = message.partition("\n")
    assert session.MTB_STUCK in first
    assert "Not possible to connect to MTB server" in first
    assert block == session.MTB_RECOVERY
    refused = [e for e in _errors(caplog) if "did not initialise" in e]
    assert len(refused) == 10
    for line in refused:
        assert "\n" not in line
        assert "--->" not in line
        assert "Not possible to connect to MTB server" in line
    assert fake.logins == 0


def test_a_load_that_fails_for_another_reason_carries_no_mtb_diagnosis(
    tmp_path: Path,
) -> None:
    profile = _fake_zeiss_profile(tmp_path)
    fake = FakeMTB()
    fake.absent = {"MTBStageAxisX"}
    with (
        session.use_api_factory(lambda: fake),
        pytest.raises(CoreError) as caught,
    ):
        Microscope.open(profile)
    assert "XYStage" in str(caught.value)
    assert "ZISProtocolServerx64" not in str(caught.value)


def test_a_diagnosis_of_an_earlier_unreachable_login_does_not_reach_a_later_failed_load(
    tmp_path: Path,
) -> None:
    profile = _fake_zeiss_profile(tmp_path)
    # The second open fails before any device logs in: nothing resets the state
    # but the first failed open's read of it.
    missing = profile.model_copy(
        update={
            "micromanager": profile.micromanager.model_copy(
                update={"config": str(tmp_path / "missing.cfg")}
            )
        }
    )
    fake = FakeMTB()
    fake.unreachable = True
    with session.use_api_factory(lambda: fake):
        with pytest.raises(CoreError, match="ZISProtocolServerx64"):
            Microscope.open(profile)
        with pytest.raises(CoreError) as caught:
            Microscope.open(missing)
    assert "configuration not found" in str(caught.value)
    assert "ZISProtocolServerx64" not in str(caught.value)


def test_the_unreachable_diagnosis_is_taken_once_and_forgotten_by_a_login() -> None:
    fake = FakeMTB()
    fake.unreachable = True
    with session.use_api_factory(lambda: fake):
        with pytest.raises(MTBError):
            session.shared()
        diagnosis = session.take_unreachable_diagnosis()
        assert diagnosis is not None
        assert "ZISProtocolServerx64" in diagnosis
        assert session.take_unreachable_diagnosis() is None
        with pytest.raises(MTBError):
            session.shared()
        fake.unreachable = False
        session.shared()
        assert session.take_unreachable_diagnosis() is None


def test_the_text_an_operator_reads_at_a_stuck_mtb_is_ascii() -> None:
    # A redirected command on Windows prints cp1252 with strict errors (FM-20).
    fake = FakeMTB()
    fake.unreachable = True
    with session.use_api_factory(lambda: fake):
        with pytest.raises(MTBError) as caught:
            session.shared()
        diagnosis = session.take_unreachable_diagnosis()
    assert diagnosis is not None
    assert session.MTB_RECOVERY.isascii()
    assert diagnosis.isascii()
    assert str(caught.value).isascii()
    # One line of cause, then the block, which has a line for each command (#1039).
    first, _, block = diagnosis.partition("\n")
    assert first.startswith(session.MTB_STUCK)
    assert block == session.MTB_RECOVERY
    assert "\n" not in str(caught.value)


def test_the_one_line_error_keeps_mtb_s_words_when_dotnet_wraps_them() -> None:
    # pythonnet may put a wrapper exception first: MTB's own words are then
    # on the line after ` ---> `, which the one-line error drops.
    wrapped = (
        "MTB: MTBConnection() failed: TargetInvocationException: the call failed\r\n"
        " ---> MTBException: Not possible to connect to MTB server\r\n"
        "   at ZEISS.MTB.Api.MTBConnection..ctor()"
    )

    def refuses() -> FakeMTB:
        fake = FakeMTB()

        def login() -> None:
            raise MTBError(wrapped)

        fake.login = login  # type: ignore[method-assign]
        return fake

    with session.use_api_factory(refuses):
        with pytest.raises(MTBError) as caught:
            session.shared()
        # The block's exit forgets the state: read it inside.
        diagnosis = session.take_unreachable_diagnosis()
    assert "\n" not in str(caught.value)
    assert "--->" not in str(caught.value)
    assert "Not possible to connect to MTB server" in str(caught.value)
    assert diagnosis is not None


def test_the_logout_is_bounded_by_default_at_20_seconds() -> None:
    # Every other test patches the bound: this one holds the value an exit runs with (D1).
    assert session.LOGOUT_TIMEOUT_S == 20.0


class _RecordingEvent(threading.Event):
    """An ``Event`` that keeps the ``timeout`` of every ``wait``."""

    def __init__(self) -> None:
        super().__init__()
        self.timeouts: list[float | None] = []

    def wait(self, timeout: float | None = None) -> bool:
        self.timeouts.append(timeout)
        return super().wait(timeout)


class _ClockedEvent(_RecordingEvent):
    """An unset ``Event`` whose ``wait`` advances a fake clock instead of sleeping.

    The count of slices then follows from the arithmetic alone: a real
    ``wait(0.05)`` on a loaded CI runner sleeps twice as long, and fewer slices
    fit in the bound (macOS py3.13 on #980 counted 3 where 6 were due).
    """

    def __init__(self) -> None:
        super().__init__()
        self.now_s = 0.0

    def monotonic(self) -> float:
        return self.now_s

    def wait(self, timeout: float | None = None) -> bool:
        assert timeout is not None, "an unbounded wait cannot be interrupted"
        self.timeouts.append(timeout)
        self.now_s += timeout
        return False


#: The two waits on a vendor call's thread: the logout's (#967) and the login's (#1039).
_THE_WAITS = ["_wait_for_logout", "_wait_for_login"]


@pytest.mark.parametrize("wait", _THE_WAITS)
def test_the_wait_for_the_logout_is_made_of_short_slices_so_that_ctrl_c_is_heard_on_windows(
    monkeypatch: pytest.MonkeyPatch, wait: str
) -> None:
    # FM-83: one long Event.wait is not interrupted by a Ctrl-C on Windows. The
    # login's wait, 60 s long, is the one that matters most.
    assert 0 < session._WAIT_SLICE_S <= 1.0
    # Binary-exact durations: 0.875 s is three slices of 0.25 s and one of 0.125 s.
    monkeypatch.setattr(session, "_WAIT_SLICE_S", 0.25)
    done = _ClockedEvent()
    monkeypatch.setattr(session, "time", SimpleNamespace(monotonic=done.monotonic))
    assert getattr(session, wait)(done, 0.875) is False
    assert done.timeouts == [0.25, 0.25, 0.25, 0.125]


@pytest.mark.parametrize("wait", _THE_WAITS)
def test_the_wait_for_the_logout_ends_when_the_logout_does(wait: str) -> None:
    done = _RecordingEvent()
    done.set()
    assert getattr(session, wait)(done, 30.0) is True
    assert len(done.timeouts) == 1


def test_the_bounded_logout_says_whether_it_returned(
    monkeypatch: pytest.MonkeyPatch, process_end: list[str]
) -> None:
    returning, hanging = FakeMTB(), FakeMTB()
    hanging.logout_hangs = True
    monkeypatch.setattr(session, "LOGOUT_TIMEOUT_S", 30.0)  # it returns at once
    with session.use_api_factory(lambda: returning):
        assert session.shared()._logout_bounded() is True
    monkeypatch.setattr(session, "LOGOUT_TIMEOUT_S", 0.2)
    try:
        with session.use_api_factory(lambda: hanging):
            assert session.shared()._logout_bounded() is False
            hanging.logout_released.set()  # the block's own exit logs out again
    finally:
        hanging.logout_released.set()
    assert process_end == []


def test_a_ctrl_c_after_the_logout_returned_is_raised_without_a_stuck_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
) -> None:
    fake = FakeMTB()
    registered = _the_exit_handler(monkeypatch)

    def interrupted_late(done: threading.Event, timeout_s: float) -> bool:
        assert done.wait(10)  # the logout has returned; the Ctrl-C comes after
        raise KeyboardInterrupt

    monkeypatch.setattr(session, "_wait_for_logout", interrupted_late)
    with session.use_api_factory(lambda: fake):
        session.shared()
        with (
            caplog.at_level(logging.INFO, logger="smc.hardware.zeiss_mtb"),
            pytest.raises(KeyboardInterrupt),
        ):
            registered[0]()
    assert fake.logouts == 1
    assert _errors(caplog) == []
    assert process_end == []
    assert any(r.getMessage() == "MTB logged out" for r in caplog.records)


class _InterruptedLogout(FakeMTB):
    def logout(self) -> None:
        super().logout()
        raise KeyboardInterrupt


def test_a_ctrl_c_in_a_logout_run_inline_is_raised_and_not_logged_as_a_failure(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
) -> None:
    fake = _InterruptedLogout()
    registered = _the_exit_handler(monkeypatch)

    def refused(self: threading.Thread) -> None:
        raise RuntimeError("can't create new thread at interpreter shutdown")

    with session.use_api_factory(lambda: fake):
        session.shared()
        with monkeypatch.context() as patch:
            patch.setattr(session.threading.Thread, "start", refused)
            with (
                caplog.at_level(logging.ERROR, logger="smc.hardware.zeiss_mtb"),
                pytest.raises(KeyboardInterrupt),
            ):
                registered[0]()
    assert _errors(caplog) == []
    assert process_end == []


class _Stream:
    """A standard stream that keeps what was flushed."""

    closed = False

    def __init__(self, name: str, events: list[str], *, fails: bool = False) -> None:
        self._name = name
        self._events = events
        self._fails = fails

    def flush(self) -> None:
        self._events.append(f"{self._name}.flush")
        if self._fails:
            raise ValueError("I/O operation on closed file (fake)")


def test_the_process_still_ends_when_a_step_before_the_exit_fails(
    monkeypatch: pytest.MonkeyPatch, process_end: list[str]
) -> None:
    # A handler whose flush fails (or a second Ctrl-C) must not leave the process
    # in the finalisation that hangs behind the stuck .NET thread.
    def broken() -> None:
        process_end.append("logging.shutdown")
        raise RuntimeError("a handler's flush failed (fake)")

    monkeypatch.setattr(session.logging, "shutdown", broken)
    monkeypatch.setattr(session.sys, "stdout", _Stream("stdout", process_end))
    monkeypatch.setattr(
        session.sys, "stderr", _Stream("stderr", process_end, fails=True)
    )
    with pytest.raises(RuntimeError, match="a handler's flush failed"):
        session._end_process()
    # Every step ran, a failing stream included, and the exit came last.
    assert process_end == [
        "logging.shutdown",
        "stdout.flush",
        "stderr.flush",
        "exit 1",
    ]
