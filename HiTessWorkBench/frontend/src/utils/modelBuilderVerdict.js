// HiTESS Model Builder 결과 판정 — 통과 / 검토 필요 / 실패 한 가지로 요약한다.
//
// 화면 위쪽 판정 머리(VerdictHeader)와 왼쪽 단계 레일이 같은 함수를 쓴다. 예전엔 머리는 에러 수만,
// 단계 점은 경고 유무를 따로 봐서 '초록 검증 완료 + 노란 점 + OK' 가 한 화면에 같이 떴다.
//
// 판정 기준(2026-10-01 사용자 결정):
//   실패      — 해석 실패/중단, 또는 최종 단계 진단 에러가 1건 이상
//   검토 필요 — ① 질량이 있는 입력 행이 변환에서 제외됨(총중량 과소 위험)
//               ② 최종 모델에 분리된 그룹이 남음
//               ③ 미해결 U-bolt 가 남음
//               ④ 엔진 검증 표시(00_Review.json)에 사람이 확인할 것이 남음(2026-11-12)
//               ⑤ 엔진 결함 중 위에서 못 잡는 빠진 질량점(2026-11-23 D13 — 승인 대상에서 결함으로 옮겨 ④ 로는 안 잡힘)
//               ⑥ 엔진 결함 '받침 없이 긴 배관'(받침에서 배관을 따라 5 m 초과, 2026-11-23 — 자중 변위 과대의 주 원인)
//   통과      — 그 밖. 자유단·경고 수는 정상 모델에서도 많이 나와 판정에 쓰지 않는다
//               (경고 대부분은 동일 이름 중복이다).

import { pendingReview, reviewDefects, reviewReasonText } from './mbReview.js';
import { parseEquipmentCogFar } from './modelValidation.js';

// 제외되어도 총중량이 줄지 않는 사유 — 질량이 원래 0 이거나 길이가 0 인 행.
// zero_length_pipe 는 질량을 가진 경우가 있어(별도 *_without_mass 코드가 있다) 여기 넣지 않는다.
const MASSLESS_REASONS = new Set([
  'zero_mass_equipment',
  'zero_mass_attachment',
  'no_geometry_and_zero_mass',
  'zero_length_pipe_without_mass',
  'zero_length_structure',
  'blank_line',
  'blank',
]);

const EXCLUDED_STATUSES = new Set(['ignored', 'error', 'parseFailed']);

// 엔진 결함 중 판정이 다른 곳에서 못 잡는 질량 종류. 빠진 장비 질량은 엔진이 입력 행을 error 로 바꿔 ① 에서 잡힌다.
const MASS_DEFECTS_NOT_IN_AUDIT = new Set(['point_mass_lost', 'point_mass_unattached']);
const LONG_PIPE_DEFECTS = new Set(['pipe_long_unsupported']);

const KIND_LABELS = { Structure: '구조', Pipe: '배관', Equipment: '장비' };

function parseMass(raw) {
  if (raw == null || raw === '') return null;
  const n = Number(String(raw).trim());
  return Number.isFinite(n) ? n : null;
}

/** 변환에서 빠졌는데 질량이 있었던(또는 있었을 수 있는) 행. */
export function massBearingExclusions(audit) {
  const rows = Array.isArray(audit?.rowAudit) ? audit.rowAudit : [];
  return rows.filter((r) => {
    if (!EXCLUDED_STATUSES.has(r?.status)) return false;
    const mass = parseMass(r?.rawFields?.mass);
    if (mass != null) return mass > 0;
    return !MASSLESS_REASONS.has(r?.reasonCode);
  });
}

function summarizeByKind(rows) {
  const counts = {};
  for (const r of rows) {
    const label = KIND_LABELS[r.kind] ?? r.kind ?? '기타';
    counts[label] = (counts[label] ?? 0) + 1;
  }
  return Object.entries(counts).map(([k, n]) => `${k} ${n.toLocaleString()}건`).join(' · ');
}

function lastStage(summary) {
  const stages = Array.isArray(summary?.stages) ? summary.stages : [];
  return stages[stages.length - 1] ?? null;
}

