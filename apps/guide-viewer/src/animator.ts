/**
 * Чистая детерминированная логика пофазовой 3D-анимации шага сборки (t ∈ [0, 1])
 * и стилей материалов (SKU-палитра, Акцент шага, Натуральный материал, X-Ray рентген).
 */

export type WorkPose = "upright" | "left-down" | "right-down" | "front-down" | "rear-down";
export type ColorMode = "sku" | "step" | "natural";
export type NodeRole = "part" | "fastener" | "nut" | "drill" | "glue_pad" | "glue_bead";

export interface FastenerConnAnim {
  id: string;
  kind: string;
  label: string;
  axis: [number, number, number];
  length_mm: number;
  pilot_d_mm: number | null;
  threaded: boolean;
  positions: [number, number, number][];
  fastener_nodes: string[];
  nut_nodes: string[];
  drill_nodes: string[];
}

export interface GlueConnAnim {
  id: string;
  kind: "glue";
  adhesive: string;
  pattern: string;
  label: string;
  area_mm2: number;
  glue_grams: number;
  pad_node: string;
  bead_node: string;
}

export interface StepAnimSpec {
  n: number;
  part: string;
  part_node: string;
  work_pose_key: WorkPose;
  lift_vec: [number, number, number];
  on_site: string;
  fasteners: FastenerConnAnim[];
  glues: GlueConnAnim[];
}

export interface FastenerTransform {
  node: string;
  visible: boolean;
  offset: [number, number, number];
  /** Поворот вокруг оси `axis` в радианах (для резьбового крепежа). */
  spinRad: number;
  pivot: [number, number, number];
  axis: [number, number, number];
}

export interface GlueAnimState {
  pad_node: string;
  bead_node: string;
  padVisible: boolean;
  padOpacity: number;
  beadVisible: boolean;
  /** Доля отрисовки треугольников валика клея (0..1) для `geometry.setDrawRange`. */
  beadDrawFraction: number;
}

export interface StepFrameState {
  phase: 0 | 1 | 2 | 3 | 4;
  phaseLabel: string;
  /** Прогресс поворота сцены в рабочую позу (0..1). */
  poseProgress: number;
  /** Смещение новой детали текущего шага от посадочного места, мм. */
  partOffset: [number, number, number];
  partVisible: boolean;
  showOnSiteTape: boolean;
  glues: GlueAnimState[];
  drills: { node: string; visible: boolean; offset: [number, number, number] }[];
  fasteners: FastenerTransform[];
}

export interface MaterialStyle {
  colorHex: string;
  opacity: number;
  transparent: boolean;
  depthWrite: boolean;
  emissiveIntensity: number;
}

export function clamp01(x: number): number {
  if (!Number.isFinite(x)) return 0;
  return x < 0 ? 0 : x > 1 ? 1 : x;
}

export function easeInOutCubic(t: number): number {
  const x = clamp01(t);
  return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
}

function subProgress(t: number, t0: number, t1: number): number {
  if (t <= t0) return 0;
  if (t >= t1) return 1;
  return (t - t0) / (t1 - t0);
}

/**
 * Вычислить состояние всех анимируемых объектов шага в момент `t ∈ [0, 1]`:
 *   - Фаза 0 (0.00–0.15): поворот в рабочую позу `work_pose`;
 *   - Фаза 1 (0.15–0.35): нанесение клея (выдавливание валика) и/или разметка `on_site`;
 *   - Фаза 2 (0.35–0.65): плавная подача детали по вектору вставки;
 *   - Фаза 3 (0.65–0.80): засверливание направляющих отверстий (если задан `pilot_d_mm`);
 *   - Фаза 4 (0.80–1.00): закручивание/посадка крепежа с осевым вращением резьбовых метизов.
 */
