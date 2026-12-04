"""App Settings 에서 외부 앱을 등록 → 카탈로그·프록시 입구가 생기는지 검증."""

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import database, models
from app.dependencies import require_auth
from app.routers import external_apps
from app.services import app_settings as app_settings_service
from app.services import external_app_registry as registry
from app.services import external_app_tls
from app.services.external_app_access import ExternalAppAccessStore
from app import schema_bootstrap

BASE = "/api/admin/external-app-registry"
# registered_proxy 가 가짜로 바꿔 끼우기 전의 진짜 클라이언트 함수(https 실제 연결 시험용).
REAL_GET_REGISTERED_CLIENT = external_apps.get_registered_app_client

VALID = {
    "slug": "block-lug",
    "title": "Block Lug Planner",
    "description": "러그 배치 도구",
    "mode": "Interactive",
    "category": "Lifting",
    "art": "lift",
    "tags": ["Lug", " 러그 "],
    "contributor": "외부 개발자",
    "dev_status": "Active",
    "host": "10.14.42.200",
    "port": 31890,
}


@pytest.fixture(autouse=True)
def _clear_caches():
    registry.invalidate_cache()
    app_settings_service.invalidate_cache()
    yield
    registry.invalidate_cache()
    app_settings_service.invalidate_cache()


def _create(admin_client, **overrides):
    return admin_client.post(BASE, json={**VALID, **overrides})


# ── 등록·수정·삭제 ───────────────────────────────────────────────


def test_create_then_listed_publicly_without_address(admin_client):
    created = _create(admin_client)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["proxy_path"] == "/external-apps/block-lug"
    assert body["tags"] == ["Lug", "러그"]
    assert (body["host"], body["port"]) == ("10.14.42.200", 31890)

    public = admin_client.get("/api/external-app-registry").json()
    assert [row["slug"] for row in public] == ["block-lug"]
    assert "host" not in public[0] and "port" not in public[0]
    assert public[0]["category"] == "Lifting" and public[0]["art"] == "lift"


@pytest.mark.parametrize(
    ("overrides", "status"),
    [
        ({"slug": "Block_Lug"}, 422),
        ({"slug": "-lug"}, 422),
        ({"slug": "block-weld"}, 409),          # 코드 외부 앱 주소
        ({"title": "Block Weld Assessment"}, 409),  # 코드 앱 이름
        ({"title": "HiTESS Model Builder"}, 409),
        ({"host": "8.8.8.8"}, 422),             # 사내망 밖
        ({"host": "127.0.0.1"}, 422),           # 서버 자신
        ({"host": "server.local"}, 422),        # 이름은 대역 확인 불가
        ({"port": 0}, 422),
        ({"mode": "Other"}, 422),
        ({"category": " "}, 422),
        ({"art": "rocket"}, 422),
        ({"dev_status": "Hidden"}, 422),
    ],
)
def test_create_rejects_invalid_values(admin_client, overrides, status):
    assert _create(admin_client, **overrides).status_code == status


def test_duplicate_slug_or_title_is_rejected(admin_client):
    assert _create(admin_client).status_code == 201
    same_slug = _create(admin_client, title="Other Name")
    assert same_slug.status_code == 409
    # 어느 이름이 겹쳤는지·누가 쓰는지 알려 준다(등록하는 사람이 바로 고칠 수 있게)
    assert "주소 이름 'block-lug'" in same_slug.json()["detail"]
    assert "Block Lug" in same_slug.json()["detail"]
    same_title = _create(admin_client, slug="other-slug")
    assert same_title.status_code == 409
    assert "App 이름" in same_title.json()["detail"]
    assert "다른 이름" in same_title.json()["detail"]


