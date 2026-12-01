/**
 * App Settings 외부 App 등록 창의 '외부 개발자에게 알려줄 사항'.
 *
 * 2026-10-13 실측(가짜 외부 앱 + 실제 Chromium/Electron 창)으로 확인한 동작만 적는다.
 * 프록시(routers/external_apps.py)·Electron(electron/external-app-paths.js) 동작이 바뀌면 같이 고칠 것.
 */

/**
 * @param {{host?: string, port?: string|number, slug?: string, scheme?: 'http'|'https', server?: string}} app
 *   server = WorkBench 백엔드 주소(공개키 주소를 알려 주는 데 쓴다)
 * @returns {Array<{heading: string, items: string[]}>}
 */
export function buildDeveloperNotes({ host, port, slug, scheme, server } = {}) {
  const protocol = scheme === 'https' ? 'https' : 'http';
  const address = host && port ? `${protocol}://${String(host).trim()}:${port}` : `${protocol}://<IP>:<Port>`;
  const entry = slug ? `/external-apps/${slug}` : '/external-apps/<주소 이름>';
  const audience = slug || '<주소 이름>';
  const jwks = `${server ? String(server).trim().replace(/\/+$/, '') : 'http://<WorkBench 서버>'}/api/external-apps/jwks`;
  const sections = [
    {
      heading: '주소와 사용자',
      items: [
        `사용자는 ${address}/<사번> 으로 들어옵니다(예: /A123456).`,
        "로그인한 사람은 요청 헤더 'X-HiTESS-Assertion'(서명된 JWT)으로 확인하세요. 주소의 사번은 이 토큰의 employee_id 와 같은지만 봅니다.",
        `연결 상태 확인을 위해 WorkBench 가 ${address}/ 를 GET 으로 부릅니다(토큰 없음). 500 미만으로 응답하게 두세요(401 은 괜찮음).`,
        protocol === 'https'
          ? '주소는 https 로 엽니다(WorkBench 등록이 https 로 되어 있음). http 로 바꾸려면 WorkBench 관리자에게 알려 주세요.'
          : '주소는 http 로 엽니다(WorkBench 등록이 http 로 되어 있음). https 로 열려면 WorkBench 관리자에게 알려 주세요(등록 창에서 https 로 바꿈).',
      ],
    },
    protocol === 'https'
      ? {
        heading: 'https 인증서',
        items: [
          '자체 서명 인증서여도 됩니다. WorkBench 는 등록할 때 앱이 내민 인증서 하나만 믿고, 주소 이름(IP)은 검사하지 않습니다.',
          '인증서 만드는 예(Git Bash): openssl req -x509 -newkey rsa:2048 -nodes -days 825 -keyout key.pem -out cert.pem -subj "/CN=<앱 이름>"',
          '서버 예: uvicorn main:app --host 0.0.0.0 --port <Port> --ssl-keyfile key.pem --ssl-certfile cert.pem (Node 는 https.createServer, .NET 은 Kestrel 인증서 설정)',
          'WorkBench 관리자가 등록 창에서 [연결 확인]을 누를 때 앱 서버가 https 로 떠 있어야 합니다.',
          '인증서를 새로 만들거나 만료되면 연결이 끊깁니다(502). 바꾸기 전에 WorkBench 관리자에게 알려 주세요(관리자가 [연결 확인] 후 저장하면 다시 연결).',
          'TLS 1.2 이상으로 여세요. key.pem 은 공유하거나 저장소에 올리지 마세요.',
        ],
      }
      : null,
    {
      heading: '로그인·보안',
      items: [
        `토큰 검증: 알고리즘 RS256 만 허용, 공개키 ${jwks}, iss = hitess-workbench, aud = ${audience}, 만료 60초(여유 30초).`,
        '토큰이 없거나 검증에 실패하면 401 로 응답하세요. 그러면 WorkBench 를 거치지 않은 직접 접속이 막힙니다.',
        '토큰에는 employee_id·display_name·department·company·role(admin/member) 이 들어 있습니다. 토큰을 저장하거나 로그에 남기지 마세요.',
        'WorkBench 로그인 토큰·쿠키는 외부 앱으로 넘어가지 않습니다. 쓰기 요청(POST 등)은 WorkBench 가 출처를 확인한 뒤에만 넘깁니다.',
        '검증 예제(Python·Node·.NET)는 WorkBench 담당에게 받는 계획서 4절에 있습니다.',
      ],
    },
    {
      heading: '화면·요청 경로',
      items: [
        "'/' 로 시작하는 경로(/assets/app.js, fetch('/api/…'))와 상대 경로(assets/app.js) 모두 됩니다.",
        `${address}/… 처럼 주소를 통째로 적은 요청은 WorkBench 를 거치지 않아 실패합니다.`,
        'WebSocket 은 지원하지 않습니다. 진행 상황은 짧은 간격으로 물어보는 방식(폴링)으로 만드세요.',
        '새 창(window.open, target="_blank")은 WorkBench 밖 시스템 브라우저로 열려 로그인이 없습니다. 같은 창 안에서 이동하세요.',
      ],
    },
    {
      heading: '요청 크기·시간',
      items: [
        '요청 하나는 30초 안에 응답해야 합니다. 넘으면 사용자는 오류(504)를 봅니다. 오래 걸리는 계산은 작업을 시작하고 상태를 나눠 확인하게 만드세요.',
        '한 번에 보낼 수 있는 요청 본문(업로드)은 25MB까지입니다. 다운로드는 크기 제한이 없습니다.',
      ],
    },
    {
      heading: '다른 외부 앱과 함께 쓰는 것',
      items: [
        '모든 외부 앱이 WorkBench 서버 주소 하나에서 열립니다. 쿠키와 localStorage 이름 앞에 앱 이름을 붙여 다른 앱과 겹치지 않게 하세요(예: luglab_session).',
        "'wb_ext_' 로 시작하는 쿠키 이름은 WorkBench 가 쓰므로 쓸 수 없습니다.",
      ],
    },
    {
      heading: 'WorkBench 쪽 정보',
      items: [
        `WorkBench 입구: ${entry}`,
        '서비스 상태를 개발 중으로 두면 관리자만 열 수 있어, 공개 전 시험에 쓸 수 있습니다.',
      ],
    },
  ];
  return sections.filter(Boolean);
}

/** 메신저·메일에 붙여 넣을 수 있는 글로 만든다. */
export function developerNotesText(app = {}) {
  const title = String(app.title ?? '').trim();
  const lines = [`[Hi-TESS WorkBench 외부 App 연결 안내]${title ? ` ${title}` : ''}`, ''];
  buildDeveloperNotes(app).forEach((section, index) => {
    lines.push(`${index + 1}. ${section.heading}`);
    section.items.forEach(item => lines.push(`  - ${item}`));
    lines.push('');
  });
  return lines.join('\n').trimEnd();
}
