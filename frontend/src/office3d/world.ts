// 3D korporativ ofis: bino, xonalar (bo'limlar), rahbariyat, AI markazi, yig'ilishlar zali va odamlar.
// Faqat three.js; React faqat o'rab turadi (Office3D.tsx).
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { CSS2DObject, CSS2DRenderer } from "three/examples/jsm/renderers/CSS2DRenderer.js";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";

// ------------------------------------------------------------------ ma'lumot turlari (API /api/office/company)
export type Note = { topic: string; label: string; answer: string };
export type Onb = { status: string; done: number; total: number; started_at: string; notes: Note[] } | null;
export type Person = {
  id: number; name: string; address: string | null; position: string | null; is_head: boolean;
  is_director: boolean; username: string | null; onboarding: Onb;
};
export type Dept = { id: number; name: string; pending: boolean; profile: string | null; head: Person | null; staff: Person[] };
export type Invite = { employee_id: number; name: string; status: string };
export type Meeting = { id: number; title: string; starts_at: string; location: string | null; invites: Invite[] } | null;
export type AgentInfo = { key: string; name: string; color: string };
export type Company = { company: string; directors: Person[]; departments: Dept[]; meeting: Meeting; agents: AgentInfo[] };

export type Selection =
  | { kind: "person"; person: Person; room: string }
  | { kind: "room"; roomId: string }
  | null;

// ------------------------------------------------------------------ o'lchamlar
const W = 12;          // xona eni (koridordan devorgacha)
const D = 9;           // xona chuqurligi (koridor bo'ylab)
const GAP = 0.6;
const CX = 2;          // koridorning yarim eni
const WALL_H = 2.5;
const HALL_D = 10;
const SPEED = 2.4;
const PS = 1.3;        // odam o'lchami (ko'rinishi uchun biroz kattaroq)     // yurish tezligi, m/s

const C = {
  bg: 0x0f141b, slab: 0xe4e7ea, corridor: 0xc9cfd6, floor: 0xd8c3a5, floorExec: 0xc9b08e, floorHall: 0xb79a78,
  floorAI: 0x1d2433, frame: 0x1f242b, glass: 0xbfe0ff, desk: 0xf4f5f6, deskLeg: 0x2b3038, chair: 0x2a2f37,
  screen: 0x6fa8ff, skin: [0xf1c9a5, 0xe0ac85, 0xc88f68, 0xa8714f, 0xeab894], hair: [0x1d1a18, 0x2b2420, 0x4a3426, 0x151515, 0x6b4a32],
  shirt: [0x3f7fd9, 0x2fa37a, 0xe08a3c, 0x6b7685, 0xd0525a, 0x2b9fc1, 0x8a6fd6, 0xf2f2f2], suit: 0x1f2a44, pants: 0x2a3140,
  ok: 0x2fbf7a, warn: 0xf0a43a, info: 0x3d8bfd, idle: 0x8a96a6,
  dept: [0x3d8bfd, 0x2fbf7a, 0xf0a43a, 0xe0525a, 0x8a6fd6, 0x23b0c9, 0xd9709c, 0x7fae3a, 0xc98a3a, 0x5b7bd6, 0x45b39c, 0xb86ad1],
};

type V2 = { x: number; z: number };
type RoomGeo = {
  id: string; title: string; cx: number; cz: number; rot: number; lu: number; lv: number;
  doorIn: V2; doorOut: V2; kind: "dept" | "exec" | "ai" | "hall"; dept?: Dept;
};
type Slot = { room: RoomGeo; x: number; z: number; face: number; seated?: boolean };

