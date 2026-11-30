// PSA 보고서 그림 — CAESAR II 모델을 CAESAR 화면처럼 그린다(흰 바탕, 연한 청회색 음영 배관, 초록 밸브와 플랜지, 파란 벨로즈,
// 주황 지지 화살표, 갈색 앵커 판, 왼쪽 아래 좌표축). 형상 계산은 utils/ciiGeometry.js(ciiPlan), 여기는 three.js 메시만.
// 3441 R2 보고서의 CAESAR 캡처(Figure 6.1 TD01, 6.6 TD06-1)와 같은 방향(등각 1)에서 모양을 대조했다(2026-11-25).
import * as THREE from 'three';
import { arcPoint } from '../../../utils/ciiGeometry.js';

// CAESAR 의 기본 보기 방향(카메라가 있는 쪽). 수직축은 Z.
export const VIEW_PRESETS = [
  { key: 'iso1', label: '등각 1', dir: [-1, -1, 1] },
  { key: 'iso2', label: '등각 2', dir: [1, -1, 1] },
  { key: 'iso3', label: '등각 3', dir: [1, 1, 1] },
  { key: 'iso4', label: '등각 4', dir: [-1, 1, 1] },
  { key: 'top', label: '위', dir: [0, -0.001, 1] }, // 바로 위는 회전 축(Z)과 겹쳐 아주 조금 기울인다(화면 위 = +Y)
  { key: 'front', label: '앞 (-Y)', dir: [0, -1, 0] },
  { key: 'side', label: '옆 (+X)', dir: [1, 0, 0] },
];

const COLORS = { pipe: 0xbfd3e6, valve: 0x22c32e, flange: 0x22c32e, expjt: 0x1a3fc8, support: 0xe0a85a, anchor: 0xc08a4a, line: 0x2f5f8f };
const UP = new THREE.Vector3(0, 1, 0);
const v3 = (a) => new THREE.Vector3(a[0], a[1], a[2]);

function materials() {
  return {
    pipe: new THREE.MeshPhongMaterial({ color: COLORS.pipe, specular: 0x666666, shininess: 55 }),
    green: new THREE.MeshPhongMaterial({ color: COLORS.valve, specular: 0x335533, shininess: 40 }),
    blue: new THREE.MeshPhongMaterial({ color: COLORS.expjt, specular: 0x333366, shininess: 50 }),
    support: new THREE.MeshPhongMaterial({ color: COLORS.support, specular: 0x443322, shininess: 30 }),
    anchor: new THREE.MeshPhongMaterial({ color: COLORS.anchor, specular: 0x222222, shininess: 10 }),
    line: new THREE.LineBasicMaterial({ color: COLORS.line }),
    lineGreen: new THREE.LineBasicMaterial({ color: 0x159a20 }),
    lineBlue: new THREE.LineBasicMaterial({ color: COLORS.expjt }),
  };
}

function cylinder(group, a, b, r1, r2, mat, seg = 28) {
  const A = v3(a);
  const d = v3(b).sub(A);
  const L = d.length();
  if (L < 1e-6) return;
  const mesh = new THREE.Mesh(new THREE.CylinderGeometry(r2, r1, L, seg, 1, false), mat);
  mesh.position.copy(A).addScaledVector(d, 0.5);
  mesh.quaternion.setFromUnitVectors(UP, d.normalize());
  group.add(mesh);
}

class ArcCurve extends THREE.Curve {
  constructor(arc) { super(); this.arc = arc; }
  getPoint(t, out = new THREE.Vector3()) { const p = arcPoint(this.arc, t); return out.set(p[0], p[1], p[2]); }
}

