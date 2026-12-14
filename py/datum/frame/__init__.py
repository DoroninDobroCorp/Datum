"""Пространственный расчёт рам и пластин Уровня 2 на базе PyNiteFEA.

Конвертирует 3D-детали `Stock` и соединения `Assembly.connections` в 3D-модель
стержней, плит и податливых узловых связей $K_{\\text{ser}}$, решает P-Delta
задачу и передаёт усилия в узлах в проверки Уровня 1 и контроль целевого запаса.
"""

from __future__ import annotations

from datum.frame.builder import FrameBuild, JointLink, PartElement, SectionProps, build_frame_model
from datum.frame.solve import (
    CaseResult,
    FrameReport,
    JointStressResult,
    PartStressResult,
    SupportCheckResult,
    solve_frame,
    verify_frame,
)

__all__ = [
    "SectionProps",
    "PartElement",
    "JointLink",
    "FrameBuild",
    "build_frame_model",
    "PartStressResult",
    "JointStressResult",
    "SupportCheckResult",
    "CaseResult",
    "FrameReport",
    "solve_frame",
    "verify_frame",
]
