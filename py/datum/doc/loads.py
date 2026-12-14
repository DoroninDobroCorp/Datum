"""Декларативная модель расчётных случаев нагружения (`loads.yaml`).

Файл описывает реальные эксплуатационные и случайные нагрузки изделия, опоры
и целевой коридор запаса прочности (`target_safety_factor = 1.5`, рабочий
коридор `[1.35, 1.85]`), чтобы расчёты и оптимизация сечений не перетяжеляли
конструкцию и не пропускали боковое складывание (racking).
"""

from __future__ import annotations

import difflib
import math
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

from datum.doc.expr import ExpressionError, evaluate, referenced_names

__all__ = [
    "USE_CLASSES",
    "SERVICE_DURATIONS",
    "CASE_KINDS",
    "LOAD_DISTRIBUTIONS",
    "FACES",
    "SUPPORT_CONDITIONS",
    "LoadsError",
    "LoadEntry",
    "LoadCase",
    "SupportSpec",
    "Loads",
    "direction_vector",
]

USE_CLASSES = ("light_domestic", "general_furniture", "workshop_heavy", "precision_mount")
SERVICE_DURATIONS = ("instantaneous", "short_term", "medium_term", "long_term")
CASE_KINDS = ("service", "accidental", "assembly")
LOAD_DISTRIBUTIONS = ("uniform", "patch", "point", "body_gravity")
FACES = ("x_min", "x_max", "y_min", "y_max", "z_min", "z_max")
SUPPORT_CONDITIONS = ("fixed", "pinned", "resting_friction")

_DIR_MAP: dict[str, tuple[float, float, float]] = {
    "+X": (1.0, 0.0, 0.0),
    "-X": (-1.0, 0.0, 0.0),
    "+Y": (0.0, 1.0, 0.0),
    "-Y": (0.0, -1.0, 0.0),
    "+Z": (0.0, 0.0, 1.0),
    "-Z": (0.0, 0.0, -1.0),
}

_TOP_KEYS = frozenset({
    "use_class", "service_duration", "target_safety_factor",
    "safety_factor_band", "max_deflection_ratio", "cases", "supports",
    "sizing_lock", "notes",
})
_CASE_KEYS = frozenset({"id", "title", "kind", "required_safety", "service_duration", "loads"})
_LOAD_KEYS = frozenset({"target", "face", "region", "point", "distribution", "force_n", "direction"})
_SUPPORT_KEYS = frozenset({"targets", "face", "condition", "friction"})

_PARAM_REF_RE = re.compile(r"^\$\{\s*params\.([^\W\d]\w*)\s*\}$", re.UNICODE)
_EXPR_REF_RE = re.compile(r"^\$\{\s*expr\s*:\s*(.+?)\s*\}$")


class LoadsError(RuntimeError):
    """Испорченный или противоречивый файл loads.yaml."""


@dataclass(frozen=True, slots=True)
class LoadEntry:
    """Одна приложенная нагрузка внутри расчётного случая."""

    target: str                                     # имя детали (без @)
    distribution: str = "uniform"                   # uniform | patch | point | body_gravity
    force_n: float | str = 0.0                      # сила, Н (или ссылка/формула)
    direction: str | tuple[float, float, float] = "-Z"
    face: str | None = None                         # z_max | z_min | x_max | ...
    region: tuple[float, float, float, float, float, float] | None = None
    point: tuple[float, float, float] | None = None


@dataclass(frozen=True, slots=True)
class LoadCase:
    """Один расчётный случай нагружения (эксплуатация, случайный толчок, сборка)."""

    id: str
    title: str
    kind: str = "service"                           # service | accidental | assembly
    required_safety: float = 1.5
    service_duration: str | None = None             # переопределение длительности для случая
    loads: tuple[LoadEntry, ...] = ()


@dataclass(frozen=True, slots=True)
class SupportSpec:
    """Граничное условие опоры конструкции."""

    targets: tuple[str, ...]                        # имена деталей (без @)
    face: str = "z_min"
    condition: str = "resting_friction"             # fixed | pinned | resting_friction
    friction: float | str | None = None             # коэффициент трения mu


