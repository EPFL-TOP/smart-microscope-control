"""One anywidget for the notebook: an image with SVG shapes over it, clickable.

Shapes are in the image's own pixels (``vw`` x ``vh``), whatever size the PNG is shown
at. A click on a pickable shape sets ``picked`` to its id (highlighted in the browser,
so Python need not redraw); a click elsewhere sets ``click`` and bumps ``click_seq``.
"""

from __future__ import annotations

import base64
import io
from typing import Any

import anywidget
import numpy as np
import traitlets
from PIL import Image


class Overlay(anywidget.AnyWidget):
    """An image with SVG shapes in its own pixels: zoom, pan, pick a shape, keys for its group."""

    _esm = r"""
    function render({ model, el }) {
      const NS = "http://www.w3.org/2000/svg";
      const svg = document.createElementNS(NS, "svg");
      svg.style.cssText = "display:block;max-width:100%;background:#111;cursor:crosshair;user-select:none;touch-action:none;";
      el.append(svg);
      const hint = document.createElement("div");
      hint.style.cssText = "font:11px sans-serif;color:#888;margin-top:2px;";
      hint.textContent = "wheel: zoom · drag: pan · double-click: whole view";
      el.append(hint);
      let vb = null;
      function full() { vb = [0, 0, model.get("vw"), model.get("vh")]; }
      function mk(tag, a) { const e = document.createElementNS(NS, tag);
        for (const [k, v] of Object.entries(a)) if (v !== undefined && v !== null) e.setAttribute(k, v); return e; }
      function niceLen(um) { const p = Math.pow(10, Math.floor(Math.log10(um))); for (const m of [5, 2, 1]) if (m * p <= um) return m * p; return p; }
      function draw() {
        const vw = model.get("vw"), vh = model.get("vh");
        if (!vb) full();
        const w = model.get("width");
        svg.setAttribute("width", w); svg.setAttribute("height", Math.round(w * vh / vw));
        svg.setAttribute("viewBox", vb.join(" "));
        svg.innerHTML = "";
        svg.append(mk("image", {href: model.get("src"), x: 0, y: 0, width: vw, height: vh, preserveAspectRatio: "none", style: "image-rendering:pixelated"}));
        const picked = model.get("picked");
        for (const s of model.get("shapes")) {
          const on = s.id && s.id === picked;
          const common = {fill: s.fill || "none", stroke: on ? "#ffffff" : (s.stroke || "#ffd60a"),
            "stroke-width": on ? (s.sw || 1.5) * 2.2 : (s.sw || 1.5), "stroke-dasharray": s.dash,
            "vector-effect": "non-scaling-stroke", "fill-rule": "evenodd", opacity: s.opacity};
          let e;
          if (s.kind === "poly") e = mk(s.closed === false ? "polyline" : "polygon", {...common, points: s.pts.map(p => p.join(",")).join(" ")});
          else if (s.kind === "rect") e = mk("rect", {...common, x: s.x, y: s.y, width: s.w, height: s.h});
          else if (s.kind === "circle") e = mk("circle", {...common, cx: s.cx, cy: s.cy, r: s.r});
          else if (s.kind === "path") e = mk("path", {...common, d: s.d});
          else if (s.kind === "text") { const k = vb[2] / w; e = mk("text", {x: s.x, y: s.y, fill: s.stroke || "#fff", "font-size": (s.size || 14) * k, "font-family": "sans-serif", "paint-order": "stroke", stroke: "#000", "stroke-width": 3 * k}); e.textContent = s.text; }
          if (!e) continue;
          if (s.title) { const t = mk("title", {}); t.textContent = s.title; e.append(t); }
          if (s.pick) { e.style.pointerEvents = "all"; e.style.cursor = "pointer"; e.dataset.pick = s.id; }
          else e.style.pointerEvents = "none";
          svg.append(e);
        }
        const upp = model.get("um_per_px");
        if (upp > 0) {
          const k = vb[2] / w;                       // view units per screen px
          const len_um = niceLen(140 * k * upp);     // about 140 screen px long
          const len = len_um / upp, x0 = vb[0] + 14 * k, y0 = vb[1] + vb[3] - 16 * k;
          svg.append(mk("rect", {x: x0 - 6 * k, y: y0 - 18 * k, width: len + 12 * k, height: 26 * k, fill: "rgba(0,0,0,0.55)"}));
          svg.append(mk("line", {x1: x0, y1: y0, x2: x0 + len, y2: y0, stroke: "#fff", "stroke-width": 3, "vector-effect": "non-scaling-stroke"}));
          const t = mk("text", {x: x0, y: y0 - 6 * k, fill: "#fff", "font-size": 12 * k, "font-family": "sans-serif"});
          t.textContent = len_um >= 1000 ? (len_um / 1000) + " mm" : len_um + " µm"; svg.append(t);
        }
      }
      function toView(ev) { const r = svg.getBoundingClientRect();
        return [vb[0] + (ev.clientX - r.left) * vb[2] / r.width, vb[1] + (ev.clientY - r.top) * vb[3] / r.height]; }
      svg.addEventListener("wheel", (ev) => { ev.preventDefault();
        const [x, y] = toView(ev); const f = ev.deltaY > 0 ? 1.25 : 0.8;
        const vw = model.get("vw"); const nw = Math.min(vw, Math.max(vw / 200, vb[2] * f)); const g = nw / vb[2];
        vb = [x - (x - vb[0]) * g, y - (y - vb[1]) * g, vb[2] * g, vb[3] * g]; draw(); }, {passive: false});
      let drag = null;
      svg.addEventListener("pointerdown", (ev) => { drag = {x: ev.clientX, y: ev.clientY, vb: [...vb], moved: false, target: ev.target}; svg.setPointerCapture(ev.pointerId); });
      svg.addEventListener("pointermove", (ev) => { if (!drag) return;
        const dx = ev.clientX - drag.x, dy = ev.clientY - drag.y;
        if (Math.abs(dx) + Math.abs(dy) > 4) drag.moved = true;
        if (!drag.moved) return;
        const r = svg.getBoundingClientRect();
        vb = [drag.vb[0] - dx * vb[2] / r.width, drag.vb[1] - dy * vb[3] / r.height, vb[2], vb[3]]; draw(); });
      svg.addEventListener("pointerup", (ev) => { const d = drag; drag = null; if (!d || d.moved) return;
        const hit = document.elementFromPoint(ev.clientX, ev.clientY);
        if (hit && hit.dataset && hit.dataset.pick) { model.set("picked", hit.dataset.pick); model.save_changes(); draw(); return; }
        model.set("click", toView(ev)); model.set("click_seq", model.get("click_seq") + 1); model.save_changes(); });
      svg.addEventListener("dblclick", () => { full(); draw(); });
      model.on("change:src", () => { full(); draw(); });
      for (const k of ["shapes", "picked", "width", "um_per_px"]) model.on("change:" + k, draw);
      model.on("change:vw", () => { full(); draw(); }); model.on("change:vh", () => { full(); draw(); });
      draw();
      // Keys go to the last view of its group the pointer entered (``key_group``), never while typing.
      const group = model.get("key_group");
      if (!group) return;
      svg.addEventListener("pointerenter", () => { window.__fovActive = group; });
      const KEYS = ["ArrowLeft", "ArrowRight", "x", "Delete", "g", "b", "u"];
      const onKey = (e) => {
        if (window.__fovActive !== group || !KEYS.includes(e.key)) return;
        const t = e.target;
        if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
        e.preventDefault(); e.stopPropagation();
        model.set("key", e.key); model.set("key_seq", model.get("key_seq") + 1); model.save_changes();
      };
      document.addEventListener("keydown", onKey, true);
      return () => document.removeEventListener("keydown", onKey, true);
    }
    export default { render };
    """
    src = traitlets.Unicode("").tag(sync=True)
    width = traitlets.Int(800).tag(sync=True)
    vw = traitlets.Float(1.0).tag(sync=True)
    vh = traitlets.Float(1.0).tag(sync=True)
    shapes = traitlets.List([]).tag(sync=True)
    picked = traitlets.Unicode("").tag(sync=True)
    click = traitlets.List([]).tag(sync=True)
    click_seq = traitlets.Int(0).tag(sync=True)
    um_per_px = traitlets.Float(0.0).tag(sync=True)
    key_group = traitlets.Unicode("").tag(sync=True)
    key = traitlets.Unicode("").tag(sync=True)
    key_seq = traitlets.Int(0).tag(sync=True)


def png_url(grey: np.ndarray[Any, Any], max_side: int = 1100) -> str:
    """An 8-bit (or any) 2-D array as a PNG data URL, shrunk so its longer side is at most ``max_side``."""
    a = np.asarray(grey)
    if a.dtype != np.uint8:
        f = a.astype(np.float32)
        lo, hi = np.nanpercentile(f, 0.5), np.nanpercentile(f, 99.5)
        a = np.clip((f - lo) / max(hi - lo, 1e-6) * 255.0, 0, 255).astype(np.uint8)
    im = Image.fromarray(a)
    scale = max_side / max(im.size)
    if scale < 1:
        im = im.resize(
            (round(im.size[0] * scale), round(im.size[1] * scale)), Image.BILINEAR
        )
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
