import * as THREE from "three";

/**
 * The memory and storage pool around the sphere: three hairline rings (VRAM, RAM, SSD) with a
 * brighter arc for what is in use, and sparse particles streaming into the brain while the SSD
 * (or, for the dense fast model, VRAM) feeds it. Labels are DOM, in the app's label style.
 */

export type PoolState = {
  vramUsed: number;
  vramTotal: number;
  ramUsed: number;
  ramTotal: number;
  standby: number;
  /** MoE: expert bytes resident vs the model's expert total. Dense: null. */
  expert: { mb: number; total: number } | null;
  diskMbs: number;
  /** Dense: share of the model in shared RAM (demotion), 0..1. */
  sharedShare: number;
  genTps: number;
};

type Ring = {
  key: "vram" | "ram" | "ssd";
  radius: number;
  tilt: THREE.Euler;
  base: THREE.Line;
  used: THREE.Line;
  extra: THREE.Line; // RAM: standby; VRAM: shared (urgent); SSD: unused
  label: HTMLDivElement;
  anchor: THREE.Vector3;
};

const SEG = 160;
const STREAM_MAX = 180;

function arcPoints(r: number, from: number, to: number): THREE.Vector3[] {
  const pts: THREE.Vector3[] = [];
  const n = Math.max(2, Math.ceil(SEG * Math.abs(to - from)));
  for (let i = 0; i <= n; i++) {
    const a = (from + (to - from) * (i / n)) * Math.PI * 2;
    pts.push(new THREE.Vector3(Math.cos(a) * r, 0, Math.sin(a) * r));
  }
  return pts;
}

const gb = (mb: number) => (mb / 1024).toFixed(1);

export class StoragePool {
  readonly group = new THREE.Group();
  private rings: Ring[] = [];
  private stream: THREE.Points;
  private sT = new Float32Array(STREAM_MAX); // 0..1 progress; <0 = free
  private sFrom: THREE.Vector3[] = [];
  private sTo: THREE.Vector3[] = [];
  private spawn = 0;
  private state: PoolState | null = null;
  private source: "ssd" | "vram" = "ssd";
  private mats: THREE.LineBasicMaterial[] = [];
  private streamMat: THREE.ShaderMaterial;

