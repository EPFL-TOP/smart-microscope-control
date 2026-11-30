"""Prototype: a marimo notebook as a front over smc, on the 10x -> 40x workflow.

Not part of the project: a front over the stand, to try and discuss in #632, kept on
the branch proto/marimo-workflow and not meant to be merged (see README.md).

smc's facade drives the demo stand (Micro-Manager's demo devices); the demo camera's
pixels are replaced by `synth_40x.py`, which renders a 40x field anywhere from the
real 40x tiling and the 10x scan of 2026-11-24. `low-mag-survey` proposes the fields,
the cell model runs on each field as it arrives, and the person scores each image and
each detection into the review file of `docs/design/analysis.md` §2.

What is smc and what is a stand-in is said in the last section.
"""

import marimo

__generated_with = "0.26.0"
app = marimo.App(width="full", app_title="10x -> 40x with smc (prototype)")

with app.setup:
    import base64
    import collections
    import hashlib
    import html
    import io
    import json
    import logging
    import os
    import weakref
    from datetime import datetime, timezone
    from pathlib import Path

    import anywidget
    import marimo as mo
    import numpy as np
    import synth_40x as syn
    import tifffile
    import traitlets
    from PIL import Image, ImageDraw, ImageFont

    from smc.data import Scan, load_scan
    from smc.hardware import Microscope
    from smc.hardware.capabilities import Camera, ObjectiveTurret, XYStage
    from smc.hardware.profile import Profile
    from smc.inference import DEFAULT_MODEL_NAME, ModelError, load_model, model_card
    from smc.plugins.nis_export.format import NisPosition, decode, encode
    from smc.plugins.slots import ScanFrame
    from smc.plugins.slots.scan_plan import PlannedField
    from smc.run.files import write_atomically
    from smc.selection.api import SelectionInput
    from smc.selection.registry import orderer, selector

    # The demo's own run folder: acquired 40x frames, the model's boxes, the review.
    WORK = Path(os.environ.get("SMC_DEMO_WORK", Path(__file__).parent / "__work__"))
    WELLS = tuple(syn.RUN_40X)  # the 40x datasets present
    TAGS = ("out-of-focus", "bubble", "droplet", "wall", "debris")
    CLASS_COLOURS = {"single": "#30d158", "doublet": "#ff9f0a", "debris": "#ff453a"}
    # The model keeps its boxes from this score up; the slider only hides weaker ones.
    SCORE_FLOOR = 0.3
    OBJECTIVE_40X = "Nikon 40X Plan Fluor ELWD"  # the demo turret's 40x
    OPEN_STANDS = []  # closed when the stand is opened again (a new well)

    # The console: smc's own log lines, and the demo's lines that name each smc call.
    log = logging.getLogger("demo")
    CONSOLE = collections.deque(maxlen=500)

    class _ToConsole(logging.Handler):
        """A log handler that keeps its own lines.

        A reload of the notebook then leaves no handler that looks up a namespace
        marimo has cleared.
        """

        def __init__(self, lines):
            super().__init__()
            self.lines = lines

        def emit(self, record):
            self.lines.append(
                (
                    datetime.now().strftime("%H:%M:%S"),
                    record.name,
                    record.levelname,
                    record.getMessage(),
                )
            )

    # The loggers live as long as the process: a reload replaces the handler, never adds one.
    for _name in ("smc", "demo"):
        _logger = logging.getLogger(_name)
        _logger.setLevel(logging.INFO)
        for _old in [
            h
            for h in _logger.handlers
            # marimo renames a private name of the setup cell (_cell_setup_ToConsole).
            if type(h).__name__.endswith("ToConsole")
        ]:
            _logger.removeHandler(_old)
        _logger.addHandler(_ToConsole(CONSOLE))


@app.cell(hide_code=True)
def _():
    mo.md(r"""
    # 10x → 40x with smc

    A prototype of a front over smc (#632), with no microscope. smc proposes 40x fields on a real 10x scan, drives a
    mock stand to image them, runs the cell model on each, and records what you think
    of each image and each detection. The 40x frames are rendered from the real 40x
    tiling of the same well (`synth_40x.py`).
    """)


@app.cell(hide_code=True)
def _():
    mo.md(r"""
    ### Two ways to look at it

    - **The notebook** (this page, `marimo edit`): every cell's code is here, folded or
      open. Change a value or a function and the cells that depend on it run again, in
      the order the data flows; nothing else does. Open a folded cell with its `‹›`.
    - **The web app** (the *app view*, toggled with **Ctrl/Cmd + .** or the button at the
      bottom right; or `marimo run workflow.py` for a page that shows nothing else): the
      same cells, their outputs only, in order, as a tool for someone who never reads
      the code.

    Both run on the same Python process: a click in the app view moves the same mock
    stand and writes the same review as in the notebook.
    """)


@app.cell(hide_code=True)
def _():
    # The data this demo reads: the 2026-11-24 datasets from the lab's share (README.md).
    _missing = ([] if syn.RUN_10X.exists() else ["`2026-11-24-10x-4wells`"]) + (
        [] if WELLS else ["`2026-11-24-40x-C3` or `2026-11-24-40x-C4`"]
    )
    mo.stop(
        bool(_missing),
        mo.callout(
            mo.md(
                f"**The scans are not here**: {' and '.join(_missing)}, looked for under "
                f"`{syn.DATA}`. Get the zips from the lab share's `smc-datasets` folder, "
                "unzip them under `local/` and check them (`smc dataset check`), as "
                "this folder's `README.md` says; or set `SMC_DATASETS` to where they are."
            ),
            kind="danger",
        ),
    )
    data_ok = True
    return (data_ok,)


@app.cell(hide_code=True)
def _():
    mo.md(r"""
    ## 1 · The scan and its candidates

    Pick a well. `low-mag-survey` proposes 40x fields on its 10x frames, and the
    `nearest` orderer draws a path through them.
    """)


@app.function
def scan_of_well(scan, well):
    """The scan restricted to one well: low-mag-survey reads every well of its scan."""
    plan = scan.plan.model_copy(
        update={
            "wells": (well,),
            "fields": tuple(f for f in scan.plan.fields if f.well == well),
        }
    )
    result = scan.result.model_copy(
        update={
            "frames": tuple(f for f in scan.result.frames if f.well == well),
            "failed": (),
        }
    )
    return Scan.from_results(
        scan.run_dir,
        scan.document,
        plan=plan,
        result=result,
        cells_result=None,
        cells=None,
    )


@app.function
def propose(well, fields_per_well, wall_margin_um):
    """low-mag-survey on one well of the 10x scan, ordered by `nearest`; cached on disk.

    The fields have the 40x footprint (the 40x scan's camera), as `route` gives a
    selector when asked to image with another objective. Positions are in the 10x
    stage frame. About 80 s a well the first time.
    """
    key = f"{well}-{fields_per_well}-{wall_margin_um:g}"
    path = WORK / "proposals" / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    s10 = load_scan(syn.RUN_10X)
    s40 = load_scan(syn.RUN_40X[well])
    one = scan_of_well(s10, well)
    inp = SelectionInput(
        scan=one,
        labels=("single",),
        fields_per_well=fields_per_well,
        wall_margin_um=wall_margin_um,
        exclude_centre_um=0.0,
        objective=s40.result.objective,
        matrix_um_per_px=s40.matrix_um_per_px,
        image_shape_px=s40.image_shape_px,
    )
    sel = selector("low-mag-survey")
    choices = list(sel.select(inp, sel.Params()))
    ordr = orderer("nearest")
    order = list(ordr.order(choices, inp, ordr.Params()))
    stops = [
        {
            "stop": f"{well}_s{k:02d}",
            "x_um": choices[i].x_um,
            "y_um": choices[i].y_um,
            "score": choices[i].score,
            "measures": dict(choices[i].measures),
        }
        for k, i in enumerate(order)
    ]
    write_atomically(path, json.dumps(stops, indent=2).encode("utf-8"))
    return stops