class Walker {
  group = new THREE.Group();
  body: THREE.Group;
  legs: THREE.Mesh[] = [];
  arms: THREE.Group[] = [];
  badgeColor = 0x3d8bfd;
  ring: THREE.Mesh;
  label: CSS2DObject;
  labelEl: HTMLDivElement;
  path: V2[] = [];
  face = 0;
  phase = Math.random() * 10;
  seatedNow = false;
  target: Slot | null = null;
  fade = 1;
  removing = false;
  constructor(public person: Person, ringColor: number, badge?: number) {
    if (badge != null) this.badgeColor = badge;
    const h = person.id * 2654435761;
    const pick = <T,>(a: T[], k: number) => a[Math.abs(h >> k) % a.length];
    const shirtCol = person.is_director ? C.suit : pick(C.shirt, 3);
    const mat = (c: number, r = 0.75) => new THREE.MeshStandardMaterial({ color: c, roughness: r, metalness: 0.05 });
    this.body = new THREE.Group();
    const skin = mat(pick(C.skin, 5), 0.5), hairM = mat(pick(C.hair, 7), 0.85);
    const pantsM = mat(person.is_director ? 0x1b2335 : C.pants, 0.7), shoeM = mat(0x16181c, 0.4);
    const shirtM = new THREE.MeshPhysicalMaterial({ color: shirtCol, roughness: 0.55, sheen: 0.6, sheenColor: new THREE.Color(0xffffff) });
    const cast = (m: THREE.Mesh) => { m.castShadow = true; return m; };
    // oyoqlar (son + poyabzal) - yurganda tebranadi
    for (const sx of [-1, 1]) {
      const leg = new THREE.Group();
      leg.position.set(0.1 * sx, 0.78, 0);
      const thigh = cast(new THREE.Mesh(new THREE.CapsuleGeometry(0.085, 0.58, 4, 12), pantsM));
      thigh.position.y = -0.36; leg.add(thigh);
      const shoe = cast(new THREE.Mesh(new THREE.CapsuleGeometry(0.075, 0.12, 4, 10), shoeM));
      shoe.rotation.x = Math.PI / 2; shoe.position.set(0, -0.73, 0.05); leg.add(shoe);
      this.legs.push(leg as unknown as THREE.Mesh);
      this.body.add(leg);
    }
    // gavda: yelkasi kengroq, beli torroq
    const torsoGeo = new THREE.LatheGeometry([
      new THREE.Vector2(0.0, 0), new THREE.Vector2(0.17, 0.0), new THREE.Vector2(0.19, 0.12), new THREE.Vector2(0.2, 0.32),
      new THREE.Vector2(0.235, 0.5), new THREE.Vector2(0.235, 0.56), new THREE.Vector2(0.17, 0.64), new THREE.Vector2(0.06, 0.67),
    ], 24);
    const torso = cast(new THREE.Mesh(torsoGeo, shirtM));
    torso.position.y = 0.78; torso.scale.set(1, 1, 0.68); this.body.add(torso);
    if (person.is_director) {   // oq ko'ylak + qizil galstuk
      const shirtV = new THREE.Mesh(new THREE.ConeGeometry(0.075, 0.24, 3), mat(0xf4f6f8, 0.5));
      shirtV.rotation.x = Math.PI; shirtV.position.set(0, 1.33, 0.142); shirtV.scale.z = 0.25; this.body.add(shirtV);
      const tie = new THREE.Mesh(new THREE.BoxGeometry(0.045, 0.26, 0.015), mat(0xd0101a, 0.45));
      tie.position.set(0, 1.25, 0.158); this.body.add(tie);
    } else {   // bo'lim rangidagi beyjik
      const badge = new THREE.Mesh(new THREE.BoxGeometry(0.07, 0.09, 0.012), new THREE.MeshBasicMaterial({ color: this.badgeColor, toneMapped: false }));
      badge.position.set(0.09, 1.22, 0.16); this.body.add(badge);
    }
    // qo'llar (yelkadan osilib turadi, yurganda tebranadi)
    for (const sx of [-1, 1]) {
      const arm = new THREE.Group();
      arm.position.set(0.255 * sx, 1.36, 0);
      const up = cast(new THREE.Mesh(new THREE.CapsuleGeometry(0.06, 0.44, 4, 10), shirtM));
      up.position.y = -0.26; arm.add(up);
      const hand = cast(new THREE.Mesh(new THREE.SphereGeometry(0.058, 12, 10), skin));
      hand.position.y = -0.55; arm.add(hand);
      arm.rotation.z = 0.06 * sx;
      this.arms.push(arm);
      this.body.add(arm);
    }
    // bo'yin va bosh (biroz kattaroq - zamonaviy uslub)
    const neck = new THREE.Mesh(new THREE.CylinderGeometry(0.055, 0.065, 0.1, 12), skin);
    neck.position.y = 1.48; this.body.add(neck);
    const head = cast(new THREE.Mesh(new THREE.SphereGeometry(0.165, 28, 22), skin));
    head.position.y = 1.66; head.scale.set(0.95, 1.05, 0.98); this.body.add(head);
    for (const ex of [-1, 1]) {
      const eye = new THREE.Mesh(new THREE.SphereGeometry(0.019, 10, 8), mat(0x15171b, 0.3));
      eye.position.set(0.055 * ex, 1.68, 0.148); this.body.add(eye);
      const ear = new THREE.Mesh(new THREE.SphereGeometry(0.035, 10, 8), skin);
      ear.position.set(0.16 * ex, 1.66, 0); ear.scale.set(0.5, 1, 0.8); this.body.add(ear);
    }
    const style = Math.abs(h >> 11) % 3;
    const cap = new THREE.Mesh(new THREE.SphereGeometry(0.175, 28, 16, 0, Math.PI * 2, 0, Math.PI * (style === 2 ? 0.62 : 0.5)), hairM);
    cap.position.y = 1.685; cap.rotation.x = -0.32; cast(cap); this.body.add(cap);
    if (style === 1) {   // yon tomonga taralgan
      const fr = new THREE.Mesh(new THREE.CapsuleGeometry(0.05, 0.16, 4, 8), hairM);
      fr.rotation.z = Math.PI / 2; fr.position.set(0.03, 1.81, 0.1); this.body.add(fr);
    }
    if (style === 2) {   // orqada tugilgan soch
      const bun = new THREE.Mesh(new THREE.SphereGeometry(0.08, 16, 12), hairM);
      bun.position.set(0, 1.74, -0.17); this.body.add(bun);
    }
    this.group.add(this.body);

    this.ring = new THREE.Mesh(new THREE.RingGeometry(0.3, 0.4, 48),
      new THREE.MeshBasicMaterial({ color: ringColor, transparent: true, opacity: 0.85, side: THREE.DoubleSide }));
    this.ring.rotation.x = -Math.PI / 2;
    this.ring.position.y = 0.02;
    this.group.add(this.ring);

    this.labelEl = document.createElement("div");
    this.labelEl.className = "o3-label";
    this.label = new CSS2DObject(this.labelEl);
    this.label.position.set(0, 2.15, 0);
    this.group.add(this.label);
    this.group.traverse((o) => (o.userData.personId = person.id));
    this.update(person, ringColor);
  }
  update(p: Person, ringColor: number) {
    this.person = p;
    (this.ring.material as THREE.MeshBasicMaterial).color.setHex(ringColor);
    const o = p.onboarding;
    const chip = p.is_director ? `<i class="d">rahbar</i>`
      : o && o.status === "done" ? `<i class="ok">tanishildi</i>`
      : o ? `<i class="w">o'rganilmoqda ${o.done}/${o.total}</i>` : "";
    this.labelEl.innerHTML = `<b>${esc(p.address || p.name)}</b><small>${esc(p.position || "")}</small>${chip}`;
  }
  dispose() {
    this.group.traverse((o) => {
      const m = o as THREE.Mesh;
      if (m.geometry) m.geometry.dispose();
      if (m.material) (Array.isArray(m.material) ? m.material : [m.material]).forEach((x) => x.dispose());
    });
    this.labelEl.remove();
  }
}

const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

const deptColor = (id: number) => C.dept[Math.abs(id) % C.dept.length];

function ringColorFor(p: Person) {
  if (p.is_director) return C.info;
  if (!p.onboarding) return C.idle;
  return p.onboarding.status === "done" ? C.ok : C.warn;
}

// ------------------------------------------------------------------ dunyo
export class OfficeWorld {
  renderer: THREE.WebGLRenderer;
  labels: CSS2DRenderer;
  scene = new THREE.Scene();
  camera: THREE.PerspectiveCamera;
  controls: OrbitControls;
  staticGroup = new THREE.Group();
  rooms: RoomGeo[] = [];
  roomLabels: Map<string, HTMLDivElement> = new Map();
  walkers = new Map<number, Walker>();
  agents: { g: THREE.Group; base: number; label: HTMLDivElement }[] = [];
  leds: THREE.Mesh[] = [];
  screenCanvas = document.createElement("canvas");
  screenTex: THREE.CanvasTexture;
  clock = new THREE.Clock();
  layoutSig = "";
  first = true;
  data: Company | null = null;
  bounds = { z0: 0, z1: 0 };
  entrance: V2 = { x: 0, z: 0 };
  selectedId: number | null = null;
  hoverId: number | null = null;
  camAnim: { t: number; fromP: THREE.Vector3; toP: THREE.Vector3; fromT: THREE.Vector3; toT: THREE.Vector3 } | null = null;
  raf = 0;
  ray = new THREE.Raycaster();
  ptr = new THREE.Vector2();
  floorMeshes: THREE.Mesh[] = [];
  onSelect: (s: Selection) => void = () => {};
  onArrive: (p: Person, room: string) => void = () => {};
  private ro: ResizeObserver;
  private downAt = { x: 0, y: 0 };

  constructor(private host: HTMLElement) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.05;
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    host.appendChild(this.renderer.domElement);
    this.labels = new CSS2DRenderer();
    this.labels.domElement.className = "o3-labels";
    host.appendChild(this.labels.domElement);

    this.scene.background = skyGradient();
    this.scene.fog = new THREE.Fog(0x1a2230, 110, 230);
    this.camera = new THREE.PerspectiveCamera(38, 1, 0.5, 400);
    this.camera.position.set(42, 44, 48);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.maxPolarAngle = 1.32;
    this.controls.minDistance = 8;
    this.controls.maxDistance = 130;
    this.controls.screenSpacePanning = false;

