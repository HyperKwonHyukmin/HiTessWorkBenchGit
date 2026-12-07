import test from 'node:test';
import assert from 'node:assert/strict';

import { ADMIN_MENUS, ADMIN_TAB_GROUPS, LEGACY_ADMIN_MENUS, adminTabGroupOf, activeAdminTab } from './adminMenus.js';

test('탭 메뉴는 사이드바 그룹으로 모인다', () => {
  assert.equal(adminTabGroupOf('App Community'), 'App Settings');
  assert.equal(adminTabGroupOf('API Apps'), 'App Settings');
  assert.equal(adminTabGroupOf('App Settings'), 'App Settings');
  assert.equal(adminTabGroupOf('Update History'), 'Update History');
  assert.equal(adminTabGroupOf('User Management'), 'User Management');
});

test('옛 이름(History, Development History)은 Update History 로 보인다 — 개발 연대기는 메인 페이지로 옮김', () => {
  assert.equal(adminTabGroupOf('History'), 'Update History');
  assert.equal(adminTabGroupOf('Development History'), 'Update History');
  assert.equal(ADMIN_TAB_GROUPS.History, undefined);
});

test('그룹 이름으로 들어오면 첫 탭, 탭 이름이면 그 탭', () => {
  assert.equal(activeAdminTab('App Settings', 'App Settings'), 'App Settings');
  assert.equal(activeAdminTab('App Settings', 'API Apps'), 'API Apps');
});

test('그룹·탭·옛 이름은 모두 관리자 메뉴다 — 빠지면 비관리자 가드를 우회한다', () => {
  for (const [group, tabs] of Object.entries(ADMIN_TAB_GROUPS)) {
    assert.ok(ADMIN_MENUS.has(group), group);
    for (const t of tabs) assert.ok(ADMIN_MENUS.has(t.menu), t.menu);
  }
  for (const [old, now] of Object.entries(LEGACY_ADMIN_MENUS)) {
    assert.ok(ADMIN_MENUS.has(old), old);
    assert.ok(ADMIN_MENUS.has(now), now);
  }
});

test('협의체는 앱 관리자 메뉴가 아니다(메인 페이지 /lab/council 로만 들어간다, 2026-12-07)', () => {
  assert.equal(ADMIN_MENUS.has('Automation Council'), false);
});
