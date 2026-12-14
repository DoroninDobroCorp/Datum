"""Каталог материалов: свойства пластика с происхождением — параметрами проекта.

ОГОВОРКА ВЛАДЕЛЬЦА: это просто числа из интернета — страницы товаров, без
стандартов и условий испытаний, — и они могут быть неточны. Других нет,
поэтому используются эти; свой замер их перебивает (см. ниже). Оговорка
повторена в `ref` каждого параметра, чтобы её видел каждый, кто его читает.

ОТКУДА ЧИСЛА. Только со страниц производителя пластика, которым печатает
владелец (Elegoo, Centauri Carbon 2), снятых 2026-10-02 — адрес у каждого
материала. ЧЕГО У ELEGOO НЕТ: стандартов испытаний (ни ISO, ни ASTM),
условий печати образцов, модуля упругости при растяжении, температуры
стеклования, усадки. Образцы — печатные, по двум направлениям: X-Y (в
плоскости слоя) и Z (поперёк слоёв).

МОДУЛЬ УПРУГОСТИ — ДОПУЩЕНИЕ (решение владельца): модуль ПРИ ИЗГИБЕ Elegoo
вместо модуля при растяжении, которого Elegoo не даёт. Испытание другое,
поэтому `MAT_E` — assumed с диапазоном от образца Z минус его разброс до X-Y
плюс разброс, и `sweep_assumed`
покажет, решает ли он дело. Для сравнения: печатные образцы по ISO 527 у
Bambu Lab и Prusament — PLA 2.3…2.6 ГПа, PETG 1.5…2.8 ГПа.

ДОПУСТИМОЙ ДЕФОРМАЦИИ ЗДЕСЬ НЕТ (решение владельца): для печатных PLA и PETG
надёжного источника не нашлось — только блоги с разбросом в разы. Предел
деформации защёлки остаётся параметром проекта, угаданным, с диапазоном.

КАК ИСПОЛЬЗУЕТСЯ. Проект добавляет параметры `MAT_*` материала из
`datum.toml` (`printer.material`), если не объявил их сам: свой замер
перебивает каталог. Проверки с аргументом `modulus` или `density` берут их,
когда аргумент не задан.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

__all__ = [
    "Material",
    "CATALOG",
    "CAVEAT",
    "material_params",
    "describe",
    "WorkshopMaterial",
    "WORKSHOP_CATALOG",
    "AdhesiveMaterial",
    "ADHESIVE_CATALOG",
    "FASTENER_STEEL_F_UK_MPA",
    "resolve_workshop_material",
    "workshop_material_params",
    "adhesive_params",
    "k_mod_for_duration",
    "describe_workshop",
]

ACCESSED = "2026-10-02"
NO_STANDARD = "страница товара Elegoo, стандарт испытаний не указан"

#: Оговорка владельца — в каждом параметре и в отчёте.
CAVEAT = ("числа из интернета, могут быть неточны; других нет — берём эти, "
          "свой замер перебивает")


@dataclass(frozen=True)
class Material:
    name: str
    url: str
    density: float                         # г/см³
    tensile: tuple[float, float]           # МПа, X-Y / Z
    elongation: tuple[float, float]        # %, удлинение при разрыве, X-Y / Z
    flex_modulus: tuple[float, float] | None        # МПа, X-Y / Z
    flex_modulus_sd: tuple[float, float] | None     # МПа, разброс по Elegoo
    flex_strength: tuple[float, float] | None       # МПа, X-Y / Z
    hdt_c: float | None                    # °C при 0.45 МПа
    vicat_c: float | None                  # °C
    nozzle_c: tuple[float, float]
    bed_c: tuple[float, float]
    note: str = ""
    elongation_at_least: bool = False      # «>500 %» — дана только нижняя граница


CATALOG: dict[str, Material] = {
    "PLA": Material(
        "Elegoo PLA", "https://us.elegoo.com/products/pla-filament-1-75mm-colored-1kg",
        density=1.26, tensile=(38, 23), elongation=(10.5, 6.7),
        flex_modulus=(2993, 2633), flex_modulus_sd=(182, 165), flex_strength=(72, 45),
        hdt_c=57, vicat_c=62, nozzle_c=(190, 230), bed_c=(35, 65)),
    "PETG": Material(
        "Elegoo PETG Pro", "https://us.elegoo.com/products/petg-pro-filament-1-75mm-colored-1kg",
        density=1.27, tensile=(40, 25), elongation=(7.6, 5.8),
        flex_modulus=(2111, 1846), flex_modulus_sd=(119, 145), flex_strength=(70, 42),
        hdt_c=73, vicat_c=71, nozzle_c=(230, 260), bed_c=(65, 75),
        note="простого PETG без «Pro» на сайте Elegoo нет — данные PETG Pro"),
    "ABS": Material(
        "Elegoo ABS", "https://us.elegoo.com/products/abs-filament-1-75mm-colored-1kg",
        density=1.05, tensile=(35, 29), elongation=(7.2, 6.9),
        flex_modulus=(2484, 2133), flex_modulus_sd=(115, 105), flex_strength=(68, 53),
        hdt_c=85, vicat_c=86, nozzle_c=(240, 280), bed_c=(90, 100)),
    "ASA": Material(
        "Elegoo ASA", "https://us.elegoo.com/products/asa-filament-1-75mm-colored-1kg",
        density=1.09, tensile=(35, 30), elongation=(10.6, 9.4),
        flex_modulus=(2349, 2219), flex_modulus_sd=(102, 96), flex_strength=(65, 54),
        hdt_c=99, vicat_c=102, nozzle_c=(240, 270), bed_c=(90, 100)),
    "TPU": Material(
        "Elegoo TPU 95A", "https://us.elegoo.com/products/tpu-filament-1-75mm-colored-1kg",
        density=1.16, tensile=(16, 6), elongation=(500, 160),
        flex_modulus=None, flex_modulus_sd=None, flex_strength=None,
        hdt_c=None, vicat_c=None, nozzle_c=(220, 240), bed_c=(30, 45),
        elongation_at_least=True,
        note="модуля при изгибе Elegoo не даёт — MAT_E нет; удлинение — «больше»"),
}


def material_params(material: str) -> dict[str, dict]:
    """Параметры `MAT_*` материала — описаниями, как в params/base.yaml.

    Неизвестный материал — пусто: каталог не угадывает.
    """
    m = CATALOG.get(str(material).strip().upper())
    if m is None:
        return {}
    ref = f"{m.name}: {m.url} ({NO_STANDARD}; снято {ACCESSED}; {CAVEAT})"
    out: dict[str, dict] = {
        "MAT_DENSITY": {"value": m.density, "unit": "g/cm3", "provenance": "standard",
                        "ref": ref, "tags": ["material"]},
        "MAT_TENSILE_XY": {"value": m.tensile[0], "unit": "MPa", "provenance": "standard",
                           "ref": ref, "note": "прочность на растяжение, образец X-Y",
                           "tags": ["material"]},
        "MAT_TENSILE_Z": {"value": m.tensile[1], "unit": "MPa", "provenance": "standard",
                          "ref": ref, "note": "прочность на растяжение поперёк слоёв (Z)",
                          "tags": ["material"]},
        "MAT_ELONG_XY": {"value": m.elongation[0], "unit": "%", "provenance": "standard",
                         "ref": ref, "tags": ["material"],
                         "note": "удлинение при разрыве, X-Y"
                                 + (" — не меньше" if m.elongation_at_least else "")},
        "MAT_ELONG_Z": {"value": m.elongation[1], "unit": "%", "provenance": "standard",
                        "ref": ref, "tags": ["material"],
                        "note": "удлинение при разрыве, Z"
                                + (" — не меньше" if m.elongation_at_least else "")},
    }
    if m.flex_modulus is not None and m.flex_modulus_sd is not None:
        xy, z = m.flex_modulus
        sd_xy, sd_z = m.flex_modulus_sd
        out["MAT_E"] = {
            "value": xy, "unit": "MPa", "provenance": "assumed",
            "range": [round(z - sd_z, 6), round(xy + sd_xy, 6)], "tags": ["material"],
            "reason": (f"модуль ПРИ ИЗГИБЕ {m.name} ({xy:g}±{sd_xy:g} МПа X-Y, "
                       f"{z:g}±{sd_z:g} Z) вместо модуля при растяжении — его Elegoo не "
                       f"даёт (решение владельца); диапазон — от Z минус разброс до "
                       f"X-Y плюс разброс"),
            "source": ref}
    return out


def describe(material: str) -> str:
    """Строка для отчёта: что известно о пластике и откуда."""
    m = CATALOG.get(str(material).strip().upper())
    if m is None:
        return f"{material}: в каталоге материалов нет — свойства только из параметров проекта"
    parts = [f"{m.name}: плотность {m.density:g} г/см³",
             f"растяжение {m.tensile[0]:g}/{m.tensile[1]:g} МПа (X-Y/Z)"]
    if m.hdt_c is not None:
        parts.append(f"HDT {m.hdt_c:g} °C")
    parts.append(f"сопло {m.nozzle_c[0]:g}–{m.nozzle_c[1]:g} °C, стол "
                 f"{m.bed_c[0]:g}–{m.bed_c[1]:g} °C")
    return (", ".join(parts) + f" — {m.url}" + (f" ({m.note})" if m.note else "")
            + f". ВНИМАНИЕ: {CAVEAT}")


# ==============================================================================
# Каталог конструкционных материалов мастерской (древесина, листовые материалы,
# металлы) с ортотропными свойствами на уровне каждой детали (`Stock.material`).
# Источники: USDA Forest Products Laboratory Wood Handbook (FPL-GTR-282),
# EN 338, EN 1995-1-1 (Eurocode 5), CIRSOC 601, EN 1993-1-1, EN 1999-1-1.
# ==============================================================================

WOOD_REF = "USDA FPL-GTR-282 Wood Handbook; EN 338; EN 1995-1-1 (Eurocode 5, влажность 12 %)"
PLYWOOD_REF = "EN 12369-2; EN 1995-1-1 (Eurocode 5, класс эксплуатации 1 — сухое помещение)"
BOARD_REF = "EN 12369-1; EN 1995-1-1 (Eurocode 5, плитные материалы, влажность 12 %)"
STEEL_REF = "EN 1993-1-1 (Eurocode 3) / ГОСТ 27772 (Ст3 / S235)"
ALUMINUM_REF = "EN 1999-1-1 (Eurocode 9) / ГОСТ 4784 (АД31Т / 6060-T6)"

SplittingClass = Literal["low_split", "medium_split", "high_split", "must_predrill", "none"]

#: Номинальный предел прочности стали стандартных шурупов и винтов по EN 1995-1-1 §8.7, МПа.
FASTENER_STEEL_F_UK_MPA: dict[str, float] = {
    "screw": 600.0,       # закалённый шуруп по дереву (типично 600 МПа)
    "confirmate": 600.0,  # мебельный конфирмат
    "bolt": 400.0,        # болт класса прочности 4.6 (минимум; 8.8 задаётся явно)
    "nail": 600.0,        # строительный гвоздь
    "dowel": 30.0,        # берёзовый/буковый шкант (ориентир по срезу)
}


@dataclass(frozen=True)
class WorkshopMaterial:
    """Конструкционный материал мастерской с ортотропными и эксплуатационными свойствами."""

    code: str
    name: str
    kind: Literal["wood", "sheet_wood", "metal"]
    isotropic: bool
    aliases: tuple[str, ...]
    density: float                        # г/см³ (при 12 % влажности для дерева)
    density_range: tuple[float, float]
    E_L: float                            # МПа, модуль вдоль волокон / изгиба
    E_L_range: tuple[float, float]
    E_90: float                           # МПа, модуль поперёк волокон
    G: float                              # МПа, модуль сдвига (вдоль/в плоскости)
    nu_LT: float                          # коэффициент Пуассона
    f_m: float                            # МПа, прочность на изгиб f_m,k (или текучесть f_y для металла)
    f_c0: float                           # МПа, сжатие вдоль волокон f_c,0,k
    f_t0: float                           # МПа, растяжение вдоль волокон f_t,0,k
    f_c90: float                          # МПа, смятие поперёк волокон f_c,90,k
    f_t90: float                          # МПа, отрыв поперёк волокон f_t,90,k
    f_v: float                            # МПа, сдвиг f_v,k
    k_def: float                          # ползучесть по Eurocode 5 (класс 1 — сухое помещение)
    k_mod_long: float                     # длительная нагрузка (постоянная мебель)
    k_mod_medium: float                   # среднесрочная
    k_mod_short: float                    # кратковременная (опирание рукой)
    k_mod_inst: float                     # мгновенная (удар/рывок)
    splitting_class: SplittingClass
    ref: str
    G_r: float | None = None              # МПа, межслойный сдвиг (rolling shear) для фанеры/плит
    f_vr: float | None = None             # МПа, прочность на межслойный сдвиг
    note: str = ""


@dataclass(frozen=True)
class AdhesiveMaterial:
    """Клей для столярных и гибридных соединений."""

    code: str
    name: str
    shear_strength_mpa: float
    peel_strength_mpa: float
    coverage_g_m2: float
    ref: str
    note: str = ""


ADHESIVE_CATALOG: dict[str, AdhesiveMaterial] = {
    "PVA_D3": AdhesiveMaterial(
        "PVA_D3", "Клей ПВА D3 (дисперсионный столярный)",
        shear_strength_mpa=8.0, peel_strength_mpa=2.2, coverage_g_m2=180.0,
        ref="EN 204 класс D3; реальный шов лимитируется отрывом древесины f_t,90",
    ),
    "PU": AdhesiveMaterial(
        "PU", "Полиуретановый клей D4 (PUR)",
        shear_strength_mpa=9.5, peel_strength_mpa=2.8, coverage_g_m2=200.0,
        ref="EN 204 класс D4; заполняет микрозазоры, влагостойкий",
    ),
    "EPOXY": AdhesiveMaterial(
        "EPOXY", "Эпоксидный конструкционный клей",
        shear_strength_mpa=14.0, peel_strength_mpa=4.5, coverage_g_m2=220.0,
        ref="Двухкомпонентная эпоксидная смола для дерева и металла",
    ),
    "CA": AdhesiveMaterial(
        "CA", "Цианоакрилатный клей",
        shear_strength_mpa=10.0, peel_strength_mpa=1.2, coverage_g_m2=80.0,
        ref="Хрупкий на отрыв; только для малых площадок и фиксации",
    ),
}


WORKSHOP_CATALOG: dict[str, WorkshopMaterial] = {
    "PINE_COMMON": WorkshopMaterial(
        code="PINE_COMMON",
        name="Сосна обыкновенная",
        kind="wood",
        isotropic=False,
        aliases=("Сосна", "Сосна обыкновенная", "Мягкая сосна", "Pino común", "Pino comun",
                 "Pino Elliotis", "Pine", "Common Pine", "PINE_COMMON"),
        density=0.44, density_range=(0.40, 0.48),
        E_L=9000.0, E_L_range=(8000.0, 10000.0),
        E_90=320.0, G=560.0, nu_LT=0.38,
        f_m=18.0, f_c0=18.0, f_t0=11.0, f_c90=2.1, f_t90=0.35, f_v=3.4,
        k_def=0.60, k_mod_long=0.70, k_mod_medium=0.80, k_mod_short=0.90, k_mod_inst=1.10,
        splitting_class="low_split",
        ref=WOOD_REF,
        note="Мягкая, податливая; слабее держит резьбу на вырыв, прощает мелкие шурупы вдали от торца",
    ),
    "OREGON_PINE": WorkshopMaterial(
        code="OREGON_PINE",
        name="Орегонская сосна (дугласия)",
        kind="wood",
        isotropic=False,
        aliases=("Орегон", "Орегонская сосна", "Дугласия", "Oregon Pine", "Pino Oregón",
                 "Pino Oregon", "Douglas Fir", "OREGON_PINE"),
        density=0.53, density_range=(0.50, 0.57),
        E_L=13500.0, E_L_range=(12500.0, 14800.0),
        E_90=450.0, G=780.0, nu_LT=0.37,
        f_m=28.0, f_c0=25.0, f_t0=17.0, f_c90=3.1, f_t90=0.45, f_v=4.0,
        k_def=0.60, k_mod_long=0.70, k_mod_medium=0.80, k_mod_short=0.90, k_mod_inst=1.10,
        splitting_class="high_split",
        ref=f"{WOOD_REF}; CIRSOC 601 (Pino Oregón / Douglas Fir)",
        note="На ~40–50 % жёстче и прочнее обычной сосны, но склонна к раскалыванию у торца без сверла",
    ),
    "SPRUCE": WorkshopMaterial(
        code="SPRUCE",
        name="Ель",
        kind="wood",
        isotropic=False,
        aliases=("Ель", "Picea", "Spruce", "SPRUCE"),
        density=0.41, density_range=(0.38, 0.45),
        E_L=9500.0, E_L_range=(8500.0, 10500.0),
        E_90=300.0, G=590.0, nu_LT=0.38,
        f_m=16.0, f_c0=17.0, f_t0=10.0, f_c90=1.9, f_t90=0.30, f_v=3.2,
        k_def=0.60, k_mod_long=0.70, k_mod_medium=0.80, k_mod_short=0.90, k_mod_inst=1.10,
        splitting_class="low_split",
        ref=WOOD_REF,
        note="Лёгкая и упругая, но слабое удержание крепежа",
    ),
    "LARCH": WorkshopMaterial(
        code="LARCH",
        name="Лиственница",
        kind="wood",
        isotropic=False,
        aliases=("Лиственница", "Larch", "LARCH"),
        density=0.62, density_range=(0.57, 0.67),
        E_L=13800.0, E_L_range=(12500.0, 15000.0),
        E_90=480.0, G=820.0, nu_LT=0.36,
        f_m=30.0, f_c0=27.0, f_t0=18.0, f_c90=3.8, f_t90=0.45, f_v=4.2,
        k_def=0.60, k_mod_long=0.70, k_mod_medium=0.80, k_mod_short=0.90, k_mod_inst=1.10,
        splitting_class="high_split",
        ref=WOOD_REF,
        note="Высокая плотность и стойкость, сильно колется у кромок без засверливания",
    ),
    "BIRCH": WorkshopMaterial(
        code="BIRCH",
        name="Берёза",
        kind="wood",
        isotropic=False,
        aliases=("Берёза", "Береза", "Birch", "BIRCH"),
        density=0.64, density_range=(0.60, 0.68),
        E_L=13900.0, E_L_range=(12800.0, 15000.0),
        E_90=620.0, G=880.0, nu_LT=0.40,
        f_m=34.0, f_c0=28.0, f_t0=21.0, f_c90=4.5, f_t90=0.60, f_v=4.5,
        k_def=0.60, k_mod_long=0.70, k_mod_medium=0.80, k_mod_short=0.90, k_mod_inst=1.10,
        splitting_class="medium_split",
        ref=WOOD_REF,
        note="Отлично держит клей и шканты",
    ),
    "OAK": WorkshopMaterial(
        code="OAK",
        name="Дуб",
        kind="wood",
        isotropic=False,
        aliases=("Дуб", "Roble", "Oak", "OAK"),
        density=0.69, density_range=(0.65, 0.75),
        E_L=13000.0, E_L_range=(11800.0, 14200.0),
        E_90=860.0, G=960.0, nu_LT=0.37,
        f_m=36.0, f_c0=30.0, f_t0=22.0, f_c90=6.2, f_t90=0.65, f_v=5.0,
        k_def=0.60, k_mod_long=0.70, k_mod_medium=0.80, k_mod_short=0.90, k_mod_inst=1.10,
        splitting_class="must_predrill",
        ref=WOOD_REF,
        note="Очень высокое сопротивление смятию и вырыву; обязательно направляющее сверление под шурупы",
    ),
    "BEECH": WorkshopMaterial(
        code="BEECH",
        name="Бук",
        kind="wood",
        isotropic=False,
        aliases=("Бук", "Beech", "BEECH"),
        density=0.71, density_range=(0.67, 0.75),
        E_L=14500.0, E_L_range=(13500.0, 15800.0),
        E_90=950.0, G=1020.0, nu_LT=0.40,
        f_m=38.0, f_c0=31.0, f_t0=23.0, f_c90=6.5, f_t90=0.70, f_v=5.2,
        k_def=0.60, k_mod_long=0.70, k_mod_medium=0.80, k_mod_short=0.90, k_mod_inst=1.10,
        splitting_class="must_predrill",
        ref=WOOD_REF,
        note="Высокая твёрдость, требует засверливания, чувствителен к влажности",
    ),
    "EUCALYPTUS_GRANDIS": WorkshopMaterial(
        code="EUCALYPTUS_GRANDIS",
        name="Эвкалипт (Eucalyptus Grandis)",
        kind="wood",
        isotropic=False,
        aliases=("Эвкалипт", "Eucalipto Grandis", "Eucalyptus Grandis", "Eucalyptus",
                 "EUCALYPTUS_GRANDIS"),
        density=0.55, density_range=(0.48, 0.62),
        E_L=12800.0, E_L_range=(11500.0, 14000.0),
        E_90=510.0, G=760.0, nu_LT=0.38,
        f_m=27.0, f_c0=24.0, f_t0=16.5, f_c90=3.4, f_t90=0.45, f_v=4.0,
        k_def=0.60, k_mod_long=0.70, k_mod_medium=0.80, k_mod_short=0.90, k_mod_inst=1.10,
        splitting_class="high_split",
        ref=f"{WOOD_REF}; CIRSOC 601 (Eucalyptus Grandis)",
        note="Прочный мебельный массив, склонен к торцевым трещинам",
    ),
    "BIRCH_PLYWOOD": WorkshopMaterial(
        code="BIRCH_PLYWOOD",
        name="Берёзовая фанера",
        kind="sheet_wood",
        isotropic=False,
        aliases=("Берёзовая фанера", "Березовая фанера", "Фанера ФК", "Фанера ФСФ", "Фанера",
                 "Birch Plywood", "BIRCH_PLYWOOD"),
        density=0.68, density_range=(0.64, 0.72),
        E_L=8800.0, E_L_range=(7800.0, 9600.0),
        E_90=6600.0, G=600.0, G_r=180.0, nu_LT=0.25,
        f_m=30.0, f_c0=26.0, f_t0=22.0, f_c90=5.0, f_t90=1.0, f_v=5.5, f_vr=1.8,
        k_def=0.80, k_mod_long=0.70, k_mod_medium=0.80, k_mod_short=0.90, k_mod_inst=1.10,
        splitting_class="medium_split",
        ref=PLYWOOD_REF,
        note="Слабое место — вкручивание шурупа в торец листа (расслаивает шпон) и межслойный сдвиг",
    ),
    "PINE_PLYWOOD": WorkshopMaterial(
        code="PINE_PLYWOOD",
        name="Хвойная фанера",
        kind="sheet_wood",
        isotropic=False,
        aliases=("Хвойная фанера", "Сосновая фанера", "Pine Plywood", "PINE_PLYWOOD"),
        density=0.50, density_range=(0.46, 0.54),
        E_L=6400.0, E_L_range=(5500.0, 7200.0),
        E_90=4400.0, G=420.0, G_r=120.0, nu_LT=0.25,
        f_m=19.0, f_c0=17.0, f_t0=14.0, f_c90=3.0, f_t90=0.70, f_v=3.8, f_vr=1.2,
        k_def=0.80, k_mod_long=0.70, k_mod_medium=0.80, k_mod_short=0.90, k_mod_inst=1.10,
        splitting_class="medium_split",
        ref=PLYWOOD_REF,
        note="На ~30 % мягче и слабее берёзовой фанеры",
    ),
    "MDF": WorkshopMaterial(
        code="MDF",
        name="МДФ",
        kind="sheet_wood",
        isotropic=False,
        aliases=("МДФ", "MDF"),
        density=0.72, density_range=(0.68, 0.76),
        E_L=3200.0, E_L_range=(2800.0, 3600.0),
        E_90=3200.0, G=1100.0, G_r=140.0, nu_LT=0.25,
        f_m=20.0, f_c0=16.0, f_t0=11.0, f_c90=4.0, f_t90=0.55, f_v=4.0, f_vr=0.9,
        k_def=2.0, k_mod_long=0.50, k_mod_medium=0.65, k_mod_short=0.85, k_mod_inst=1.10,
        splitting_class="must_predrill",
        ref=BOARD_REF,
        note="Высокая ползучесть (k_def=2.0); в торец нужны конфирматы/шканты с засверливанием",
    ),
    "CHIPBOARD_LDSP": WorkshopMaterial(
        code="CHIPBOARD_LDSP",
        name="ЛДСП / ДСП",
        kind="sheet_wood",
        isotropic=False,
        aliases=("ЛДСП", "ДСП", "Chipboard", "Particleboard", "CHIPBOARD_LDSP"),
        density=0.66, density_range=(0.62, 0.70),
        E_L=2400.0, E_L_range=(2000.0, 2800.0),
        E_90=2400.0, G=850.0, G_r=100.0, nu_LT=0.25,
        f_m=11.0, f_c0=10.0, f_t0=6.5, f_c90=3.0, f_t90=0.35, f_v=2.5, f_vr=0.6,
        k_def=2.0, k_mod_long=0.50, k_mod_medium=0.65, k_mod_short=0.85, k_mod_inst=1.10,
        splitting_class="must_predrill",
        ref=BOARD_REF,
        note="Низкая прочность вырыва в торец и высокая ползучесть; требует конфирматов/шкантов",
    ),
    "STEEL_S235": WorkshopMaterial(
        code="STEEL_S235",
        name="Сталь конструкционная Ст3 / S235",
        kind="metal",
        isotropic=True,
        aliases=("Сталь", "Ст3", "Сталь Ст3", "Steel", "S235", "STEEL_S235"),
        density=7.85, density_range=(7.80, 7.90),
        E_L=205000.0, E_L_range=(200000.0, 210000.0),
        E_90=205000.0, G=78850.0, nu_LT=0.30,
        f_m=235.0, f_c0=235.0, f_t0=235.0, f_c90=235.0, f_t90=235.0, f_v=135.0,
        k_def=0.0, k_mod_long=1.0, k_mod_medium=1.0, k_mod_short=1.0, k_mod_inst=1.0,
        splitting_class="none",
        ref=STEEL_REF,
        note="Изотропная конструкционная сталь; допустим более узкий коридор запаса 1.25…1.65×",
    ),
    "ALUMINUM_6060_T6": WorkshopMaterial(
        code="ALUMINUM_6060_T6",
        name="Алюминий АД31Т / 6060-T6",
        kind="metal",
        isotropic=True,
        aliases=("Алюминий", "АД31", "АД31Т", "Aluminum", "Aluminium", "6060", "6060-T6",
                 "ALUMINUM_6060_T6"),
        density=2.70, density_range=(2.68, 2.72),
        E_L=69000.0, E_L_range=(68000.0, 71000.0),
        E_90=69000.0, G=25940.0, nu_LT=0.33,
        f_m=160.0, f_c0=160.0, f_t0=160.0, f_c90=160.0, f_t90=160.0, f_v=92.0,
        k_def=0.0, k_mod_long=1.0, k_mod_medium=1.0, k_mod_short=1.0, k_mod_inst=1.0,
        splitting_class="none",
        ref=ALUMINUM_REF,
        note="Изотропный алюминиевый сплав для профилей; допустим коридор запаса 1.25…1.65×",
    ),
}


def _norm_mat_key(text: str) -> str:
    return " ".join(str(text).strip().lower().replace("ё", "е").split())


_WORKSHOP_ALIAS_INDEX: dict[str, str] = {}
for _code, _wm in WORKSHOP_CATALOG.items():
    _WORKSHOP_ALIAS_INDEX[_norm_mat_key(_code)] = _code
    _WORKSHOP_ALIAS_INDEX[_norm_mat_key(_wm.name)] = _code
    for _alias in _wm.aliases:
        _WORKSHOP_ALIAS_INDEX[_norm_mat_key(_alias)] = _code


def resolve_workshop_material(material: str) -> WorkshopMaterial | None:
    """Найти конструкционный материал по коду или синониму из `Stock.material`."""
    key = _norm_mat_key(material)
    if not key:
        return None
    code = _WORKSHOP_ALIAS_INDEX.get(key)
    if code is not None:
        return WORKSHOP_CATALOG[code]
    # Допускаем уточнения вида «Орегонская сосна камерной сушки» — выбираем самый длинный точный префикс/подстроку.
    matches = [(_len, c) for alias, c in _WORKSHOP_ALIAS_INDEX.items()
               if len(alias) >= 3 and alias in key and (_len := len(alias))]
    if matches:
        matches.sort(reverse=True)
        top_len = matches[0][0]
        top_codes = {c for ln, c in matches if ln == top_len}
        if len(top_codes) == 1:
            return WORKSHOP_CATALOG[next(iter(top_codes))]
    return None


def k_mod_for_duration(mat: WorkshopMaterial, service_duration: str = "long_term") -> float:
    """Коэффициент длительности нагрузки k_mod по Eurocode 5 для указанной породы."""
    mapping = {
        "instantaneous": mat.k_mod_inst,
        "short_term": mat.k_mod_short,
        "medium_term": mat.k_mod_medium,
        "long_term": mat.k_mod_long,
    }
    if service_duration not in mapping:
        raise ValueError(
            f"неизвестная длительность нагрузки {service_duration!r}; "
            f"допустимы: {', '.join(mapping)}")
    return mapping[service_duration]


def workshop_material_params(material: str) -> dict[str, dict]:
    """Параметры `MAT_<CODE>_*` породы/материала для реестра проекта (без скрытых констант)."""
    m = resolve_workshop_material(material)
    if m is None:
        return {}
    prefix = f"MAT_{m.code}_"
    ref = m.ref
    tags = ["material", "workshop"]
    out: dict[str, dict] = {
        f"{prefix}DENSITY": {
            "value": m.density, "unit": "g/cm3", "provenance": "assumed",
            "range": [m.density_range[0], m.density_range[1]],
            "reason": f"плотность {m.name} при 12 % влажности (разброс природной породы)",
            "source": ref, "tags": tags,
        },
        f"{prefix}E_L": {
            "value": m.E_L, "unit": "MPa", "provenance": "assumed",
            "range": [m.E_L_range[0], m.E_L_range[1]],
            "reason": f"модуль упругости вдоль волокон/изгиба {m.name} (разброс породы)",
            "source": ref, "tags": tags,
        },
        f"{prefix}E_90": {
            "value": m.E_90, "unit": "MPa", "provenance": "standard",
            "ref": ref, "note": f"модуль поперёк волокон ({m.name})", "tags": tags,
        },
        f"{prefix}G": {
            "value": m.G, "unit": "MPa", "provenance": "standard",
            "ref": ref, "note": f"модуль сдвига ({m.name})", "tags": tags,
        },
        f"{prefix}NU": {
            "value": m.nu_LT, "unit": "", "provenance": "standard",
            "ref": ref, "note": f"коэффициент Пуассона ({m.name})", "tags": tags,
        },
        f"{prefix}F_M": {
            "value": m.f_m, "unit": "MPa", "provenance": "standard",
            "ref": ref, "note": f"характеристическая прочность на изгиб f_m,k ({m.name})", "tags": tags,
        },
        f"{prefix}F_C0": {
            "value": m.f_c0, "unit": "MPa", "provenance": "standard",
            "ref": ref, "note": f"сжатие вдоль волокон f_c,0,k ({m.name})", "tags": tags,
        },
        f"{prefix}F_T0": {
            "value": m.f_t0, "unit": "MPa", "provenance": "standard",
            "ref": ref, "note": f"растяжение вдоль волокон f_t,0,k ({m.name})", "tags": tags,
        },
        f"{prefix}F_C90": {
            "value": m.f_c90, "unit": "MPa", "provenance": "standard",
            "ref": ref, "note": f"смятие поперёк волокон f_c,90,k ({m.name})", "tags": tags,
        },
        f"{prefix}F_T90": {
            "value": m.f_t90, "unit": "MPa", "provenance": "standard",
            "ref": ref, "note": f"отрыв поперёк волокон f_t,90,k ({m.name})", "tags": tags,
        },
        f"{prefix}F_V": {
            "value": m.f_v, "unit": "MPa", "provenance": "standard",
            "ref": ref, "note": f"сдвиг f_v,k ({m.name})", "tags": tags,
        },
        f"{prefix}K_DEF": {
            "value": m.k_def, "unit": "", "provenance": "standard",
            "ref": ref, "note": f"коэффициент ползучести k_def ({m.name})", "tags": tags,
        },
        f"{prefix}K_MOD_LONG": {
            "value": m.k_mod_long, "unit": "", "provenance": "standard",
            "ref": ref, "note": f"k_mod для длительной нагрузки ({m.name})", "tags": tags,
        },
        f"{prefix}K_MOD_SHORT": {
            "value": m.k_mod_short, "unit": "", "provenance": "standard",
            "ref": ref, "note": f"k_mod для кратковременной нагрузки ({m.name})", "tags": tags,
        },
    }
    if m.G_r is not None:
        out[f"{prefix}G_R"] = {
            "value": m.G_r, "unit": "MPa", "provenance": "standard",
            "ref": ref, "note": f"модуль межслойного сдвига G_r ({m.name})", "tags": tags,
        }
    if m.f_vr is not None:
        out[f"{prefix}F_VR"] = {
            "value": m.f_vr, "unit": "MPa", "provenance": "standard",
            "ref": ref, "note": f"прочность межслойного сдвига f_vr ({m.name})", "tags": tags,
        }
    return out


def adhesive_params(code: str) -> dict[str, dict]:
    """Параметры клея `MAT_GLUE_<CODE>_*` для реестра проекта."""
    a = ADHESIVE_CATALOG.get(str(code).strip().upper())
    if a is None:
        return {}
    prefix = f"MAT_GLUE_{a.code}_"
    tags = ["material", "workshop", "adhesive"]
    return {
        f"{prefix}SHEAR": {
            "value": a.shear_strength_mpa, "unit": "MPa", "provenance": "standard",
            "ref": a.ref, "note": f"прочность клея на сдвиг ({a.name})", "tags": tags,
        },
        f"{prefix}PEEL": {
            "value": a.peel_strength_mpa, "unit": "MPa", "provenance": "standard",
            "ref": a.ref, "note": f"прочность клея на отрыв ({a.name})", "tags": tags,
        },
    }


def describe_workshop(material: str) -> str:
    """Строка для отчёта по породе/материалу мастерской."""
    m = resolve_workshop_material(material)
    if m is None:
        return f"{material}: в каталоге материалов мастерской нет — свойства только из параметров проекта"
    parts = [
        f"{m.name} [{m.code}]",
        f"плотность {m.density:g} г/см³",
        f"E_L {m.E_L:g} МПа",
        f"E_90 {m.E_90:g} МПа",
        f"f_m {m.f_m:g} МПа",
        f"k_def {m.k_def:g}",
        f"раскалываемость {m.splitting_class}",
    ]
    return ", ".join(parts) + f" — {m.ref}" + (f" ({m.note})" if m.note else "")