@app.cell
def _(data_ok):
    data_ok  # nothing runs without the scans
    well_pick = mo.ui.dropdown(options=list(WELLS), value=WELLS[0], label="well")
    n_fields = mo.ui.slider(5, 40, value=15, step=1, label="fields per well")
    margin = mo.ui.number(value=800, step=100, label="wall margin (µm)")
    mo.hstack([well_pick, n_fields, margin], justify="start")
    return margin, n_fields, well_pick


@app.cell
def _(margin, n_fields, well_pick):
    well = well_pick.value
    with mo.status.spinner(
        title=f"low-mag-survey on {well} (about 80 s the first time, cached after)"
    ):
        stops = propose(well, int(n_fields.value), float(margin.value))
    s40 = load_scan(syn.RUN_40X[well])
    est = syn.cached(f"offset_{well}", lambda: syn.estimate_offset(well)).item()
    offset = (float(est["offset"][0]), float(est["offset"][1]))
    log.info(
        "low-mag-survey on %s: %d candidate 40x fields, ordered by nearest",
        well,
        len(stops),
    )
    mo.md(
        f"**{len(stops)} candidate 40x fields** in {well}. The 40x↔10x offset, "
        f"measured on the overlaps by `synth_40x`: dx = {offset[0]:.1f} µm, "
        f"dy = {offset[1]:.1f} µm."
    )
    return offset, s40, stops, well


@app.cell(hide_code=True)
def _():
    mo.md(r"""
    ## 2 · Interactive viewer

    **Click the 10x mosaic** and smc moves the stage there and snaps at 40x: on a
    candidate, that candidate; anywhere else, a free field. **Next** follows the path.
    The right panel shows the last field imaged and, below it, what smc did.
    """)


@app.class_definition
class PlanImage(anywidget.AnyWidget):
    """The 10x mosaic with the candidate 40x fields, the path, and what became of each.

    A click sends its mosaic pixel and a sequence number (`click_seq`), so that Python
    acts on each click once, whatever else re-runs.
    """

    _esm = r"""
    function render({ model, el }) {
      const NS = "http://www.w3.org/2000/svg";
      const wrap = document.createElement("div");
      wrap.style.cssText = "position:relative;display:inline-block;max-width:100%;";
      const img = document.createElement("img");
      img.style.cssText = "display:block;cursor:crosshair;max-width:100%;";
      const svg = document.createElementNS(NS, "svg");
      svg.style.cssText = "position:absolute;left:0;top:0;width:100%;height:100%;pointer-events:none;";
      wrap.append(img, svg);
      el.append(wrap);
      const COLOURS = {proposed: "#ffd60a", acquired: "#64d2ff", wanted: "#30d158",
                       "not-wanted": "#ff453a", unsure: "#ff9f0a"};
      function el_(tag, attrs) {
        const e = document.createElementNS(NS, tag);
        for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
        return e;
      }
      function draw() {
        svg.innerHTML = "";
        if (!img.naturalWidth) return;
        svg.setAttribute("viewBox", `0 0 ${img.naturalWidth} ${img.naturalHeight}`);
        const path = model.get("path");
        if (path.length > 1) {
          svg.append(el_("polyline", {points: path.map(p => p.join(",")).join(" "),
            fill: "none", stroke: "rgba(255,255,255,0.6)", "stroke-width": 1.2,
            "stroke-dasharray": "4 3", "vector-effect": "non-scaling-stroke"}));
        }
        const current = model.get("current");
        for (const f of model.get("fields")) {
          const colour = COLOURS[f.state] || "#ffffff";
          const on = f.id === current;
          svg.append(el_("polygon", {points: f.pts.map(p => p.join(",")).join(" "),
            fill: on ? "rgba(255,255,255,0.22)" : "none", stroke: on ? "#ffffff" : colour,
            "stroke-width": on ? 3 : 1.5, "vector-effect": "non-scaling-stroke"}));
          if (f.label) {
            const t = el_("text", {x: f.pts[0][0], y: f.pts[0][1] - 3, fill: colour,
              "font-size": 22, "font-family": "sans-serif"});
            t.textContent = f.label;
            svg.append(t);
          }
        }
      }
      function setSrc() { img.src = model.get("src"); img.style.width = model.get("width") + "px"; }
      img.onload = draw;
      img.addEventListener("click", (e) => {
        const r = img.getBoundingClientRect();
        const x = (e.clientX - r.left) * img.naturalWidth / r.width;
        const y = (e.clientY - r.top) * img.naturalHeight / r.height;
        model.set("click", [x, y]);
        model.set("click_seq", model.get("click_seq") + 1);
        model.save_changes();
      });
      model.on("change:src", setSrc);
      model.on("change:width", setSrc);
      for (const k of ["fields", "path", "current"]) model.on("change:" + k, draw);
      setSrc();
    }
    export default { render };
    """
    src = traitlets.Unicode("").tag(sync=True)
    width = traitlets.Int(760).tag(sync=True)
    fields = traitlets.List([]).tag(sync=True)
    path = traitlets.List([]).tag(sync=True)
    current = traitlets.Unicode("").tag(sync=True)
    click = traitlets.List([]).tag(sync=True)
    click_seq = traitlets.Int(0).tag(sync=True)


@app.class_definition
class SynthCamera:
    """The demo stand's camera, its pixels replaced by synth_40x at the stage's position.

    `snap()` calls the demo camera first, so the stand's lock, halt and motion guard
    apply as on any stand; it then reads the XY stage and renders the 40x field that
    lies there. The stage stands in the 40x scan's frame: the 10x content is at the
    stage position plus the offset synth_40x measured. Installed with
    `Microscope.override`, the hook smc gives a synthetic camera.
    """

    def __init__(self, inner, stand, well, offset, s40):
        self.inner = inner
        self._stand = weakref.ref(stand)
        self.well, self.offset, self.s40 = well, offset, s40
        self.last_tiles = 0

    def snap(self):
        self.inner.snap()
        p = self._stand().require(XYStage).position_um()
        target = (
            round(p.x_um + self.offset[0], 1),
            round(p.y_um + self.offset[1], 1),
        )
        r = syn.synthesize(
            self.well, target, self.offset, 1, -1, 40.0, True, 0.0, True, True
        )
        self.last_tiles = len(r["used"])
        log.info(
            "camera: frame rendered by synth_40x from %d real 40x tiles, not imaged",
            self.last_tiles,
        )
        # Flat-corrected camera counts (about 1250 to 2100 here), the camera's dtype.
        return np.clip(np.rint(r["field"]), 0, 65535).astype(np.uint16)

    def exposure_ms(self):
        return self.inner.exposure_ms()

    def set_exposure_ms(self, value_ms):
        return self.inner.set_exposure_ms(value_ms)

    def image_shape(self):
        return tuple(self.s40.image_shape_px)

    def bit_depth(self):
        return 16

    def pixel_size_um(self):
        return self.s40.pixel_size_um


@app.cell
def _(offset, s40, well):
    # The mock stand: smc's facade on Micro-Manager's demo devices, with the camera's
    # pixels from synth_40x. One per well (the offset and the tiling are the well's).
    for _old in OPEN_STANDS:
        _old.close()
    OPEN_STANDS.clear()
    stand = Microscope.open(Profile.demo(), dry_run=False)
    OPEN_STANDS.append(stand)
    stand.override(Camera, SynthCamera(stand.require(Camera), stand, well, offset, s40))
    log.info(
        "Z is not moved: the demo stand's soft limits are ±1000 µm, and the 40x "
        "scans ran at a fixed Z (PFS off); the export keeps the nearest real frame's Z"
    )
    return (stand,)


@app.function
def png_data_url(a):
    v = a[np.isfinite(a)]
    lo, hi = np.percentile(v, [0.5, 99.5])
    u8 = (
        np.clip((np.nan_to_num(a, nan=lo) - lo) / max(hi - lo, 1e-9), 0, 1) * 255
    ).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(u8).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


