import * as THREE from "three";
import { hash, hashStr, hexShell, lineMat, lines, pointCloud, pointMat, shellTraces, type HoloColors } from "./holo";

/**
 * max's memory as a living circuit core, in the same visual system as the model's DataSphere: a
 * hex-mesh core, an etched trace shell, and between them every region (Graphify community) as a
 * cluster of notes turning slowly on its own axis inside a broken gyroscope ring. Links are faint
 * circuit traces that curve through the inside of the sphere.
 *
 * A note's source reads by shape, never colour alone, all in orange shades:
 *   solid pad   max's notes      ring   conversations      diamond   skills
 * Bigger notes have more links. Red only ever means a live recall: a pulse runs out from the core
 * to each note max just looked up, the note and its links turn red for ~3 s, and sparks fly.
 * Idle life (breathing, glints) is orange. A plain three.js group, mounted by R3F.
 */

export type MemNode = { id: string; kind: 0 | 1 | 2; region: number; degree: number };
/** Per note: 0 hidden (filtered out), 1 dimmed (outside the focus), 2 shown. */
export type Vis = Uint8Array;

const R_REG = 0.72; // region centres sit on this sphere
const R_SHELL = 1.26;
const SEG = 8; // segments per link curve
const MAX_PULSES = 64;
const PULSE_S = 0.7;
const HOLD_MS = 3000;
const MAX_SPARKS = 600;
const SPARK_LIFE = 0.5;

const NODE_VS = /* glsl */ `
  attribute float aSize; attribute float aKind; attribute float aFire; attribute float aVis; attribute float aSel; attribute float aIdle;
  uniform float uPx; uniform float uCam;
  varying float vKind; varying float vFire; varying float vVis; varying float vSel; varying float vIdle; varying float vFade;
  void main() {
    vKind = aKind; vFire = aFire; vVis = aVis; vSel = aSel; vIdle = aIdle;
    vec4 mv = modelViewMatrix * vec4(position, 1.0);
    // notes on the far side fade back, so the near side reads first
    vFade = clamp(1.0 - (-mv.z - uCam) * 0.55, 0.35, 1.0);
    gl_PointSize = aVis < 0.5 ? 0.0 : uPx * aSize * (1.0 + 0.6 * aSel + 0.35 * aFire) * (4.6 / -mv.z);
    gl_Position = projectionMatrix * mv;
  }`;
const NODE_FS = /* glsl */ `
  uniform vec3 cK0; uniform vec3 cK1; uniform vec3 cK2; uniform vec3 cHot; uniform vec3 cFire; uniform float uGlow; uniform float uBreath;
  varying float vKind; varying float vFire; varying float vVis; varying float vSel; varying float vIdle; varying float vFade;
  void main() {
    vec2 p = gl_PointCoord * 2.0 - 1.0;
    float r = length(p);
    float aa = max(fwidth(r) * 1.2, 0.02);
    float d;
    if (vKind < 0.5) d = r - 0.6;                                        // solid pad
    else if (vKind < 1.5) d = abs(r - 0.52) - 0.13;                      // ring
    else d = (abs(abs(p.x) + abs(p.y) - 0.66) - 0.14) * 0.7071;          // diamond outline
    float cover = 1.0 - smoothstep(-aa, aa, d);
    // the selected note gets an outer ring
    cover = max(cover, vSel * (1.0 - smoothstep(-aa, aa, abs(r - 0.88) - 0.05)));
    if (cover < 0.02) discard;
    vec3 col = vKind < 0.5 ? cK0 : vKind < 1.5 ? cK1 : cK2;
    col = mix(col, cHot, 0.6 * vIdle + 0.4 * vSel);
    float a = (vVis > 1.5 ? 0.9 * uBreath : 0.13) * vFade;
    a = min(1.0, a + 0.5 * vIdle + vSel);
    float on = smoothstep(0.0, 0.3, vFire);
    col = mix(col, cFire, on);
    a = mix(a, 1.0, on);
    gl_FragColor = vec4(col * (1.0 + uGlow * 1.3 * max(vFire, vSel)), a * cover);
  }`;

