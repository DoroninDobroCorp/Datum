"""Тесты стандартной библиотеки столярных и слесарных соединений `datum.std.joinery`."""

from __future__ import annotations

import pytest

from datum.geom import bbox, box, inter_vol, vol
from datum.std.joinery import (
    angle_profile,
    dado_groove,
    fastener_holes,
    half_lap,
    miter_cut,
    mortise_and_tenon,
    rabbet,
    tube_profile,
)


def test_angle_and_tube_profiles_volumes():
    ang = angle_profile(200.0, 25.0, thickness=2.0, axis="X")
    # Площадь сечения L-уголка: 25*2 + 23*2 = 96 мм² → объём 19200 мм³.
    assert vol(ang) == pytest.approx(200.0 * (25 * 2 + 23 * 2), rel=1e-4)

    tube = tube_profile(100.0, 30.0, 20.0, wall=2.0, axis="Z")
    expected_area = 30 * 20 - 26 * 16
    assert vol(tube) == pytest.approx(100.0 * expected_area, rel=1e-4)


def test_dado_rabbet_half_lap_mortise_and_miter():
    board = box(0, 200, 0, 100, 0, 20)
    grooved = dado_groove(board, axis="Y", center=100.0, width=12.0, depth=6.0, face="z_max")
    assert vol(grooved) == pytest.approx(vol(board) - 100 * 12 * 6, rel=1e-3)

    rabb = rabbet(board, edge="x_min", face="z_max", width=10.0, depth=6.0)
    assert vol(rabb) == pytest.approx(vol(board) - 100 * 10 * 6, rel=1e-3)

    a = box(0, 100, 30, 50, 0, 20)
    b = box(40, 60, 0, 80, 0, 20)
    a2, b2 = half_lap(a, b, axis="Z", clearance=0.1)
    assert inter_vol(a2, b2) < 1e-4

    post = box(0, 40, 0, 40, 0, 120)
    rail = box(40, 160, 5, 35, 40, 80)
    post_cut, rail_tenon = mortise_and_tenon(post, rail, axis="-X", tenon_length=25.0, clearance=0.15)
    assert vol(rail_tenon) > vol(rail)
    assert vol(post_cut) < vol(post)
    assert inter_vol(post_cut, rail_tenon) < 1e-3

    mit = miter_cut(box(0, 100, 0, 20, 0, 20), plane_point=(80, 0, 0), plane_normal=(1, 1, 0))
    assert 0 < vol(mit) < vol(box(0, 100, 0, 20, 0, 20))


def test_fastener_holes_coaxial_with_countersink():
    top = box(0, 100, 0, 60, 40, 58)
    base = box(0, 100, 0, 60, 0, 40)
    pts = [(20.0, 30.0, 58.0), (80.0, 30.0, 58.0)]
    t2, b2 = fastener_holes(
        top, base, pts, "-Z", clearance_d=4.5, pilot_d=2.5, pilot_depth=20.0, countersink_d=8.5
    )
    assert vol(t2) < vol(top)
    assert vol(b2) < vol(base)
    lo1, hi1 = bbox(t2)
    lo0, hi0 = bbox(top)
    assert lo1 == pytest.approx(lo0) and hi1 == pytest.approx(hi0)
