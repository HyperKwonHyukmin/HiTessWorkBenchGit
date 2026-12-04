// Chain Locker Assessment — 입력 정의와 변환. 계산은 백엔드(services/chain_locker_service.py)가 한다.
// 기본값 = 엑셀 Simplified 시트(3380호선) 노란 칸.
// ⚠ max 는 백엔드 routers/chain_locker.py 의 le 상한과 같은 값이다(같이 고칠 것).

export const FIELD_GROUPS = [
  {
    key: 'chain',
    title: '체인',
    // 칸마다 보조 설명을 달면 그 칸만 아래로 밀려 같은 줄의 칸 높이가 어긋난다 — 묶음 설명 한 줄로 둔다.
    note: 'L 과 W 는 한쪽 Locker 에 들어가는 체인 한 줄 기준입니다.',
    fields: [
      { key: 'chain_diameter_mm', label: '체인 지름 d', unit: 'mm', max: 1000 },
      { key: 'chain_length_m', label: '체인 길이 L', unit: 'm', max: 10000 },
      { key: 'chain_weight_ton', label: '체인 무게 W', unit: 'ton', max: 10000 },
      { key: 'density_kg_m3', label: '밀도 ρ', unit: 'kg/m³', max: 30000 },
    ],
  },
  {
    key: 'locker',
    title: 'Chain Locker',
    fields: [
      { key: 'locker_diameter_m', label: '지름 D', unit: 'm', max: 100 },
      { key: 'locker_height_m', label: '높이 h', unit: 'm', max: 100 },
    ],
  },
  {
    key: 'panel',
    title: '바닥 판 패널',
    fields: [
      { key: 'panel_length_mm', label: '길이 a (긴 변)', unit: 'mm', max: 100000 },
      { key: 'panel_breadth_mm', label: '폭 b (짧은 변)', unit: 'mm', max: 100000 },
    ],
  },
];

export const FIELD_KEYS = FIELD_GROUPS.flatMap(g => g.fields.map(f => f.key));

export const DEFAULT_INPUT = {
  chain_diameter_mm: '111',
  chain_length_m: '385',
  chain_weight_ton: '110',
  density_kg_m3: '7850',
  locker_diameter_m: '3.2',
  locker_height_m: '10',
  panel_length_mm: '825',
  panel_breadth_mm: '785',
};

// 모든 입력은 0 보다 크고 max 이하여야 한다(백엔드 pydantic gt=0, le 와 같다).
export const fieldError = (value, max) => {
  if (value === '' || value == null) return '값을 입력하세요';
  const n = Number(value);
  if (!Number.isFinite(n)) return '숫자를 입력하세요';
  if (n <= 0) return '0보다 커야 합니다';
  if (max != null && n > max) return `${max} 이하로 입력하세요`;
  return null;
};

export const FIELD_MAX = Object.fromEntries(FIELD_GROUPS.flatMap(g => g.fields.map(f => [f.key, f.max])));

// 칸마다 사유를 모은다. b > a 는 a, b 를 바꿔 넣은 것으로 보고 b 칸에 표시한다
// (그대로 계산하면 αp 가 작아지거나 음수가 되어 바닥 두께가 비보수적으로 나온다).
export const inputErrors = (inputs) => {
  const out = {};
  FIELD_KEYS.forEach(k => {
    const msg = fieldError(inputs?.[k], FIELD_MAX[k]);
    if (msg) out[k] = msg;
  });
  if (!out.panel_length_mm && !out.panel_breadth_mm
      && Number(inputs.panel_breadth_mm) > Number(inputs.panel_length_mm)) {
    out.panel_breadth_mm = '길이 a 보다 클 수 없습니다(a = 긴 변)';
  }
  return out;
};

// 서버 오류 응답(detail)을 화면 문구로. FastAPI 422 는 [{loc, msg}] 목록이다.
export const serverErrorText = (detail) => {
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    return `입력값이 허용 범위를 벗어났습니다: ${detail.map(d => d?.msg).filter(Boolean).join(', ')}`;
  }
  return null;
};

export const toPayload = (inputs) => Object.fromEntries(FIELD_KEYS.map(k => [k, Number(inputs?.[k])]));

// 임시 저장본에서 아는 칸만 꺼내고, 문자열로 맞춘다(옛 저장본이나 손상된 값 대비).
export const sanitizeDraftInputs = (draft, defaults = DEFAULT_INPUT) => {
  if (!draft || typeof draft !== 'object') return defaults;
  return Object.fromEntries(FIELD_KEYS.map(k => {
    const v = draft[k];
    return [k, (typeof v === 'string' || typeof v === 'number') ? String(v) : defaults[k]];
  }));
};

// 검사 한 줄의 기준 문구: 범위면 'a ~ b', 하한만 있으면 '≥ a'.
export const checkLimitText = (check, digits = 3) => {
  if (!check) return '-';
  const f = (v) => Number(v).toFixed(digits);
  if (check.limit_min != null && check.limit_max != null) return `${f(check.limit_min)} ~ ${f(check.limit_max)}`;
  if (check.limit_min != null) return `≥ ${f(check.limit_min)}`;
  if (check.limit_max != null) return `≤ ${f(check.limit_max)}`;
  return '-';
};

// 불합격 검사의 사유 문구(판정 머리에 쓴다).
export const failReasons = (checks = []) => checks
  .filter(c => c && c.ok === false)
  .map(c => ({
    code: c.key,
    text: `${c.label}: ${Number(c.value).toFixed(3)} ${unitText(c.unit)} (기준 ${checkLimitText(c)} ${unitText(c.unit)})`,
  }));

export const unitText = (unit) => (unit === 'm3' ? 'm³' : unit === 'm2' ? 'm²' : unit || '');