def test_update_changes_address_and_meta_but_not_identity(admin_client):
    _create(admin_client)
    updated = admin_client.put(
        f"{BASE}/block-lug",
        json={"host": "10.14.42.201", "port": 31891, "category": "Weld", "art": "weld"},
    )
    assert updated.status_code == 200
    body = updated.json()
    assert (body["host"], body["port"], body["category"], body["art"]) == (
        "10.14.42.201", 31891, "Weld", "weld",
    )
    assert body["title"] == "Block Lug Planner"
    assert admin_client.put(f"{BASE}/block-lug", json={"host": "1.1.1.1"}).status_code == 422
    assert admin_client.put(f"{BASE}/block-lug", json={"category": None}).status_code == 422
    assert admin_client.put(f"{BASE}/missing", json={"art": "weld"}).status_code == 404


def test_delete_removes_registration_and_its_settings(admin_client, db_session):
    _create(admin_client)
    admin_client.put(
        "/api/admin/app-settings/Block Lug Planner", json={"maintenance": True}
    )
    assert admin_client.delete(f"{BASE}/block-lug").status_code == 200
    assert admin_client.get("/api/external-app-registry").json() == []
    assert db_session.query(models.AppSetting).filter_by(app_key="Block Lug Planner").first() is None


def test_endpoint_list_includes_registered_apps(admin_client):
    _create(admin_client)
    rows = {
        row["app_key"]: row
        for row in admin_client.get("/api/admin/app-settings/external-apps").json()
    }
    row = rows["Block Lug Planner"]
    assert row["registered"] is True and row["slug"] == "block-lug"
    assert (row["host"], row["port"]) == ("10.14.42.200", 31890)


def test_registered_app_rejects_settings_address_override(admin_client):
    """등록 앱 주소는 등록 정보로만 바꾼다(app_settings 오버라이드와 이중 관리 방지)."""
    _create(admin_client)
    response = admin_client.put(
        "/api/admin/app-settings/Block Lug Planner", json={"external_host": "10.0.0.1"}
    )
    assert response.status_code == 422


def test_private_ip_rule():
    assert registry.is_private_ipv4("10.14.42.145")
    assert registry.is_private_ipv4("172.16.0.1")
    assert registry.is_private_ipv4("192.168.1.10")
    assert not registry.is_private_ipv4("172.32.0.1")
    assert not registry.is_private_ipv4("8.8.8.8")
    assert not registry.is_private_ipv4("127.0.0.1")
    assert not registry.is_private_ipv4("169.254.1.1")
    assert not registry.is_private_ipv4("10.14.42.145:80")


# ── 프록시 입구 ─────────────────────────────────────────────────


