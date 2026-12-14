"""Единая схема соединений деталей сборки (`connections` в `assembly.yaml`).

Один источник правды одновременно для:
  * расчётов прочности узлов Уровня 1 (`fastener_joint`, `glue_joint`);
  * податливости узлов $K_{\\text{ser}}$ в стержневом и 3D-МКЭ решателях;
  * проверки доступа шуруповёрта (`tool_access`) и невыхода острия (`poke_through`);
  * процедурной 3D-генерации шурупов, болтов, шкантов и клеевых швов в 3D-инструкции;
  * автоматического подсчёта ведомости крепежа (`Assembly.hardware_totals`).
"""

from __future__ import annotations

import difflib
import math
import re
from dataclasses import dataclass, field, replace
from typing import Any

from datum.doc.expr import ExpressionError, evaluate, referenced_names

__all__ = [
    "CONNECTION_KINDS",
    "FASTENER_KINDS",
    "HEAD_TYPES",
    "GLUE_PATTERNS",
    "ADHESIVE_KINDS",
    "DIRECTION_VECTORS",
    "ConnectionError",
    "FastenerSpec",
    "GlueSpec",
    "Connection",
    "parse_connections",
    "resolve_connection",
    "connection_referenced_params",
    "axis_vector",
]

CONNECTION_KINDS = ("screw", "bolt", "dowel", "nail", "glue", "confirmate", "weld", "bracket")
FASTENER_KINDS = frozenset({"screw", "bolt", "dowel", "nail", "confirmate"})
HEAD_TYPES = ("countersunk", "pan", "hex", "wafer", "none")
GLUE_PATTERNS = ("zig_zag", "perimeter", "full_spread", "dots")
ADHESIVE_KINDS = ("PVA_D3", "PU", "EPOXY", "CA")

DIRECTION_VECTORS: dict[str, tuple[float, float, float]] = {
    "+X": (1.0, 0.0, 0.0),
    "-X": (-1.0, 0.0, 0.0),
    "+Y": (0.0, 1.0, 0.0),
    "-Y": (0.0, -1.0, 0.0),
    "+Z": (0.0, 0.0, 1.0),
    "-Z": (0.0, 0.0, -1.0),
}

_CONN_KEYS = frozenset({"id", "kind", "spec", "against", "axis", "positions", "note"})
_FASTENER_SPEC_KEYS = frozenset({
    "label", "d_outer_mm", "d_root_mm", "length_mm", "thread_length_mm",
    "head", "head_d_mm", "yield_moment_nmm", "steel_f_uk_mpa",
    "pilot_d_mm", "clearance_d_mm", "preload_n",
})
_GLUE_SPEC_KEYS = frozenset({
    "label", "adhesive", "shear_strength_mpa", "peel_strength_mpa",
    "pattern", "coverage_g_m2",
})

_PARAM_REF_RE = re.compile(r"^\$\{\s*params\.([^\W\d]\w*)\s*\}$", re.UNICODE)
_EXPR_REF_RE = re.compile(r"^\$\{\s*expr\s*:\s*(.+?)\s*\}$")


class ConnectionError(ValueError):
    """Ошибка в описании соединения в assembly.yaml."""


@dataclass(frozen=True, slots=True)
class FastenerSpec:
    """Параметры резьбового, нагельного или болтового крепежа."""

    label: str
    d_outer_mm: float | str
    length_mm: float | str
    d_root_mm: float | str | None = None
    thread_length_mm: float | str | None = None
    head: str = "countersunk"
    head_d_mm: float | str | None = None
    yield_moment_nmm: float | str | None = None
    steel_f_uk_mpa: float | str | None = None
    pilot_d_mm: float | str | None = None
    clearance_d_mm: float | str | None = None
    preload_n: float | str | None = None


@dataclass(frozen=True, slots=True)
class GlueSpec:
    """Параметры клеевого соединения."""

    adhesive: str = "PVA_D3"
    shear_strength_mpa: float | str | None = None
    peel_strength_mpa: float | str | None = None
    pattern: str = "zig_zag"
    coverage_g_m2: float | str | None = None
    label: str = ""


