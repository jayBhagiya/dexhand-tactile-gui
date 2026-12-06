"""
Central configuration for the Tactile GUI application.
All constants that may need to be tuned are gathered here.
"""

from pathlib import Path

# --- Hardware Network ---
DEXHAND_IP = "192.168.2.100"
DEXHAND_PORT = 60031
TAC3D_PORT = 9988

# --- Sensor IDs ---
SENSOR_SNS = ["HDL1-GWH0057", "HDL1-GWH0058"]
SENSOR_LABELS = {
    "HDL1-GWH0057": "Finger 1 (GWH0057)",
    "HDL1-GWH0058": "Finger 2 (GWH0058)",
}

# --- Tactile sensor geometry ---
# Each sensor returns 400 (20×20) marker points
GRID_SIZE = 20          # markers per side
N_MARKERS = GRID_SIZE * GRID_SIZE   # 400

# --- Visualisation ---
GUI_UPDATE_HZ = 30          # 3-D view refresh rate (QTimer interval)
FORCE_PLOT_HZ = 20          # 2-D force-plot refresh rate
FORCE_HISTORY_S = 10.0      # seconds of force history shown in 2-D plot

# scale factors so that displayed arrows fit visually
DISP_ARROW_SCALE = 5.0      # displacement vector magnification
FORCE_ARROW_SCALE = 0.5     # distributed-force arrow magnification

# Noise floors: when the strongest vector magnitude is below these, the arrows
# are hidden entirely instead of being auto-magnified (which turns sensor noise
# at rest into random arrows). Tune against live sensor noise.
DISP_NOISE_FLOOR = 0.05     # min peak displacement magnitude to show disp arrows
FORCE_NOISE_FLOOR = 0.05    # min peak force magnitude to show force arrows

# --- Recording ---
# Anchored to the repo so recordings land in <repo>/experiment_data regardless of the launch directory.
DEFAULT_RECORD_DIR = str(Path(__file__).resolve().parents[1] / "experiment_data")


# --- Colour maps (pyqtgraph RGBA tuples at full opacity) ---
SENSOR_COLORS = {
    "HDL1-GWH0057": (0.2, 0.6, 1.0, 1.0),   # blue
    "HDL1-GWH0058": (1.0, 0.4, 0.2, 1.0),   # orange
}