@pytest.fixture()
def registered_proxy(admin_client, db_session, monkeypatch):
    """등록 API 로 만든 앱을 실제 DB 조회 경로 그대로 프록시로 연다."""
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=db_session.get_bind()))
    db_session.add_all([
        models.User(employee_id="A100001", name="사용자", company="HHI", is_active=True, is_admin=False),
    ])
    db_session.commit()

    class _Clock:
        value = 1000.0

        def __call__(self):
            return self.value

    monkeypatch.setattr(
        external_apps,
        "external_app_access_store",
        ExternalAppAccessStore(clock=_Clock(), grant_ttl_seconds=5, session_ttl_seconds=60),
    )
    seen = []

    async def handler(request: httpx.Request):
        seen.append({
            "url": str(request.url),
            "host": request.headers.get("host"),
            "cookie": request.headers.get("cookie"),
        })
        return httpx.Response(
            200,
            content=b'<html><head><script src="/app.js"></script></head><body>ok</body></html>',
            headers={"content-type": "text/html; charset=utf-8"},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(external_apps, "get_registered_app_client", lambda *_args: client)

    proxy_app = FastAPI()
    proxy_app.include_router(external_apps.router)
    identity = {"employee_id": "A100001"}
    proxy_app.dependency_overrides[require_auth] = lambda: identity["employee_id"]
    return proxy_app, seen, identity


def _launch(client, slug):
    issued = client.post(f"/external-apps/{slug}/__wb_bootstrap", json={"cache_bust": False})
    assert issued.status_code == 200, issued.text
    exchanged = client.get(issued.json()["launchPath"], follow_redirects=False)
    assert exchanged.status_code == 303
    return exchanged


def test_registered_app_opens_through_proxy(admin_client, registered_proxy):
    proxy_app, seen, _identity = registered_proxy
    assert _create(admin_client).status_code == 201

    with TestClient(proxy_app) as client:
        exchanged = _launch(client, "block-lug")
        assert exchanged.headers["location"] == "/external-apps/block-lug/A100001"
        assert "wb_ext_app_block_lug" in exchanged.headers["set-cookie"]
        page = client.get(
            "/external-apps/block-lug/A100001",
            headers={"Cookie": f"wb_ext_app_block_lug={client.cookies.get('wb_ext_app_block_lug')}; other=1"},
        )
        health = client.get("/external-apps/block-lug/__wb_proxy_health")
        other_user = client.get("/external-apps/block-lug/A765432")

    assert page.status_code == 200
    assert 'src="/external-apps/block-lug/app.js"' in page.text
    assert health.status_code == 200
    assert other_user.status_code == 403
    assert seen[0]["url"] == "http://10.14.42.200:31890/A100001"
    assert seen[0]["host"] == "10.14.42.200:31890"
    # 게이트웨이 쿠키는 외부 앱으로 넘어가지 않는다.
    assert seen[0]["cookie"] == "other=1"


def test_registered_app_follows_address_change(admin_client, registered_proxy):
    proxy_app, seen, _identity = registered_proxy
    _create(admin_client)
    admin_client.put(f"{BASE}/block-lug", json={"host": "10.14.42.201", "port": 31891})

    with TestClient(proxy_app) as client:
        _launch(client, "block-lug")
        client.get("/external-apps/block-lug/A100001")

    assert seen[-1]["url"] == "http://10.14.42.201:31891/A100001"


def test_unknown_slug_is_404_and_code_apps_keep_their_routes(registered_proxy):
    proxy_app, _seen, _identity = registered_proxy
    with TestClient(proxy_app) as client:
        assert client.post(
            "/external-apps/nothing/__wb_bootstrap", json={"cache_bust": False}
        ).status_code == 404
        # 코드 앱 경로는 등록 앱 catch-all 보다 먼저 잡혀 자기 실행 권한을 발급한다.
        issued = client.post("/external-apps/block-weld/__wb_bootstrap", json={"cache_bust": False})
    assert issued.status_code == 200
    assert issued.json()["launchPath"].startswith("/external-apps/block-weld/__wb_bootstrap")


def test_developing_registered_app_is_blocked_for_regular_users(admin_client, registered_proxy, db_session):
    proxy_app, _seen, identity = registered_proxy
    _create(admin_client, dev_status="Developing")

    with TestClient(proxy_app) as client:
        blocked = client.post("/external-apps/block-lug/__wb_bootstrap", json={"cache_bust": False})
        assert blocked.status_code == 403

        # 관리자는 개발 중인 앱도 연다.
        identity["employee_id"] = "ADMIN001"
        assert client.post(
            "/external-apps/block-lug/__wb_bootstrap", json={"cache_bust": False}
        ).status_code == 200

    # App Settings 오버라이드(점검)가 등록값보다 우선한다.
    admin_client.put(f"{BASE}/block-lug", json={"dev_status": "Active"})
    admin_client.put("/api/admin/app-settings/Block Lug Planner", json={"maintenance": True})
    registry.invalidate_cache()
    app_settings_service.invalidate_cache()
    identity["employee_id"] = "A100001"
    with TestClient(proxy_app) as client:
        assert client.post(
            "/external-apps/block-lug/__wb_bootstrap", json={"cache_bust": False}
        ).status_code == 403


def test_slow_upstream_returns_clear_504(admin_client, registered_proxy, monkeypatch):
    """30초 안에 응답하지 않으면 원인이 빈 502 대신 이유가 적힌 504 를 준다."""
    proxy_app, _seen, _identity = registered_proxy
    _create(admin_client)

    async def slow(request: httpx.Request):
        raise httpx.ReadTimeout("timed out", request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(slow))
    monkeypatch.setattr(external_apps, "get_registered_app_client", lambda *_args: client)

    with TestClient(proxy_app) as test_client:
        _launch(test_client, "block-lug")
        response = test_client.get("/external-apps/block-lug/A100001/api/long")

    assert response.status_code == 504
    assert "30초 안에 응답하지 않았습니다" in response.json()["detail"]


# ── http / https 선택 (2026-12-01) ───────────────────────────────

import datetime as _dt
import http.server
import ssl
import threading

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from sqlalchemy import create_engine, inspect, text


def _self_signed(tmp_path, name, *, expired=False):
    """외부 개발자가 흔히 만드는 모양 그대로 — 확장 항목도 IP 도 없는 자체 서명 인증서."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = _dt.datetime.now(_dt.timezone.utc) - (_dt.timedelta(days=60) if expired else _dt.timedelta(0))
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - _dt.timedelta(days=1))
        .not_valid_after(now + _dt.timedelta(days=30))
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / f"{name}.crt"
    key_path = tmp_path / f"{name}.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    ))
    return cert_path, key_path


class _AppHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = (
            f"<html><body>path={self.path} "
            f"assertion={'yes' if self.headers.get('x-hitess-assertion') else 'no'}</body></html>"
        ).encode()
        self.send_response(200)
        self.send_header("content-type", "text/html; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def _serve(cert_files=None, port=0):
    """127.0.0.1 에 진짜 앱 서버를 띄운다(cert_files 가 있으면 https)."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), _AppHandler)
    if cert_files:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*map(str, cert_files))
        server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture()
