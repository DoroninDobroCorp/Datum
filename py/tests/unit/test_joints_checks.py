"""Тесты проверок соединений Уровня 1: Eurocode 5 / Йохансен и клеевые швы."""

from __future__ import annotations

import pytest

from datum.checks.joints import (
    compute_fastener_capacity,
    fastener_joint,
    find_contact_patch,
    glue_joint,
)
from datum.doc.materials import WORKSHOP_CATALOG
from datum.geom import box


def test_screw_poke_through_mutation_fails():
    """Мутационный тест (а): шуруп 4×50 в сборке 18+25 мм обязан проваливать poke_through."""
    deck = box(0, 200, 0, 100, 25, 43).renamed("Полка")
    base = box(0, 200, 0, 100, 0, 25).renamed("Опора")
    res = fastener_joint(
        part=deck, against=base,
        positions=[[100.0, 50.0, 43.0]],
        axis="-Z", d_outer=4.0, length=50.0,
        material_part="Берёзовая фанера", material_against="Сосна",
        pilot_d=2.5,
    )
    by_id = {r.id.rsplit(".", 1)[-1]: r for r in res}
    assert by_id["выход_острия"].status == "fail"
    assert "ОСТРИЁ ВЫХОДИТ НАРУЖУ" in by_id["выход_острия"].message

    # А шуруп 4×35 (заход 17 мм, остаток 8 мм >= 3 мм) проходит!
    res_ok = fastener_joint(
        part=deck, against=base,
        positions=[[100.0, 50.0, 43.0]],
        axis="-Z", d_outer=4.0, length=35.0,
        material_part="Берёзовая фанера", material_against="Сосна",
        pilot_d=2.5,
    )
    by_id_ok = {r.id.rsplit(".", 1)[-1]: r for r in res_ok}
    assert by_id_ok["выход_острия"].status == "pass"


def test_end_grain_screw_has_much_lower_withdrawal_than_cross_grain():
    """Мутационный тест (б): вкручивание в торец вдоль волокон слабее поперёк волокон в >2×."""
    pine = WORKSHOP_CATALOG["PINE_COMMON"]
    import numpy as np

    cap_cross = compute_fastener_capacity(
        mat_part=pine, mat_against=pine,
        d_outer_mm=4.0, d_root_mm=2.6, t1_mm=18.0, t_pen_mm=22.0, l_ef_mm=22.0,
        head_d_mm=8.0, kind="screw", predrilled=True,
        axis_vec=np.array([0.0, 0.0, -1.0]),
        grain_against_vec=np.array([1.0, 0.0, 0.0]),  # поперёк волокон
    )
    cap_end = compute_fastener_capacity(
        mat_part=pine, mat_against=pine,
        d_outer_mm=4.0, d_root_mm=2.6, t1_mm=18.0, t_pen_mm=22.0, l_ef_mm=22.0,
        head_d_mm=8.0, kind="screw", predrilled=True,
        axis_vec=np.array([0.0, 0.0, -1.0]),
        grain_against_vec=np.array([0.0, 0.0, 1.0]),  # в торец вдоль волокон!
    )
    assert cap_end.is_end_grain is True
    assert cap_cross.is_end_grain is False
    assert cap_end.F_ax_rk < cap_cross.F_ax_rk * 0.45


def test_crossing_corner_fasteners_caught_by_collision():
    """Мутационный тест (в): два скрещивающихся в углу шурупа ловятся fastener_collision."""
    part = box(0, 100, 0, 100, 40, 58).renamed("Полка")
    base = box(0, 100, 0, 100, 0, 40).renamed("Стойка")
    res = fastener_joint(
        part=part, against=base,
        positions=[[30.0, 30.0, 58.0]],
        axis="-Z", d_outer=4.0, length=40.0,
        material_part="Сосна", material_against="Сосна",
        pilot_d=2.5,
        other_fasteners=[{
            "name": "боковой_шуруп",
            "axis": "+X",
            "d_outer": 4.0,
            "length": 45.0,
            "positions": [[0.0, 30.0, 30.0]],  # проходит прямо через (30, 30, 30)!
        }],
    )
    by_id = {r.id.rsplit(".", 1)[-1]: r for r in res}
    assert by_id["пересечение_крепежа"].status == "fail"
    assert "СТОЛКНОВЕНИЕ" in by_id["пересечение_крепежа"].message


