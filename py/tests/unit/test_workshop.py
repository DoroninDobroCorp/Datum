"""Ведомость и инструкция для дерева и металла через обычные операции."""

import asyncio
import csv
import shutil
from pathlib import Path

import numpy as np
from PIL import Image
import pytest
import yaml

from datum.fab.stock import Stock, when_label
from datum.tools.guide_page import image_uri
from datum.tools.ops_guide import assembly_guide
from datum.tools.ops_make import bom
from datum.tools.ops import clear_project_cache


def test_workshop_guide_and_cut_list(tmp_path):
    example = Path(__file__).resolve().parents[3] / "examples" / "workshop"
    project = tmp_path / "workshop"
    shutil.copytree(example, project, ignore=shutil.ignore_patterns(".datum", "output", "__pycache__"))
    try:
        result = asyncio.run(bom(str(project)))
        assert not result["printed"] and not result["bought"]
        assert {r["kind"] for r in result["cut"]} == {"wood", "metal"}
        assert sum(result["hardware"].values()) == 7
        assert not result["cut_plan"]["missing"]
        [board] = result["cut_plan"]["boards"]
        assert board["id"] == "A1" and board["left_mm"] == 59
        assert len(board["cuts"]) == 2

        guide = asyncio.run(assembly_guide(str(project)))
        page = (project / guide["page"]).read_text("utf-8")
        assert "Карта раскроя" in page and "Ограничитель глубины" in page
        assert page.count("data:image/png;base64,") == 7
        with (project / guide["cut_list"]).open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.DictReader(file))
        assert len(rows) == 3
        assert next(r for r in rows if r["Материал"] == "Сосна")["Шт."] == "2"

        stock_path = project / "data" / "stock.yaml"
        stock = yaml.safe_load(stock_path.read_text("utf-8"))
        stock["sections"]["38x70"][0]["width_mm"] = 37
        stock_path.write_text(yaml.safe_dump(stock), encoding="utf-8")
        result = asyncio.run(bom(str(project)))
        assert len(result["cut_plan"]["missing"]) == 2
        assert result["cut_plan"]["boards"] == []
    finally:
        clear_project_cache()


def test_work_pose_rotates_the_part_and_arrow_and_limits_context(tmp_path, monkeypatch):
    from datum.viz import render

    (tmp_path / "datum.toml").write_text('schema = 1\nname = "Сборка на полу"\n', encoding="utf-8")
    folder = tmp_path / "parts"
    folder.mkdir()
    (folder / "units.py").write_text("""
from datum.build import part
from datum.geom import box

@part("Другая боковина", printed=False)
def other():
    return box(-120, -100, 0, 20, 0, 60)

@part("Стойка", printed=False)
def leg():
    return box(0, 10, 0, 20, 0, 60)

@part("Накладка", printed=False)
def plate():
    return box(10, 15, 0, 20, 0, 50)
""", encoding="utf-8")
    (tmp_path / "assembly.yaml").write_text("""
order: [Другая боковина, Стойка, Накладка]
parts:
  Другая боковина: {work_scope: рама/правая}
  Стойка: {work_scope: рама/левая, work_pose: left-down}
  Накладка: {work_scope: рама/левая, work_pose: left-down, insert: "-X"}
""", encoding="utf-8")
    original = render.render_views
    calls = []

    def capture(verts, faces, **kwargs):
        if kwargs["title"] == "Накладка":
            calls.append((verts, kwargs["arrows"]))
        return original(verts, faces, **kwargs)

    monkeypatch.setattr(render, "render_views", capture)
    try:
        guide = asyncio.run(assembly_guide(str(tmp_path)))
        assert guide["steps"][-1]["work_pose"] == "Левой стороной вниз"
        (before, arrows), (after, installed_arrows) = calls
        np.testing.assert_array_equal(after.min(0), [-60, 0, 0])
        np.testing.assert_array_equal(after.max(0), [0, 20, 15])
        assert before.max(0)[2] > 15
        [(start, end, label)] = arrows
        assert start[2] > end[2]
        np.testing.assert_array_equal((end - start)[:2], [0, 0])
        assert not label and not installed_arrows

        reference = tmp_path / "reference"
        reference.mkdir()
        work_image = reference / "supports.png"
        Image.new("RGB", (4, 4), "steelblue").save(work_image)
        assembly_file = tmp_path / "assembly.yaml"
        assembly = yaml.safe_load(assembly_file.read_text(encoding="utf-8"))
        assembly["parts"]["Накладка"]["work_image"] = "supports.png"
        assembly_file.write_text(yaml.safe_dump(assembly, allow_unicode=True), encoding="utf-8")
        calls.clear()
        clear_project_cache()

        guide = asyncio.run(assembly_guide(str(tmp_path)))
        page = (tmp_path / guide["page"]).read_text(encoding="utf-8")
        step = page.split('id="step-3">', 1)[1].split("</section>", 1)[0]
        assert image_uri(work_image.read_bytes()) in step
        assert step.count("<img ") == 1
        assert not calls
    finally:
        clear_project_cache()