type Region = { centre: THREE.Vector3; radius: number; axis: THREE.Vector3; spin: number; angle: number; tilt: number; q: THREE.Quaternion; ring: THREE.LineSegments };
type Pulse = { i: number; t0: number; ctrl: THREE.Vector3 };

export class MemorySphere {
  readonly group = new THREE.Group();
  readonly n: number;
  private local: Float32Array; // note offsets from their region centre
  private P: Float32Array; // group-space positions, every frame
  private region: Int32Array;
  private regions: Region[] = [];
  private links: Int32Array; // pairs of note indices
  private nodeGeo = new THREE.BufferGeometry();
  private nodeMat: THREE.ShaderMaterial;
  private nodes: THREE.Points;
  private fire: Float32Array;
  private fireUntil: Float64Array;
  private vis: Float32Array;
  private sel: Float32Array;
  private idle: Float32Array;
  private linkPos: THREE.BufferAttribute;
  private linkBase: THREE.LineSegments;
  private linkFire: THREE.LineSegments;
  private linkMat: THREE.ShaderMaterial;
  private linkFireMat: THREE.ShaderMaterial;
  private ringMat: THREE.ShaderMaterial;
  private pulses: Pulse[] = [];
  private trail: THREE.LineSegments;
  private trailMat: THREE.ShaderMaterial;
  private heads: THREE.Points;
  private headMat: THREE.ShaderMaterial;
  private sparks: THREE.Points;
  private sparkMat: THREE.ShaderMaterial;
  private sVel = new Float32Array(MAX_SPARKS * 3);
  private sNext = 0;
  private sparksOn = true;
  private core = new THREE.Group();
  private ballMat: THREE.MeshBasicMaterial;
  private hexMat: THREE.ShaderMaterial;
  private hexA: THREE.LineSegments;
  private hexB: THREE.LineSegments;
  private shell = new THREE.Group();
  private shellMat: THREE.ShaderMaterial;
  private padMat: THREE.ShaderMaterial;
  private time = 0;
  private glintAcc = 0;
  private locked = false;
  private coreFade = 1;
  private selected = -1;
  private v = new THREE.Vector3();
  private w = new THREE.Vector3();