def test_species_splitting_oregon_vs_common_pine_and_oak():
    """Обычная сосна vs орегонская сосна (high_split) vs дуб (must_predrill)."""
    top = box(0, 200, 0, 100, 40, 58).renamed("Полка")
    base = box(0, 200, 0, 100, 0, 40).renamed("Опора")
    # Отступ от торца X=0 составляет 32 мм = 8·d (проходит 7·d для сосны, но < 10·d для орегона без сверла!).
    res_pine = fastener_joint(
        part=top, against=base, positions=[[32.0, 50.0, 58.0]],
        axis="-Z", d_outer=4.0, length=40.0,
        material_part="Сосна обыкновенная", material_against="Сосна обыкновенная",
        pilot_d=None,
    )
    res_oregon_no_pilot = fastener_joint(
        part=top, against=base, positions=[[32.0, 50.0, 58.0]],
        axis="-Z", d_outer=4.0, length=40.0,
        material_part="Орегонская сосна", material_against="Орегонская сосна",
        pilot_d=None,
    )
    res_oregon_with_pilot = fastener_joint(
        part=top, against=base, positions=[[32.0, 50.0, 58.0]],
        axis="-Z", d_outer=4.0, length=40.0,
        material_part="Орегонская сосна", material_against="Орегонская сосна",
        pilot_d=2.5,
    )
    res_oak_no_pilot = fastener_joint(
        part=top, against=base, positions=[[60.0, 50.0, 58.0]],
        axis="-Z", d_outer=4.0, length=40.0,
        material_part="Дуб", material_against="Дуб",
        pilot_d=None,
    )

    edge_pine = [r for r in res_pine if r.id.endswith("отступы_и_раскол")][0]
    edge_or_no = [r for r in res_oregon_no_pilot if r.id.endswith("отступы_и_раскол")][0]
    edge_or_ok = [r for r in res_oregon_with_pilot if r.id.endswith("отступы_и_раскол")][0]
    edge_oak = [r for r in res_oak_no_pilot if r.id.endswith("отступы_и_раскол")][0]

    assert edge_pine.status == "pass"
    assert edge_or_no.status == "fail"
    assert edge_or_ok.status == "pass"
    assert edge_oak.status == "fail" and "обязательного направляющего сверления" in edge_oak.message


def test_glue_joint_patch_end_grain_and_cross_grain():
    # Продольная склейка по пласти (волокна вдоль X) — всё хорошо.
    a = box(0, 200, 0, 60, 0, 20).renamed("Нижняя")
    b = box(0, 200, 0, 60, 20, 40).renamed("Верхняя")
    patch = find_contact_patch(b, a)
    assert patch is not None and patch.area_mm2 == pytest.approx(12000.0, rel=1e-2)

    res = glue_joint(
        part=b, against=a,
        material_part="Сосна", material_against="Сосна",
        force=[1500.0, 0.0, 0.0],
    )
    assert all(r.status == "pass" for r in res)

    # Склейка в торец стойки (стойка вдоль Z, полка сверху на Z=200) → предупреждение о торце!
    post = box(0, 40, 0, 40, 0, 200).renamed("Стойка")
    cap = box(0, 200, 0, 40, 200, 218).renamed("Полка")
    res_end = glue_joint(
        part=cap, against=post,
        material_part="Сосна", material_against="Сосна",
        force=[0.0, 0.0, 400.0],
    )
    ids = {r.id.rsplit(".", 1)[-1]: r for r in res_end}
    assert "торец" in ids and ids["торец"].status == "warn"
    assert ids["прочность"].status == "fail"  # отрыв в торец не держит 400 Н на 1600 мм² с запасом 1.5×!

    # Перекрёстная склейка широких досок (> 100 мм) → предупреждение о поводке.
    w1 = box(0, 300, 0, 140, 0, 20).renamed("Доска1")
    w2 = box(0, 140, 0, 300, 20, 40).renamed("Доска2")
    res_cross = glue_joint(
        part=w2, against=w1,
        material_part="Сосна", material_against="Сосна",
        grain_part="+Y", grain_against="+X",
    )
    assert any(r.id.endswith("поводка") and r.status == "warn" for r in res_cross)


def test_glue_joint_asymmetric_bending_uses_correct_section_modulus():
    """Пятно 200×18 мм в плоскости XY: изгиб вокруг X (слабая ось 18 мм) даёт в ~11× больший отрыв,
    чем равный момент вокруг Y (сильная ось 200 мм)."""
    base = box(0, 200, 0, 18, 0, 20).renamed("Опора")
    top = box(0, 200, 0, 18, 20, 40).renamed("Полка")
    r_weak = glue_joint(
        part=top, against=base,
        material_part="Берёзовая фанера", material_against="Сосна обыкновенная",
        moment=(5000.0, 0.0, 0.0),
    )
    r_strong = glue_joint(
        part=top, against=base,
        material_part="Берёзовая фанера", material_against="Сосна обыкновенная",
        moment=(0.0, 5000.0, 0.0),
    )
    sf_weak = next(r.value for r in r_weak if r.id.endswith("прочность"))
    sf_strong = next(r.value for r in r_strong if r.id.endswith("прочность"))
    assert sf_weak is not None and sf_strong is not None
    assert sf_strong / sf_weak == pytest.approx(200.0 / 18.0, rel=0.05)


def test_bolt_poke_through_checks_minimum_protrusion_across_all_bolts():
    """Если один болт выходит достаточно, а второй слишком короток — проверка обязана упасть."""
    # Деталь 1: 10 мм; Деталь 2: ступенька — слева 20 мм, справа 35 мм. Болт 36 мм!
    from datum.geom import union
    p1 = box(0, 100, 0, 40, 35, 45).renamed("Планка")
    p2 = union([box(0, 50, 0, 40, 15, 35), box(50, 100, 0, 40, 0, 35)]).renamed("Ступень")
    res = fastener_joint(
        part=p1, against=p2, kind="bolt",
        d_outer=6.0, length=38.0,
        positions=[(25.0, 20.0, 45.0), (75.0, 20.0, 45.0)],
        axis="-Z",
        material_part="Сталь", material_against="Сталь",
    )
    poke = next(r for r in res if r.id.endswith("выход_острия"))
    assert poke.status == "fail"
