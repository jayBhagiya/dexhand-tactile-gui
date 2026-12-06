# Tactile GUI

Qt GUI for a DexHand two-finger gripper with two Tac3D tactile sensors.
It shows live 3-D marker displacement for each finger, resultant force and
moment plots, and lets you control the gripper and record/play back data.

![Tactile GUI](docs/gui_live.png)

## Install

Python 3.10. With [uv](https://docs.astral.sh/uv/):

```bash
uv sync
uv pip install -e path/to/pyDexHandClient   # optional: DexHand SDK from the vendor
```

Without the DexHand SDK the GUI runs in tactile-only mode: the Tac3D views and
plots work, hand control buttons log an error.

## Run

```bash
uv run python -m tactile_gui.main
```

Then click **Start Server**, **Acquire Hand Control** and **Calibrate Tactile Sensors**.
Recordings are saved to `experiment_data/`.

## Configuration

DexHand IP/port, Tac3D port, sensor serials and plot settings are in
`tactile_gui/config.py`.
