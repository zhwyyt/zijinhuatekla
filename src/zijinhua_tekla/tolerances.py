"""Engineering decision tolerances for the recognition chain.

Source: docs/design/2026-11-26-recognition-tolerance-and-layer-contracts.md, section 1.2.

Measurement precision (0.1 mm / 0.01 deg) is for recording values and deviations only.
It must not be used to decide whether something holds. Use the names below for decisions,
and cite the name in any deviation note.
"""

from __future__ import annotations

import math

# Recording only, never a gate.
MEASURE_MM = 0.1
MEASURE_DEG = 0.01

# Faces parallel / same direction.
PARALLEL_DEG = 0.1
PARALLEL_COS = math.cos(math.radians(PARALLEL_DEG))
PARALLEL_SIN = math.sin(math.radians(PARALLEL_DEG))

# Faces at the same level (end faces, plate face layers).
COPLANAR_MM = 1.0

# Parts touching / contact gap.
CONTACT_GAP_MM = 3.0

# Bevel holds when the cut face spans and sets back at least this much through the thickness.
# Below it, record as a suspected modelling error only.
BEVEL_MIN_MM = 1.0

# Curved plate strip treated as flat when its thickness difference is within this.
ARC_STRIP_FLAT_MM = 1.0

# A polyline path counts as folded when it turns at least this much.
FOLD_TURN_DEG = 0.1

# Right angles of rectangular holes and rectangular outlines: 90 deg plus or minus this.
RIGHT_ANGLE_DEG = 0.1

# Cut plane matches final face; face roles same direction and same level.
CUT_FACE_MM = 1.0
CUT_FACE_DEG = 0.1

# A cut body is separated from the material when the clear distance exceeds this.
CUT_SEPARATION_MM = 1.0

# Slice continuity may skip at most one station; the spacing comes from the slicing itself.


def thickness_match_mm(thickness_mm: float) -> float:
    """Solid thickness agrees with profile thickness: max(1 mm, 5% t)."""
    return max(1.0, 0.05 * abs(thickness_mm))


def radius_fit_mm(radius_mm: float) -> float:
    """Round hole / arc fit, radius deviation: max(0.5 mm, 1% R)."""
    return max(0.5, 0.01 * abs(radius_mm))


def main_length_tie_mm(length_mm: float) -> float:
    """Main-material continuous lengths tie within max(10 mm, 1%); pick by a fixed order, never return pending."""
    return max(10.0, 0.01 * abs(length_mm))