@dataclass(frozen=True, slots=True)
class Connection:
    """Одно соединение детали шага с уже установленной базовой деталью."""

    id: str
    kind: str
    against: str
    part: str = ""
    axis: str | tuple[float, float, float] | None = None
    positions: tuple[tuple[float | str, float | str, float | str], ...] = ()
    fastener: FastenerSpec | None = None
    glue: GlueSpec | None = None
    raw_spec: dict[str, Any] = field(default_factory=dict)
    note: str = ""

    @property
    def hardware_label(self) -> str:
        if self.fastener is not None:
            return self.fastener.label
        if self.glue is not None:
            return self.glue.label or f"Клей {self.glue.adhesive}"
        return str(self.raw_spec.get("label") or self.id)

    @property
    def count(self) -> int:
        if self.kind in FASTENER_KINDS:
            return len(self.positions)
        return max(1, len(self.positions))


def _similar(names: list[str], known) -> str:
    tips = []
    for n in names:
        close = difflib.get_close_matches(n, list(known), n=1, cutoff=0.6)
        if close:
            tips.append(f"{n!r} → {close[0]!r}")
    return f" (может быть, {', '.join(tips)}?)" if tips else ""


def _is_expr_string(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    s = value.strip()
    return bool(_PARAM_REF_RE.match(s) or _EXPR_REF_RE.match(s))


def _validate_expr_string(value: str, field_name: str, where: str) -> str:
    s = value.strip()
    if _PARAM_REF_RE.match(s):
        return s
    m = _EXPR_REF_RE.match(s)
    if m:
        try:
            referenced_names(m.group(1))
        except ExpressionError as e:
            raise ConnectionError(f"{where}: {field_name}: {e}") from e
        return s
    raise ConnectionError(
        f"{where}: {field_name}: строка {value!r} — ожидалось число, "
        f'"${{params.ИМЯ}}" или "${{expr: формула}}"'
    )


def _num_or_expr(value: Any, field_name: str, where: str, *,
                 positive: bool = True, allow_none: bool = False) -> float | str | None:
    if value is None:
        if allow_none:
            return None
        raise ConnectionError(f"{where}: {field_name} обязательно")
    if isinstance(value, str):
        return _validate_expr_string(value, field_name, where)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConnectionError(f"{where}: {field_name} должно быть числом, получено {value!r}")
    f = float(value)
    if not math.isfinite(f):
        raise ConnectionError(f"{where}: {field_name} = {value!r} — не конечное число")
    if positive and f <= 0:
        raise ConnectionError(f"{where}: {field_name} должно быть > 0, получено {value}")
    return f


def _parse_axis(value: Any, field_name: str, where: str) -> str | tuple[float, float, float]:
    if isinstance(value, str):
        k = value.strip().upper()
        if k not in DIRECTION_VECTORS:
            raise ConnectionError(
                f"{where}: {field_name} {value!r} — ожидалось одно из "
                f"{', '.join(DIRECTION_VECTORS)} или вектор [x, y, z]"
            )
        return k
    if (isinstance(value, (list, tuple)) and len(value) == 3
            and all(isinstance(v, (int, float)) and not isinstance(v, bool)
                    and math.isfinite(float(v)) for v in value)):
        vx, vy, vz = float(value[0]), float(value[1]), float(value[2])
        norm = math.sqrt(vx * vx + vy * vy + vz * vz)
        if norm <= 1e-12:
            raise ConnectionError(f"{where}: {field_name} не может быть нулевым вектором")
        return (vx / norm, vy / norm, vz / norm)
    raise ConnectionError(
        f"{where}: {field_name} — направление ({', '.join(DIRECTION_VECTORS)}) или вектор [x, y, z]"
    )


def axis_vector(axis: str | tuple[float, float, float]) -> tuple[float, float, float]:
    """Единичный вектор оси соединения в координатах сборки."""
    if isinstance(axis, str):
        k = axis.strip().upper()
        if k not in DIRECTION_VECTORS:
            raise ValueError(f"неизвестная ось {axis!r}")
        return DIRECTION_VECTORS[k]
    vx, vy, vz = float(axis[0]), float(axis[1]), float(axis[2])
    norm = math.sqrt(vx * vx + vy * vy + vz * vz)
    if norm <= 1e-12:
        raise ValueError("нулевой вектор оси соединения")
    return (vx / norm, vy / norm, vz / norm)


def _parse_positions(raw: Any, field_name: str, where: str) -> tuple[tuple[float | str, float | str, float | str], ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ConnectionError(f"{where}: {field_name} — список координат [[x, y, z], …]")
    out = []
    for idx, pt in enumerate(raw):
        if not isinstance(pt, (list, tuple)) or len(pt) != 3:
            raise ConnectionError(
                f"{where}: {field_name}[{idx}] — три координаты [x, y, z], получено {pt!r}"
            )
        coords = tuple(
            _num_or_expr(c, f"{field_name}[{idx}][{ci}]", where, positive=False)
            for ci, c in enumerate(pt)
        )
        out.append(coords)
    return tuple(out)


def _parse_fastener_spec(raw: Any, kind: str, cid: str, where: str) -> FastenerSpec:
    if not isinstance(raw, dict):
        raise ConnectionError(f"{where}: соединение {cid!r}: spec должен быть словарём")
    unknown = sorted(set(raw) - _FASTENER_SPEC_KEYS)
    if unknown:
        raise ConnectionError(
            f"{where}: соединение {cid!r}.spec: непонятные ключи {unknown}; "
            f"известны {', '.join(sorted(_FASTENER_SPEC_KEYS))}"
            + _similar(unknown, _FASTENER_SPEC_KEYS)
        )
    d_outer = _num_or_expr(raw.get("d_outer_mm"), f"{cid}.spec.d_outer_mm", where)
    length = _num_or_expr(raw.get("length_mm"), f"{cid}.spec.length_mm", where)
    label = raw.get("label")
    if label is None or (isinstance(label, str) and not label.strip()):
        kind_ru = {
            "screw": "Шуруп", "bolt": "Болт", "dowel": "Шкант",
            "nail": "Гвоздь", "confirmate": "Конфирмат",
        }.get(kind, kind)
        d_txt = f"{d_outer:g}" if isinstance(d_outer, (int, float)) else str(d_outer)
        l_txt = f"{length:g}" if isinstance(length, (int, float)) else str(length)
        label = f"{kind_ru} {d_txt} × {l_txt} мм"
    elif not isinstance(label, str):
        raise ConnectionError(f"{where}: {cid}.spec.label должен быть строкой")
    head = raw.get("head", "none" if kind == "dowel" else "countersunk")
    if head not in HEAD_TYPES:
        raise ConnectionError(
            f"{where}: {cid}.spec.head={head!r} — допустимы: {', '.join(HEAD_TYPES)}"
        )
    return FastenerSpec(
        label=label.strip(),
        d_outer_mm=d_outer,
        length_mm=length,
        d_root_mm=_num_or_expr(raw.get("d_root_mm"), f"{cid}.spec.d_root_mm", where, allow_none=True),
        thread_length_mm=_num_or_expr(
            raw.get("thread_length_mm"), f"{cid}.spec.thread_length_mm", where, allow_none=True
        ),
        head=head,
        head_d_mm=_num_or_expr(raw.get("head_d_mm"), f"{cid}.spec.head_d_mm", where, allow_none=True),
        yield_moment_nmm=_num_or_expr(
            raw.get("yield_moment_nmm"), f"{cid}.spec.yield_moment_nmm", where, allow_none=True
        ),
        steel_f_uk_mpa=_num_or_expr(
            raw.get("steel_f_uk_mpa"), f"{cid}.spec.steel_f_uk_mpa", where, allow_none=True
        ),
        pilot_d_mm=_num_or_expr(raw.get("pilot_d_mm"), f"{cid}.spec.pilot_d_mm", where, allow_none=True),
        clearance_d_mm=_num_or_expr(
            raw.get("clearance_d_mm"), f"{cid}.spec.clearance_d_mm", where, allow_none=True
        ),
        preload_n=_num_or_expr(raw.get("preload_n"), f"{cid}.spec.preload_n", where, allow_none=True),
    )


def _parse_glue_spec(raw: Any, cid: str, where: str) -> GlueSpec:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConnectionError(f"{where}: соединение {cid!r}: spec должен быть словарём")
    unknown = sorted(set(raw) - _GLUE_SPEC_KEYS)
    if unknown:
        raise ConnectionError(
            f"{where}: соединение {cid!r}.spec: непонятные ключи {unknown}; "
            f"известны {', '.join(sorted(_GLUE_SPEC_KEYS))}"
            + _similar(unknown, _GLUE_SPEC_KEYS)
        )
    adhesive = str(raw.get("adhesive", "PVA_D3")).strip().upper()
    if adhesive not in ADHESIVE_KINDS:
        raise ConnectionError(
            f"{where}: {cid}.spec.adhesive={adhesive!r} — допустимы: {', '.join(ADHESIVE_KINDS)}"
        )
    pattern = str(raw.get("pattern", "zig_zag")).strip().lower()
    if pattern not in GLUE_PATTERNS:
        raise ConnectionError(
            f"{where}: {cid}.spec.pattern={pattern!r} — допустимы: {', '.join(GLUE_PATTERNS)}"
        )
    label = str(raw.get("label", "")).strip()
    return GlueSpec(
        adhesive=adhesive,
        shear_strength_mpa=_num_or_expr(
            raw.get("shear_strength_mpa"), f"{cid}.spec.shear_strength_mpa", where, allow_none=True
        ),
        peel_strength_mpa=_num_or_expr(
            raw.get("peel_strength_mpa"), f"{cid}.spec.peel_strength_mpa", where, allow_none=True
        ),
        pattern=pattern,
        coverage_g_m2=_num_or_expr(
            raw.get("coverage_g_m2"), f"{cid}.spec.coverage_g_m2", where, allow_none=True
        ),
        label=label,
    )


def parse_connections(
    part_name: str,
    raw: Any,
    order: tuple[str, ...],
    where: str = "assembly.yaml",
) -> tuple[Connection, ...]:
    """Разобрать и проверить список `connections:` у шага `part_name`."""
    if raw is None or raw == []:
        return ()
    if not isinstance(raw, list):
        raise ConnectionError(f"{where}: {part_name}.connections должен быть списком соединений")

    seen_ids: set[str] = set()
    out: list[Connection] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ConnectionError(f"{where}: {part_name}.connections[{idx}] должен быть словарём")
        unknown = sorted(set(item) - _CONN_KEYS)
        if unknown:
            raise ConnectionError(
                f"{where}: {part_name}.connections[{idx}]: непонятные ключи {unknown}; "
                f"известны {', '.join(sorted(_CONN_KEYS))}"
                + _similar(unknown, _CONN_KEYS)
            )
        cid = item.get("id")
        if not isinstance(cid, str) or not cid.strip():
            raise ConnectionError(f"{where}: {part_name}.connections[{idx}]: нужен непустой строковый id")
        cid = cid.strip()
        if cid in seen_ids:
            raise ConnectionError(f"{where}: {part_name}.connections: дублирующийся id {cid!r}")
        seen_ids.add(cid)

        kind = item.get("kind")
        if kind not in CONNECTION_KINDS:
            raise ConnectionError(
                f"{where}: соединение {cid!r}: неизвестный kind {kind!r}; "
                f"допустимы: {', '.join(CONNECTION_KINDS)}"
                + _similar([str(kind)], CONNECTION_KINDS)
            )

        against = item.get("against")
        if not isinstance(against, str) or not against.strip():
            raise ConnectionError(f"{where}: соединение {cid!r}: нужен against (деталь, к которой крепим)")
        against = against.strip()
        if against == part_name:
            raise ConnectionError(f"{where}: соединение {cid!r}: деталь не может крепиться сама к себе")
        if order and against not in order:
            raise ConnectionError(
                f"{where}: соединение {cid!r}: against={against!r} отсутствует в order"
                + _similar([against], order)
            )

        axis = _parse_axis(item["axis"], f"{cid}.axis", where) if "axis" in item and item["axis"] is not None else None
        positions = _parse_positions(item.get("positions"), f"{cid}.positions", where)
        note = str(item.get("note", "")).strip()

        fastener: FastenerSpec | None = None
        glue: GlueSpec | None = None
        raw_spec = dict(item.get("spec") or {}) if isinstance(item.get("spec"), dict) else {}

        if kind in FASTENER_KINDS:
            if axis is None:
                raise ConnectionError(
                    f"{where}: соединение {cid!r} ({kind}): нужно направление вставки axis (например, '-Z')"
                )
            if not positions:
                raise ConnectionError(
                    f"{where}: соединение {cid!r} ({kind}): нужен непустой список координат positions"
                )
            fastener = _parse_fastener_spec(item.get("spec"), kind, cid, where)
        elif kind == "glue":
            glue = _parse_glue_spec(item.get("spec"), cid, where)
        else:
            if "spec" in item and not isinstance(item["spec"], dict):
                raise ConnectionError(f"{where}: соединение {cid!r}: spec должен быть словарём")

        out.append(Connection(
            id=cid,
            kind=kind,
            against=against,
            part=part_name,
            axis=axis,
            positions=positions,
            fastener=fastener,
            glue=glue,
            raw_spec=raw_spec,
            note=note,
        ))
    return tuple(out)


def _eval_num(value: float | str | None, values: dict[str, float], field_name: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = value.strip()
    m = _PARAM_REF_RE.match(s)
    if m:
        pname = m.group(1)
        if pname not in values:
            raise ConnectionError(f"{field_name}: неизвестный параметр {pname!r}")
        return float(values[pname])
    m = _EXPR_REF_RE.match(s)
    if m:
        try:
            res = float(evaluate(m.group(1), values))
        except ExpressionError as e:
            raise ConnectionError(f"{field_name}: {e}") from e
        if not math.isfinite(res):
            raise ConnectionError(f"{field_name}: выражение {s!r} дало не конечное число {res}")
        return res
    raise ConnectionError(f"{field_name}: не число и не ссылка на параметр: {value!r}")


def _params_in_val(value: Any) -> set[str]:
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


def connection_referenced_params(connections: tuple[Connection, ...] | list[Connection]) -> set[str]:
    """Все имена параметров из `${params.…}` и `${expr: …}` в соединениях."""
    refs: set[str] = set()
    for conn in connections:
        for pt in conn.positions:
            for c in pt:
                refs |= _params_in_val(c)
        if conn.fastener is not None:
            f = conn.fastener
            for v in (f.d_outer_mm, f.d_root_mm, f.length_mm, f.thread_length_mm,
                      f.head_d_mm, f.yield_moment_nmm, f.steel_f_uk_mpa,
                      f.pilot_d_mm, f.clearance_d_mm, f.preload_n):
                refs |= _params_in_val(v)
        if conn.glue is not None:
            g = conn.glue
            for v in (g.shear_strength_mpa, g.peel_strength_mpa, g.coverage_g_m2):
                refs |= _params_in_val(v)
    return refs


def resolve_connection(conn: Connection, values: dict[str, float]) -> Connection:
    """Подставить значения параметров во все числовые поля и координаты соединения."""
    positions = tuple(
        (
            float(_eval_num(pt[0], values, f"{conn.id}.positions[{i}][0]")),
            float(_eval_num(pt[1], values, f"{conn.id}.positions[{i}][1]")),
            float(_eval_num(pt[2], values, f"{conn.id}.positions[{i}][2]")),
        )
        for i, pt in enumerate(conn.positions)
    )
    fastener = conn.fastener
    if fastener is not None:
        d_outer = float(_eval_num(fastener.d_outer_mm, values, f"{conn.id}.d_outer_mm"))
        length = float(_eval_num(fastener.length_mm, values, f"{conn.id}.length_mm"))
        if d_outer <= 0:
            raise ConnectionError(f"{conn.id}.d_outer_mm: диаметр должен быть > 0, получено {d_outer}")
        if length <= 0:
            raise ConnectionError(f"{conn.id}.length_mm: длина должна быть > 0, получено {length}")
        d_root = _eval_num(fastener.d_root_mm, values, f"{conn.id}.d_root_mm")
        if d_root is None:
            d_root = round(d_outer * (0.65 if conn.kind in ("screw", "confirmate") else 1.0), 4)
        thread_len = _eval_num(fastener.thread_length_mm, values, f"{conn.id}.thread_length_mm")
        if thread_len is None:
            thread_len = round(length * (0.7 if conn.kind == "screw" else 1.0), 4)
        head_d = _eval_num(fastener.head_d_mm, values, f"{conn.id}.head_d_mm")
        if head_d is None and fastener.head != "none":
            head_d = round(d_outer * 2.0, 4)
        fastener = replace(
            fastener,
            d_outer_mm=d_outer,
            length_mm=length,
            d_root_mm=d_root,
            thread_length_mm=thread_len,
            head_d_mm=head_d,
            yield_moment_nmm=_eval_num(fastener.yield_moment_nmm, values, f"{conn.id}.yield_moment_nmm"),
            steel_f_uk_mpa=_eval_num(fastener.steel_f_uk_mpa, values, f"{conn.id}.steel_f_uk_mpa"),
            pilot_d_mm=_eval_num(fastener.pilot_d_mm, values, f"{conn.id}.pilot_d_mm"),
            clearance_d_mm=_eval_num(fastener.clearance_d_mm, values, f"{conn.id}.clearance_d_mm"),
            preload_n=_eval_num(fastener.preload_n, values, f"{conn.id}.preload_n"),
        )
    glue = conn.glue
    if glue is not None:
        glue = replace(
            glue,
            shear_strength_mpa=_eval_num(glue.shear_strength_mpa, values, f"{conn.id}.shear_strength_mpa"),
            peel_strength_mpa=_eval_num(glue.peel_strength_mpa, values, f"{conn.id}.peel_strength_mpa"),
            coverage_g_m2=_eval_num(glue.coverage_g_m2, values, f"{conn.id}.coverage_g_m2"),
        )
    return replace(conn, positions=positions, fastener=fastener, glue=glue)