  constructor(nodes: MemNode[], links: [number, number][], nRegions: number) {
    const n = (this.n = nodes.length);
    this.local = new Float32Array(n * 3);
    this.P = new Float32Array(n * 3);
    this.region = new Int32Array(nodes.map((x) => x.region));
    this.fire = new Float32Array(n);
    this.fireUntil = new Float64Array(n);
    this.vis = new Float32Array(n).fill(2);
    this.sel = new Float32Array(n);
    this.idle = new Float32Array(n);
    this.links = new Int32Array(links.flat());

    this.ringMat = lineMat(1);
    this.layout(nodes, links, Math.max(1, nRegions));

    // notes
    this.nodeGeo.setAttribute("position", new THREE.BufferAttribute(this.P, 3));
    this.nodeGeo.setAttribute("aSize", new THREE.BufferAttribute(new Float32Array(nodes.map((x) => Math.min(22, 5 + 3 * Math.sqrt(x.degree)))), 1));
    this.nodeGeo.setAttribute("aKind", new THREE.BufferAttribute(new Float32Array(nodes.map((x) => x.kind)), 1));
    this.nodeGeo.setAttribute("aFire", new THREE.BufferAttribute(this.fire, 1));
    this.nodeGeo.setAttribute("aVis", new THREE.BufferAttribute(this.vis, 1));
    this.nodeGeo.setAttribute("aSel", new THREE.BufferAttribute(this.sel, 1));
    this.nodeGeo.setAttribute("aIdle", new THREE.BufferAttribute(this.idle, 1));
    this.nodeMat = new THREE.ShaderMaterial({
      vertexShader: NODE_VS,
      fragmentShader: NODE_FS,
      transparent: true,
      depthWrite: false,
      uniforms: {
        cK0: { value: new THREE.Color() },
        cK1: { value: new THREE.Color() },
        cK2: { value: new THREE.Color() },
        cHot: { value: new THREE.Color() },
        cFire: { value: new THREE.Color() },
        uGlow: { value: 0 },
        uBreath: { value: 1 },
        uPx: { value: 1 },
        uCam: { value: 4.5 },
      },
    });
    this.nodes = new THREE.Points(this.nodeGeo, this.nodeMat);
    this.nodes.frustumCulled = false;
    this.nodes.raycast = () => {};

    // links: two meshes over one position buffer, the faint orange base and the red of a recall
    const nl = this.links.length / 2;
    this.linkPos = new THREE.BufferAttribute(new Float32Array(nl * SEG * 6), 3);
    const mk = (mat: THREE.ShaderMaterial) => {
      const g = new THREE.BufferGeometry();
      g.setAttribute("position", this.linkPos);
      g.setAttribute("aA", new THREE.BufferAttribute(new Float32Array(nl * SEG * 2), 1));
      const ls = new THREE.LineSegments(g, mat);
      ls.frustumCulled = false;
      ls.raycast = () => {};
      return ls;
    };
    this.linkMat = lineMat(1);
    this.linkFireMat = lineMat(1);
    this.linkBase = mk(this.linkMat);
    this.linkFire = mk(this.linkFireMat);
    this.group.add(this.linkBase, this.linkFire, this.nodes);

    // recall pulses: a short trail and a bright head from the core out to each note
    const tg = new THREE.BufferGeometry();
    tg.setAttribute("position", new THREE.BufferAttribute(new Float32Array(MAX_PULSES * 6 * 6), 3));
    tg.setAttribute("aA", new THREE.BufferAttribute(new Float32Array(MAX_PULSES * 6 * 2), 1));
    this.trailMat = lineMat(1);
    this.trail = new THREE.LineSegments(tg, this.trailMat);
    this.trail.frustumCulled = false;
    this.trail.raycast = () => {};
    this.headMat = pointMat(5);
    this.heads = pointCloud(MAX_PULSES, this.headMat);
    this.sparkMat = pointMat(3);
    this.sparks = pointCloud(MAX_SPARKS, this.sparkMat);
    this.group.add(this.trail, this.heads, this.sparks);

    // the core: a point of light inside two counter-turning hex shells
    this.ballMat = new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.9, depthWrite: false, toneMapped: false });
    const ball = new THREE.Mesh(new THREE.SphereGeometry(0.03, 18, 12), this.ballMat);
    ball.raycast = () => {};
    this.hexMat = lineMat(1);
    this.hexA = lines(hexShell(0.1, 3), 0.32, this.hexMat);
    this.hexB = lines(hexShell(0.18, 4), 0.2, this.hexMat);
    this.core.add(ball, this.hexA, this.hexB);
    this.group.add(this.core);

    // the shell: etched traces just outside the regions
    const st = shellTraces(R_SHELL, 360);
    this.shellMat = lineMat(1);
    this.shell.add(lines(st.pos, st.alpha, this.shellMat));
    this.padMat = pointMat(1.6);
    const pg = new THREE.BufferGeometry();
    pg.setAttribute("position", new THREE.Float32BufferAttribute(st.pads, 3));
    pg.setAttribute("aL", new THREE.Float32BufferAttribute(new Array(st.pads.length / 3).fill(0.5), 1));
    const pads = new THREE.Points(pg, this.padMat);
    pads.raycast = () => {};
    this.shell.add(pads);
    this.group.add(this.shell);

    this.orient();
    this.place();
  }

  /** Region centres on a Fibonacci sphere; notes seeded in a ball round theirs, then a short force pass. */
  private layout(nodes: MemNode[], links: [number, number][], R: number) {
    const members: number[][] = Array.from({ length: R }, () => []);
    nodes.forEach((x, i) => members[Math.min(R - 1, Math.max(0, x.region))].push(i));
    const golden = Math.PI * (3 - Math.sqrt(5));
    // a region's room shrinks as their number grows, so clusters stay apart
    const room = R <= 1 ? 0.55 : Math.min(0.32, 1.25 * R_REG * Math.sqrt(1 / R));
    for (let r = 0; r < R; r++) {
      // regions come biggest first: step through the sphere by the golden ratio, so the big ones spread out
      const y = R <= 1 ? 0 : 1 - 2 * ((((r + 0.5) * 0.6180339887) % 1) * (1 - 1 / R) + 0.5 / R);
      const rad = Math.sqrt(1 - y * y);
      const centre = R <= 1 ? new THREE.Vector3() : new THREE.Vector3(Math.cos(r * golden) * rad, y, Math.sin(r * golden) * rad).multiplyScalar(R_REG);
      const count = members[r].length;
      const radius = Math.min(room, 0.07 + 0.03 * Math.sqrt(count));
      const axis = new THREE.Vector3(hash(r, 41) - 0.5, hash(r, 42) - 0.5, hash(r, 43) - 0.5).normalize();
      // a broken ring round the cluster, in the plane its spin turns in
      const rp: number[] = [];
      const ra: number[] = [];
      const rr = radius + 0.035;
      for (let i = 0; i < 72; i++) {
        if (hash(r, 500 + i) < 0.3) continue;
        const a0 = (i / 72) * Math.PI * 2, a1 = ((i + 0.75) / 72) * Math.PI * 2;
        rp.push(Math.cos(a0) * rr, 0, Math.sin(a0) * rr, Math.cos(a1) * rr, 0, Math.sin(a1) * rr);
        ra.push(0.22, 0.22);
      }
      const ring = lines(rp, ra, this.ringMat);
      this.group.add(ring);
      this.regions.push({ centre, radius, axis, spin: (0.08 + 0.14 * hash(r, 44)) * (r % 2 ? 1 : -1), angle: hash(r, 45) * 6.28, tilt: hash(r, 46) * 6.28, q: new THREE.Quaternion(), ring });
    }
    // seed
    const L = this.local;
    nodes.forEach((x, i) => {
      const rad = this.regions[this.region[i]]?.radius ?? 0.1;
      const u = hashStr(x.id + "u"), v = hashStr(x.id + "v"), s = hashStr(x.id + "s");
      const th = u * Math.PI * 2, ph = Math.acos(2 * v - 1), rr = rad * Math.cbrt(0.15 + 0.85 * s);
      L.set([Math.sin(ph) * Math.cos(th) * rr, Math.cos(ph) * rr, Math.sin(ph) * Math.sin(th) * rr], 3 * i);
    });
    // force pass within each region: notes push apart, links within a region pull together
    const inRegion = links.filter(([a, b]) => this.region[a] === this.region[b]);
    const F = new Float32Array(L.length);
    for (let it = 0; it < 70; it++) {
      F.fill(0);
      for (const m of members) {
        const rad = this.regions[this.region[m[0]] ?? 0]?.radius ?? 0.1;
        const k = (rad * rad) / Math.max(1, m.length) * 0.6;
        for (let x = 0; x < m.length; x++) {
          for (let y = x + 1; y < m.length; y++) {
            const a = m[x], b = m[y];
            let dx = L[3 * a] - L[3 * b], dy = L[3 * a + 1] - L[3 * b + 1], dz = L[3 * a + 2] - L[3 * b + 2];
            let d2 = dx * dx + dy * dy + dz * dz;
            if (d2 < 1e-8) {
              dx = 1e-3;
              dy = dz = 0;
              d2 = 1e-6;
            }
            const f = k / d2 / Math.sqrt(d2);
            F[3 * a] += dx * f; F[3 * a + 1] += dy * f; F[3 * a + 2] += dz * f;
            F[3 * b] -= dx * f; F[3 * b + 1] -= dy * f; F[3 * b + 2] -= dz * f;
          }
        }
      }
      for (const [a, b] of inRegion) {
        for (let c = 0; c < 3; c++) {
          const d = (L[3 * b + c] - L[3 * a + c]) * 0.08;
          F[3 * a + c] += d;
          F[3 * b + c] -= d;
        }
      }
      const step = 0.02 * (1 - it / 70);
      for (let i = 0; i < this.n; i++) {
        const rad = this.regions[this.region[i]]?.radius ?? 0.1;
        const fl = Math.hypot(F[3 * i], F[3 * i + 1], F[3 * i + 2]);
        const s = fl > 0 ? Math.min(step, fl) / fl : 0;
        for (let c = 0; c < 3; c++) L[3 * i + c] += F[3 * i + c] * s;
        const len = Math.hypot(L[3 * i], L[3 * i + 1], L[3 * i + 2]);
        if (len > rad) for (let c = 0; c < 3; c++) L[3 * i + c] *= rad / len; // stay inside the region
      }
    }
  }

  /** Each region turns on its own axis, which itself drifts slowly (gyroscope). */
  private orient() {
    const qa = new THREE.Quaternion(), qb = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0);
    for (const r of this.regions) {
      qa.setFromUnitVectors(up, this.v.copy(r.axis).applyAxisAngle(up, 0.3 * Math.sin(r.tilt + this.time * 0.05)).normalize());
      qb.setFromAxisAngle(up, r.angle);
      r.q.copy(qa).multiply(qb);
      r.ring.position.copy(r.centre);
      r.ring.quaternion.copy(r.q);
    }
  }

  /** Group-space positions of the notes and their link curves. */
  private place() {
    const { P, local: L } = this;
    for (let i = 0; i < this.n; i++) {
      const r = this.regions[this.region[i]];
      if (!r) continue;
      this.v.fromArray(L, 3 * i).applyQuaternion(r.q).add(r.centre).toArray(P, 3 * i);
    }
    this.nodeGeo.getAttribute("position").needsUpdate = true;
    const out = this.linkPos.array as Float32Array;
    let o = 0;
    for (let k = 0; k < this.links.length; k += 2) {
      const a = this.links[k], b = this.links[k + 1];
      const ax = P[3 * a], ay = P[3 * a + 1], az = P[3 * a + 2];
      const bx = P[3 * b], by = P[3 * b + 1], bz = P[3 * b + 2];
      // within a region: nearly straight; across regions: through the inside of the sphere
      const pull = this.region[a] === this.region[b] ? 0.85 : 0.25;
      const cx = ((ax + bx) / 2) * pull, cy = ((ay + by) / 2) * pull, cz = ((az + bz) / 2) * pull;
      let px = ax, py = ay, pz = az;
      for (let s = 1; s <= SEG; s++) {
        const t = s / SEG, u = 1 - t;
        const qx = u * u * ax + 2 * u * t * cx + t * t * bx;
        const qy = u * u * ay + 2 * u * t * cy + t * t * by;
        const qz = u * u * az + 2 * u * t * cz + t * t * bz;
        out[o++] = px; out[o++] = py; out[o++] = pz;
        out[o++] = qx; out[o++] = qy; out[o++] = qz;
        px = qx; py = qy; pz = qz;
      }
    }
    this.linkPos.needsUpdate = true;
  }

  setColors(c: HoloColors, bloom: boolean) {
    const blend = c.dark ? THREE.AdditiveBlending : THREE.NormalBlending;
    const u = this.nodeMat.uniforms;
    u.cK0.value.copy(c.warm);
    u.cK1.value.copy(c.gold);
    u.cK2.value.copy(c.line);
    u.cHot.value.copy(c.hot);
    u.cFire.value.copy(c.fire);
    u.uGlow.value = bloom ? 1 : 0;
    for (const m of [this.linkFireMat, this.trailMat, this.headMat, this.sparkMat]) {
      m.uniforms.uColor.value.copy(c.fire);
      m.uniforms.uGlow.value = bloom ? 1 : 0;
    }
    // structure is orange and never blooms
    this.linkMat.uniforms.uColor.value.copy(c.line);
    this.ringMat.uniforms.uColor.value.copy(c.line);
    this.hexMat.uniforms.uColor.value.copy(c.warm);
    this.shellMat.uniforms.uColor.value.copy(c.warm);
    this.padMat.uniforms.uColor.value.copy(c.hot);
    for (const m of [this.nodeMat, this.linkMat, this.linkFireMat, this.ringMat, this.trailMat, this.headMat, this.sparkMat, this.hexMat, this.shellMat, this.padMat]) {
      m.blending = blend;
      m.needsUpdate = true;
    }
    this.ballMat.color.copy(c.hot).multiplyScalar(bloom ? 1.6 : 1);
    this.ballMat.blending = blend;
    this.ballMat.needsUpdate = true;
  }

  setPixelRatio(px: number) {
    for (const m of [this.nodeMat, this.headMat, this.sparkMat, this.padMat]) m.uniforms.uPx.value = px;
  }

  setEffects({ sparks }: { sparks: boolean }) {
    this.sparksOn = sparks;
    if (!sparks) {
      (this.sparks.geometry.getAttribute("aL").array as Float32Array).fill(0);
      this.sparks.geometry.getAttribute("aL").needsUpdate = true;
    }
  }

  /** Filters and focus, from the page: 0 hidden, 1 dimmed, 2 shown. */
  setVis(v: Vis) {
    for (let i = 0; i < this.n; i++) this.vis[i] = v[i] ?? 2;
    this.nodeGeo.getAttribute("aVis").needsUpdate = true;
  }

  select(i: number) {
    this.sel.fill(0);
    this.selected = i;
    if (i >= 0 && i < this.n) this.sel[i] = 1;
    this.nodeGeo.getAttribute("aSel").needsUpdate = true;
  }

  /** Hold still (no whole-sphere drift) while the camera flies to something. */
  lock(on: boolean) {
    this.locked = on;
  }

  /** max just recalled these notes: a pulse from the core to each, then they burn red for ~3 s. */
  recall(indices: number[], now: number) {
    indices.slice(0, MAX_PULSES).forEach((i, k) => {
      if (i < 0 || i >= this.n) return;
      const s = hash(i, k + 7) - 0.5;
      this.pulses.push({ i, t0: now + k * 70, ctrl: new THREE.Vector3(s * 0.4, (hash(i, k + 9) - 0.5) * 0.4, s * -0.3) });
    });
    if (this.pulses.length > MAX_PULSES) this.pulses.splice(0, this.pulses.length - MAX_PULSES);
  }

  /** The note nearest a pointer (CSS px in the canvas), within 14 px, among visible notes; or -1. */
  pick(x: number, y: number, w: number, h: number, camera: THREE.Camera) {
    this.group.updateMatrixWorld();
    let best = -1, bd = 14 * 14;
    for (let i = 0; i < this.n; i++) {
      if (this.vis[i] < 0.5) continue;
      this.v.fromArray(this.P, 3 * i).applyMatrix4(this.group.matrixWorld).project(camera);
      if (this.v.z > 1) continue;
      const sx = (this.v.x * 0.5 + 0.5) * w, sy = (-this.v.y * 0.5 + 0.5) * h;
      const d = (sx - x) ** 2 + (sy - y) ** 2;
      // dimmed notes are harder to hit, so the focused ones win ties
      if (d * (this.vis[i] > 1.5 ? 1 : 2.5) < bd) {
        bd = d * (this.vis[i] > 1.5 ? 1 : 2.5);
        best = i;
      }
    }
    return best;
  }

  /** World position of a note, or of a region's centre, for the camera to fly to. */
  noteWorld(i: number, out: THREE.Vector3) {
    this.group.updateMatrixWorld();
    return out.fromArray(this.P, 3 * i).applyMatrix4(this.group.matrixWorld);
  }
  /** How far from the centre to stand to frame a region (or a note) nicely. */
  frameDistance(kind: "region" | "note", r: number) {
    const rad = this.regions[r]?.radius ?? 0.2;
    return kind === "note" ? R_REG + 1.3 : R_REG + Math.max(1.2, rad * 8);
  }
  regionWorld(r: number, out: THREE.Vector3) {
    this.group.updateMatrixWorld();
    return out.copy(this.regions[r]?.centre ?? out.set(0, 0, 0)).applyMatrix4(this.group.matrixWorld);
  }

  /** One frame; returns true while something is still moving (for demand rendering when paused). */
  tick(now: number, dt: number, paused: boolean, camera: THREE.Camera): boolean {
    this.nodeMat.uniforms.uCam.value = camera.position.length();
    if (!paused) {
      this.time += dt;
      for (const r of this.regions) r.angle += r.spin * dt;
      this.orient();
      this.place();
      if (!this.locked) this.group.rotation.y += 0.03 * dt;
      this.hexA.rotation.y += dt * 0.35;
      this.hexA.rotation.x += dt * 0.12;
      this.hexB.rotation.y -= dt * 0.18;
      this.core.children[0].scale.setScalar(1 + 0.14 * Math.sin(this.time * 1.3));
      this.shell.rotation.y -= 0.025 * dt;
      this.shell.rotation.x = 0.12 * Math.sin(this.time * 0.07);
      const breath = 0.85 + 0.15 * Math.sin(this.time * Math.PI * 2 * 0.2);
      this.nodeMat.uniforms.uBreath.value = breath;
      this.shellMat.uniforms.uOpacity.value = 0.75 + 0.25 * Math.sin(this.time * Math.PI * 2 * 0.2 + 1);
      // a focused cluster sits in front of the core: fade the core back so the notes read
      this.coreFade += ((this.locked ? 0.25 : 1) - this.coreFade) * Math.min(1, dt * 3);
      this.hexMat.uniforms.uOpacity.value = (0.8 + 0.2 * Math.sin(this.time * 1.3)) * this.coreFade;
      this.ballMat.opacity = 0.9 * this.coreFade;
      // glints: a shown note catches the light now and then (orange, not a recall)
      for (let i = 0; i < this.n; i++) if (this.idle[i] > 0) this.idle[i] = Math.max(0, this.idle[i] - dt / 0.35);
      this.glintAcc += dt * 1.5;
      while (this.glintAcc >= 1 && this.n) {
        this.glintAcc -= 1;
        const i = Math.floor(Math.random() * this.n);
        if (this.vis[i] > 1.5) this.idle[i] = 1;
      }
      this.nodeGeo.getAttribute("aIdle").needsUpdate = true;
    }

    // pulses: trail + head from the core to the note; on arrival the note fires
    const tp = this.trail.geometry.getAttribute("position") as THREE.BufferAttribute;
    const ta = this.trail.geometry.getAttribute("aA") as THREE.BufferAttribute;
    const hp = this.heads.geometry.getAttribute("position") as THREE.BufferAttribute;
    const hl = this.heads.geometry.getAttribute("aL") as THREE.BufferAttribute;
    const TP = tp.array as Float32Array, TA = ta.array as Float32Array, HP = hp.array as Float32Array, HL = hl.array as Float32Array;
    TA.fill(0);
    HL.fill(0);
    const curve = (p: Pulse, t: number, out: THREE.Vector3) => {
      const bx = this.P[3 * p.i], by = this.P[3 * p.i + 1], bz = this.P[3 * p.i + 2];
      const u = 1 - t;
      const cx = bx * 0.5 + p.ctrl.x, cy = by * 0.5 + p.ctrl.y, cz = bz * 0.5 + p.ctrl.z;
      return out.set(2 * u * t * cx + t * t * bx, 2 * u * t * cy + t * t * by, 2 * u * t * cz + t * t * bz);
    };
    let active = false;
    this.pulses = this.pulses.filter((p, k) => {
      const t = (now - p.t0) / 1000 / PULSE_S;
      if (t >= 1) {
        this.fireUntil[p.i] = now + HOLD_MS;
        this.fire[p.i] = 1;
        this.burst(p.i);
        return false;
      }
      active = true;
      if (t < 0 || paused) return true;
      for (let s = 0; s < 6; s++) {
        const t0 = Math.max(0, t - 0.3 + (s * 0.3) / 6), t1 = Math.max(0, t - 0.3 + ((s + 1) * 0.3) / 6);
        curve(p, t0, this.v).toArray(TP, (k * 6 + s) * 6);
        curve(p, t1, this.w).toArray(TP, (k * 6 + s) * 6 + 3);
        TA[(k * 6 + s) * 2] = TA[(k * 6 + s) * 2 + 1] = (s + 1) / 6;
      }
      curve(p, t, this.v).toArray(HP, 3 * k);
      HL[k] = 1;
      return true;
    });
    tp.needsUpdate = ta.needsUpdate = hp.needsUpdate = hl.needsUpdate = true;

    // fire: hold, then fade over a second
    for (let i = 0; i < this.n; i++) {
      if (this.fire[i] <= 0) continue;
      active = true;
      if (now > this.fireUntil[i]) this.fire[i] = Math.max(0, this.fire[i] - dt);
    }
    this.nodeGeo.getAttribute("aFire").needsUpdate = true;

    // link alphas: faint when both ends show, red when either end is burning
    const base = this.linkBase.geometry.getAttribute("aA") as THREE.BufferAttribute;
    const hot = this.linkFire.geometry.getAttribute("aA") as THREE.BufferAttribute;
    const BA = base.array as Float32Array, FA = hot.array as Float32Array;
    for (let k = 0, o = 0; k < this.links.length; k += 2, o += SEG * 2) {
      const a = this.links[k], b = this.links[k + 1];
      const va = this.vis[a], vb = this.vis[b];
      const shown = va < 0.5 || vb < 0.5 ? 0 : va > 1.5 && vb > 1.5 ? 1 : 0.25;
      const ba = shown * (this.selected >= 0 && (a === this.selected || b === this.selected) ? 0.8 : 0.32);
      const fa = shown > 0 ? Math.max(this.fire[a], this.fire[b]) * 0.9 : 0;
      BA.fill(ba, o, o + SEG * 2);
      FA.fill(fa, o, o + SEG * 2);
    }
    base.needsUpdate = hot.needsUpdate = true;

    // sparks
    if (this.sparksOn && !paused) {
      const sp = this.sparks.geometry.getAttribute("position") as THREE.BufferAttribute;
      const sl = this.sparks.geometry.getAttribute("aL") as THREE.BufferAttribute;
      const SP = sp.array as Float32Array, SL = sl.array as Float32Array, SV = this.sVel;
      const drag = Math.pow(0.04, dt);
      for (let j = 0; j < MAX_SPARKS; j++) {
        if (SL[j] <= 0) continue;
        active = true;
        SL[j] = Math.max(0, SL[j] - dt / SPARK_LIFE);
        for (let c = 0; c < 3; c++) {
          SP[3 * j + c] += SV[3 * j + c] * dt;
          SV[3 * j + c] *= drag;
        }
      }
      sp.needsUpdate = sl.needsUpdate = true;
    }
    return active || !paused;
  }

  private burst(i: number) {
    if (!this.sparksOn) return;
    const sp = this.sparks.geometry.getAttribute("position").array as Float32Array;
    const sl = this.sparks.geometry.getAttribute("aL").array as Float32Array;
    const x = this.P[3 * i], y = this.P[3 * i + 1], z = this.P[3 * i + 2];
    const len = Math.hypot(x, y, z) || 1;
    for (let s = 0; s < 6; s++) {
      const j = this.sNext;
      this.sNext = (this.sNext + 1) % MAX_SPARKS;
      const o = 0.2 + Math.random() * 0.4;
      sp.set([x, y, z], 3 * j);
      this.sVel[3 * j] = (x / len) * o + (Math.random() - 0.5) * 0.4;
      this.sVel[3 * j + 1] = (y / len) * o + (Math.random() - 0.5) * 0.4;
      this.sVel[3 * j + 2] = (z / len) * o + (Math.random() - 0.5) * 0.4;
      sl[j] = 1;
    }
  }

  dispose() {
    this.group.traverse((o) => (o as THREE.Mesh).geometry?.dispose());
    for (const m of [this.nodeMat, this.linkMat, this.linkFireMat, this.ringMat, this.trailMat, this.headMat, this.sparkMat, this.hexMat, this.shellMat, this.padMat, this.ballMat]) m.dispose();
  }
}