@dataclass(frozen=True, slots=True)
class Loads:
    """Полное описание нагружения, опор и целевого запаса изделия."""

    use_class: str = "light_domestic"
    service_duration: str = "long_term"
    target_safety_factor: float = 1.5
    safety_factor_band: tuple[float, float] = (1.35, 1.85)
    max_deflection_ratio: float = 250.0
    cases: tuple[LoadCase, ...] = ()
    supports: tuple[SupportSpec, ...] = ()
    sizing_lock: dict[str, str] = field(default_factory=dict)
    notes: str = ""

    @staticmethod
    def load(path: Path) -> "Loads":
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as e:
            raise LoadsError(f"{path.name}: YAML не разобран: {e}") from e
        if not isinstance(raw, dict):
            raise LoadsError(f"{path.name}: ожидался словарь с cases/supports")
        return Loads.from_dict(raw, where=path.name)

    @staticmethod
    def from_dict(raw: dict[str, Any], *, where: str = "loads.yaml") -> "Loads":
        unknown = sorted(set(raw) - _TOP_KEYS)
        if unknown:
            raise LoadsError(
                f"{where}: непонятные ключи {unknown}; известны {', '.join(sorted(_TOP_KEYS))}"
                + _similar(unknown, _TOP_KEYS)
            )

        use_class = str(raw.get("use_class", "light_domestic")).strip()
        if use_class not in USE_CLASSES:
            raise LoadsError(
                f"{where}: use_class={use_class!r}; допустимы: {', '.join(USE_CLASSES)}"
                + _similar([use_class], USE_CLASSES)
            )

        duration = str(raw.get("service_duration", "long_term")).strip()
        if duration not in SERVICE_DURATIONS:
            raise LoadsError(
                f"{where}: service_duration={duration!r}; допустимы: {', '.join(SERVICE_DURATIONS)}"
                + _similar([duration], SERVICE_DURATIONS)
            )

        target_sf = _pos_float(raw.get("target_safety_factor", 1.5), "target_safety_factor", where)
        if target_sf < 1.0:
            raise LoadsError(f"{where}: target_safety_factor должен быть >= 1.0, получено {target_sf}")

        band_raw = raw.get("safety_factor_band", [round(max(1.05, target_sf * 0.9), 3),
                                                  round(target_sf * 1.2333, 3)])
        if (not isinstance(band_raw, (list, tuple)) or len(band_raw) != 2):
            raise LoadsError(f"{where}: safety_factor_band — пара чисел [мин, макс]")
        band_lo = _pos_float(band_raw[0], "safety_factor_band[0]", where)
        band_hi = _pos_float(band_raw[1], "safety_factor_band[1]", where)
        if band_lo < 1.0 or band_hi <= band_lo:
            raise LoadsError(
                f"{where}: safety_factor_band=[{band_lo}, {band_hi}] — нужно 1.0 <= мин < макс"
            )

        defl = _pos_float(raw.get("max_deflection_ratio", 250.0), "max_deflection_ratio", where)

        cases_raw = raw.get("cases", [])
        if not isinstance(cases_raw, list):
            raise LoadsError(f"{where}: cases должен быть списком расчётных случаев")
        seen_ids: set[str] = set()
        cases: list[LoadCase] = []
        for idx, c in enumerate(cases_raw):
            lc = _parse_case(c, idx, target_sf, where)
            if lc.id in seen_ids:
                raise LoadsError(f"{where}: дублирующийся id случая нагружения {lc.id!r}")
            seen_ids.add(lc.id)
            cases.append(lc)

        supports_raw = raw.get("supports", [])
        if not isinstance(supports_raw, list):
            raise LoadsError(f"{where}: supports должен быть списком опор")
        supports = tuple(_parse_support(s, idx, where) for idx, s in enumerate(supports_raw))

        lock_raw = raw.get("sizing_lock", {}) or {}
        if not isinstance(lock_raw, dict) or not all(
            isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()
            for k, v in lock_raw.items()
        ):
            raise LoadsError(f"{where}: sizing_lock — словарь «имя детали: обоснование фиксации»")
        sizing_lock = {k.strip().lstrip("@"): v.strip() for k, v in lock_raw.items()}

        notes = str(raw.get("notes", "")).strip()
        return Loads(
            use_class=use_class,
            service_duration=duration,
            target_safety_factor=target_sf,
            safety_factor_band=(band_lo, band_hi),
            max_deflection_ratio=defl,
            cases=tuple(cases),
            supports=supports,
            sizing_lock=sizing_lock,
            notes=notes,
        )

    def referenced_params(self) -> set[str]:
        """Все имена параметров из `${params.…}` и `${expr: …}` в loads.yaml."""
        refs: set[str] = set()
        for case in self.cases:
            for entry in case.loads:
                refs |= _expr_params(entry.force_n)
        for sup in self.supports:
            refs |= _expr_params(sup.friction)
        return refs

    def validate_parts(self, known_parts: set[str] | list[str], *, where: str = "loads.yaml") -> None:
        """Проверить, что все упоминаемые детали есть в проекте."""
        known = set(known_parts)
        for case in self.cases:
            for entry in case.loads:
                if entry.target not in known:
                    raise LoadsError(
                        f"{where}: случай {case.id!r}: нет детали {entry.target!r}; "
                        f"есть: {sorted(known)}" + _similar([entry.target], known)
                    )
        for sup in self.supports:
            for t in sup.targets:
                if t not in known:
                    raise LoadsError(
                        f"{where}: опора: нет детали {t!r}; есть: {sorted(known)}"
                        + _similar([t], known)
                    )
        for locked in self.sizing_lock:
            if locked not in known:
                raise LoadsError(
                    f"{where}: sizing_lock: нет детали {locked!r}; есть: {sorted(known)}"
                    + _similar([locked], known)
                )

    def resolve(self, values: dict[str, float]) -> "Loads":
        """Подставить значения параметров во все силы и коэффициенты трения."""
        new_cases = []
        for case in self.cases:
            new_entries = []
            for entry in case.loads:
                f_val = _eval_expr(entry.force_n, values, f"{case.id}.{entry.target}.force_n")
                if f_val < 0:
                    raise LoadsError(
                        f"loads.yaml: {case.id}.{entry.target}.force_n = {f_val} < 0; "
                        f"знак направления задаётся через direction"
                    )
                new_entries.append(replace(entry, force_n=f_val))
            new_cases.append(replace(case, loads=tuple(new_entries)))

        new_supports = []
        for idx, sup in enumerate(self.supports):
            mu = (
                _eval_expr(sup.friction, values, f"supports[{idx}].friction")
                if sup.friction is not None
                else None
            )
            if mu is not None and mu < 0:
                raise LoadsError(f"loads.yaml: supports[{idx}].friction = {mu} < 0")
            new_supports.append(replace(sup, friction=mu))

        return replace(self, cases=tuple(new_cases), supports=tuple(new_supports))


