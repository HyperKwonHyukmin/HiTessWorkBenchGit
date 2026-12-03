/**
 * Truss Structural Assessment 결과 묶음 — '한 폴더에 모두 저장' 할 파일 목록을 만든다.
 *
 * result_info 키 규칙(백엔드 assessment_service):
 *   JSON_<이름> → Excel 은 /api/analysis/export-xlsx 가 그 자리에서 만든다. 저장 이름 <이름>_Results.xlsx
 *   F06_<bdf>, OP2_<bdf> → /api/download 로 원본을 받는다. 저장 이름은 서버 파일 이름 그대로.
 * 개별 버튼(AssessmentProjectModal)과 같은 이름을 쓴다. 바꾸면 두 곳이 어긋나니 함께 고친다.
 */
import { extractFilename } from './fileHelper.js';

const KIND_ORDER = { excel: 0, f06: 1, op2: 2 };

/**
 * @param {Record<string, string>|null|undefined} resultInfo
 * @param {string} apiBaseUrl
 * @returns {Array<{kind: 'excel'|'f06'|'op2', fileName: string, url: string}>}
 */
export function buildAssessmentBundle(resultInfo, apiBaseUrl) {
  if (!resultInfo || typeof resultInfo !== 'object') return [];
  const base = String(apiBaseUrl || '').replace(/\/+$/, '');
  const items = [];
  for (const [key, filePath] of Object.entries(resultInfo)) {
    if (typeof filePath !== 'string' || !filePath) continue;
    if (key.startsWith('JSON_')) {
      const stem = extractFilename(filePath).replace(/\.json$/i, '');
      items.push({
        kind: 'excel',
        fileName: `${stem}_Results.xlsx`,
        url: `${base}/api/analysis/export-xlsx?json_path=${encodeURIComponent(filePath)}`,
      });
    } else if (key.startsWith('F06_') || key.startsWith('OP2_')) {
      items.push({
        kind: key.startsWith('F06_') ? 'f06' : 'op2',
        fileName: extractFilename(filePath),
        url: `${base}/api/download?filepath=${encodeURIComponent(filePath)}`,
      });
    }
  }
  return items.sort((a, b) => KIND_ORDER[a.kind] - KIND_ORDER[b.kind]);
}

/** 버튼 아래 한 줄 설명 — 'Excel 2개, F06 1개, OP2 1개' */
export function describeBundle(items) {
  const count = (kind) => items.filter((it) => it.kind === kind).length;
  return [['Excel', count('excel')], ['F06', count('f06')], ['OP2', count('op2')]]
    .filter(([, n]) => n > 0)
    .map(([label, n]) => `${label} ${n}개`)
    .join(', ');
}

/** 실패 사유를 사용자 문구로. 404 = 보관 기간이 지나 서버에서 지워짐, 409 = DRM 이 막 감싸는 중. */
export function bundleFailureText(result) {
  if (result?.status === 404) return '서버에서 파일을 찾을 수 없습니다(보관 기간이 지나 삭제되었을 수 있습니다).';
  if (result?.status === 409) return '서버가 파일을 아직 쓰는 중입니다. 잠시 뒤 다시 받아 주세요.';
  if (result?.status === 401) return '로그인이 만료되었습니다. 다시 로그인한 뒤 받아 주세요.';
  return result?.error || '받지 못했습니다.';
}

/** 진행 표시 — '2/3 177K-01.op2 45%' (크기를 모르면 받은 MB) */
export function bundleProgressText(p) {
  if (!p) return '';
  const head = `${p.index + 1}/${p.count} ${p.fileName}`;
  if (p.total > 0) return `${head} ${Math.min(100, Math.round((p.received / p.total) * 100))}%`;
  if (p.received > 0) return `${head} ${(p.received / 1048576).toFixed(1)} MB`;
  return head;
}