    // zamonaviy ko'rinish: xona muhitidan yumshoq aks-sado (shisha, metall, stol ustlari)
    const pm = new THREE.PMREMGenerator(this.renderer);
    this.scene.environment = pm.fromScene(new RoomEnvironment(), 0.04).texture;
    pm.dispose();
    const hemi = new THREE.HemisphereLight(0xf2f6ff, 0x8a8f96, 0.9);
    this.scene.add(hemi);
    const sun = new THREE.DirectionalLight(0xfff3e2, 2.1);
    sun.position.set(-30, 60, 25);
    sun.castShadow = true;
    sun.shadow.mapSize.set(3072, 3072);
    sun.shadow.radius = 4;
    const sc = sun.shadow.camera;
    sc.left = -45; sc.right = 45; sc.top = 60; sc.bottom = -60; sc.near = 10; sc.far = 160;
    sun.shadow.bias = -0.0004;
    sun.shadow.normalBias = 0.02;
    this.scene.add(sun);
    const fill = new THREE.DirectionalLight(0xbfd4ff, 0.45);
    fill.position.set(40, 30, -30);
    this.scene.add(fill);

    this.screenCanvas.width = 1024;
    this.screenCanvas.height = 576;
    this.screenTex = new THREE.CanvasTexture(this.screenCanvas);
    this.screenTex.colorSpace = THREE.SRGBColorSpace;
    this.scene.add(this.staticGroup);