def loopback_allowed(monkeypatch):
    """시험 앱이 127.0.0.1 에 뜨므로 사설 대역 검사만 풀어 준다."""
    monkeypatch.setattr(registry, "is_private_ipv4", lambda host: host == "127.0.0.1")
    external_apps._registered_tls_clients.clear()
    servers = []
    yield servers
    for server in servers:
        server.shutdown()
        server.server_close()
    external_apps._registered_tls_clients.clear()


def _https_app(tmp_path, servers, name="app-one", port=0, expired=False):
    cert_files = _self_signed(tmp_path, name, expired=expired)
    server = _serve(cert_files, port=port)
    servers.append(server)
    return server.server_address[1], cert_files[0].read_text()


def test_scheme_defaults_to_http_and_rejects_others(admin_client):
    body = _create(admin_client).json()
    assert body["scheme"] == "http" and body["tls_cert"] is None
    assert _create(admin_client, slug="ftp-app", title="FTP App", scheme="ftp").status_code == 422


def test_probe_https_returns_the_app_certificate(admin_client, tmp_path, loopback_allowed):
    port, pem = _https_app(tmp_path, loopback_allowed)
    data = admin_client.post(f"{BASE}/probe", json={"host": "127.0.0.1", "port": port, "scheme": "https"}).json()
    assert data["ok"] is True, data
    assert data["url"] == f"https://127.0.0.1:{port}/"
    assert data["cert"]["sha256"] == external_app_tls.cert_info(pem)["sha256"]
    assert data["cert"]["subject"] == "CN=app-one"
    assert data["cert"]["pem"].startswith("-----BEGIN CERTIFICATE-----")


def test_probe_https_against_http_app_explains(admin_client, loopback_allowed):
    server = _serve()
    loopback_allowed.append(server)
    data = admin_client.post(
        f"{BASE}/probe", json={"host": "127.0.0.1", "port": server.server_address[1], "scheme": "https"}
    ).json()
    assert data["ok"] is False
    assert "http 를 고르세요" in data["message"]


