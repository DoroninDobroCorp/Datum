"""Раскладка линейных резов по измеренным доскам с учётом пропила."""

from __future__ import annotations

from collections import defaultdict
from math import isfinite

import yaml


def _mm(value, field: str, minimum: float = 0.0) -> float:
    if type(value) not in (int, float) or not isfinite(value) or value < minimum:
        raise ValueError(f"stock.yaml: {field} — число в мм, минимум {minimum:g}")
    return float(value)


def plan(project, rows: list[dict]) -> dict | None:
    requirements: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    for row in rows:
        if row["source"]:
            requirements[row["source"]].extend(
                (name, row["dimensions_mm"]) for name in row["names"])
    if not requirements:
        return None
    path = project.root / "data" / "stock.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if not isinstance(raw, dict) or set(raw) - {"kerf_mm", "trim_mm", "sections"}:
        raise ValueError("stock.yaml: ожидаются kerf_mm, trim_mm и sections")
    kerf = _mm(raw.get("kerf_mm", 3), "kerf_mm")
    trim = _mm(raw.get("trim_mm", 0), "trim_mm")
    sections = raw.get("sections", {})
    if not isinstance(sections, dict):
        raise ValueError("stock.yaml: sections — словарь сечений")
    used, missing = [], []
    for source, parts in requirements.items():
        boards = []
        ids: set[str] = set()
        inventory = sections.get(source, [])
        if not isinstance(inventory, list):
            raise ValueError(f"stock.yaml: {source} — список досок")
        for item in inventory:
            if not isinstance(item, dict) or set(item) - {
                "id", "length_mm", "width_mm", "thickness_mm", "status", "note",
            }:
                raise ValueError(f"stock.yaml: {source} — доска с id, размерами и status")
            name, status = item.get("id"), item.get("status")
            if not isinstance(name, str) or not name.strip() or name in ids:
                raise ValueError(f"stock.yaml: {source} — у каждой доски уникальный id")
            ids.add(name)
            if status not in ("confirmed", "estimate", "historical", "reserved"):
                raise ValueError(f"stock.yaml: у {name} неизвестный status {status!r}")
            if status == "confirmed":
                length = _mm(item.get("length_mm"), f"{name}.length_mm", 1.0)
                width = _mm(item.get("width_mm"), f"{name}.width_mm", 1.0)
                thickness = _mm(item.get("thickness_mm"), f"{name}.thickness_mm", 1.0)
                boards.append({"source": source, "id": name, "length_mm": length,
                               "width_mm": width, "thickness_mm": thickness,
                               "left_mm": max(0.0, length - trim), "cuts": []})
        # Длинные резы первыми. Уже начатые доски используем перед новыми,
        # при равенстве начинаем с самого короткого подходящего остатка.
        for name, dimensions in sorted(parts, key=lambda item: (-item[1]["длина"], item[0])):
            length = dimensions["длина"]
            required = length + kerf
            fits = [board for board in boards if board["left_mm"] + 1e-7 >= required
                    and board["width_mm"] >= dimensions["ширина"]
                    and board["thickness_mm"] >= dimensions["толщина"]]
            if not fits:
                missing.append({"source": source, "name": name, "length_mm": length})
                continue
            board = min(fits, key=lambda b: (not b["cuts"], b["left_mm"], b["id"]))
            board["cuts"].append({"name": name, "length_mm": length})
            board["left_mm"] = max(0.0, board["left_mm"] - required)
        used.extend(b for b in boards if b["cuts"])
    return {"kerf_mm": kerf, "trim_mm": trim, "boards": used, "missing": missing}
