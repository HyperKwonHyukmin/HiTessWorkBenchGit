/**
 * 러그 판정 안전율 (2026-12-04 사용자 결정): 재질 fy(표준집 러그는 Mild Steel 235)에 안전율 하나를 두고, 바꾸면 허용응력이 함께 바뀐다.
 *   허용응력 σa = fy / 안전율 (인장, von Mises), 전단과 용접 = σa / √3, 핀 구멍 지압 = 1.5 σa.
 * 원본 = 백엔드 services/drawing_to_analysis_service.lug_criteria (엔진에 넘기는 값). 이 파일은 화면 안내용 사본이다.
 * 기본값과 범위를 바꾸면 두 곳을 같이 고친다(CLAUDE.md 사본 동기화 표).
 */
export const DEFAULT_SAFETY_FACTOR = 1.67;
export const SAFETY_FACTOR_LIMITS = [1.0, 5.0];

/** 칸 글자 → 오류 문구(없으면 null). 빈 칸은 기본값을 쓰므로 오류가 아니다. */
export function safetyFactorError(text) {
  if (String(text ?? '').trim() === '') return null;
  const v = Number(text);
  const [lo, hi] = SAFETY_FACTOR_LIMITS;
  return Number.isFinite(v) && v >= lo && v <= hi ? null : `${lo}~${hi}`;
}

/** 칸 글자 → 서버로 보낼 안전율(빈 칸 = 기본값). 오류면 null. */
export function safetyFactorValue(text) {
  if (safetyFactorError(text)) return null;
  return String(text ?? '').trim() === '' ? DEFAULT_SAFETY_FACTOR : Number(text);
}

/** 설계 JSON 의 재질 중 가장 작은 fy (MPa). 없으면 null. */
export function designMinFy(design) {
  const fys = (design?.materials || []).map((m) => Number(m?.fy)).filter((v) => Number.isFinite(v) && v > 0);
  return fys.length ? Math.min(...fys) : null;
}

/** fy, 안전율 → 허용응력 { sigma, shear, bearing } (MPa). 값이 모자라면 null. */
export function lugAllowables(fy, sf) {
  const f = Number(fy);
  const s = Number(sf);
  if (!(f > 0) || !(s > 0)) return null;
  const sigma = f / s;
  return { sigma, shear: sigma / Math.sqrt(3), bearing: 1.5 * sigma };
}