def _bar_project(root, parts_code: str, order: list[str], stock: str | None = None):
    """Минимальный проект: заготовки из сечения bar, порядок сборки и при нужде запас досок."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "datum.toml").write_text('schema = 1\nname = "Полка"\n', encoding="utf-8")
    if stock is not None:
        (root / "data").mkdir()
        (root / "data" / "stock.yaml").write_text(stock, encoding="utf-8")
    (root / "parts").mkdir()
    (root / "parts" / "bars.py").write_text(parts_code, encoding="utf-8")
    (root / "assembly.yaml").write_text("order: [" + ", ".join(order) + "]\n", encoding="utf-8")


SITE = "расстояние между стойками по верху; на заготовке отметить оба конца"


def test_on_site_parts_are_cut_by_step_not_merged_and_marked(tmp_path):
    project = tmp_path / "shelf"
    _bar_project(project, f'''
from datum.build import Stock, part
from datum.geom import box

def bar(on_site=""):
    return Stock("wood", "Сосна", "Брусок", {{"длина": 300, "ширина": 40, "толщина": 20}},
                 "Торцевать под 90°", source="bar", on_site=on_site)

@part("Основание", stock=bar())
def base():
    return box(0, 300, 0, 40, 0, 20)

@part("Распорка", stock=bar({SITE!r}))
def spacer():
    return box(0, 300, 60, 100, 0, 20)

@part("Полка", stock=bar())
def shelf():
    return box(0, 300, 120, 160, 0, 20)

@part("Планка", stock=bar({SITE!r}))
def strip():
    return box(0, 300, 180, 220, 0, 20)

@part("Уголок", stock=bar("вдоль стойки, по отверстиям"))
def angle():
    return box(0, 300, 240, 280, 0, 20)

@part("Запасная", stock=bar({SITE!r}))
def spare():
    return box(0, 300, 300, 340, 0, 20)
''', ["Основание", "Распорка", "Полка", "Планка", "Уголок"], stock="""kerf_mm: 3
trim_mm: 0
sections:
  bar:
    - {id: B1, length_mm: 1000, width_mm: 40, thickness_mm: 20, status: confirmed}
    - {id: B2, length_mm: 1000, width_mm: 40, thickness_mm: 20, status: confirmed}
