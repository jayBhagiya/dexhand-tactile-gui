# Tactile GUI

Qt GUI for a DexHand two-finger gripper with two Tac3D tactile sensors.
It shows live 3-D marker displacement for each finger, resultant force and
moment plots, and lets you control the gripper and record/play back data.

![Tactile GUI](docs/gui_live.png)

## Hardware

<p align="center">
  <img src="docs/gripper.jpg" height="420" alt="DexHand2 Pro with Tac3D fingertips">
  <img src="docs/gripper_grasp.jpg" height="420" alt="Tac3D fingertips grasping a part">
</p>

- **DexHand2 Pro** (Acorn Robotics): two-finger parallel (translational)
  gripper, about 160 × 185 mm, 0–50 mm finger opening, force-controlled grasping.
  Controlled over Ethernet/UDP (default `192.168.2.100:60031`).
- **Tac3D** vision-based tactile sensors, one on each fingertip (`HDL1-GWH0057`,
  `HDL1-GWH0058`). Each streams a 20 × 20 marker grid (400 points) with 3-D
  positions, displacements, distributed force and resultant force/moment over
  UDP (port `9988`).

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
