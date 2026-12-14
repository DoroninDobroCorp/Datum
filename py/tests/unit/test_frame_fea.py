"""Тесты Уровня 2 (`datum.frame`): эталоны сопромата, racking, опоры и порода Сосна vs Орегон."""

from __future__ import annotations

from pathlib import Path

import pytest

from datum.checks.joints import compute_fastener_capacity, fastener_joint
from datum.doc.materials import WORKSHOP_CATALOG
from datum.doc.project import Project
from datum.frame.solve import solve_frame, verify_frame
from datum.tools.ops_sizing import optimize_sizing


def test_verify_frame_analytical_benchmarks():
    """Эталонная самопроверка решателя против точных формул сопромата (< 1.5 %)."""
    res = verify_frame()
    assert res["ok"], res["checks"]
    assert res["checks"]["cantilever"]["rel_err"] < 0.005
    assert res["checks"]["simply_supported_udl"]["rel_err"] < 0.005
    assert res["checks"]["portal_rigid"]["rel_err"] < 0.015
    assert res["checks"]["portal_semirigid"]["rel_err"] < 0.015


def _make_portal_project(
    root: Path,
    *,
    species: str = "Сосна обыкновенная",
    deck_t: float = 28.0,
    leg_w: float = 40.0,
    span_l: float = 900.0,
    height_h: float = 450.0,
    depth_d: float = 250.0,
    load_z_n: float = 900.0,
    load_x_n: float = 120.0,
    single_screw: bool = False,
    with_glue: bool = False,
    with_pilot: bool = True,
) -> Path:
    for sub in ("parts", "params", "checks"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    (root / "datum.toml").write_text(
        'schema = 1\nname = "Скамья"\n[workshop]\ndomain = "workshop"\n',
        encoding="utf-8",
    )
    (root / "params" / "base.yaml").write_text(
        f"SPAN_L: {{value: {span_l}, unit: mm, provenance: chosen, reason: 'пролёт'}}\n"
        f"HEIGHT_H: {{value: {height_h}, unit: mm, provenance: chosen, reason: 'высота'}}\n"
        f"DEPTH_D: {{value: {depth_d}, unit: mm, provenance: chosen, reason: 'глубина'}}\n"
        f"DECK_T: {{value: {deck_t}, unit: mm, provenance: chosen, reason: 'толщина сиденья'}}\n"
        f"LEG_W: {{value: {leg_w}, unit: mm, provenance: chosen, reason: 'толщина стойки'}}\n"
        f"LOAD_Z: {{value: {load_z_n}, unit: N, provenance: assumed, range: [100, 2000], reason: 'верт'}}\n"
        f"LOAD_X: {{value: {load_x_n}, unit: N, provenance: assumed, range: [20, 400], reason: 'бок'}}\n"
        f"FLOOR_MU: {{value: 0.45, unit: '', provenance: assumed, range: [0.3, 0.6], reason: 'трение'}}\n",
        encoding="utf-8",
    )
    (root / "parts" / "bench.py").write_text(
        "from datum.build import P, Stock, part\n"
        "from datum.geom import box\n\n"
        f"LEG_STOCK = Stock('wood', {species!r}, 'Брусок', "
        "{'длина': 'HEIGHT_H', 'ширина': 'DEPTH_D', 'толщина': 'LEG_W'})\n"
        f"DECK_STOCK = Stock('wood', {species!r}, 'Доска', "
        "{'длина': 'SPAN_L', 'ширина': 'DEPTH_D', 'толщина': 'DECK_T'})\n\n"
        "@part('Левая стойка', stock=LEG_STOCK)\n"
        "def left_leg():\n"
        "    return box(0, P.LEG_W, 0, P.DEPTH_D, 0, P.HEIGHT_H)\n\n"
        "@part('Правая стойка', stock=LEG_STOCK)\n"
        "def right_leg():\n"
        "    return box(P.SPAN_L - P.LEG_W, P.SPAN_L, 0, P.DEPTH_D, 0, P.HEIGHT_H)\n\n"
        "@part('Сиденье', stock=DECK_STOCK)\n"
        "def deck():\n"
        "    return box(0, P.SPAN_L, 0, P.DEPTH_D, P.HEIGHT_H, P.HEIGHT_H + P.DECK_T)\n",
        encoding="utf-8",
    )
    pilot_line = "          pilot_d_mm: 3.0\n" if with_pilot else ""
    if single_screw:
        pos_l = f"          - [{leg_w / 2:.1f}, {depth_d / 2:.1f}, {height_h + deck_t:.1f}]\n"
        pos_r = f"          - [{span_l - leg_w / 2:.1f}, {depth_d / 2:.1f}, {height_h + deck_t:.1f}]\n"
        d_sc, l_sc = 5.0, 60.0
    else:
        pos_l = (
            f"          - [{leg_w * 0.25:.1f}, 35.0, {height_h + deck_t:.1f}]\n"
            f"          - [{leg_w * 0.75:.1f}, 35.0, {height_h + deck_t:.1f}]\n"
            f"          - [{leg_w * 0.25:.1f}, {depth_d - 35.0:.1f}, {height_h + deck_t:.1f}]\n"
            f"          - [{leg_w * 0.75:.1f}, {depth_d - 35.0:.1f}, {height_h + deck_t:.1f}]\n"
        )
        pos_r = (
            f"          - [{span_l - leg_w * 0.75:.1f}, 35.0, {height_h + deck_t:.1f}]\n"
            f"          - [{span_l - leg_w * 0.25:.1f}, 35.0, {height_h + deck_t:.1f}]\n"
            f"          - [{span_l - leg_w * 0.75:.1f}, {depth_d - 35.0:.1f}, {height_h + deck_t:.1f}]\n"
            f"          - [{span_l - leg_w * 0.25:.1f}, {depth_d - 35.0:.1f}, {height_h + deck_t:.1f}]\n"
        )
        d_sc, l_sc = 6.0, 90.0
    glue_yaml = ""
    if with_glue:
        glue_yaml = (
            "      - id: клей_л\n"
            "        kind: glue\n"
            "        against: Левая стойка\n"
            "        spec: {adhesive: PVA_D3, pattern: zig_zag}\n"
            "      - id: клей_п\n"
            "        kind: glue\n"
            "        against: Правая стойка\n"
            "        spec: {adhesive: PVA_D3, pattern: zig_zag}\n"
        )
    (root / "assembly.yaml").write_text(
        "order: [Левая стойка, Правая стойка, Сиденье]\n"
        "parts:\n"
        "  Сиденье:\n"
        "    insert: '-Z'\n"
        "    connections:\n"
        "      - id: шурупы_л\n"
        "        kind: screw\n"
        "        against: Левая стойка\n"
        "        axis: '-Z'\n"
        "        positions:\n" + pos_l +
        "        spec:\n"
        f"          label: Шуруп {d_sc:g} × {l_sc:g} мм\n"
        f"          d_outer_mm: {d_sc}\n"
        f"          length_mm: {l_sc}\n" + pilot_line +
        "      - id: шурупы_п\n"
        "        kind: screw\n"
        "        against: Правая стойка\n"
        "        axis: '-Z'\n"
        "        positions:\n" + pos_r +
        "        spec:\n"
        f"          label: Шуруп {d_sc:g} × {l_sc:g} мм\n"
        f"          d_outer_mm: {d_sc}\n"
        f"          length_mm: {l_sc}\n" + pilot_line + glue_yaml,
        encoding="utf-8",
    )
    (root / "loads.yaml").write_text(
        "use_class: general_furniture\n"
        "service_duration: long_term\n"
        "target_safety_factor: 1.5\n"
        "safety_factor_band: [1.35, 1.85]\n"
        "max_deflection_ratio: 250\n"
        "cases:\n"
        "  - id: рабочая\n"
        "    title: Вертикальная нагрузка\n"
        "    kind: service\n"
        "    required_safety: 1.5\n"
        "    loads:\n"
        "      - target: '@Сиденье'\n"
        "        face: z_max\n"
        "        distribution: uniform\n"
        "        force_n: '${params.LOAD_Z}'\n"
        "        direction: '-Z'\n"
        "  - id: боковой_толчок\n"
        "    title: Боковое раскачивание (racking)\n"
        "    kind: accidental\n"
        "    required_safety: 1.25\n"
        "    loads:\n"
        "      - target: '@Сиденье'\n"
        "        face: z_max\n"
        "        distribution: point\n"
        "        point: [450, 125, 478]\n"
        "        force_n: '${params.LOAD_X}'\n"
        "        direction: [0.6, 0.0, -3.0]\n"
        "supports:\n"
        "  - targets: ['@Левая стойка', '@Правая стойка']\n"
        "    face: z_min\n"
        "    condition: resting_friction\n"
        "    friction: '${params.FLOOR_MU}'\n",
        encoding="utf-8",
    )
    return root


def test_portal_frame_racking_single_screw_fails_and_spaced_with_glue_passes(tmp_path: Path):
    """П-образная рама на 1 шурупе без клея складывается вбок; разнесённая пара + клей проходит!"""
    r_weak = _make_portal_project(
        tmp_path / "weak",
        single_screw=True, with_glue=False, deck_t=36.0, leg_w=45.0, load_z_n=400.0, load_x_n=180.0,
    )
    rep_weak = solve_frame(Project.open(r_weak))
    case_weak = [c for c in rep_weak.cases if c.case_id == "боковой_толчок"][0]

    r_stiff = _make_portal_project(
        tmp_path / "stiff",
        single_screw=False, with_glue=True, deck_t=36.0, leg_w=45.0, load_z_n=400.0, load_x_n=180.0,
    )
    rep_stiff = solve_frame(Project.open(r_stiff))
    case_stiff = [c for c in rep_stiff.cases if c.case_id == "боковой_толчок"][0]

    # На 1 шурупе без клея рама уходит вбок в разы сильнее и проваливает проверку!
    assert not case_weak.ok
    assert case_weak.max_sway_mm > case_stiff.max_sway_mm * 5.0
    assert case_stiff.ok


async def test_common_pine_vs_oregon_pine_furniture(tmp_path: Path):
    """ОБЯЗАТЕЛЬНЫЙ породный тест: одна и та же мебель из обычной сосны vs орегонской сосны.

    Проверяет 4 физических отличия:
      1. на ~33–45 % меньший прогиб в орегонской сосне;
      2. более высокая несущая способность шурупов на вырыв и ~32 % более высокая K_ser в орегоне;
      3. более строгое требование к засверливанию / отступу против раскола в орегоне;
      4. более тонкое оптимальное сечение в `optimize_sizing` для орегона при том же запасе 1.5×!
    """
    r_pine = _make_portal_project(
        tmp_path / "pine",
        species="Сосна обыкновенная", deck_t=28.0, leg_w=45.0,
        span_l=1100.0, height_h=420.0, depth_d=240.0,
        load_z_n=1200.0, load_x_n=80.0, with_glue=True,
    )
    r_oregon = _make_portal_project(
        tmp_path / "oregon",
        species="Орегонская сосна", deck_t=28.0, leg_w=45.0,
        span_l=1100.0, height_h=420.0, depth_d=240.0,
        load_z_n=1200.0, load_x_n=80.0, with_glue=True,
    )

    rep_pine = solve_frame(Project.open(r_pine))
    rep_oregon = solve_frame(Project.open(r_oregon))

    w_pine = [c for c in rep_pine.cases if c.case_id == "рабочая"][0].max_deflection_mm
    w_oregon = [c for c in rep_oregon.cases if c.case_id == "рабочая"][0].max_deflection_mm
    # 1. Прогиб в орегонской сосне заметно (~33 %) меньше, чем в обычной сосне.
    reduction = 1.0 - w_oregon / w_pine
    assert 0.28 <= reduction <= 0.48, f"w_pine={w_pine:.3f}, w_oregon={w_oregon:.3f}, red={reduction:.2%}"

    # 2. Вырыв резьбы и жёсткость узла K_ser выше в орегоне (~32 % по K_ser).
    cap_pine = compute_fastener_capacity(
        mat_part=WORKSHOP_CATALOG["PINE_COMMON"],
        mat_against=WORKSHOP_CATALOG["PINE_COMMON"],
        d_outer_mm=5.0, d_root_mm=3.2, t1_mm=28.0, t_pen_mm=32.0, l_ef_mm=32.0,
        head_d_mm=10.0, kind="screw", predrilled=True,
    )
    cap_oregon = compute_fastener_capacity(
        mat_part=WORKSHOP_CATALOG["OREGON_PINE"],
        mat_against=WORKSHOP_CATALOG["OREGON_PINE"],
        d_outer_mm=5.0, d_root_mm=3.2, t1_mm=28.0, t_pen_mm=32.0, l_ef_mm=32.0,
        head_d_mm=10.0, kind="screw", predrilled=True,
    )
    assert cap_oregon.F_ax_rk > cap_pine.F_ax_rk * 1.12
    assert cap_oregon.K_ser > cap_pine.K_ser * 1.30

    # 3. Раскалывание у торца без засверливания: отступ 8·d=32 мм (при d=4) — сосна допускает, орегон — нет!
    from datum.geom import box

    top_b = box(0, 200, 0, 100, 40, 58).renamed("Доска")
    leg_b = box(0, 200, 0, 100, 0, 40).renamed("Стойка")
    j_pine = fastener_joint(
        part=top_b, against=leg_b, positions=[[32.0, 50.0, 58.0]], axis="-Z",
        d_outer=4.0, length=40.0, material_part="Сосна обыкновенная",
        material_against="Сосна обыкновенная", pilot_d=None,
    )
    j_oregon = fastener_joint(
        part=top_b, against=leg_b, positions=[[32.0, 50.0, 58.0]], axis="-Z",
        d_outer=4.0, length=40.0, material_part="Орегонская сосна",
        material_against="Орегонская сосна", pilot_d=None,
    )
    assert [r for r in j_pine if r.id.endswith("отступы_и_раскол")][0].status == "pass"
    assert [r for r in j_oregon if r.id.endswith("отступы_и_раскол")][0].status == "fail"

    # 4. Автоподбор сечений optimize_sizing: для орегона выбирается более тонкая доска при том же SF >= 1.5!
    opt = await optimize_sizing(
        project=str(r_pine),
        grid={"DECK_T": [16.0, 18.0, 20.0, 22.0, 25.0, 28.0, 32.0, 36.0, 40.0, 45.0]},
        species=["Сосна обыкновенная", "Орегонская сосна"],
        target_safety=1.5,
    )
    assert opt["ok"], opt
    by_sp = {r["species"]: r["best"] for r in opt["by_species"]}
    assert by_sp["Сосна обыкновенная"] is not None
    assert by_sp["Орегонская сосна"] is not None
    t_pine = by_sp["Сосна обыкновенная"]["overrides"]["DECK_T"]
    t_oregon = by_sp["Орегонская сосна"]["overrides"]["DECK_T"]
    assert t_oregon < t_pine, f"Орегон обязан требовать меньшую толщину: {t_oregon} vs {t_pine}"
