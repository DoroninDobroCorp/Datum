"""Тесты 2D-раскроя листов (`rectpack` гильотинный раскрой) и цветных SVG-карт раскроя."""

from __future__ import annotations

from pathlib import Path

from datum.doc.project import Project
from datum.fab.sheet_plan import plan_sheets
from datum.fab.sku import assign_skus
from datum.fab.stock import cut_rows
from datum.viz.cut_svg import board_cut_svg, sheet_cut_svg


def test_2d_guillotine_sheet_nesting_respects_grain_kerf_and_svg(tmp_path: Path):
    for sub in ("parts", "params", "data"):
        (tmp_path / sub).mkdir(parents=True)
    (tmp_path / "datum.toml").write_text('schema = 1\nname = "Шкаф"\n[workshop]\ndomain = "workshop"\n', encoding="utf-8")
    (tmp_path / "params" / "base.yaml").write_text(
        "L: {value: 400, unit: mm, provenance: chosen, reason: 'длина'}\n"
        "W: {value: 250, unit: mm, provenance: chosen, reason: 'ширина'}\n"
        "T: {value: 18, unit: mm, provenance: chosen, reason: 'толщина'}\n",
        encoding="utf-8",
    )
    (tmp_path / "parts" / "p.py").write_text(
        "from datum.build import P, Stock, part\n"
        "from datum.geom import box\n\n"
        "SH = Stock('wood', 'Берёзовая фанера', 'Лист', {'длина': 'L', 'ширина': 'W', 'толщина': 'T'}, source='ply_18')\n"
        "@part('Полка 1', stock=SH)\n"
        "def p1(): return box(0, P.L, 0, P.W, 0, P.T)\n"
        "@part('Полка 2', stock=SH)\n"
        "def p2(): return box(0, P.L, 0, P.W, 100, 100 + P.T)\n"
        "@part('Стенка', stock=Stock('wood', 'Берёзовая фанера', 'Лист', {'длина': 300, 'ширина': 200, 'толщина': 18}, source='ply_18'))\n"
        "def p3(): return box(0, 300, 0, 200, 200, 218)\n",
        encoding="utf-8",
    )
    (tmp_path / "data" / "stock.yaml").write_text(
        "kerf_mm: 3\n"
        "trim_mm: 5\n"
        "sheets:\n"
        "  ply_18:\n"
        "    - {id: S1, length_mm: 1220, width_mm: 610, thickness_mm: 18, grain_axis: length, status: confirmed}\n",
        encoding="utf-8",
    )

    pr = Project.open(tmp_path)
    built = pr.build()
    rows = cut_rows(pr, built)
    skus = assign_skus(pr, built)
    sp = plan_sheets(pr, rows)

    assert sp is not None
    assert not sp["missing"]
    assert len(sp["sheets"]) == 1
    sh = sp["sheets"][0]
    assert sh["id"] == "S1"
    assert len(sh["cuts"]) == 3
    # Текстура вдоль длины: ни одна деталь не повернута!
    assert all(not c["rotated"] for c in sh["cuts"])
    # Никакие два прямоугольника не перекрываются (с учётом пропила 3 мм).
    cuts = sh["cuts"]
    for i in range(len(cuts)):
        for j in range(i + 1, len(cuts)):
            a, b = cuts[i], cuts[j]
            sep_x = (a["x_mm"] + a["length_mm"] + 2.9 <= b["x_mm"]) or (b["x_mm"] + b["length_mm"] + 2.9 <= a["x_mm"])
            sep_y = (a["y_mm"] + a["width_mm"] + 2.9 <= b["y_mm"]) or (b["y_mm"] + b["width_mm"] + 2.9 <= a["y_mm"])
            assert sep_x or sep_y

    svg = sheet_cut_svg(sh, sp["kerf_mm"], sp["trim_mm"], sku_map=skus)
    assert "<svg" in svg and "S1" in svg and skus.color_of("Полка 1") in svg

    bsvg = board_cut_svg(
        {"id": "A1", "source": "38x70", "length_mm": 430, "left_mm": 59,
         "cuts": [{"name": "Полка 1", "length_mm": 180, "on_site": False}]},
        3.0, 5.0, sku_map=skus,
    )
    assert "<svg" in bsvg and "A1" in bsvg and skus.color_of("Полка 1") in bsvg
