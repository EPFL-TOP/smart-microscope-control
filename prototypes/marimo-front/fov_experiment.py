import marimo

__generated_with = "0.26.0"
app = marimo.App(
    width="full",
    app_title="FOV experiment: 10x -> 40x -> review -> NIS",
)


@app.cell
def _():
    import os
    import sys
    from collections import Counter
    from pathlib import Path

    import marimo as mo
    import numpy as np

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import fovlib as F  # noqa: N812 (the notebook's short handle)
    from fovwidgets import Overlay, png_url

    from smc.data import load_scan
    from smc.data.draw import Mosaic
    from smc.plugins.cells.store import frame_digest
    from smc.plugins.route.algorithm import _inverse_of as inverse_of
    from smc.plugins.route.algorithm import _pixel_offsets as pixel_offsets

    CLASS_COLOURS = {
        "single": "#30d158",
        "doublet": "#ff9f0a",
        "debris": "#ff453a",
        "cell": "#30d158",
        "large": "#ff453a",
        "other": "#8e8e93",
    }
    OBJECTIVE_40X = "3-Plan Apo LmbdD0.25 40x"
    return (
        CLASS_COLOURS,
        Counter,
        F,
        Mosaic,
        OBJECTIVE_40X,
        Overlay,
        Path,
        frame_digest,
        inverse_of,
        load_scan,
        mo,
        np,
        os,
        pixel_offsets,
        png_url,
    )


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    # FOV experiment — 10× survey → 40× fields → review → NIS

    A **prototype** to test two principles at the Ti2-E (not part of smc; #632, #785):
    the 40× fields chosen on a 10× scan with the user's criteria, and a review of the 40×
    frames and of the model's boxes, with the model's class conflicts.
    **The notebook never drives the stand**: each stand step is a command to run in a terminal.

    Sections: **0** paths · **1** stand set-up · **2** experiment parameters · **3** the 10× scan ·
    **4** the candidates · **5** the 40× scan · **6** the review · **7** export to NIS.
    """)


@app.cell(hide_code=True)
def _(mo, os):
    run10_in = mo.ui.text(
        value=os.environ.get("FOV_RUN10", ""),
        label="10× run document (run.json)",
        full_width=True,
    )
    run40_in = mo.ui.text(
        value=os.environ.get("FOV_RUN40", ""),
        label="40× run document (same file at the stand; the 10× is kept in the -fov copy)",
        full_width=True,
    )
    reviewer_in = mo.ui.text(
        value=os.environ.get("FOV_REVIEWER", "reviewer"), label="reviewer"
    )
    profile_in = mo.ui.text(
        value=os.environ.get("FOV_PROFILE", "nikon-ti2"), label="profile"
    )
    mo.vstack(
        [
            mo.md("## 0 · Paths"),
            run10_in,
            run40_in,
            mo.hstack([reviewer_in, profile_in], justify="start"),
        ]
    )
    return profile_in, reviewer_in, run10_in, run40_in


@app.cell(hide_code=True)
def _(mo, profile_in, run10_in):
    _run = run10_in.value or "<RUN>"
    _p = profile_in.value
    mo.md(f"""
    ## 1 · Stand set-up (run by hand)

    Vendor software (NIS-Elements) **closed**. The 10× in place, the plate on (A1 at the back left).

    ```
    smc doctor --profile {_p}
    smc run camera-calibration --profile {_p} --run-doc {_run} --param from_kept=true
    smc run plate-walls        --profile {_p} --run-doc {_run} --param plate=96-well --param orientation=not-turned
    smc autofocus engage       --profile {_p}
    ```
    If `from_kept` is refused (too old, the check failed), drop the parameter: it measures afresh and keeps it.
    """)


@app.cell(hide_code=True)
def _(OBJECTIVE_40X, mo):
    wells_in = mo.ui.text(value="B3,B4,C3,C4", label="wells (comma-separated)")
    objective_in = mo.ui.text(
        value=OBJECTIVE_40X, label="40× objective (turret label)", full_width=True
    )
    labels_in = mo.ui.multiselect(
        options=["cell", "large", "other"],
        value=["cell"],
        label="objects that count (by size, from the 10x pixels: cell 8-25 um, large >= 30 um)",
    )
    min_cells_in = mo.ui.number(start=0, stop=500, value=1, label="min cells / field")
    max_cells_in = mo.ui.number(
        start=0, stop=500, value=0, label="max cells / field (0: none)"
    )
    max_other_in = mo.ui.number(
        start=-1, stop=500, value=5, label="max cells of other classes (-1: none)"
    )
    max_edge_in = mo.ui.number(
        start=-1,
        stop=500,
        value=10,
        label="max wanted cells in the edge band (-1: none)",
    )
    edge_in = mo.ui.number(
        start=0,
        stop=150,
        step=1,
        value=15,
        label="edge margin µm (cell counts only this far inside the 40× frame)",
    )
    wall_in = mo.ui.number(
        start=0,
        stop=3000,
        step=10,
        value=800,
        label="wall margin µm (40× frame keeps off the wall)",
    )
    centre_in = mo.ui.number(
        start=0, stop=5000, step=10, value=0, label="excluded centre µm"
    )
    per_well_in = mo.ui.number(
        start=1, stop=500, value=90, label="fields per well (max)"
    )
    allocation_in = mo.ui.radio(
        options={"most cells overall": "most-overall", "equal per well": "per-well"},
        value="most cells overall",
        label="allocation",
        inline=True,
    )
    total_in = mo.ui.number(
        start=1, stop=5000, value=180, label="fields in all (most cells overall)"
    )
    step_in = mo.ui.number(
        start=0.05,
        stop=1.0,
        step=0.05,
        value=0.25,
        label="candidate step (fraction of the field)",
    )
    mo.vstack(
        [
            mo.md(
                "## 2 · Experiment parameters\n\nThe 10× choice uses the pixels only (low-mag-survey's dark objects); the model runs on the 40× frames only."
            ),
            mo.hstack([wells_in, labels_in], justify="start"),
            objective_in,
            mo.hstack(
                [min_cells_in, max_cells_in, max_other_in, max_edge_in], justify="start"
            ),
            mo.hstack([edge_in, wall_in, centre_in], justify="start"),
            mo.hstack([allocation_in, total_in, per_well_in, step_in], justify="start"),
        ]
    )
    return (
        allocation_in,
        centre_in,
        edge_in,
        labels_in,
        max_cells_in,
        max_edge_in,
        max_other_in,
        min_cells_in,
        objective_in,
        per_well_in,
        step_in,
        total_in,
        wall_in,
        wells_in,
    )


@app.cell(hide_code=True)
def _(
    F,
    allocation_in,
    centre_in,
    edge_in,
    labels_in,
    max_cells_in,
    max_edge_in,
    max_other_in,
    min_cells_in,
    objective_in,
    per_well_in,
    step_in,
    total_in,
    wall_in,
    wells_in,
):
    criteria = F.Criteria(
        wells=tuple(w.strip().upper() for w in wells_in.value.split(",") if w.strip()),
        objective=objective_in.value.strip(),
        labels=tuple(labels_in.value),
        min_cells=int(min_cells_in.value),
        max_cells=int(max_cells_in.value) or None,
        max_other=None if max_other_in.value < 0 else int(max_other_in.value),
        max_edge_cells=None if max_edge_in.value < 0 else int(max_edge_in.value),
        edge_margin_um=float(edge_in.value),
        wall_margin_um=float(wall_in.value),
        exclude_centre_um=float(centre_in.value),
        fields_per_well=int(per_well_in.value),
        step_fraction=float(step_in.value),
        allocation=allocation_in.value,
        total_fields=int(total_in.value),
    )
    return (criteria,)


@app.cell(hide_code=True)
def _(criteria, mo, profile_in, run10_in):
    _run = run10_in.value or "<RUN>"
    _p = profile_in.value
    _wells = ",".join(criteria.wells)
    mo.md(f"""
    ## 3 · The 10× scan (run by hand)

    The autofocus locked at the 10× on the cells. The scan is the **focus map** of the 40× scan later.

    ```
    smc run scan-plan --profile {_p} --run-doc {_run} --param wells={_wells}
    smc run scan      --profile {_p} --run-doc {_run} --param autofocus=required
    ```
    No detection at the 10×: the fields are chosen on the pixels. Then **Load the 10× scan** below.
    """)


@app.cell(hide_code=True)
def _(mo):
    load10_btn = mo.ui.run_button(label="Load the 10× scan / choose the fields")
    load10_btn
    return (load10_btn,)


@app.cell
def _(F, Path, load10_btn, load_scan, mo, os, profile_in, run10_in):
    mo.stop(
        not (load10_btn.value or os.environ.get("FOV_AUTOLOAD")),
        mo.md("*Press the button once the 10× scan and its cells are done.*"),
    )
    run10 = Path(run10_in.value).expanduser()
    scan10 = load_scan(run10)
    profile = F.profile_of(scan10, profile_in.value or None)
    return profile, run10, scan10


@app.cell
def _(F, criteria, get_removed, mo, objects10, profile, scan10):
    try:
        matrix40, matrix_note = F.imaging_matrix(scan10, criteria.objective, profile)
        choices = F.choose(
            scan10, criteria, matrix40, cells=objects10, removed=get_removed()
        )
        choose_error = None
    except ValueError as _e:
        matrix40, matrix_note, choices, choose_error = None, "", [], str(_e)
    mo.stop(
        choose_error is not None,
        mo.callout(mo.md(f"**Cannot choose:** {choose_error}"), kind="danger"),
    )
    return choices, matrix40, matrix_note


@app.cell(hide_code=True)
def _(Counter, F, choices, mo):
    _rows = []
    for _w in choices:
        _r = Counter(c.reason for c in _w.candidates)
        _rows.append(
            {
                "well": _w.well,
                "cells (all classes)": len(_w.cells),
                "chosen": len(_w.chosen),
                "wanted cells in chosen": sum(c.wanted for c in _w.chosen),
                **{F.REASON_TEXT[k]: v for k, v in _r.items() if k != "chosen"},
            }
        )
    mo.vstack([mo.md("## 4 · The candidates"), mo.ui.table(_rows, selection=None)])


@app.cell(hide_code=True)
def _(F, choices, get_cur10):
    _path = F.trajectory(choices)
    _k = get_cur10()
    cur10 = next(
        (c for w in choices for c in w.candidates if F.candidate_key(c) == _k), None
    ) or (_path[0] if _path else None)
    return (cur10,)


@app.cell(hide_code=True)
def _(F, choices, cur10, mo, set_cur10):
    def _go_well(w):
        _wc = next((x for x in choices if x.well == w), None)
        _c = (
            _wc.chosen[0]
            if _wc and _wc.chosen
            else (_wc.candidates[0] if _wc and _wc.candidates else None)
        )
        set_cur10(F.candidate_key(_c) if _c is not None else None)

    well_pick = mo.ui.dropdown(
        options=[w.well for w in choices],
        value=cur10.well
        if cur10 is not None
        else (choices[0].well if choices else None),
        label="well on the map",
        on_change=_go_well,
    )
    well_pick
    return (well_pick,)


@app.cell(hide_code=True)
def _(mo):
    layers = mo.ui.multiselect(
        options=[
            "refused: too-few",
            "refused: overlap",
            "refused: spare",
            "refused: other rules",
            "cells",
            "route",
        ],
        value=[
            "refused: overlap",
            "refused: spare",
            "refused: other rules",
            "cells",
            "route",
        ],
        label="layers",
    )
    layers
    return (layers,)


@app.cell
def _(Mosaic, mo, scan10):
    _cache = {}

    def mosaic_of(well):
        if well not in _cache:
            _m = Mosaic(
                scan10.geometry[well],
                max_px=2600,
                pixel_size_um=scan10.pixel_size_um,
                matrix_um_per_px=scan10.matrix_um_per_px,
                image_shape_px=scan10.image_shape_px,
            )
            _frames = scan10.frames(well)
            with mo.status.progress_bar(
                total=len(_frames), title=f"10× mosaic of {well}"
            ) as _bar:
                for _f in _frames:
                    try:  # noqa: SIM105 (a frame that cannot be read leaves a hole)
                        _m.add(scan10.image(_f), _f.x_um, _f.y_um)
                    except Exception:
                        pass
                    _bar.update()
            _cache[well] = (_m.canvas, _m.grey())
        return _cache[well]

    return (mosaic_of,)


@app.cell
def _(
    CLASS_COLOURS,
    F,
    Overlay,
    choices,
    criteria,
    cur10,
    layers,
    matrix40,
    mo,
    mosaic_of,
    png_url,
    scan10,
    well_pick,
):
    mo.stop(well_pick.value is None)
    wchoice = next(w for w in choices if w.well == well_pick.value)
    canvas, grey = mosaic_of(wchoice.well)
    _shape = scan10.image_shape_px

    def P(x, y):  # noqa: N802
        c, r = canvas.px_of(x, y)
        return [round(c, 1), round(r, 1)]

    _s = []
    _g = wchoice.geometry
    _outer = F.well_outline(_g)
    _inner = F.well_outline(_g, criteria.wall_margin_um)
    if _inner:
        _d = (
            "M"
            + " L".join(f"{p[0]},{p[1]}" for p in map(lambda q: P(*q), _outer))
            + " Z M"
            + " L".join(f"{p[0]},{p[1]}" for p in map(lambda q: P(*q), _inner))
            + " Z"
        )
        _s.append(
            {
                "kind": "path",
                "d": _d,
                "fill": "rgba(255,159,10,0.18)",
                "stroke": "#ff9f0a",
                "dash": "6 4",
                "title": f"wall margin {criteria.wall_margin_um:g} µm",
            }
        )
    _s.append(
        {
            "kind": "poly",
            "pts": [P(*q) for q in _outer],
            "stroke": "#ffffff",
            "sw": 1.5,
            "title": f"well {_g.well} wall",
        }
    )
    if criteria.exclude_centre_um > 0:
        _cx, _cy = P(*_g.center_um)
        _s.append(
            {
                "kind": "circle",
                "cx": _cx,
                "cy": _cy,
                "r": criteria.exclude_centre_um / canvas.um_per_px,
                "fill": "rgba(255,69,58,0.18)",
                "stroke": "#ff453a",
                "dash": "4 3",
                "title": "excluded centre",
            }
        )
    _show = set(layers.value)
    _refused_colour = {
        "too-few": "#8e8e93",
        "overlap": "#bf5af2",
        "spare": "#64d2ff",
        "removed": "#ff453a",
    }
    _n = 0
    for _i, _c in enumerate(wchoice.candidates):
        if _c.reason == "chosen":
            continue
        _key = (
            f"refused: {_c.reason}"
            if _c.reason in ("too-few", "overlap", "spare")
            else "refused: other rules"
        )
        if (_key not in _show and _c.reason != "removed") or _n > 1500:
            continue
        _n += 1
        _s.append(
            {
                "kind": "poly",
                "id": f"c{_i}",
                "pick": True,
                "pts": [
                    P(*q) for q in F.field_corners(_c.x_um, _c.y_um, matrix40, _shape)
                ],
                "stroke": _refused_colour.get(_c.reason, "#ff375f"),
                "sw": 0.7,
                "opacity": 0.55,
                "title": f"refused: {F.REASON_TEXT[_c.reason]} — wanted {_c.wanted}, other {_c.other}, in edge band {_c.edge}",
            }
        )
    if "cells" in _show:
        _counted = {i for c in wchoice.chosen for i in c.cell_ids}
        _edge = {i for c in wchoice.chosen for i in c.edge_ids}
        for _i, _cell in enumerate(wchoice.cells):
            _x, _y = P(_cell.x_um, _cell.y_um)
            _col = CLASS_COLOURS.get(_cell.label, "#ffffff")
            _filled = _i in _counted
            _s.append(
                {
                    "kind": "circle",
                    "cx": _x,
                    "cy": _y,
                    "r": max(
                        0.6,
                        (
                            (
                                (_cell.box_px[2] - _cell.box_px[0])
                                + (_cell.box_px[3] - _cell.box_px[1])
                            )
                            / 4.0
                            * scan10.pixel_size_um
                        )
                        / canvas.um_per_px,
                    )
                    if _cell.box_px
                    else max(0.6, 5.0 / canvas.um_per_px),
                    "fill": _col if _filled else "none",
                    "stroke": _col,
                    "sw": 1,
                    "opacity": 1 if (_filled or _i in _edge) else 0.6,
                    "title": f"{_cell.label} {_cell.score:.2f}"
                    + (
                        " — counted"
                        if _filled
                        else " — in an edge band"
                        if _i in _edge
                        else ""
                    ),
                }
            )
    if "route" in _show and len(wchoice.chosen) > 1:
        _s.append(
            {
                "kind": "poly",
                "closed": False,
                "pts": [P(c.x_um, c.y_um) for c in wchoice.chosen],
                "stroke": "rgba(255,255,255,0.7)",
                "dash": "5 4",
                "sw": 1,
            }
        )
    for _c in wchoice.chosen:
        _i = wchoice.candidates.index(_c)
        _s.append(
            {
                "kind": "poly",
                "id": f"c{_i}",
                "pick": True,
                "pts": [
                    P(*q) for q in F.field_corners(_c.x_um, _c.y_um, matrix40, _shape)
                ],
                "stroke": "#30d158",
                "sw": 2,
                "fill": "rgba(48,209,88,0.08)",
                "title": f"#{_c.rank} chosen — wanted {_c.wanted}, other {_c.other}, in edge band {_c.edge}",
            }
        )
        if criteria.edge_margin_um > 0:
            _s.append(
                {
                    "kind": "poly",
                    "pts": [
                        P(*q)
                        for q in F.field_corners(
                            _c.x_um, _c.y_um, matrix40, _shape, criteria.edge_margin_um
                        )
                    ],
                    "stroke": "#30d158",
                    "dash": "3 3",
                    "sw": 1,
                }
            )
        _p0 = P(*F.field_corners(_c.x_um, _c.y_um, matrix40, _shape)[0])
        _s.append(
            {
                "kind": "text",
                "x": _p0[0],
                "y": _p0[1] - 3,
                "text": str(_c.rank),
                "stroke": "#30d158",
                "size": 13,
            }
        )
    map_widget = mo.ui.anywidget(
        Overlay(
            src=png_url(grey, 2600),
            width=900,
            vw=canvas.width_px,
            vh=canvas.height_px,
            shapes=_s,
            um_per_px=canvas.um_per_px,
            picked=(
                f"c{wchoice.candidates.index(cur10)}"
                if cur10 is not None and cur10 in wchoice.candidates
                else ""
            ),
            key_group="10x",
        )
    )
    mo.vstack(
        [
            mo.md(
                "**Map** — white: wall · orange band: wall margin · green: chosen 40× fields (dashed: edge margin) · "
                "filled dots: counted cells · hollow: not counted · faint frames: refused (hover for why). Click a frame to browse it."
            ),
            map_widget,
        ]
    )
    return map_widget, wchoice


@app.cell(hide_code=True)
def _(
    F,
    choices,
    cur10,
    get_removed,
    map_widget,
    set_cur10,
    set_removed,
    wchoice,
):
    _v = map_widget.value
    _seen = F.NAV_SEEN.setdefault(
        id(map_widget), {"seq": _v.get("key_seq", 0), "picked": _v.get("picked", "")}
    )
    _path = F.trajectory(choices)
    if _v.get("picked", "") != _seen["picked"]:
        _seen["picked"] = _v.get("picked", "")
        if _seen["picked"].startswith("c"):
            set_cur10(F.candidate_key(wchoice.candidates[int(_seen["picked"][1:])]))
    elif _v.get("key_seq", 0) != _seen["seq"]:
        _seen["seq"] = _v.get("key_seq", 0)
        _key = _v.get("key")
        _i = _path.index(cur10) if cur10 in _path else -1
        if _key in ("ArrowLeft", "ArrowRight") and _path:
            _j = max(0, _i - 1) if _key == "ArrowLeft" else min(len(_path) - 1, _i + 1)
            set_cur10(F.candidate_key(_path[_j]))
        elif _key in ("x", "Delete") and cur10 is not None:
            _k = F.candidate_key(cur10)
            if _k in get_removed():
                set_removed(get_removed() - {_k})
            elif cur10.reason == "chosen":
                if _i >= 0 and len(_path) > 1:
                    set_cur10(
                        F.candidate_key(
                            _path[_i + 1] if _i + 1 < len(_path) else _path[_i - 1]
                        )
                    )
                set_removed(get_removed() | {_k})


@app.cell(hide_code=True)
def _(F, Overlay, choices, criteria, matrix40, mo, np, png_url, scan10):
    _ws = [w for w in choices]
    _path = F.trajectory(_ws)
    _pad = 1500.0
    _xs = [p[0] for w in _ws for p in F.well_outline(w.geometry)]
    _ys = [p[1] for w in _ws for p in F.well_outline(w.geometry)]
    _x0, _x1, _y0, _y1 = (
        min(_xs) - _pad,
        max(_xs) + _pad,
        min(_ys) - _pad,
        max(_ys) + _pad,
    )
    _upp = max(_x1 - _x0, _y1 - _y0) / 1400.0
    _W, _H = (_x1 - _x0) / _upp, (_y1 - _y0) / _upp

    def _P(x, y):  # noqa: N802
        return [round((x - _x0) / _upp, 1), round((_y1 - y) / _upp, 1)]

    _s = []
    for _w in _ws:
        _s.append(
            {
                "kind": "poly",
                "pts": [_P(*q) for q in F.well_outline(_w.geometry)],
                "stroke": "#ffffff",
                "sw": 1.5,
            }
        )
        _inner = F.well_outline(_w.geometry, criteria.wall_margin_um)
        if _inner:
            _s.append(
                {
                    "kind": "poly",
                    "pts": [_P(*q) for q in _inner],
                    "stroke": "#ff9f0a",
                    "dash": "6 4",
                    "sw": 1,
                }
            )
        _cx, _cy = _P(*_w.geometry.center_um)
        _s.append(
            {
                "kind": "text",
                "x": _cx - 20,
                "y": _cy - _w.geometry.size_um[1] / 2 / _upp - 10,
                "text": f"{_w.well}: {len(_w.chosen)} fields, {sum(c.wanted for c in _w.chosen)} cells",
                "stroke": "#ffffff",
                "size": 13,
            }
        )
    if len(_path) > 1:
        _s.append(
            {
                "kind": "poly",
                "closed": False,
                "pts": [_P(c.x_um, c.y_um) for c in _path],
                "stroke": "#64d2ff",
                "sw": 1.5,
                "title": "the trajectory, in visiting order",
            }
        )
    for _c in _path:
        _s.append(
            {
                "kind": "poly",
                "pts": [
                    _P(*q)
                    for q in F.field_corners(
                        _c.x_um, _c.y_um, matrix40, scan10.image_shape_px
                    )
                ],
                "stroke": "#30d158",
                "sw": 1.5,
                "fill": "rgba(48,209,88,0.25)",
                "title": f"#{_c.rank} {_c.well}: {_c.wanted} cells",
            }
        )
    if _path:
        _a = _P(_path[0].x_um, _path[0].y_um)
        _s.append(
            {
                "kind": "circle",
                "cx": _a[0],
                "cy": _a[1],
                "r": 120 / _upp,
                "stroke": "#ffd60a",
                "sw": 2,
                "title": "start",
            }
        )
        _s.append(
            {
                "kind": "text",
                "x": _a[0] + 8,
                "y": _a[1] - 8,
                "text": "start",
                "stroke": "#ffd60a",
                "size": 13,
            }
        )
    _total = sum(c.wanted for c in _path)
    mo.vstack(
        [
            mo.md(
                f"**Plate overview** — {len(_path)} fields over {sum(1 for w in _ws if w.chosen)} wells, **{_total} cell-size objects** counted; "
                f"allocation `{criteria.allocation}`. Blue: the trajectory (yellow ring: start). Zoom with the wheel."
            ),
            Overlay(
                src=png_url(np.zeros((2, 2), dtype=np.uint8)),
                width=900,
                vw=_W,
                vh=_H,
                shapes=_s,
                um_per_px=_upp,
            ),
        ]
    )


@app.cell
def _(
    CLASS_COLOURS,
    F,
    Overlay,
    choices,
    criteria,
    cur10,
    inverse_of,
    matrix40,
    mo,
    np,
    pixel_offsets,
    png_url,
    scan10,
):
    mo.stop(cur10 is None)
    cand = cur10
    _wc = next(w for w in choices if w.well == cand.well)
    # The 10x frame nearest the field, cropped to the 40x footprint plus a margin.
    _frames = scan10.frames(_wc.well)
    _f = min(
        _frames, key=lambda f: (f.x_um - cand.x_um) ** 2 + (f.y_um - cand.y_um) ** 2
    )
    _img = scan10.image(_f)
    _h, _w = scan10.image_shape_px
    _inv = inverse_of(scan10.matrix_um_per_px)

    def to_px(x, y):
        dc, dr = pixel_offsets(np.array([x - _f.x_um]), np.array([y - _f.y_um]), _inv)
        return float(dc[0]) + (_w - 1) / 2.0, float(dr[0]) + (_h - 1) / 2.0

    _corners = [
        to_px(*q)
        for q in F.field_corners(cand.x_um, cand.y_um, matrix40, scan10.image_shape_px)
    ]
    _cs = [c for c, _ in _corners]
    _rs = [r for _, r in _corners]
    _pad = 40
    _c0, _c1 = int(max(0, min(_cs) - _pad)), int(min(_w, max(_cs) + _pad))
    _r0, _r1 = int(max(0, min(_rs) - _pad)), int(min(_h, max(_rs) + _pad))
    _crop = _img[_r0:_r1, _c0:_c1]
    _sh = [
        {
            "kind": "poly",
            "pts": [[c - _c0, r - _r0] for c, r in _corners],
            "stroke": "#30d158",
            "sw": 2,
        }
    ]
    if criteria.edge_margin_um > 0:
        _sh.append(
            {
                "kind": "poly",
                "pts": [
                    [c - _c0, r - _r0]
                    for c, r in (
                        to_px(*q)
                        for q in F.field_corners(
                            cand.x_um,
                            cand.y_um,
                            matrix40,
                            scan10.image_shape_px,
                            criteria.edge_margin_um,
                        )
                    )
                ],
                "stroke": "#30d158",
                "dash": "3 3",
                "sw": 1,
            }
        )
    for _i, _cell in enumerate(_wc.cells):
        _c, _r = to_px(_cell.x_um, _cell.y_um)
        if _c0 <= _c < _c1 and _r0 <= _r < _r1:
            _col = CLASS_COLOURS.get(_cell.label, "#fff")
            _in = _i in cand.cell_ids
            _sh.append(
                {
                    "kind": "circle",
                    "cx": _c - _c0,
                    "cy": _r - _r0,
                    "r": 6,
                    "stroke": _col,
                    "sw": 2 if _in else 1,
                    "fill": "none",
                    "dash": None if _in else "2 2",
                    "title": f"{_cell.label} {_cell.score:.2f}"
                    + (" — counted" if _in else ""),
                }
            )
    _crop_w = Overlay(
        src=png_url(_crop, 700),
        width=min(560, 4 * (_c1 - _c0)),
        vw=_c1 - _c0,
        vh=_r1 - _r0,
        shapes=_sh,
        um_per_px=scan10.pixel_size_um,
    )
    mo.hstack(
        [
            _crop_w,
            mo.md(f"""**{_wc.well} — {F.REASON_TEXT[cand.reason]}**{f" (#{cand.rank})" if cand.rank is not None else ""}

    - stage ({cand.x_um:.1f}, {cand.y_um:.1f}) µm
    - wanted cells counted: **{cand.wanted}** {dict((k, v) for k, v in cand.counts.items() if v)}
    - cells of other classes in the frame: {cand.other}
    - wanted cells in the edge band ({criteria.edge_margin_um:g} µm): {cand.edge}
    - 10× frame `{_f.name}` (the crop: green = the 40× frame, dashed = edge margin; solid circles counted)"""),
        ],
        justify="start",
        align="start",
    )
    return (cand,)


@app.cell(hide_code=True)
def _(F, cand, choices, get_removed, mo, set_cur10, set_removed):
    _path = F.trajectory(choices)
    _key = F.candidate_key(cand)
    _removed = get_removed()
    _i = _path.index(cand) if cand in _path else None

    def _remove(_):
        if _i is not None and len(_path) > 1:
            set_cur10(
                F.candidate_key(_path[_i + 1] if _i + 1 < len(_path) else _path[_i - 1])
            )
        set_removed(get_removed() | {_key})

    def _step(d):
        def _f(_):
            if _path:
                _j = 0 if _i is None else min(len(_path) - 1, max(0, _i + d))
                set_cur10(F.candidate_key(_path[_j]))

        return _f

    if _key in _removed:
        _btn = mo.ui.button(
            label="Restore this field (x)",
            kind="success",
            on_click=lambda _: set_removed(get_removed() - {_key}),
        )
    else:
        _btn = mo.ui.button(
            label="Remove from the 40× list (x)",
            kind="danger",
            on_click=_remove,
            disabled=cand.reason != "chosen",
        )
    _all = mo.ui.button(
        label=f"Restore all ({len(_removed)} removed)",
        on_click=lambda _: set_removed(frozenset()),
        disabled=not _removed,
    )
    mo.hstack(
        [
            mo.ui.button(label="◀ prev (←)", on_click=_step(-1)),
            mo.ui.button(label="next (→) ▶", on_click=_step(1)),
            mo.md(
                f"field **{'—' if _i is None else _i + 1} of {len(_path)}** on the trajectory"
            ),
            _btn,
            _all,
            mo.md(
                "<small>keys act on the map under the pointer: ← → browse, x remove/restore</small>"
            ),
        ],
        justify="start",
    )


@app.cell(hide_code=True)
def _(mo):
    write_btn = mo.ui.run_button(
        label="Write the selection for the 40× (a copy of the 10× run document)"
    )
    write_btn
    return (write_btn,)


@app.cell
def _(
    F,
    choices,
    criteria,
    matrix40,
    matrix_note,
    mo,
    run10,
    scan10,
    write_btn,
):
    fov_copy = None
    _msg = mo.md("*Not written yet.*")
    if write_btn.value:
        try:
            fov_copy, fov_json = F.write_selection(
                run10, choices, criteria, matrix40, scan10.image_shape_px, matrix_note
            )
            _msg = mo.callout(
                mo.md(
                    f"Wrote **{fov_copy}** ({sum(len(w.chosen) for w in choices)} fields) and `{fov_json}`."
                ),
                kind="success",
            )
        except Exception as _e:
            fov_copy = None
            _msg = mo.callout(
                mo.md(f"**Not written:** {type(_e).__name__}: {_e}"), kind="danger"
            )
        _msg
    _msg

    return (fov_copy,)


@app.cell(hide_code=True)
def _(criteria, fov_copy, mo, profile_in, run10_in):
    _run = run10_in.value or "<RUN>"
    _p = profile_in.value
    _copy = fov_copy or "<RUN-fov.json>"
    mo.md(f"""
    ## 5 · The 40× scan (run by hand)

    The 40× scan goes **into the same run document**; the 10× scan and the chosen fields stay in the copy.
    A turn lowers Z first; the PFS goes off on a turn.

    ```
    smc objective set "{criteria.objective}" --profile {_p} --confirm
    smc run camera-calibration --profile {_p} --run-doc {_run} --param from_kept=true
    smc run scan-plan --profile {_p} --run-doc {_run} --param fields_from={_copy} --param objective="{criteria.objective}"
    smc run scan      --profile {_p} --run-doc {_run} --param cell_focus=map --param focus_map={_copy} --param autofocus=off
    ```
    Then put the run document in **0 · Paths** (40×) and load it below.
    """)


@app.cell(hide_code=True)
def _(F, choices, mo, profile_in):
    _path = F.trajectory(choices)
    mo.stop(not _path)
    _first = _path[0]
    _wells = []
    for _c in _path:
        if _c.well not in _wells:
            _wells.append(_c.well)
    mo.md(f"""
    **Where to focus at the 40× before the scan.** The scan's start anchor is your focus **in the first well of the
    trajectory, {_first.well}**; every other well ({", ".join(_wells[1:]) or "none"}) is anchored from it by a sweep.
    After the turn and the 40× calibration, move to the first field and focus **up from below** to the first sharp
    plane of cells (13–17 µm under the 10×'s cells in session 8; never above them; the rings of the glass bottom's lower
    face lie about 80 µm under the cells):

    ```
    smc stage move {_first.x_um:.1f} {_first.y_um:.1f} --profile {profile_in.value}
    ```
    """)

    return


@app.cell(hide_code=True)
def _(mo):
    load40_btn = mo.ui.run_button(label="Load the 40× scan and the model")
    detect_all_btn = mo.ui.run_button(label="Detect on every frame (cached)")
    mo.vstack(
        [
            mo.md("## 6 · The review"),
            mo.hstack([load40_btn, detect_all_btn], justify="start"),
        ]
    )
    return detect_all_btn, load40_btn


@app.cell
def _(
    F,
    Path,
    load40_btn,
    load_scan,
    mo,
    os,
    profile_in,
    reviewer_in,
    run40_in,
):
    mo.stop(
        not (load40_btn.value or os.environ.get("FOV_AUTOLOAD")),
        mo.md("*Load the 40× scan once it is done.*"),
    )
    from smc.inference import load_model, model_card

    run40 = Path(run40_in.value).expanduser()
    scan40 = load_scan(run40)
    profile40 = F.profile_of(scan40, profile_in.value or None)
    _card = model_card("cell-classes-v2")
    if not os.environ.get("SMC_MODELS"):
        _local = F.REPO / "local" / "models"
        if _local.exists():
            os.environ["SMC_MODELS"] = str(_local)
    with mo.status.spinner(title="loading cell-classes-v2"):
        model = load_model(
            _card,
            preprocessing=_card.preprocessing,
            frame_shape_px=tuple(scan40.image_shape_px),
            frame_um_per_px=scan40.pixel_size_um,
            device="auto",
            score_threshold=0.3,
        )
    cache = F.DetectionCache(run40.parent, "m1", model)
    review = F.ReviewFile(
        run40,
        scan40,
        reviewer_in.value or "reviewer",
        {
            "m1": {
                "model": model.name,
                "sha256": model.weights_sha256,
                "identity": model.identity,
                "score_threshold": 0.3,
            }
        },
    )
    frames40 = list(scan40.frames())
    mo.md(
        f"{len(frames40)} frames in {', '.join(scan40.wells)} · model on {model.runs_on} · review file `{review.path}`"
    )
    return cache, frames40, profile40, review, run40, scan40


@app.cell
def _(cache, frame_digest, frames40, mo, scan40):
    _digests = {}
    _pixels = {}

    def pixels_of(frame):
        if frame.file not in _pixels:
            if len(_pixels) > 64:
                _pixels.clear()
            _pixels[frame.file] = scan40.image(frame)
            _digests[frame.file] = frame_digest(_pixels[frame.file])
        return _pixels[frame.file]

    def digest_of(frame):
        if frame.file not in _digests:
            pixels_of(frame)
        return _digests[frame.file]

    def boxes_of(frame, run_model=True):
        if run_model:
            return cache.boxes(frame, pixels_of(frame), digest_of(frame))
        return cache.cached(frame, digest_of(frame))

    _ = mo
    _ = frames40
    return boxes_of, digest_of


@app.cell
def _(boxes_of, detect_all_btn, frames40, mo):
    if detect_all_btn.value:
        with mo.status.progress_bar(
            total=len(frames40), title="detecting (cached frames are instant)"
        ) as _bar:
            for _f in frames40:
                boxes_of(_f)
                _bar.update()
    detect_done = detect_all_btn.value
    return (detect_done,)


@app.cell(hide_code=True)
def _(F, mo):
    source_pick = mo.ui.dropdown(
        options=list(F.CONFLICT_SOURCES),
        value="classes-of-one-model",
        label="conflict source",
    )
    min_overlap_in = mo.ui.slider(
        0.05, 1.0, 0.05, value=0.3, label="min overlap (iomin)", show_value=True
    )
    score_in = mo.ui.slider(
        0.3, 1.0, 0.05, value=0.3, label="show boxes from score", show_value=True
    )
    mo.hstack([source_pick, min_overlap_in, score_in], justify="start")
    return min_overlap_in, score_in, source_pick


@app.cell
def _(F, boxes_of, detect_done, frames40, min_overlap_in, source_pick):
    _ = detect_done
    _src = F.CONFLICT_SOURCES[source_pick.value](min_overlap=min_overlap_in.value)
    _known = {}
    for _f in frames40:
        _b = boxes_of(_f, run_model=False)
        if _b is not None:
            _known[_f.file] = _b
    conflicts = F.all_conflicts(_src, _known)
    detected_files = set(_known)
    return conflicts, detected_files


@app.cell
def _(mo):
    get_idx, set_idx = mo.state(0)
    get_cidx, set_cidx = mo.state(0)
    get_ver, set_ver = mo.state(0)
    get_removed, set_removed = mo.state(frozenset())
    get_cur10, set_cur10 = mo.state(None)
    return (
        get_cidx,
        get_cur10,
        get_idx,
        get_removed,
        get_ver,
        set_cidx,
        set_cur10,
        set_idx,
        set_removed,
        set_ver,
    )


@app.cell(hide_code=True)
def _(mo):
    view_pick = mo.ui.radio(
        options=["frames", "conflicts"], value="frames", inline=True, label="browse"
    )
    filter_pick = mo.ui.dropdown(
        options=[
            "all",
            "final selection",
            "not judged",
            "good",
            "bad",
            "unsure",
            "with conflicts",
        ],
        value="all",
        label="frames",
    )
    mo.hstack([view_pick, filter_pick], justify="start")
    return filter_pick, view_pick


@app.cell
def _(
    conflicts,
    digest_of,
    filter_pick,
    final_files,
    frames40,
    get_ver,
    review,
):
    _ = get_ver()
    _cfiles = {c.file for c in conflicts}

    def _keep(f):
        v = filter_pick.value
        if v == "all":
            return True
        if v == "with conflicts":
            return f.file in _cfiles
        if v == "final selection":
            return f.file in final_files
        j = review.data["fields"].get(f.file)
        if v == "not judged":
            return j is None
        return j is not None and j["verdict"] == v

    shown = [f for f in frames40 if _keep(f)]
    _ = digest_of
    return (shown,)


@app.cell
def _(conflicts, get_cidx, get_idx, mo, set_cidx, set_idx, shown, view_pick):
    _n = len(shown) if view_pick.value == "frames" else len(conflicts)
    _get, _set = (
        (get_idx, set_idx) if view_pick.value == "frames" else (get_cidx, set_cidx)
    )
    prev_btn = mo.ui.button(label="◀ prev", on_click=lambda _: _set(max(0, _get() - 1)))
    next_btn = mo.ui.button(
        label="next ▶", on_click=lambda _: _set(min(max(_n - 1, 0), _get() + 1))
    )
    jump = mo.ui.number(
        start=0,
        stop=max(_n - 1, 0),
        value=min(_get(), max(_n - 1, 0)),
        label=f"of {_n}",
        on_change=lambda v: _set(int(v)),
    )
    mo.hstack([prev_btn, next_btn, jump], justify="start")


@app.cell
def _(
    boxes_of,
    conflicts,
    frames40,
    get_cidx,
    get_idx,
    get_ver,
    mo,
    shown,
    view_pick,
):
    _ = get_ver()
    mo.stop(
        view_pick.value == "frames" and not shown,
        mo.md("*No frame matches the filter.*"),
    )
    mo.stop(
        view_pick.value == "conflicts" and not conflicts,
        mo.md(
            "*No conflict among the frames detected so far: run the detection, or lower the min overlap.*"
        ),
    )
    if view_pick.value == "frames":
        cur_frame = shown[min(get_idx(), len(shown) - 1)]
        cur_conflict = None
    else:
        cur_conflict = conflicts[min(get_cidx(), len(conflicts) - 1)]
        cur_frame = next(f for f in frames40 if f.file == cur_conflict.file)
    with mo.status.spinner(title=f"model on {cur_frame.name}"):
        cur_boxes = boxes_of(cur_frame)
    return cur_boxes, cur_conflict, cur_frame


@app.cell
def _(
    CLASS_COLOURS,
    Overlay,
    cur_boxes,
    cur_conflict,
    cur_frame,
    digest_of,
    get_ver,
    mo,
    png_url,
    review,
    scan40,
    score_in,
):
    _ = get_ver()
    _dig = digest_of(cur_frame)
    _h, _w = scan40.image_shape_px
    _pair = set()
    if cur_conflict is not None:
        _pair = {
            (cur_conflict.a.output, cur_conflict.a.index),
            (cur_conflict.b.output, cur_conflict.b.index),
        }
    _s = []
    for _b in cur_boxes:
        _inpair = (_b.output, _b.index) in _pair
        if _b.score < score_in.value and not _inpair:
            continue
        _j = review.box(cur_frame.file, _dig, _b)
        _r0, _c0, _r1, _c1 = _b.box_px
        _col = CLASS_COLOURS.get(_b.label, "#fff")
        _s.append(
            {
                "kind": "rect",
                "id": f"{_b.output}:{_b.index}",
                "pick": True,
                "x": _c0,
                "y": _r0,
                "w": _c1 - _c0,
                "h": _r1 - _r0,
                "stroke": _col,
                "sw": 3 if _inpair else 1.5,
                "dash": "6 3" if _j else None,
                "opacity": 1 if (not _pair or _inpair) else 0.35,
                "title": f"{_b.output}:{_b.index} {_b.label} {_b.score:.2f}"
                + (
                    f" — judged {_j['verdict']}"
                    + (f" ({_j['true_label']})" if _j.get("true_label") else "")
                    if _j
                    else ""
                ),
            }
        )
        if _j:
            _s.append(
                {
                    "kind": "text",
                    "x": _c0,
                    "y": _r0 - 4,
                    "text": {"right": "✓", "wrong-class": "≠", "not-an-object": "✗"}[
                        _j["verdict"]
                    ],
                    "stroke": _col,
                    "size": 28,
                }
            )
    _img = scan40.image(cur_frame)
    frame_widget = mo.ui.anywidget(
        Overlay(
            src=png_url(_img, 1100),
            width=820,
            vw=_w,
            vh=_h,
            shapes=_s,
            um_per_px=scan40.pixel_size_um,
            key_group="40x",
        )
    )
    _fj = review.field(cur_frame.file, _dig)
    _cnt = {}
    for _b in cur_boxes:
        if _b.score >= score_in.value:
            _cnt[_b.label] = _cnt.get(_b.label, 0) + 1
    _head = f"**{cur_frame.name}** ({cur_frame.well}) · stage ({cur_frame.x_um:.1f}, {cur_frame.y_um:.1f}) · boxes {_cnt} · field: **{_fj['verdict'] if _fj else 'not judged'}**"
    if cur_conflict is not None:
        _rj = review.resolution(cur_conflict, _dig)
        _head += (
            f"<br>**Conflict** overlap {cur_conflict.overlap:.2f} ({cur_conflict.measure}): "
            f"A = {cur_conflict.a.label} {cur_conflict.a.score:.2f} · B = {cur_conflict.b.label} {cur_conflict.b.score:.2f}"
            f" · resolved: **{_rj['resolution'] + (' → ' + _rj['label'] if _rj.get('label') else '') if _rj else 'no'}**"
        )
    mo.vstack([mo.md(_head), frame_widget])
    return (frame_widget,)


@app.cell(hide_code=True)
def _(
    F,
    conflicts,
    cur_frame,
    digest_of,
    frame_widget,
    get_cidx,
    get_idx,
    get_ver,
    review,
    set_cidx,
    set_idx,
    set_ver,
    shown,
    view_pick,
):
    _v = frame_widget.value
    _seen = F.NAV_SEEN.setdefault(id(frame_widget), {"seq": _v.get("key_seq", 0)})
    if _v.get("key_seq", 0) != _seen["seq"]:
        _seen["seq"] = _v.get("key_seq", 0)
        _key = _v.get("key")
        if view_pick.value == "frames":
            _get, _set, _n = get_idx, set_idx, len(shown)
        else:
            _get, _set, _n = get_cidx, set_cidx, len(conflicts)
        if _key == "ArrowLeft":
            _set(max(0, _get() - 1))
        elif _key == "ArrowRight":
            _set(min(max(_n - 1, 0), _get() + 1))
        elif _key in ("g", "b", "u"):
            review.judge_field(
                cur_frame.file,
                digest_of(cur_frame),
                {"g": "good", "b": "bad", "u": "unsure"}[_key],
            )
            set_ver(get_ver() + 1)


@app.cell
def _(
    cur_boxes,
    cur_conflict,
    cur_frame,
    digest_of,
    frame_widget,
    get_ver,
    mo,
    review,
    set_ver,
):
    _picked = frame_widget.value.get("picked")
    sel_box = next((b for b in cur_boxes if f"{b.output}:{b.index}" == _picked), None)
    _dig = digest_of(cur_frame)

    def _bump():
        set_ver(get_ver() + 1)

    def _field(v):
        return lambda _: (review.judge_field(cur_frame.file, _dig, v), _bump())

    true_label = mo.ui.dropdown(
        options=["single", "doublet", "debris"], value="single", label="true class"
    )

    def _box(v):
        return lambda _: (
            sel_box is not None
            and review.judge_box(
                cur_frame.file,
                _dig,
                sel_box,
                v,
                true_label.value if v == "wrong-class" else None,
            ),
            _bump(),
        )

    _field_row = mo.hstack(
        [
            mo.md("**Field:**"),
            mo.ui.button(
                label="good (g)",
                kind="success",
                on_click=_field("good"),
                keyboard_shortcut="Ctrl-g",
            ),
            mo.ui.button(
                label="bad (b)",
                kind="danger",
                on_click=_field("bad"),
                keyboard_shortcut="Ctrl-b",
            ),
            mo.ui.button(label="unsure", on_click=_field("unsure")),
            mo.ui.button(label="clear", on_click=_field(None)),
        ],
        justify="start",
    )
    _box_row = mo.hstack(
        [
            mo.md(
                f"**Box** {('`' + _picked + '` ' + sel_box.label + f' {sel_box.score:.2f}') if sel_box else '(click a box)'}:"
            ),
            mo.ui.button(
                label="right", on_click=_box("right"), disabled=sel_box is None
            ),
            mo.ui.button(
                label="wrong class →",
                on_click=_box("wrong-class"),
                disabled=sel_box is None,
            ),
            true_label,
            mo.ui.button(
                label="not an object",
                on_click=_box("not-an-object"),
                disabled=sel_box is None,
            ),
            mo.ui.button(label="clear", on_click=_box(None), disabled=sel_box is None),
        ],
        justify="start",
    )
    _rows = [_field_row, _box_row]
    if cur_conflict is not None:

        def _res(r, label=None):
            return lambda _: (review.resolve(cur_conflict, _dig, r, label), _bump())

        _rows.append(
            mo.hstack(
                [
                    mo.md("**Conflict:**"),
                    mo.ui.button(
                        label=f"A is right ({cur_conflict.a.label})",
                        on_click=_res("a", cur_conflict.a.label),
                    ),
                    mo.ui.button(
                        label=f"B is right ({cur_conflict.b.label})",
                        on_click=_res("b", cur_conflict.b.label),
                    ),
                    mo.ui.button(
                        label="two objects (both right)", on_click=_res("both")
                    ),
                    mo.ui.button(label="neither", on_click=_res("neither")),
                    mo.ui.button(label="clear", on_click=_res(None)),
                ],
                justify="start",
            )
        )
    mo.vstack(_rows)


@app.cell(hide_code=True)
def _(conflicts, detected_files, frames40, get_ver, mo, review):
    _ = get_ver()
    _c = review.counts()
    mo.md(
        f"**So far:** {_c} · frames detected {len(detected_files)}/{len(frames40)} · conflicts found {len(conflicts)} · file `{review.path.name}`"
    )


@app.cell(hide_code=True)
def _(F, criteria, mo):
    goal_in = mo.ui.dropdown(
        options=[*F.GOALS, "custom weights"], value="most singles", label="goal"
    )
    w_single_in = mo.ui.number(
        start=-10, stop=10, step=0.5, value=1, label="weight single"
    )
    w_doublet_in = mo.ui.number(
        start=-10, stop=10, step=0.5, value=0, label="weight doublet"
    )
    w_debris_in = mo.ui.number(
        start=-10, stop=10, step=0.5, value=0, label="weight debris"
    )
    min_target_in = mo.ui.number(
        start=0, stop=200, value=1, label="min objects of the goal's classes"
    )
    max_debris_in = mo.ui.number(
        start=-1, stop=500, value=-1, label="max debris (-1: none)"
    )
    final_alloc_in = mo.ui.radio(
        options=["most-overall", "per-well"],
        value="most-overall",
        label="allocation",
        inline=True,
    )
    final_total_in = mo.ui.number(
        start=1, stop=2000, value=20, label="final fields in all"
    )
    final_per_well_in = mo.ui.number(
        start=1, stop=500, value=10, label="final fields per well (max)"
    )
    only_good_in = mo.ui.checkbox(value=False, label="only frames judged good")
    final_score_in = mo.ui.slider(
        0.3, 1.0, 0.05, value=0.5, label="box score from", show_value=True
    )
    mo.vstack(
        [
            mo.md(
                "## 6b · Final selection (the 40× stage)\n\nThe model's boxes, one label per object (the cells stage's suppression), "
                "**your corrections first** (resolved conflicts, wrong class, not an object); a box in the edge band "
                f"({criteria.edge_margin_um:g} µm, section 2) is not counted. Frames judged bad are out."
            ),
            mo.hstack(
                [goal_in, w_single_in, w_doublet_in, w_debris_in], justify="start"
            ),
            mo.hstack([min_target_in, max_debris_in, final_score_in], justify="start"),
            mo.hstack(
                [final_alloc_in, final_total_in, final_per_well_in, only_good_in],
                justify="start",
            ),
        ]
    )
    return (
        final_alloc_in,
        final_per_well_in,
        final_score_in,
        final_total_in,
        goal_in,
        max_debris_in,
        min_target_in,
        only_good_in,
        w_debris_in,
        w_doublet_in,
        w_single_in,
    )


@app.cell(hide_code=True)
def _(
    F,
    boxes_of,
    criteria,
    detect_done,
    digest_of,
    final_alloc_in,
    final_per_well_in,
    final_score_in,
    final_total_in,
    frames40,
    get_ver,
    goal_in,
    max_debris_in,
    min_target_in,
    mo,
    only_good_in,
    review,
    scan40,
    w_debris_in,
    w_doublet_in,
    w_single_in,
):
    _ = get_ver()
    _ = detect_done
    _weights = (
        {
            "single": float(w_single_in.value),
            "doublet": float(w_doublet_in.value),
            "debris": float(w_debris_in.value),
        }
        if goal_in.value == "custom weights"
        else F.GOALS[goal_in.value]
    )
    final_params = F.FinalParams(
        weights=_weights,
        min_target=int(min_target_in.value),
        max_debris=None if max_debris_in.value < 0 else int(max_debris_in.value),
        allocation=final_alloc_in.value,
        total_fields=int(final_total_in.value),
        per_well=int(final_per_well_in.value),
        only_good=bool(only_good_in.value),
        edge_margin_um=criteria.edge_margin_um,
        score_min=float(final_score_in.value),
    )
    final_ratings = F.final_selection(
        frames40,
        lambda f: boxes_of(f, run_model=False),
        digest_of,
        review,
        final_params,
        scan40.image_shape_px,
        scan40.pixel_size_um,
    )
    final_frames = [
        r.frame
        for r in sorted(
            (r for r in final_ratings if r.reason == "final"), key=lambda r: r.rank
        )
    ]
    final_files = {f.file for f in final_frames}
    _rows = [
        {
            "rank": r.rank,
            "frame": r.frame.name,
            "well": r.frame.well,
            "score": r.score,
            **r.counts,
            "in edge band": r.edge,
            "verdict": r.verdict or "",
            "status": r.reason,
        }
        for r in sorted(final_ratings, key=lambda r: (r.reason != "final", -r.score))
    ]
    _tot = {}
    for _r in final_ratings:
        if _r.reason == "final":
            for _k, _v in _r.counts.items():
                _tot[_k] = _tot.get(_k, 0) + _v
    mo.vstack(
        [
            mo.md(
                f"**{len(final_frames)} final fields** of {len(final_ratings)} frames detected ({len(frames40)} in the scan) · objects in them: {_tot}"
            ),
            mo.ui.table(_rows, selection=None, page_size=10),
        ]
    )
    return final_files, final_frames


@app.cell(hide_code=True)
def _(mo):
    export_btn = mo.ui.run_button(
        label="Export the final selection to NIS", kind="success"
    )
    mo.vstack(
        [
            mo.md(
                "## 7 · Export to NIS\n\nThe **final selection** (6b), in the scan's order, at their readback XY with Z or the PFS offset as `route` gives a stop."
            ),
            export_btn,
        ]
    )
    return (export_btn,)


@app.cell
def _(F, export_btn, final_frames, mo, profile40, review, run40, scan40):
    mo.stop(not export_btn.value)
    _good = list(final_frames)
    mo.stop(
        not _good,
        mo.callout(
            mo.md("The final selection is empty: run the detection, loosen 6b."),
            kind="warn",
        ),
    )
    _pos, _mode, _notes = F.nis_positions(scan40, _good, profile40)
    _path = (
        run40.parent
        / "nis-export"
        / f"fov-experiment-{review.path.stem.removeprefix('fov-experiment-')}.xml"
    )
    _data = F.write_nis(_path, _pos)
    review.data["exports"].append(
        {
            "file": _path.name,
            "positions": len(_pos),
            "mode": _mode,
            "frames": [f.file for f in _good],
            "written_utc": F._now(),
        }
    )
    review.save()
    mo.vstack(
        [
            mo.callout(
                mo.md(
                    f"Wrote **{_path}**: {len(_pos)} positions, mode `{_mode}`."
                    + ("<br>" + "<br>".join(_notes) if _notes else "")
                ),
                kind="success",
            ),
            mo.download(
                data=_data,
                filename=_path.name,
                mimetype="application/xml",
                label="download the XML",
            ),
        ]
    )


@app.cell
def _(F, criteria, mo, run10, scan10):
    objects10 = []
    with mo.status.progress_bar(
        total=len(criteria.wells),
        title="low-mag-survey on the 10x pixels (~80 s a well the first time, cached after)",
    ) as _bar:
        for _w in criteria.wells:
            objects10.extend(
                F.survey_objects(scan10, _w, cache_dir=run10.parent / "selection")
            )
            _bar.update()
    return (objects10,)


if __name__ == "__main__":
    app.run()
