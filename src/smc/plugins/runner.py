"""Running one plugin on one stand and recording what happened (m3 §1.8).

The runner is the path every plugin that moves a stage takes, so its outcomes
are safety-relevant:

* **Everything that needs no stand is checked first** (``check_ready``), and the
  capabilities before anything is written, so a stand that lacks the XY stage
  gets one error naming every missing capability and an untouched run document.
* **The ``running`` record is written before ``run``**: a crash then shows
  ``running``, which ``RunDocument.unusable`` reads as "interrupted", never as a
  result (FM-106).
* **An operator's Ctrl-C is recorded, then re-raised** (FM-71): it is a stop, not
  a result, and the CLI's own mapping to exit 130 must still see it. Any other
  exception is recorded ``failed`` and re-raised as it was, so a ``HardwareError``
  or a ``SafetyRefusedError`` reaches the CLI's exit-code mapping by its type
  (FM-64). Only ``StopRequested``, the plugin's own way out, is an outcome that
  returns.
* **The runner keeps no exception** in a local or an attribute beyond its
  ``except`` block, and the context holds no reference to the microscope: an
  exception kept where its traceback reaches it is a cycle that keeps the core
  alive until the cyclic collector (FM-92, FM-98).
"""

from __future__ import annotations

import logging
import os
import threading
import uuid
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from smc import __version__
from smc.hardware.capabilities import XYStage
from smc.hardware.errors import CapabilityMissingError
from smc.plugins.api import (
    Plugin,
    PluginParams,
    Progress,
    RunContext,
    ShownFrame,
    StopRequested,
    _Attempt,
)
from smc.plugins.errors import (
    ParamsError,
    RequirementsError,
    ResumeError,
    UpstreamError,
)
from smc.run.document import (
    ReadRecord,
    RunDocument,
    RunDocumentError,
    StageRecord,
    StageStatus,
    write_stage,
)

if TYPE_CHECKING:
    from smc.hardware.microscope import Microscope

__all__ = [
    "NOT_A_PLACE",
    "before_the_connection",
    "check_ready",
    "check_run_doc",
    "reachable_checkpoint",
    "run_plugin",
]

log = logging.getLogger("smc.plugins.runner")

_ABSENT = object()

#: The slots that hold no place in stage XY (timelapse §4.5 D60): a power-on that restarts XY
#: leaves them true. A slot this list does not name counts as one that does.
NOT_A_PLACE: frozenset[str] = frozenset(
    {"camera-calibration", "objective-offsets", "objective-shift", "timings"}
)


def check_ready(
    plugin: Plugin[Any, Any],
    doc: RunDocument,
    params: PluginParams,
    *,
    profile: str,
    dry_run: bool,
    resume: bool,
) -> None:
    """Refuse a run that cannot start, from the document alone.

    It touches neither hardware nor files, so the CLI calls it before it opens
    the stand (FM-30), and ``run_plugin`` calls it again on the document it
    loads.

    A plugin may name, in its class attribute ``resume_may_change`` (read with
    ``getattr``, as ``reuses_from`` is, so it is no member of the protocol), the
    parameters that say what one attempt does with the checkpoint rather than
    what the run measures: ``well-planes``' ``refocus_first`` is passed to one
    resume only (m5 §30.13.8 D90), and the next resume runs without it. Those
    keys are not compared.

    Raises:
        UpstreamError: A slot of ``reads`` is not usable (the first one, in
            the order of ``reads``).
        ResumeError: ``resume`` is true and the plugin has no record, its
            record is ``done``, its parameters or its profile differ, it
            was a dry run and this run is not, or it is stale (what it read
            has been produced again since its checkpoint was made).
    """
    for slot in plugin.reads:
        reason = doc.unusable(
            slot, profile=profile, dry_run=dry_run, reader=plugin.name
        )
        if reason is not None:
            raise UpstreamError(plugin.name, slot, reason)
    if not resume:
        return
    name = plugin.name
    record = doc.stages.get(name)
    if record is None:
        raise ResumeError(name, "nothing to resume")
    if record.status is StageStatus.done:
        raise ResumeError(name, f"{name} finished; run it without --resume")
    free = frozenset(getattr(plugin, "resume_may_change", ()))
    differing = [
        key
        for key in _differing_keys(record.params, params.model_dump(mode="json"))
        if key not in free
    ]
    if differing:
        raise ResumeError(
            name,
            f"the parameters differ from the run being resumed: {', '.join(differing)}",
        )
    if record.profile != profile:
        raise ResumeError(
            name,
            f"{name} was run on {record.profile}, this is {profile}; resume it "
            f"there, or run it without --resume",
        )
    if record.dry_run and not dry_run:
        # A dry run's checkpoint stands for work that was never done.
        raise ResumeError(name, f"{name} was a dry run; run it without --resume")
    if doc.is_stale(name):
        # The checkpoint was made against inputs that have been produced again:
        # resuming would finish the work on the new ones and record the whole run
        # as read from them, a false "current" (FM-106).
        raise ResumeError(
            name,
            f"{name} read its inputs from an earlier run, so its checkpoint no "
            f"longer matches them; run it without --resume",
        )


