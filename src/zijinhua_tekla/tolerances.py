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
# Axial lookup for an identified whole profile end (11-18 attachment trial).
PROFILE_END_SEARCH_MM = 10.0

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

# ---------------------------------------------------------------------------
# Provisional thresholds without a confirmed contract value.
# Collected from the code by the 2026-12-09 inventory
# (docs/verification/2026-12-09-threshold-inventory.md) with their values unchanged.
# Each group still needs a decision; until then nothing below may be cited as an
# engineering tolerance in a deviation note.
# ---------------------------------------------------------------------------

# B. Contract item exists, switch pending.
# Main-material candidate supports tie within this. Contract: main_length_tie_mm,
# blocked until the order used to break a tie is decided.
MAIN_SUPPORT_TIE_MM = 0.1
# Box-cell joints count as closed / plates count as touching within these. To be
# inferred from part relations (modelled weld gaps plus error) rather than one number.
JOINT_CLOSED_GAP_MM = 0.1
PLATE_TOUCH_MM = 0.1

# C. Direction classes, as |cos| bounds. The suffix is the angle in degrees.
ALIGNED_COS_26 = 0.9        # roughly along an axis, within ~25.8 deg
ALIGNED_COS_30 = 0.866      # within ~30 deg
ALIGNED_COS_20 = 0.94       # within ~20 deg
ALIGNED_COS_8 = 0.99        # within ~8.1 deg
ALIGNED_COS_5 = 0.996       # within ~5.1 deg
ALIGNED_COS_2_6 = 0.999     # within ~2.6 deg
ALIGNED_COS_0_8 = 0.9999    # within ~0.8 deg
ALIGNED_COS_46 = 0.7        # within ~45.6 deg
PERP_COS_12 = 0.2           # roughly perpendicular, within ~11.5 deg of 90
PERP_COS_6 = 0.1            # within ~5.7 deg of 90
PERP_COS_5 = 0.09           # within ~5.2 deg of 90
PERP_COS_20 = 0.35          # within ~20.5 deg of 90
PERP_COS_0_06 = 0.001       # within ~0.06 deg of 90
OPPOSED_COS_11 = 0.98       # facing each other, within ~11.5 deg
OPPOSED_COS_20 = 0.94       # within ~20 deg
OPPOSED_COS_0_8 = 0.9999    # within ~0.8 deg
# The same classes written in degrees.
NEAR_DEG_5 = 5              # near-parallel / near-perpendicular window
BRANCH_AXIS_DEG = 30        # profile branch along the body axis
FACING_DEG = 45             # end face turned towards the search direction
LONGITUDINAL_PLATE_DEG = 20 # plate counted as longitudinal to an axis
DIRECTION_GROUP_DEG = 5.0   # direction grouping window

# Axis turn counted as a bend of the main-material axis.
# Contract FOLD_TURN_DEG (0.1 deg); switch is applied separately with its replay.
AXIS_BEND_DEG = 5.0

# D. Overlap or remaining area counts as present above this.
AREA_PRESENT_MM2 = 0.01

# E. Ratios and sizes.
SECTION_VARIES_MM = 5.0             # section width varies along the axis: > max(5 mm, 2%)
SECTION_VARIES_RATIO = 0.02
STRIP_FILL_RATIO = 0.9              # strip plate: material >= 90% of its envelope
ANGLE_LEG_EQUAL_MM = 0.1            # equal-leg angle section
RIB_ROOT_CONTACT_RATIO = 0.75       # rib root contact >= 0.75 x thickness x reach
INNER_PLATE_COVER_RATIO = 0.85      # inner plate covers >= 85% of its box cell
INNER_PLATE_SPILL_RATIO = 0.02      # and spills <= 2% outside it
INNER_PLATE_EDGE_RATIO = 0.1        # plate edge along a cell side >= 10%
INNER_PLATE_EDGE_BUFFER_MM = 0.2
SLOT_ARC_REACH_RATIO = 0.9          # slot end arc reaches >= 0.9 R
SUPPORT_LENGTH_RATIO = 0.98         # support spans >= 98% of the host length
WEB_OVERLAP_RATIO = 0.7             # web contact overlap >= 70%
END_WITNESS_SLACK_MM = 10           # end witness search slack (test-only path)
HOLE_SITE_MATCH_MM = 0.1            # bolt hole site matches a solid opening
LIFTING_TEMPLATE_MM = 0.1           # lifting lug outline matches its template
LUG_EYE_SWEEP_DEG = 180             # a lifting eye encloses at least half of its circle
LUG_HEAD_SWEEP_DEG = 90             # the rounded lug head turns at least a quarter circle
OPENING_RIM_SWEEP_DEG = 90          # a reinforcing plate's rim follows an opening for a quarter circle
SECTION_RECT_FILL_RATIO = 0.9       # a rectangular outline fills >= 90% of its bounding rectangle (rounded corners allowed)
SOURCE_FORM_MM = 0.1                # native source form agrees with the final solid
WHOLE_FACE_COVER_RATIO = 0.99       # profile end face fully covered by a neighbour

# F. Endpoint snapping, interval slack, zero-length and identical-outline checks.
# Measurement-precision scale; kept as is, not a business decision.
SNAP_MM = 0.1
