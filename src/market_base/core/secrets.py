"""Secret reference validation, resolution, and optional Fernet encryption helpers.

Never store plaintext payment or carrier secrets in the database. Store only
reference strings using one of the supported schemes:

- ``env://VAR_NAME`` — read secret from environment variable
- ``vault://path/to/secret`` — resolve via external ``secret_resolver`` callback
- ``fernet://<token>`` — decrypt symmetrically using ``SELLER_CREDENTIALS_ENCRYPTION_KEY``
  (requires optional ``cryptography`` package or an injectable ``fernet_cls``)
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from typing import Any, Optional

SUPPORTED_SECRET_REF_SCHEMES: tuple[str, ...] = ('env://', 'vault://', 'fernet://')


class SecretResolutionError(ValueError):
    """Raised when a secret reference is invalid or cannot be resolved securely."""


def _resolve_encryption_key(encryption_key: Optional[str] = None) -> str:
    if encryption_key and str(encryption_key).strip():
        return str(encryption_key).strip()
    try:
        from django.conf import settings

        if settings.configured:
            configured = getattr(settings, 'SELLER_CREDENTIALS_ENCRYPTION_KEY', '')
            if configured and str(configured).strip():
                return str(configured).strip()
    except Exception:
        pass
    env_key = os.getenv('SELLER_CREDENTIALS_ENCRYPTION_KEY', '').strip()
    if env_key:
        return env_key
    raise SecretResolutionError(
        'SELLER_CREDENTIALS_ENCRYPTION_KEY is required for fernet:// secret references.'
    )


def _get_fernet_cls(fernet_cls: Optional[Any] = None) -> Any:
    if fernet_cls is not None:
        return fernet_cls
    try:
        from cryptography.fernet import Fernet

        return Fernet
    except ImportError as exc:
        raise SecretResolutionError(
            'Optional dependency "cryptography" is not installed; install marketbase[crypto] '
            'or use env:// / vault:// secret references.'
        ) from exc


def validate_secret_ref(ref: str, *, allow_empty: bool = True) -> str:
    """Validate that a secret reference uses a supported scheme and is not plaintext."""
    cleaned = str(ref or '').strip()
    if not cleaned:
        if allow_empty:
            return ''
        raise SecretResolutionError('Secret reference must not be empty.')
    for scheme in SUPPORTED_SECRET_REF_SCHEMES:
        if cleaned.startswith(scheme):
            target = cleaned[len(scheme):].strip()
            if not target:
                raise SecretResolutionError(
                    f'Secret reference {cleaned!r} must include a non-empty target after {scheme}.'
                )
            return cleaned
    raise SecretResolutionError(
        'Plaintext secrets are forbidden in the database. Use a supported reference scheme: '
        f'{", ".join(SUPPORTED_SECRET_REF_SCHEMES)}.'
    )


def encrypt_secret_fernet(
    plaintext: str,
    *,
    encryption_key: Optional[str] = None,
    fernet_cls: Optional[Any] = None,
) -> str:
    """Encrypt plaintext using Fernet and return a ``fernet://<token>`` reference."""
    raw = str(plaintext or '')
    if not raw:
        raise SecretResolutionError('Cannot encrypt an empty secret value.')
    key = _resolve_encryption_key(encryption_key)
    cls = _get_fernet_cls(fernet_cls)
    fernet = cls(key.encode('utf-8') if isinstance(key, str) else key)
    token = fernet.encrypt(raw.encode('utf-8'))
    token_str = token.decode('utf-8') if isinstance(token, bytes) else str(token)
    return f'fernet://{token_str}'


def decrypt_secret_fernet(
    token: str,
    *,
    encryption_key: Optional[str] = None,
    fernet_cls: Optional[Any] = None,
) -> str:
    """Decrypt a ``fernet://<token>`` reference (or raw Fernet token) into UTF-8 plaintext."""
    cleaned = str(token or '').strip()
    if cleaned.startswith('fernet://'):
        cleaned = cleaned[len('fernet://'):].strip()
    if not cleaned:
        raise SecretResolutionError('Fernet token must not be empty.')
    key = _resolve_encryption_key(encryption_key)
    cls = _get_fernet_cls(fernet_cls)
    fernet = cls(key.encode('utf-8') if isinstance(key, str) else key)
    try:
        decrypted = fernet.decrypt(cleaned.encode('utf-8'))
    except Exception as exc:
        raise SecretResolutionError(f'Failed to decrypt fernet:// secret reference: {exc}') from exc
    return decrypted.decode('utf-8') if isinstance(decrypted, bytes) else str(decrypted)


def resolve_secret_ref(
    ref: str,
    *,
    secret_resolver: Optional[Callable[[str], str]] = None,
    encryption_key: Optional[str] = None,
    fernet_cls: Optional[Any] = None,
) -> str:
    """Resolve ``env://``, ``vault://``, or ``fernet://`` reference to its secret value."""
    validated = validate_secret_ref(ref, allow_empty=False)
    if validated.startswith('env://'):
        var_name = validated[len('env://'):].strip()
        val = os.getenv(var_name, '').strip()
        if not val:
            raise SecretResolutionError(f'Environment variable {var_name!r} is empty or unset.')
        return val
    if validated.startswith('fernet://'):
        return decrypt_secret_fernet(
            validated,
            encryption_key=encryption_key,
            fernet_cls=fernet_cls,
        )
    # vault://
    if secret_resolver is None:
        raise SecretResolutionError(
            f'A secret_resolver callback is required to resolve {validated!r}.'
        )
    val = str(secret_resolver(validated) or '').strip()
    if not val:
        raise SecretResolutionError(f'External secret resolver returned empty value for {validated!r}.')
    return val


def resolve_secret_payload(
    ref: str,
    *,
    secret_resolver: Optional[Callable[[str], str]] = None,
    encryption_key: Optional[str] = None,
    fernet_cls: Optional[Any] = None,
) -> dict[str, str] | str:
    """Resolve a secret reference and decode JSON object payloads when present."""
    raw = resolve_secret_ref(
        ref,
        secret_resolver=secret_resolver,
        encryption_key=encryption_key,
        fernet_cls=fernet_cls,
    )
    if raw.lstrip().startswith('{'):
        try:
            decoded = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise SecretResolutionError(f'Invalid JSON secret payload in {ref!r}: {exc}') from exc
        if isinstance(decoded, dict):
            return {str(k): str(v) for k, v in decoded.items()}
    return raw