def test_https_registration_pins_certificate_and_proxies_over_tls(
    admin_client, registered_proxy, tmp_path, loopback_allowed, monkeypatch,
):
    """등록 → 저장 때 인증서를 받아 고정 → 실제 TLS 로 프록시 → 앱 인증서가 바뀌면 이유가 적힌 502."""
    proxy_app, _seen, _identity = registered_proxy
    monkeypatch.setattr(external_apps, "get_registered_app_client", REAL_GET_REGISTERED_CLIENT)
    port, pem = _https_app(tmp_path, loopback_allowed)

    created = _create(admin_client, host="127.0.0.1", port=port, scheme="https")
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["scheme"] == "https"
    assert body["tls_cert"]["sha256"] == external_app_tls.cert_info(pem)["sha256"]
    assert "tls_cert_pem" not in body  # PEM 원문은 응답에 싣지 않는다

    with TestClient(proxy_app) as client:
        _launch(client, "block-lug")
        page = client.get("/external-apps/block-lug/A100001")
        health = client.get("/external-apps/block-lug/__wb_proxy_health")
    assert page.status_code == 200, page.text
    assert "path=/A100001" in page.text and "assertion=yes" in page.text
    assert health.status_code == 200

    # 앱 담당자가 인증서를 새로 만들어 같은 포트로 다시 띄운 경우
    loopback_allowed.pop().shutdown()
    _https_app(tmp_path, loopback_allowed, name="app-renewed", port=port)
    external_apps._registered_tls_clients.clear()
    with TestClient(proxy_app) as client:
        _launch(client, "block-lug")
        broken = client.get("/external-apps/block-lug/A100001")
    assert broken.status_code == 502
    assert "인증서가 WorkBench 가 믿는 인증서와 다릅니다" in broken.json()["detail"]
    assert "[연결 확인] 후 저장" in broken.json()["detail"]

    # 관리자가 [연결 확인] → 저장하면 새 인증서를 믿는다
    probe = admin_client.post(f"{BASE}/probe", json={"host": "127.0.0.1", "port": port, "scheme": "https"}).json()
    saved = admin_client.put(f"{BASE}/block-lug", json={"tls_cert_pem": probe["cert"]["pem"]})
    assert saved.status_code == 200
    assert saved.json()["tls_cert"]["subject"] == "CN=app-renewed"
    registry.invalidate_cache()
    external_apps._registered_tls_clients.clear()
    with TestClient(proxy_app) as client:
        _launch(client, "block-lug")
        assert client.get("/external-apps/block-lug/A100001").status_code == 200


def test_https_registration_needs_running_https_app(admin_client, loopback_allowed):
    server = _serve()  # http 로 떠 있는 앱
    loopback_allowed.append(server)
    response = _create(admin_client, host="127.0.0.1", port=server.server_address[1], scheme="https")
    assert response.status_code == 422
    assert "인증서를 받지 못해 저장하지 않았습니다" in response.json()["detail"]
    assert admin_client.get("/api/external-app-registry").json() == []


def test_switching_back_to_http_drops_certificate(admin_client, registered_proxy, tmp_path, loopback_allowed):
    proxy_app, seen, _identity = registered_proxy
    port, _pem = _https_app(tmp_path, loopback_allowed)
    assert _create(admin_client, host="127.0.0.1", port=port, scheme="https").status_code == 201

    body = admin_client.put(f"{BASE}/block-lug", json={"scheme": "http"}).json()
    assert body["scheme"] == "http" and body["tls_cert"] is None
    with TestClient(proxy_app) as client:
        _launch(client, "block-lug")
        client.get("/external-apps/block-lug/A100001")
    assert seen[-1]["url"] == f"http://127.0.0.1:{port}/A100001"
    assert admin_client.put(f"{BASE}/block-lug", json={"scheme": None}).status_code == 422


def test_bad_certificate_text_is_rejected(admin_client, tmp_path, loopback_allowed):
    port, _pem = _https_app(tmp_path, loopback_allowed)
    response = _create(admin_client, host="127.0.0.1", port=port, scheme="https", tls_cert_pem="not a cert")
    assert response.status_code == 422


