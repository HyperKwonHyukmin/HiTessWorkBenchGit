// 릴리스 exe 안에 무엇이 실렸는지 검사한다(2026-12-04).
// 왜: 1.8.2 를 git worktree 에서 빌드할 때 electron/node_modules 를 junction 으로 이었더니
//     개발용 Electron 40 한 벌(풀린 크기 350MB)이 app.asar.unpacked 에 실려 exe 가 69MB → 154MB 가 됐다.
//     portable exe 는 실행할 때마다 통째로 풀기 때문에 실행과 업데이트가 모두 느려진다.
// 사용: node scripts/check-exe-payload.mjs <exe 경로>   (실패하면 종료 코드 1)
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

// 단위는 MiB(1024×1024). 1.8.1 = exe 65.6, 풀린 크기 244.3 / 1.8.2(잘못 실림) = 146.5, 576.2
const MAX_EXE_MB = 100;
const MAX_UNPACKED_MB = 350;
const SIG = Buffer.from([0x37, 0x7a, 0xbc, 0xaf, 0x27, 0x1c]); // 7z 머리

const exePath = process.argv[2];
if (!exePath || !fs.existsSync(exePath)) {
  console.error('사용: node scripts/check-exe-payload.mjs <exe 경로>');
  process.exit(2);
}
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const sevenZip = path.join(root, 'HiTessWorkBench', 'node_modules', '7zip-bin', 'win', 'x64', '7za.exe');

const data = fs.readFileSync(exePath);
const at = data.indexOf(SIG);
if (at < 0) { console.error('✗ exe 안에서 7z 묶음을 찾지 못했습니다(portable exe 가 아님?)'); process.exit(1); }
const tmp = path.join(os.tmpdir(), `hitess-exe-payload-${process.pid}.payload`);
fs.writeFileSync(tmp, data.subarray(at));
// 임시 파일은 실패해도 지운다(try 안에서 process.exit 하면 finally 가 돌지 않으므로 종료는 밖에서)
let r;
try {
  r = spawnSync(sevenZip, ['l', '-slt', '-t7z', tmp], { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 });
} finally {
  fs.rmSync(tmp, { force: true });
}
if (r.status !== 0 && !r.stdout) { console.error('✗ 7za 실행 실패', r.stderr || r.error); process.exit(1); }
const listing = r.stdout;

// -slt 출력: 'Path = ...' 블록마다 Size, Attributes(D = 폴더). 첫 블록은 묶음 자신이라 '----------' 뒤만 본다.
const entries = [];
const body = listing.split(/^-{10}\s*$/m)[1] || '';
for (const block of body.split(/\r?\n\r?\n/)) {
  const p = block.match(/^Path = (.+)$/m);
  const attr = block.match(/^Attributes = (\S*)/m);
  const size = block.match(/^Size = (\d+)$/m);
  if (p && size && !(attr && attr[1].includes('D'))) entries.push({ path: p[1].trim(), size: Number(size[1]) });
}
const MB = (n) => (n / 1024 / 1024).toFixed(1);
const total = entries.reduce((s, e) => s + e.size, 0);
const asar = entries.find((e) => e.path.toLowerCase() === 'resources\\app.asar');
const strays = entries.filter((e) => /(^|\\)node_modules(\\|$)/i.test(e.path));

console.log(`exe ${MB(data.length)}MiB, 풀린 크기 ${MB(total)}MiB, 파일 ${entries.length}개, app.asar ${asar ? MB(asar.size) + 'MiB' : '없음'}`);
const errors = [];
if (entries.length === 0) errors.push('묶음 안의 파일 목록을 읽지 못했습니다');
if (!asar) errors.push('resources\\app.asar 가 없습니다');
if (data.length / 1024 / 1024 > MAX_EXE_MB) errors.push(`exe 가 ${MAX_EXE_MB}MiB 를 넘습니다`);
if (total / 1024 / 1024 > MAX_UNPACKED_MB) errors.push(`풀린 크기가 ${MAX_UNPACKED_MB}MiB 를 넘습니다`);
if (strays.length) {
  const big = [...strays].sort((a, b) => b.size - a.size).slice(0, 5).map((e) => `  ${MB(e.size)}MiB ${e.path}`);
  errors.push(`node_modules 파일 ${strays.length}개가 실렸습니다(${MB(strays.reduce((s, e) => s + e.size, 0))}MiB):\n${big.join('\n')}`);
}
if (errors.length) {
  for (const e of errors) console.error('✗ ' + e);
  process.exit(1);
}
console.log('✓ exe 내용물 정상');