def before_the_connection(
    plugin: Plugin[Any, Any],
    doc: RunDocument,
    microscope: Microscope,
    *,
    resume: bool = False,
    params: PluginParams | None = None,
) -> tuple[StageRecord, ...]:
    """The records ``plugin`` would read whose places in XY are from before ``microscope`` was opened (timelapse §4.5 D60).

    ``()`` on every stand whose XY keeps its origin, in a dry run and offline. On the others a
    power-on may lie between the record and this connection, and moves every place in it with
    nothing that says so (#1038). Only slots the run would read: usable, and not
    ``NOT_A_PLACE``. The page refuses on them; the runner, whose every command is a connection
    of its own, warns.

    A ``resume`` goes on from the plugin's own record too: ``timelapse`` reads no slot, its
    positions are in its parameters and its checkpoint, and it would drive to them. A record a
    killed process left has no end, so its start is what is compared.

    So does a run afresh whose ``params`` hold the very places of that record (timelapse §4.5.5
    D75): a plugin names the parameters that hold places in its class attribute ``places_in``
    (read with ``getattr``, as ``reuses_from`` is). Places typed from a note, equal to no
    record, carry no date and are not judged. A name that is no field of ``params`` raises
    ``AttributeError``: a typo would switch the guard off without a word.
    """
    if (
        not microscope.profile.holder.xy_restarts_at_power_on
        or microscope.dry_run
        or microscope.is_offline
    ):
        return ()
    found: list[StageRecord] = []
    for slot in (*plugin.reads, *plugin.reads_optional):
        if slot in NOT_A_PLACE:
            continue
        record = doc.provider(slot, excluding=plugin.name)
        if (
            record is None
            or record.finished_utc is None
            or record.finished_utc >= microscope.opened_utc
            or doc.unusable(
                slot,
                profile=microscope.profile.microscope.name,
                dry_run=False,
                reader=plugin.name,
            )
            is not None
        ):
            continue
        found.append(record)
    own = doc.stages.get(plugin.name)
    if (
        own is not None
        and (resume or _same_places(plugin, own, params))
        and XYStage in plugin.requires
        and own.provides not in NOT_A_PLACE
        and (own.finished_utc or own.started_utc) < microscope.opened_utc
    ):
        found.append(own)
    return tuple(found)


def _same_places(
    plugin: Plugin[Any, Any], record: StageRecord, params: PluginParams | None
) -> bool:
    """Whether a parameter of ``plugin``'s ``places_in`` holds the places ``record`` was run with (D75); one that holds none is no match."""
    if params is None:
        return False
    names = tuple(getattr(plugin, "places_in", ()))
    given = {name: getattr(params, name) for name in names}
    dumped = params.model_dump(mode="json", include=set(names))
    return any(
        bool(given[name]) and dumped[name] == record.params.get(name) for name in names
    )


