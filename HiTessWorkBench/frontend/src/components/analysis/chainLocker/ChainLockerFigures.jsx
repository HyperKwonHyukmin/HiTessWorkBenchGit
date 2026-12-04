import React from 'react';

// Chain Locker 참조 그림 — 엑셀 Simplified 시트의 원통 치수도와 바닥 패널 그림을 SVG 로 다시 그렸다.
// 엑셀처럼 화살표 옆에 입력값(h, D, a, b)과 계산 두께(t_wall, t_bot)를 바로 보여 준다.

const STROKE = '#334155';      // slate-700
const DIM = '#047857';         // emerald-700, 입력 치수
const RESULT = '#002554';      // brand blue, 계산 결과

const num = (v, digits) => {
  const n = Number(v);
  return Number.isFinite(n) && v !== '' && v != null ? n.toFixed(digits) : '-';
};

// 계산 전에는 두께 자리에 '계산 후 표시' 를 쓴다('- mm' 처럼 값이 빠진 것으로 읽히지 않게).
const thickness = (v) => (num(v, 1) === '-' ? '계산 후 표시' : `${num(v, 1)} mm`);

function ArrowDefs({ id }) {
  return (
    <defs>
      <marker id={`${id}-dim`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
        <path d="M0,0 L10,5 L0,10 z" fill={DIM} />
      </marker>
      <marker id={`${id}-res`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
        <path d="M0,0 L10,5 L0,10 z" fill={RESULT} />
      </marker>
    </defs>
  );
}

export function ChainLockerFigure({ diameter, height, tWall, tBottom }) {
  const id = 'cl-fig';
  const cx = 150; const rx = 78; const ry = 16; const top = 46; const bot = 296;
  const left = cx - rx; const right = cx + rx;
  return (
    <svg viewBox="0 0 360 360" role="img" aria-label="Chain Locker 치수도" className="h-auto w-full">
      <ArrowDefs id={id} />
      {/* 원통 */}
      <ellipse cx={cx} cy={top} rx={rx} ry={ry} fill="#f8fafc" stroke={STROKE} strokeWidth="2" />
      <line x1={left} y1={top} x2={left} y2={bot} stroke={STROKE} strokeWidth="2" />
      <line x1={right} y1={top} x2={right} y2={bot} stroke={STROKE} strokeWidth="2" />
      <path d={`M ${left} ${bot} A ${rx} ${ry} 0 0 0 ${right} ${bot}`} fill="none" stroke={STROKE} strokeWidth="2" />
      <path d={`M ${left} ${bot} A ${rx} ${ry} 0 0 1 ${right} ${bot}`} fill="none" stroke={STROKE} strokeWidth="1.2" strokeDasharray="4 4" />

      {/* h */}
      <line x1={34} y1={top} x2={34} y2={bot} stroke={DIM} strokeWidth="1.5" markerStart={`url(#${id}-dim)`} markerEnd={`url(#${id}-dim)`} />
      <line x1={26} y1={top} x2={left - 6} y2={top} stroke={DIM} strokeWidth="0.8" strokeDasharray="3 3" />
      <line x1={26} y1={bot} x2={left - 6} y2={bot} stroke={DIM} strokeWidth="0.8" strokeDasharray="3 3" />
      <rect x={4} y={(top + bot) / 2 - 22} width={60} height={44} rx={4} fill="white" />
      <text x={34} y={(top + bot) / 2 - 4} textAnchor="middle" fontSize="14" fontWeight="700" fill={DIM} fontStyle="italic">h</text>
      <text x={34} y={(top + bot) / 2 + 14} textAnchor="middle" fontSize="13" fill={DIM}>{num(height, 2)} m</text>

      {/* D */}
      <line x1={left + 3} y1={200} x2={right - 3} y2={200} stroke={DIM} strokeWidth="1.5" markerStart={`url(#${id}-dim)`} markerEnd={`url(#${id}-dim)`} />
      <text x={cx} y={190} textAnchor="middle" fontSize="13" fill={DIM}>
        <tspan fontStyle="italic" fontWeight="700">D</tspan> = {num(diameter, 2)} m
      </text>

      {/* t_wall */}
      <line x1={right + 50} y1={150} x2={right + 3} y2={150} stroke={RESULT} strokeWidth="1.5" markerEnd={`url(#${id}-res)`} />
      <text x={right + 54} y={146} fontSize="13" fontWeight="700" fill={RESULT} fontStyle="italic">
        t<tspan fontSize="10" dy="4">wall</tspan>
      </text>
      <text x={right + 54} y={166} fontSize="13" fill={RESULT}>{thickness(tWall)}</text>

      {/* t_bot */}
      <line x1={cx} y1={346} x2={cx} y2={bot + ry + 3} stroke={RESULT} strokeWidth="1.5" markerEnd={`url(#${id}-res)`} />
      <text x={cx + 8} y={344} fontSize="13" fill={RESULT}>
        <tspan fontWeight="700" fontStyle="italic">t</tspan><tspan fontSize="10" dy="4" fontWeight="700" fontStyle="italic">bot</tspan><tspan dy="-4"> = {thickness(tBottom)}</tspan>
      </text>
    </svg>
  );
}

export function BottomPanelFigure({ length, breadth }) {
  const id = 'cl-panel';
  const cx = 160; const cy = 150; const r = 118;
  const x1 = 100; const x2 = 175; const y1 = 115; const y2 = 165;
  return (
    <svg viewBox="0 0 360 330" role="img" aria-label="바닥 판 패널 치수도" className="h-auto w-full">
      <ArrowDefs id={id} />
      <circle cx={cx} cy={cy} r={r} fill="#f8fafc" stroke={STROKE} strokeWidth="2" />
      {[x1, x2].map(x => (
        <line key={x} x1={x} y1={y1 - 32} x2={x} y2={y2 + 32} stroke="#0e7490" strokeWidth="1.5" strokeDasharray="2 3" />
      ))}
      {[y1, y2].map(y => (
        <line key={y} x1={x1 - 32} y1={y} x2={x2 + 32} y2={y} stroke="#0e7490" strokeWidth="1.5" strokeDasharray="2 3" />
      ))}
      {/* a */}
      <line x1={x1 + 2} y1={y2 + 22} x2={x2 - 2} y2={y2 + 22} stroke={DIM} strokeWidth="1.8" markerStart={`url(#${id}-dim)`} markerEnd={`url(#${id}-dim)`} />
      <text x={(x1 + x2) / 2} y={y2 + 44} textAnchor="middle" fontSize="13" fill={DIM}>
        <tspan fontStyle="italic" fontWeight="700">a</tspan> = {num(length, 0)} mm
      </text>
      {/* b */}
      <line x1={x2 + 16} y1={y1 + 2} x2={x2 + 16} y2={y2 - 2} stroke={DIM} strokeWidth="1.8" markerStart={`url(#${id}-dim)`} markerEnd={`url(#${id}-dim)`} />
      <text x={x2 + 24} y={(y1 + y2) / 2 - 4} fontSize="13" fill={DIM} fontStyle="italic" fontWeight="700">b</text>
      <text x={x2 + 24} y={(y1 + y2) / 2 + 13} fontSize="13" fill={DIM}>{num(breadth, 0)} mm</text>
      <text x={cx} y={316} textAnchor="middle" fontSize="14" fontStyle="italic" fill={STROKE} textDecoration="underline">Bottom</text>
    </svg>
  );
}
