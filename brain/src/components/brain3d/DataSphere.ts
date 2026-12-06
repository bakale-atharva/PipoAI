import * as THREE from "three";
import { Engine, type EngineData, type Layout, type StepOut, type TokenIn } from "./engine";
import { hash, hexShell, lineMat, pointCloud, pointMat, shellTraces, type HoloColors } from "./holo";

export type { HoloColors };

/**
 * The compute brain as a living circuit gyroscope (an original procedural design in the style of
 * holographic "circuit sphere" AI cores): a hex-mesh core inside, a thin shell of circuit traces
 * outside, and between them every layer of the model as one band of circuit traces, L00 innermost,
 * each band spinning, precessing and nodding on its own axis, faster while tokens flow. Every
 * helper (expert) is one tile of trace on its layer's band, and rides it; tiles join end to end,
 * so a band reads as continuous wandering wires with pads where they break.
 *
 * A helper's trace reads by shape and colour, never colour alone:
 *   dashed, dim, no pads   weights only on the SSD
 *   solid orange, pads     weights in RAM
 *   yellow                 picked lately (heat)
 *   electric red           working now: a token is using it (thickens, glows, lifts off the band, sparks)
 * Each token also sends a red shockwave out band by band, and bright heads run along its path.
 * Red only ever means real work: idle life (breathing, a scan sweep, glints) is orange.
 * A plain three.js group with methods, mounted by R3F.
 */

/** What the HUD reads, refreshed every frame (no allocation). */
export type HudState = { front: number; L: number; firing: number; strip: number[][] | null; start: number[] };

const R_CORE = 0.42;
const R_OUT = 1.14;
const MAX_ARCS = 6000;
const MAX_HEADS = 800;
const MAX_SPARKS = 2000;
const SPARK_LIFE = 0.45;
const MAX_WAVES = 12;

export const ringRadius = (l: number, L: number) => R_CORE + (R_OUT - R_CORE) * ((l + 0.5) / L);

type RingDef = {
  r: number;
  rows: number;
  w: number;
  h: number;
  tilt0: number; // mean tilt off horizontal
  amp: number; // nod amplitude
  nodW: number;
  nodPh: number;
  phi: number; // which way it leans (precesses)
  prec: number;
  spin: number;
  angle: number; // spin angle so far
};

/** Blocks on rings, in ring-local space (ring plane = XZ, axis = Y). */
function layoutRings(L: number, E: number, moe: boolean) {
  const counts: number[] = [];
  const start: number[] = [];
  const rings: RingDef[] = [];
  let total = 0;
  for (let l = 0; l < L; l++) {
    const k = moe ? E : Math.round(24 + 110 * ((l + 0.5) / L));
    const r = ringRadius(l, L);
    const w = 0.014 + 0.012 * r;
    const rows = Math.max(1, Math.ceil((k * w * 1.35) / (2 * Math.PI * r)));
    counts.push(k);
    start.push(total);
    total += k;
    const sign = l % 2 ? 1 : -1;
    rings.push({
      r,
      rows,
      w,
      h: w * 0.62,
      tilt0: (hash(l, 1) - 0.5) * 2.0,
      amp: 0.15 + 0.25 * hash(l, 5),
      nodW: 0.15 + 0.25 * hash(l, 6),
      nodPh: hash(l, 7) * Math.PI * 2,
      phi: hash(l, 2) * Math.PI * 2,
      prec: (0.03 + 0.09 * hash(l, 8)) * -sign,
      spin: (0.12 + 0.3 * hash(l, 3)) * sign,
      angle: hash(l, 4) * Math.PI * 2,
    });
  }
  const local = new Float32Array(total * 3);
  // per-tile trace code, bits: 1 entry lane, 2 exit lane, 4 pad at start, 8 pad at end, 16 stub, 32 stub up
  const seeds = new Float32Array(total);
  const mats: THREE.Matrix4[] = [];
  const m = new THREE.Matrix4();
  const east = new THREE.Vector3(), up = new THREE.Vector3(0, 1, 0), out = new THREE.Vector3();
  for (let l = 0; l < L; l++) {
    const { r, rows, h } = rings[l];
    const k = counts[l];
    const per = Math.ceil(k / rows);
    const tw = (2 * Math.PI * r) / per; // tiles abut along the band, so the traces join up
    const th = h * 1.7;
    for (let e = 0; e < k; e++) {
      const row = Math.floor(e / per);
      const j = e % per;
      const inRow = Math.min(per, k - row * per);
      const partial = inRow < per;
      const a = ((j + (row % 2) * 0.5) / per) * Math.PI * 2;
      const y = (row - (rows - 1) / 2) * th;
      const i = start[l] + e;
      // lanes and breaks live on tile boundaries, shared by neighbours: boundary b of this row
      const lane = (b: number) => (hash(l * 977 + row, 300 + (b % inRow)) < 0.5 ? 1 : 0);
      const gap = (b: number) => (partial && (b === 0 || b === inRow)) || hash(l * 977 + row, 900 + (b % inRow)) < 0.13;
      const stub = hash(i, 17) < 0.2;
      seeds[i] = lane(j) + 2 * lane(j + 1) + (gap(j) ? 4 : 0) + (gap(j + 1) ? 8 : 0) + (stub ? 16 : 0) + (stub && hash(i, 19) < 0.5 ? 32 : 0);
      local.set([Math.cos(a) * r, y, Math.sin(a) * r], 3 * i);
      out.set(Math.cos(a), 0, Math.sin(a));
      east.set(-Math.sin(a), 0, Math.cos(a));
      m.makeBasis(east.clone().multiplyScalar(tw), up.clone().multiplyScalar(th), out);
      m.setPosition(local[3 * i], y, local[3 * i + 2]);
      mats.push(m.clone());
    }
  }
  const layout: Layout = { L, counts, start, positions: new Float32Array(local) };
  return { layout, rings, local, mats, seeds };
}

