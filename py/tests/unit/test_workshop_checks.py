"""Тесты проверок мастерской: stock_matches_geometry, tool_access, hole_alignment."""

from __future__ import annotations

from datum.checks.workshop import hole_alignment, stock_matches_geometry, tool_access
from datum.geom import box
from datum.std.joinery import angle_profile, fastener_holes


def test_stock_matches_geometry_pass_fail_warn_and_angle():
    board = box(0, 360, 0, 180, 0, 18).renamed("Полка")
    ok = stock_matches_geometry(part=board, dimensions={"длина": 360, "ширина": 180, "толщина": 18})
    assert ok.status == "pass"

    # Тело больше заготовки → fail.
    too_big = stock_matches_geometry(part=board, dimensions={"длина": 350, "ширина": 180, "толщина": 18})
    assert too_big.status == "fail" and "БОЛЬШЕ заготовки" in too_big.message

    # Тело сильно меньше заготовки без указания operation → warn.
    too_small = stock_matches_geometry(part=board, dimensions={"длина": 420, "ширина": 180, "толщина": 18})
    assert too_small.status == "warn"
    # С указанием обработки → pass.
    with_op = stock_matches_geometry(
        part=board, dimensions={"длина": 420, "ширина": 180, "толщина": 18},
        operation="Торцевать с припуском",
    )
    assert with_op.status == "pass"

    # Металлический равнополочный уголок 25×25×2 длиной 360 мм.
    rail = angle_profile(360.0, 25.0, thickness=2.0).renamed("Бортик")
    ok_angle = stock_matches_geometry(part=rail, dimensions={"длина": 360, "полка": 25, "толщина": 2})
    assert ok_angle.status == "pass"


def test_tool_access_catches_shelf_blocking_screwdriver():
    """Мутационный тест (г): верхняя полка, закрывающая подход сверху, ловится tool_access."""
    lower_shelf = box(0, 300, 0, 200, 40, 58).renamed("Нижняя полка")
    leg = box(0, 40, 0, 200, 0, 40).renamed("Опора")
    # Без верхней полки подход шуруповёрта сверху (-Z → подход с +Z) свободен.
    free = tool_access(
        part=lower_shelf, obstacles=[leg],
        positions=[[20.0, 100.0, 58.0]], axis="-Z",
    )
    assert free.status == "pass"

    # Ставим верхнюю полку в 90 мм выше нижней: бита 50 мм проходит, а корпус шуруповёрта 160 мм упирается!
    upper_shelf = box(0, 300, 0, 200, 140, 158).renamed("Верхняя полка")
    blocked = tool_access(
        part=lower_shelf, obstacles=[leg, upper_shelf],
        positions=[[20.0, 100.0, 58.0]], axis="-Z",
    )
    assert blocked.status == "fail"
    assert "Верхняя полка" in blocked.message

    # Ставим верхнюю полку в 25 мм выше — не проходит даже сама бита!
    very_close = box(0, 300, 0, 200, 80, 98).renamed("Крышка")
    blocked_bit = tool_access(
        part=lower_shelf, obstacles=[leg, very_close],
        positions=[[20.0, 100.0, 58.0]], axis="-Z",
    )
    assert blocked_bit.status == "fail"
    assert "даже битой" in blocked_bit.message


def test_hole_alignment_pass_and_misaligned_fail():
    top = box(0, 100, 0, 60, 40, 58).renamed("Полка")
    base = box(0, 100, 0, 60, 0, 40).renamed("Опора")
    pts = [(25.0, 30.0, 58.0), (75.0, 30.0, 58.0)]
    t_drilled, b_drilled = fastener_holes(top, base, pts, "-Z", clearance_d=4.5, pilot_d=2.5, pilot_depth=20.0)

    ok = hole_alignment(part=t_drilled, against=b_drilled, positions=pts, axis="-Z", clearance_d=4.5, pilot_d=2.5)
    assert ok.status == "pass"

    # Смещённая точка крепления (там нет отверстия) → fail.
    bad = hole_alignment(
        part=t_drilled, against=b_drilled,
        positions=[(25.0, 30.0, 58.0), (82.0, 30.0, 58.0)],
        axis="-Z", clearance_d=4.5, pilot_d=2.5,
    )
    assert bad.status == "fail"
