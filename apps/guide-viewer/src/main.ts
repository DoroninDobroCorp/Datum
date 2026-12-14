/**
 * Автономный интерактивный 3D-плеер сборочной инструкции Datum (`output/guide/index.html`).
 *
 * Работает полностью без сети (`file://` и встроенный просмотр): декодирует встроенный
 * base64 GLB через `GLTFLoader.parse`, рисует контурные рёбра `EdgesGeometry`,
 * проигрывает 5-фазную анимацию каждого шага, поддерживает X-Ray рентген крепежа,
 * переключение палитры и двустороннюю подсветку деталей/крепежа с текстом инструкции.
 */

import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import {
  type ColorMode,
  type NodeRole,
  type StepAnimSpec,
  type WorkPose,
  computeMaterialStyle,
  evaluateStepFrame,
} from "./animator";
import { type CameraPreset, createCameraRig } from "./controls";

interface GuidePayload {
  title: string;
  steps: StepAnimSpec[];
  parts: {
    name: string;
    node: string;
    step: number;
    sku_code: string;
    sku_color: string;
    natural_color: string;
    material: string;
    profile: string;
    on_site: string;
  }[];
  connections: {
    id: string;
    step: number;
    kind: string;
    label: string;
    pilot_d_mm?: number | null;
  }[];
}

interface NodeRecord {
  mesh: THREE.Mesh;
  edges: THREE.LineSegments | null;
  basePosition: THREE.Vector3;
  baseColorHex: string;
  role: NodeRole;
  step: number;
  partName: string;
  skuCode: string;
  skuColor: string;
  naturalColor: string;
  tooltip: string;
  totalIndices: number;
}

const WORK_POSE_EULER: Record<WorkPose, [number, number, number]> = {
  upright: [0, 0, 0],
  "left-down": [0, -Math.PI / 2, 0],
  "right-down": [0, Math.PI / 2, 0],
  "front-down": [Math.PI / 2, 0, 0],
  "rear-down": [-Math.PI / 2, 0, 0],
};

function base64ToArrayBuffer(b64: string): ArrayBuffer {
  const clean = b64.replace(/\s+/g, "");
  const bin = atob(clean);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) {
    bytes[i] = bin.charCodeAt(i);
  }
  return bytes.buffer;
}

