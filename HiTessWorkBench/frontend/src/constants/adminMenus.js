/**
 * 관리자 전용 메뉴 단일 소스(SSOT).
 *
 * Layout(비밀번호 게이트)과 App(renderPage의 isAdmin 가드)이 각각 하드코딩하던
 * 두 벌의 목록을 하나로 통합한다.
 *
 * 2026-11-11 메뉴 정리: 거의 안 쓰던 App Community·API Apps 는 App Settings 의 탭으로,
 * Update History·Development History 는 History 메뉴의 탭으로 옮겼다(145 화면 체류 기록 근거).
 * 탭도 메뉴 이름을 그대로 쓴다 — 저장된 시작 화면·화면별 체류 기록(access_sessions.page_seconds)·
 * 뒤로 가기가 탭 단위로 계속 동작하게 하려는 것이다. 그래서 탭 이름도 이 목록에 남는다.
 *
 * 2026-12-07 Hi-TESS 전체 배치 정리(사용자 결정): Automation Council 은 메인 페이지 연구실 전용(/lab/council → /council/)
 * 으로만 들어가므로 앱 관리자 메뉴에서 뺐다. Development History(개발 연대기)는 메인 페이지(hitess.hd.com/history)로
 * 옮겨 History 묶음이 Update History 하나가 됐다. 옛 이름 History, Development History 는 저장된 시작 화면과
 * 뒤로 가기용으로 목록에 남기고 Update History 로 보인다(LEGACY_ADMIN_MENUS).
 */
export const ADMIN_MENUS = new Set([
  'User Management',
  'Analysis Management',
  'All Projects',
  'System Management',
  'Usage Reports',
  'App Settings',
  'App Community',
  'API Apps',
  'History',
  'Update History',
  'Development History',
]);

/** 옛 메뉴 이름 → 지금 보이는 메뉴. 저장된 시작 화면, 뒤로 가기, 체류 기록에 옛 이름이 남아 있다. */
export const LEGACY_ADMIN_MENUS = {
  History: 'Update History',
  'Development History': 'Update History',
};

export const isAdminMenu = (menu) => ADMIN_MENUS.has(menu);

/**
 * 사이드바 한 칸 아래 탭으로 묶인 관리자 화면. 첫 탭이 그 메뉴를 눌렀을 때 열리는 화면이다.
 * 탭 menu 는 NavigationContext 의 메뉴 이름(이동·기록 단위)이고, 사이드바에는 그룹 이름만 나온다.
 */
export const ADMIN_TAB_GROUPS = {
  'App Settings': [
    { menu: 'App Settings', label: 'App Settings' },
    { menu: 'App Community', label: 'App Community' },
    { menu: 'API Apps', label: 'API Apps' },
  ],
};

/** 탭 메뉴 → 사이드바 그룹 이름. 옛 이름은 지금 메뉴로, 그룹에 없는 메뉴는 그대로 돌려준다. */
export function adminTabGroupOf(menu) {
  if (Object.prototype.hasOwnProperty.call(LEGACY_ADMIN_MENUS, menu)) return LEGACY_ADMIN_MENUS[menu];
  for (const [group, tabs] of Object.entries(ADMIN_TAB_GROUPS)) {
    if (group === menu || tabs.some((t) => t.menu === menu)) return group;
  }
  return menu;
}

/** 지금 메뉴가 그룹의 어느 탭인가. 그룹 이름 자체(App Settings 등)면 첫 탭. */
export function activeAdminTab(group, menu) {
  const tabs = ADMIN_TAB_GROUPS[group] || [];
  return (tabs.find((t) => t.menu === menu) || tabs[0])?.menu ?? null;
}
