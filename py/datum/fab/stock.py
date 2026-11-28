"""Заготовки для раскроя. Размеры задаются в локальных осях заготовки."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Literal

from datum.doc.params import ParamRegistry
from datum.doc.units import unit_kind


@dataclass(frozen=True, slots=True)
class Stock:
    """Деревянная или металлическая заготовка с размерами для карты раскроя."""

    kind: Literal["wood", "metal"]
    material: str
    profile: str
    dimensions: dict[str, float | str]
    operation: str = ""
    source: str = ""

    def __post_init__(self) -> None:
        if self.kind not in ("wood", "metal"):
            raise ValueError("Stock.kind — wood или metal")
        for label, value in (("material", self.material), ("profile", self.profile)):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Stock.{label} — непустой текст")
        if not isinstance(self.operation, str):
            raise ValueError("Stock.operation — текст")
        if not isinstance(self.source, str):
            raise ValueError("Stock.source — ключ сечения в data/stock.yaml")
        if not isinstance(self.dimensions, dict) or not self.dimensions:
            raise ValueError("Stock.dimensions — словарь размер → мм или имя параметра длины")
        if self.source and not {"длина", "ширина", "толщина"} <= self.dimensions.keys():
            raise ValueError("Stock.source требует размеры «длина», «ширина», «толщина»")
        for label, value in self.dimensions.items():
            if not isinstance(label, str) or not label.strip():
                raise ValueError("Stock.dimensions — у каждого размера должно быть имя")
            if isinstance(value, str) and value.strip():
                continue
            if type(value) not in (float, int) or not isfinite(value) or value <= 0:
                raise ValueError(f"Stock.dimensions[{label!r}] — положительное число или имя параметра")

    def sizes(self, params: ParamRegistry, values: dict[str, float]) -> dict[str, float]:
        sizes = {}
        for label, value in self.dimensions.items():
            if isinstance(value, str):
                param = params.params.get(value)
                if param is None or unit_kind(param.unit) != "length":
                    raise ValueError(f"размер {label!r}: {value!r} должен быть параметром длины")
                value = values[value]
            if not isfinite(value) or value <= 0:
                raise ValueError(f"размер {label!r} должен быть положительным (получено {value})")
            sizes[label] = float(value)
        return sizes


def cut_rows(project, built: dict) -> list[dict]:
    """Группирует заготовки по размерам, материалу и операции."""
    stock = [(name, project.parts[name].stock) for name in sorted(built)
             if built[name].ok and project.parts[name].stock is not None]
    if not stock:
        return []
    values = project.params.resolve()
    rows: dict[tuple, dict] = {}
    for name, spec in stock:
        try:
            sizes = spec.sizes(project.params, values)
        except ValueError as error:
            raise ValueError(f"заготовка {name!r}: {error}") from error
        key = (spec.kind, spec.material, spec.profile, tuple(sorted(sizes.items())),
               spec.operation, spec.source)
        row = rows.setdefault(key, dict(kind=spec.kind, material=spec.material, profile=spec.profile,
                                        dimensions_mm=sizes, operation=spec.operation, source=spec.source,
                                        names=[], count=0))
        row["names"].append(name)
        row["count"] += 1
    return list(rows.values())


def size_label(row: dict) -> str:
    return " × ".join(f"{name} {value:g}" for name, value in row["dimensions_mm"].items())
