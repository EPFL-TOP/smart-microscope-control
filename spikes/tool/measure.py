"""Measure the two prototypes in headless Chromium and write the PNGs and ``summary.txt`` (#781, ADR-0012).

    python spikes/tool/measure.py [--out spikes/tool/shots] [--only panel|nicegui]

For each prototype: start the server as a child, open the page at 1280 x 800, connect the stand,
click B5 and C5 on the map, press next up to the focus ask, run Live for 10 s counting the distinct
``frame <n>`` texts the browser shows, register the plate, and stop the server with Ctrl-C.
Imports are the standard library and ``playwright``; ``free_port``, ``wait_for_serving`` and
``stop_server`` come from ``scripts/dev/ui_snap.py``. ASCII output, UTF-8 files.

Throwaway: deleted by #782's work once the owner has chosen.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SPIKE = Path(__file__).resolve().parent
ROOT = SPIKE.parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "dev"))
import ui_snap  # noqa: E402  (the path is put on sys.path just above)

PROTOTYPES = {"panel": SPIKE / "panel_app.py", "nicegui": SPIKE / "nicegui_app.py"}
VIEWPORT = {"width": 1280, "height": 800}
ACTION_TIMEOUT_MS = 60_000
LIVE_SECONDS = 10.0
#: The server's frame meter closes a window every 2 s here, so that the 10 s of Live holds a few.
METER_WINDOW_S = 2.0
#: Bokeh drops an unused session after 15 s, but looks for them every 17 s: one is gone within
#: 32 s of its GET, and 36 s leaves a margin (a 20 s wait let it draw beside Live's window).
ORPHAN_WAIT_S = 36.0
NEXT_LABELS = (
    "Connect the stand",
    "The plate is on: next",
    "In focus: register the plate",
)

#: JS: the text the page shows, shadow roots included, which Bokeh and Panel put it in.
DEEP_TEXT = """
const deepText = (node) => {
  let text = '';
  if (node.shadowRoot) text += deepText(node.shadowRoot);
  for (const child of node.childNodes) {
    if (child.nodeType === 3) text += child.textContent;
    else if (child.nodeType === 1) text += deepText(child);
  }
  return text;
};
"""

#: JS: the time of each click event and of the first moment each needle is in the page's text.
INSTALL_PROBE = (
    "(needles) => {"
    + DEEP_TEXT
    + """
  window.__probe = {clicks: [], found: {}};
  window.addEventListener('click', () => window.__probe.clicks.push(performance.now()), true);
  const poll = () => {
    const text = deepText(document.body);
    for (const needle of needles) {
      if (!(needle in window.__probe.found) && text.includes(needle)) {
        window.__probe.found[needle] = performance.now();
      }
    }
    setTimeout(poll, 3);
  };
  poll();
}
"""
)

#: JS: how many distinct ``frame <n>`` texts the page shows in ``ms``, sampled every 20 ms.
COUNT_FRAMES = (
    "(ms) => new Promise((resolve) => {"
    + DEEP_TEXT
    + """
  const seen = new Set();
  let samples = 0;
  const start = performance.now();
  const timer = setInterval(() => {
    const found = /frame (\\d+)/.exec(deepText(document.body));
    samples += 1;
    if (found) seen.add(found[1]);
    const elapsed = performance.now() - start;
    if (elapsed >= ms) {
      clearInterval(timer);
      resolve({distinct: seen.size, samples: samples, elapsed_ms: elapsed});
    }
  }, 20);
})
"""
)

#: JS: the pixel (page coordinates) of a well's centre on the visible Bokeh plate map.
BOKEH_WELL_PIXEL = """
(well) => {
  const seen = new Set();
  let found = null;
  const walk = (view, depth) => {
    if (!view || seen.has(view) || depth > 40 || found) return;
    seen.add(view);
    const model = view.model;
    if (model && model.type === 'Figure' && model.name === 'smc-plate-map') {
      const rect = view.el.getBoundingClientRect();
      const source = model.renderers.map((r) => r.data_source)
        .find((s) => s && s.data && s.data.name && s.data.name.length > 0);
      if (rect.width > 0 && source) {
        const i = source.data.name.indexOf(well);
        if (i >= 0) {
          const canvas = view.canvas.el.getBoundingClientRect();
          found = {
            x: canvas.left + view.frame.x_scale.compute(source.data.x[i]),
            y: canvas.top + view.frame.y_scale.compute(source.data.y[i]),
          };
        }
      }
    }
    const kids = view.child_views || [];
    for (const kid of kids) walk(kid, depth + 1);
  };
  for (const root of Bokeh.index.roots) walk(root, 0);
  return found;
}
"""


@dataclass
class Result:
    """What one prototype's run measured; ``None`` and the notes say what was not."""

    name: str
    lines: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def say(self, line: str) -> None:
        # A line may quote the child's log: a redirected stdout on Windows is cp1252 and strict.
        shown = f"[{self.name}] {line}".encode("ascii", "replace").decode("ascii")
        print(shown, flush=True)
        self.lines.append(line)