function arrow(group, p, d, r, mat) {
  const D = v3(d).normalize();
  const head = r * 1.3;
  const tip = v3(p).addScaledVector(D, -r * 1.05);
  const tail = tip.clone().addScaledVector(D, -r * 3.2);
  cylinder(group, tail.toArray(), tip.clone().addScaledVector(D, -head).toArray(), r * 0.22, r * 0.22, mat, 12);
  const cone = new THREE.Mesh(new THREE.ConeGeometry(r * 0.55, head, 16), mat);
  cone.position.copy(tip).addScaledVector(D, -head / 2);
  cone.quaternion.setFromUnitVectors(UP, D);
  group.add(cone);
}

/** 그림 묶음. lineMode = 중심선만(CAESAR 선 모드), showSupports = 지지 표시 */
export function buildCiiGroup(plan, { lineMode = false, showSupports = true } = {}) {
  const m = materials();
  const group = new THREE.Group();
  if (lineMode) {
    const seg = { pipe: [], green: [], blue: [] };
    plan.pieces.forEach(p => {
      const key = p.kind === 'valve' || p.kind === 'flange' ? 'green' : p.kind === 'expjt' ? 'blue' : 'pipe';
      seg[key].push(...p.a, ...p.b);
    });
    plan.arcs.forEach(arc => {
      for (let i = 0; i < 12; i += 1) seg.pipe.push(...arcPoint(arc, i / 12), ...arcPoint(arc, (i + 1) / 12));
    });
    [['pipe', m.line], ['green', m.lineGreen], ['blue', m.lineBlue]].forEach(([k, mat]) => {
      if (!seg[k].length) return;
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.Float32BufferAttribute(seg[k], 3));
      group.add(new THREE.LineSegments(g, mat));
    });
  } else {
    plan.pieces.forEach(p => {
      if (p.kind === 'expjt') cylinder(group, p.a, p.b, p.r1 * 1.35, p.r1 * 1.35, m.blue);
      else if (p.kind === 'flange') cylinder(group, p.a, p.b, p.r1 * 1.6, p.r1 * 1.6, m.green);
      else if (p.kind === 'valve') {
        cylinder(group, p.a, p.b, p.r1 * 1.25, p.r1 * 1.25, m.green);
        const ball = new THREE.Mesh(new THREE.SphereGeometry(p.r1 * 1.55, 24, 16), m.green);
        ball.position.copy(v3(p.a).lerp(v3(p.b), 0.5));
        group.add(ball);
      } else cylinder(group, p.a, p.b, p.r1, p.r2, m.pipe);
    });
    plan.arcs.forEach(arc => group.add(new THREE.Mesh(new THREE.TubeGeometry(new ArcCurve(arc), 16, arc.r, 24, false), m.pipe)));
  }
  if (showSupports) {
    plan.supports.forEach(s => {
      if (s.anchor) {
        const plate = new THREE.Mesh(new THREE.BoxGeometry(s.r * 3, s.r * 3, s.r * 0.5), m.anchor);
        plate.position.copy(v3(s.p)).add(new THREE.Vector3(0, 0, -s.r * 1.3));
        group.add(plate);
      } else {
        s.dirs.forEach(d => arrow(group, s.p, d, s.r, m.support));
      }
    });
  }
  return group;
}

/** 묶음의 형상과 재질을 풀어 준다(다시 그리거나 창을 닫을 때) */
export function disposeGroup(group) {
  group?.traverse(o => {
    o.geometry?.dispose?.();
    (Array.isArray(o.material) ? o.material : [o.material]).forEach(mt => mt?.dispose?.());
  });
}

