"""Volume scale: 0-5000%, with normal volumes on the first half of the slider."""

from __future__ import annotations

# Volume slider scale: (slider position, percent) points, linear in between. Normal
# volumes get half the slider; the boost range is squeezed into the rest.
MAX_VOLUME_PERCENT = 5000
_VOLUME_POINTS = [(0, 0), (500, 100), (750, 1000), (1000, MAX_VOLUME_PERCENT)]
SLIDER_STEPS = _VOLUME_POINTS[-1][0]


def _interp(x: float, points, src: int, dst: int) -> float:
    for a, b in zip(points, points[1:]):
        if a[src] <= x <= b[src]:
            span = b[src] - a[src]
            return a[dst] + (x - a[src]) / span * (b[dst] - a[dst]) if span else a[dst]
    return points[-1][dst] if x > points[-1][src] else points[0][dst]


def slider_to_percent(pos: int) -> int:
    return int(round(_interp(pos, _VOLUME_POINTS, 0, 1)))


def percent_to_slider(percent: float) -> int:
    return int(round(_interp(percent, _VOLUME_POINTS, 1, 0)))