// ----------------------------------------------------------------------------- shaders
const BLOCK_VS = /* glsl */ `
  attribute float aRes; attribute float aHeat; attribute float aFire; attribute float aDem; attribute float aSel; attribute float aIdle; attribute float aSeed;
  uniform float uScan;
  varying vec2 vUv; varying float vRes; varying float vHeat; varying float vFire; varying float vDem; varying float vSel; varying float vVis; varying float vIdle; varying float vScan; varying float vSeed;
  void main() {
    vUv = uv; vRes = aRes; vHeat = aHeat; vFire = aFire; vDem = aDem; vSel = aSel; vIdle = aIdle; vSeed = aSeed;
    vec3 c = instanceMatrix[3].xyz;
    vec3 n = normalize(instanceMatrix[2].xyz);
    float s = 1.0 + 0.12 * aFire + 0.5 * aSel;
    // working blocks lift off the ring, outwards
    vec3 p = (instanceMatrix * vec4(position * s, 1.0)).xyz + n * 0.04 * aFire;
    vec4 wp = modelMatrix * vec4(p, 1.0);
    vScan = exp(-pow((wp.y - uScan) / 0.05, 2.0));
    vec4 mv = viewMatrix * wp;
    vec3 vn = normalize((modelViewMatrix * vec4(c, 0.0)).xyz);
    float face = dot(vn, normalize(-mv.xyz));
    vVis = mix(0.3, 1.0, smoothstep(-0.3, 0.3, face));
    gl_Position = projectionMatrix * mv;
  }`;
