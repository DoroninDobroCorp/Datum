"""Тесты контроля целевого запаса 1.5× (`sizing_efficiency`) и автоподбора (`optimize_sizing`)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from datum.checks.sizing import discrete_step_check, sizing_efficiency
from datum.doc.project import Project
from datum.tools.ops_sizing import frame_solve, optimize_sizing

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_discrete_step_check_distinguishes_step_lock_from_overdesign():
    # Фанера 8 мм с запасом 2.05× по прогибу: 6 мм роняет SF на (6/8)³ = 0.422 → 0.86 < 1.35 ⇒ зажато шагом!
    locked, _ = discrete_step_check(
        kind="sheet_wood", thickness_mm=8.0, width_mm=180.0,
        sf_current=2.05, governing_mode="прогиб", min_sf=1.35,
    )
    assert locked is True

    # Фанера 18 мм с запасом 25×: 8 мм легко держит → перетяжелено!
    locked2, tip2 = discrete_step_check(
        kind="sheet_wood", thickness_mm=18.0, width_mm=180.0,
        sf_current=25.0, governing_mode="прогиб", min_sf=1.35,
    )
    assert locked2 is False
    assert "достаточно листа" in tip2


async def test_workshop_example_overdesign_flagged_and_rightsized(tmp_path: Path):
    """Исходная настольная полка под 5 кг: sizing_efficiency ловит перетяжеление, optimize_sizing облегчает."""
    dst = tmp_path / "workshop"
    shutil.copytree(REPO_ROOT / "examples" / "workshop", dst, ignore=shutil.ignore_patterns(".datum", "output"))
    (dst / "loads.yaml").write_text(
        "use_class: light_domestic\n"
        "service_duration: long_term\n"
        "target_safety_factor: 1.5\n"
        "safety_factor_band: [1.35, 1.85]\n"
        "max_deflection_ratio: 250\n"
        "cases:\n"
        "  - id: полка_5кг\n"
        "    title: Нагрузка мелочами 5 кг\n"
        "    kind: service\n"
        "    required_safety: 1.5\n"
        "    loads:\n"
        "      - target: '@Полка'\n"
        "        face: z_max\n"
        "        distribution: uniform\n"
        "        force_n: 50.0\n"
        "        direction: '-Z'\n"
        "supports:\n"
        "  - targets: ['@Левая опора', '@Правая опора']\n"
        "    face: z_min\n"
        "    condition: resting_friction\n"
        "    friction: 0.35\n",
        encoding="utf-8",
    )

    pr = Project.open(dst)
    res = sizing_efficiency(project=pr)
    deck_res = [r for r in res if r.id.endswith(".Полка")][0]
    assert deck_res.status == "warn"
    assert "перетяжелено" in deck_res.message

    # optimize_sizing подбирает более лёгкую фанеру и бруски!
    opt = await optimize_sizing(
        project=str(dst),
        grid={"DECK_T": [6.0, 8.0, 10.0, 12.0, 18.0]},
        target_safety=1.5,
    )
    assert opt["ok"], opt
    assert opt["best"]["overrides"]["DECK_T"] < 18.0


def test_sizing_lock_silences_overdesign_warning(tmp_path: Path):
    dst = tmp_path / "locked"
    shutil.copytree(REPO_ROOT / "examples" / "workshop", dst, ignore=shutil.ignore_patterns(".datum", "output"))
    (dst / "loads.yaml").write_text(
        "use_class: light_domestic\n"
        "cases:\n"
        "  - id: полка_5кг\n"
        "    title: Нагрузка 5 кг\n"
        "    loads:\n"
        "      - target: '@Полка'\n"
        "        face: z_max\n"
        "        force_n: 50.0\n"
        "        direction: '-Z'\n"
        "supports:\n"
        "  - targets: ['@Левая опора', '@Правая опора']\n"
        "    face: z_min\n"
        "    condition: resting_friction\n"
        "    friction: 0.35\n"
        "sizing_lock:\n"
        "  Полка: пилим из остатка фанеры 18 мм\n",
        encoding="utf-8",
    )
    pr = Project.open(dst)
    res = sizing_efficiency(project=pr)
    deck_res = [r for r in res if r.id.endswith(".Полка")][0]
    assert deck_res.status == "pass"
    assert "sizing_lock" in deck_res.message


async def test_frame_and_sizing_ops_handle_hostile_args(tmp_path: Path):
    out = await optimize_sizing(project=str(tmp_path), target_safety=float("nan"))
    assert out.get("error")
    out2 = await optimize_sizing(project=str(tmp_path), target_safety=-1.0)
    assert out2.get("error")
    out3 = await frame_solve(project=str(tmp_path / "no_such_project"))
    assert out3.get("error")


def test_frame_check_cache_invalidates_on_geometry_param_change(tmp_path: Path):
    """Изменение геометрического параметра DECK_T обязано инвалидировать CheckCache для frame_strength."""
    dst = tmp_path / "workshop"
    shutil.copytree(REPO_ROOT / "examples" / "workshop", dst, ignore=shutil.ignore_patterns(".datum", "output", "__pycache__"))
    pr1 = Project.open(dst)
    r1 = pr1.run_checks(only=["каркас.*"]).results
    assert r1 and all(r.status == "pass" for r in r1)
    assert any("DECK_T" in r.depends_on for r in r1), f"DECK_T не попал в depends_on: {[r.depends_on for r in r1]}"

    # Уменьшаем толщину полки с 18 мм до 4 мм — кеш обязан пересчитать и выдать fail!
    base_p = dst / "params" / "base.yaml"
    base_p.write_text(base_p.read_text(encoding="utf-8").replace("DECK_T: {value: 18,", "DECK_T: {value: 4,"), encoding="utf-8")
    pr2 = Project.open(dst)
    assert pr2.params.resolve()["DECK_T"] == pytest.approx(4.0)
    r2 = pr2.run_checks(only=["каркас.*"]).results
    assert any(r.status == "fail" for r in r2), f"кеш вернул устаревший pass после DECK_T=4: {r2}"