/** 직교 카메라를 보기 방향에 놓고 모델 전체가 화면에 들어오게 맞춘다(여백 6%). */
export function fitCamera(camera, plan, preset, aspect) {
  const dir = new THREE.Vector3(...preset.dir).normalize();
  const center = v3(plan.bounds.center);
  const diag = plan.bounds.diag || 1;
  camera.up.set(0, 0, 1); // 회전 조작(OrbitControls)이 Z 축을 위로 알고 있어야 한다
  camera.position.copy(center).addScaledVector(dir, diag * 2);
  camera.near = -diag * 10;
  camera.far = diag * 10;
  camera.lookAt(center);
  camera.updateMatrixWorld();
  const inv = camera.matrixWorldInverse;
  // 화면에 비친 조각 끝점의 범위(상자 모서리보다 꼭 맞는다)
  let x0 = Infinity; let x1 = -Infinity; let y0 = Infinity; let y1 = -Infinity;
  plan.pieces.forEach(pc => [pc.a, pc.b].forEach(a => {
    const p = v3(a).applyMatrix4(inv);
    x0 = Math.min(x0, p.x); x1 = Math.max(x1, p.x); y0 = Math.min(y0, p.y); y1 = Math.max(y1, p.y);
  }));
  if (!Number.isFinite(x0)) { x0 = -1; x1 = 1; y0 = -1; y1 = 1; }
  // 왼쪽 아래는 좌표축 자리 — 모델이 덜 겹치게 그쪽을 8% 비워 둔다
  x0 -= (x1 - x0) * 0.08; y0 -= (y1 - y0) * 0.08;
  const cx = (x0 + x1) / 2; const cy = (y0 + y1) / 2;
  // 여백 10%(왼쪽 아래 좌표축과 덜 겹치게)
  let hw = Math.max((x1 - x0) / 2, 1) * 1.1; let hh = Math.max((y1 - y0) / 2, 1) * 1.1;
  if (hw / hh > aspect) hh = hw / aspect; else hw = hh * aspect;
  // 화면 중심을 카메라 축으로 옮긴다(직교라 시점 이동 = 위치 이동)
  const right = new THREE.Vector3().setFromMatrixColumn(camera.matrixWorld, 0);
  const upv = new THREE.Vector3().setFromMatrixColumn(camera.matrixWorld, 1);
  const target = center.clone().addScaledVector(right, cx).addScaledVector(upv, cy);
  camera.position.copy(target).addScaledVector(dir, diag * 2);
  camera.left = -hw; camera.right = hw; camera.top = hh; camera.bottom = -hh;
  camera.zoom = 1;
  camera.updateProjectionMatrix();
  camera.lookAt(target);
  camera.updateMatrixWorld();
  return target;
}

export function addLights(scene, camera) {
  scene.add(new THREE.AmbientLight(0xffffff, 0.72));
  const key = new THREE.DirectionalLight(0xffffff, 1.0);
  key.position.set(0.3, -0.2, 1.6); // 카메라 기준(카메라에 달아 돌려도 같은 쪽에서 비춘다)
  key.target.position.set(0, 0, -1); // 겨냥점도 카메라에 단다 — 기본값(세계 원점)이면 모델 좌표가 큰 배관에서 빛 방향이 틀어진다
  camera.add(key, key.target);
  scene.add(camera);
}

function labelSprite(text, color) {
  const c = document.createElement('canvas');
  c.width = 64; c.height = 64;
  const g = c.getContext('2d');
  g.font = 'bold 44px Arial';
  g.fillStyle = color;
  g.textAlign = 'center';
  g.textBaseline = 'middle';
  g.fillText(text, 32, 34);
  const sp = new THREE.Sprite(new THREE.SpriteMaterial({ map: new THREE.CanvasTexture(c), depthTest: false }));
  sp.scale.set(0.55, 0.55, 1);
  return sp;
}