const BLOCK_FS = /* glsl */ `
  uniform vec3 cDim; uniform vec3 cWarm; uniform vec3 cGold; uniform vec3 cHot; uniform vec3 cFire; uniform vec3 cUrgent;
  uniform float uGlow; uniform float uBreath;
  varying vec2 vUv; varying float vRes; varying float vHeat; varying float vFire; varying float vDem; varying float vSel; varying float vVis; varying float vIdle; varying float vScan; varying float vSeed;
  float bit(float b) { return mod(floor(vSeed / b + 0.01), 2.0); }
  float seg(vec2 p, vec2 a, vec2 b) { vec2 pa = p - a, ba = b - a; float h = clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0); return length(pa - ba * h); }
  void main() {
    // the tile's piece of circuit, drawn in screen pixels so wires stay hairline-crisp at any zoom
    vec2 px = 1.0 / max(fwidth(vUv), vec2(1e-5));
    vec2 P = vUv * px;
    float yi = mix(0.3, 0.7, bit(1.0)), yo = mix(0.3, 0.7, bit(2.0));
    bool p0 = bit(4.0) > 0.5, p1 = bit(8.0) > 0.5;
    vec2 A = vec2(p0 ? 0.14 : -0.01, yi) * px, B = vec2(0.38, yi) * px, C = vec2(0.62, yo) * px, D = vec2(p1 ? 0.86 : 1.01, yo) * px;
    float d = min(min(seg(P, A, B), seg(P, B, C)), seg(P, C, D));
    float pad = 1e5;
    if (p0) pad = abs(length(P - A) - 1.5);
    if (p1) pad = min(pad, abs(length(P - D) - 1.5));
    if (bit(16.0) > 0.5) {
      vec2 S0 = vec2(0.72, yo) * px, S1 = vec2(0.84, yo + (bit(32.0) > 0.5 ? 0.22 : -0.22)) * px;
      d = min(d, seg(P, S0, S1));
      pad = min(pad, abs(length(P - S1) - 1.2));
    }

    float filled = smoothstep(0.35, 0.65, vRes);     // RAM: solid wire with pads; SSD only: dashed, no pads
    float f = max(vFire, vSel);
    float on = smoothstep(0.0, 0.3, f);
    float hw = mix(0.4, 0.65, filled) + 0.5 * on + 0.8 * vSel;
    float dash = mix(step(fract(vUv.x * 4.0), 0.55), 1.0, max(filled, on));
    float wire = (1.0 - smoothstep(hw - 0.5, hw + 0.6, d)) * dash;
    float pads = (1.0 - smoothstep(0.3, 1.0, pad)) * max(filled, on);
    float cover = max(wire, pads);
    if (cover < 0.02) discard;

    vec3 col = mix(cDim, cWarm, smoothstep(0.0, 0.6, vRes));
    col = mix(col, cGold, vHeat);
    float a = mix(0.45, 0.95, filled) * mix(0.8, 1.0, vHeat) * uBreath;
    // idle life, orange only: a scan line and glints
    col = mix(col, cHot, 0.5 * vScan + 0.7 * vIdle);
    a = min(1.0, a + 0.35 * vScan + 0.6 * vIdle);
    if (vDem > 0.5) { col = cUrgent; a = 0.95; }
    col = mix(col, cFire, on);
    a = mix(a * vVis, 1.0, on);
    // above 1.0 only while working or selected: the bloom picks out exactly those
    gl_FragColor = vec4(col * (1.0 + uGlow * 1.3 * f), a * cover);
  }`;
type BlockAttrs = Record<"aRes" | "aHeat" | "aFire" | "aDem" | "aSel" | "aIdle", THREE.InstancedBufferAttribute>;

const Y = new THREE.Vector3(0, 1, 0);

export class DataSphere {
  readonly group = new THREE.Group();
  readonly engine: Engine;
  readonly hud: HudState;
  private rings: THREE.Group[] = [];
  private defs: RingDef[];
  private blockMat: THREE.ShaderMaterial;
  private blockAttrs: BlockAttrs[] = [];
  private local: Float32Array;
  private prev: Float32Array;
  private sel: Float32Array;
  private idle: Float32Array;
  private guideMat: THREE.ShaderMaterial;
  private arcs: THREE.LineSegments;
  private arcMat: THREE.ShaderMaterial;
  private heads: THREE.Points;
  private headMat: THREE.ShaderMaterial;
  private sparks: THREE.Points;
  private sparkMat: THREE.ShaderMaterial;
  private sVel = new Float32Array(MAX_SPARKS * 3);
  private sNext = 0;
  private sparksOn = true;
  private waves: THREE.LineLoop[] = [];
  private waveMats: THREE.ShaderMaterial[] = [];
  private core = new THREE.Group();
  private coreMats: THREE.MeshBasicMaterial[] = [];
  private hexA: THREE.LineSegments;
  private hexB: THREE.LineSegments;
  private hexMat: THREE.ShaderMaterial;
  private shell = new THREE.Group();
  private shellMat: THREE.ShaderMaterial;
  private padMat: THREE.ShaderMaterial;
  private needle: THREE.LineSegments;
  private out: StepOut = { events: [], heads: new Float32Array(MAX_HEADS * 3), nHeads: 0, fronts: [], front: -1, strip: null };
  private selected = -1;
  private agitation = 0;
  private time = 0;
  private glintAcc = 0;
  private qa = new THREE.Quaternion();
  private qb = new THREE.Quaternion();
  private axis = new THREE.Vector3();
  private v = new THREE.Vector3();
  private qInv = new THREE.Quaternion();