/**
 * @param {object}  args
 * @param {string}  [args.jobStatus]   'Success' | 'Failed' | 'Cancelled' | 'Running' ...
 * @param {object}  [args.summary]     00_StageSummary.json
 * @param {object}  [args.audit]       00_InputAudit.json
 * @param {object}  [args.review]      00_Review.json(엔진 검증 표시). 사람이 볼 것이 남았으면 '검토 필요' — 옛 엔진이면 없음
 * @param {object}  [args.editedStage] 편집 적용 모델 점검 결과({health, diagnostics}). 있으면 연결성은 이 값으로 본다
 *                                     — 후속 해석에 넘어가는 모델이 편집본이기 때문이다.
 * @returns {{level: 'pass'|'review'|'fail'|null, title: string, reasons: {code: string, text: string}[], basis: 'original'|'edited'}}
 *   level=null 은 아직 판단할 자료가 없음(실행 전·로딩 중).
 */
export function computeModelBuilderVerdict({ jobStatus, summary, audit, review, editedStage, inputIssues } = {}) {
  const basis = editedStage ? 'edited' : 'original';

  if (jobStatus === 'Failed' || jobStatus === 'Cancelled') {
    const final = lastStage(summary);
    const reasons = [];
    if (final && (final.diagnostics?.error ?? 0) > 0) {
      reasons.push({ code: 'stage-error', text: `${stageLabel(final)} 단계에서 진단 에러 ${final.diagnostics.error.toLocaleString()}건이 났습니다.` });
    }
    reasons.push({
      code: jobStatus === 'Cancelled' ? 'cancelled' : 'job-failed',
      text: jobStatus === 'Cancelled' ? '사용자 요청으로 실행을 중단했습니다.' : '모델 생성이 끝나지 않았습니다. 아래 원인과 엔진 출력을 확인하세요.',
    });
    return { level: 'fail', title: jobStatus === 'Cancelled' ? '실행 중단' : '모델 생성 실패', reasons, basis };
  }

  if (!summary) return { level: null, title: '', reasons: [], basis };

  const final = lastStage(summary);
  const totalErrors = summary?.summary?.totalErrors ?? final?.diagnostics?.error ?? 0;
  const editedErrors = editedStage?.diagnostics?.error ?? 0;
  if (totalErrors > 0 || editedErrors > 0) {
    const n = editedErrors > 0 ? editedErrors : totalErrors;
    return {
      level: 'fail',
      title: '검증 실패',
      reasons: [{ code: 'diagnostic-error', text: `${editedErrors > 0 ? '편집 모델' : '모델'} 검증 에러 ${n.toLocaleString()}건 — 수정 후 다시 만들어야 해석에 쓸 수 있습니다.` }],
      basis,
    };
  }

  const reasons = [];
  const lost = massBearingExclusions(audit);
  if (lost.length > 0) {
    reasons.push({
      code: 'mass-excluded',
      text: `질량이 있는 입력 ${lost.length.toLocaleString()}행이 변환에서 빠졌습니다(${summarizeByKind(lost)}). 총중량이 실제보다 작을 수 있습니다.`,
    });
  }

  const cogFar = equipmentCogFarIssues(final, editedStage);
  if (cogFar.length > 0) {
    const shown = cogFar.slice(0, 2).map(p => {
      const dist = p.distanceMm != null ? `${(p.distanceMm / 1000).toFixed(1)} m` : '수십 m';
      const mass = p.massKg != null ? `, 질량 ${p.massKg.toLocaleString()} kg` : '';
      return `${p.sourceName || `RBE ${p.rigidId}`}(부착점에서 ${dist}${mass})`;
    }).join(', ');
    const more = cogFar.length > 2 ? ` 외 ${cogFar.length - 2}건` : '';
    reasons.push({
      code: 'equipment-cog-far',
      text: `장비 무게중심(COG)이 부착점에서 너무 멉니다: ${shown}${more}. 장비 CSV의 cog 값 오류입니다 — CSV를 고쳐 다시 실행하거나 Studio에서 해당 RBE를 확인·삭제하세요.`,
    });
  }

  const health = editedStage?.health ?? final?.health ?? {};
  const groups = health.disconnectedGroupCount ?? 0;
  // 알려진 입력 문제(백엔드 mb_input_checks, MB 개선 순환 4단계) — 떠 있는 그룹이 CSV 쪽 원인일 때 고칠 곳을 알린다.
  // 원본 모델 기준이라, 편집 모델에서 떠 있는 그룹이 모두 없어졌으면 풀린 것으로 본다.
  if (!(editedStage && groups === 0)) {
    for (const issue of Array.isArray(inputIssues) ? inputIssues : []) {
      if (!issue?.notice || !(issue.count > 0)) continue;
      reasons.push({ code: `input-${issue.rule}`, text: inputIssueText(issue) });
    }
  }
  if (groups > 0) {
    reasons.push({
      code: 'disconnected-groups',
      text: `서로 연결되지 않은 그룹 ${groups.toLocaleString()}개가 남아 있습니다. Studio 에서 연결하거나 불필요한 그룹을 지우세요.`,
    });
  }
  const ubolts = health.unresolvedUboltCount ?? 0;
  if (ubolts > 0) {
    reasons.push({
      code: 'unresolved-ubolt',
      text: `연결 대상을 찾지 못한 U-bolt ${ubolts.toLocaleString()}개가 있습니다. 배관이 지지되지 않을 수 있습니다.`,
    });
  }

  // 엔진이 사용자 대신 정한 것(추정 연결, 옮긴 질량 등)을 사람이 아직 승인하지 않았다 — 막지 않고 알린다(MB 계획서 6단계).
  // 편집 적용은 검토가 아니라서 편집 BDF 도 같은 표시를 이어받는다(엔진 apply-edit-intent).
  const pending = pendingReview(review);
  if (pending) reasons.push({ code: 'review-required', text: reviewReasonText(pending) });
  // 빠진 질량점 — 입력 감사에는 'converted' 로 남아 ① 로 안 잡히고, 결함이라 ④ 에도 안 들어간다(리뷰 2026-11-23).
  const longPipes = reviewDefects(review, LONG_PIPE_DEFECTS);
  if (longPipes.length > 0) {
    reasons.push({
      code: 'long-unsupported-pipe',
      text: `${longPipes.map(d => d.title).join(', ')}. 받침(U-bolt)이 빠졌는지 확인하세요 — 자중 변위가 크게 나오는 주 원인입니다.`,
    });
  }
  const lostMass = reviewDefects(review, MASS_DEFECTS_NOT_IN_AUDIT);
  if (lostMass.length > 0) {
    reasons.push({
      code: 'mass-defects',
      text: `모델에 들어가지 않은 질량이 있습니다: ${lostMass.map(d => d.title).join(', ')}. Studio Review › 해석 전 고칠 것에서 확인하세요.`,
    });
  }

  if (reasons.length > 0) return { level: 'review', title: '검토 필요', reasons, basis };
  return { level: 'pass', title: '통과', reasons: [], basis };
}

