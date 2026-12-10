from slamdeck.volume import (
    MAX_VOLUME_PERCENT, SLIDER_STEPS, percent_to_slider, slider_to_percent,
)


def test_scale_points():
    assert slider_to_percent(0) == 0
    assert slider_to_percent(SLIDER_STEPS // 2) == 100  # middle of the slider = 100%
    assert slider_to_percent(SLIDER_STEPS) == MAX_VOLUME_PERCENT == 5000
    assert percent_to_slider(100) == SLIDER_STEPS // 2
    assert percent_to_slider(1000) == 750


def test_round_trip_and_monotonic():
    last = -1
    for pos in range(SLIDER_STEPS + 1):
        pct = slider_to_percent(pos)
        assert pct >= last
        last = pct
    for pct in (0, 37, 100, 250, 1000, 3333, 5000):
        assert abs(slider_to_percent(percent_to_slider(pct)) - pct) <= 16  # within one slider step


def test_out_of_range_clamps():
    assert percent_to_slider(99999) == SLIDER_STEPS
    assert slider_to_percent(-5) == 0
