import { describe, expect, it } from "vitest";
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import {
  type StepAnimSpec,
  computeMaterialStyle,
  evaluateStepFrame,
  muteHexColor,
} from "../../../guide-viewer/src/animator";

function makeTestGlb(nodeNames: string[]): ArrayBuffer {
  const verts = new Float32Array([0, 0, 0, 10, 0, 0, 0, 10, 0]);
  const idx = new Uint16Array([0, 1, 2]);
  const binRaw = new Uint8Array(verts.byteLength + idx.byteLength + 2);
  binRaw.set(new Uint8Array(verts.buffer), 0);
  binRaw.set(new Uint8Array(idx.buffer), verts.byteLength);
  const binPad = (4 - (binRaw.byteLength % 4)) % 4;
  const bin = new Uint8Array(binRaw.byteLength + binPad);
  bin.set(binRaw, 0);

  const gltf = {
    asset: { version: "2.0" },
    scene: 0,
    scenes: [{ nodes: [0] }],
    nodes: [
      { name: "root", children: nodeNames.map((_, i) => i + 1) },
      ...nodeNames.map((n, i) => ({ name: n, mesh: i, extras: { node_id: n, role: i === 0 ? "part" : "fastener" } })),
    ],
    meshes: nodeNames.map((n) => ({
      name: n,
      primitives: [{ attributes: { POSITION: 0 }, indices: 1 }],
    })),
    accessors: [
      { bufferView: 0, componentType: 5126, count: 3, type: "VEC3", min: [0, 0, 0], max: [10, 10, 0] },
      { bufferView: 1, componentType: 5123, count: 3, type: "SCALAR" },
    ],
    bufferViews: [
      { buffer: 0, byteOffset: 0, byteLength: verts.byteLength, target: 34962 },
      { buffer: 0, byteOffset: verts.byteLength, byteLength: idx.byteLength, target: 34963 },
    ],
    buffers: [{ byteLength: bin.byteLength }],
  };
  const jsonBytes = new TextEncoder().encode(JSON.stringify(gltf));
  const jsonPad = (4 - (jsonBytes.byteLength % 4)) % 4;
  const jsonChunk = new Uint8Array(jsonBytes.byteLength + jsonPad);
  jsonChunk.set(jsonBytes, 0);
  jsonChunk.fill(0x20, jsonBytes.byteLength);

  const total = 12 + 8 + jsonChunk.byteLength + 8 + bin.byteLength;
  const out = new ArrayBuffer(total);
  const dv = new DataView(out);
  const u8 = new Uint8Array(out);
  dv.setUint32(0, 0x46546c67, true);
  dv.setUint32(4, 2, true);
  dv.setUint32(8, total, true);
  dv.setUint32(12, jsonChunk.byteLength, true);
  dv.setUint32(16, 0x4e4f534a, true);
  u8.set(jsonChunk, 20);
  const binOff = 20 + jsonChunk.byteLength;
  dv.setUint32(binOff, bin.byteLength, true);
  dv.setUint32(binOff + 4, 0x004e4942, true);
  u8.set(bin, binOff + 8);
  return out;
}

const sampleStep: StepAnimSpec = {
  n: 3,
  part: "Полка",
  part_node: "part::Полка",
  work_pose_key: "upright",
  lift_vec: [0, 0, 60],
  on_site: "",
  glues: [
    {
      id: "клей_л",
      kind: "glue",
      adhesive: "PVA_D3",
      pattern: "zig_zag",
      label: "Клей ПВА D3",
      area_mm2: 6840,
      glue_grams: 1.2,
      pad_node: "glue_pad::клей_л",
      bead_node: "glue_bead::клей_л",
    },
  ],
  fasteners: [
    {
      id: "шурупы_л",
      kind: "screw",
      label: "Шуруп 4 × 40 мм",
      axis: [0, 0, -1],
      length_mm: 40,
      pilot_d_mm: 2.5,
      threaded: true,
      positions: [
        [19, 45, 88],
        [19, 135, 88],
      ],
      fastener_nodes: ["fastener::шурупы_л::0", "fastener::шурупы_л::1"],
      nut_nodes: [],
      drill_nodes: ["drill::шурупы_л::0", "drill::шурупы_л::1"],
    },
  ],
};

