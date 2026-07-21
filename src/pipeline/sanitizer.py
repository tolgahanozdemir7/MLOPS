"""
Log Sanitizer — Hassas verileri maskeler.

Öğretici Not:
    Production sistemlerde loglar beklenmedik hassas veri içerebilir:
    - Kredi kartı numaraları (kullanıcı formu hata mesajında)
    - Bearer token'lar (HTTP istek logu)
    - AWS anahtarları (yanlışlıkla loglanan config)

    Bu modül, bu verileri pipeline'a girmeden önce temizler.
    Regex pattern'lar compile edilir — her mesajda yeniden
    derlenmez, bu önemli bir performans optimizasyonudur.
"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class SensitivePattern:
    """Hassas veri pattern tanımı."""
    name: str
    pattern: re.Pattern[str]
    replacement: str


# Compile edilmiş pattern'lar — modül yüklendiğinde bir kez derlenir
_SENSITIVE_PATTERNS: tuple[SensitivePattern, ...] = (
    SensitivePattern(
        name="credit_card",
        pattern=re.compile(r"\b(?:\d[ \-]?){13,19}\b"),
        replacement="[REDACTED:credit_card]",
    ),
    SensitivePattern(
        name="password_field",
        pattern=re.compile(r'(?i)(password|passwd|pwd|secret)\s*[:=]\s*\S+'),
        replacement=r"\1=[REDACTED:password]",
    ),
    SensitivePattern(
        name="bearer_token",
        pattern=re.compile(r'(?i)Bearer\s+[A-Za-z0-9\-._~+/]+=*'),
        replacement="Bearer [REDACTED:token]",
    ),
    SensitivePattern(
        name="aws_access_key",
        pattern=re.compile(r'\bAKIA[0-9A-Z]{16}\b'),
        replacement="[REDACTED:aws_key]",
    ),
    SensitivePattern(
        name="aws_secret_key",
        pattern=re.compile(r'(?i)aws.{0,10}secret.{0,10}[:=]\s*[A-Za-z0-9+/]{40}'),
        replacement="[REDACTED:aws_secret]",
    ),
    SensitivePattern(
        name="email_address",
        # Not: Email'leri tam silmiyoruz, domain kısmını koruyoruz
        pattern=re.compile(r'\b[A-Za-z0-9._%+\-]+@([A-Za-z0-9.\-]+\.[A-Z|a-z]{2,})\b'),
        replacement=r"[REDACTED:email]@\1",
    ),
    SensitivePattern(
        name="ipv4_private",
        # Production'da iç IP'leri loglamamak için (opsiyonel)
        pattern=re.compile(r'\b(10\.\d{1,3}|\b172\.(1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}\b'),
        replacement="[REDACTED:internal_ip]",
    ),
)


def sanitize_message(message: str, *, redact_ips: bool = False) -> str:
    """
    Log mesajındaki hassas verileri maskeler.

    Args:
        message: Ham log mesajı
        redact_ips: True ise iç IP adresleri de maskelenir (production'da önerilir)

    Returns:
        Sanitize edilmiş mesaj

    Example:
        >>> sanitize_message("Login failed, Bearer eyJhbGc...")
        'Login failed, Bearer [REDACTED:token]'
    """
    for sp in _SENSITIVE_PATTERNS:
        # İç IP maskeleme opsiyonel
        if sp.name == "ipv4_private" and not redact_ips:
            continue
        message = sp.pattern.sub(sp.replacement, message)
    return message


def sanitize_log_dict(log_dict: dict[str, object]) -> dict[str, object]:
    """
    Dict formatındaki log'un message alanını sanitize eder.

    Args:
        log_dict: Ham log dictionary

    Returns:
        Sanitize edilmiş log dictionary (in-place değil, yeni kopya)
    """
    sanitized = dict(log_dict)
    if isinstance(sanitized.get("message"), str):
        sanitized["message"] = sanitize_message(sanitized["message"])
    return sanitized
