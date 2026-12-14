"""Тесты канонической группировки деталей по типоразмерам (SKU) и сквозных цветов."""

from __future__ import annotations

from pathlib import Path

from datum.doc.project import Project
from datum.fab.sku import SKU_PALETTE, assign_skus

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_workshop_identical_feet_share_sku_a_and_other_sizes_get_distinct_colors():
    """Критерий приёмки: в examples/workshop Левая и Правая опоры получают код A и один цвет,
    Полка — код B и второй цвет, Задний бортик — код C и третий цвет."""
    pr = Project.open(REPO_ROOT / "examples" / "workshop")
    built = pr.build()
    skus = assign_skus(pr, built)

    assert skus.code_of("Левая опора") == "A"
    assert skus.code_of("Правая опора") == "A"
    assert skus.color_of("Левая опора") == skus.color_of("Правая опора") == SKU_PALETTE[0]
    assert skus.by_part["Левая опора"].count == 2

    assert skus.code_of("Полка") == "B"
    assert skus.color_of("Полка") == SKU_PALETTE[1]

    assert skus.code_of("Задний бортик") == "C"
    assert skus.color_of("Задний бортик") == SKU_PALETTE[2]

    # Все разные типоразмеры гарантированно имеют разные цвета!
    distinct_colors = {g.color for g in skus.groups}
    assert len(distinct_colors) == len(skus.groups) == 3