    const el = this.renderer.domElement;
    el.addEventListener("pointermove", this.onMove);
    el.addEventListener("pointerdown", (e) => (this.downAt = { x: e.clientX, y: e.clientY }));
    el.addEventListener("pointerup", this.onClick);
    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(host);
    this.resize();
    this.loop();
  }

  // ---------------------------------------------------------------- ma'lumotni sahnaga moslash
  sync(data: Company, seen: Set<number>) {
    this.data = data;
    const sig = JSON.stringify([data.departments.map((d) => [d.id, d.name, d.staff.length]), data.agents.map((a) => a.key)]);
    if (sig !== this.layoutSig) {
      this.layoutSig = sig;
      this.buildStatic(data);
    }
    this.drawScreen(data.meeting);
    const slots = this.assignSlots(data);
    const alive = new Set<number>();
    for (const [pid, slot] of slots) {
      const p = this.personById(data, pid)!;
      alive.add(pid);
      let w = this.walkers.get(pid);
      if (!w) {
        w = new Walker(p, ringColorFor(p), slot.room.dept ? deptColor(slot.room.dept.id) : 0x3d8bfd);
        this.walkers.set(pid, w);
        this.scene.add(w.group);
        if (this.first || seen.has(pid)) {
          this.place(w, slot);
        } else {   // yangi odam - kirish eshigidan kirib keladi
          w.group.position.set(this.entrance.x, 0, this.entrance.z);
          w.fade = 0;
          w.path = [{ x: 0, z: this.entrance.z - 3 }, slot.room.doorOut, slot.room.doorIn, { x: slot.x, z: slot.z }];
          w.target = slot;
          this.onArrive(p, slot.room.title);
        }
      } else {
        w.update(p, ringColorFor(p));
        const cur = w.target;
        if (!cur || cur.room.id !== slot.room.id || Math.hypot(cur.x - slot.x, cur.z - slot.z) > 0.05) {
          if (this.first) this.place(w, slot);
          else this.walkTo(w, slot);
        }
      }
    }
    for (const [pid, w] of this.walkers) if (!alive.has(pid)) w.removing = true;
    this.first = false;
  }

  private personById(d: Company, id: number): Person | undefined {
    return d.directors.find((p) => p.id === id)
      ?? d.departments.flatMap((r) => [r.head, ...r.staff]).find((p) => p && p.id === id) ?? undefined;
  }

  private place(w: Walker, s: Slot) {
    w.group.position.set(s.x, 0, s.z);
    w.face = s.face;
    w.group.rotation.y = s.face;
    w.path = [];
    w.target = s;
    w.seatedNow = !!s.seated;
  }

  private walkTo(w: Walker, s: Slot) {
    const p = w.group.position;
    const from = this.roomAt(p.x, p.z);
    const pts: V2[] = [];
    if (from && from.id !== s.room.id) pts.push(from.doorIn, from.doorOut);
    if (!from || from.id !== s.room.id) pts.push(s.room.doorOut, s.room.doorIn);
    pts.push({ x: s.x, z: s.z });
    w.path = pts;
    w.target = s;
    w.seatedNow = false;
  }

  private roomAt(x: number, z: number): RoomGeo | undefined {
    return this.rooms.find((r) => {
      const dx = x - r.cx, dz = z - r.cz;
      const du = dx * Math.cos(r.rot) + dz * Math.sin(r.rot);
      const dv = -dx * Math.sin(r.rot) + dz * Math.cos(r.rot);
      return Math.abs(du) <= r.lu / 2 && Math.abs(dv) <= r.lv / 2;
    });
  }

  // xona ichidagi (u,v) -> dunyo (x,z). u - eshik tomonga.
  private toWorld(r: RoomGeo, u: number, v: number): V2 {
    return { x: r.cx + u * Math.cos(r.rot) - v * Math.sin(r.rot), z: r.cz + u * Math.sin(r.rot) + v * Math.cos(r.rot) };
  }
  private faceU(r: RoomGeo, sign = 1) {   // +u tomonga qarash burchagi
    return Math.atan2(Math.cos(r.rot) * sign, Math.sin(r.rot) * sign);
  }

  private deskSlots(r: RoomGeo): { head: { u: number; v: number }; staff: { u: number; v: number }[] } {
    const staff: { u: number; v: number }[] = [];
    const n = r.dept?.staff.length ?? 0;
    // ko'p xodimli bo'lim - zich "bench" stollar (har kimga o'z joyi)
    const [u0, du, dv, pv] = n > 6 ? [-r.lu / 2 + 3.8, 1.75, 1.55, 1.3] : [-r.lu / 2 + 4.6, 2.6, 2.5, 2];
    for (let u = u0; u <= r.lu / 2 - 1.5; u += du)
      for (let v = -r.lv / 2 + pv; v <= r.lv / 2 - pv + 0.1; v += dv) staff.push({ u, v });
    return { head: { u: -r.lu / 2 + 2.2, v: 0 }, staff };
  }
  private meetingActive(m: Meeting) {
    if (!m) return false;
    const t = new Date(m.starts_at).getTime(), n = Date.now();
    return n >= t - 15 * 60e3 && n <= t + 90 * 60e3;
  }
  private assignSlots(d: Company): Map<number, Slot> {
    const out = new Map<number, Slot>();
    const exec = this.rooms.find((r) => r.kind === "exec")!;
    const hall = this.rooms.find((r) => r.kind === "hall")!;
    d.directors.forEach((p, i) => {
      const v = (i - (d.directors.length - 1) / 2) * 3.2;
      const w = this.toWorld(exec, -exec.lu / 2 + 1.3, v);
      out.set(p.id, { room: exec, x: w.x, z: w.z, face: this.faceU(exec), seated: true });
    });
    for (const r of this.rooms) {
      if (r.kind !== "dept" || !r.dept) continue;
      const s = this.deskSlots(r);
      if (r.dept.head) {
        const w = this.toWorld(r, s.head.u - 0.9, s.head.v);
        out.set(r.dept.head.id, { room: r, x: w.x, z: w.z, face: this.faceU(r), seated: true });
      }
      r.dept.staff.forEach((p, i) => {
        const k = i - s.staff.length;   // stol yetmasa - eshik yonida tartibli turishadi
        const sl = s.staff[i] ?? { u: r.lu / 2 - 0.6 - (k % 3) * 0.75, v: -r.lv / 2 + 0.9 + Math.floor(k / 3) * 0.8 };
        const w = this.toWorld(r, sl.u - 0.75, sl.v);
        out.set(p.id, { room: r, x: w.x, z: w.z, face: this.faceU(r), seated: i < s.staff.length });
      });
    }
    // yig'ilish vaqti: "kelaman" deganlar zalga o'tadi
    if (this.meetingActive(d.meeting)) {
      const seats = this.hallSeats(hall);
      let k = 0;
      for (const iv of d.meeting!.invites) {
        if (!["accepted", "attended", "present"].includes(iv.status) || !out.has(iv.employee_id) || k >= seats.length) continue;
        out.set(iv.employee_id, seats[k++]);
      }
    }
    return out;
  }

  private hallSeats(h: RoomGeo): Slot[] {
    const seats: Slot[] = [];
    for (let i = 0; i < 7; i++) {
      const v = -6 + i * 2;
      for (const s of [-1, 1]) {
        const w = this.toWorld(h, s * 1.85, v);
        seats.push({ room: h, x: w.x, z: w.z, face: this.faceU(h, -s), seated: true });
      }
    }
    return seats;
  }

  // ---------------------------------------------------------------- statik qism (bino)
  private clearStatic() {
    this.staticGroup.traverse((o) => {
      const m = o as THREE.Mesh;
      if (m.geometry) m.geometry.dispose();
      if (m.material) (Array.isArray(m.material) ? m.material : [m.material]).forEach((x) => { if (x !== this.screenMat) x.dispose(); });
    });
    this.staticGroup.children.slice().forEach((c) => this.staticGroup.remove(c));
    this.roomLabels.forEach((el) => el.remove());
    this.roomLabels.clear();
    this.agents.forEach((a) => a.label.remove());
    this.agents = [];
    this.leds = [];
    this.floorMeshes = [];
  }

  private screenMat = new THREE.MeshBasicMaterial({ toneMapped: false });

  private buildStatic(d: Company) {
    this.clearStatic();
    this.screenMat.map = this.screenTex;
    const g = this.staticGroup;
    const rows = Math.max(1, Math.ceil(d.departments.length / 2));
    const zDept0 = GAP;
    const zEnd = zDept0 + rows * (D + GAP);
    const zHall1 = -D - GAP, zHall0 = zHall1 - HALL_D;
    const zLobby = zEnd + 7;
    this.bounds = { z0: zHall0, z1: zLobby };
    this.entrance = { x: 0, z: zLobby - 0.6 };
    const xL = -CX - W, xR = CX + W;

    // poydevor, koridor, qabulxona
    box(g, (xR - xL) + 3, 0.4, zLobby - zHall0 + 3, 0, -0.2, (zHall0 + zLobby) / 2, C.slab, 0.95, true);
    box(g, CX * 2, 0.04, zLobby - zHall1, 0, 0.02, (zHall1 + zLobby) / 2, C.corridor, 0.6, true);
    box(g, 18, 0.04, 6.4, 0, 0.025, zEnd + 3.6, C.corridor, 0.6, true);
    // koridor chiroqlari (shiftdagi panel o'rniga polga nurli chiziq)
    for (let z = zHall1 + 1.5; z < zEnd; z += 3.2) {
      const strip = box(g, 0.08, 0.01, 1.6, -CX + 0.25, 0.05, z, 0x9cc3ff, 0.3, false);
      (strip.material as THREE.MeshStandardMaterial).emissive.setHex(0x3d6db0);
      const s2 = strip.clone(); s2.position.x = CX - 0.25; g.add(s2);
    }
    // qabulxona stoli va logotip devori
    box(g, 4.2, 1.05, 0.9, 0, 0.53, zEnd + 2.6, 0xd5d8dc, 0.4, true);
    box(g, 4.4, 0.06, 1.1, 0, 1.08, zEnd + 2.6, 0x2a3440, 0.3, true);
    const logo = makeText(d.company.toUpperCase(), 38, "#e6ebf1", 900, 110);
    const logoMesh = new THREE.Mesh(new THREE.PlaneGeometry(6.5, 0.8), new THREE.MeshBasicMaterial({ map: logo, transparent: true, toneMapped: false }));
    logoMesh.position.set(0, 0.06, zLobby - 1.4);
    logoMesh.rotation.x = -Math.PI / 2;
    g.add(logoMesh);
    // kirish eshigi (shisha)
    glassWall(g, -6, zLobby, -1.4, zLobby);
    glassWall(g, 1.4, zLobby, 6, zLobby);
    const doorFrame = box(g, 2.9, 0.12, 0.12, 0, WALL_H, zLobby, C.frame, 0.4, false);
    doorFrame.castShadow = false;
    for (const x of [-9, -7, 7, 9]) plant(g, x, zEnd + 1.2);
    for (let z = zHall1 + 4; z < zEnd - 2; z += 9.6) { plant(g, -CX + 0.45, z); plant(g, CX - 0.45, z + 4.8); }

    this.rooms = [];
    const mk = (id: string, title: string, kind: RoomGeo["kind"], cx: number, cz: number, rot: number, lu: number, lv: number, dept?: Dept): RoomGeo => {
      const r: RoomGeo = { id, title, kind, cx, cz, rot, lu, lv, dept, doorIn: { x: 0, z: 0 }, doorOut: { x: 0, z: 0 } };
      r.doorIn = this.toWorld(r, lu / 2 - 0.9, 0);
      r.doorOut = this.toWorld(r, lu / 2 + 1.1, 0);
      r.doorOut.x = kind === "hall" ? 0 : r.doorOut.x;
      this.rooms.push(r);
      return r;
    };
    // yuqori qator: rahbariyat (chap), AI markazi (o'ng), yig'ilishlar zali (oxirida)
    const exec = mk("exec", "Rahbariyat", "exec", xL + W / 2, -D / 2, 0, W, D);
    const ai = mk("ai", "AI markazi", "ai", xR - W / 2, -D / 2, Math.PI, W, D);
    const hall = mk("hall", "Yig'ilishlar zali", "hall", 0, (zHall0 + zHall1) / 2, Math.PI / 2, HALL_D, xR - xL);
    d.departments.forEach((dep, i) => {
      const left = i % 2 === 0, row = Math.floor(i / 2);
      const cz = zDept0 + row * (D + GAP) + D / 2;
      mk(`d${dep.id}`, dep.pending ? `Aniqlanmoqda` : dep.name, "dept", left ? xL + W / 2 : xR - W / 2, cz, left ? 0 : Math.PI, W, D, dep);
    });

    for (const r of this.rooms) {
      const floorCol = r.kind === "exec" ? C.floorExec : r.kind === "hall" ? C.floorHall : r.kind === "ai" ? C.floorAI : C.floor;
      const fw = Math.abs(Math.cos(r.rot)) > 0.5 ? r.lu : r.lv, fd = Math.abs(Math.cos(r.rot)) > 0.5 ? r.lv : r.lu;
      const fl = box(g, fw - 0.1, 0.06, fd - 0.1, r.cx, 0.04, r.cz, floorCol, 0.55, true);
      fl.userData.roomId = r.id;
      this.floorMeshes.push(fl);
      // rang chizig'i eshik oldida
      const acc = r.kind === "exec" ? 0x3d8bfd : r.kind === "ai" ? 0x8b7bff : r.kind === "hall" ? 0xf0a43a : r.dept?.pending ? 0x8a96a6 : deptColor(r.dept!.id);
      if (r.kind === "dept" || r.kind === "exec") {   // bo'lim rangidagi gilam
        const rw = (Math.abs(Math.cos(r.rot)) > 0.5 ? r.lu : r.lv) * 0.62, rd = (Math.abs(Math.cos(r.rot)) > 0.5 ? r.lv : r.lu) * 0.62;
        const rug = new THREE.Mesh(new THREE.BoxGeometry(rw, 0.012, rd), new THREE.MeshStandardMaterial({ color: acc, roughness: 0.95, transparent: true, opacity: 0.22 }));
        const rc = this.toWorld(r, -0.6, 0);
        rug.position.set(rc.x, 0.075, rc.z); rug.receiveShadow = true; g.add(rug);
      }
      const p = this.toWorld(r, r.lu / 2 - 0.25, 0);
      const strip = box(g, Math.abs(Math.cos(r.rot)) > 0.5 ? 0.08 : r.lv - 1, 0.012, Math.abs(Math.cos(r.rot)) > 0.5 ? r.lv - 1 : 0.08, p.x, 0.08, p.z, acc, 0.3, false);
      (strip.material as THREE.MeshStandardMaterial).emissive.setHex(acc);
      (strip.material as THREE.MeshStandardMaterial).emissiveIntensity = 0.6;
      this.walls(g, r);
      this.roomLabel(r);
      if (r.kind === "dept") this.furnishDept(g, r);
    }
    this.furnishExec(g, exec);
    this.furnishAI(g, ai, d.agents);
    this.furnishHall(g, hall);

    const midZ = (zHall0 + zLobby) / 2;
    this.controls.target.set(0, 0, midZ);
    if (this.first) {
      const span = zLobby - zHall0;
      if (this.camera.aspect < 1) {
        // telefon (tik ekran): bino uzunasiga ekranga sig'adi - koridor bo'ylab yuqoridan qaraymiz
        const k = Math.min(1.6, Math.sqrt(0.75 / this.camera.aspect));
        this.camera.position.set(6 * k, Math.max(34, span * 0.95) * k, midZ + span * 0.62 * k);
      } else {
        this.camera.position.set(26, Math.max(30, span * 0.72), midZ + span * 0.55);
      }
    }
  }

  private walls(g: THREE.Group, r: RoomGeo) {
    const c = (u: number, v: number) => this.toWorld(r, u, v);
    const hu = r.lu / 2, hv = r.lv / 2, door = r.kind === "hall" ? 1.6 : 0.95;
    const segs: [V2, V2][] = [
      [c(-hu, -hv), c(-hu, hv)], [c(-hu, -hv), c(hu, -hv)], [c(-hu, hv), c(hu, hv)],
      [c(hu, -hv), c(hu, -door)], [c(hu, door), c(hu, hv)],
    ];
    for (const [a, b] of segs) glassWall(g, a.x, a.z, b.x, b.z);
  }

  private roomLabel(r: RoomGeo) {
    const el = document.createElement("div");
    el.className = `o3-room o3-${r.kind}${r.dept?.pending ? " o3-pend" : ""}`;
    const n = r.dept ? (r.dept.head ? 1 : 0) + r.dept.staff.length : r.kind === "exec" ? this.data?.directors.length ?? 0 : 0;
    el.innerHTML = `<span>${esc(r.title)}</span>${r.kind === "dept" || r.kind === "exec" ? `<em>${n}</em>` : ""}`;
    const o = new CSS2DObject(el);
    const p = this.toWorld(r, 0, 0);
    o.position.set(p.x, WALL_H + 0.9, p.z);
    this.staticGroup.add(o);
    this.roomLabels.set(r.id, el);
  }

  private furnishDept(g: THREE.Group, r: RoomGeo) {
    const s = this.deskSlots(r);
    const used = Math.max(2, r.dept!.staff.length);
    const put = (u: number, v: number, big: boolean) => {
      const w = this.toWorld(r, u, v);
      desk(g, w.x, w.z, r.rot, big);
      const ch = this.toWorld(r, u - (big ? 0.95 : 0.8), v);
      chair(g, ch.x, ch.z, r.rot);
    };
    put(s.head.u, s.head.v, true);
    s.staff.slice(0, Math.min(s.staff.length, used)).forEach((p) => put(p.u, p.v, false));
    const sh = this.toWorld(r, -r.lu / 2 + 0.35, r.lv / 2 - 1.4);
    shelf(g, sh.x, sh.z, r.rot);
    const pl = this.toWorld(r, r.lu / 2 - 0.7, r.lv / 2 - 0.7);
    plant(g, pl.x, pl.z);
  }

  private furnishExec(g: THREE.Group, r: RoomGeo) {
    const n = Math.max(2, this.data?.directors.length ?? 2);
    for (let i = 0; i < n; i++) {
      const v = (i - (n - 1) / 2) * 3.2;
      const w = this.toWorld(r, -r.lu / 2 + 2.3, v);
      desk(g, w.x, w.z, r.rot, true);
      const ch = this.toWorld(r, -r.lu / 2 + 1.3, v);
      chair(g, ch.x, ch.z, r.rot, true);
    }
    // kichik muzokara stoli
    const t = this.toWorld(r, 2.2, 0);
    const tb = new THREE.Mesh(new THREE.CylinderGeometry(1.1, 1.1, 0.05, 40), std(0xd9dce0, 0.35));
    tb.position.set(t.x, 0.75, t.z); tb.castShadow = tb.receiveShadow = true; g.add(tb);
    const leg = new THREE.Mesh(new THREE.CylinderGeometry(0.08, 0.3, 0.73, 16), std(C.deskLeg, 0.5));
    leg.position.set(t.x, 0.37, t.z); g.add(leg);
    for (let a = 0; a < 4; a++) {
      const ang = a * Math.PI / 2 + Math.PI / 4;
      chair(g, t.x + Math.cos(ang) * 1.6, t.z + Math.sin(ang) * 1.6, Math.atan2(-Math.cos(ang), -Math.sin(ang)), false, true);
    }
    const p1 = this.toWorld(r, -r.lu / 2 + 0.6, r.lv / 2 - 0.6); plant(g, p1.x, p1.z);
    const p2 = this.toWorld(r, -r.lu / 2 + 0.6, -r.lv / 2 + 0.6); plant(g, p2.x, p2.z);
  }

  private furnishAI(g: THREE.Group, r: RoomGeo, agents: AgentInfo[]) {
    // server shkaflari
    for (let i = 0; i < 6; i++) {
      const v = -r.lv / 2 + 1.2 + i * 1.3;
      const w = this.toWorld(r, -r.lu / 2 + 0.7, v);
      const rack = new THREE.Mesh(new THREE.BoxGeometry(1, 2.1, 0.9), std(0x151b23, 0.5, 0.4));
      rack.position.set(w.x, 1.05, w.z); rack.rotation.y = -r.rot; rack.castShadow = true; g.add(rack);
      for (let k = 0; k < 6; k++) {
        const led = new THREE.Mesh(new THREE.BoxGeometry(0.04, 0.04, 0.5),
          new THREE.MeshBasicMaterial({ color: k % 3 === 0 ? 0x3fb67a : 0x58a6ff, toneMapped: false }));
        const lw = this.toWorld(r, -r.lu / 2 + 1.22, v);
        led.position.set(lw.x, 0.4 + k * 0.28, lw.z); led.rotation.y = -r.rot; g.add(led);
        this.leds.push(led);
      }
    }
    // markaziy golografik stol
    const c = this.toWorld(r, 1, 0);
    const base = new THREE.Mesh(new THREE.CylinderGeometry(1.3, 1.45, 0.8, 48), std(0x1a222d, 0.4, 0.5));
    base.position.set(c.x, 0.4, c.z); base.castShadow = true; g.add(base);
    const top = new THREE.Mesh(new THREE.CylinderGeometry(1.32, 1.32, 0.03, 48), new THREE.MeshBasicMaterial({ color: 0x3d8bfd, transparent: true, opacity: 0.5, toneMapped: false }));
    top.position.set(c.x, 0.82, c.z); g.add(top);
    const holo = new THREE.Mesh(new THREE.IcosahedronGeometry(0.42, 1), new THREE.MeshBasicMaterial({ color: 0x7fb2ff, wireframe: true, transparent: true, opacity: 0.7, toneMapped: false }));
    holo.position.set(c.x, 1.55, c.z); holo.userData.spin = true; g.add(holo);
    this.leds.push(holo);
    agents.forEach((a, i) => {
      const ang = (i / agents.length) * Math.PI * 2;
      const ag = new THREE.Group();
      const col = new THREE.Color(a.color || "#58a6ff");
      const m = new THREE.MeshStandardMaterial({ color: col, emissive: col, emissiveIntensity: 0.55, transparent: true, opacity: 0.85, roughness: 0.3 });
      const body = new THREE.Mesh(new THREE.CapsuleGeometry(0.2, 0.55, 6, 14), m); body.position.y = 1.0; ag.add(body);
      const hd = new THREE.Mesh(new THREE.SphereGeometry(0.15, 20, 14), m); hd.position.y = 1.52; ag.add(hd);
      const ring = new THREE.Mesh(new THREE.TorusGeometry(0.32, 0.015, 8, 40), new THREE.MeshBasicMaterial({ color: col, toneMapped: false }));
      ring.rotation.x = Math.PI / 2; ring.position.y = 0.25; ag.add(ring);
      ag.position.set(c.x + Math.cos(ang) * 2.4, 0, c.z + Math.sin(ang) * 2.4);
      ag.rotation.y = Math.atan2(c.x - ag.position.x, c.z - ag.position.z);
      const el = document.createElement("div");
      el.className = "o3-label o3-agent";
      el.innerHTML = `<b style="color:${a.color}">${esc(a.name)}</b><small>AI agent</small>`;
      const lb = new CSS2DObject(el); lb.position.y = 2.0; ag.add(lb);
      g.add(ag);
      this.agents.push({ g: ag, base: i, label: el });
    });
  }

  private furnishHall(g: THREE.Group, r: RoomGeo) {
    const c = this.toWorld(r, 0, 0);
    const len = 14.5;
    const tableGeo = new THREE.BoxGeometry(2.6, 0.07, len);
    const t = new THREE.Mesh(tableGeo, std(0x6b5442, 0.45));
    t.position.set(c.x, 0.76, c.z); t.rotation.y = -r.rot; t.castShadow = t.receiveShadow = true; g.add(t);
    for (const s of [-1, 1]) {
      const leg = new THREE.Mesh(new THREE.BoxGeometry(1.8, 0.72, 0.12), std(C.deskLeg, 0.5));
      const w = this.toWorld(r, 0, s * (len / 2 - 1));
      leg.position.set(w.x, 0.37, w.z); leg.rotation.y = -r.rot; g.add(leg);
    }
    for (const seat of this.hallSeats(r)) chair(g, seat.x, seat.z, seat.face, true, true);
    // devordagi ekran
    const sw = this.toWorld(r, -r.lu / 2 + 0.15, 0);
    const scr = new THREE.Mesh(new THREE.PlaneGeometry(6.4, 3.6), this.screenMat);
    scr.position.set(sw.x, 1.9, sw.z);
    scr.rotation.y = this.faceU(r);
    g.add(scr);
    const bezel = new THREE.Mesh(new THREE.BoxGeometry(6.6, 3.8, 0.08), std(0x0d1117, 0.4));
    bezel.position.set(sw.x, 1.9, sw.z); bezel.rotation.y = this.faceU(r); bezel.position.addScaledVector(dirOf(bezel.rotation.y), -0.06);
    g.add(bezel);
    for (const v of [-r.lv / 2 + 0.8, r.lv / 2 - 0.8]) { const p = this.toWorld(r, -r.lu / 2 + 0.8, v); plant(g, p.x, p.z); }
  }

  private drawScreen(m: Meeting) {
    const cv = this.screenCanvas, x = cv.getContext("2d")!;
    const g = x.createLinearGradient(0, 0, 0, cv.height);
    g.addColorStop(0, "#0e1a2b"); g.addColorStop(1, "#0a111c");
    x.fillStyle = g; x.fillRect(0, 0, cv.width, cv.height);
    x.fillStyle = "#3d8bfd"; x.fillRect(0, 0, cv.width, 8);
    x.font = "600 30px Inter, system-ui, sans-serif"; x.fillStyle = "#7d8896";
    x.fillText("YIG'ILISHLAR ZALI", 48, 70);
    if (!m) {
      x.font = "600 54px Inter, system-ui, sans-serif"; x.fillStyle = "#e6ebf1";
      x.fillText("Rejalashtirilgan yig'ilish yo'q", 48, 300);
    } else {
      const d = new Date(m.starts_at);
      const hh = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
      x.font = "700 96px Inter, system-ui, sans-serif"; x.fillStyle = "#e6ebf1"; x.fillText(hh, 48, 180);
      x.font = "600 40px Inter, system-ui, sans-serif"; x.fillStyle = "#b8c2cf";
      x.fillText((m.title || "Yig'ilish").slice(0, 34), 330, 165);
      const ok = m.invites.filter((i) => ["accepted", "attended", "present"].includes(i.status)).length;
      x.font = "500 28px Inter, system-ui, sans-serif"; x.fillStyle = "#7d8896";
      x.fillText(`${ok} / ${m.invites.length} tasdiqladi`, 330, 205);
      m.invites.slice(0, 8).forEach((iv, i) => {
        const col = i % 2, row = Math.floor(i / 2), X = 48 + col * 480, Y = 290 + row * 66;
        const st = iv.status;
        const [c, t] = ["accepted", "attended", "present"].includes(st) ? ["#3fb67a", "keladi"]
          : st === "pending" ? ["#d6a23a", "kutilmoqda"] : st === "excused" ? ["#58a6ff", "uzrli"] : ["#e5534b", "kelmaydi"];
        x.fillStyle = c; x.beginPath(); x.arc(X + 12, Y - 12, 10, 0, Math.PI * 2); x.fill();
        x.font = "600 32px Inter, system-ui, sans-serif"; x.fillStyle = "#e6ebf1";
        x.fillText(iv.name.replace(/[^\p{L}\p{N}' .-]/gu, "").trim().slice(0, 18), X + 36, Y);
        x.font = "500 24px Inter, system-ui, sans-serif"; x.fillStyle = c; x.fillText(t, X + 340, Y);
      });
    }
    this.screenTex.needsUpdate = true;
  }

  // ---------------------------------------------------------------- kamera
  focus(id: string | "all") {
    const r = this.rooms.find((x) => x.id === id);
    const toT = r ? new THREE.Vector3(r.cx, 0, r.cz) : new THREE.Vector3(0, 0, (this.bounds.z0 + this.bounds.z1) / 2);
    const span = this.bounds.z1 - this.bounds.z0;
    const toP = r ? toT.clone().add(new THREE.Vector3(r.cx < -1 ? -6 : r.cx > 1 ? 6 : 0, 17, 17))
      : new THREE.Vector3(26, Math.max(30, span * 0.72), toT.z + span * 0.55);
    this.camAnim = { t: 0, fromP: this.camera.position.clone(), toP, fromT: this.controls.target.clone(), toT };
  }

  select(id: number | null) {
    this.selectedId = id;
  }

  // ---------------------------------------------------------------- sichqoncha
  private pick(e: PointerEvent): { personId?: number; roomId?: string } {
    const rect = this.renderer.domElement.getBoundingClientRect();
    this.ptr.set(((e.clientX - rect.left) / rect.width) * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1);
    this.ray.setFromCamera(this.ptr, this.camera);
    const objs: THREE.Object3D[] = [...[...this.walkers.values()].map((w) => w.group), ...this.floorMeshes];
    const hit = this.ray.intersectObjects(objs, true).find((h) => h.object.visible);
    if (!hit) return {};
    if (hit.object.userData.personId != null) return { personId: hit.object.userData.personId as number };
    if (hit.object.userData.roomId) return { roomId: hit.object.userData.roomId as string };
    return {};
  }
  private onMove = (e: PointerEvent) => {
    const h = this.pick(e);
    this.hoverId = h.personId ?? null;
    this.renderer.domElement.style.cursor = h.personId != null || h.roomId ? "pointer" : "grab";
  };
  private onClick = (e: PointerEvent) => {
    if (Math.hypot(e.clientX - this.downAt.x, e.clientY - this.downAt.y) > 5) return;   // aylantirish edi
    const h = this.pick(e);
    if (h.personId != null) {
      const w = this.walkers.get(h.personId)!;
      this.selectedId = h.personId;
      this.onSelect({ kind: "person", person: w.person, room: w.target?.room.title ?? "" });
    } else if (h.roomId) {
      this.selectedId = null;
      this.onSelect({ kind: "room", roomId: h.roomId });
      this.focus(h.roomId);
    } else {
      this.selectedId = null;
      this.onSelect(null);
    }
  };

  // ---------------------------------------------------------------- kadr
  private resize() {
    const w = this.host.clientWidth, h = this.host.clientHeight;
    if (!w || !h) return;
    this.renderer.setSize(w, h);
    this.labels.setSize(w, h);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  private loop = () => {
    this.raf = requestAnimationFrame(this.loop);
    const dt = Math.min(0.05, this.clock.getDelta());
    const t = this.clock.elapsedTime;
    if (this.camAnim) {
      const a = this.camAnim;
      a.t = Math.min(1, a.t + dt / 0.9);
      const k = a.t < 0.5 ? 4 * a.t ** 3 : 1 - (-2 * a.t + 2) ** 3 / 2;
      this.camera.position.lerpVectors(a.fromP, a.toP, k);
      this.controls.target.lerpVectors(a.fromT, a.toT, k);
      if (a.t >= 1) this.camAnim = null;
    }
    this.controls.update();
    const dist = this.camera.position.distanceTo(this.controls.target);
    const showAll = dist < 62;

    for (const [pid, w] of this.walkers) {
      const g = w.group;
      if (w.removing) {
        w.fade -= dt * 1.5;
        if (w.fade <= 0) { this.scene.remove(g); w.dispose(); this.walkers.delete(pid); continue; }
      } else if (w.fade < 1) w.fade = Math.min(1, w.fade + dt * 1.2);
      g.scale.setScalar(PS * (0.6 + 0.4 * w.fade));
      let moving = false;
      if (w.path.length) {
        const n = w.path[0];
        const dx = n.x - g.position.x, dz = n.z - g.position.z, d = Math.hypot(dx, dz);
        const step = SPEED * dt;
        if (d <= step) { g.position.x = n.x; g.position.z = n.z; w.path.shift(); }
        else {
          g.position.x += (dx / d) * step; g.position.z += (dz / d) * step;
          w.face = Math.atan2(dx, dz); moving = true;
        }
        if (!w.path.length && w.target) { w.face = w.target.face; w.seatedNow = !!w.target.seated; }
      }
      let dr = w.face - g.rotation.y;
      dr = Math.atan2(Math.sin(dr), Math.cos(dr));
      g.rotation.y += dr * Math.min(1, dt * 8);
      w.phase += dt * (moving ? 9 : 1.4);
      const sw = moving ? Math.sin(w.phase) * 0.55 : 0;
      w.legs[0].rotation.x = sw; w.legs[1].rotation.x = -sw;
      if (w.arms.length) { w.arms[0].rotation.x = -sw * 0.8; w.arms[1].rotation.x = sw * 0.8; }
      if (w.seatedNow && !moving) { w.legs[0].rotation.x = w.legs[1].rotation.x = -1.35; w.arms.forEach((a) => (a.rotation.x = -0.6)); }
      w.body.position.y = moving ? Math.abs(Math.sin(w.phase)) * 0.04 : w.seatedNow ? -0.3 : 0;
      w.body.scale.y = moving ? 1 : 1 + Math.sin(w.phase) * 0.008;
      const sel = this.selectedId === pid, hov = this.hoverId === pid;
      const pulse = w.person.onboarding && w.person.onboarding.status !== "done" ? 0.55 + 0.35 * Math.sin(t * 3 + pid) : 0.85;
      const rm = w.ring.material as THREE.MeshBasicMaterial;
      rm.opacity = (sel ? 1 : pulse) * w.fade;
      w.ring.scale.setScalar(sel ? 1.35 : hov ? 1.15 : 1);
      w.labelEl.classList.toggle("sel", sel);
      w.labelEl.classList.toggle("hide", !(showAll || sel || hov || moving));
      w.labelEl.style.opacity = String(w.fade);
    }
    for (const a of this.agents) {
      a.g.position.y = 0.12 + Math.sin(t * 1.6 + a.base) * 0.06;
      a.label.classList.toggle("hide", dist > 40);
    }
    for (const l of this.leds) {
      if (l.userData.spin) { l.rotation.y += dt * 0.6; l.rotation.x += dt * 0.25; continue; }
      (l.material as THREE.MeshBasicMaterial).opacity = 1;
      l.visible = Math.sin(t * 3 + l.id * 1.7) > -0.6;
    }
    this.renderer.render(this.scene, this.camera);
    this.labels.render(this.scene, this.camera);
  };

  dispose() {
    cancelAnimationFrame(this.raf);
    this.ro.disconnect();
    this.controls.dispose();
    this.walkers.forEach((w) => w.dispose());
    this.clearStatic();
    this.screenTex.dispose();
    this.screenMat.dispose();
    this.renderer.dispose();
    this.renderer.domElement.remove();
    this.labels.domElement.remove();
  }
}

// ------------------------------------------------------------------ yordamchi geometriya
function skyGradient() {
  const c = document.createElement("canvas");
  c.width = 2; c.height = 512;
  const x = c.getContext("2d")!;
  const g = x.createLinearGradient(0, 0, 0, 512);
  g.addColorStop(0, "#2a3446"); g.addColorStop(0.55, "#161d29"); g.addColorStop(1, "#0d1118");
  x.fillStyle = g; x.fillRect(0, 0, 2, 512);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}
function std(color: number, roughness = 0.7, metalness = 0.05) {
  return new THREE.MeshStandardMaterial({ color, roughness, metalness });
}
function dirOf(rotY: number) {
  return new THREE.Vector3(Math.sin(rotY), 0, Math.cos(rotY));
}
function box(g: THREE.Group, w: number, h: number, d: number, x: number, y: number, z: number, color: number, rough = 0.7, recv = true) {
  const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), std(color, rough));
  m.position.set(x, y, z);
  m.receiveShadow = recv;
  m.castShadow = !recv;
  g.add(m);
  return m;
}
function glassWall(g: THREE.Group, ax: number, az: number, bx: number, bz: number) {
  const len = Math.hypot(bx - ax, bz - az);
  if (len < 0.05) return;
  const ang = Math.atan2(bx - ax, bz - az);
  const mx = (ax + bx) / 2, mz = (az + bz) / 2;
  const glass = new THREE.Mesh(new THREE.BoxGeometry(0.05, WALL_H, len),
    new THREE.MeshPhysicalMaterial({ color: C.glass, transparent: true, opacity: 0.16, roughness: 0.03, metalness: 0, reflectivity: 0.6, clearcoat: 1, depthWrite: false }));
  glass.position.set(mx, WALL_H / 2, mz);
  glass.rotation.y = ang;
  g.add(glass);
  const fm = std(C.frame, 0.35, 0.6);
  for (const y of [0.05, WALL_H]) {
    const rail = new THREE.Mesh(new THREE.BoxGeometry(0.06, 0.05, len), fm);
    rail.position.set(mx, y, mz); rail.rotation.y = ang; rail.castShadow = y > 1; g.add(rail);
  }
  const posts = Math.max(1, Math.round(len / 3));
  for (let i = 0; i <= posts; i++) {
    const k = i / posts;
    const post = new THREE.Mesh(new THREE.BoxGeometry(0.05, WALL_H, 0.05), fm);
    post.position.set(ax + (bx - ax) * k, WALL_H / 2, az + (bz - az) * k);
    post.castShadow = true;
    g.add(post);
  }
}
function desk(g: THREE.Group, x: number, z: number, rot: number, big: boolean) {
  const grp = new THREE.Group();
  const w = big ? 1.9 : 1.45, d = big ? 0.95 : 0.75;
  const top = new THREE.Mesh(new THREE.BoxGeometry(d, 0.05, w), std(big ? 0x8a6a52 : C.desk, 0.45));
  top.position.y = 0.75; top.castShadow = top.receiveShadow = true; grp.add(top);
  for (const s of [-1, 1]) {
    const leg = new THREE.Mesh(new THREE.BoxGeometry(d * 0.9, 0.72, 0.05), std(C.deskLeg, 0.5, 0.3));
    leg.position.set(0, 0.37, s * (w / 2 - 0.06)); grp.add(leg);
  }
  const mon = new THREE.Mesh(new THREE.BoxGeometry(0.04, 0.36, 0.6), std(0x0d1117, 0.4));
  mon.position.set(0.2, 1.03, 0); mon.castShadow = true; grp.add(mon);
  const scr = new THREE.Mesh(new THREE.PlaneGeometry(0.56, 0.32), new THREE.MeshBasicMaterial({ color: 0x2a4f80, toneMapped: false }));
  scr.position.set(0.177, 1.03, 0); scr.rotation.y = -Math.PI / 2; grp.add(scr);
  const st = new THREE.Mesh(new THREE.BoxGeometry(0.12, 0.12, 0.04), std(0x0d1117, 0.4));
  st.position.set(0.22, 0.83, 0); grp.add(st);
  grp.position.set(x, 0, z);
  grp.rotation.y = -rot;
  g.add(grp);
}
function chair(g: THREE.Group, x: number, z: number, rot: number, exec = false, rotIsFacing = false) {
  const grp = new THREE.Group();
  const m = std(exec ? 0x1a1f27 : C.chair, 0.6);
  const seat = new THREE.Mesh(new THREE.BoxGeometry(0.5, 0.07, 0.5), m);
  seat.position.y = 0.47; seat.castShadow = true; grp.add(seat);
  const back = new THREE.Mesh(new THREE.BoxGeometry(0.06, exec ? 0.7 : 0.5, 0.48), m);
  back.position.set(-0.24, exec ? 0.85 : 0.74, 0); back.castShadow = true; grp.add(back);
  const pole = new THREE.Mesh(new THREE.CylinderGeometry(0.03, 0.03, 0.42, 8), std(0x7d8896, 0.3, 0.7));
  pole.position.y = 0.23; grp.add(pole);
  const foot = new THREE.Mesh(new THREE.CylinderGeometry(0.26, 0.26, 0.03, 20), std(0x2a323d, 0.4, 0.5));
  foot.position.y = 0.03; grp.add(foot);
  grp.position.set(x, 0, z);
  grp.rotation.y = rotIsFacing ? rot - Math.PI / 2 : -rot;
  g.add(grp);
}
function shelf(g: THREE.Group, x: number, z: number, rot: number) {
  const grp = new THREE.Group();
  const frame = new THREE.Mesh(new THREE.BoxGeometry(0.4, 1.8, 1.8), std(0x2a323d, 0.6));
  frame.position.y = 0.9; frame.castShadow = true; grp.add(frame);
  const cols = [0x3d6db0, 0x3fb67a, 0xd6a23a, 0x8b7bff, 0xb8c2cf];
  for (let r = 0; r < 3; r++) for (let i = 0; i < 6; i++) {
    const b = new THREE.Mesh(new THREE.BoxGeometry(0.3, 0.38, 0.12), std(cols[(r * 6 + i) % cols.length], 0.7));
    b.position.set(0.06, 0.35 + r * 0.55, -0.7 + i * 0.25 + (r % 2) * 0.05); grp.add(b);
  }
  grp.position.set(x, 0, z);
  grp.rotation.y = -rot;
  g.add(grp);
}
function plant(g: THREE.Group, x: number, z: number) {
  const pot = new THREE.Mesh(new THREE.CylinderGeometry(0.24, 0.19, 0.45, 18), std(0xd8d8d4, 0.5));
  pot.position.set(x, 0.23, z); pot.castShadow = true; g.add(pot);
  const leaves = new THREE.Mesh(new THREE.IcosahedronGeometry(0.45, 1), std(0x2f6b45, 0.85));
  leaves.position.set(x, 0.85, z); leaves.scale.set(1, 1.25, 1); leaves.castShadow = true; g.add(leaves);
}
function makeText(text: string, size: number, color: string, w: number, h: number) {
  const c = document.createElement("canvas");
  c.width = w * 2; c.height = h * 2;
  const x = c.getContext("2d")!;
  x.font = `800 ${size * 2}px Inter, system-ui, sans-serif`;
  x.fillStyle = color; x.textAlign = "center"; x.textBaseline = "middle";
  x.letterSpacing = "12px";
  x.fillText(text, c.width / 2, c.height / 2);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}
