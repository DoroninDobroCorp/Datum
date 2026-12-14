"""Справочник типовых бытовых и мастерских нагрузок для вывода из промпта.

Пресеты НЕ подставляют числа молча в расчёт: они выдают готовые шаблоны
параметров с `provenance: assumed`, диапазоном и ссылкой на стандарт
(EN 15372 / EN 1728 / ГОСТ 19917 / ГОСТ 16371), которые агент записывает в
`params/base.yaml` и `loads.yaml` до выбора толщин досок и профилей.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["LoadPreset", "LOAD_PRESETS", "preset_params", "suggest_preset"]


@dataclass(frozen=True)
class LoadPreset:
    """Типовой профиль нагрузок для класса изделий."""

    key: str
    title: str
    use_class: str
    service_duration: str
    static_force_n: float
    static_range_n: tuple[float, float]
    static_per_meter: bool              # True для книжной полки (Н/м погонной длины)
    local_force_n: float
    local_range_n: tuple[float, float]
    racking_fraction: float             # доля боковой нагрузки от вертикальной
    racking_force_n: float
    racking_range_n: tuple[float, float]
    max_deflection_ratio: float         # L / k
    target_safety: float
    safety_band: tuple[float, float]
    standard_ref: str
    keywords: tuple[str, ...]
    note: str = ""


LOAD_PRESETS: dict[str, LoadPreset] = {
    "desktop_shelf": LoadPreset(
        key="desktop_shelf",
        title="Настольная полочка / органайзер",
        use_class="light_domestic",
        service_duration="long_term",
        static_force_n=50.0, static_range_n=(30.0, 80.0), static_per_meter=False,
        local_force_n=120.0, local_range_n=(100.0, 150.0),
        racking_fraction=0.20, racking_force_n=25.0, racking_range_n=(15.0, 30.0),
        max_deflection_ratio=250.0,
        target_safety=1.5, safety_band=(1.35, 1.85),
        standard_ref="ГОСТ 16371 / EN 14749 (мебель корпусная и настольные полки малой нагрузки)",
        keywords=("настольн", "полочк", "органайзер", "подставк", "монитор", "мелоч"),
        note="Рабочая нагрузка 3–8 кг + нажим рукой на край 10–15 кг с 20 % бокового усилия",
    ),
    "bookshelf": LoadPreset(
        key="bookshelf",
        title="Книжная полка / стеллаж",
        use_class="general_furniture",
        service_duration="long_term",
        static_force_n=500.0, static_range_n=(400.0, 600.0), static_per_meter=True,
        local_force_n=150.0, local_range_n=(120.0, 200.0),
        racking_fraction=0.15, racking_force_n=80.0, racking_range_n=(60.0, 100.0),
        max_deflection_ratio=300.0,
        target_safety=1.5, safety_band=(1.35, 1.85),
        standard_ref="EN 14749 / ГОСТ 16371 (книжные полки: 400–600 Н/м, прогиб <= L/300)",
        keywords=("книжн", "книг", "стеллаж", "шкаф", "полк"),
        note="400–600 Н/м погонной длины; прогиб жёстче (L/300), т.к. под книгами он заметен глазу",
    ),
    "desk": LoadPreset(
        key="desk",
        title="Рабочий / письменный стол",
        use_class="general_furniture",
        service_duration="long_term",
        static_force_n=850.0, static_range_n=(750.0, 1000.0), static_per_meter=False,
        local_force_n=500.0, local_range_n=(400.0, 600.0),
        racking_fraction=0.25, racking_force_n=200.0, racking_range_n=(150.0, 250.0),
        max_deflection_ratio=300.0,
        target_safety=1.5, safety_band=(1.35, 1.85),
        standard_ref="EN 15372 / ГОСТ 16371 (столы бытовые и офисные)",
        keywords=("стол", "письменн", "рабоч", "компьютерн", "столешниц"),
        note="Опирание человека на передний край 400–600 Н и боковой толчок 150–250 Н в плоскости столешницы",
    ),
    "workbench": LoadPreset(
        key="workbench",
        title="Верстак мастерской",
        use_class="workshop_heavy",
        service_duration="long_term",
        static_force_n=3000.0, static_range_n=(2000.0, 4000.0), static_per_meter=False,
        local_force_n=1000.0, local_range_n=(800.0, 1200.0),
        racking_fraction=0.20, racking_force_n=400.0, racking_range_n=(300.0, 500.0),
        max_deflection_ratio=400.0,
        target_safety=1.5, safety_band=(1.35, 1.85),
        standard_ref="EN 15372 уровень L3 (тяжёлая эксплуатация в мастерской)",
        keywords=("верстак", "мастерск", "тиск", "строган", "станок"),
        note="Горизонтальное строгание/пиление 300–500 Н задаёт жёсткость каркаса на складывание",
    ),
    "stool_chair": LoadPreset(
        key="stool_chair",
        title="Табурет / скамья / стул",
        use_class="general_furniture",
        service_duration="medium_term",
        static_force_n=1200.0, static_range_n=(1100.0, 1300.0), static_per_meter=False,
        local_force_n=800.0, local_range_n=(700.0, 900.0),
        racking_fraction=0.25, racking_force_n=250.0, racking_range_n=(200.0, 300.0),
        max_deflection_ratio=250.0,
        target_safety=1.5, safety_band=(1.35, 1.85),
        standard_ref="EN 1728 / ГОСТ 19917 (мебель для сидения, вес человека × 1.3 динамики посадки)",
        keywords=("табурет", "скамь", "стул", "лавк", "сидень", "кресл"),
        note="Обязательна проверка устойчивости без отрыва ножек при смещении веса на край",
    ),
    "wall_bracket": LoadPreset(
        key="wall_bracket",
        title="Кронштейн / настенный держатель",
        use_class="precision_mount",
        service_duration="long_term",
        static_force_n=100.0, static_range_n=(50.0, 200.0), static_per_meter=False,
        local_force_n=50.0, local_range_n=(30.0, 80.0),
        racking_fraction=0.30, racking_force_n=45.0, racking_range_n=(30.0, 60.0),
        max_deflection_ratio=200.0,
        target_safety=1.5, safety_band=(1.35, 1.85),
        standard_ref="Инженерная оценка настенного крепления (вес предмета × 1.5 + рывок снятия)",
        keywords=("кронштейн", "держател", "настенн", "креплен", "подвес"),
        note="Учитывает рывок при снятии/постановке (+30…80 Н) и боковой задев рукой",
    ),
}


def preset_params(key: str, *, span_mm: float | None = None) -> dict[str, dict]:
    """Сформировать словарь параметров нагрузок для `params/base.yaml` с provenance='assumed'."""
    if key not in LOAD_PRESETS:
        raise ValueError(f"неизвестный пресет нагрузок {key!r}; есть: {sorted(LOAD_PRESETS)}")
    p = LOAD_PRESETS[key]
    scale = (span_mm / 1000.0) if (p.static_per_meter and span_mm and span_mm > 0) else 1.0
    static_val = round(p.static_force_n * scale, 2)
    static_lo = round(p.static_range_n[0] * scale, 2)
    static_hi = round(p.static_range_n[1] * scale, 2)
    return {
        "LOAD_SERVICE_N": {
            "value": static_val, "unit": "N", "provenance": "assumed",
            "range": [static_lo, static_hi],
            "reason": f"расчётная статическая эксплуатационная нагрузка ({p.title})",
            "source": p.standard_ref,
            "tags": ["load"],
        },
        "LOAD_ACCIDENTAL_N": {
            "value": p.local_force_n, "unit": "N", "provenance": "assumed",
            "range": [p.local_range_n[0], p.local_range_n[1]],
            "reason": f"случайное локальное опирание / рывок ({p.title})",
            "source": p.standard_ref,
            "tags": ["load"],
        },
        "LOAD_RACKING_N": {
            "value": p.racking_force_n, "unit": "N", "provenance": "assumed",
            "range": [p.racking_range_n[0], p.racking_range_n[1]],
            "reason": f"боковое усилие проверки на складывание рамы ({p.title})",
            "source": p.standard_ref,
            "tags": ["load"],
        },
        "TABLE_MU": {
            "value": 0.35, "unit": "", "provenance": "assumed",
            "range": [0.25, 0.50],
            "reason": "коэффициент трения дерева/фанеры по столу или полу",
            "source": "USDA Wood Handbook, трение сухой древесины по дереву/лаку",
            "tags": ["load"],
        },
    }


def suggest_preset(text: str) -> LoadPreset:
    """Подобрать ближайший типовой пресет по описанию изделия из промпта."""
    low = str(text).lower().replace("ё", "е")
    best: tuple[int, LoadPreset] | None = None
    for preset in LOAD_PRESETS.values():
        score = sum(len(kw) for kw in preset.keywords if kw in low)
        if score > 0 and (best is None or score > best[0]):
            best = (score, preset)
    return best[1] if best is not None else LOAD_PRESETS["desktop_shelf"]
