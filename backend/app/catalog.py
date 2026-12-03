"""The metrics this system records. One place, used by seed, simulator and tests.

Water sensors: dissolved oxygen (primary), temperature, pH, turbidity. TDS and ammonia are not used.
Camera metrics come from ml/fish_activity.py (OpenCV), posted like any sensor.

Thresholds are (low_critical, low_warning, high_warning, high_critical).
They are general warm-water pond guidance (Boyd 1982 and ICAR pond practice), NOT
species-validated limits; confirm with the farm's fisheries officer before relying on them.
"""

METRICS: dict[str, dict] = {
    "dissolved_oxygen": {
        "unit": "mg/L", "physical": (0.0, 20.0), "source": "water",
        "thresholds": (3.0, 5.0, None, None),
        "reference": "Boyd (1982): <3 mg/L stresses warm-water fish; keep >5 mg/L",
    },
    "temperature": {
        "unit": "degC", "physical": (0.0, 45.0), "source": "water",
        "thresholds": (20.0, 24.0, 32.0, 35.0),
        "reference": "Indian major carps grow best near 25-32 degC (Boyd 1982: 28-32)",
    },
    "ph": {
        "unit": "pH", "physical": (0.0, 14.0), "source": "water",
        "thresholds": (6.0, 6.5, 8.5, 9.0),
        "reference": "Pond pH 6.5-9, optimum 7.5-8.5 (ICAR pond management guidance)",
    },
    "turbidity": {
        "unit": "NTU", "physical": (0.0, 1000.0), "source": "water",
        "thresholds": (None, None, 50.0, 100.0),
        "reference": "Placeholder: no species-specific NTU limit found; tune per pond",
    },
    "fish_activity": {
        "unit": "% motion", "physical": (0.0, 100.0), "source": "camera",
        "thresholds": None,
        "reference": "Share of frame pixels moving (OpenCV MOG2); recorded, not alerted yet",
    },
    "surface_activity": {
        "unit": "% of motion", "physical": (0.0, 100.0), "source": "camera",
        "thresholds": None,
        "reference": "Share of motion in the top 20% of frame; rises when fish gasp at the surface (hypoxia)",
    },
    # MPU6050 on the ESP32 board (scripts/serial_bridge.py): movement of the sensor box, not of the water.
    "gyro": {
        "unit": "deg/s", "physical": (0.0, 3500.0), "source": "water",
        "thresholds": None,
        "reference": "MPU6050 turn rate, size of the x/y/z vector (axes in raw_payload); recorded, not alerted",
    },
    "acceleration": {
        "unit": "m/s2", "physical": (0.0, 280.0), "source": "water",
        "thresholds": None,
        "reference": "MPU6050 acceleration, size of the x/y/z vector; ~9.8 (gravity) at rest; recorded, not alerted",
    },
}
