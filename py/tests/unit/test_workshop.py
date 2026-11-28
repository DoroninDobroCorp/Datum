"""Ведомость и инструкция для дерева и металла через обычные операции."""

import asyncio
import csv
import shutil
from pathlib import Path

import yaml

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