function initViewer(): void {
  const host = document.getElementById("datum-3d-stage");
  const dataEl = document.getElementById("datum-guide-data");
  const glbEl = document.getElementById("datum-guide-glb");
  if (!host || !dataEl || !glbEl) return;

  let payload: GuidePayload;
  try {
    payload = JSON.parse(dataEl.textContent || "{}") as GuidePayload;
  } catch {
    return;
  }
  if (!payload.steps || payload.steps.length === 0) return;

  const canvas = host.querySelector<HTMLCanvasElement>("#datum-3d-canvas");
  if (!canvas) return;

  let renderer: THREE.WebGLRenderer;
  try {
    renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false });
  } catch {
    host.classList.add("no-webgl");
    return;
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setClearColor(0xf3f4ee, 1);

  const scene = new THREE.Scene();
  const rootGroup = new THREE.Group();
  const pivotGroup = new THREE.Group();
  rootGroup.add(pivotGroup);
  scene.add(rootGroup);

  // Мягкое студийное освещение мастерской.
  scene.add(new THREE.AmbientLight(0xffffff, 0.72));
  const keyLight = new THREE.DirectionalLight(0xfffcf5, 0.85);
  keyLight.position.set(600, -700, 900);
  scene.add(keyLight);
  const fillLight = new THREE.DirectionalLight(0xe6eff8, 0.42);
  fillLight.position.set(-500, 500, 400);
  scene.add(fillLight);

  const rig = createCameraRig(canvas);

  // Опорная сетка верстака (Z = 0).
  const grid = new THREE.GridHelper(1200, 24, 0xc7ccbf, 0xdfe3d8);
  grid.rotation.x = Math.PI / 2;
  scene.add(grid);

  // Состояние плеера.
  let currentStepIdx = 0;
  let phaseT = 1.0;
  let playing = false;
  let speed = 1.0;
  let xray = false;
  let colorMode: ColorMode = "sku";
  let hoveredKey = "";
  let selectedKey = "";

  const nodes = new Map<string, NodeRecord>();
  const pickables: THREE.Mesh[] = [];
  const fullBox = new THREE.Box3();
  const fullCenter = new THREE.Vector3();
  const partMetaByName = new Map(payload.parts.map((p) => [p.name, p]));

  // Элементы интерфейса.
  const stepCounter = host.querySelector<HTMLElement>("[data-role='step-counter']");
  const phaseBadge = host.querySelector<HTMLElement>("[data-role='phase-badge']");
  const scrubber = host.querySelector<HTMLInputElement>("[data-role='scrubber']");
  const playBtn = host.querySelector<HTMLButtonElement>("[data-role='play']");
  const xrayBtn = host.querySelector<HTMLButtonElement>("[data-role='xray']");
  const modeSelect = host.querySelector<HTMLSelectElement>("[data-role='color-mode']");
  const speedSelect = host.querySelector<HTMLSelectElement>("[data-role='speed']");
  const tooltipEl = host.querySelector<HTMLElement>("[data-role='tooltip']");

  const resize = () => {
    const w = Math.max(260, canvas.parentElement?.clientWidth || 640);
    const h = Math.max(280, Math.min(480, Math.round(w * 0.56)));
    renderer.setSize(w, h, false);
    rig.camera.aspect = w / h;
    rig.camera.updateProjectionMatrix();
  };
  resize();
  window.addEventListener("resize", resize);

  const applyFrame = () => {
    const step = payload.steps[currentStepIdx];
    if (!step) return;
    const frame = evaluateStepFrame(step, phaseT);

    // Рабочая поза сборки (вращение вокруг центра габарита fullCenter).
    const targetEuler = WORK_POSE_EULER[step.work_pose_key] ?? [0, 0, 0];
    pivotGroup.rotation.set(
      targetEuler[0] * frame.poseProgress,
      targetEuler[1] * frame.poseProgress,
      targetEuler[2] * frame.poseProgress,
    );

    const fastMap = new Map(frame.fasteners.map((f) => [f.node, f]));
    const drillMap = new Map(frame.drills.map((d) => [d.node, d]));
    const gluePadMap = new Map(frame.glues.map((g) => [g.pad_node, g]));
    const glueBeadMap = new Map(frame.glues.map((g) => [g.bead_node, g]));

    for (const [nName, rec] of nodes.entries()) {
      const m = rec.mesh;
      m.position.copy(rec.basePosition);
      m.rotation.set(0, 0, 0);

      let visible = false;
      let padOpacityOverride: number | null = null;
      const isCurrent = rec.step === step.n;

      if (rec.role === "part") {
        if (rec.step < step.n) {
          visible = true;
        } else if (isCurrent) {
          visible = frame.partVisible;
          m.position.set(
            rec.basePosition.x + frame.partOffset[0],
            rec.basePosition.y + frame.partOffset[1],
            rec.basePosition.z + frame.partOffset[2],
          );
        }
      } else if (rec.role === "fastener" || rec.role === "nut") {
        if (rec.step < step.n) {
          visible = true;
        } else if (isCurrent) {
          const ft = fastMap.get(nName);
          if (ft && ft.visible) {
            visible = true;
            // Вращение вокруг оси метиза в точке его входа `pivot` + сдвиг вдоль оси.
            const piv = new THREE.Vector3(ft.pivot[0], ft.pivot[1], ft.pivot[2]);
            const ax = new THREE.Vector3(ft.axis[0], ft.axis[1], ft.axis[2]).normalize();
            const q = new THREE.Quaternion().setFromAxisAngle(ax, ft.spinRad);
            const rel = rec.basePosition.clone().sub(piv).applyQuaternion(q).add(piv);
            m.position.set(rel.x + ft.offset[0], rel.y + ft.offset[1], rel.z + ft.offset[2]);
            m.quaternion.copy(q);
          }
        }
      } else if (rec.role === "drill") {
        if (isCurrent) {
          const dr = drillMap.get(nName);
          if (dr && dr.visible) {
            visible = true;
            m.position.set(
              rec.basePosition.x + dr.offset[0],
              rec.basePosition.y + dr.offset[1],
              rec.basePosition.z + dr.offset[2],
            );
          }
        }
      } else if (rec.role === "glue_pad") {
        if (isCurrent) {
          const gp = gluePadMap.get(nName);
          if (gp && gp.padVisible) {
            visible = true;
            padOpacityOverride = gp.padOpacity;
          }
        }
      } else if (rec.role === "glue_bead") {
        if (rec.step < step.n) {
          visible = xray;
          m.geometry.setDrawRange(0, rec.totalIndices);
        } else if (isCurrent) {
          const gb = glueBeadMap.get(nName);
          if (gb && gb.beadVisible) {
            visible = true;
            const triCount = Math.floor((rec.totalIndices / 3) * gb.beadDrawFraction) * 3;
            m.geometry.setDrawRange(0, Math.max(3, triCount));
          }
        }
      }

      m.visible = visible;
      if (rec.edges) rec.edges.visible = visible;

      const isHi = Boolean(
        (hoveredKey && (hoveredKey === nName || hoveredKey === rec.partName || hoveredKey === rec.skuCode)) ||
        (selectedKey && (selectedKey === nName || selectedKey === rec.partName || selectedKey === rec.skuCode)),
      );
      const style = computeMaterialStyle({
        role: rec.role,
        isCurrentStep: isCurrent,
        isHighlighted: isHi,
        skuColor: rec.skuColor,
        naturalColor: rec.naturalColor,
        baseColor: rec.baseColorHex,
        colorMode,
        xray,
      });

      const mat = m.material as THREE.MeshStandardMaterial;
      mat.color.set(style.colorHex);
      mat.opacity = padOpacityOverride !== null ? padOpacityOverride : style.opacity;
      mat.transparent = padOpacityOverride !== null ? true : style.transparent;
      mat.depthWrite = style.depthWrite;
      mat.emissive.set(style.emissiveIntensity > 0 ? style.colorHex : "#000000");
      mat.emissiveIntensity = style.emissiveIntensity;
    }

    if (stepCounter) {
      const pmeta = partMetaByName.get(step.part);
      const badge = pmeta?.sku_code ? `[${pmeta.sku_code}] ` : "";
      stepCounter.textContent = `Шаг ${step.n} из ${payload.steps.length}: ${badge}${step.part}`;
    }
    if (phaseBadge) {
      phaseBadge.textContent = frame.showOnSiteTape
        ? `${frame.phaseLabel} · Замерить по месту`
        : frame.phaseLabel;
    }
    if (scrubber) {
      scrubber.value = String(Math.round(phaseT * 100));
    }
    if (playBtn) {
      playBtn.textContent = playing ? "⏸ Пауза" : "▶ Анимация";
    }
    document.querySelectorAll<HTMLElement>("section.step").forEach((sec) => {
      sec.classList.toggle("active-step", sec.id === `step-${step.n}`);
    });
  };

  const selectStep = (idx: number, autoPlay = true) => {
    currentStepIdx = Math.max(0, Math.min(payload.steps.length - 1, idx));
    phaseT = autoPlay ? 0.0 : 1.0;
    playing = autoPlay;
    applyFrame();
  };

  const focusCurrentStep = () => {
    const step = payload.steps[currentStepIdx];
    const rec = step ? nodes.get(step.part_node) : undefined;
    const fbox = rec ? new THREE.Box3().setFromObject(rec.mesh) : null;
    rig.setPreset("focus", fullBox, fbox);
  };

  // Кнопки управления плеером.
  host.querySelector("[data-role='prev']")?.addEventListener("click", () => selectStep(currentStepIdx - 1, true));
  host.querySelector("[data-role='next']")?.addEventListener("click", () => selectStep(currentStepIdx + 1, true));
  host.querySelector("[data-role='replay']")?.addEventListener("click", () => {
    phaseT = 0.0;
    playing = true;
    applyFrame();
  });
  playBtn?.addEventListener("click", () => {
    if (!playing && phaseT >= 0.99) phaseT = 0.0;
    playing = !playing;
    applyFrame();
  });
  scrubber?.addEventListener("input", () => {
    playing = false;
    phaseT = Number(scrubber.value) / 100;
    applyFrame();
  });
  xrayBtn?.addEventListener("click", () => {
    xray = !xray;
    xrayBtn.classList.toggle("active", xray);
    xrayBtn.setAttribute("aria-pressed", String(xray));
    applyFrame();
  });
  modeSelect?.addEventListener("change", () => {
    colorMode = modeSelect.value as ColorMode;
    applyFrame();
  });
  speedSelect?.addEventListener("change", () => {
    speed = Number(speedSelect.value) || 1.0;
  });
  host.querySelectorAll<HTMLButtonElement>("[data-cam]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const preset = (btn.dataset.cam || "iso") as CameraPreset;
      if (preset === "focus") focusCurrentStep();
      else rig.setPreset(preset, fullBox);
    });
  });

  // Двусторонняя связь со страницей: клик по шагу или бейджу SKU.
  document.querySelectorAll<HTMLElement>("[data-step-jump]").forEach((el) => {
    el.addEventListener("click", () => {
      const stepNum = Number(el.dataset.stepJump);
      if (stepNum >= 1 && stepNum <= payload.steps.length) {
        selectStep(stepNum - 1, true);
        host.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }
    });
  });
  document.querySelectorAll<HTMLElement>("[data-sku-highlight]").forEach((el) => {
    const code = el.dataset.skuHighlight || "";
    el.addEventListener("mouseenter", () => {
      hoveredKey = code;
      applyFrame();
    });
    el.addEventListener("mouseleave", () => {
      hoveredKey = "";
      applyFrame();
    });
  });

  // Наведение и клик по 3D-деталям / шурупам (raycasting).
  const raycaster = new THREE.Raycaster();
  const pointer = new THREE.Vector2();
  const pickAt = (ev: MouseEvent) => {
    const rect = canvas.getBoundingClientRect();
    pointer.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
    pointer.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1;
    raycaster.setFromCamera(pointer, rig.camera);
    const hits = raycaster.intersectObjects(pickables.filter((m) => m.visible), false);
    return hits.length > 0 ? (hits[0].object as THREE.Mesh) : null;
  };
  const nodeIdOf = (mesh: THREE.Mesh | null): string =>
    mesh ? String((mesh.userData as Record<string, unknown>)?.node_id || mesh.name) : "";

  canvas.addEventListener("mousemove", (ev) => {
    const hit = pickAt(ev);
    const hitId = nodeIdOf(hit);
    const rec = hitId ? nodes.get(hitId) : undefined;
    const nextKey = rec ? hitId : "";
    if (nextKey !== hoveredKey) {
      hoveredKey = nextKey;
      applyFrame();
    }
    if (tooltipEl) {
      if (rec) {
        tooltipEl.textContent = rec.tooltip;
        tooltipEl.style.display = "block";
      } else {
        tooltipEl.style.display = "none";
      }
    }
  });
  canvas.addEventListener("click", (ev) => {
    const hit = pickAt(ev);
    selectedKey = nodeIdOf(hit);
    applyFrame();
  });

  // Загружаем встроенный GLB из base64 без единого сетевого запроса.
  const loader = new GLTFLoader();
  const buffer = base64ToArrayBuffer(glbEl.textContent || "");
  loader.parse(
    buffer,
    "",
    (gltf) => {
      gltf.scene.traverse((obj) => {
        if (!(obj instanceof THREE.Mesh)) return;
        const ex = (obj.userData || {}) as Record<string, unknown>;
        const nodeId = String(ex.node_id || obj.name);
        ex.node_id = nodeId;
        const role = (String(ex.role || "part") as NodeRole);
        const step = Number(ex.step || 1);
        const partName = String(ex.part || nodeId);
        const skuCode = String(ex.sku_code || "");
        const skuColor = String(ex.sku_color || "#4E79A7");
        const naturalColor = String(ex.natural_color || skuColor);
        const matName = String(ex.material || "");
        const label = String(ex.label || partName);
        const origMat = obj.material as THREE.MeshStandardMaterial | THREE.MeshStandardMaterial[];
        const origStd = Array.isArray(origMat) ? origMat[0] : origMat;
        const baseColorHex = origStd?.color ? `#${origStd.color.getHexString()}` : skuColor;

        const mat = new THREE.MeshStandardMaterial({
          color: new THREE.Color(baseColorHex),
          roughness: origStd?.roughness ?? 0.72,
          metalness: origStd?.metalness ?? 0.0,
          flatShading: true,
          side: role === "glue_pad" || role === "drill" ? THREE.DoubleSide : THREE.FrontSide,
        });
        obj.material = mat;
        if (Array.isArray(origMat)) origMat.forEach((m) => m.dispose());
        else origMat?.dispose();

        let edges: THREE.LineSegments | null = null;
        if (role === "part") {
          const edgeGeo = new THREE.EdgesGeometry(obj.geometry, 28);
          const edgeMat = new THREE.LineBasicMaterial({ color: 0x26313a, transparent: true, opacity: 0.45 });
          edges = new THREE.LineSegments(edgeGeo, edgeMat);
          obj.add(edges);
        }

        const tooltip = role === "part"
          ? `${skuCode ? `[${skuCode}] ` : ""}${partName}${matName ? ` · ${matName}` : ""}`
          : label;

        const totalIndices = obj.geometry.index
          ? obj.geometry.index.count
          : obj.geometry.attributes.position.count;

        nodes.set(nodeId, {
          mesh: obj,
          edges,
          basePosition: obj.position.clone(),
          baseColorHex,
          role,
          step,
          partName,
          skuCode,
          skuColor,
          naturalColor,
          tooltip,
          totalIndices,
        });
        pickables.push(obj);
      });

      fullBox.setFromObject(gltf.scene);
      if (!fullBox.isEmpty()) {
        fullBox.getCenter(fullCenter);
        pivotGroup.position.copy(fullCenter);
        gltf.scene.position.set(-fullCenter.x, -fullCenter.y, -fullCenter.z);
      }
      pivotGroup.add(gltf.scene);
      fullBox.setFromObject(rootGroup);
      if (!fullBox.isEmpty()) {
        grid.position.z = fullBox.min.z - 0.5;
        rig.setPreset("iso", fullBox);
      }

      // Стартуем на последнем шаге в собранном виде (или с анимацией первого шага).
      selectStep(payload.steps.length - 1, false);

      let lastTs = performance.now();
      const DURATION_SEC = 4.5;
      const tick = (now: number) => {
        const dt = Math.min(0.1, (now - lastTs) / 1000);
        lastTs = now;
        if (playing) {
          phaseT += (dt * speed) / DURATION_SEC;
          if (phaseT >= 1.0) {
            phaseT = 1.0;
            playing = false;
          }
          applyFrame();
        }
        rig.controls.update();
        renderer.render(scene, rig.camera);
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    },
    () => {
      host.classList.add("no-webgl");
    },
  );
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initViewer);
} else {
  initViewer();
}