def test_endpoint_list_reports_scheme(admin_client):
    _create(admin_client)
    rows = {row["app_key"]: row for row in admin_client.get("/api/admin/app-settings/external-apps").json()}
    assert rows["Block Lug Planner"]["scheme"] == "http"
    assert rows["Independent Tank Assessment"]["scheme"] == "https"
    assert rows["Block Weld Assessment"]["scheme"] == "http"


def test_schema_bootstrap_adds_scheme_columns_to_old_table():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE external_app_registrations (id INTEGER PRIMARY KEY, slug VARCHAR(40), host VARCHAR(253), port INT)"
        ))
        connection.execute(text("INSERT INTO external_app_registrations (slug, host, port) VALUES ('old', '10.0.0.1', 80)"))
    schema_bootstrap.ensure_external_app_registration_columns(engine=engine)
    schema_bootstrap.ensure_external_app_registration_columns(engine=engine)  # 두 번 불러도 같다
    columns = {column["name"] for column in inspect(engine).get_columns("external_app_registrations")}
    assert {"scheme", "tls_cert_pem"} <= columns
    with engine.connect() as connection:
        assert connection.execute(text("SELECT scheme FROM external_app_registrations")).scalar() == "http"


def test_expired_certificate_is_not_trusted(admin_client, tmp_path, loopback_allowed):
    """만료 인증서는 믿어도 연결이 거부되므로 [연결 확인]이 PEM 을 주지 않고, 저장도 거절한다."""
    port, pem = _https_app(tmp_path, loopback_allowed, expired=True)
    probe = admin_client.post(f"{BASE}/probe", json={"host": "127.0.0.1", "port": port, "scheme": "https"}).json()
    assert probe["ok"] is False and "만료" in probe["message"]
    assert "pem" not in probe["cert"]
    created = _create(admin_client, host="127.0.0.1", port=port, scheme="https")
    assert created.status_code == 422 and "만료" in created.json()["detail"]
    sent = _create(admin_client, host="127.0.0.1", port=port, scheme="https", tls_cert_pem=pem)
    assert sent.status_code == 422


def test_expired_upstream_certificate_message():
    config = external_apps._registered_app_config(
        {"slug": "block-lug", "title": "Block Lug", "host": "10.0.0.1", "port": 443, "scheme": "https"}
    )
    detail = external_apps._upstream_error_detail(
        config, httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: certificate has expired")
    )
    assert "만료" in detail and "새 인증서" in detail


def test_editing_card_info_does_not_contact_https_app(admin_client, tmp_path, loopback_allowed):
    """주소와 인증서가 그대로면 설명만 고칠 때 앱이 꺼져 있어도 저장된다."""
    port, _pem = _https_app(tmp_path, loopback_allowed)
    assert _create(admin_client, host="127.0.0.1", port=port, scheme="https").status_code == 201
    loopback_allowed.pop().shutdown()
    updated = admin_client.put(
        f"{BASE}/block-lug",
        json={"description": "바뀐 설명", "host": "127.0.0.1", "port": port, "scheme": "https"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["tls_cert"]["subject"] == "CN=app-one"


def test_valid_art_names_match_frontend_card_art_names():
    """백엔드 허용 그림 목록이 프론트 CARD_ART_NAMES 와 같아야 한다.

    프론트에만 그림을 넣으면 App 설정에서 고를 수는 있지만 저장이 거절된다(2026-12-04 locker).
    """
    import re
    from pathlib import Path

    js = Path(__file__).resolve().parents[2] / "HiTessWorkBench" / "frontend" / "src" / "utils" / "cardArt.js"
    if not js.exists():
        pytest.skip("프론트 소스가 없는 배포 폴더")
    match = re.search(r"CARD_ART_NAMES\s*=\s*\[([^\]]*)\]", js.read_text(encoding="utf-8"))
    assert match, "cardArt.js 에서 CARD_ART_NAMES 를 찾지 못함"
    frontend = re.findall(r"'([a-z]+)'", match.group(1))
    assert tuple(frontend) == registry.VALID_ART_NAMES