@app.function
def frame_png(pixels, width_px, boxes=()):
    """A 40x frame as a PNG `width_px` wide, with boxes drawn (labels on a dark band)."""
    img = Image.fromarray(
        (syn.stretch(pixels.astype(np.float32)) * 255).astype(np.uint8)
    ).convert("RGB")
    k = width_px / img.width
    img = img.resize((width_px, round(img.height * k)))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=13)
    for b in boxes:
        r0, c0, r1, c1 = (v * k for v in b["box_px"])
        colour = CLASS_COLOURS.get(b["label"], "#64d2ff")
        draw.rectangle([c0, r0, c1, r1], outline=colour, width=2)
        text = f"{b['label']} {b['score']:.2f}"
        top = max(0, r0 - 16)
        draw.rectangle(
            [c0, top, c0 + draw.textlength(text, font=font) + 6, top + 16],
            fill=(0, 0, 0),
        )
        draw.text((c0 + 3, top + 1), text, fill=colour, font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@app.function
def footprint_px(x_um, y_um, s40, frame):
    """The corners of a 40x field centred at (x_um, y_um), in mosaic pixels."""
    x_min, y_max, s = frame
    m, sh = np.array(s40.matrix_um_per_px), s40.image_shape_px
    pts = []
    for c, r in [
        (-0.5, -0.5),
        (sh[1] - 0.5, -0.5),
        (sh[1] - 0.5, sh[0] - 0.5),
        (-0.5, sh[0] - 0.5),
    ]:
        x, y = syn.px_to_stage(c, r, x_um, y_um, m, sh)
        pts.append([round((x - x_min) / s, 1), round((y_max - y) / s, 1)])
    return pts


@app.cell
def _(well):
    with mo.status.spinner(title=f"10x mosaic of {well}"):
        mosaic, mosaic_frame = syn.build_mosaic(well, 6.0)
    plan_widget = mo.ui.anywidget(PlanImage(src=png_data_url(mosaic)))
    return mosaic_frame, plan_widget


@app.cell
def _():
    # The session's state: what was acquired (in order), the field last imaged, the
    # field being scored, and counters that let a click be acted on once.
    get_acquired, set_acquired = mo.state([])
    get_last_imaged, set_last_imaged = mo.state(None)
    get_current, set_current = mo.state(None)
    get_review_rev, set_review_rev = mo.state(0)
    get_last_click, set_last_click = mo.state(0)
    get_last_action, set_last_action = mo.state(0)
    return (
        get_acquired,
        get_current,
        get_last_action,
        get_last_click,
        get_last_imaged,
        get_review_rev,
        set_acquired,
        set_current,
        set_last_action,
        set_last_click,
        set_last_imaged,
        set_review_rev,
    )


@app.function
def run_dir(well):
    return WORK / f"run-40x-{well}"


@app.function
def acquire(stand, well, target_xy, stop, offset, s40, index):
    """Image a 40x field through smc: turn to 40x, move the stage, snap, write a TIFF.

    `target_xy` is in the 10x stage frame (the candidates' frame); the stage moves to
    the target minus the offset synth_40x measured (assumed, not the objectives'
    calibrated shift). Z: the nearest real 40x frame's, recorded, not moved.
    """
    target = (round(float(target_xy[0]), 1), round(float(target_xy[1]), 1))
    x40, y40 = round(target[0] - offset[0], 1), round(target[1] - offset[1], 1)
    name = stop or f"{well}_free{index:02d}"
    log.info("› %s: 10x target (%.1f, %.1f) µm", name, *target)
    turret = stand.require(ObjectiveTurret)
    if turret.current() != OBJECTIVE_40X:
        log.info("› turret.select(%r, confirm=True)", OBJECTIVE_40X)
        turret.select(OBJECTIVE_40X, confirm=True)
    xy = stand.require(XYStage)
    log.info("› xy.move_to_um(%.1f, %.1f)", x40, y40)
    xy.move_to_um(x40, y40)
    xy.wait()
    log.info("› camera.snap()")
    camera = stand.require(Camera)
    pixels = camera.snap()
    file = f"scan/demo/{name}.tif"
    out = run_dir(well) / file
    out.parent.mkdir(parents=True, exist_ok=True)
    tifffile.imwrite(out, pixels)
    near = min(
        s40.result.frames, key=lambda f: (f.x_um - x40) ** 2 + (f.y_um - y40) ** 2
    )
    return {
        "stop": stop,
        "name": name,
        "file": file,
        "target_10x": target,
        "x_um": x40,
        "y_um": y40,
        "z_um": near.z_um,
        "tiles": camera.last_tiles,
    }


@app.cell
def _(
    get_acquired,
    get_last_click,
    mosaic_frame,
    offset,
    plan_widget,
    s40,
    set_acquired,
    set_last_click,
    set_last_imaged,
    stand,
    stops,
    well,
):
    # A click on the mosaic: on a candidate, image that candidate; elsewhere, a free
    # field there. Acted on once per click (click_seq).
    _seq = plan_widget.value.get("click_seq", 0)
    _click = plan_widget.value.get("click") or []
    # Keyed on the widget too: a new mosaic (another well) counts its clicks from 0.
    _key = (id(plan_widget), _seq)
    if _seq and _key != get_last_click() and len(_click) == 2:
        set_last_click(_key)
        _x_min, _y_max, _s = mosaic_frame
        _x, _y = _x_min + _click[0] * _s, _y_max - _click[1] * _s
        _half = 0.5 * s40.image_shape_px[0] * s40.pixel_size_um
        _hit = [
            st
            for st in stops
            if abs(st["x_um"] - _x) < _half and abs(st["y_um"] - _y) < _half
        ]
        _done = {a["name"] for a in get_acquired()}
        with mo.status.spinner(title="moving the stage and snapping at 40x"):
            if _hit and _hit[0]["stop"] in _done:
                log.info("%s was imaged already: shown again", _hit[0]["stop"])
                set_last_imaged(_hit[0]["stop"])
            else:
                _st = _hit[0] if _hit else None
                _a = acquire(
                    stand,
                    well,
                    (_st["x_um"], _st["y_um"]) if _st else (_x, _y),
                    _st["stop"] if _st else None,
                    offset,
                    s40,
                    len(get_acquired()),
                )
                set_acquired([*get_acquired(), _a])
                set_last_imaged(_a["name"])


@app.cell
def _():
    next_button = mo.ui.run_button(label="Next field ▶")
    next_all = mo.ui.run_button(label="The rest of the path ▶▶")
    detect_on = mo.ui.switch(value=True, label="detect cells")
    return detect_on, next_all, next_button


@app.cell
def _(
    get_acquired,
    next_all,
    next_button,
    offset,
    s40,
    set_acquired,
    set_last_imaged,
    stand,
    stops,
    well,
):
    if next_button.value or next_all.value:
        _done = {a["stop"] for a in get_acquired()}
        _todo = [st for st in stops if st["stop"] not in _done]
        if next_button.value:
            _todo = _todo[:1]
        _new = list(get_acquired())
        for _k, _st in enumerate(_todo):
            with mo.status.spinner(
                title=f"40x field {_k + 1} of {len(_todo)}: {_st['stop']}"
            ):
                _new.append(
                    acquire(
                        stand,
                        well,
                        (_st["x_um"], _st["y_um"]),
                        _st["stop"],
                        offset,
                        s40,
                        0,
                    )
                )
        set_acquired(_new)
        if _todo:
            set_last_imaged(_new[-1]["name"])


@app.function
def frame_digest(pixels):
    """#635's digest: SHA-256 of f"{h}x{w}|{dtype.str}|" and the C-contiguous bytes."""
    a = np.asarray(pixels)
    h, w = a.shape
    d = hashlib.sha256(f"{h}x{w}|{a.dtype.str}|".encode("ascii"))
    d.update(np.ascontiguousarray(a).reshape(-1).view(np.uint8))
    return d.hexdigest()


@app.function
def growing_scan(well, s40, acquired):
    """The acquired fields as a `Scan` of smc: what `ReviewSession.refresh` takes (§2.7).

    Built with `Scan.from_results` on the 40x scan's record (its camera, its time),
    with the acquired frames as its frames and the stops as its plan's fields.
    """
    frames = tuple(
        ScanFrame(
            well=well,
            index=k,
            name=a["name"],
            file=a["file"],
            x_um=a["x_um"],
            y_um=a["y_um"],
            z_um=a["z_um"],
            focus="off",
            pfs_offset=None,
            t_s=float(k),
        )
        for k, a in enumerate(acquired)
    )
    fields = tuple(
        PlannedField(
            well=well,
            index=k,
            name=a["name"],
            x_um=a["x_um"],
            y_um=a["y_um"],
            stop=a["stop"],
        )
        for k, a in enumerate(acquired)
    )
    plan = s40.plan.model_copy(update={"wells": (well,), "fields": fields})
    result = s40.result.model_copy(update={"frames": frames, "failed": ()})
    return Scan.from_results(
        run_dir(well),
        s40.document,
        plan=plan,
        result=result,
        cells_result=None,
        cells=None,
    )


@app.function
def detect_field(model, well, a, pixels):
    """The model's boxes on one acquired field, run once and kept beside the run.

    Keyed by the frame's digest and the model's identity, a stand-in for the store
    of inference.md §10: a field the model already saw is not run again, and boxes
    found on other pixels or by another model are never shown as this one's.
    """
    digest = frame_digest(pixels)
    path = run_dir(well) / "cells" / f"{a['name']}.json"
    if path.exists():
        kept = json.loads(path.read_text(encoding="utf-8"))
        if kept["digest"] == digest and kept["model_identity"] == model.identity:
            return kept
    found = sorted(model.detector.detect(pixels), key=lambda d: -d.score)
    kept = {
        "file": a["file"],
        "digest": digest,
        "model": model.name,
        "model_sha256": model.weights_sha256,
        "model_identity": model.identity,
        "score_threshold": SCORE_FLOOR,
        "detections": [
            {
                "index": i,
                "label": d.label,
                "score": round(float(d.score), 4),
                "box_px": [
                    round(float(v), 1)
                    for v in (d.row0_px, d.col0_px, d.row1_px, d.col1_px)
                ],
            }
            for i, d in enumerate(found)
        ],
    }
    write_atomically(path, json.dumps(kept, indent=1).encode("utf-8"))
    log.info(
        "cells: %s on %s: %s",
        model.name,
        a["name"],
        ", ".join(f"{sum(d.label == c for d in found)} {c}" for c in CLASS_COLOURS),
    )
    return kept


@app.cell
def _(detect_on, s40):
    # The model a card names (ADR-0011), run on this PC. The weights come from the lab's
    # share like the scans, and smc looks for them in local/models (or SMC_MODELS);
    # load_model refuses a file whose SHA-256 is not the card's, and says so here.
    _card = model_card(DEFAULT_MODEL_NAME)
    cell_model = None
    model_said = "cell detection is off"
    if detect_on.value:
        try:
            with mo.status.spinner(title=f"loading {_card.name} (torch)"):
                cell_model = load_model(
                    _card,
                    preprocessing=_card.preprocessing,
                    frame_shape_px=tuple(s40.image_shape_px),
                    frame_um_per_px=s40.pixel_size_um,
                    device="auto",
                    score_threshold=SCORE_FLOOR,
                )
            model_said = (
                f"cell model {cell_model.name} on {cell_model.runs_on}, "
                f"identity {cell_model.identity[:12]}…"
            )
        except ModelError as _e:
            model_said = f"no cell model: {_e}"
    log.info(model_said)
    return (cell_model,)


@app.cell
def _(get_acquired, s40, well):
    # refresh: the review sees the scan as it grows (a stand-in for ReviewSession.refresh);
    # each well has its own run folder, so the fields are this well's only.
    acquired = [a for a in get_acquired() if a["name"].split("_")[0] == well]
    scan40 = growing_scan(well, s40, acquired)
    return acquired, scan40


@app.cell
def _(acquired, cell_model, scan40, well):
    # Detection while the scan goes (inference.md §10): each field through the model
    # once, as it arrives (about 5 s on a CPU); from the store after that.
    detections = {}
    if cell_model is not None:
        for _k, _a in enumerate(acquired):
            with mo.status.spinner(
                title=f"{cell_model.name} on {_a['name']} ({_k + 1} of {len(acquired)})"
            ):
                detections[_a["file"]] = detect_field(
                    cell_model, well, _a, scan40.image(scan40.result.frames[_k])
                )
    return (detections,)


@app.cell
def _(acquired, judged, mosaic_frame, plan_widget, s40, shown_name, stops):
    # Draw what became of each candidate, and the path (side effects on the widget only).
    _state = {}
    for _a in acquired:
        _j = judged.get(_a["file"])
        _state[_a["name"]] = _j["verdict"] if _j else "acquired"
    _fields = [
        {
            "id": st["stop"],
            "label": st["stop"].split("_")[1],
            "state": _state.get(st["stop"], "proposed"),
            "pts": footprint_px(st["x_um"], st["y_um"], s40, mosaic_frame),
        }
        for st in stops
    ]
    _fields += [
        {
            "id": _a["name"],
            "label": "free",
            "state": _state[_a["name"]],
            "pts": footprint_px(*_a["target_10x"], s40, mosaic_frame),
        }
        for _a in acquired
        if _a["stop"] is None
    ]
    _x_min, _y_max, _s = mosaic_frame
    plan_widget.widget.fields = _fields
    plan_widget.widget.path = [
        [round((st["x_um"] - _x_min) / _s, 1), round((_y_max - st["y_um"]) / _s, 1)]
        for st in stops
    ]
    plan_widget.widget.current = shown_name or ""


@app.cell
def _(acquired, get_last_imaged):
    # The field the viewer shows: the last imaged (or the one clicked again).
    _names = [a["name"] for a in acquired]
    shown_name = (
        get_last_imaged()
        if get_last_imaged() in _names
        else (_names[-1] if _names else None)
    )
    return (shown_name,)


@app.cell
def _(acquired, detections, get_review_rev, scan40, score_min, shown_name):
    # The right panel: the last field imaged, with the model's boxes, and the console.
    get_review_rev()  # the console also shows the review's writes
    if shown_name is None:
        _view = mo.md("_Nothing imaged yet: click the mosaic or press **Next**._")
    else:
        _k = [a["name"] for a in acquired].index(shown_name)
        _a = acquired[_k]
        _det = detections.get(_a["file"])
        _boxes = (
            [d for d in _det["detections"] if d["score"] >= score_min.value]
            if _det
            else []
        )
        _view = mo.vstack(
            [
                mo.image(
                    frame_png(scan40.image(scan40.result.frames[_k]), 520, _boxes),
                    width=520,
                ),
                mo.md(
                    f"**{_a['name']}** · stage x = {_a['x_um']:.1f}, "
                    f"y = {_a['y_um']:.1f} µm · "
                    + (
                        " · ".join(
                            f"{sum(d['label'] == c for d in _boxes)} {c}"
                            for c in CLASS_COLOURS
                        )
                        if _det
                        else "no model output"
                    )
                ),
            ]
        )
    _lines = "".join(
        f'<div><span style="color:#8e8e93">{_t}</span> '
        f'<span style="color:{"#ffd60a" if _n == "demo" else "#64d2ff"}">'
        f"{html.escape(_n.removeprefix('smc.'))}</span> "
        f'<span style="color:{"#ff453a" if _l in ("WARNING", "ERROR") else "#e5e5ea"}">'
        f"{html.escape(_m)}</span></div>"
        for _t, _n, _l, _m in CONSOLE
    )
    console = mo.Html(
        '<div style="height:190px;width:520px;overflow-y:auto;display:flex;'
        "flex-direction:column-reverse;background:#111;border-radius:6px;padding:6px 8px;"
        'font:11.5px ui-monospace,monospace;line-height:1.45">'
        f"<div>{_lines}</div></div>"
    )
    last_view = mo.vstack([_view, mo.md("**smc console**"), console])
    return (last_view,)


@app.cell
def _(detect_on, last_view, next_all, next_button, plan_widget):
    mo.hstack(
        [
            mo.vstack(
                [
                    mo.hstack([next_button, next_all, detect_on], justify="start"),
                    plan_widget,
                    mo.md(
                        "Yellow: proposed · blue: imaged · green / red / orange: "
                        "wanted / not wanted / unsure · white: shown on the right."
                    ),
                ]
            ),
            last_view,
        ],
        justify="start",
        align="start",
        gap=1.5,
    )


@app.cell(hide_code=True)
def _():
    mo.md(r"""
    ## 3 · Scoring

    Each imaged field, in the scan's order; the first one not judged comes up.

    - **Detections**: click a box, then **✓** if the model is right, another class
      if it is the wrong one, or **✕** if nothing is there. Drag on the image to add
      a cell the model missed, and click it to change its class. **Frame checked**
      says every detection was judged and every miss added.
    - **The image**: wanted, not wanted or unsure for the purpose, with tags and a note.
    """)


@app.class_definition
class FieldView(anywidget.AnyWidget):
    """A 40x field with the model's boxes, to judge each one and add what it missed.

    Boxes are drawn in the frame's own pixels (`box_px`, rows then columns). Beside
    the image, the list of the field's objects: boxes that overlap are told apart
    there, and hovering a row lights its box. A click on a box or a row opens a
    palette; a drag on the image adds a missed object. Each choice goes to Python as
    `action`, with a sequence number, acted on once.
    """

    _esm = r"""
    function render({ model, el }) {
      const NS = "http://www.w3.org/2000/svg";
      const COLOURS = {single: "#30d158", doublet: "#ff9f0a", debris: "#ff453a"};
      const GLYPH = {right: "✓", "wrong-class": "✎", "not-an-object": "✕"};
      const SAID = {right: "right", "wrong-class": "wrong class", "not-an-object": "nothing there"};
      const root = document.createElement("div");
      root.style.cssText = "display:flex;gap:10px;align-items:flex-start;";
      const wrap = document.createElement("div");
      wrap.style.cssText = "position:relative;display:inline-block;user-select:none;";
      const img = document.createElement("img");
      img.draggable = false;
      img.style.cssText = "display:block;cursor:crosshair;";
      const svg = document.createElementNS(NS, "svg");
      svg.style.cssText = "position:absolute;left:0;top:0;width:100%;height:100%;pointer-events:none;";
      const pal = document.createElement("div");
      pal.style.cssText = "position:absolute;display:none;flex-wrap:wrap;gap:4px;max-width:330px;" +
        "background:rgba(28,28,30,0.95);border:1px solid #48484a;border-radius:6px;padding:5px;z-index:5;";
      wrap.append(img, svg, pal);
      const list = document.createElement("div");
      list.style.cssText = "width:240px;overflow-y:auto;font:12px sans-serif;color:#e5e5ea;";
      root.append(wrap, list);
      el.append(root);
      let drag = null, rubber = null, hover = "";
      const rowOf = new Map();
      const mk = (tag, attrs) => {
        const e = document.createElementNS(NS, tag);
        for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
        return e;
      };
      const scale = () => img.getBoundingClientRect().width / model.get("frame_w");
      const toFrame = (e) => {
        const r = img.getBoundingClientRect();
        return [(e.clientY - r.top) / scale(), (e.clientX - r.left) / scale()];
      };
      const send = (action) => {
        model.set("action", {...action, file: model.get("file")});
        model.set("action_seq", model.get("action_seq") + 1);
        model.save_changes();
      };
      const colourOf = (b) => b.verdict === "not-an-object" ? "#8e8e93"
        : (COLOURS[b.true_label || b.label] || "#64d2ff");
      const nameOf = (b) => b.kind === "det" ? `#${b.index}` : "missed";
      function button(text, colour, fn) {
        const b = document.createElement("button");
        b.textContent = text;
        b.style.cssText = `background:#2c2c2e;color:${colour};border:1px solid ${colour};` +
          "border-radius:4px;padding:2px 8px;cursor:pointer;font:12px sans-serif;";
        b.onclick = (e) => { e.stopPropagation(); pal.style.display = "none"; fn(); };
        return b;
      }
      function palette(b) {
        pal.innerHTML = "";
        const classes = model.get("classes");
        if (b.kind === "det") {
          pal.append(button(`✓ ${b.label}`, COLOURS[b.label] || "#fff",
            () => send({kind: "verdict", key: b.key, verdict: "right", true_label: null})));
          for (const c of classes) if (c !== b.label) pal.append(button(`→ ${c}`, COLOURS[c],
            () => send({kind: "verdict", key: b.key, verdict: "wrong-class", true_label: c})));
          pal.append(button("✕ nothing there", "#aeaeb2",
            () => send({kind: "verdict", key: b.key, verdict: "not-an-object", true_label: null})));
          if (b.verdict) pal.append(button("↺ clear", "#e5e5ea", () => send({kind: "clear", key: b.key})));
        } else {
          for (const c of classes) pal.append(button(c === b.label ? `● ${c}` : c, COLOURS[c],
            () => send({kind: "relabel", key: b.key, label: c})));
          pal.append(button("✕ remove", "#aeaeb2", () => send({kind: "remove", key: b.key})));
        }
        const s = scale(), [r0, c0, r1, c1] = b.box_px;
        const w = img.getBoundingClientRect().width;
        pal.style.left = `${Math.max(0, Math.min(c0 * s, w - 340))}px`;
        pal.style.top = `${r1 * s + 4}px`;
        pal.style.display = "flex";
      }
      function select(b) {
        model.set("selected", b.key); model.save_changes();
        draw(); paint(); palette(b);
        const row = rowOf.get(b.key);
        if (row) row.scrollIntoView({block: "nearest"});
      }
      function setHover(key) { if (hover !== key) { hover = key; draw(); paint(); } }
      function paint() {
        const sel = model.get("selected");
        for (const [key, row] of rowOf) {
          row.style.background = key === sel ? "rgba(255,255,255,0.16)"
            : key === hover ? "rgba(255,255,255,0.08)" : "transparent";
        }
      }
      function rows() {
        list.innerHTML = "";
        rowOf.clear();
        list.style.maxHeight = model.get("width") + "px";
        const boxes = model.get("boxes");
        const judged = boxes.filter((b) => b.kind === "det" && b.verdict).length;
        const head = document.createElement("div");
        head.style.cssText = "font-weight:600;margin:0 0 6px 2px;";
        head.textContent = `Objects: ${boxes.length} (${judged} judged)`;
        list.append(head);
        for (const b of boxes) {
          const row = document.createElement("div");
          row.style.cssText = `display:flex;gap:6px;align-items:baseline;cursor:pointer;` +
            `padding:3px 6px;margin-bottom:2px;border-left:4px solid ${colourOf(b)};border-radius:3px;`;
          const lab = b.true_label ? `${b.label} → ${b.true_label}` : b.label;
          const glyph = GLYPH[b.verdict] || (b.kind === "missed" ? "+" : "?");
          row.innerHTML = `<span style="width:14px">${glyph}</span>` +
            `<span style="width:48px;color:#8e8e93">${nameOf(b)}</span>` +
            `<span style="flex:1;color:${colourOf(b)}">${lab}</span>` +
            `<span style="color:#8e8e93">${b.kind === "det" ? b.score.toFixed(2) : ""}</span>`;
          row.title = b.verdict ? SAID[b.verdict] : (b.kind === "missed" ? "added by hand" : "not judged");
          row.addEventListener("mouseenter", () => setHover(b.key));
          row.addEventListener("mouseleave", () => setHover(""));
          row.addEventListener("click", () => select(b));
          rowOf.set(b.key, row);
          list.append(row);
        }
        paint();
      }
      function draw() {
        svg.innerHTML = "";
        svg.setAttribute("viewBox", `0 0 ${model.get("frame_w")} ${model.get("frame_h")}`);
        const sel = model.get("selected");
        // The lit box last, so that it is drawn over the boxes it overlaps.
        const boxes = [...model.get("boxes")].sort((a, b) =>
          (a.key === hover || a.key === sel) - (b.key === hover || b.key === sel));
        for (const b of boxes) {
          const [r0, c0, r1, c1] = b.box_px;
          const colour = colourOf(b);
          const on = b.key === sel, hot = b.key === hover;
          const lit = on || hot;
          const rect = mk("rect", {x: c0, y: r0, width: c1 - c0, height: r1 - r0,
            fill: lit ? "rgba(255,255,255,0.16)" : "rgba(0,0,0,0)",
            stroke: hot ? "#ffffff" : colour, "stroke-width": lit ? 4.5 : 2.5,
            "vector-effect": "non-scaling-stroke",
            "stroke-dasharray": (b.verdict || b.kind === "missed") ? "" : "7 5"});
          rect.style.pointerEvents = "all";
          rect.style.cursor = "pointer";
          rect.addEventListener("mousedown", (e) => e.stopPropagation());
          rect.addEventListener("mouseenter", () => setHover(b.key));
          rect.addEventListener("mouseleave", () => setHover(""));
          rect.addEventListener("click", (e) => { e.stopPropagation(); select(b); });
          svg.append(rect);
          // Labels of unlit boxes are short (the number only), so overlapping boxes
          // stay readable; the lit box carries its full label.
          const glyph = GLYPH[b.verdict] || (b.kind === "missed" ? "+" : "?");
          const lab = b.true_label || b.label;
          const t = mk("text", {x: c0, y: Math.max(r0 - 8, 26), fill: hot ? "#ffffff" : colour,
            "font-size": lit ? 28 : 24, "font-family": "sans-serif", "paint-order": "stroke",
            stroke: "#000", "stroke-width": 6});
          t.textContent = lit
            ? `${glyph} ${nameOf(b)} ${lab}` + (b.kind === "det" ? ` ${b.score.toFixed(2)}` : "")
            : `${glyph} ${nameOf(b)}`;
          t.style.pointerEvents = "none";
          svg.append(t);
        }
        if (rubber) svg.append(mk("rect", {...rubber, fill: "none", stroke: "#fff",
          "stroke-width": 2, "stroke-dasharray": "6 4", "vector-effect": "non-scaling-stroke"}));
      }
      const down = (e) => { pal.style.display = "none"; drag = toFrame(e); rubber = null; };
      const move = (e) => {
        if (!drag) return;
        const p = toFrame(e);
        rubber = {x: Math.min(drag[1], p[1]), y: Math.min(drag[0], p[0]),
                  width: Math.abs(p[1] - drag[1]), height: Math.abs(p[0] - drag[0])};
        draw();
      };
      const up = (e) => {
        if (!drag) return;
        const p = toFrame(e), d = drag;
        drag = null; rubber = null;
        const W = model.get("frame_w"), H = model.get("frame_h");
        const cl = (v, m) => Math.max(0, Math.min(m, v));
        if (Math.abs(p[0] - d[0]) > 12 && Math.abs(p[1] - d[1]) > 12) {
          send({kind: "missed", label: model.get("classes")[0], box_px: [
            cl(Math.min(d[0], p[0]), H), cl(Math.min(d[1], p[1]), W),
            cl(Math.max(d[0], p[0]), H), cl(Math.max(d[1], p[1]), W)]});
        } else { model.set("selected", ""); model.save_changes(); paint(); }
        draw();
      };
      img.addEventListener("mousedown", down);
      window.addEventListener("mousemove", move);
      window.addEventListener("mouseup", up);
      const setSrc = () => { img.src = model.get("src"); img.style.width = model.get("width") + "px"; };
      img.onload = draw;
      model.on("change:src", setSrc);
      model.on("change:boxes", () => { draw(); rows(); });
      model.on("change:selected", () => { draw(); paint(); });
      for (const k of ["frame_w", "frame_h"]) model.on("change:" + k, draw);
      setSrc();
      rows();
      return () => {
        window.removeEventListener("mousemove", move);
        window.removeEventListener("mouseup", up);
      };
    }
    export default { render };
    """
    src = traitlets.Unicode("").tag(sync=True)
    width = traitlets.Int(706).tag(sync=True)
    frame_w = traitlets.Int(1412).tag(sync=True)
    frame_h = traitlets.Int(1412).tag(sync=True)
    file = traitlets.Unicode("").tag(sync=True)
    classes = traitlets.List(list(CLASS_COLOURS)).tag(sync=True)
    boxes = traitlets.List([]).tag(sync=True)
    selected = traitlets.Unicode("").tag(sync=True)
    action = traitlets.Dict({}).tag(sync=True)
    action_seq = traitlets.Int(0).tag(sync=True)


@app.function
def review_path(well, reviewer):
    return run_dir(well) / "review" / f"fields-{reviewer}.json"


@app.function
def load_review(well, reviewer, purpose, scan):
    """The review file (analysis.md §2.4, with §2.11's schema 2; a stand-in for #676).

    A schema-1 file is read as §2.5's upgrade reads it: the three tuples of the
    second level, empty.
    """
    p = review_path(well, reviewer)
    if p.exists():
        review = json.loads(p.read_text(encoding="utf-8"))
        for key in ("detections", "missed", "checked"):
            review.setdefault(key, [])
        review["schema_version"] = 2
        return review
    return {
        "schema_version": 2,
        "reviewer": reviewer,
        "purpose": purpose,
        "tags": list(TAGS),
        "scan_started_utc": scan.document.provider("scan").started_utc.isoformat(),
        "selection": None,
        "outputs": [],
        "queues": [
            {
                "id": "q1",
                "strategy": "in-order",
                "seed": None,
                "started_utc": datetime.now(timezone.utc).isoformat(),
                "files": [],
                "follows": True,
                "well": None,
            }
        ],
        "judgements": [],
        "detections": [],
        "missed": [],
        "checked": [],
    }


@app.function
def save_review(well, reviewer, review):
    write_atomically(
        review_path(well, reviewer),
        (json.dumps(review, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
    )


@app.function
def output_id(review, det, threshold, *, add=False):
    """The id of the model output shown (§2.4's `outputs`): one per identity and threshold."""
    for o in review["outputs"]:
        if (
            o["model_identity"] == det["model_identity"]
            and o["score_threshold"] == threshold
        ):
            return o["id"]
    if not add:
        return None
    oid = f"m{len(review['outputs']) + 1}"
    review["outputs"].append(
        {
            "id": oid,
            "model": det["model"],
            "model_sha256": det["model_sha256"],
            "model_identity": det["model_identity"],
            "score_threshold": threshold,
            "classes": list(CLASS_COLOURS),
        }
    )
    return oid


@app.function
def boxes_of(review, det, file, threshold):
    """The boxes of one field as the scoring view draws them, with what was said of each."""
    oid = output_id(review, det, threshold) if det else None
    said = {
        j["index"]: j
        for j in review["detections"]
        if j["output"] == oid and j["file"] == file
    }
    boxes = [
        {
            "key": f"d{d['index']}",
            "kind": "det",
            "index": d["index"],
            "box_px": d["box_px"],
            "label": d["label"],
            "score": d["score"],
            "verdict": said.get(d["index"], {}).get("verdict"),
            "true_label": said.get(d["index"], {}).get("true_label"),
        }
        for d in (det["detections"] if det else [])
        if d["score"] >= threshold
    ]
    boxes += [
        {
            "key": f"m{i}",
            "kind": "missed",
            "box_px": m["box_px"],
            "label": m["label"],
            "score": 0.0,
            "verdict": None,
            "true_label": None,
        }
        for i, m in enumerate(
            m for m in review["missed"] if m["output"] == oid and m["file"] == file
        )
    ]
    checked = any(c["output"] == oid and c["file"] == file for c in review["checked"])
    return boxes, checked


@app.cell
def _():
    reviewer = mo.ui.text(value="przemek", label="reviewer")
    purpose = mo.ui.text(
        value="40x fields with single cells and no debris, for the experiment",
        label="purpose",
        full_width=True,
    )
    score_min = mo.ui.slider(
        0.3, 0.95, step=0.05, value=0.5, label="boxes from score", show_value=True
    )
    field_view = mo.ui.anywidget(FieldView())
    # Buttons that count their clicks: a cell acts on a click once, not again when the
    # next field comes up (a run button would still read "clicked" then).
    _count = dict(value=0, on_click=lambda n: n + 1)
    wanted_b = mo.ui.button(**_count, label="Wanted", kind="success")
    not_wanted_b = mo.ui.button(**_count, label="Not wanted", kind="danger")
    unsure_b = mo.ui.button(**_count, label="Unsure", kind="warn")
    checked_b = mo.ui.button(**_count, label="Frame checked ✓")
    get_verdict_seen, set_verdict_seen = mo.state((0, 0, 0))
    get_checked_seen, set_checked_seen = mo.state(0)
    tags_pick = mo.ui.multiselect(options=list(TAGS), label="tags")
    note = mo.ui.text(label="note", full_width=True)
    mo.vstack([mo.hstack([reviewer], justify="start"), purpose])
    return (
        checked_b,
        field_view,
        get_checked_seen,
        get_verdict_seen,
        not_wanted_b,
        note,
        purpose,
        reviewer,
        score_min,
        set_checked_seen,
        set_verdict_seen,
        tags_pick,
        unsure_b,
        wanted_b,
    )


@app.cell
def _(get_review_rev, purpose, reviewer, scan40, well):
    get_review_rev()
    review = load_review(well, reviewer.value, purpose.value, scan40)
    judged = {j["file"]: j for j in review["judgements"]}
    return judged, review


@app.cell
def _(acquired, get_current, judged, set_current):
    # The queue that follows the scan: every field in the order imaged. The field
    # shown stays until it is judged; then the next one not judged comes up.
    _names = [a["name"] for a in acquired]
    _first = next((a["name"] for a in acquired if a["file"] not in judged), None)
    field_pick = mo.ui.dropdown(
        options=_names,
        value=get_current()
        if get_current() in _names
        else (_first or (_names[-1] if _names else None)),
        label="field",
        on_change=set_current,
    )
    return (field_pick,)


@app.cell
def _(acquired, detections, field_pick, review, scan40, score_min):
    # The field being scored, its pixels, its model output and what was said of it.
    field = next((a for a in acquired if a["name"] == field_pick.value), None)
    field_pixels = field_det = None
    field_boxes, field_checked = [], False
    if field is not None:
        field_pixels = scan40.image(
            scan40.result.frames[[a["name"] for a in acquired].index(field["name"])]
        )
        field_det = detections.get(field["file"])
        field_boxes, field_checked = boxes_of(
            review, field_det, field["file"], score_min.value
        )
    return field, field_boxes, field_checked, field_det, field_pixels


@app.cell
def _(field, field_boxes, field_pixels, field_view):
    # The scoring view follows the field: the image is re-sent only when it changes.
    _w = field_view.widget
    if field is None:
        _w.src, _w.boxes, _w.file = "", [], ""
    else:
        if _w.file != field["file"]:
            _w.selected = ""
            _w.frame_h, _w.frame_w = field_pixels.shape
            _w.src = "data:image/png;base64," + base64.b64encode(
                frame_png(field_pixels, 706)
            ).decode("ascii")
            _w.file = field["file"]
        _w.boxes = field_boxes


@app.cell
def _(
    field,
    field_det,
    field_pixels,
    field_view,
    get_last_action,
    purpose,
    reviewer,
    scan40,
    score_min,
    set_last_action,
    set_review_rev,
    well,
):
    # A choice made on a box (§2.11): a DetectionJudgement keyed (output, file, index),
    # or a MissedObject; any change of a frame's judgements un-checks that frame.
    _seq = field_view.value.get("action_seq", 0)
    _act = field_view.value.get("action") or {}
    # Keyed on the widget too: a new view counts its actions from 0.
    mo.stop(not _seq or (id(field_view), _seq) == get_last_action())
    set_last_action((id(field_view), _seq))
    mo.stop(field is None or field_det is None or _act.get("file") != field["file"])
    _review = load_review(well, reviewer.value, purpose.value, scan40)
    _oid = output_id(_review, field_det, score_min.value, add=True)
    _file, _now = field["file"], datetime.now(timezone.utc).isoformat()
    _mine = [m for m in _review["missed"] if m["output"] == _oid and m["file"] == _file]
    if _act["kind"] in ("verdict", "clear"):
        _i = int(_act["key"][1:])
        _review["detections"] = [
            j
            for j in _review["detections"]
            if not (j["output"] == _oid and j["file"] == _file and j["index"] == _i)
        ]
        if _act["kind"] == "verdict":
            _d = next(d for d in field_det["detections"] if d["index"] == _i)
            _review["detections"].append(
                {
                    "output": _oid,
                    "file": _file,
                    "digest": frame_digest(field_pixels),
                    "index": _i,
                    "box_px": _d["box_px"],
                    "label": _d["label"],
                    "score": _d["score"],
                    "verdict": _act["verdict"],
                    "true_label": _act.get("true_label"),
                    "asked_by": "q1",
                    "judged_utc": _now,
                }
            )
        _said = f"{field['name']} box {_i}: " + (
            "cleared"
            if _act["kind"] == "clear"
            else _act["verdict"]
            + (f" → {_act['true_label']}" if _act.get("true_label") else "")
        )
    elif _act["kind"] == "missed":
        _review["missed"].append(
            {
                "output": _oid,
                "file": _file,
                "digest": frame_digest(field_pixels),
                "box_px": [round(v, 1) for v in _act["box_px"]],
                "label": _act["label"],
                "asked_by": "q1",
                "judged_utc": _now,
            }
        )
        _said = f"{field['name']}: a missed {_act['label']} added"
    else:  # relabel or remove a missed object, by its place among this frame's
        _m = _mine[int(_act["key"][1:])]
        if _act["kind"] == "remove":
            _review["missed"] = [m for m in _review["missed"] if m is not _m]
            _said = f"{field['name']}: a missed object removed"
        else:
            _m["label"], _m["judged_utc"] = _act["label"], _now
            _said = f"{field['name']}: missed object is {_act['label']}"
    _review["checked"] = [
        c
        for c in _review["checked"]
        if not (c["output"] == _oid and c["file"] == _file)
    ]
    save_review(well, reviewer.value, _review)
    log.info("review: %s", _said)
    set_review_rev(lambda v: v + 1)


@app.cell
def _(
    checked_b,
    field,
    field_det,
    field_pixels,
    get_checked_seen,
    purpose,
    reviewer,
    scan40,
    score_min,
    set_checked_seen,
    set_review_rev,
    well,
):
    # "Frame checked" (§2.11's OutputChecked): every detection judged, every miss added.
    mo.stop(checked_b.value <= get_checked_seen())
    set_checked_seen(checked_b.value)
    mo.stop(field is None or field_det is None)
    _review = load_review(well, reviewer.value, purpose.value, scan40)
    _oid = output_id(_review, field_det, score_min.value, add=True)
    _review["checked"] = [
        c
        for c in _review["checked"]
        if not (c["output"] == _oid and c["file"] == field["file"])
    ] + [
        {
            "output": _oid,
            "file": field["file"],
            "digest": frame_digest(field_pixels),
            "asked_by": "q1",
            "judged_utc": datetime.now(timezone.utc).isoformat(),
        }
    ]
    save_review(well, reviewer.value, _review)
    log.info("review: %s checked for %s", field["name"], _oid)
    set_review_rev(lambda v: v + 1)


@app.cell
def _(
    checked_b,
    field,
    field_boxes,
    field_checked,
    field_det,
    field_pick,
    field_pixels,
    field_view,
    judged,
    not_wanted_b,
    note,
    score_min,
    tags_pick,
    unsure_b,
    wanted_b,
):
    mo.stop(
        field is None, mo.md("_Nothing imaged yet: image a field in the viewer above._")
    )
    _dets = [b for b in field_boxes if b["kind"] == "det"]
    _done = sum(b["verdict"] is not None for b in _dets)
    _missed = len(field_boxes) - len(_dets)
    _j = judged.get(field["file"])
    _said = (
        f"**judged**: {_j['verdict']}"
        + (f", tags {', '.join(_j['tags'])}" if _j["tags"] else "")
        + (f", “{_j['note']}”" if _j["note"] else "")
        + (
            "  ⚠ judged on other pixels"
            if _j["digest"] != frame_digest(field_pixels)
            else ""
        )
        if _j
        else "**not judged yet**"
    )
    mo.hstack(
        [
            field_view,
            mo.vstack(
                [
                    field_pick,
                    mo.md(
                        f"### {field['name']}\n"
                        f"stop `{field['stop']}` · stage x = {field['x_um']:.1f}, "
                        f"y = {field['y_um']:.1f} µm · z = {field['z_um']:.1f} µm "
                        "(nearest real 40x frame)"
                    ),
                    mo.md("#### The detections"),
                    mo.md(
                        (
                            f"{field_det['model']}: **{_done} of {len(_dets)}** boxes "
                            f"judged · {_missed} missed added"
                            + (" · **frame checked ✓**" if field_checked else "")
                        )
                        if field_det
                        else "_No model output for this field (detection off?)._"
                    ),
                    mo.hstack([score_min, checked_b], justify="start", wrap=True),
                    mo.md("#### The image"),
                    mo.md(_said),
                    mo.hstack(
                        [wanted_b, not_wanted_b, unsure_b], justify="start", wrap=True
                    ),
                    tags_pick,
                    note,
                ]
            ),
        ],
        justify="start",
        align="start",
        gap=1.5,
    )


@app.cell
def _(
    acquired,
    field,
    field_det,
    field_pixels,
    get_verdict_seen,
    judged,
    not_wanted_b,
    note,
    purpose,
    reviewer,
    scan40,
    score_min,
    set_current,
    set_review_rev,
    set_verdict_seen,
    tags_pick,
    unsure_b,
    wanted_b,
    well,
):
    # The image's verdict (§2.4's ImageJudgement); then the next field not judged.
    _clicks = (wanted_b.value, not_wanted_b.value, unsure_b.value)
    _new = [k for k in range(3) if _clicks[k] > get_verdict_seen()[k]]
    mo.stop(not _new or field is None)
    set_verdict_seen(_clicks)
    _verdict = ("wanted", "not-wanted", "unsure")[_new[0]]
    _review = load_review(well, reviewer.value, purpose.value, scan40)
    _j = {
        "file": field["file"],
        "well": well,
        "name": field["name"],
        "stop": field["stop"],
        "digest": frame_digest(field_pixels),
        "verdict": _verdict,
        "tags": [t for t in TAGS if t in tags_pick.value],
        "note": note.value.strip(),
        "boxes_shown": output_id(_review, field_det, score_min.value, add=True)
        if field_det
        else None,
        "asked_by": "q1",
        "judged_utc": datetime.now(timezone.utc).isoformat(),
    }
    _review["judgements"] = [
        j for j in _review["judgements"] if j["file"] != field["file"]
    ] + [_j]
    _review["queues"][0]["files"] = [a["file"] for a in acquired]
    save_review(well, reviewer.value, _review)
    log.info("review: %s is %s", field["name"], _verdict)
    _left = [
        a["name"]
        for a in acquired
        if a["file"] not in judged and a["file"] != field["file"]
    ]
    set_current(_left[0] if _left else None)
    set_review_rev(lambda v: v + 1)


@app.cell(hide_code=True)
def _():
    mo.md(r"""
    ## 4 · The review and the export

    What was said of each field, and the wanted ones as a NIS-Elements position list,
    in the scan's order.
    """)


@app.cell
def _(acquired, detections, judged, review, score_min):
    mo.stop(not acquired, mo.md("_No field yet._"))
    _rows = []
    for _a in acquired:
        _j = judged.get(_a["file"])
        _det = detections.get(_a["file"])
        _boxes, _checked = boxes_of(review, _det, _a["file"], score_min.value)
        _dets = [b for b in _boxes if b["kind"] == "det"]
        _rows.append(
            {
                "field": _a["name"],
                "verdict": _j["verdict"] if _j else "",
                "tags": ", ".join(_j["tags"]) if _j else "",
                "note": _j["note"] if _j else "",
                **{
                    c: sum(b["label"] == c for b in _dets) if _det else None
                    for c in CLASS_COLOURS
                },
                "boxes judged": f"{sum(b['verdict'] is not None for b in _dets)}/{len(_dets)}",
                "missed": len(_boxes) - len(_dets),
                "checked": "✓" if _checked else "",
                "x_um": round(_a["x_um"], 1),
                "y_um": round(_a["y_um"], 1),
            }
        )
    mo.ui.table(
        _rows,
        selection=None,
        label=f"Every field imaged (model counts from score {score_min.value:.2f})",
    )


@app.cell
def _():
    export_b = mo.ui.run_button(label="Export the wanted fields for NIS-Elements")
    return (export_b,)


@app.cell
def _(acquired, export_b, judged, reviewer, well):
    mo.stop(not export_b.value, export_b)
    # In the scan's order, as #723 asks: the order the fields were imaged.
    _wanted = [
        a for a in acquired if judged.get(a["file"], {}).get("verdict") == "wanted"
    ]
    mo.stop(not _wanted, mo.vstack([export_b, mo.md("_No field is wanted yet._")]))
    _positions = [
        NisPosition(
            name=a["name"],
            x_um=a["x_um"],
            y_um=a["y_um"],
            z_um=a["z_um"],
            pfs_offset=None,
        )
        for a in _wanted
    ]
    _data = encode(_positions)
    _out = run_dir(well) / "nis-export" / f"wanted-{reviewer.value}.xml"
    write_atomically(_out, _data)
    _back = decode(_data)
    log.info("nis-export: %d positions → %s", len(_positions), _out.name)
    mo.vstack(
        [
            export_b,
            mo.md(
                f"Wrote **{len(_positions)} positions** to `{_out}` "
                f"(decoded back: {len(_back)}). Positions are the 40x stage's, "
                "unconverted, with the Z of the nearest real 40x frame."
            ),
            mo.download(_data, filename=_out.name, mimetype="application/xml"),
        ]
    )


@app.cell(hide_code=True)
def _():
    mo.md(r"""
    ## What is smc here, and what is a stand-in

    | Step | Here | In smc |
    |---|---|---|
    | 10x scan | `smc.data.load_scan` on `run-10x.json` | `scan` at the stand |
    | Candidates and path | `low-mag-survey` and `nearest`, by name, through `smc.selection` | `route` with a selector (the same code) |
    | Image at 40x | smc's facade on the demo stand: `turret.select(confirm=True)`, `xy.move_to_um`, `camera.snap()`, with the stand's guards. **Stand-in**: the camera's pixels, rendered by `synth_40x` where the stage stands (`Microscope.override`) | `scan-plan` with `fields_from`, then `scan` (#632's front would drive it) |
    | The fields imaged | a `Scan` of smc built with `Scan.from_results`, growing as fields come | what `ReviewSession.from_scan` / `refresh` take (analysis.md §2.7) |
    | Cells on each field | `smc.inference`: the card `cell-classes-v2`, `load_model` (the weights checked against the card), `detect`. **Stand-in**: the boxes kept by frame digest and model identity | `cells` while the scan goes, its store (inference.md §10, #635) |
    | Scoring the image | **stand-in**: §2.4's file, written here | `ReviewSession` (#676), its view (#677) |
    | Scoring each detection | **stand-in**: §2.11's schema 2 (`detections`, `missed`, `checked`), on this demo's own boxes | #725, on the stand's per-frame detections (#724) |
    | Export | `smc.plugins.nis_export.format.encode` | `nis-export` from a review (#723) |

    Assumed, and said so: the 40x stage position is the 10x target minus the offset
    `synth_40x` measured between the two scans (not the objectives' calibrated shift).
    Z is not moved: the demo stand's soft limits (±1000 µm) refuse the real 40x Z, and
    the 40x scans ran at a fixed Z (PFS off); the export keeps the nearest real frame's Z.
    """)


if __name__ == "__main__":
    app.run()