def direction_vector(direction: str | tuple[float, float, float]) -> tuple[float, float, float]:
    """Единичный вектор направления силы."""
    if isinstance(direction, str):
        k = direction.strip().upper()
        if k not in _DIR_MAP:
            raise ValueError(f"неизвестное направление {direction!r}")
        return _DIR_MAP[k]
    vx, vy, vz = float(direction[0]), float(direction[1]), float(direction[2])
    norm = math.sqrt(vx * vx + vy * vy + vz * vz)
    if norm <= 1e-12:
        raise ValueError("направление силы не может быть нулевым вектором")
    return (vx / norm, vy / norm, vz / norm)


def _similar(names: list[str], known) -> str:
    tips = []
    for n in names:
        close = difflib.get_close_matches(n, list(known), n=1, cutoff=0.6)
        if close:
            tips.append(f"{n!r} → {close[0]!r}")
    return f" (может быть, {', '.join(tips)}?)" if tips else ""


def _pos_float(value: Any, field_name: str, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LoadsError(f"{where}: {field_name} должно быть числом, получено {value!r}")
    f = float(value)
    if not math.isfinite(f) or f <= 0:
        raise LoadsError(f"{where}: {field_name} должно быть положительным конечным числом, получено {value!r}")
    return f


def _validate_num_or_expr(value: Any, field_name: str, where: str, *, allow_zero: bool = True) -> float | str:
    if isinstance(value, str):
        s = value.strip()
        if _PARAM_REF_RE.match(s):
            return s
        m = _EXPR_REF_RE.match(s)
        if m:
            try:
                referenced_names(m.group(1))
            except ExpressionError as e:
                raise LoadsError(f"{where}: {field_name}: {e}") from e
            return s
        raise LoadsError(
            f"{where}: {field_name}: ожидалось число, \"${{params.ИМЯ}}\" или \"${{expr: …}}\", "
            f"получено {value!r}"
        )
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LoadsError(f"{where}: {field_name} должно быть числом, получено {value!r}")
    f = float(value)
    if not math.isfinite(f):
        raise LoadsError(f"{where}: {field_name} = {value!r} — не конечное число")
    if f < 0 or (not allow_zero and f == 0):
        raise LoadsError(f"{where}: {field_name} = {value!r} — не может быть отрицательным")
    return f


def _expr_params(value: Any) -> set[str]:
    if not isinstance(value, str):
        return set()
    s = value.strip()
    m = _PARAM_REF_RE.match(s)
    if m:
        return {m.group(1)}
    m = _EXPR_REF_RE.match(s)
    if m:
        return set(referenced_names(m.group(1)))
    return set()


def _eval_expr(value: float | str, values: dict[str, float], field_name: str) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    s = value.strip()
    m = _PARAM_REF_RE.match(s)
    if m:
        pname = m.group(1)
        if pname not in values:
            raise LoadsError(f"loads.yaml: {field_name}: неизвестный параметр {pname!r}")
        return float(values[pname])
    m = _EXPR_REF_RE.match(s)
    if m:
        try:
            res = float(evaluate(m.group(1), values))
        except ExpressionError as e:
            raise LoadsError(f"loads.yaml: {field_name}: {e}") from e
        if not math.isfinite(res):
            raise LoadsError(f"loads.yaml: {field_name}: не конечное число {res}")
        return res
    raise LoadsError(f"loads.yaml: {field_name}: не число {value!r}")


def _clean_part_ref(raw: Any, field_name: str, where: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise LoadsError(f"{where}: {field_name} — имя детали (например '@Полка')")
    return raw.strip().lstrip("@").strip()


def _parse_direction(raw: Any, field_name: str, where: str) -> str | tuple[float, float, float]:
    if isinstance(raw, str):
        k = raw.strip().upper()
        if k not in _DIR_MAP:
            raise LoadsError(
                f"{where}: {field_name}={raw!r}; допустимы {', '.join(_DIR_MAP)} или [dx, dy, dz]"
            )
        return k
    if (isinstance(raw, (list, tuple)) and len(raw) == 3
            and all(isinstance(v, (int, float)) and not isinstance(v, bool)
                    and math.isfinite(float(v)) for v in raw)):
        vx, vy, vz = float(raw[0]), float(raw[1]), float(raw[2])
        if math.sqrt(vx * vx + vy * vy + vz * vz) <= 1e-12:
            raise LoadsError(f"{where}: {field_name} не может быть нулевым вектором")
        return (vx, vy, vz)
    raise LoadsError(f"{where}: {field_name} — направление ({', '.join(_DIR_MAP)}) или [dx, dy, dz]")


def _parse_case(raw: Any, idx: int, default_sf: float, where: str) -> LoadCase:
    if not isinstance(raw, dict):
        raise LoadsError(f"{where}: cases[{idx}] должен быть словарём")
    unknown = sorted(set(raw) - _CASE_KEYS)
    if unknown:
        raise LoadsError(
            f"{where}: cases[{idx}]: непонятные ключи {unknown}; "
            f"известны {', '.join(sorted(_CASE_KEYS))}" + _similar(unknown, _CASE_KEYS)
        )
    cid = raw.get("id")
    if not isinstance(cid, str) or not cid.strip():
        raise LoadsError(f"{where}: cases[{idx}]: нужен непустой строковый id")
    cid = cid.strip()
    title = str(raw.get("title", cid)).strip() or cid
    kind = str(raw.get("kind", "service")).strip()
    if kind not in CASE_KINDS:
        raise LoadsError(
            f"{where}: случай {cid!r}: kind={kind!r}; допустимы: {', '.join(CASE_KINDS)}"
        )
    default_req = default_sf if kind == "service" else min(default_sf, 1.25)
    req_sf = _pos_float(raw.get("required_safety", default_req), f"{cid}.required_safety", where)
    dur = raw.get("service_duration")
    if dur is not None:
        dur = str(dur).strip()
        if dur not in SERVICE_DURATIONS:
            raise LoadsError(
                f"{where}: случай {cid!r}: service_duration={dur!r}; "
                f"допустимы: {', '.join(SERVICE_DURATIONS)}"
            )
    loads_raw = raw.get("loads")
    if not isinstance(loads_raw, list) or not loads_raw:
        raise LoadsError(f"{where}: случай {cid!r}: нужен непустой список loads")
    entries = tuple(_parse_load_entry(item, cid, i, where) for i, item in enumerate(loads_raw))
    return LoadCase(
        id=cid,
        title=title,
        kind=kind,
        required_safety=req_sf,
        service_duration=dur,
        loads=entries,
    )


def _parse_load_entry(raw: Any, case_id: str, idx: int, where: str) -> LoadEntry:
    if not isinstance(raw, dict):
        raise LoadsError(f"{where}: {case_id}.loads[{idx}] должен быть словарём")
    unknown = sorted(set(raw) - _LOAD_KEYS)
    if unknown:
        raise LoadsError(
            f"{where}: {case_id}.loads[{idx}]: непонятные ключи {unknown}; "
            f"известны {', '.join(sorted(_LOAD_KEYS))}" + _similar(unknown, _LOAD_KEYS)
        )
    target = _clean_part_ref(raw.get("target"), f"{case_id}.loads[{idx}].target", where)
    dist = str(raw.get("distribution", "uniform")).strip()
    if dist not in LOAD_DISTRIBUTIONS:
        raise LoadsError(
            f"{where}: {case_id}.loads[{idx}]: distribution={dist!r}; "
            f"допустимы: {', '.join(LOAD_DISTRIBUTIONS)}"
        )
    face = raw.get("face")
    if face is not None:
        face = str(face).strip().lower()
        if face not in FACES:
            raise LoadsError(
                f"{where}: {case_id}.loads[{idx}]: face={face!r}; допустимы: {', '.join(FACES)}"
            )
    region = None
    if "region" in raw and raw["region"] is not None:
        reg = raw["region"]
        if (not isinstance(reg, (list, tuple)) or len(reg) != 6
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                           and math.isfinite(float(v)) for v in reg)):
            raise LoadsError(f"{where}: {case_id}.loads[{idx}].region — 6 чисел [x0,y0,z0,x1,y1,z1]")
        r = tuple(float(v) for v in reg)
        if r[3] <= r[0] or r[4] <= r[1] or r[5] <= r[2]:
            raise LoadsError(f"{where}: {case_id}.loads[{idx}].region — max должен быть > min по всем осям")
        region = r
    point = None
    if "point" in raw and raw["point"] is not None:
        pt = raw["point"]
        if (not isinstance(pt, (list, tuple)) or len(pt) != 3
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                           and math.isfinite(float(v)) for v in pt)):
            raise LoadsError(f"{where}: {case_id}.loads[{idx}].point — 3 числа [x, y, z]")
        point = (float(pt[0]), float(pt[1]), float(pt[2]))
    if dist == "body_gravity":
        force_n = _validate_num_or_expr(raw.get("force_n", 0.0), f"{case_id}.loads[{idx}].force_n", where)
    else:
        if "force_n" not in raw:
            raise LoadsError(f"{where}: {case_id}.loads[{idx}]: нужна сила force_n")
        force_n = _validate_num_or_expr(raw["force_n"], f"{case_id}.loads[{idx}].force_n", where)
    direction = _parse_direction(raw.get("direction", "-Z"), f"{case_id}.loads[{idx}].direction", where)
    return LoadEntry(
        target=target,
        distribution=dist,
        force_n=force_n,
        direction=direction,
        face=face,
        region=region,
        point=point,
    )