  constructor(L: number, E: number, private readonly moe: boolean) {
    const { layout, rings, local, mats, seeds } = layoutRings(L, E, moe);
    this.engine = new Engine(layout);
    this.defs = rings;
    this.local = local;
    this.prev = new Float32Array(local.length);
    this.sel = new Float32Array(this.engine.n);
    this.idle = new Float32Array(this.engine.n);
    this.hud = { front: -1, L, firing: 0, strip: null, start: layout.start };

    this.blockMat = new THREE.ShaderMaterial({
      vertexShader: BLOCK_VS,
      fragmentShader: BLOCK_FS,
      transparent: true,
      depthWrite: false,
      side: THREE.DoubleSide,
      uniforms: {
        cDim: { value: new THREE.Color() },
        cWarm: { value: new THREE.Color() },
        cGold: { value: new THREE.Color() },
        cHot: { value: new THREE.Color() },
        cFire: { value: new THREE.Color() },
        cUrgent: { value: new THREE.Color() },
        uGlow: { value: 0 },
        uBreath: { value: 1 },
        uScan: { value: 99 },
      },
    });
    this.guideMat = lineMat(1);
    const quad = new THREE.PlaneGeometry(1, 1);

    for (let l = 0; l < L; l++) {
      const ring = new THREE.Group();
      const d = rings[l];
      const s = layout.start[l], k = layout.counts[l];
      const geo = quad.clone();
      const view = (arr: Float32Array) => new THREE.InstancedBufferAttribute(arr.subarray(s, s + k), 1);
      const at: BlockAttrs = {
        aRes: view(this.engine.resShown),
        aHeat: view(this.engine.heatShown),
        aFire: view(this.engine.fire),
        aDem: view(this.engine.demoted),
        aSel: view(this.sel),
        aIdle: view(this.idle),
      };
      for (const [name, a] of Object.entries(at)) geo.setAttribute(name, a);
      geo.setAttribute("aSeed", new THREE.InstancedBufferAttribute(seeds.subarray(s, s + k), 1));
      const mesh = new THREE.InstancedMesh(geo, this.blockMat, k);
      for (let e = 0; e < k; e++) mesh.setMatrixAt(e, mats[s + e]);
      mesh.frustumCulled = false;
      mesh.userData.layer = l;
      ring.add(mesh);

      // a hairline guide along the ring's edges, broken, so each layer reads as one ring even when idle
      const gp: number[] = [];
      const ga: number[] = [];
      const R = d.r + 0.004;
      const half = (d.rows * d.h * 1.7) / 2 + 0.006;
      for (let i = 0; i < 128; i++) {
        if (hash(l, 50 + i) < 0.25) continue;
        const a0 = (i / 128) * Math.PI * 2, a1 = ((i + 0.8) / 128) * Math.PI * 2;
        for (const yy of d.rows > 1 ? [-half, half] : [-half]) {
          gp.push(Math.cos(a0) * R, yy, Math.sin(a0) * R, Math.cos(a1) * R, yy, Math.sin(a1) * R);
          ga.push(0.18, 0.18);
        }
      }
      const gg = new THREE.BufferGeometry();
      gg.setAttribute("position", new THREE.Float32BufferAttribute(gp, 3));
      gg.setAttribute("aA", new THREE.Float32BufferAttribute(ga, 1));
      const guide = new THREE.LineSegments(gg, this.guideMat);
      guide.raycast = () => {};
      ring.add(guide);

      this.group.add(ring);
      this.rings.push(ring);
      this.blockAttrs.push(at);
    }
    quad.dispose();
    this.orient(0);
    this.updatePositions();
    this.prev.set(this.engine.layout.positions);

    // token paths, with a bright head running along each growing segment
    const ag = new THREE.BufferGeometry();
    ag.setAttribute("position", new THREE.BufferAttribute(new Float32Array(MAX_ARCS * 6), 3));
    ag.setAttribute("aA", new THREE.BufferAttribute(new Float32Array(MAX_ARCS * 2), 1));
    ag.setDrawRange(0, 0);
    this.arcMat = lineMat(0.6);
    this.arcs = new THREE.LineSegments(ag, this.arcMat);
    this.arcs.frustumCulled = false;
    this.arcs.raycast = () => {};
    this.group.add(this.arcs);
    this.headMat = pointMat(5);
    this.heads = pointCloud(MAX_HEADS, this.headMat);
    this.group.add(this.heads);
    this.sparkMat = pointMat(3);
    this.sparks = pointCloud(MAX_SPARKS, this.sparkMat);
    this.group.add(this.sparks);

    // shockwaves: thin circles facing the camera, one per token in flight
    const circle = new THREE.BufferGeometry();
    const cp: number[] = [];
    const ca: number[] = [];
    for (let i = 0; i < 96; i++) {
      const a = (i / 96) * Math.PI * 2;
      cp.push(Math.cos(a), Math.sin(a), 0);
      ca.push(1);
    }
    circle.setAttribute("position", new THREE.Float32BufferAttribute(cp, 3));
    circle.setAttribute("aA", new THREE.Float32BufferAttribute(ca, 1));
    for (let i = 0; i < MAX_WAVES; i++) {
      const mat = lineMat(0);
      const w = new THREE.LineLoop(circle, mat);
      w.visible = false;
      w.raycast = () => {};
      this.waves.push(w);
      this.waveMats.push(mat);
      this.group.add(w);
    }

    // the core: a point of light inside two counter-turning hex-mesh shells; pulses with the token rate
    const ballMat = new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.9, depthWrite: false, toneMapped: false });
    this.coreMats.push(ballMat);
    const ball = new THREE.Mesh(new THREE.SphereGeometry(0.035, 20, 14), ballMat);
    ball.raycast = () => {};
    this.core.add(ball);
    this.hexMat = lineMat(1);
    const hexLines = (r: number, detail: number, a: number) => {
      const p = hexShell(r, detail);
      const g = new THREE.BufferGeometry();
      g.setAttribute("position", new THREE.Float32BufferAttribute(p, 3));
      g.setAttribute("aA", new THREE.Float32BufferAttribute(new Array(p.length / 3).fill(a), 1));
      const ls = new THREE.LineSegments(g, this.hexMat);
      ls.raycast = () => {};
      this.core.add(ls);
      return ls;
    };
    this.hexA = hexLines(0.14, 4, 0.32);
    this.hexB = hexLines(0.24, 6, 0.22);
    this.group.add(this.core);

    // the shell: etched circuit traces over a sphere just outside the outer layer, pads at the ends
    const st = shellTraces(R_OUT + 0.1, 420);
    const sg = new THREE.BufferGeometry();
    sg.setAttribute("position", new THREE.Float32BufferAttribute(st.pos, 3));
    sg.setAttribute("aA", new THREE.Float32BufferAttribute(st.alpha, 1));
    this.shellMat = lineMat(1);
    const traces = new THREE.LineSegments(sg, this.shellMat);
    traces.raycast = () => {};
    this.shell.add(traces);
    this.padMat = pointMat(1.6);
    const pg = new THREE.BufferGeometry();
    pg.setAttribute("position", new THREE.Float32BufferAttribute(st.pads, 3));
    pg.setAttribute("aL", new THREE.Float32BufferAttribute(new Array(st.pads.length / 3).fill(0.5), 1));
    const pads = new THREE.Points(pg, this.padMat);
    pads.raycast = () => {};
    this.shell.add(pads);

    // the needle: a bundle of fine concentric circles in one plane, so it turns edge-on to a blade
    const np: number[] = [];
    const na: number[] = [];
    for (let c = 0; c < 5; c++) {
      const r = R_OUT + 0.17 + c * 0.006;
      for (let i = 0; i < 160; i++) {
        if (hash(c, 600 + i) < 0.08) continue;
        const a0 = (i / 160) * Math.PI * 2, a1 = ((i + 1) / 160) * Math.PI * 2;
        np.push(Math.cos(a0) * r, 0, Math.sin(a0) * r, Math.cos(a1) * r, 0, Math.sin(a1) * r);
        na.push(0.3, 0.3);
      }
    }
    const ng = new THREE.BufferGeometry();
    ng.setAttribute("position", new THREE.Float32BufferAttribute(np, 3));
    ng.setAttribute("aA", new THREE.Float32BufferAttribute(na, 1));
    this.needle = new THREE.LineSegments(ng, this.shellMat);
    this.needle.raycast = () => {};
    this.needle.rotation.set(1.1, 0, 0.5);
    this.shell.add(this.needle);
    this.group.add(this.shell);
  }

  /** Gyroscope: each ring spins about its own axis, which nods and precesses. */
  private orient(t: number) {
    for (let l = 0; l < this.rings.length; l++) {
      const d = this.defs[l];
      const tilt = d.tilt0 + d.amp * Math.sin(t * d.nodW + d.nodPh);
      this.axis.set(Math.cos(d.phi), 0, Math.sin(d.phi));
      this.qa.setFromAxisAngle(this.axis, tilt);
      this.qb.setFromAxisAngle(Y, d.angle);
      this.rings[l].quaternion.copy(this.qa).multiply(this.qb);
    }
  }

  /** Group-space block positions, for the trails, sparks and nearest-pick links. */
  private updatePositions() {
    const P = this.engine.layout.positions;
    const { start, counts } = this.engine.layout;
    for (let l = 0; l < this.rings.length; l++) {
      const ring = this.rings[l];
      ring.updateMatrix();
      for (let i = start[l]; i < start[l] + counts[l]; i++) {
        this.v.fromArray(this.local, 3 * i).applyMatrix4(ring.matrix).toArray(P, 3 * i);
      }
    }
  }

  setColors(c: HoloColors, bloom: boolean) {
    const blend = c.dark ? THREE.AdditiveBlending : THREE.NormalBlending;
    const u = this.blockMat.uniforms;
    u.cDim.value.copy(c.dim);
    u.cWarm.value.copy(c.warm);
    u.cGold.value.copy(c.gold);
    u.cHot.value.copy(c.hot);
    u.cFire.value.copy(c.fire);
    u.cUrgent.value.copy(c.urgent);
    u.uGlow.value = bloom ? 1 : 0;
    for (const m of [this.arcMat, this.headMat, this.sparkMat, ...this.waveMats]) {
      m.uniforms.uColor.value.copy(c.fire);
      m.uniforms.uGlow.value = bloom ? 1 : 0;
    }
    this.guideMat.uniforms.uColor.value.copy(c.line);
    // structure is orange and never blooms (uGlow stays 0)
    this.hexMat.uniforms.uColor.value.copy(c.warm);
    this.shellMat.uniforms.uColor.value.copy(c.warm);
    this.padMat.uniforms.uColor.value.copy(c.hot);
    for (const mat of [this.blockMat, this.arcMat, this.guideMat, this.headMat, this.sparkMat, ...this.waveMats, this.hexMat, this.shellMat, this.padMat]) {
      mat.blending = blend;
      mat.needsUpdate = true;
    }
    this.coreMats.forEach((m) => {
      m.color.copy(c.hot).multiplyScalar(bloom ? 1.6 : 1);
      m.blending = blend;
      m.needsUpdate = true;
    });
  }

  setPixelRatio(px: number) {
    this.headMat.uniforms.uPx.value = px;
    this.sparkMat.uniforms.uPx.value = px;
    this.padMat.uniforms.uPx.value = px;
  }

  /** Effects that can be shed on slow devices. */
  setEffects({ sparks }: { sparks: boolean }) {
    this.sparksOn = sparks;
    if (!sparks) {
      (this.sparks.geometry.getAttribute("aL") as THREE.BufferAttribute).array.fill(0);
      this.sparks.geometry.getAttribute("aL").needsUpdate = true;
    }
  }

  setData(d: EngineData, paused: boolean) {
    this.engine.setData(d, paused);
    for (const a of this.blockAttrs) a.aDem.needsUpdate = true;
  }

  addTokens(tokens: TokenIn[], topk: number, arrival: number) {
    this.engine.addTokens(tokens, topk, arrival);
  }

  /** The helper a pointer hit: global index from the ring mesh and its instance id, or -1. */
  hit(object: THREE.Object3D, instanceId: number | undefined): number {
    const layer = object.userData.layer as number | undefined;
    if (instanceId === undefined || layer === undefined) return -1;
    return this.engine.layout.start[layer] + instanceId;
  }

  select(i: number) {
    this.sel.fill(0);
    this.selected = i;
    if (i >= 0 && i < this.sel.length) this.sel[i] = 1;
    for (const a of this.blockAttrs) a.aSel.needsUpdate = true;
  }

  get selectedIndex() {
    return this.selected;
  }

  /** One frame. `rate` = live tokens per second; `camera` turns the shockwaves to face the viewer. */
  tick(now: number, dt: number, paused: boolean, rate: number, camera: THREE.Camera): boolean {
    const P = this.engine.layout.positions;
    if (!paused) {
      this.time += dt;
      // agitation: 1x idle, up to 2.6x while tokens flow
      this.agitation += (Math.min(1, rate / 10) - this.agitation) * Math.min(1, dt * 1.2);
      const k = 1 + 1.6 * this.agitation;
      for (const d of this.defs) {
        d.angle += d.spin * dt * k;
        d.phi += d.prec * dt * k;
      }
      this.prev.set(P);
      this.orient(this.time * (0.8 + 0.6 * this.agitation));
      this.updatePositions();
      this.group.rotation.y += 0.04 * dt * k;

      const busy = this.agitation > 0.15;
      this.core.children[0].scale.setScalar(1 + 0.14 * Math.sin(this.time * (busy ? 2 + rate * 0.4 : 1.3)));
      this.hexA.rotation.y += dt * (0.35 + rate * 0.05);
      this.hexA.rotation.x += dt * 0.12;
      this.hexB.rotation.y -= dt * (0.18 + rate * 0.03);
      this.shell.rotation.y -= 0.03 * dt * k;
      this.shell.rotation.x = 0.12 * Math.sin(this.time * 0.07);
      this.needle.rotation.y += 0.25 * dt * k;
      this.needle.rotation.x += 0.05 * dt * k;

      // idle life (orange): breathing, a scan sweep every 7 s, glints on resident helpers
      const u = this.blockMat.uniforms;
      u.uBreath.value = 0.85 + 0.15 * Math.sin(this.time * Math.PI * 2 * 0.2);
      this.shellMat.uniforms.uOpacity.value = 0.75 + 0.25 * Math.sin(this.time * Math.PI * 2 * 0.2 + 1);
      this.hexMat.uniforms.uOpacity.value = 0.8 + 0.2 * Math.sin(this.time * (busy ? 2 + rate * 0.4 : 1.3));
      const sc = (this.time % 7) / 7;
      u.uScan.value = sc < 0.45 ? 1.2 - (sc / 0.45) * 2.4 : 99;
      this.glintAcc += dt * (busy ? 0.5 : 2);
      const res = this.engine.resShown;
      for (let i = 0; i < this.idle.length; i++) if (this.idle[i] > 0) this.idle[i] = Math.max(0, this.idle[i] - dt / 0.3);
      while (this.glintAcc >= 1) {
        this.glintAcc -= 1;
        for (let tries = 0; tries < 8; tries++) {
          const i = Math.floor(Math.random() * this.idle.length);
          if (res[i] > 0.5) {
            this.idle[i] = 1;
            break;
          }
        }
      }
    }

    const pos = this.arcs.geometry.getAttribute("position") as THREE.BufferAttribute;
    const aa = this.arcs.geometry.getAttribute("aA") as THREE.BufferAttribute;
    const out = this.out;
    const { active, arcs } = this.engine.step(now, dt, paused, pos.array as Float32Array, aa.array as Float32Array, out);
    this.arcs.geometry.setDrawRange(0, arcs * 2);
    pos.needsUpdate = true;
    aa.needsUpdate = true;

    // path heads
    const hp = this.heads.geometry.getAttribute("position") as THREE.BufferAttribute;
    const hl = this.heads.geometry.getAttribute("aL") as THREE.BufferAttribute;
    (hp.array as Float32Array).set(out.heads.subarray(0, out.nHeads * 3));
    (hl.array as Float32Array).fill(1, 0, out.nHeads);
    (hl.array as Float32Array).fill(0, out.nHeads);
    hp.needsUpdate = true;
    hl.needsUpdate = true;

    // sparks: 1 per helper that starts working, thrown outwards and along the ring's motion
    const sp = this.sparks.geometry.getAttribute("position") as THREE.BufferAttribute;
    const sl = this.sparks.geometry.getAttribute("aL") as THREE.BufferAttribute;
    const SP = sp.array as Float32Array, SL = sl.array as Float32Array, SV = this.sVel;
    if (this.sparksOn && !paused) {
      const inv = dt > 0 ? 1 / dt : 0;
      for (const i of out.events) {
        const x = P[3 * i], y = P[3 * i + 1], z = P[3 * i + 2];
        const len = Math.hypot(x, y, z) || 1;
        const vx = (x - this.prev[3 * i]) * inv, vy = (y - this.prev[3 * i + 1]) * inv, vz = (z - this.prev[3 * i + 2]) * inv;
        for (let s = 0; s < 1; s++) {
          const j = this.sNext;
          this.sNext = (this.sNext + 1) % MAX_SPARKS;
          const out_ = 0.25 + Math.random() * 0.45;
          SP[3 * j] = x;
          SP[3 * j + 1] = y;
          SP[3 * j + 2] = z;
          SV[3 * j] = (x / len) * out_ + vx * 0.8 + (Math.random() - 0.5) * 0.25;
          SV[3 * j + 1] = (y / len) * out_ + vy * 0.8 + (Math.random() - 0.5) * 0.25;
          SV[3 * j + 2] = (z / len) * out_ + vz * 0.8 + (Math.random() - 0.5) * 0.25;
          SL[j] = 1;
        }
      }
      const drag = Math.pow(0.04, dt);
      for (let j = 0; j < MAX_SPARKS; j++) {
        if (SL[j] <= 0) continue;
        SL[j] = Math.max(0, SL[j] - dt / SPARK_LIFE);
        SP[3 * j] += SV[3 * j] * dt;
        SP[3 * j + 1] += SV[3 * j + 1] * dt;
        SP[3 * j + 2] += SV[3 * j + 2] * dt;
        SV[3 * j] *= drag;
        SV[3 * j + 1] *= drag;
        SV[3 * j + 2] *= drag;
      }
      sp.needsUpdate = true;
      sl.needsUpdate = true;
    }

    // shockwaves at each token's layer front, turned to face the camera
    this.group.updateMatrixWorld();
    this.group.getWorldQuaternion(this.qInv).invert();
    const L = this.engine.layout.L;
    for (let w = 0; w < MAX_WAVES; w++) {
      const wave = this.waves[w];
      const f = out.fronts[out.fronts.length - 1 - w]; // newest first
      if (paused || f === undefined) {
        wave.visible = false;
        continue;
      }
      const r = ringRadius(Math.min(L - 1, Math.max(0, f)), L) + 0.03;
      wave.visible = true;
      wave.scale.setScalar(r);
      wave.quaternion.copy(this.qInv).multiply(camera.quaternion);
      this.waveMats[w].uniforms.uOpacity.value = 0.55 * Math.pow(Math.max(0, 1 - f / (L + 0.5)), 0.6);
    }

    // MoE: helpers working; dense: layers working (a whole layer fires at once)
    let firing = 0;
    const fire = this.engine.fire;
    if (this.moe) {
      for (let i = 0; i < fire.length; i++) if (fire[i] > 0.3) firing++;
    } else {
      const { start, counts } = this.engine.layout;
      for (let l = 0; l < start.length; l++) {
        for (let i = start[l]; i < start[l] + counts[l]; i++) {
          if (fire[i] > 0.3) {
            firing++;
            break;
          }
        }
      }
    }
    this.hud.front = out.front;
    this.hud.firing = firing;
    this.hud.strip = out.strip;

    for (const a of this.blockAttrs) {
      a.aRes.needsUpdate = true;
      a.aHeat.needsUpdate = true;
      a.aFire.needsUpdate = true;
      a.aIdle.needsUpdate = true;
    }
    return active || !paused;
  }

  dispose() {
    for (const r of this.rings) r.traverse((o) => (o as THREE.Mesh).geometry?.dispose());
    this.blockMat.dispose();
    this.guideMat.dispose();
    this.arcs.geometry.dispose();
    this.arcMat.dispose();
    this.heads.geometry.dispose();
    this.headMat.dispose();
    this.sparks.geometry.dispose();
    this.sparkMat.dispose();
    this.waves[0]?.geometry.dispose();
    this.waveMats.forEach((m) => m.dispose());
    this.core.traverse((o) => (o as THREE.Mesh).geometry?.dispose());
    this.coreMats.forEach((m) => m.dispose());
    this.hexMat.dispose();
    this.shell.traverse((o) => (o as THREE.Mesh).geometry?.dispose());
    this.shellMat.dispose();
    this.padMat.dispose();
  }
}