describe("guide-viewer animator", () => {
  it("проходит все 5 фаз: поза → клей → деталь → сверло → вращение и вход шурупа", () => {
    const f0 = evaluateStepFrame(sampleStep, 0.05);
    expect(f0.phase).toBe(0);
    expect(f0.glues[0].beadVisible).toBe(false);
    expect(f0.partVisible).toBe(false);
    expect(f0.fasteners.every((f) => !f.visible)).toBe(true);

    // Фаза 1: прогрессивное выдавливание дорожки клея.
    const f1Mid = evaluateStepFrame(sampleStep, 0.25);
    expect(f1Mid.phase).toBe(1);
    expect(f1Mid.glues[0].padVisible).toBe(true);
    expect(f1Mid.glues[0].beadVisible).toBe(true);
    expect(f1Mid.glues[0].beadDrawFraction).toBeCloseTo(0.5, 2);

    // Фаза 2: плавный спуск детали по вектору вставки.
    const f2Mid = evaluateStepFrame(sampleStep, 0.5);
    expect(f2Mid.phase).toBe(2);
    expect(f2Mid.partVisible).toBe(true);
    expect(f2Mid.partOffset[2]).toBeCloseTo(30, 1);

    // Фаза 3: маркеры направляющего сверления.
    const f3Mid = evaluateStepFrame(sampleStep, 0.725);
    expect(f3Mid.phase).toBe(3);
    expect(f3Mid.partOffset[2]).toBeCloseTo(0, 4);
    expect(f3Mid.drills.every((d) => d.visible)).toBe(true);

    // Фаза 4: вход и вращение шурупов вокруг оси до посадки заподлицо.
    const f4Mid = evaluateStepFrame(sampleStep, 0.88);
    expect(f4Mid.phase).toBe(4);
    expect(f4Mid.drills.every((d) => !d.visible)).toBe(true);
    expect(f4Mid.fasteners[0].visible).toBe(true);
    expect(f4Mid.fasteners[0].offset[2]).toBeGreaterThan(0);
    expect(f4Mid.fasteners[0].spinRad).toBeGreaterThan(0);

    const f4End = evaluateStepFrame(sampleStep, 1.0);
    expect(f4End.fasteners.every((f) => Math.abs(f.offset[2]) < 1e-6)).toBe(true);
    expect(f4End.fasteners[0].spinRad).toBeCloseTo(8 * Math.PI, 4);
  });

  it("переключает X-Ray рентген крепежа и режимы палитры SKU", () => {
    const partSolid = computeMaterialStyle({
      role: "part",
      isCurrentStep: false,
      isHighlighted: false,
      skuColor: "#4E79A7",
      naturalColor: "#b78954",
      baseColor: "#4E79A7",
      colorMode: "sku",
      xray: false,
    });
    expect(partSolid.opacity).toBe(1.0);
    expect(partSolid.depthWrite).toBe(true);
    expect(partSolid.colorHex).toBe(muteHexColor("#4E79A7", 0.22));

    const partXray = computeMaterialStyle({
      role: "part",
      isCurrentStep: false,
      isHighlighted: false,
      skuColor: "#4E79A7",
      naturalColor: "#b78954",
      baseColor: "#4E79A7",
      colorMode: "sku",
      xray: true,
    });
    expect(partXray.transparent).toBe(true);
    expect(partXray.opacity).toBeLessThan(0.4);
    expect(partXray.depthWrite).toBe(false);

    // Шуруп в режиме X-Ray остаётся полностью непрозрачным!
    const screwXray = computeMaterialStyle({
      role: "fastener",
      isCurrentStep: true,
      isHighlighted: false,
      skuColor: "",
      naturalColor: "",
      baseColor: "#333942",
      colorMode: "sku",
      xray: true,
    });
    expect(screwXray.opacity).toBe(1.0);
    expect(screwXray.transparent).toBe(false);
    expect(screwXray.depthWrite).toBe(true);

    // В режиме «Акцент шага» установленная деталь становится серой, а текущая сохраняет SKU-цвет.
    const stepPlaced = computeMaterialStyle({
      role: "part",
      isCurrentStep: false,
      isHighlighted: false,
      skuColor: "#4E79A7",
      naturalColor: "#b78954",
      baseColor: "#4E79A7",
      colorMode: "step",
      xray: false,
    });
    expect(stepPlaced.colorHex).toBe("#9aa3ad");
  });

  it("сохраняет точные node_id с `::` и пробелами после GLTFLoader.parse (не теряет анимации)", async () => {
    const rawIds = [
      "part::Левая опора",
      "fastener::s3::полка_к_левой_опоре::0",
      "drill::s3::полка_к_левой_опоре::0",
      "glue_bead::s3::клей_полка_левая",
    ];
    const glb = makeTestGlb(rawIds);
    const loader = new GLTFLoader();
    const gltf = await new Promise<{ scene: THREE.Group }>((resolve, reject) => {
      loader.parse(glb, "", resolve, reject);
    });
    const found = new Map<string, THREE.Mesh>();
    gltf.scene.traverse((obj) => {
      if (obj instanceof THREE.Mesh) {
        const ex = (obj.userData || {}) as Record<string, unknown>;
        const nodeId = String(ex.node_id || obj.name);
        found.set(nodeId, obj);
      }
    });
    for (const id of rawIds) {
      expect(found.has(id)).toBe(true);
    }
  });
});