def check_run_doc(
    plugin: Plugin[Any, Any], params: PluginParams, run_doc: Path
) -> None:
    """Refuse a reuse whose source is the run document the run writes (F15, #626).

    A stage marks itself ``running`` in its own document before ``run`` starts,
    and that replaces the record of the same stage, which is the very record a
    reuse of the plugin's own slot would copy: ``from_run_doc`` naming
    ``--run-doc`` found its own ``running`` stage, refused, and left the
    document's calibration ``failed``, so the morning's measurement was gone. The
    refusal has to come before the first write, so it is a check of the parameters
    against the path, which ``check_ready`` (a document object, no path) cannot be.

    A plugin declares the fields in its class attribute ``reuses_from`` (read with
    ``getattr``, as ``offline`` is, so it is no member of the protocol). A plugin
    that reads *another* stage of another document (``scan-plan``'s calibration)
    declares nothing: its own document is its default. A declared name that is no
    field of ``params`` raises ``AttributeError``: a typo would switch the guard off
    without a word.

    A reader of another slot whose record rests on the slot the stage replaces is
    such a reader too (m3 §28.7): ``scan-plan``'s ``fields_from`` reads a ``route``
    made from the very plan the stage's ``running`` record replaces, so the route
    turns stale and the plan is lost. It declares the field in ``reuses_from`` and
    the slot it reads in the optional class attribute ``reuse_slots`` (field to
    slot; a field absent from it reads the plugin's own slot), and the refusal
    names that slot. A ``reuse_slots`` key that ``reuses_from`` does not declare
    raises ``AttributeError``, as a misspelt ``reuses_from`` name does.

    It writes nothing and touches no hardware; it only asks the file system whether
    two names are one file, so the CLI calls it before the stand opens (FM-30).

    Raises:
        ParamsError: A declared field names ``run_doc``. The path is said as typed,
            never resolved (FM-50).
    """
    reuses = tuple(getattr(plugin, "reuses_from", ()))
    slots: Mapping[str, str] = getattr(plugin, "reuse_slots", {})
    stray = [field for field in slots if field not in reuses]
    if stray:
        raise AttributeError(
            f"{plugin.name}'s reuse_slots names {', '.join(stray)}, which its "
            f"reuses_from does not declare"
        )
    for field in reuses:
        value = getattr(params, field)
        if value is None or not _same_file(Path(value), run_doc):
            continue
        slot = slots.get(field, plugin.provides)
        where = Path(value).as_posix()
        if slot == plugin.provides:
            text = (
                f"{field} names the run document this run writes ({where}), where "
                f"this run replaces the {plugin.provides} it would copy: name a copy "
                f"of it or another run document (nothing was written)"
            )
        else:
            text = (
                f"{field} names the run document this run writes ({where}), where "
                f"this run replaces the {plugin.provides} that its {slot} was made "
                f"from: name a copy of it or another run document (nothing was "
                f"written)"
            )
        raise ParamsError(plugin.name, (text,))


def _same_file(first: Path, second: Path) -> bool:
    """Whether two names are one file, whichever way each is spelt (FM-24).

    Two files that exist are compared with ``samefile``, which sees a relative and
    an absolute name, a link, and a volume that folds case. A file that is not there
    yet (the run document the first write would create) has no identity to
    compare, so the names are resolved and compared, and folded where the platform
    folds them. The file system may fail to answer, on Windows a share that dropped
    raises from ``resolve`` too (FM-116), and Python 3.10 and 3.11 raise
    ``ValueError`` from it for a path with a NUL, which the page's text field can
    hold: the answer is then no, since the run document was read a moment ago and is
    written a moment later, and says so in its own words if the drop lasts.
    """
    try:
        if first.exists() and second.exists():
            return first.samefile(second)
        return os.path.normcase(first.resolve()) == os.path.normcase(second.resolve())
    except (OSError, ValueError):
        return False