  constructor(private overlay: HTMLElement) {
    // [ring, radius, tilt, label angle (rad): spread so the three labels never stack]
    const defs: [Ring["key"], number, THREE.Euler, number][] = [
      ["vram", 1.42, new THREE.Euler(0.16, 0, 0.08), 2.5],
      ["ram", 1.62, new THREE.Euler(-0.1, 0, -0.06), 0.55],
      ["ssd", 1.84, new THREE.Euler(0.05, 0, 0.13), -1.0],
    ];
    for (const [key, radius, tilt, la] of defs) {
      const mk = (pts: THREE.Vector3[], opacity: number) => {
        const m = new THREE.LineBasicMaterial({ transparent: true, opacity, depthWrite: false });
        this.mats.push(m);
        const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), m);
        line.rotation.copy(tilt);
        this.group.add(line);
        return line;
      };
      const base = mk(arcPoints(radius, 0, 1), 0.22);
      const used = mk(arcPoints(radius, 0, 0.001), 0.95);
      const extra = mk(arcPoints(radius, 0, 0.001), 0.5);
      const label = document.createElement("div");
      // hidden on narrow (phone) frames, where the model fills the width and a label would sit on it
      label.className = "data pointer-events-none absolute left-0 top-0 hidden whitespace-nowrap @md/brain:block text-[10px] tracking-[0.14em] uppercase text-muted-foreground";
      overlay.appendChild(label);
      const anchor = new THREE.Vector3(Math.cos(la) * radius, 0, Math.sin(la) * radius)
        .applyEuler(tilt);
      this.rings.push({ key, radius, tilt, base, used, extra, label, anchor });
    }

    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(STREAM_MAX * 3), 3));
    geo.setAttribute("aT", new THREE.BufferAttribute(new Float32Array(STREAM_MAX), 1));
    this.streamMat = new THREE.ShaderMaterial({
      transparent: true,
      depthWrite: false,
      uniforms: { uColor: { value: new THREE.Color() }, uPx: { value: 1 } },
      vertexShader: /* glsl */ `
        attribute float aT; varying float vA; uniform float uPx;
        void main() {
          vA = aT < 0.0 ? 0.0 : sin(3.14159 * aT);
          vec4 mv = modelViewMatrix * vec4(position, 1.0);
          gl_PointSize = uPx * 2.2 * (4.5 / -mv.z);
          gl_Position = projectionMatrix * mv;
        }`,
      fragmentShader: /* glsl */ `
        varying float vA; uniform vec3 uColor;
        void main() {
          float d = length(gl_PointCoord - 0.5);
          if (d > 0.5 || vA <= 0.0) discard;
          gl_FragColor = vec4(uColor, vA * smoothstep(0.5, 0.0, d));
        }`,
    });
    this.stream = new THREE.Points(geo, this.streamMat);
    this.stream.frustumCulled = false;
    this.group.add(this.stream);
    this.sT.fill(-1);
    for (let i = 0; i < STREAM_MAX; i++) {
      this.sFrom.push(new THREE.Vector3());
      this.sTo.push(new THREE.Vector3());
    }
  }

  setColors(c: { line: THREE.Color; urgent: THREE.Color; stream: THREE.Color }, blending: THREE.Blending) {
    for (const r of this.rings) {
      (r.base.material as THREE.LineBasicMaterial).color.copy(c.line);
      (r.used.material as THREE.LineBasicMaterial).color.copy(c.line);
      (r.extra.material as THREE.LineBasicMaterial).color.copy(r.key === "vram" ? c.urgent : c.line);
    }
    this.streamMat.uniforms.uColor.value.copy(c.stream);
    this.streamMat.blending = blending;
    this.streamMat.needsUpdate = true;
  }

  setPixelRatio(px: number) {
    this.streamMat.uniforms.uPx.value = px;
  }

  set(s: PoolState) {
    this.state = s;
    this.source = s.expert ? "ssd" : "vram";
    const frac = (a: number, b: number) => (b > 0 ? Math.min(1, Math.max(0, a / b)) : 0);
    for (const r of this.rings) {
      let used = 0;
      let extra: [number, number] = [0, 0];
      let text = "";
      let short = "";
      if (r.key === "vram") {
        used = frac(s.vramUsed, s.vramTotal);
        if (s.sharedShare > 0) extra = [used, Math.min(1, used + s.sharedShare * used)];
        text = `VRAM ${gb(s.vramUsed)} / ${gb(s.vramTotal)} GB${s.sharedShare > 0.05 ? " · PART IN SHARED RAM" : ""}`;
        short = `VRAM ${gb(s.vramUsed)}/${gb(s.vramTotal)}${s.sharedShare > 0.05 ? " !" : ""}`;
      } else if (r.key === "ram") {
        used = frac(s.ramUsed, s.ramTotal);
        extra = [used, Math.min(1, used + frac(s.standby, s.ramTotal))];
        text = `RAM ${gb(s.ramUsed)} / ${gb(s.ramTotal)} GB · ${gb(s.standby)} STANDBY`;
        short = `RAM ${gb(s.ramUsed)}/${gb(s.ramTotal)}`;
      } else {
        used = s.expert ? frac(s.expert.mb, s.expert.total) : 0;
        text = s.expert
          ? `SSD · EXPERTS ${gb(s.expert.mb)} / ${gb(s.expert.total)} GB IN RAM · ${s.diskMbs.toFixed(0)} MB/S`
          : `SSD · MODEL FILE · ${s.diskMbs.toFixed(0)} MB/S`;
        short = `SSD ${s.diskMbs.toFixed(0)} MB/S`;
      }
      // arc lengths change, so the point count does too: a fresh geometry (setFromPoints can't grow a buffer)
      const swap = (line: THREE.Line, pts: THREE.Vector3[]) => {
        line.geometry.dispose();
        line.geometry = new THREE.BufferGeometry().setFromPoints(pts);
      };
      swap(r.used, arcPoints(r.radius, 0, Math.max(0.001, used)));
      swap(r.extra, arcPoints(r.radius, extra[0], Math.max(extra[0] + 0.001, extra[1])));
      r.extra.visible = extra[1] > extra[0];
      // the overlay is inside the @container/brain wrapper: long labels from 36rem up, short below
      r.label.replaceChildren(
        Object.assign(document.createElement("span"), { className: "hidden @xl/brain:inline", textContent: text }),
        Object.assign(document.createElement("span"), { className: "@xl/brain:hidden", textContent: short }),
      );
    }
  }

  /** Advance the streams; returns true while particles are moving. */
  tick(dt: number, reduced: boolean): boolean {
    const s = this.state;
    const pos = this.stream.geometry.getAttribute("position") as THREE.BufferAttribute;
    const at = this.stream.geometry.getAttribute("aT") as THREE.BufferAttribute;
    if (!s || reduced) {
      this.stream.visible = false;
      return false;
    }
    this.stream.visible = true;
    const rate = this.source === "ssd" ? Math.min(70, s.diskMbs / 8) : s.genTps > 0 ? Math.min(40, 6 + s.genTps * 2) : 0;
    this.spawn += rate * dt;
    const ring = this.rings.find((r) => r.key === this.source)!;
    let moving = false;
    for (let i = 0; i < STREAM_MAX; i++) {
      if (this.sT[i] < 0 && this.spawn >= 1) {
        this.spawn -= 1;
        const a = Math.random() * Math.PI * 2;
        this.sFrom[i]
          .set(Math.cos(a) * ring.radius, 0, Math.sin(a) * ring.radius)
          .applyEuler(ring.tilt);
        this.sTo[i].randomDirection().multiplyScalar(0.25 + Math.random() * 0.6); // into the sphere
        this.sT[i] = 0;
      }
      if (this.sT[i] >= 0) {
        this.sT[i] += dt / 1.6;
        if (this.sT[i] >= 1) this.sT[i] = -1;
        else moving = true;
      }
      const t = Math.max(0, this.sT[i]);
      const e = 1 - (1 - t) * (1 - t);
      const f = this.sFrom[i], g = this.sTo[i];
      pos.setXYZ(i, f.x + (g.x - f.x) * e, f.y + (g.y - f.y) * e, f.z + (g.z - f.z) * e);
      at.setX(i, this.sT[i]);
    }
    if (this.spawn > 4) this.spawn = 4;
    pos.needsUpdate = true;
    at.needsUpdate = true;
    return moving || rate > 0;
  }

  /** Move the DOM labels to their rings' anchors. */
  placeLabels(camera: THREE.Camera, w: number, h: number, root: THREE.Object3D) {
    const v = new THREE.Vector3();
    for (const r of this.rings) {
      v.copy(r.anchor).applyMatrix4(root.matrixWorld).project(camera);
      const behind = v.z > 1;
      const x = Math.round((v.x * 0.5 + 0.5) * w + 8);
      const y = Math.round((-v.y * 0.5 + 0.5) * h - 6);
      const lx = Math.max(6, Math.min(x, w - r.label.offsetWidth - 12));
      const ly = Math.max(6, Math.min(y, h - 40)); // stay clear of the hint line at the bottom
      r.label.style.transform = `translate(${lx}px, ${ly}px)`;
      r.label.style.opacity = behind ? "0" : "1";
    }
  }

  dispose() {
    for (const r of this.rings) {
      r.base.geometry.dispose();
      r.used.geometry.dispose();
      r.extra.geometry.dispose();
      r.label.remove();
    }
    for (const m of this.mats) m.dispose();
    this.stream.geometry.dispose();
    this.streamMat.dispose();
  }
}