""")
    try:
        result = asyncio.run(bom(str(project)))
        rows = {tuple(row["names"]): row for row in result["cut"]}
        # Деталь «по месту» не склеена с деталью, которую режут сразу, с другим замером
        # и с деталью по тому же замеру, которой нет в порядке сборки.
        assert len(rows) == 4
        assert rows[("Основание", "Полка")]["on_site"] == "" and rows[("Основание", "Полка")]["steps"] == []
        assert rows[("Планка", "Распорка")]["steps"] == [2, 4]
        assert rows[("Уголок",)]["steps"] == [5]
        assert rows[("Запасная",)]["steps"] == []
        assert not result["cut_plan"]["missing"]
        cuts = {c["name"]: c["on_site"] for board in result["cut_plan"]["boards"] for c in board["cuts"]}
        assert cuts == {"Основание": False, "Полка": False, "Распорка": True, "Планка": True,
                        "Уголок": True, "Запасная": True}
        # Деталь по месту занимает на доске расчётную длину плюс 20 мм запаса, остальные — номинал.
        lengths = {c["name"]: c["length_mm"] for board in result["cut_plan"]["boards"] for c in board["cuts"]}
        assert lengths == {"Основание": 300, "Полка": 300, "Распорка": 320, "Планка": 320,
                           "Уголок": 320, "Запасная": 320}
        assert "РАСКРОЙ" in result["report"] and "По месту, на шагах 2, 4" in result["report"]
        assert "(не пилить заранее)" in result["report"]

        guide = asyncio.run(assembly_guide(str(project)))
        page = (project / guide["page"]).read_text(encoding="utf-8")
        step_two = page.split('id="step-2">', 1)[1].split("</section>", 1)[0]
        assert "Замерьте на месте и отрежьте до крепления:" in step_two and SITE in step_two
        step_four = page.split('id="step-4">', 1)[1].split("</section>", 1)[0]
        assert "Замерьте на месте и отрежьте до крепления:" in step_four
        step_one = page.split('id="step-1">', 1)[1].split("</section>", 1)[0]
        assert "Замерьте на месте" not in step_one
        assert "Детали, которые режут по месту" in page
        assert "не пилить заранее" in page
        # На доске отводится расчётная длина плюс запас, окончательный рез — по замеру.
        assert "Отведите на доске 320 мм (расчётная 300 + 20 мм запаса)" in page
        with (project / guide["cut_list"]).open(encoding="utf-8-sig", newline="") as file:
            reader = list(csv.DictReader(file))
        assert "Когда резать" in reader[0]
        when = {r["Детали"]: r["Когда резать"] for r in reader}
        assert when == {"Основание, Полка": "Сразу", "Планка, Распорка": "По месту, на шагах 2, 4",
                        "Уголок": "По месту, на шаге 5", "Запасная": "По месту, вне порядка сборки"}
    finally:
        clear_project_cache()


def test_without_on_site_the_cut_list_has_no_site_block(tmp_path):
    project = tmp_path / "shelf"
    _bar_project(project, '''
from datum.build import Stock, part
from datum.geom import box

def bar():
    return Stock("wood", "Сосна", "Брусок", {"длина": 300, "ширина": 40, "толщина": 20},
                 "Торцевать под 90°")

@part("Основание", stock=bar())
def base():
    return box(0, 300, 0, 40, 0, 20)

@part("Полка", stock=bar())
def shelf():
    return box(0, 300, 60, 100, 0, 20)
''', ["Основание", "Полка"])
    try:
        result = asyncio.run(bom(str(project)))
        assert [row["names"] for row in result["cut"]] == [["Основание", "Полка"]]
        assert result["cut"][0]["count"] == 2
        assert when_label(result["cut"][0]) == "Сразу"
        guide = asyncio.run(assembly_guide(str(project)))
        page = (project / guide["page"]).read_text(encoding="utf-8")
        assert "Карта раскроя" in page and "Когда резать" in page
        assert "Детали, которые режут по месту" not in page
        assert "Замерьте на месте" not in page
        with (project / guide["cut_list"]).open(encoding="utf-8-sig", newline="") as file:
            reader = list(csv.DictReader(file))
        assert [r["Когда резать"] for r in reader] == ["Сразу"]
    finally:
        clear_project_cache()


def test_stock_on_site_is_text_and_step_labels_compress_ranges():
    with pytest.raises(ValueError, match="Stock.on_site"):
        Stock("wood", "Сосна", "Брусок", {"длина": 300, "ширина": 40, "толщина": 20}, on_site=5)
    # Пробелы не делают «по месту» без текста: пустой после обрезки значит «режем сразу».
    blank = Stock("wood", "Сосна", "Брусок", {"длина": 300, "ширина": 40, "толщина": 20}, on_site="  ")
    assert blank.on_site == ""
    site = {"on_site": SITE, "steps": [18, 20, 21, 22, 23]}
    assert when_label(site) == "По месту, на шагах 18, 20–23"
    assert when_label({"on_site": SITE, "steps": [7]}) == "По месту, на шаге 7"
    assert when_label({"on_site": SITE, "steps": []}) == "По месту, вне порядка сборки"
    assert when_label({"on_site": "", "steps": []}) == "Сразу"


def test_on_site_part_reserves_twenty_mm_on_the_board(tmp_path):
    from types import SimpleNamespace

    from datum.fab.cut_plan import plan
    from datum.fab.stock import ON_SITE_RESERVE_MM

    assert ON_SITE_RESERVE_MM == 20
    (tmp_path / "data").mkdir()
    dims = {"длина": 300.0, "ширина": 40.0, "толщина": 20.0}
    rows = [{"source": "bar", "names": ["Распорка"], "dimensions_mm": dims, "on_site": "замерить"}]
    project = SimpleNamespace(root=tmp_path)

    def stock_with(length):
        (tmp_path / "data" / "stock.yaml").write_text(
            "kerf_mm: 3\ntrim_mm: 0\nsections:\n  bar:\n"
            f"    - {{id: B1, length_mm: {length}, width_mm: 40, thickness_mm: 20, status: confirmed}}\n",
            encoding="utf-8")

    # Расчётная 300 плюс запас 20 и пропил 3 дают 323: доска 320 мм не годится.
    stock_with(320)
    result = plan(project, rows)
    assert result["boards"] == []
    assert result["missing"] == [{"source": "bar", "name": "Распорка", "length_mm": 320.0, "on_site": True}]
    # На доске 330 мм деталь помещается и занимает 320 мм.
    stock_with(330)
    result = plan(project, rows)
    assert not result["missing"]
    [board] = result["boards"]
    assert board["cuts"] == [{"name": "Распорка", "length_mm": 320.0, "on_site": True}]


def test_interactive_3d_guide_embeds_glb_sku_svg_and_offline_csp(tmp_path):
    """Фаза 6: автономный 3D-гайд содержит GLB, JSON шагов с крепежом/клеем, SKU-легенду, SVG и локальный CSP."""
    import json

    project = tmp_path / "shelf3d"
    _bar_project(
        project,
        '''
from datum.build import Stock, part
from datum.geom import box

FOOT = Stock("wood", "Сосна", "Брусок", {"длина": 180, "ширина": 38, "толщина": 70}, source="bar")
DECK = Stock("wood", "Берёзовая фанера", "Лист", {"длина": 360, "ширина": 180, "толщина": 12}, source="ply")

@part("Левая опора", stock=FOOT)
def left():
    return box(0, 38, 0, 180, 0, 70)

@part("Правая опора", stock=FOOT)
def right():
    return box(322, 360, 0, 180, 0, 70)

@part("Полка", stock=DECK)
def deck():
    return box(0, 360, 0, 180, 70, 82)
''',
        ["Левая опора", "Правая опора", "Полка"],
        stock="""kerf_mm: 3