export function evaluateStepFrame(step: StepAnimSpec, rawT: number): StepFrameState {
  const t = clamp01(rawT);
  const hasGlue = step.glues.length > 0;
  const hasDrill = step.fasteners.some((f) => f.drill_nodes.length > 0);
  const hasFasteners = step.fasteners.length > 0;

  let phase: 0 | 1 | 2 | 3 | 4 = 0;
  let phaseLabel = "Рабочее положение";
  if (t < 0.15) {
    phase = 0;
    phaseLabel = "Рабочее положение";
  } else if (t < 0.35) {
    phase = 1;
    phaseLabel = hasGlue
      ? "Нанесение клея"
      : step.on_site
        ? "Замер и рез по месту"
        : "Подготовка стыка";
  } else if (t < 0.65) {
    phase = 2;
    phaseLabel = "Установка детали";
  } else if (t < 0.80) {
    phase = 3;
    phaseLabel = hasDrill ? "Направляющее сверление" : "Выравнивание детали";
  } else {
    phase = 4;
    phaseLabel = hasFasteners ? "Установка крепежа" : "Контроль посадки";
  }

  const poseProgress = easeInOutCubic(subProgress(t, 0.0, 0.15));

  // Фаза 1: клей и разметка по месту.
  const glueP = subProgress(t, 0.15, 0.35);
  const glues: GlueAnimState[] = step.glues.map((g) => ({
    pad_node: g.pad_node,
    bead_node: g.bead_node,
    padVisible: t >= 0.15,
    padOpacity: t >= 0.15 ? 0.38 * Math.min(1, glueP * 2.5) : 0,
    beadVisible: t >= 0.15 && glueP > 0.01,
    beadDrawFraction: clamp01(glueP),
  }));
  const showOnSiteTape = Boolean(step.on_site) && t >= 0.12 && t < 0.65;

  // Фаза 2: постановка новой детали.
  const placeP = easeInOutCubic(subProgress(t, 0.35, 0.65));
  const rem = 1 - placeP;
  const partVisible = t >= 0.32 || (!hasGlue && !step.on_site);
  const partOffset: [number, number, number] = [
    step.lift_vec[0] * rem,
    step.lift_vec[1] * rem,
    step.lift_vec[2] * rem,
  ];

  // Фаза 3: маркеры сверления (опускаются и выходят).
  const drills: { node: string; visible: boolean; offset: [number, number, number] }[] = [];
  const drillP = subProgress(t, 0.65, 0.80);
  const drillActive = t >= 0.65 && t < 0.80;
  for (const fc of step.fasteners) {
    const travel = Math.max(20, fc.length_mm * 0.7);
    // Вход до 0.5, выход с 0.5 до 1.0.
    const plunge = drillP <= 0.5 ? easeInOutCubic(drillP * 2) : easeInOutCubic((1 - drillP) * 2);
    const back = (1 - plunge) * travel;
    for (const dnode of fc.drill_nodes) {
      drills.push({
        node: dnode,
        visible: drillActive,
        offset: [-fc.axis[0] * back, -fc.axis[1] * back, -fc.axis[2] * back],
      });
    }
  }

  // Фаза 4: закручивание/посадка крепежа с вращением вокруг оси.
  const fasteners: FastenerTransform[] = [];
  const fastP = subProgress(t, 0.80, 1.0);
  for (const fc of step.fasteners) {
    const n = fc.fastener_nodes.length;
    const travel = Math.max(24, fc.length_mm * 1.15);
    const turns = fc.threaded ? 4.0 : 0.0;
    for (let i = 0; i < n; i++) {
      // Небольшое ступенчатое смещение между метизами для наглядности, но все завершают к t = 1.0.
      const stagger = n > 1 ? 0.35 * (i / (n - 1)) : 0;
      const localP = easeInOutCubic(subProgress(fastP, stagger, Math.min(1, stagger + 0.65)));
      const back = (1 - localP) * travel;
      const pivot = fc.positions[i] ?? [0, 0, 0];
      fasteners.push({
        node: fc.fastener_nodes[i],
        visible: t >= 0.79,
        offset: [-fc.axis[0] * back, -fc.axis[1] * back, -fc.axis[2] * back],
        spinRad: 2 * Math.PI * turns * localP,
        pivot,
        axis: fc.axis,
      });
      if (fc.nut_nodes[i]) {
        // Гайка подходит навстречу по +axis (с обратной стороны).
        const nutBack = (1 - localP) * (travel * 0.6);
        fasteners.push({
          node: fc.nut_nodes[i],
          visible: t >= 0.79,
          offset: [fc.axis[0] * nutBack, fc.axis[1] * nutBack, fc.axis[2] * nutBack],
          spinRad: -2 * Math.PI * turns * localP,
          pivot,
          axis: fc.axis,
        });
      }
    }
  }

  return {
    phase,
    phaseLabel,
    poseProgress,
    partOffset,
    partVisible,
    showOnSiteTape,
    glues,
    drills,
    fasteners,
  };
}

