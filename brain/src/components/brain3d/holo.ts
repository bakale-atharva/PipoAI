import * as THREE from "three";

/**
 * The visual system both spheres share (the model's DataSphere and the memory's MemorySphere):
 * theme colours, hairline line and point materials, the hex-mesh core and the etched trace shell,
 * plus the theme and Pause stores the canvases read. Orange is structure and never blooms;
 * red (fire) only ever means live activity.
 */

export type HoloColors = {
  dim: THREE.Color;
  warm: THREE.Color;
  gold: THREE.Color;
  hot: THREE.Color;
  fire: THREE.Color;
  urgent: THREE.Color;
  line: THREE.Color;
  dark: boolean;
};

export function hash(a: number, b: number) {
  let h = Math.imul(a + 0x9e3779b9, 0x85ebca6b) ^ Math.imul(b + 0x27d4eb2f, 0xc2b2ae35);
  h ^= h >>> 15;
  h = Math.imul(h, 0x2c1b3c6d);
  h ^= h >>> 12;
  return (h >>> 0) / 4294967296;
}

/** A string to 0..1, stable across loads. */
export function hashStr(s: string) {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
  return (h >>> 0) / 4294967296;
}

/** Dual of a geodesic sphere: the hex (and 12 pentagon) cell edges, as line-segment positions. */
export function hexShell(r: number, detail: number) {
  const ico = new THREE.IcosahedronGeometry(1, detail);
  const p = ico.getAttribute("position");
  const key = new Map<string, number>();
  const verts: number[] = [];
  for (let i = 0; i < p.count; i++) {
    const k = `${p.getX(i).toFixed(4)},${p.getY(i).toFixed(4)},${p.getZ(i).toFixed(4)}`;
    let v = key.get(k);
    if (v === undefined) key.set(k, (v = key.size));
    verts.push(v);
  }
  const cent: THREE.Vector3[] = [];
  const edges = new Map<string, number[]>();
  for (let f = 0; f < p.count / 3; f++) {
    cent.push(
      new THREE.Vector3()
        .add(new THREE.Vector3().fromBufferAttribute(p, 3 * f))
        .add(new THREE.Vector3().fromBufferAttribute(p, 3 * f + 1))
        .add(new THREE.Vector3().fromBufferAttribute(p, 3 * f + 2))
        .normalize()
        .multiplyScalar(r),
    );
    for (let e = 0; e < 3; e++) {
      const a = verts[3 * f + e], b = verts[3 * f + ((e + 1) % 3)];
      const k = a < b ? `${a}_${b}` : `${b}_${a}`;
      const list = edges.get(k) ?? [];
      list.push(f);
      edges.set(k, list);
    }
  }
  ico.dispose();
  const out: number[] = [];
  for (const fs of edges.values()) if (fs.length === 2) out.push(...cent[fs[0]].toArray(), ...cent[fs[1]].toArray());
  return out;
}

/** Wandering circuit traces over a sphere: mostly along latitude, 45-degree jogs, pads at the ends. */
export function shellTraces(r: number, n: number) {
  const pos: number[] = [];
  const alpha: number[] = [];
  const pads: number[] = [];
  const xyz = (lon: number, lat: number) => [Math.cos(lat) * Math.cos(lon) * r, Math.sin(lat) * r, Math.cos(lat) * Math.sin(lon) * r];
  const step = 0.028;
  for (let w = 0; w < n; w++) {
    let lon = hash(w, 1) * Math.PI * 2;
    let lat = Math.asin((hash(w, 2) - 0.5) * 1.9);
    // patchy, like etched panels: skip walks that start in a quiet patch
    if (Math.sin(lon * 3 + 1.3) * Math.sin(lat * 4 + 0.7) + hash(w, 3) * 0.9 < 0.1) continue;
    let dl = hash(w, 4) < 0.5 ? 1 : -1; // along latitude
    let dv = 0; // -1, 0, 1: up/down jog
    const steps = 5 + Math.floor(hash(w, 5) * 16);
    const a = 0.12 + 0.3 * hash(w, 6);
    pads.push(...xyz(lon, lat));
    for (let s = 0; s < steps; s++) {
      const t = hash(w * 31 + s, 7);
      if (dv !== 0 && t < 0.55) dv = 0; // jogs are short
      else if (dv === 0 && t < 0.22) dv = hash(w * 31 + s, 8) < 0.5 ? 1 : -1;
      if (t > 0.97) dl = -dl;
      const nlon = lon + (dl * step) / Math.max(0.25, Math.cos(lat));
      const nlat = Math.max(-1.35, Math.min(1.35, lat + dv * step));
      pos.push(...xyz(lon, lat), ...xyz(nlon, nlat));
      alpha.push(a, a);
      lon = nlon;
      lat = nlat;
    }
    pads.push(...xyz(lon, lat));
  }
  return { pos, alpha, pads };
}

// ----------------------------------------------------------------------------- materials
const LINE_VS = /* glsl */ `
  attribute float aA; varying float vA;
  void main() { vA = aA; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`;
const LINE_FS = /* glsl */ `
  uniform vec3 uColor; uniform float uOpacity; uniform float uGlow; varying float vA;
  void main() { if (vA <= 0.0) discard; gl_FragColor = vec4(uColor * (1.0 + uGlow * 1.6 * vA), min(1.0, vA * uOpacity)); }`;