trim_mm: 5
sections:
  bar:
    - {id: A1, length_mm: 430, width_mm: 38, thickness_mm: 70, status: confirmed}
sheets:
  ply:
    - {id: S1, length_mm: 600, width_mm: 400, thickness_mm: 12, grain_axis: length, status: confirmed}
""",
    )
    (project / "assembly.yaml").write_text(
        """order: [Левая опора, Правая опора, Полка]
parts:
  Полка:
    insert: "-Z"
    connections:
      - id: полка_левая
        kind: screw
        against: Левая опора
        axis: "-Z"
        positions: [[19, 45, 82], [19, 135, 82]]
        spec: {label: "Шуруп 4 × 40 мм", d_outer_mm: 4, length_mm: 40, pilot_d_mm: 2.5}
      - id: клей_левая
        kind: glue
        against: Левая опора
        spec: {adhesive: PVA_D3, pattern: zig_zag}
""",
        encoding="utf-8",
    )
    try:
        guide = asyncio.run(assembly_guide(str(project)))
        html = (project / guide["page"]).read_text(encoding="utf-8")

        # Строгий локальный CSP без внешних CDN.
        assert "default-src 'none'" in html
        assert "unpkg" not in html and "jsdelivr" not in html and "cdnjs" not in html
        # Встроенный 3D-плеер, кнопка X-Ray, GLB и JSON-спецификация.
        assert 'id="datum-3d-stage"' in html
        assert 'data-role="xray"' in html
        assert 'id="datum-guide-glb"' in html
        assert 'id="datum-guide-data"' in html
        assert "DatumGuideViewer" in html or "GLTFLoader" in html or "datum-3d-canvas" in html
        # SKU-легенда и SVG-карты раскроя (и 1D доски, и 2D листа).
        assert "Цветовая маркировка типоразмеров (SKU)" in html
        assert 'class="sku-badge"' in html
        assert 'class="cut-svg"' in html
        assert "Раскрой листов 2D" in html

        # JSON-данные содержат точные координаты шурупов и клей шага «Полка».
        raw_json = html.split('id="datum-guide-data" type="application/json">', 1)[1].split("</script>", 1)[0]
        data = json.loads(raw_json)
        step3 = next(s for s in data["steps"] if s["part"] == "Полка")
        assert len(step3["fasteners"]) == 1
        assert step3["fasteners"][0]["positions"] == [[19.0, 45.0, 82.0], [19.0, 135.0, 82.0]]
        assert len(step3["glues"]) == 1
        assert step3["glues"][0]["pattern"] == "zig_zag"
    finally:
        clear_project_cache()
