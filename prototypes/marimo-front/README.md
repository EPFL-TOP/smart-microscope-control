# Prototype: a marimo notebook as a front over smc

**A prototype, not part of the project.** It lives on the branch
`proto/marimo-workflow`, to be tried and discussed (#632), and is not meant to be
merged. It is a front over the stand: it drives smc's facade on a demo stand, beside
the plate page. Whether smc has such a front, and where it would live, is the owner's
decision (#632, ADR-0006, ADR-0010), so this folder sits on the stand's side of the
track map, not in the analysis guide.

It walks one workflow, with no microscope, on the real scans of 2026-11-24. `low-mag-survey` proposes
40x fields on the 10x scan of a well. A click on the 10x mosaic, or **Next**, has smc
move a mock stand there and snap at 40x. The cell model runs on each field as it
arrives, and you score each image (wanted / not wanted / unsure) and each detection
(right, wrong class, nothing there, missed). The wanted fields are exported as a
NIS-Elements position list.

- `workflow.py`: the notebook.
- `synth_40x.py`: the mock camera's pixels. It renders a 40x field anywhere in the well
  from the real 40x tiling of that well and the 10x scan.

The mock stand is smc's own facade on Micro-Manager's demo devices: the turret, the stage
and the camera are called as at a microscope, with the stand's guards. Only the
camera's pixels come from `synth_40x`. The notebook's last section lists what is smc
and what is a stand-in.

## What you need

**The data, from the lab's share.** Get it from `<lab share>/smc-datasets/` (ask the
owner for the path), as the [guide](../../docs/algorithms/README.md#get-a-dataset) says. Check each
zip's SHA-256 against [datasets.md](../../docs/algorithms/datasets.md):

| From the share | Size | Needed |
| --- | --- | --- |
| `2026-11-24-10x-4wells.zip` | 1.4 GB | yes |
| `2026-11-24-40x-C3.zip` and/or `2026-11-24-40x-C4.zip` | 3.8 GB each | one; the demo offers the wells you have |
| the cell model's weights, `cell_classes_model-cat-v2.pth` | 166 MB | for the boxes; without it the demo runs with no detection |

Unzip the datasets under `local/` of your clone, put the weights in `local/models/`, and
check the datasets:

```sh
unzip <lab share>/smc-datasets/2026-11-24-10x-4wells.zip -d local/
unzip <lab share>/smc-datasets/2026-11-24-40x-C3.zip -d local/
smc dataset check local/2026-11-24-10x-4wells
smc dataset check local/2026-11-24-40x-C3
```

If they are somewhere else, set `SMC_DATASETS` to the folder that holds them and
`SMC_MODELS` to the weights' folder.

**Python packages**, in the clone's environment:

```sh
pip install marimo anywidget matplotlib # the notebook (synth_40x plots with matplotlib)
pip install -e ".[detect]"              # torch, for the cell model (CPU is enough)
mmcore install --test-adapters          # Micro-Manager's demo devices, for the mock stand
```

## Run it

```sh
cd prototypes/marimo-front
marimo edit workflow.py                 # the notebook, code and all
marimo run workflow.py                  # the app only, for showing it
```

The first start of a well is slow, and later starts are quick (everything is cached):
- `low-mag-survey` takes about 80 s;
- `synth_40x` builds its flat fields, measures the 10x↔40x offset and calibrates the
  40x camera from the overlaps: about 90 s, most of it at the first field imaged;
- each new 40x field takes about 5 s for the model on a CPU.

With no data, the notebook stops at its top and says what is missing.

## What it writes

Everything goes into this folder, never into the datasets, and git ignores it:
- `__cache__/`: `synth_40x`'s flat fields and offsets;
- `__work__/proposals/`: the candidate fields;
- `__work__/run-40x-<well>/`: the 40x frames rendered, the model's boxes and your review
  (`review/fields-<reviewer>.json`, the file of
  [analysis.md §2](../../docs/design/analysis.md)).

To start over, delete `__work__/run-40x-*`. `SMC_DEMO_WORK` moves `__work__` elsewhere.

## What it assumes

- The 40x stage position is the 10x target minus the offset `synth_40x` measures
  between the two scans, not the objectives' calibrated shift (none was measured that
  day; datasets.md says why).
- Z is not moved. The demo stand's soft limits (±1000 µm) refuse the real 40x Z, and the
  40x scans ran at a fixed Z with the PFS off. The export carries the Z of the nearest
  real 40x frame.
- The boxes are the model's on the rendered field, not the stand's per-frame detections
  (#724).
