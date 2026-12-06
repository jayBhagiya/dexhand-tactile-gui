# Tactile GUI

Qt GUI for a DexHand two-finger gripper with two Tac3D tactile sensors.
It shows live 3-D marker displacement for each finger, resultant force and
moment plots, and lets you control the gripper and record/play back data.

![Tactile GUI](docs/gui_live.png)

## Hardware

<p align="center">
  <img src="docs/dexhand2_pro.png" height="300" alt="DexHand2 Pro gripper with Tac3D fingertips">
  <img src="docs/gripper_grasp.jpg" height="300" alt="Tac3D fingertips grasping a part">
</p>

- **DexHand2 Pro** (Acorn Robotics): two-finger parallel gripper with a
  0–50 mm stroke, up to 110 mm/s, and position or grasp-force control
  (0–20 N, per-finger force sensors). Powered by 24 V DC and connected to the
  host over Ethernet (UDP, default `192.168.2.100:60031`). Status streams at 100 Hz.
- **Tac3D** vision-based tactile sensors, one on each fingertip (`HDL1-GWH0057`,
  `HDL1-GWH0058`). Each streams a 20 × 20 marker grid (400 points) with 3-D
  positions, displacements, distributed force and resultant force/moment over
  UDP (port `9988`).

## Install

Python 3.10. With [uv](https://docs.astral.sh/uv/):

```bash
uv sync
uv pip install path/to/DexHand-SDK-v1.2/pyDexHandClient   # optional: vendor SDK
```

Without the DexHand SDK the GUI runs in tactile-only mode: the Tac3D views and
plots work, hand control buttons log an error.

## Run

```bash
uv run python -m tactile_gui.main
```

Set the host's IP to the gripper's subnet (e.g. `192.168.2.10`) and wait about
10 s after powering the gripper on. Then click **Start Server**, **Acquire Hand Control** and **Calibrate Tactile Sensors**.
Recordings are saved to `experiment_data/`.

## Configuration

DexHand IP/port, Tac3D port, sensor serials and plot settings are in
`tactile_gui/config.py`.