def seed_stand_data(work: Path) -> Path:
    """One ``SMC_STAND_DATA`` holding the 10x's calibration, made by a child that imports ``common``."""
    store = work / "stand-data"
    store.mkdir()
    env = {**os.environ, "SMC_STAND_DATA": str(store), "PYTHONUTF8": "1"}
    done = subprocess.run(
        [
            sys.executable,
            "-c",
            "from common import keep_register_calibration; keep_register_calibration()",
        ],
        cwd=SPIKE,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if done.returncode != 0:
        raise SystemExit(f"could not seed the stand data:\n{done.stderr[-2000:]}")
    return store


def first_200(
    port: int, started: float, child: Any, timeout_s: float = 60.0
) -> float | str:
    """Seconds from ``started`` to the first ``200`` on ``/``, or why there was none."""
    url = f"http://localhost:{port}/"
    deadline = started + timeout_s
    while time.perf_counter() < deadline:
        if child.poll() is not None:
            return f"the server ended with exit {child.returncode}"
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return time.perf_counter() - started
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.05)
    return f"no 200 within {timeout_s:g} s"


def meter_windows(log: str) -> list[tuple[float, float, float, float, float, float]]:
    """``(t0, t1, drawn/s, distinct/s, cpu %)`` of each window the server's frame meter logged."""
    found = []
    pattern = re.compile(
        r"frames drawn per s=([\d.]+) distinct frame numbers per s=([\d.]+) "
        r"cpu %=([\d.]+) t0=([\d.]+) t1=([\d.]+)"
    )
    for match in pattern.finditer(log):
        drawn, distinct, cpu, t0, t1 = (float(g) for g in match.groups())
        found.append((t0, t1, drawn, distinct, cpu, t1 - t0))
    return found


def wait_text(page: Any, text: str, timeout_ms: int = ACTION_TIMEOUT_MS) -> bool:
    """Whether ``text`` shows on the page within ``timeout_ms``."""
    try:
        page.get_by_text(text).first.wait_for(timeout=timeout_ms)
    except Exception:
        return False
    return True


def press(page: Any, label: str) -> None:
    page.get_by_role("button", name=label, exact=True).click(timeout=ACTION_TIMEOUT_MS)


def shoot(page: Any, path: Path) -> None:
    """The viewport as a PNG, from the top of the page (a click may have scrolled it)."""
    page.evaluate("() => window.scrollTo(0, 0)")
    page.screenshot(path=str(path))


def click_well(page: Any, name: str, well: str) -> tuple[float, float] | None:
    """The page's pixel of ``well`` on the plate map, and the click on it; ``None`` when it could not be found."""
    if name == "panel":
        found = page.evaluate(BOKEH_WELL_PIXEL, well)
        if found is None:
            return None
        x, y = float(found["x"]), float(found["y"])
    else:
        box = page.locator(f'circle[data-well="{well}"]').first.bounding_box()
        if box is None:
            return None
        x, y = box["x"] + box["width"] / 2.0, box["y"] + box["height"] / 2.0
    page.mouse.click(x, y)
    return x, y


