/**
 * Камера, OrbitControls и пресеты ракурсов для автономного 3D-плеера инструкции.
 */

import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

export type CameraPreset = "iso" | "front" | "side" | "top" | "focus";

export interface CameraRig {
  camera: THREE.PerspectiveCamera;
  controls: OrbitControls;
  setPreset: (preset: CameraPreset, box: THREE.Box3, focusBox?: THREE.Box3 | null) => void;
}

export function createCameraRig(canvas: HTMLCanvasElement): CameraRig {
  const camera = new THREE.PerspectiveCamera(
    36,
    Math.max(1, canvas.clientWidth) / Math.max(1, canvas.clientHeight),
    0.5,
    50_000,
  );
  camera.up.set(0, 0, 1);

  const controls = new OrbitControls(camera, canvas);
  controls.enableDamping = true;
  controls.dampingFactor = 0.08;
  controls.rotateSpeed = 0.8;
  controls.zoomSpeed = 1.0;
  controls.panSpeed = 0.8;

  const setPreset = (preset: CameraPreset, box: THREE.Box3, focusBox?: THREE.Box3 | null) => {
    const targetBox = preset === "focus" && focusBox && !focusBox.isEmpty() ? focusBox : box;
    const center = new THREE.Vector3();
    const size = new THREE.Vector3();
    targetBox.getCenter(center);
    targetBox.getSize(size);
    const radius = Math.max(size.length() * 0.5, 20);
    const dist = radius / Math.sin(THREE.MathUtils.degToRad(camera.fov * 0.5)) * 1.15;

    let dir = new THREE.Vector3(1.0, -1.2, 0.85);
    if (preset === "front") dir = new THREE.Vector3(0.0, -1.0, 0.12);
    else if (preset === "side") dir = new THREE.Vector3(1.0, 0.0, 0.12);
    else if (preset === "top") dir = new THREE.Vector3(0.0, -0.08, 1.0);
    else if (preset === "focus") dir = new THREE.Vector3(0.85, -1.0, 0.72);

    dir.normalize();
    camera.position.copy(center).addScaledVector(dir, preset === "focus" ? dist * 0.82 : dist);
    controls.target.copy(center);
    controls.update();
  };

  return { camera, controls, setPreset };
}