// 최종 단계의 EQUIPMENT_COG_FAR 진단. 편집 모델이 있으면 그 장비 RBE 가 아직 남은 것만 —
// Studio 에서 지웠으면 사유가 풀린다. 편집 경로마다 RBE 번호가 바뀔 수 있어 장비 이름(sourceName)으로 맞춘다.
function equipmentCogFarIssues(final, editedStage) {
  const details = Array.isArray(final?.diagnosticDetails) ? final.diagnosticDetails : [];
  const issues = details.map(parseEquipmentCogFar).filter(Boolean);
  const editedRigids = Array.isArray(editedStage?.rigids) ? editedStage.rigids : null;
  if (!editedRigids) return issues;
  return issues.filter(p => editedRigids.some(r => (p.sourceName
    ? r?.sourceName === p.sourceName && String(r?.remark ?? '').toUpperCase() === 'EQUIPMENT'
    : r?.id === p.rigidId)));
}

// 안내 문구 + 몇 곳인지 + 위치 예시(CSV 행 이름과 좌표). 좌표는 m 가 아니라 CSV 와 같은 mm.
export function inputIssueText(issue) {
  const mm = (v) => Math.round(Number(v) || 0).toLocaleString();
  const samples = (issue.samples ?? []).slice(0, 2).map((s) => {
    const at = Array.isArray(s.at) && s.at.length === 3 ? `X ${mm(s.at[0])}, Y ${mm(s.at[1])}, Z ${mm(s.at[2])}` : '';
    const gap = s.gapMm != null ? `본체에서 ${(s.gapMm / 1000).toFixed(1)} m` : '';
    const where = [at, gap].filter(Boolean).join(', ');
    return s.source ? `${s.source}(${where})` : where;
  }).filter(Boolean);
  const more = issue.count > samples.length && samples.length > 0 ? ` 외 ${(issue.count - samples.length).toLocaleString()}곳` : '';
  const loc = samples.length ? ` 위치: ${samples.join(', ')}${more}.` : '';
  return `[입력 확인] ${issue.notice} (떠 있는 그룹 ${issue.count.toLocaleString()}곳)${loc}`;
}

function stageLabel(stage) {
  return stage?.stageName === 'Validation' ? '최종 검증' : (stage?.stageName ?? '마지막');
}
