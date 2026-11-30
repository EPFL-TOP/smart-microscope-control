# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "marimo",
#     "anywidget",
#     "traitlets",
#     "numpy",
#     "scipy",
#     "scikit-image",
#     "tifffile",
#     "pillow",
#     "matplotlib",
# ]
# ///
"""Throwaway experiment: a plausible 40x field anywhere.

Built from the 10x scan and the surrounding 40x frames.

Click on the 10x mosaic: a 40x field of view is placed there (off the 40x scan's
lattice in general) and synthesised from the 40x frames that overlap it, registered
on the 10x, with the 10x (upsampled, mapped to 40x intensities) filling what no 40x
frame covers.
"""

import marimo

__generated_with = "0.26.0"
app = marimo.App(width="full")

with app.setup:
    import base64
    import functools
    import io
    import json
    import os
    from pathlib import Path

    import anywidget
    import marimo as mo
    import matplotlib.pyplot as plt
    import numpy as np
    import tifffile
    import traitlets
    from PIL import Image
    from scipy import ndimage as ndi
    from skimage.feature import match_template

    # The 2026-11-24 datasets (docs/algorithms/datasets.md), from the lab's share and
    # unzipped under local/ of the clone, as the guide says; SMC_DATASETS is the folder
    # that holds them, when it is another. SMC_SCANS_2026_11_24 is a folder of the
    # session's own run documents (run-10x.json, run-40x-C3.json), read instead.
    # A frame is read from its run document's folder (load_scan), so both layouts work.
    _SESSION = os.environ.get("SMC_SCANS_2026_11_24", "").strip()
    if _SESSION:
        DATA = Path(_SESSION)
        RUN_10X = DATA / "run-10x.json"
        _RUNS_40X = {w: DATA / f"run-40x-{w}.json" for w in ("C3", "C4")}
    else:
        DATA = Path(
            os.environ.get("SMC_DATASETS", "").strip()
            or Path(__file__).resolve().parents[2] / "local"
        )
        RUN_10X = DATA / "2026-11-24-10x-4wells" / "run.json"
        _RUNS_40X = {w: DATA / f"2026-11-24-40x-{w}" / "run.json" for w in ("C3", "C4")}
    # The wells with a 40x dataset here: one is enough for the demo.
    RUN_40X = {w: p for w, p in _RUNS_40X.items() if p.exists()}
    CACHE = Path(os.environ.get("SMC_SYNTH_CACHE", Path(__file__).parent / "__cache__"))
    CACHE.mkdir(exist_ok=True)


@app.cell
def _():
    mo.md(r"""
    # A 40x field anywhere: 10x + neighbouring 40x frames

    **Data**: 2026-11-24, `run-10x.json` (4 wells × 109 frames) and the dense 40x
    scans of C3 and C4 (1544 frames each, 10 % overlap).

    **How a field is made** (all in the 10x's stage frame):

    1. *Flat fields* for each objective: median of many frames (no dark frame).
    2. *Objective offset*: the 40x positions were recorded in the 10x's frame and the
       offset between the objectives was never measured. It is estimated here by
       summing normalised cross-correlation surfaces of many 40x frames (blurred to the
       10x's resolution) against the 10x, which finds one sharp peak; it can be
       overridden by hand.
    3. *40x tiles*: every 40x frame that overlaps the clicked field is resampled
       (bilinear) onto the field's pixel grid, with a feathered weight near its edges.
    4. *10x fill*: where no 40x tile covers the field, the 10x (bicubic) mapped to 40x
       intensities by a linear fit, optionally with 40x-like noise.

    To see whether this is *plausible*, emulate a sparser 40x scan (keep every k-th
    field) and/or hold the nearest real 40x field out and compare.
    """)


@app.function
def load_scan(path):
    """The scan stage of a run document: camera matrix, shape, frames."""
    stages = json.loads(path.read_text(encoding="utf-8"))["stages"]
    res = stages["scan"]["result"]
    return {
        "objective": res["objective"],
        "matrix": np.array(res["matrix_um_per_px"], dtype=float),
        "shape": tuple(res["image_shape_px"]),
        # Each frame's file made absolute, from its run document's folder: the 10x
        # and each 40x well are datasets of their own (`DATA / file` keeps it).
        "frames": [{**f, "file": str(path.parent / f["file"])} for f in res["frames"]],
    }


@app.function
@functools.lru_cache(maxsize=1)
def scan10():
    return load_scan(RUN_10X)


@app.function
@functools.lru_cache(maxsize=2)
def scan40(well):
    s = load_scan(RUN_40X[well])
    xy = np.array([[f["x_um"], f["y_um"]] for f in s["frames"]])
    # lattice indices (the plan's rows/columns), from the positions
    for axis in (0, 1):
        v = np.sort(np.unique(np.round(xy[:, axis], 0)))
        d = np.diff(v)
        step = np.median(d[d > 50])
        idx = np.round((xy[:, axis] - xy[:, axis].min()) / step).astype(int)
        s["lattice_" + "xy"[axis]] = idx
        s["step_" + "xy"[axis]] = step
    s["xy"] = xy
    return s


@app.function
def read_frame(frame):
    return tifffile.imread(DATA / frame["file"]).astype(np.float32)