const POINT_VS = /* glsl */ `
  attribute float aL; uniform float uPx; uniform float uSize; varying float vL;
  void main() {
    vL = aL;
    vec4 mv = modelViewMatrix * vec4(position, 1.0);
    gl_PointSize = aL <= 0.0 ? 0.0 : uPx * uSize * (0.4 + 0.6 * aL) * (5.5 / -mv.z);
    gl_Position = projectionMatrix * mv;
  }`;
const POINT_FS = /* glsl */ `
  uniform vec3 uColor; uniform float uGlow; varying float vL;
  void main() {
    float d = length(gl_PointCoord - 0.5);
    if (d > 0.5 || vL <= 0.0) discard;
    gl_FragColor = vec4(uColor * (1.0 + uGlow * 2.0 * vL), vL * smoothstep(0.5, 0.1, d));
  }`;

/** Hairline segments with a per-vertex alpha (aA); uGlow > 0 lets bright ones bloom. */
export function lineMat(opacity: number) {
  return new THREE.ShaderMaterial({
    vertexShader: LINE_VS,
    fragmentShader: LINE_FS,
    transparent: true,
    depthWrite: false,
    uniforms: { uColor: { value: new THREE.Color() }, uOpacity: { value: opacity }, uGlow: { value: 0 } },
  });
}

/** Soft round points with a per-point life (aL, 0 = hidden). */
export function pointMat(size: number) {
  return new THREE.ShaderMaterial({
    vertexShader: POINT_VS,
    fragmentShader: POINT_FS,
    transparent: true,
    depthWrite: false,
    uniforms: { uColor: { value: new THREE.Color() }, uGlow: { value: 0 }, uPx: { value: 1 }, uSize: { value: size } },
  });
}

/** A pooled point cloud: positions plus a per-point life 0..1 (0 = hidden). */
export function pointCloud(n: number, mat: THREE.ShaderMaterial) {
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(new Float32Array(n * 3), 3));
  g.setAttribute("aL", new THREE.BufferAttribute(new Float32Array(n), 1));
  const p = new THREE.Points(g, mat);
  p.frustumCulled = false;
  p.raycast = () => {};
  return p;
}

/** Line segments from flat positions and one alpha for all. Not pickable. */
export function lines(pos: number[], alpha: number | number[], mat: THREE.ShaderMaterial) {
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute("aA", new THREE.Float32BufferAttribute(typeof alpha === "number" ? new Array(pos.length / 3).fill(alpha) : alpha, 1));
  const ls = new THREE.LineSegments(g, mat);
  ls.raycast = () => {};
  return ls;
}

// ----------------------------------------------------------------------------- theme and pause stores
export const subTheme = (cb: () => void) => {
  const mo = new MutationObserver(cb);
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
  return () => mo.disconnect();
};
export const getDark = () => document.documentElement.classList.contains("dark");
// motion is always on (the user's choice, whatever the OS asks); a Pause button, remembered per device
const PKEY = "pipo.brain.paused";
const PEVT = "pipo-brain-pause";
export const subPause = (cb: () => void) => {
  window.addEventListener("storage", cb);
  window.addEventListener(PEVT, cb);
  return () => {
    window.removeEventListener("storage", cb);
    window.removeEventListener(PEVT, cb);
  };
};
export const getPaused = () => localStorage.getItem(PKEY) === "1";
export const setPaused = (v: boolean) => {
  localStorage.setItem(PKEY, v ? "1" : "0");
  window.dispatchEvent(new Event(PEVT));
};
export const no = () => false;

// Asked once per page load: browsers (phones especially) cap live WebGL contexts at ~8-16,
// so a fresh test context on every mount used up the budget and the check started saying
// "no WebGL" on a phone that drew the brain moments before. The test context is released
// at once. Once WebGL has worked, it's "yes" for the rest of the visit.
let webglOk: boolean | null = null;
export function hasWebGL() {
  if (webglOk) return true;
  try {
    const c = document.createElement("canvas");
    const gl = (c.getContext("webgl2") || c.getContext("webgl")) as WebGLRenderingContext | null;
    if (gl) {
      gl.getExtension("WEBGL_lose_context")?.loseContext();
      webglOk = true;
      return true;
    }
    // no context right now: only say "no WebGL" if the browser has no WebGL at all
    return typeof WebGLRenderingContext !== "undefined" ? true : (webglOk = false);
  } catch {
    return false;
  }
}

/** Any CSS colour (oklch included) to a THREE.Color, through a 1-px canvas. */
function cssColor(v: string, ctx: CanvasRenderingContext2D) {
  ctx.clearRect(0, 0, 1, 1);
  ctx.fillStyle = "#000";
  ctx.fillStyle = v;
  ctx.fillRect(0, 0, 1, 1);
  const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
  return new THREE.Color(r / 255, g / 255, b / 255);
}

export function readColors(dark: boolean): HoloColors {
  const cs = getComputedStyle(document.documentElement);
  const ctx = document.createElement("canvas").getContext("2d", { willReadFrequently: true })!;
  const c = (name: string, fallback: string) => cssColor(cs.getPropertyValue(name).trim() || fallback, ctx);
  return {
    dim: c("--holo-dim", "#5a3a12"),
    warm: c("--holo-1", "#ffb347"),
    gold: c("--holo-2", "#ffd27a"),
    hot: c("--holo-hot", "#fff3d6"),
    fire: c("--holo-fire", "#ff2a2a"),
    urgent: c("--destructive", "#e5484d"),
    line: c("--holo-line", "#c9852f"),
    dark,
  };
}
