"""Заготовки для раскроя. Размеры задаются в локальных осях заготовки."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Literal

from datum.doc.params import ParamRegistry
from datum.doc.units import unit_kind

# Запас на подрезку по замеру для детали «по месту», мм. Раскладка отводит на доске
# расчётную длину плюс этот запас; окончательный рез делают по замеру на сборке.
ON_SITE_RESERVE_MM = 20.0

#: Допустимые направления волокон / текстуры заготовки в координатах сборки.
GRAIN_DIRS = ("auto", "+X", "-X", "+Y", "-Y", "+Z", "-Z", "none")


@dataclass(frozen=True, slots=True)
class Stock:
    """Деревянная или металлическая заготовка с размерами для карты раскроя.

    `on_site` пусто — деталь режут сразу. Непустой текст — деталь режут по месту,
    на шаге установки, по замеру на сборке: здесь записано, что мерить и как отмечать.
    Номер шага берётся из порядка `order` в assembly.yaml.

    `grain_dir` — направление волокон древесины / проката в координатах сборки:
    `"auto"` (по умолчанию: вдоль наибольшего размера / параметра «длина» для дерева
    и `"none"` для изотропного металла), одна из осей `"+X"…"-Z"` или `"none"`.
    """

    kind: Literal["wood", "metal"]
    material: str
    profile: str
    dimensions: dict[str, float | str]
    operation: str = ""
    source: str = ""
    on_site: str = ""
    grain_dir: str = "auto"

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
        if not isinstance(self.on_site, str):
            raise ValueError("Stock.on_site — текст: что замерить на сборке, пусто — резать сразу")
        # Пробелы по краям не делают другой замер: «текст » и «текст» группируются вместе.
        object.__setattr__(self, "on_site", self.on_site.strip())
        if not isinstance(self.grain_dir, str):
            raise ValueError(f"Stock.grain_dir — одно из {', '.join(GRAIN_DIRS)}")
        gd = self.grain_dir.strip()
        gd_norm = gd.lower() if gd.lower() in ("auto", "none") else gd.upper()
        if gd_norm not in GRAIN_DIRS:
            raise ValueError(f"Stock.grain_dir={self.grain_dir!r} — допустимо: {', '.join(GRAIN_DIRS)}")
        object.__setattr__(self, "grain_dir", gd_norm)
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
    """Группирует заготовки по размерам, материалу, операции и месту распила.

    Деталь «по месту» не склеивают с деталями, которые режут сразу, и с деталями
    с другим замером: их режут в разное время. Шаги «по месту» берутся из порядка сборки.
    """
    stock = [(name, project.parts[name].stock) for name in sorted(built)
             if built[name].ok and project.parts[name].stock is not None]
    if not stock:
        return []
    values = project.params.resolve()
    steps = {name: number for number, name in enumerate(
        (name for name in project.assembly.order if name in project.parts), start=1)}
    rows: dict[tuple, dict] = {}
    for name, spec in stock:
        try:
            sizes = spec.sizes(project.params, values)
        except ValueError as error:
            raise ValueError(f"заготовка {name!r}: {error}") from error
        # Деталь по месту, которой нет в порядке сборки, не получает чужой номер шага:
        # её отделяют в свою строку («вне порядка сборки»).
        placed = (name in steps) if spec.on_site else None
        key = (spec.kind, spec.material, spec.profile, tuple(sorted(sizes.items())),
               spec.operation, spec.source, spec.on_site, placed)
        row = rows.setdefault(key, dict(kind=spec.kind, material=spec.material, profile=spec.profile,
                                        dimensions_mm=sizes, operation=spec.operation, source=spec.source,
                                        on_site=spec.on_site, steps=[], names=[], count=0))
        row["names"].append(name)
        row["count"] += 1
        if placed:
            row["steps"].append(steps[name])
    for row in rows.values():
        row["steps"] = sorted(set(row["steps"]))
    return list(rows.values())


def when_label(row: dict) -> str:
    """«Сразу» или «По месту, на шаге N» — номера шагов берутся из порядка сборки."""
    if not row["on_site"]:
        return "Сразу"
    if not row["steps"]:
        return "По месту, вне порядка сборки"
    word = "шаге" if len(row["steps"]) == 1 else "шагах"
    return f"По месту, на {word} {_step_ranges(row['steps'])}"


def _step_ranges(numbers: list[int]) -> str:
    """[18, 20, 21, 22, 23] → «18, 20–23»."""
    runs: list[list[int]] = []
    for number in numbers:
        if runs and number == runs[-1][-1] + 1:
            runs[-1].append(number)
        else:
            runs.append([number])
    return ", ".join(str(run[0]) if len(run) == 1 else f"{run[0]}–{run[-1]}" for run in runs)


def size_label(row: dict) -> str:
    return " × ".join(f"{name} {value:g}" for name, value in row["dimensions_mm"].items())