def reachable_checkpoint(
    name: str, doc: RunDocument, *, profile: str, dry_run: bool
) -> StageStatus | None:
    """The status of ``name``'s record when a run afresh would drop a checkpoint ``--resume`` can reach.

    A page that has no ``--resume`` must not start a stopped stage over the work
    the stop saved (#252): an hours-long scan is lost by one click, and no command
    brings it back. It protects only what ``--resume`` could continue, so it uses
    the three tests of ``check_ready`` that need no ``params`` (the profile, a
    dry run's checkpoint for a real run, a stale record); a checkpoint that
    ``--resume`` would refuse anyway is replaced as it always was. The parameters
    are not compared: a stage stopped on purpose is lost by a changed ``step`` as
    surely as by an unchanged one. ``running`` is not covered: it is the run
    itself, or a process that died, and ``unusable`` already says so.

    It touches neither hardware nor files, like ``check_ready``.

    "Reachable" is what the document can tell, not what the plugin will accept: a
    plugin may still refuse on resume (``scan`` when frame files were moved out of
    its run folder, a checkpoint its model no longer reads), and the page then
    stays blocked while ``smc run`` without ``--resume`` is the only way out.

    Returns:
        ``StageStatus.stopped`` or ``StageStatus.failed``, or ``None`` when there
        is no such record, no checkpoint, or ``--resume`` would refuse it.
    """
    record = doc.stages.get(name)
    if (
        record is None
        or record.status not in (StageStatus.stopped, StageStatus.failed)
        or record.checkpoint is None
        or record.profile != profile
        or (record.dry_run and not dry_run)
        # The dearest test last: it walks what the record read.
        or doc.is_stale(name)
    ):
        return None
    return record.status