/** 왼쪽 아래 좌표축(X 파랑, Y 초록, Z 빨강 — CAESAR 와 같은 색). render(renderer, mainCamera, pixelSize) */
export function createTriad() {
  const scene = new THREE.Scene();
  scene.add(new THREE.AmbientLight(0xffffff, 0.65));
  const camera = new THREE.OrthographicCamera(-1.7, 1.7, 1.7, -1.7, -10, 10);
  const light = new THREE.DirectionalLight(0xffffff, 0.9);
  light.position.set(0.3, -0.2, 1.6);
  light.target.position.set(0, 0, -1);
  camera.add(light, light.target);
  scene.add(camera);
  const axes = [[[1, 0, 0], 0x1f3fd6, 'X', '#1f3fd6'], [[0, 1, 0], 0x22b33a, 'Y', '#22b33a'], [[0, 0, 1], 0xd62020, 'Z', '#d62020']];
  axes.forEach(([d, col, t, css]) => {
    const D = v3(d);
    const mat = new THREE.MeshPhongMaterial({ color: col });
    const shaft = new THREE.Mesh(new THREE.CylinderGeometry(0.07, 0.07, 0.9, 12), mat);
    shaft.position.copy(D).multiplyScalar(0.45);
    shaft.quaternion.setFromUnitVectors(UP, D);
    const head = new THREE.Mesh(new THREE.ConeGeometry(0.17, 0.35, 16), mat);
    head.position.copy(D).multiplyScalar(1.05);
    head.quaternion.setFromUnitVectors(UP, D);
    const label = labelSprite(t, css);
    label.position.copy(D).multiplyScalar(1.5);
    scene.add(shaft, head, label);
  });
  scene.add(new THREE.Mesh(new THREE.SphereGeometry(0.28, 20, 14), new THREE.MeshPhongMaterial({ color: 0xb8b8b8 })));
  return {
    render(renderer, mainCamera, size) {
      camera.quaternion.copy(mainCamera.quaternion);
      camera.position.set(0, 0, 5).applyQuaternion(mainCamera.quaternion);
      camera.up.copy(mainCamera.up);
      camera.updateMatrixWorld();
      const pad = Math.round(size * 0.08);
      renderer.setScissorTest(true);
      renderer.setViewport(pad, pad, size, size);
      renderer.setScissor(pad, pad, size, size);
      renderer.render(scene, camera);
      renderer.setScissorTest(false);
    },
    dispose() { disposeGroup(scene); },
  };
}

/**
 * 화면에 띄우지 않고 그리는 렌더러 — '빠진 모델 그림 모두 만들기'(2026-11-26). 렌더러 하나로 Line 을 차례로 그린다
 * (WebGL 문맥을 Line 마다 만들면 브라우저 한도에 걸린다). 크기는 3D 창 캡처와 비슷하게 CSS 1400 x 860 의 2배 해상도.
 * render(plan, { view, lineMode, showSupports }) → PNG Blob. 다 쓰면 dispose().
 */
export function createOffscreenCiiRenderer({ width = 1400, height = 860, scale = 2 } = {}) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
  renderer.setClearColor(0xffffff, 1);
  renderer.autoClear = false;
  renderer.setPixelRatio(scale);
  renderer.setSize(width, height, false);
  const triad = createTriad();
  return {
    async render(plan, { view = 'iso1', lineMode = false, showSupports = true } = {}) {
      const scene = new THREE.Scene();
      const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, -1, 1);
      camera.up.set(0, 0, 1);
      addLights(scene, camera);
      const group = buildCiiGroup(plan, { lineMode, showSupports });
      scene.add(group);
      fitCamera(camera, plan, VIEW_PRESETS.find(p => p.key === view) || VIEW_PRESETS[0], width / height);
      renderFrame(renderer, scene, camera, triad, width, height);
      const blob = await new Promise(res => renderer.domElement.toBlob(res, 'image/png'));
      disposeGroup(group);
      if (!blob) throw new Error('그림을 만들지 못했습니다.');
      return blob;
    },
    dispose() { triad.dispose(); renderer.dispose(); },
  };
}

/** 한 장 그리기: 모델 + 좌표축. 캔버스 전체 크기(CSS px) 기준 */
export function renderFrame(renderer, scene, camera, triad, cssW, cssH) {
  renderer.setViewport(0, 0, cssW, cssH);
  renderer.setScissorTest(false);
  renderer.clear();
  renderer.render(scene, camera);
  triad.render(renderer, camera, Math.round(Math.min(cssW, cssH) * 0.08 + 36));
}
