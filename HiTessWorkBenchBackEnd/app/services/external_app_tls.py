"""등록 외부 앱의 https 연결 — 앱 인증서 하나만 믿는 고정(pinning).

외부 앱은 대개 자체 서명 인증서로 https 를 연다(회사 PC 가 믿는 인증서 목록에 없음).
그래서 관리자가 등록 창에서 [연결 확인]·[저장]할 때 앱이 내민 인증서를 받아 DB 에 두고,
프록시는 그 인증서 하나만 믿는다(Independent Tank 의 고정 방식과 같다).
- 주소 이름 검사는 끈다: 앱은 IP 로 부르는데 자체 서명 인증서에는 대개 IP 가 없다.
  인증서 자체가 같아야 연결되므로 다른 서버가 끼어들 수는 없다.
- 인증서가 바뀌면(앱 담당자가 새로 만들면) 연결이 끊긴다 → 관리자가 다시 [연결 확인] 후 저장.
"""
from __future__ import annotations

import hashlib
import socket
import ssl
from datetime import datetime, timezone

from cryptography import x509
from cryptography.hazmat.primitives import serialization

VALID_SCHEMES = ("http", "https")
FETCH_TIMEOUT_SECONDS = 4.0
MAX_PEM_CHARS = 16_000


class CertificateError(ValueError):
    """인증서를 받지 못했거나 읽을 수 없을 때. 메시지는 화면에 그대로 보여 줄 한국어."""


def normalize_cert_pem(pem: str | None) -> str:
    """PEM 인증서 하나를 검사해 정규화된 PEM 으로 돌려준다(여러 개면 첫 번째 = 앱 인증서)."""
    text = str(pem or "").strip()
    if not text or len(text) > MAX_PEM_CHARS or "-----BEGIN CERTIFICATE-----" not in text:
        raise CertificateError("인증서(PEM) 형식이 아닙니다.")
    try:
        certificate = x509.load_pem_x509_certificate(text.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise CertificateError("인증서(PEM)를 읽을 수 없습니다.") from exc
    return certificate.public_bytes(serialization.Encoding.PEM).decode("ascii")


def cert_info(pem: str | None) -> dict | None:
    """화면에 보여 줄 인증서 요약(지문·이름·만료). 읽을 수 없으면 None."""
    if not pem:
        return None
    try:
        certificate = x509.load_pem_x509_certificate(pem.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        return None
    digest = hashlib.sha256(certificate.public_bytes(serialization.Encoding.DER)).hexdigest()
    not_after = certificate.not_valid_after_utc
    return {
        "sha256": ":".join(digest[i:i + 2] for i in range(0, len(digest), 2)).upper(),
        "subject": certificate.subject.rfc4514_string() or None,
        "not_after": not_after.date().isoformat(),
        "expired": not_after <= datetime.now(timezone.utc),
    }


def fetch_server_certificate(host: str, port: int, *, timeout: float = FETCH_TIMEOUT_SECONDS) -> str:
    """앱이 https 연결에서 내미는 인증서를 받아 온다(이 단계에서는 검증하지 않는다 — 믿을지는 관리자가 정함)."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((host, port), timeout=timeout) as raw:
            with context.wrap_socket(raw) as tls:
                der = tls.getpeercert(binary_form=True)
    except ssl.SSLError as exc:
        raise CertificateError(
            f"https 로 연결하지 못했습니다({exc.__class__.__name__}). 앱이 http 로 떠 있으면 http 를 고르세요."
        ) from exc
    except OSError as exc:
        raise CertificateError(f"연결할 수 없습니다: {exc.__class__.__name__}") from exc
    if not der:
        raise CertificateError("앱이 인증서를 보내지 않았습니다.")
    return ssl.DER_cert_to_PEM_cert(der)


def pinned_ssl_context(pem: str) -> ssl.SSLContext:
    """이 인증서 하나만 믿는 TLS 설정. 시스템 인증서 목록은 싣지 않는다."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_verify_locations(cadata=pem)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_REQUIRED
    # 자체 서명이 아닌 단말 인증서(사내 CA 발급)도 고정할 수 있게: 그 인증서 자체를 신뢰 시작점으로 본다.
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    # 엄격 검사(확장 항목 요구)는 끈다 — 개발자가 만든 자체 서명 인증서가 자주 걸리고, 고정이라 얻는 것이 없다.
    context.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return context


def pem_key(pem: str) -> str:
    """같은 인증서면 같은 값(클라이언트 캐시 열쇠)."""
    return hashlib.sha256(pem.encode("ascii")).hexdigest()