def _parse_support(raw: Any, idx: int, where: str) -> SupportSpec:
    if not isinstance(raw, dict):
        raise LoadsError(f"{where}: supports[{idx}] должен быть словарём")
    unknown = sorted(set(raw) - _SUPPORT_KEYS)
    if unknown:
        raise LoadsError(
            f"{where}: supports[{idx}]: непонятные ключи {unknown}; "
            f"известны {', '.join(sorted(_SUPPORT_KEYS))}" + _similar(unknown, _SUPPORT_KEYS)
        )
    targets_raw = raw.get("targets")
    if isinstance(targets_raw, str):
        targets_raw = [targets_raw]
    if not isinstance(targets_raw, list) or not targets_raw:
        raise LoadsError(f"{where}: supports[{idx}].targets — непустой список имён деталей")
    targets = tuple(_clean_part_ref(t, f"supports[{idx}].targets", where) for t in targets_raw)
    face = str(raw.get("face", "z_min")).strip().lower()
    if face not in FACES:
        raise LoadsError(f"{where}: supports[{idx}].face={face!r}; допустимы: {', '.join(FACES)}")
    condition = str(raw.get("condition", "resting_friction")).strip()
    if condition not in SUPPORT_CONDITIONS:
        raise LoadsError(
            f"{where}: supports[{idx}].condition={condition!r}; "
            f"допустимы: {', '.join(SUPPORT_CONDITIONS)}"
        )
    friction = None
    if "friction" in raw and raw["friction"] is not None:
        friction = _validate_num_or_expr(raw["friction"], f"supports[{idx}].friction", where)
    return SupportSpec(targets=targets, face=face, condition=condition, friction=friction)