def run_plugin(
    plugin: Plugin[Any, Any],
    microscope: Microscope,
    params: PluginParams,
    run_doc: Path,
    *,
    resume: bool = False,
    on_progress: Callable[[Progress], None] | None = None,
    stop: threading.Event | None = None,
    plugin_version: str | None = None,
    preset: str | None = None,
    on_frame: Callable[[ShownFrame], None] | None = None,
) -> StageRecord:
    """Run ``plugin`` on ``microscope`` and record the outcome in ``run_doc``.

    ``preset`` is the name of the preset that gave ``params`` their values
    (m5 §10.4). It goes into the first record, and every later record of the
    run is a copy of it, so a checkpoint and a stop name it too.

    ``on_frame`` receives the frames the plugin hands to ``ctx.show_frame``,
    uncopied (m3 §25.3); it is given to the context and to nothing else. The
    plate page passes one to show a scan's fields as they come; ``smc run``
    passes none, so a plugin's ``show_frame`` builds nothing there.

    Returns:
        The stage's record: ``done`` with its result, or ``stopped`` when the
        plugin ended with ``StopRequested`` (a stop is an outcome, not an
        error).

    Raises:
        TypeError: ``params`` is not an instance of ``plugin.Params``, or the
            plugin returned something that is not its ``Result``.
        UpstreamError, ResumeError: ``check_ready`` refused the run.
        RequirementsError: The stand lacks capabilities; nothing was written.
        RunDocumentError: The document cannot be read (it is left as it is) or
            written; for the ``done`` write, ``record`` holds the result.
        KeyboardInterrupt: Recorded ``stopped``, then re-raised.
        BaseException: Whatever ``plugin.run`` raised, recorded ``failed``,
            then re-raised unchanged.
    """
    if not isinstance(params, plugin.Params):
        raise TypeError(
            f"{plugin.name} takes {plugin.Params.__name__}, not {type(params).__name__}"
        )
    profile = microscope.profile.microscope.name
    dry_run = microscope.dry_run
    doc = RunDocument.load_or_new(run_doc)
    check_ready(plugin, doc, params, profile=profile, dry_run=dry_run, resume=resume)
    for old in before_the_connection(
        plugin, doc, microscope, resume=resume, params=params
    ):
        log.warning(
            "%s uses %s, which %s measured at %s, before this connection: this stand's XY "
            "restarts at each power-on, so if it was switched off since, every position in "
            "it is wrong; %s then",
            plugin.name,
            old.provides,
            old.plugin,
            f"{old.finished_utc or old.started_utc:%Y-%m-%d %H:%M:%S} UTC",
            # Its own places are not made right by running it again.
            "register the plate and choose its places again"
            if old.plugin == plugin.name
            else f"run {old.plugin} again",
        )
    check_run_doc(plugin, params, run_doc)
    _require(plugin, microscope)

    previous = doc.stages.get(plugin.name)
    checkpoint = previous.checkpoint if resume and previous is not None else None
    if (
        not resume
        and previous is not None
        and previous.checkpoint is not None
        and previous.status in (StageStatus.stopped, StageStatus.failed)
    ):
        log.info(
            "%s: the previous attempt (%s) saved a checkpoint; --resume would "
            "continue it, and this run starts afresh",
            plugin.name,
            previous.status.value,
        )
    running = StageRecord(
        plugin=plugin.name,
        provides=plugin.provides,
        attempt=uuid.uuid4().hex,
        status=StageStatus.running,
        started_utc=datetime.now(timezone.utc),
        profile=profile,
        dry_run=dry_run,
        smc_version=__version__,
        plugin_version=plugin_version,
        params=params.model_dump(mode="json"),
        checkpoint=checkpoint,
        reads=_reads_of(plugin, doc, profile=profile, dry_run=dry_run),
        preset=preset,
        offline=microscope.is_offline,
    )
    # Before any hardware is touched: a failure here ends the run.
    write_stage(run_doc, running)

    attempt = _Attempt(running)
    ctx = RunContext(
        plugin=plugin.name,
        run_doc=run_doc,
        dry_run=dry_run,
        snapshot=doc,
        attempt=attempt,
        reads=plugin.reads,
        reads_optional=plugin.reads_optional,
        resumed=checkpoint,
        stop=stop if stop is not None else threading.Event(),
        on_progress=on_progress,
        on_frame=on_frame,
    )
    try:
        result = plugin.run(microscope, params, ctx)
        if not isinstance(result, plugin.Result):
            raise TypeError(
                f"{plugin.name} returned {type(result).__name__}, not "
                f"{plugin.Result.__name__}"
            )
        dumped = result.model_dump(mode="json")
    except StopRequested:
        stopped = _ended(attempt.record, StageStatus.stopped)
        write_stage(run_doc, stopped)
        return stopped
    except KeyboardInterrupt:
        _record_outcome(
            run_doc,
            _ended(
                attempt.record, StageStatus.stopped, error="KeyboardInterrupt: Ctrl-C"
            ),
        )
        raise
    except BaseException as exc:
        # The line, not the error: nothing below may keep it (FM-98).
        line = _error_line(exc)
        _record_outcome(run_doc, _ended(attempt.record, StageStatus.failed, error=line))
        raise
    done = _ended(attempt.record, StageStatus.done, result=dumped)
    # A failure here raises with `record` set to this record: the stage ran, and
    # the caller can still show the result (FM-34).
    write_stage(run_doc, done)
    return done


def _require(plugin: Plugin[Any, Any], microscope: Microscope) -> None:
    """Every capability of ``requires`` that the stand lacks, named at once.

    Nothing has been written when this raises. The detail of each is the
    message ``microscope.require`` gives, which points at ``[roles.assign]``.
    """
    missing = [
        capability for capability in plugin.requires if not microscope.has(capability)
    ]
    if not missing:
        return
    details: list[str] = []
    for capability in missing:
        try:
            microscope.require(capability)
        except CapabilityMissingError as exc:
            details.append(str(exc))
    raise RequirementsError(
        plugin.name, tuple(c.__name__ for c in missing), tuple(details)
    )