def measure(
    name: str, script: Path, store: Path, out: Path, work: Path, sync: Any
) -> Result:
    """One prototype, from its server's start to its Ctrl-C."""
    result = Result(name)
    log_path = work / f"{name}.log"
    port = ui_snap.free_port()
    env = {
        **os.environ,
        "SMC_STAND_DATA": str(store),
        "SMC_SPIKE_METER_S": str(METER_WINDOW_S),
        "PYTHONUTF8": "1",
        "PYTHONUNBUFFERED": "1",
    }
    env.pop("SMC_SPIKE_RUN_DOC", None)
    started = time.perf_counter()
    with log_path.open("w", encoding="utf-8") as log_file:
        child = subprocess.Popen(
            [sys.executable, str(script), "--port", str(port)],
            cwd=SPIKE,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
    browser_errors: list[str] = []
    browser_warnings: Counter[str] = Counter()
    try:
        problem = ui_snap.wait_for_serving(child, log_path)
        if problem is not None:
            result.say(f"the server did not serve: {problem}")
            return result
        first = first_200(port, started, child)
        if isinstance(first, str):
            result.say(f"start to the first 200: not measured, because {first}")
            return result
        result.say(f"server start to the first 200 on /: {first:.2f} s")
        # That GET made a session that no browser holds: Panel's callbacks run in it until the
        # server drops it as unused, and would draw frames beside the page's own.
        time.sleep(ORPHAN_WAIT_S)

        browser = sync.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport=VIEWPORT)
            page.set_default_timeout(ACTION_TIMEOUT_MS)

            def on_console(message: Any) -> None:
                if message.type == "error":
                    browser_errors.append(message.text[:200])
                elif message.type == "warning":
                    browser_warnings[message.text[:100]] += 1

            page.on("console", on_console)
            page.on("pageerror", lambda error: browser_errors.append(str(error)[:200]))
            opened = time.perf_counter()
            page.goto(f"http://localhost:{port}/")
            page.get_by_role("button", name=NEXT_LABELS[0], exact=True).wait_for()
            result.say(
                f"page open to the first button drawn: {time.perf_counter() - opened:.2f} s"
            )
            time.sleep(2.0)
            shoot(page, out / f"{name}-plate.png")

            press(page, NEXT_LABELS[0])
            page.get_by_role("button", name=NEXT_LABELS[1], exact=True).wait_for()
            result.say("connected: the plate's ask is on the button")
            time.sleep(1.5)

            # B5 and C5 on the map, in the browser.
            page.evaluate(INSTALL_PROBE, ["wells chosen: B5", "wells chosen: B5, C5"])
            clicked: dict[str, tuple[float, float] | None] = {}
            for well in ("B5", "C5"):
                clicked[well] = click_well(page, name, well)
                time.sleep(1.5)
            probe = page.evaluate("() => window.__probe")
            for index, (well, needle) in enumerate(
                (("B5", "wells chosen: B5"), ("C5", "wells chosen: B5, C5"))
            ):
                where = clicked[well]
                if where is None:
                    result.say(
                        f"click {well}: not done, because its pixel was not found"
                    )
                    continue
                shown = probe["found"].get(needle)
                if shown is None or index >= len(probe["clicks"]):
                    result.say(
                        f"click {well} at ({where[0]:.0f}, {where[1]:.0f}): the wells line "
                        "did not show it"
                    )
                else:
                    delay = shown - probe["clicks"][index]
                    result.say(
                        f"click {well} at ({where[0]:.0f}, {where[1]:.0f}): the wells line "
                        f"shows it, {delay:.0f} ms after the click event"
                    )
            shoot(page, out / f"{name}-wells.png")

            # Next to the focus ask, then Live.
            press(page, NEXT_LABELS[1])
            page.get_by_role("button", name=NEXT_LABELS[2], exact=True).wait_for()
            result.say(
                "the focus ask is on the button, the registration screen is shown"
            )
            time.sleep(1.5)
            press(page, "Live")
            time.sleep(1.0)
            live_t0 = time.time()
            counted = page.evaluate(COUNT_FRAMES, LIVE_SECONDS * 1000.0)
            live_t1 = time.time()
            seconds = counted["elapsed_ms"] / 1000.0
            result.say(
                f"Live: the browser showed {counted['distinct']} distinct frame numbers in "
                f"{seconds:.1f} s = {counted['distinct'] / seconds:.1f} per s "
                f"({counted['samples']} samples)"
            )
            shoot(page, out / f"{name}-live.png")
            press(page, "End Live")
            time.sleep(1.5)

            # The lock, then the plate registered.
            press(page, "Lock the autofocus")
            time.sleep(3.0)
            registered = False
            asked = time.perf_counter()
            for _ in range(3):
                press(page, NEXT_LABELS[2])
                if wait_text(page, "registered by", timeout_ms=40_000):
                    registered = True
                    break
            result.say(
                "the plate is registered: "
                + (
                    f"yes, the done screen after {time.perf_counter() - asked:.1f} s"
                    if registered
                    else "no, the done screen did not show"
                )
            )
            time.sleep(2.0)
            shoot(page, out / f"{name}-registered.png")
        finally:
            browser.close()
    finally:
        outcome = ui_snap.stop_server(child)
        result.say(f"Ctrl-C: {outcome.text}")
    text = log_path.read_text(encoding="utf-8", errors="replace")
    errors = [
        line for line in text.splitlines() if " ERROR " in line or "Traceback" in line
    ]
    result.say(f"server log: {len(errors)} ERROR or Traceback lines")
    result.lines += [f"  {line[:200]}" for line in errors[:5]]
    windows = [
        w
        for w in meter_windows(text)
        if w[0] >= live_t0 - 1.0 and w[1] <= live_t1 + 1.0
    ]
    if windows:
        total = sum(w[5] for w in windows)
        drawn = sum(w[2] * w[5] for w in windows) / total
        distinct = sum(w[3] * w[5] for w in windows) / total
        cpu = sum(w[4] * w[5] for w in windows) / total
        result.say(
            f"Live, the server over {len(windows)} windows ({total:.1f} s): "
            f"{drawn:.1f} frames drawn per s, {distinct:.1f} distinct frame numbers per s, "
            f"process cpu {cpu:.0f} %"
        )
        result.lines += [
            f"  window {w[5]:.1f} s: drawn {w[2]:.1f}/s distinct {w[3]:.1f}/s cpu {w[4]:.0f} %"
            for w in windows
        ]
    else:
        result.say(
            "Live, the server's frame meter: not measured, because no window closed"
        )
    result.say(
        f"browser: {len(browser_errors)} errors, {sum(browser_warnings.values())} warnings"
    )
    result.lines += [f"  error: {line}" for line in browser_errors[:5]]
    result.lines += [
        f"  warning x{count}: {line}" for line, count in browser_warnings.most_common(5)
    ]
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=SPIKE / "shots")
    parser.add_argument("--only", choices=sorted(PROTOTYPES))
    args = parser.parse_args()
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    sync_api = ui_snap.load_playwright()
    names = [args.only] if args.only else list(PROTOTYPES)
    results: list[Result] = []
    with tempfile.TemporaryDirectory(prefix="smc-tool-spike-measure-") as folder:
        work = Path(folder)
        store = seed_stand_data(work)
        with sync_api.sync_playwright() as sync:
            for name in names:
                results.append(measure(name, PROTOTYPES[name], store, out, work, sync))
    lines: list[str] = []
    for result in results:
        lines.append(f"== {result.name} ==")
        lines += result.lines
        lines.append("")
    summary = "\n".join(lines).encode("ascii", "replace").decode("ascii") + "\n"
    (out / "summary.txt").write_text(summary, encoding="utf-8", newline="\n")
    print(f"wrote {out / 'summary.txt'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