@app.function
def block_mean(a, k):
    h, w = (a.shape[0] // k) * k, (a.shape[1] // k) * k
    return a[:h, :w].reshape(h // k, k, w // k, k).mean(axis=(1, 3))


@app.function
def stage_to_px(X, Y, xc, yc, matrix, shape):
    """Frame pixel coordinates (col, row) of stage points, for a frame centred at (xc, yc).

    Same convention as smc.plugins.geometry: stage = centre + M @ (col - c0, row - r0),
    with (c0, r0) = ((W-1)/2, (H-1)/2).
    """
    inv = np.linalg.inv(matrix)
    dx, dy = X - xc, Y - yc
    col = (shape[1] - 1) / 2 + inv[0, 0] * dx + inv[0, 1] * dy
    row = (shape[0] - 1) / 2 + inv[1, 0] * dx + inv[1, 1] * dy
    return col, row


@app.function
def px_to_stage(col, row, xc, yc, matrix, shape):
    dc, dr = col - (shape[1] - 1) / 2, row - (shape[0] - 1) / 2
    return (
        xc + matrix[0, 0] * dc + matrix[0, 1] * dr,
        yc + matrix[1, 0] * dc + matrix[1, 1] * dr,
    )


@app.function
def flat_field(frames, k=8, n=300, seed=0):
    """Median of block-mean frames, normalised to mean 1 (no dark frame: the bias is folded in)."""
    rng = np.random.default_rng(seed)
    pick = rng.choice(len(frames), size=min(n, len(frames)), replace=False)
    small = np.stack([block_mean(read_frame(frames[i]), k) for i in pick])
    small /= np.median(small, axis=(1, 2), keepdims=True)
    med = np.median(small, axis=0)
    return med / med.mean()


@app.function
def cached(name, fn):
    # bump the version when an algorithm behind a cached result changes
    p = (
        CACHE / f"{name}_v4.npy"
        if not name.startswith("flat")
        else CACHE / f"{name}.npy"
    )
    if p.exists():
        return np.load(p, allow_pickle=True)
    a = fn()
    np.save(p, a, allow_pickle=True)
    return np.load(p, allow_pickle=True)


@app.function
@functools.lru_cache(maxsize=4)
def flat_full(name, h, w):
    if name == "flat10":
        small = cached(name, lambda: flat_field(scan10()["frames"], n=436))
    else:
        small = cached(name, lambda: flat_field(scan40(name.split("_")[1])["frames"]))
    zoom = (h / small.shape[0], w / small.shape[1])
    return ndi.zoom(small, zoom, order=1, mode="nearest")[:h, :w].astype(np.float32)


@app.function
@functools.lru_cache(maxsize=96)
def read_corrected(file, flat_name, h, w):
    """A frame divided by its objective's flat field (cached: neighbours are re-read a lot)."""
    return tifffile.imread(DATA / file).astype(np.float32) / flat_full(flat_name, h, w)


@app.function
def half_diag_um(matrix, shape):
    x, y = px_to_stage(-0.5, -0.5, 0.0, 0.0, matrix, shape)
    return float(np.hypot(x, y))


@app.function
def contributions(
    scan,
    flat_name,
    X,
    Y,
    offset=(0.0, 0.0),
    order=1,
    keep=None,
    per_frame=None,
    ratio=None,
):
    """Each frame of `scan` that covers some of the stage points (X, Y), resampled there.

    A frame's content is taken to lie at its recorded centre plus `offset`. Returns a
    list of (frame index, values, distance to the frame's edge in px; <= 0 outside).
    """
    m, sh = scan["matrix"], scan["shape"]
    xc, yc = float(X.mean()), float(Y.mean())
    reach = half_diag_um(m, sh) + 0.5 * float(np.hypot(np.ptp(X), np.ptp(Y)))
    out = []
    for i, f in enumerate(scan["frames"]):
        if keep is not None and not keep[i]:
            continue
        o = per_frame.get(i, offset) if per_frame else offset
        fx, fy = f["x_um"] + o[0], f["y_um"] + o[1]
        if np.hypot(fx - xc, fy - yc) > reach:
            continue
        col, row = stage_to_px(X, Y, fx, fy, m, sh)
        d = np.minimum.reduce(
            [col + 0.5, sh[1] - 0.5 - col, row + 0.5, sh[0] - 0.5 - row]
        )
        if d.max() <= 0:
            continue
        img = read_corrected(f["file"], flat_name, *sh)
        if ratio is not None:
            img = img * ratio
        vals = ndi.map_coordinates(img, [row, col], order=order, mode="nearest")
        out.append((i, vals.astype(np.float32), d.astype(np.float32)))
    return out


@app.function
def most_interior(contribs, shape):
    """Per point, the value of the frame in which it lies furthest from the edge (nan if none)."""
    vals = np.full(shape, np.nan, dtype=np.float32)
    best = np.zeros(shape, dtype=np.float32)
    for _, v, d in contribs:
        take = d > best
        vals[take] = v[take]
        best[take] = d[take]
    return vals


@app.function
def highpass(a, sigma):
    return a - ndi.gaussian_filter(a, sigma)


@app.function
def ncc_map(well, i, centre_off, half_um, grid_um, hp_um=12.0):
    """NCC of 40x frame i, blurred to ~10x resolution, against the 10x.

    Over offsets within +-half_um of centre_off. Returns (map, offset of each map index).
    """
    s10, s40 = scan10(), scan40(well)
    m40, sh40 = s40["matrix"], s40["shape"]
    f = s40["frames"][i]
    n = int(370 / grid_um)  # inside the (rotated) 40x frame: no padded corners
    mwin = round(half_um / grid_um)
    u = (np.arange(n) - (n - 1) / 2) * grid_um
    uw = (np.arange(n + 2 * mwin) - (n + 2 * mwin - 1) / 2) * grid_um
    X, Y = np.meshgrid(f["x_um"] + u, f["y_um"] - u)
    col, row = stage_to_px(X, Y, f["x_um"], f["y_um"], m40, sh40)
    img = read_corrected(f["file"], f"flat40_{well}", *sh40)
    a40 = ndi.map_coordinates(ndi.gaussian_filter(img, 3), [row, col], order=1)
    cx, cy = f["x_um"] + centre_off[0], f["y_um"] + centre_off[1]
    Xw, Yw = np.meshgrid(cx + uw, cy - uw)
    keep10 = [g["well"] == well for g in s10["frames"]]
    a10 = most_interior(contributions(s10, "flat10", Xw, Yw, keep=keep10), Xw.shape)
    if not np.isfinite(a10).all():
        return None
    s = hp_um / grid_um
    mp = match_template(highpass(a10, s), highpass(a40, s))
    return mp, (mwin, grid_um, centre_off)


@app.function
def map_peak(mp, meta):
    """Sub-grid peak of an NCC map (parabola per axis) -> (dx, dy, z)."""
    mwin, grid_um, (c0, c1) = meta
    pr, pc = np.unravel_index(np.argmax(mp), mp.shape)

    def sub(a, b, c):
        den = a - 2 * b + c
        return 0.0 if den == 0 else 0.5 * (a - c) / den

    fr = (
        sub(mp[pr - 1, pc], mp[pr, pc], mp[pr + 1, pc])
        if 0 < pr < mp.shape[0] - 1
        else 0
    )
    fc = (
        sub(mp[pr, pc - 1], mp[pr, pc], mp[pr, pc + 1])
        if 0 < pc < mp.shape[1] - 1
        else 0
    )
    z = (mp.max() - mp.mean()) / max(mp.std(), 1e-12)
    return (
        c0 + (pc + fc - mwin) * grid_um,
        c1 - (pr + fr - mwin) * grid_um,
        float(z),
    )


@app.function
def estimate_offset(well, n_frames=300, seed=0):
    """The 40x-to-10x offset, from many 40x frames matched against the 10x.

    1. coarse: each frame's NCC map over +-320 um at 2 um; frames with a sharp peak
       (z > 10) vote, the mode of the votes is the offset (bead patterns give a few
       false matches elsewhere);
    2. fine: the NCC maps of the agreeing frames, +-12 um at 1 um, summed, sub-grid peak.
    Then a linear map 10x -> 40x intensities at that offset, and the 40x pixel noise.
    """
    s10, s40 = scan10(), scan40(well)
    m40, sh40 = s40["matrix"], s40["shape"]
    rng = np.random.default_rng(seed)
    votes = []
    for i in rng.choice(len(s40["frames"]), size=n_frames, replace=False):
        r = ncc_map(well, int(i), (0.0, 0.0), 320.0, 2.0)
        if r is None:
            continue
        dx, dy, z = map_peak(*r)
        votes.append((int(i), dx, dy, z))
    v = np.array(votes)
    sharp = v[v[:, 3] > 10]
    H, xe, ye = np.histogram2d(
        sharp[:, 1], sharp[:, 2], bins=[np.arange(-324, 325, 8)] * 2
    )
    bi, bj = np.unravel_index(H.argmax(), H.shape)
    mx, my = xe[bi] + 4, ye[bj] + 4
    agree = sharp[np.hypot(sharp[:, 1] - mx, sharp[:, 2] - my) < 20]
    coarse = (float(np.median(agree[:, 1])), float(np.median(agree[:, 2])))

    # fine: per-frame sub-grid peaks, median (a summed map is biased by the wall's
    # 1-D ridges in wells where many frames see the wall)
    acc, meta, fine = None, None, []
    for i in agree[:, 0].astype(int)[:60]:
        r = ncc_map(well, int(i), coarse, 12.0, 1.0)
        if r is None:
            continue
        acc = r[0] if acc is None else acc + r[0]
        meta = r[1]
        dx, dy, _ = map_peak(*r)
        fine.append((dx, dy, float(r[0].max())))
    fine = np.array(fine)
    good = fine[
        (fine[:, 2] > 0.3)
        & (np.hypot(fine[:, 0] - coarse[0], fine[:, 1] - coarse[1]) < 10)
    ]
    ox, oy = float(np.median(good[:, 0])), float(np.median(good[:, 1]))
    zf = float(1.4826 * np.median(np.abs(good[:, :2] - [ox, oy])))  # spread (um)

    keep10 = [f["well"] == well for f in s10["frames"]]
    u = (np.arange(200) - 99.5) * 2.0
    xs, ys, noise = [], [], []
    for i in agree[:, 0].astype(int)[:60]:
        f = s40["frames"][i]
        X, Y = np.meshgrid(f["x_um"] + ox + u, f["y_um"] + oy - u)
        col, row = stage_to_px(X, Y, f["x_um"] + ox, f["y_um"] + oy, m40, sh40)
        img = read_corrected(f["file"], f"flat40_{well}", *sh40)
        a40 = ndi.map_coordinates(ndi.gaussian_filter(img, 4), [row, col], order=1)
        a10 = most_interior(contributions(s10, "flat10", X, Y, keep=keep10), X.shape)
        ok = np.isfinite(a10)
        xs.append(a10[ok][::7])
        ys.append(a40[ok][::7])
        hp = highpass(img[200:-200, 200:-200], 2.0)
        noise.append(1.4826 * np.median(np.abs(hp - np.median(hp))))
    x, y = np.concatenate(xs), np.concatenate(ys)
    lo, hi = np.percentile(x, [1, 99])
    sel = (x > lo) & (x < hi)
    a, b = np.polyfit(x[sel], y[sel], 1)
    return {
        "offset": (float(ox), float(oy)),
        "coarse": coarse,
        "spread_um": float(zf),
        "fine": fine,
        "votes": v,
        "n_agree": len(agree),
        "fine_acc": acc,
        "fine_meta": meta,
        "map": (float(a), float(b)),
        "noise40": float(np.median(noise)),
        "fit_xy": (x[sel][::20], y[sel][::20]),
    }


@app.cell
def _():
    well_pick = mo.ui.dropdown(options=list(RUN_40X), value="C3", label="well")
    _s10 = scan10()
    mo.hstack(
        [
            well_pick,
            mo.md(
                f"10x: {_s10['objective']}, {len(_s10['frames'])} frames · "
                + " · ".join(f"40x {w}: 1544 frames" for w in RUN_40X)
            ),
        ],
        justify="start",
    )
    return (well_pick,)


@app.cell
def _(well_pick):
    well = well_pick.value
    s40 = scan40(well)
    with mo.status.spinner(title="flat fields (cached after the first run)"):
        flat_full("flat10", *scan10()["shape"])
        flat_full(f"flat40_{well}", *s40["shape"])
    _fig, _ax = plt.subplots(1, 2, figsize=(8, 3.2))
    for _a, _n, _t in zip(
        _ax,
        ["flat10", f"flat40_{well}"],
        ["10x flat", f"40x flat ({well})"],
        strict=True,
    ):
        _im = _a.imshow(np.load(CACHE / f"{_n}.npy"), cmap="magma")
        _a.set_title(_t)
        _a.axis("off")
        _fig.colorbar(_im, ax=_a, shrink=0.8)
    _fig.tight_layout()
    mo.accordion({"Flat fields": _fig})
    return s40, well


@app.cell
def _(well):
    with mo.status.spinner(
        title=f"estimating the 40x↔10x offset in {well} (~30 s, cached after)"
    ):
        est = cached(f"offset_{well}", lambda: estimate_offset(well)).item()
    return (est,)


@app.cell
def _(est, well):
    _fig, _ax = plt.subplots(1, 3, figsize=(15, 4.2))
    _v = est["votes"]
    _sc = _ax[0].scatter(
        _v[:, 1], _v[:, 2], c=np.minimum(_v[:, 3], 30), s=8, cmap="viridis"
    )
    _fig.colorbar(_sc, ax=_ax[0], label="peak z")
    _ax[0].plot(*est["offset"], "r+", ms=16)
    _ax[0].set_title(
        f"each 40x frame's best match ({len(_v)} frames; {est['n_agree']} sharp ones agree)",
        fontsize=10,
    )
    _ax[0].set_xlabel("dx (µm)")
    _ax[0].set_ylabel("dy (µm)")
    _mw, _g, (_c0, _c1) = est["fine_meta"]
    _h = _mw * _g
    _ax[1].imshow(
        est["fine_acc"],
        cmap="viridis",
        extent=(_c0 - _h, _c0 + _h, _c1 - _h, _c1 + _h),
    )
    _fn = est["fine"]
    _ax[1].scatter(
        _fn[:, 0], _fn[:, 1], s=10, c=_fn[:, 2], cmap="magma", vmin=0, vmax=1
    )
    _ax[1].plot(*est["offset"], "c+", ms=18, mew=2)
    _ax[1].set_title(
        f"fine: Σ NCC map, dots = per-frame peaks (spread {est['spread_um']:.1f} µm)",
        fontsize=10,
    )
    _ax[1].set_xlabel("dx (µm)")
    _ax = _ax[1:]
    _x, _y = est["fit_xy"]
    _ax[1].plot(_x, _y, ",", alpha=0.3)
    _xx = np.linspace(_x.min(), _x.max(), 10)
    _a, _b = est["map"]
    _ax[1].plot(_xx, _a * _xx + _b, "r-")
    _ax[1].set_title(f"10x → 40x intensity: {_a:.4f}·I10 + {_b:.3f}", fontsize=10)
    _ax[1].set_xlabel("10x (flat-corrected)")
    _ax[1].set_ylabel("40x blurred (flat-corrected)")
    _fig.tight_layout()
    mo.accordion(
        {
            f"Offset estimate for {well}: dx = {est['offset'][0]:.1f} µm, "
            f"dy = {est['offset'][1]:.1f} µm ({est['n_agree']} frames agree); "
            f"40x noise σ = {est['noise40']:.4f}": _fig
        }
    )


@app.cell
def _(well):
    with mo.status.spinner(
        title=f"fitting the 40x matrix to the overlaps of {well} (~40 s, cached after)"
    ):
        cal = cached(f"cal40_{well}", lambda: calibrate_40x(well)).item()
    _P, _ok = cal["pairs"], cal["ok"]
    _m0, _m1 = scan40(well)["matrix"], cal["matrix"]
    _s0 = np.linalg.svd(_m0, compute_uv=False)
    _s1 = np.linalg.svd(_m1, compute_uv=False)
    _fig, _ax = plt.subplots(1, 2, figsize=(10, 4.2))
    _ax[0].scatter(_P[~_ok, 9], _P[~_ok, 8], s=6, c="lightgrey", label="outliers")
    _ax[0].scatter(_P[_ok, 9], _P[_ok, 8], s=8, c="C0", label="neighbour pairs")
    _ax[0].set_xlim(-25, 25)
    _ax[0].set_ylim(-25, 25)
    _ax[0].axhline(0, c="k", lw=0.5)
    _ax[0].axvline(0, c="k", lw=0.5)
    _ax[0].set_title("overlap misfit with the recorded matrix (px)", fontsize=10)
    _ax[0].set_xlabel("columns")
    _ax[0].set_ylabel("rows")
    _ax[0].legend(fontsize=8)
    _ax[1].hist(
        [np.hypot(_P[_ok, 8], _P[_ok, 9]), cal["residual_px"][_ok]],
        bins=np.linspace(0, 20, 41),
        label=["recorded matrix", "fitted matrix"],
    )
    _ax[1].set_title("|misfit| of the inlier pairs (px)", fontsize=10)
    _ax[1].legend(fontsize=8)
    _fig.tight_layout()
    mo.accordion(
        {
            f"40x matrix from the overlaps of {well}: pixel {_s0[0]:.5f}/{_s0[1]:.5f} → "
            f"{_s1[0]:.5f}/{_s1[1]:.5f} µm, median misfit "
            f"{np.median(np.hypot(_P[_ok, 8], _P[_ok, 9])):.1f} → "
            f"{np.median(cal['residual_px'][_ok]):.1f} px "
            f"({_ok.sum()} of {len(_P)} pairs)": _fig
        }
    )


@app.function
def build_mosaic(well, um_per_px):
    """10x mosaic in stage axes (x right, y up), flat-corrected, by inverse mapping."""
    s = scan10()
    frames = [f for f in s["frames"] if f["well"] == well]
    matrix, shape = s["matrix"], s["shape"]
    corners = []
    for f in frames:
        for c, r in [(0, 0), (shape[1], 0), (shape[1], shape[0]), (0, shape[0])]:
            corners.append(
                px_to_stage(c - 0.5, r - 0.5, f["x_um"], f["y_um"], matrix, shape)
            )
    xs, ys = np.array(corners).T
    x_min, y_max = xs.min(), ys.max()
    W = int(np.ceil((xs.max() - x_min) / um_per_px))
    H = int(np.ceil((y_max - ys.min()) / um_per_px))
    canvas = np.full((H, W), np.nan, dtype=np.float32)
    k = max(1, round(um_per_px / np.sqrt(abs(np.linalg.det(matrix)))))
    half = half_diag_um(matrix, shape) * 1.02
    for f in frames:
        small = block_mean(read_corrected(f["file"], "flat10", *shape), k)
        fx, fy = f["x_um"], f["y_um"]
        c0 = max(int((fx - half - x_min) / um_per_px), 0)
        c1 = min(int((fx + half - x_min) / um_per_px) + 1, W)
        r0 = max(int((y_max - fy - half) / um_per_px), 0)
        r1 = min(int((y_max - fy + half) / um_per_px) + 1, H)
        cols, rows = np.meshgrid(np.arange(c0, c1), np.arange(r0, r1))
        X = x_min + (cols + 0.5) * um_per_px
        Y = y_max - (rows + 0.5) * um_per_px
        sc, sr = stage_to_px(X, Y, fx, fy, matrix * k, small.shape)
        inside = (
            (sc >= 0)
            & (sc <= small.shape[1] - 1)
            & (sr >= 0)
            & (sr <= small.shape[0] - 1)
        )
        canvas[rows[inside], cols[inside]] = ndi.map_coordinates(
            small, [sr[inside], sc[inside]], order=1
        )
    return canvas, (float(x_min), float(y_max), um_per_px)


@app.function
def to_png_data_url(a, lo=None, hi=None):
    v = a[np.isfinite(a)]
    lo = np.percentile(v, 0.5) if lo is None else lo
    hi = np.percentile(v, 99.5) if hi is None else hi
    u8 = (np.clip((np.nan_to_num(a, nan=lo) - lo) / (hi - lo), 0, 1) * 255).astype(
        np.uint8
    )
    buf = io.BytesIO()
    Image.fromarray(u8).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


@app.cell
def _(well):
    with mo.status.spinner(title=f"10x mosaic of {well}"):
        mosaic, mosaic_frame = build_mosaic(well, 6.0)
    return mosaic, mosaic_frame


@app.class_definition
class ClickImage(anywidget.AnyWidget):
    """An image you click on; draws the 40x FOV at the click and, optionally, the 40x lattice."""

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

      function poly(pts, stroke, width, fill) {
        const p = document.createElementNS(NS, "polygon");
        p.setAttribute("points", pts.map(q => q.join(",")).join(" "));
        p.setAttribute("fill", fill || "none");
        p.setAttribute("stroke", stroke);
        p.setAttribute("stroke-width", width);
        p.setAttribute("vector-effect", "non-scaling-stroke");
        return p;
      }
      function draw() {
        svg.innerHTML = "";
        if (!img.naturalWidth) return;
        svg.setAttribute("viewBox", `0 0 ${img.naturalWidth} ${img.naturalHeight}`);
        if (model.get("show_lattice")) {
          for (const pts of model.get("lattice")) svg.append(poly(pts, "rgba(80,160,255,0.45)", 0.7));
        }
        const c = model.get("click");
        if (c && c.length === 2) {
          const off = model.get("fov_offsets");
          svg.append(poly(off.map(([dx, dy]) => [c[0] + dx, c[1] + dy]), "#ff3b30", 2, "rgba(255,59,48,0.15)"));
        }
      }
      function setSrc() { img.src = model.get("src"); img.style.width = model.get("width") + "px"; }
      img.onload = draw;
      img.addEventListener("click", (e) => {
        const r = img.getBoundingClientRect();
        const x = (e.clientX - r.left) * img.naturalWidth / r.width;
        const y = (e.clientY - r.top) * img.naturalHeight / r.height;
        model.set("click", [x, y]);
        model.save_changes();
        draw();
      });
      model.on("change:src", setSrc);
      model.on("change:width", setSrc);
      model.on("change:click", draw);
      model.on("change:show_lattice", draw);
      model.on("change:lattice", draw);
      setSrc();
    }
    export default { render };
    """
    src = traitlets.Unicode("").tag(sync=True)
    width = traitlets.Int(900).tag(sync=True)
    click = traitlets.List([]).tag(sync=True)
    fov_offsets = traitlets.List([]).tag(sync=True)
    lattice = traitlets.List([]).tag(sync=True)
    show_lattice = traitlets.Bool(False).tag(sync=True)


@app.cell
def _(est):
    off_x = mo.ui.number(
        value=round(est["offset"][0], 1), step=0.5, label="offset dx (µm)"
    )
    off_y = mo.ui.number(
        value=round(est["offset"][1], 1), step=0.5, label="offset dy (µm)"
    )
    decimate = mo.ui.dropdown(
        options={
            "every field (as scanned)": 1,
            "every 2nd": 2,
            "every 3rd": 3,
            "every 4th": 4,
        },
        value="every field (as scanned)",
        label="40x fields used",
    )
    holdout = mo.ui.checkbox(
        value=False,
        label="hold-out check: snap to the nearest 40x field and leave it out",
    )
    feather = mo.ui.slider(0, 150, value=40, step=5, label="feather (µm)")
    add_noise = mo.ui.checkbox(value=True, label="40x-like noise in the 10x fill")
    show_lattice = mo.ui.checkbox(
        value=False, label="show the 40x fields used on the mosaic"
    )
    width_slider = mo.ui.slider(
        500, 2600, value=1000, step=100, label="mosaic width (px)"
    )
    refine = mo.ui.checkbox(
        value=False, label="refine each tile on the 10x (where it has texture)"
    )
    refine_z = mo.ui.slider(0.1, 0.9, value=0.4, step=0.05, label="min. peak NCC")
    self_cal = mo.ui.checkbox(
        value=True, label="40x matrix fitted to the overlaps (else as recorded)"
    )
    local = mo.ui.checkbox(
        value=True, label="local flat + 10x→40x mapping from the neighbouring 40x"
    )
    mo.vstack(
        [
            mo.hstack([off_x, off_y, decimate, feather], justify="start"),
            mo.hstack([self_cal, local, holdout, add_noise], justify="start"),
            mo.hstack([refine, refine_z, show_lattice, width_slider], justify="start"),
        ]
    )
    return (
        add_noise,
        decimate,
        feather,
        holdout,
        local,
        off_x,
        off_y,
        refine,
        refine_z,
        self_cal,
        show_lattice,
        width_slider,
    )


@app.cell
def _(decimate, s40):
    _k = decimate.value
    keep40 = (s40["lattice_x"] % _k == 0) & (s40["lattice_y"] % _k == 0)
    return (keep40,)


@app.cell
def _(mosaic, mosaic_frame, s40):
    _x_min, _y_max, _s = mosaic_frame
    _m, _sh = s40["matrix"], s40["shape"]
    _fov = []
    for _c, _r in [
        (-0.5, -0.5),
        (_sh[1] - 0.5, -0.5),
        (_sh[1] - 0.5, _sh[0] - 0.5),
        (-0.5, _sh[0] - 0.5),
    ]:
        _x, _y = px_to_stage(_c, _r, 0.0, 0.0, _m, _sh)
        _fov.append([_x / _s, -_y / _s])
    click_widget = mo.ui.anywidget(
        ClickImage(src=to_png_data_url(mosaic), fov_offsets=_fov)
    )
    return (click_widget,)


@app.cell
def _(
    click_widget,
    keep40,
    mosaic_frame,
    off_x,
    off_y,
    s40,
    show_lattice,
    width_slider,
):
    # side-effects on the widget only (no new value -> no recompute downstream)
    _x_min, _y_max, _s = mosaic_frame
    _m, _sh = s40["matrix"], s40["shape"]
    _corners = [
        (-0.5, -0.5),
        (_sh[1] - 0.5, -0.5),
        (_sh[1] - 0.5, _sh[0] - 0.5),
        (-0.5, _sh[0] - 0.5),
    ]
    _lattice = []
    if show_lattice.value:
        for _f, _k in zip(s40["frames"], keep40, strict=True):
            if not _k:
                continue
            _pts = []
            for _c, _r in _corners:
                _x, _y = px_to_stage(
                    _c, _r, _f["x_um"] + off_x.value, _f["y_um"] + off_y.value, _m, _sh
                )
                _pts.append(
                    [round((_x - _x_min) / _s, 1), round((_y_max - _y) / _s, 1)]
                )
            _lattice.append(_pts)
    click_widget.widget.lattice = _lattice
    click_widget.widget.show_lattice = show_lattice.value
    click_widget.widget.width = width_slider.value


@app.cell
def _(click_widget):
    mo.vstack(
        [mo.md("**Click on the 10x mosaic** (stage axes: x right, y up)"), click_widget]
    )


@app.cell
def _(click_widget, mosaic_frame):
    _click = click_widget.value.get("click") or []
    mo.stop(len(_click) != 2, mo.md("_Click on the mosaic to place a 40x field._"))
    _x_min, _y_max, _s = mosaic_frame
    click_xy = (
        round(_x_min + _click[0] * _s, 1),
        round(_y_max - _click[1] * _s, 1),
    )
    return (click_xy,)


@app.function
def calibrate_40x(well, n_seeds=120, min_d_px=20):
    """The 40x camera matrix fitted to the scan's own overlaps.

    For textured frames (those whose 10x match was sharp) and each lattice neighbour,
    the neighbour is resampled into the frame's pixel grid with the recorded matrix
    and the overlap strip registered (phase correlation, band-pass). The true pixel
    displacement between the two centres is the predicted one plus that shift; the
    matrix that maps those to the recorded stage displacements (least squares, with
    outliers dropped) replaces the recorded one.
    """
    from skimage.registration import phase_cross_correlation

    s40 = scan40(well)
    m, sh = s40["matrix"], s40["shape"]
    est = cached(f"offset_{well}", lambda: estimate_offset(well)).item()
    v = est["votes"]
    seeds = [int(i) for i in v[np.argsort(-v[:, 3])][:n_seeds, 0]]
    where = {
        (lx, ly): k
        for k, (lx, ly) in enumerate(
            zip(s40["lattice_x"], s40["lattice_y"], strict=True)
        )
    }
    cols, rows = np.meshgrid(
        np.arange(sh[1], dtype=float), np.arange(sh[0], dtype=float)
    )
    minv = np.linalg.inv(m)
    pairs = []

    def bp(z):
        return ndi.gaussian_filter(z, 1.5) - ndi.gaussian_filter(z, 15)

    for i in seeds:
        f = s40["frames"][i]
        X, Y = px_to_stage(cols, rows, f["x_um"], f["y_um"], m, sh)
        real = read_corrected(f["file"], f"flat40_{well}", *sh)
        li = (s40["lattice_x"][i], s40["lattice_y"][i])
        for dl in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            j = where.get((li[0] + dl[0], li[1] + dl[1]))
            if j is None:
                continue
            g = s40["frames"][j]
            col, row = stage_to_px(X, Y, g["x_um"], g["y_um"], m, sh)
            d = np.minimum.reduce(
                [col + 0.5, sh[1] - 0.5 - col, row + 0.5, sh[0] - 0.5 - row]
            )
            ov = d > min_d_px
            if ov.sum() < 30000:
                continue
            rr, cc = np.where(ov)
            r0, r1, c0, c1 = rr.min(), rr.max() + 1, cc.min(), cc.max() + 1
            img = read_corrected(g["file"], f"flat40_{well}", *sh)
            b = ndi.map_coordinates(
                img, [row[r0:r1, c0:c1], col[r0:r1, c0:c1]], order=1
            )
            a = real[r0:r1, c0:c1]
            if min(a.shape) < 48:
                continue
            shift, _, _ = phase_cross_correlation(
                bp(a), bp(b), upsample_factor=10, normalization=None
            )
            dstage = np.array([g["x_um"] - f["x_um"], g["y_um"] - f["y_um"]])
            c_pred = minv @ dstage
            c_true = c_pred + np.array([shift[1], shift[0]])
            pairs.append((i, j, *dstage, *c_pred, *c_true, *shift))
    P = np.array(pairs)
    D, C = P[:, 2:4].T, P[:, 6:8].T
    ok = np.hypot(P[:, 8], P[:, 9]) < 30
    for _ in range(4):
        M = D[:, ok] @ C[:, ok].T @ np.linalg.inv(C[:, ok] @ C[:, ok].T)
        res = np.linalg.norm(np.linalg.inv(M) @ D - C, axis=0)
        ok = res < max(1.0, 3 * 1.4826 * np.median(res[ok]))
    return {"matrix": M, "pairs": P, "ok": ok, "residual_px": res}


@app.function
@functools.lru_cache(maxsize=4)
def scan40_for(well, self_calibrated):
    """scan40(well), with the matrix fitted to its overlaps when asked."""
    s = dict(scan40(well))
    if self_calibrated:
        s["matrix"] = cached(f"cal40_{well}", lambda: calibrate_40x(well)).item()[
            "matrix"
        ]
    return s


@app.function
@functools.lru_cache(maxsize=512)
def tile_offset(well, i, offset):
    """Tile i registered on the 10x on its own: (dx, dy, peak NCC) within +-8 um of `offset`.

    The peak NCC value, not a z-score, says how good the match is: on a window this
    small the whole map is the peak's skirt.
    """
    r = ncc_map(well, i, offset, 8.0, 1.0)
    if r is None:
        return (offset[0], offset[1], 0.0)
    dx, dy, _ = map_peak(*r)
    return (dx, dy, float(r[0].max()))


@app.function
@functools.lru_cache(maxsize=4096)
def raw_small(file):
    """A frame block-meaned by 8 (raw counts): cheap enough to keep many."""
    return block_mean(tifffile.imread(DATA / file).astype(np.float32), 8)


@app.function
@functools.lru_cache(maxsize=32)
def local_flat_ratio(well, idx):
    """Global flat / local flat, for the 40x frames `idx` around a place.

    The illumination tilts by +-3-5 % across a 40x frame and the tilt turns with the
    position in the well (the meniscus), so one flat for the whole well leaves a
    darker cross where tiles overlap. The median of the neighbours is the flat here.
    """
    s40 = scan40(well)
    small = np.stack([raw_small(s40["frames"][k]["file"]) for k in idx])
    small /= np.median(small, axis=(1, 2), keepdims=True)
    loc = np.median(small, axis=0)
    loc /= loc.mean()
    glob = np.load(CACHE / f"flat40_{well}.npy")
    h, w = s40["shape"]
    r = glob / loc
    return ndi.zoom(r, (h / r.shape[0], w / r.shape[1]), order=1, mode="nearest")[
        :h, :w
    ].astype(np.float32)


@app.function
def local_quantile_map(well, s40, idx, offset, ratio, keep10, grid_um=3.0):
    """10x -> 40x intensities by quantile mapping over the neighbouring 40x tiles.

    Both images of the same area (the tiles' central 340 um): the 40x blurred to
    about the 10x's resolution, the 10x bilinear. A global linear fit loses the
    contrast (noise in the 10x dilutes the slope) and the illumination differs
    across the well; quantiles of the same local area keep both.
    """
    s10 = scan10()
    m, sh = s40["matrix"], s40["shape"]
    u = (np.arange(int(340 / grid_um)) - (int(340 / grid_um) - 1) / 2) * grid_um
    v10, v40 = [], []
    for k in idx:
        f = s40["frames"][k]
        cx, cy = f["x_um"] + offset[0], f["y_um"] + offset[1]
        X, Y = np.meshgrid(cx + u, cy - u)
        col, row = stage_to_px(X, Y, cx, cy, m, sh)
        img = read_corrected(f["file"], f"flat40_{well}", *sh) * ratio
        v40.append(
            ndi.map_coordinates(ndi.gaussian_filter(img, 4), [row, col], order=1)
        )
        v10.append(
            most_interior(contributions(s10, "flat10", X, Y, keep=keep10), X.shape)
        )
    a10, a40 = (
        np.concatenate([x.ravel() for x in v10]),
        np.concatenate([x.ravel() for x in v40]),
    )
    ok = np.isfinite(a10)
    q = np.linspace(0.5, 99.5, 100)
    return np.percentile(a10[ok], q), np.percentile(a40[ok], q)


@app.function
def harmonise_gains(tiles, min_px=4000):
    """Per-tile gains making the tiles agree in their overlaps (least squares on logs).

    In an overlap both tiles see the same thing, so the ratio of their medians there
    is the ratio of their gains (lamp, exposure, what the local flat missed). The mean
    log gain is held at 0 so the field keeps its overall level.
    """
    n = len(tiles)
    if n < 2:
        return np.ones(n)
    rows, rhs = [], []
    for a in range(n):
        for b in range(a + 1, n):
            m = (tiles[a][2] > 0) & (tiles[b][2] > 0)
            if m.sum() < min_px:
                continue
            r = np.log(np.median(tiles[a][1][m]) / np.median(tiles[b][1][m]))
            row = np.zeros(n)
            row[a], row[b] = 1.0, -1.0
            rows.append(row)
            rhs.append(-r)
    if not rows:
        return np.ones(n)
    rows.append(np.ones(n))
    rhs.append(0.0)
    sol, *_ = np.linalg.lstsq(np.array(rows), np.array(rhs), rcond=None)
    return np.exp(sol)


@app.function
@functools.lru_cache(maxsize=16)
def synthesize(
    well,
    target_xy,
    offset,
    keep_key,
    exclude,
    feather_um,
    add_noise,
    refine_z=0.0,
    self_cal=True,
    local=True,
):
    """The 40x field centred at `target_xy` (10x stage frame).

    `keep_key` is the decimation k, `exclude` a frame index left out (or -1).
    `refine_z` > 0: each tile is registered on the 10x itself (+-8 um around the
    global offset) and its own offset is used where the match's peak NCC exceeds it.
    `self_cal`: the 40x matrix fitted to the scan's overlaps instead of the recorded.
    `local`: flat field and 10x->40x mapping from the neighbouring 40x frames (those
    kept), instead of the well's global ones.
    Returns the field, the 10x fill alone, a source map, the alpha of the 40x, the
    frames used and the per-tile offsets.
    """
    s10, s40 = scan10(), scan40_for(well, self_cal)
    est = cached(f"offset_{well}", lambda: estimate_offset(well)).item()
    m, sh = s40["matrix"], s40["shape"]
    cols, rows = np.meshgrid(
        np.arange(sh[1], dtype=float), np.arange(sh[0], dtype=float)
    )
    X, Y = px_to_stage(cols, rows, target_xy[0], target_xy[1], m, sh)
    keep10 = [f["well"] == well for f in s10["frames"]]

    keep = (s40["lattice_x"] % keep_key == 0) & (s40["lattice_y"] % keep_key == 0)
    if exclude >= 0:
        keep = keep.copy()
        keep[exclude] = False

    ratio, qmap, near = None, None, ()
    if local:
        step = 0.5 * (s40["step_x"] + s40["step_y"])
        dist = np.hypot(*(s40["xy"] + np.array(offset) - np.array(target_xy)).T)
        order = np.argsort(dist)
        near = tuple(
            int(k) for k in order if keep[k] and dist[k] < 2.6 * keep_key * step
        )
        if len(near) >= 5:
            ratio = local_flat_ratio(well, near)
            closest = tuple(near[:9])
            qmap = local_quantile_map(well, s40, closest, offset, ratio, keep10)

    tiles = contributions(
        s40, f"flat40_{well}", X, Y, offset=offset, keep=keep, ratio=ratio
    )
    tile_offsets = {}
    if refine_z > 0:
        per = {}
        for i, _, _ in tiles:
            dx, dy, z = tile_offset(well, i, offset)
            ok = z > refine_z and np.hypot(dx - offset[0], dy - offset[1]) < 7.0
            tile_offsets[i] = (dx, dy, z, ok)
            if ok:
                per[i] = (dx, dy)
        if per:
            tiles = contributions(
                s40,
                f"flat40_{well}",
                X,
                Y,
                offset=offset,
                keep=keep,
                per_frame=per,
                ratio=ratio,
            )

    gains = harmonise_gains(tiles) if local else np.ones(len(tiles))
    tiles = [
        (i, v * np.float32(g), d) for (i, v, d), g in zip(tiles, gains, strict=True)
    ]

    feather_px = max(feather_um / abs(s40["matrix"][1, 1]), 1e-6)
    num = np.zeros(sh, np.float32)
    den = np.zeros(sh, np.float32)
    alpha = np.zeros(sh, np.float32)
    best = np.zeros(sh, np.float32)
    source = np.full(sh, -1, np.int32)
    used = []
    for i, v, d in tiles:
        w = (
            np.clip(d / feather_px, 0, 1)
            if feather_um > 0
            else (d > 0).astype(np.float32)
        )
        w = w * w * (3 - 2 * w)  # smoothstep
        if not (w > 0).any():
            continue
        num += w * v
        den += w
        alpha = np.maximum(alpha, w)
        take = d > best
        source[take] = i
        best[take] = d[take]
        used.append(i)
    t40 = np.where(den > 0, num / np.maximum(den, 1e-12), 0)

    fill = most_interior(contributions(s10, "flat10", X, Y, order=3, keep=keep10), sh)
    if qmap is not None:
        fill = np.interp(fill, qmap[0], qmap[1]).astype(np.float32)
    else:
        a, b = est["map"]
        fill = a * fill + b
    if add_noise:
        rng = np.random.default_rng(abs(hash(target_xy)) % 2**32)
        fill = fill + rng.normal(0, est["noise40"], sh).astype(np.float32)
    fill = np.nan_to_num(
        fill, nan=float(np.nanmedian(fill)) if np.isfinite(fill).any() else 0
    )
    field = alpha * t40 + (1 - alpha) * fill
    return {
        "field": field.astype(np.float32),
        "fill": fill.astype(np.float32),
        "alpha": alpha,
        "source": source,
        "used": used,
        "tile_offsets": tile_offsets,
        "ratio": ratio,
        "near": near,
        "qmap": qmap,
        "gains": dict(zip([t[0] for t in tiles], gains.tolist(), strict=True)),
    }


@app.cell
def _(
    add_noise,
    click_xy,
    decimate,
    feather,
    holdout,
    local,
    off_x,
    off_y,
    refine,
    refine_z,
    s40,
    self_cal,
    well,
):
    _offset = (float(off_x.value), float(off_y.value))
    exclude = -1
    target_xy = click_xy
    if holdout.value:
        _cx = s40["xy"] + np.array(_offset)
        _d = np.hypot(*(_cx - np.array(click_xy)).T)
        exclude = int(np.argmin(_d))
        target_xy = (
            round(float(_cx[exclude, 0]), 3),
            round(float(_cx[exclude, 1]), 3),
        )
    with mo.status.spinner(title="synthesising the 40x field"):
        syn = synthesize(
            well,
            target_xy,
            _offset,
            decimate.value,
            exclude,
            float(feather.value),
            bool(add_noise.value),
            float(refine_z.value) if refine.value else 0.0,
            bool(self_cal.value),
            bool(local.value),
        )
    return exclude, syn, target_xy


@app.function
def stretch(a, ref=None):
    ref = a if ref is None else ref
    lo, hi = np.percentile(ref, [0.5, 99.5])
    return np.clip((a - lo) / max(hi - lo, 1e-9), 0, 1)


@app.cell
def _(exclude, s40, syn, target_xy, well):
    _n = 4 if exclude >= 0 else 3
    _fig, _ax = plt.subplots(1, _n, figsize=(5.2 * _n, 5.4))
    _ax[0].imshow(stretch(syn["fill"], syn["field"]), cmap="gray")
    _ax[0].set_title("10x only (bicubic, mapped, + noise if on)")
    _ax[1].imshow(stretch(syn["field"]), cmap="gray")
    _ax[1].set_title(f"synthesised 40x  ({len(syn['used'])} tiles)")
    _src = syn["source"].astype(float)
    _src[syn["alpha"] <= 0] = np.nan
    _uniq = {v: k for k, v in enumerate(sorted(set(syn["used"])))}
    _lab = np.vectorize(
        lambda v: _uniq.get(int(v), np.nan) if np.isfinite(v) else np.nan
    )(_src[::8, ::8])
    _ax[2].imshow(stretch(syn["field"])[::8, ::8], cmap="gray")
    _ax[2].imshow(_lab, cmap="tab10", alpha=0.45, vmin=0, vmax=9)
    _ax[2].contour(
        syn["alpha"][::8, ::8], levels=[0.01, 0.99], colors=["r", "y"], linewidths=1
    )
    _ax[2].set_title(
        "source: tile (colour) / 10x fill (grey)\nred: 40x edge · yellow: full 40x"
    )
    if exclude >= 0:
        _real = read_corrected(
            s40["frames"][exclude]["file"], f"flat40_{well}", *s40["shape"]
        )
        if syn["ratio"] is not None:
            _real = _real * syn["ratio"]
        _ax[3].imshow(stretch(_real, syn["field"]), cmap="gray")
        _ax[3].set_title(f"real, held out: {s40['frames'][exclude]['name']}")
    for _a in _ax:
        _a.axis("off")
    _fig.suptitle(
        f"{well}: field at x = {target_xy[0]:.1f}, y = {target_xy[1]:.1f} µm (10x frame); "
        "camera orientation as a real 40x frame",
        fontsize=11,
    )
    _fig.tight_layout()
    _fig


@app.cell
def _(exclude, s40, syn, well):
    mo.stop(exclude < 0)
    _real = read_corrected(
        s40["frames"][exclude]["file"], f"flat40_{well}", *s40["shape"]
    )
    if syn["ratio"] is not None:
        _real = _real * syn["ratio"]
    _f = syn["field"]
    _a = syn["alpha"]

    def _ncc(p, q, mask):
        p, q = p[mask], q[mask]
        p, q = p - p.mean(), q - q.mean()
        return float((p * q).sum() / np.sqrt((p * p).sum() * (q * q).sum()))

    # band-pass ~1-6 um: the structure the 10x can see, not the 40x pixel noise
    def _bp(z):
        return ndi.gaussian_filter(z, 4) - ndi.gaussian_filter(z, 22)

    _hp_r, _hp_f, _hp_10 = _bp(_real), _bp(_f), _bp(syn["fill"])
    _rows = []
    for _name, _mask in [
        ("whole field", np.ones_like(_a, bool)),
        ("covered by 40x", _a >= 0.99),
        ("10x fill only", _a <= 0.01),
    ]:
        if _mask.sum() < 1000:
            continue
        _rows.append(
            {
                "region": _name,
                "% of field": round(100 * _mask.mean(), 1),
                "NCC structure, synthesised vs real": round(
                    _ncc(_hp_f, _hp_r, _mask), 3
                ),
                "NCC structure, 10x only vs real": round(_ncc(_hp_10, _hp_r, _mask), 3),
                "rel. RMS error": round(
                    float(
                        np.sqrt(np.mean((_f[_mask] - _real[_mask]) ** 2))
                        / np.mean(_real[_mask])
                    ),
                    4,
                ),
            }
        )
    _diff = ndi.gaussian_filter(_f - _real, 2)
    _fig, _ax = plt.subplots(1, 1, figsize=(5, 5))
    _lim = np.percentile(np.abs(_diff), 99.5)
    _ax.imshow(_diff, cmap="RdBu_r", vmin=-_lim, vmax=_lim)
    _ax.set_title("synthesised − real (σ = 2 px)")
    _ax.axis("off")
    mo.hstack(
        [
            mo.vstack(
                [
                    mo.md(
                        "**Hold-out check** (NCC of the 1–6 µm band-pass; "
                        "'covered by 40x' is where the neighbours fully cover)"
                    ),
                    mo.ui.table(_rows, selection=None),
                ]
            ),
            _fig,
        ],
        justify="start",
    )


@app.cell
def _(syn):
    mo.stop(not syn["tile_offsets"])
    mo.ui.table(
        [
            {
                "tile": _i,
                "dx (µm)": round(_v[0], 2),
                "dy (µm)": round(_v[1], 2),
                "peak NCC": round(_v[2], 3),
                "used its own": _v[3],
            }
            for _i, _v in syn["tile_offsets"].items()
        ],
        selection=None,
        label="per-tile registration on the 10x",
    )


if __name__ == "__main__":
    app.run()