/** Приглушить hex-цвет к светло-серому (для уже установленных деталей без потери SKU-оттенка). */
export function muteHexColor(hex: string, mixToGrey = 0.28): string {
  const clean = hex.replace("#", "");
  if (clean.length !== 6) return hex;
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  const lum = Math.round(0.3 * r + 0.59 * g + 0.11 * b);
  const mr = Math.round(r * (1 - mixToGrey) + lum * mixToGrey);
  const mg = Math.round(g * (1 - mixToGrey) + lum * mixToGrey);
  const mb = Math.round(b * (1 - mixToGrey) + lum * mixToGrey);
  return `#${mr.toString(16).padStart(2, "0")}${mg.toString(16).padStart(2, "0")}${mb.toString(16).padStart(2, "0")}`;
}

/**
 * Рассчитать визуальный стиль материала с учётом режима палитры и режима «Рентген крепежа (X-Ray)».
 */
export function computeMaterialStyle(opts: {
  role: NodeRole;
  isCurrentStep: boolean;
  isHighlighted: boolean;
  skuColor: string;
  naturalColor: string;
  baseColor: string;
  colorMode: ColorMode;
  xray: boolean;
}): MaterialStyle {
  const { role, isCurrentStep, isHighlighted, skuColor, naturalColor, baseColor, colorMode, xray } = opts;

  if (role === "fastener" || role === "nut") {
    return {
      colorHex: isHighlighted ? "#f59e0b" : baseColor,
      opacity: 1.0,
      transparent: false,
      depthWrite: true,
      emissiveIntensity: isHighlighted ? 0.35 : xray ? 0.18 : 0.0,
    };
  }
  if (role === "drill") {
    return {
      colorHex: "#38bdf8",
      opacity: 0.52,
      transparent: true,
      depthWrite: false,
      emissiveIntensity: 0.2,
    };
  }
  if (role === "glue_pad") {
    return {
      colorHex: "#38bdf8",
      opacity: 0.36,
      transparent: true,
      depthWrite: false,
      emissiveIntensity: 0.15,
    };
  }
  if (role === "glue_bead") {
    return {
      colorHex: baseColor || "#fdfcf7",
      opacity: 1.0,
      transparent: false,
      depthWrite: true,
      emissiveIntensity: xray ? 0.25 : 0.05,
    };
  }

  // Деталь сборки:
  let colorHex = skuColor || naturalColor || "#9099a2";
  if (colorMode === "step") {
    colorHex = isCurrentStep ? skuColor : "#9aa3ad";
  } else if (colorMode === "natural") {
    colorHex = naturalColor || skuColor;
  } else {
    // По типоразмерам (по умолчанию): сохраняем SKU-цвет всех деталей, слегка приглушая уже стоящие.
    colorHex = isCurrentStep ? skuColor : muteHexColor(skuColor, 0.22);
  }

  if (xray) {
    return {
      colorHex,
      opacity: isCurrentStep ? 0.38 : 0.26,
      transparent: true,
      depthWrite: false,
      emissiveIntensity: isHighlighted ? 0.25 : 0.0,
    };
  }

  return {
    colorHex,
    opacity: 1.0,
    transparent: false,
    depthWrite: true,
    emissiveIntensity: isHighlighted ? 0.3 : isCurrentStep ? 0.08 : 0.0,
  };
}