def _reads_of(
    plugin: Plugin[Any, Any], doc: RunDocument, *, profile: str, dry_run: bool
) -> dict[str, ReadRecord | None]:
    """Which attempt of which provider each slot is read from, as of now.

    ``check_ready`` found every slot of ``reads`` usable. An optional slot that is
    not usable is recorded as ``None``, which is also what the context answers
    ``upstream_or_none`` with, and logged with its reason. Every read leaves the
    plugin's own record out (m3 §24 D8), as ``check_ready`` and the context do,
    so the record names the provider the plugin really read (FM-111).
    """
    reads: dict[str, ReadRecord | None] = {}
    for slot in plugin.reads:
        reads[slot] = _read_of(doc, slot, plugin.name)
    for slot in plugin.reads_optional:
        reason = doc.unusable(
            slot, profile=profile, dry_run=dry_run, reader=plugin.name
        )
        if reason is None:
            reads[slot] = _read_of(doc, slot, plugin.name)
        else:
            reads[slot] = None
            # Nothing provides it: the normal state of a stand before its first
            # registration or calibration, and the plugin's own ``assumed`` says
            # what it did without. A provider that exists and cannot be used (failed,
            # stale, another stand, a dry run) is something the operator can fix: a
            # notice. The level is decided from the field, never from the reason's
            # words (FM-155; m5 §23 D8).
            level = (
                logging.DEBUG
                if doc.provider(slot, excluding=plugin.name) is None
                else logging.INFO
            )
            log.log(level, "%s: not using %s: %s", plugin.name, slot, reason)
    return reads


def _read_of(doc: RunDocument, slot: str, reader: str) -> ReadRecord:
    provider = doc.provider(slot, excluding=reader)
    if provider is None:  # unreachable once the slot is usable
        raise UpstreamError(
            "the runner",
            slot,
            f"the run document has no {slot}; smc run --list shows which plugin "
            f"provides it",
        )
    return ReadRecord(plugin=provider.plugin, attempt=provider.attempt)


def _ended(
    record: StageRecord,
    status: StageStatus,
    *,
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> StageRecord:
    """``record`` as it ends: finished now, the checkpoint kept unless the stage is ``done``."""
    return record.model_copy(
        update={
            "status": status,
            "finished_utc": datetime.now(timezone.utc),
            "result": result,
            "error": error,
            "checkpoint": None if status is StageStatus.done else record.checkpoint,
        }
    )


def _record_outcome(run_doc: Path, record: StageRecord) -> None:
    """Write the outcome of a run that ends in an exception; its failure is only logged.

    The exception in flight is what the caller must see: a write that fails
    here must not replace it. The document then still says ``running``, which
    ``unusable`` reads as interrupted.
    """
    try:
        write_stage(run_doc, record)
    except RunDocumentError as exc:
        # Text, never the error: a kept record keeps its traceback (FM-92).
        log.error(
            "%s: the outcome (%s) could not be written to the run document: %s",
            record.plugin,
            record.status.value,
            str(exc),
        )


def _error_line(error: BaseException) -> str:
    """``<Type>: <message>`` on one line, for the record's ``error``."""
    try:
        message = " ".join(str(error).split())
    except Exception:  # a message that cannot be printed is not worth losing the run
        message = ""
    name = type(error).__name__
    return f"{name}: {message}" if message else name


def _differing_keys(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """The parameter keys on which two dumped parameter sets differ, sorted."""
    return sorted(
        key
        for key in old.keys() | new.keys()
        if old.get(key, _ABSENT) != new.get(key, _ABSENT)
    )
