// PSA 보고서 그림 — CII 모델 3D 보기와 캡처(2026-11-25).
// CAESAR 화면처럼 그린 모델을 돌려 보고(끌기 회전, 휠 확대, 오른쪽 끌기 이동), 보기 방향 단추로 CAESAR 기본 방향에 맞춘 뒤
// [캡처해 그림에 넣기] → 'Piping model for <Line>.png' 로 그림 폴더에 올린다(같은 이름은 바꿈). 보고서 생성기는 그 그림을 그대로 쓴다.
import React, { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls';
import { Camera, X, Loader2, RotateCcw } from 'lucide-react';
import { ciiPlan } from '../../../utils/ciiGeometry.js';
import { VIEW_PRESETS, buildCiiGroup, disposeGroup, fitCamera, addLights, createTriad, renderFrame } from './ciiScene.js';

const CAPTURE_SCALE = 2; // 캡처는 화면의 2배 해상도(보고서 인쇄용)

/**
 * model = 서버 /cii-model 응답(없으면 loading 또는 error 를 보인다)
 * figureName = 'Piping model for TD01' (확장자 없이), onCapture(File) → 올리기 결과 Promise
 */
export default function PsaCiiViewer({ title, ciiFile, model, loading, error, figureName, onCapture, onClose }) {
  const hostRef = useRef(null);
  const ctxRef = useRef(null); // { renderer, scene, camera, controls, triad, group, plan, draw }
  const [presetKey, setPresetKey] = useState('iso1');
  const [lineMode, setLineMode] = useState(false);
  const [showSupports, setShowSupports] = useState(true);
  const [capturing, setCapturing] = useState(false);

  // 렌더러는 창이 열려 있는 동안 하나
  useEffect(() => {
    const host = hostRef.current;
    if (!host) return undefined;
    const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    renderer.setClearColor(0xffffff, 1);
    renderer.autoClear = false;
    renderer.setPixelRatio(window.devicePixelRatio || 1);
    host.appendChild(renderer.domElement);
    const scene = new THREE.Scene();
    const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, -1, 1);
    camera.up.set(0, 0, 1); // OrbitControls 는 만들 때의 up 을 회전 축으로 쓴다 — CAESAR 처럼 Z 축 둘레로 돌린다
    addLights(scene, camera);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = false;
    controls.screenSpacePanning = true;
    const triad = createTriad();
    const size = () => ({ w: host.clientWidth || 800, h: host.clientHeight || 600 });
    const draw = () => { const { w, h } = size(); renderFrame(renderer, scene, camera, triad, w, h); };
    const resize = () => {
      const { w, h } = size();
      renderer.setSize(w, h, false);
      renderer.domElement.style.width = '100%';
      renderer.domElement.style.height = '100%';
      // 화면 비율이 바뀌면 보이는 높이는 두고 폭만 맞춘다
      const hh = (camera.top - camera.bottom) / 2 || 1;
      camera.left = -hh * (w / h); camera.right = hh * (w / h);
      camera.updateProjectionMatrix();
      draw();
    };
    controls.addEventListener('change', draw);
    const ro = new ResizeObserver(resize);
    ro.observe(host);
    ctxRef.current = { renderer, scene, camera, controls, triad, draw, group: null, plan: null };
    resize();
    return () => {
      ro.disconnect();
      controls.dispose();
      disposeGroup(ctxRef.current?.group);
      triad.dispose();
      renderer.dispose();
      renderer.domElement.remove();
      ctxRef.current = null;
    };
  }, []);

  const applyView = (key) => {
    const c = ctxRef.current;
    if (!c?.plan) return;
    const preset = VIEW_PRESETS.find(p => p.key === key) || VIEW_PRESETS[0];
    const host = hostRef.current;
    const target = fitCamera(c.camera, c.plan, preset, (host.clientWidth || 800) / (host.clientHeight || 600));
    c.controls.target.copy(target);
    c.controls.update();
    c.draw();
  };

  // 모델이 오면 형상을 만들고 지금 보기 방향으로 맞춘다
  useEffect(() => {
    const c = ctxRef.current;
    if (!c || !model) return;
    c.plan = ciiPlan(model);
    applyView(presetKey);
  }, [model]); // eslint-disable-line react-hooks/exhaustive-deps

  // 그리기 방식이 바뀌면 묶음만 다시(카메라는 그대로)
  useEffect(() => {
    const c = ctxRef.current;
    if (!c?.plan) return;
    if (c.group) { c.scene.remove(c.group); disposeGroup(c.group); }
    c.group = buildCiiGroup(c.plan, { lineMode, showSupports });
    c.scene.add(c.group);
    c.draw();
  }, [model, lineMode, showSupports]);

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape' && !capturing) onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose, capturing]);

  const capture = async () => {
    const c = ctxRef.current;
    if (!c?.plan || capturing) return;
    setCapturing(true);
    try {
      const host = hostRef.current;
      const w = host.clientWidth; const h = host.clientHeight;
      const ratio = c.renderer.getPixelRatio();
      c.renderer.setPixelRatio(CAPTURE_SCALE * Math.max(1, ratio));
      c.renderer.setSize(w, h, false);
      renderFrame(c.renderer, c.scene, c.camera, c.triad, w, h);
      const blob = await new Promise(res => c.renderer.domElement.toBlob(res, 'image/png'));
      c.renderer.setPixelRatio(ratio);
      c.renderer.setSize(w, h, false);
      c.draw();
      if (!blob) throw new Error('그림을 만들지 못했습니다.');
      await onCapture(new File([blob], `${figureName}.png`, { type: 'image/png' }));
    } finally {
      setCapturing(false);
    }
  };

  const btn = 'inline-flex h-8 items-center gap-1 rounded-md border px-2.5 text-xs font-semibold focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50';
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4" role="dialog" aria-modal="true" aria-label={title}>
      <div className="flex h-[92vh] w-[min(1400px,96vw)] flex-col overflow-hidden rounded-xl bg-white shadow-2xl">
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-2.5">
          <div className="min-w-0">
            <p className="truncate text-sm font-bold text-slate-900">{title}</p>
            <p className="truncate text-xs text-slate-600">CII: {ciiFile} → 그림 파일 '{figureName}.png'</p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <button
              type="button"
              onClick={capture}
              disabled={!model || capturing}
              className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-brand-blue px-4 text-sm font-bold text-white hover:bg-brand-blue-dark disabled:cursor-wait disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
            >
              {capturing ? <Loader2 size={15} className="animate-spin" aria-hidden="true" /> : <Camera size={15} aria-hidden="true" />}
              {capturing ? '넣는 중' : '캡처해 그림에 넣기'}
            </button>
            <button type="button" onClick={onClose} disabled={capturing} aria-label="닫기" className="inline-flex h-9 w-9 items-center justify-center rounded-lg text-slate-600 hover:bg-slate-100 disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50">
              <X size={18} aria-hidden="true" />
            </button>
          </div>
        </header>
        <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-200 bg-slate-50 px-4 py-2">
          <span className="mr-1 text-xs font-semibold text-slate-700">보기 방향</span>
          {VIEW_PRESETS.map(p => (
            <button
              key={p.key}
              type="button"
              aria-pressed={presetKey === p.key}
              onClick={() => { setPresetKey(p.key); applyView(p.key); }}
              className={`${btn} ${presetKey === p.key ? 'border-blue-600 bg-blue-600 text-white' : 'border-slate-300 bg-white text-slate-800 hover:bg-slate-100'}`}
            >
              {p.label}
            </button>
          ))}
          <button type="button" onClick={() => applyView(presetKey)} className={`${btn} border-slate-300 bg-white text-slate-800 hover:bg-slate-100`} title="지금 보기 방향으로 다시 맞춤">
            <RotateCcw size={13} aria-hidden="true" /> 화면 맞춤
          </button>
          <span className="mx-2 h-5 w-px bg-slate-300" aria-hidden="true" />
          <label className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-800">
            <input type="checkbox" checked={lineMode} onChange={e => setLineMode(e.target.checked)} /> 선으로 그리기
          </label>
          <label className="ml-3 inline-flex items-center gap-1.5 text-xs font-semibold text-slate-800">
            <input type="checkbox" checked={showSupports} onChange={e => setShowSupports(e.target.checked)} /> 지지 표시
          </label>
          <span className="ml-auto text-xs text-slate-500">끌기 = 회전, 휠 = 확대, 오른쪽 끌기 = 이동. 보이는 그대로 캡처됩니다.</span>
        </div>
        <div className="relative min-h-0 flex-1">
          <div ref={hostRef} className="absolute inset-0" />
          {(loading || error) && (
            <div className="absolute inset-0 flex items-center justify-center bg-white/80">
              <p className={`flex items-center gap-2 text-sm font-semibold ${error ? 'text-red-800' : 'text-blue-800'}`}>
                {!error && <Loader2 size={16} className="animate-spin" aria-hidden="true" />}
                {error ? `모델을 읽지 못했습니다: ${error}` : '모델을 읽는 중입니다.'}
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
