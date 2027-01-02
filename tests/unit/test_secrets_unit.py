"""Offline unit tests for market_base.core.secrets (env://, vault://, fernet://)."""

from __future__ import annotations

import base64
import json

import pytest

from market_base.core.secrets import (
    SUPPORTED_SECRET_REF_SCHEMES,
    SecretResolutionError,
    decrypt_secret_fernet,
    encrypt_secret_fernet,
    resolve_secret_payload,
    resolve_secret_ref,
    validate_secret_ref,
)

pytestmark = pytest.mark.spec_core_tax


class _FakeFernet:
    """Minimal reversible fake Fernet implementation for zero-dependency tests."""

    def __init__(self, key: bytes) -> None:
        assert key
        self._key = key

    def encrypt(self, data: bytes) -> bytes:
        return base64.urlsafe_b64encode(self._key + b'::' + data)

    def decrypt(self, token: bytes) -> bytes:
        raw = base64.urlsafe_b64decode(token)
        prefix, sep, payload = raw.partition(b'::')
        if not sep or prefix != self._key:
            raise ValueError('bad key')
        return payload


def test_validate_secret_ref_accepts_schemes_and_rejects_plaintext():
    assert SUPPORTED_SECRET_REF_SCHEMES == ('env://', 'vault://', 'fernet://')
    assert validate_secret_ref('') == ''
    assert validate_secret_ref('env://MY_KEY') == 'env://MY_KEY'
    assert validate_secret_ref('vault://secret/data/shop') == 'vault://secret/data/shop'
    assert validate_secret_ref('fernet://abc123') == 'fernet://abc123'

    with pytest.raises(SecretResolutionError):
        validate_secret_ref('', allow_empty=False)
    with pytest.raises(SecretResolutionError):
        validate_secret_ref('env://   ')
    with pytest.raises(SecretResolutionError):
        validate_secret_ref('live_plaintext_secret_key')


def test_env_vault_and_fernet_resolution(monkeypatch):
    monkeypatch.setenv('UNIT_TEST_SECRET_VAR', 'rk-secret-1')
    assert resolve_secret_ref('env://UNIT_TEST_SECRET_VAR') == 'rk-secret-1'

    monkeypatch.delenv('UNIT_TEST_MISSING_VAR', raising=False)
    with pytest.raises(SecretResolutionError):
        resolve_secret_ref('env://UNIT_TEST_MISSING_VAR')

    with pytest.raises(SecretResolutionError):
        resolve_secret_ref('vault://shop/1')
    assert (
        resolve_secret_ref('vault://shop/1', secret_resolver=lambda r: f'resolved:{r}')
        == 'resolved:vault://shop/1'
    )

    ref = encrypt_secret_fernet(
        'top-secret-token',
        encryption_key='test-master-key',
        fernet_cls=_FakeFernet,
    )
    assert ref.startswith('fernet://')
    assert (
        decrypt_secret_fernet(ref, encryption_key='test-master-key', fernet_cls=_FakeFernet)
        == 'top-secret-token'
    )
    assert (
        resolve_secret_ref(ref, encryption_key='test-master-key', fernet_cls=_FakeFernet)
        == 'top-secret-token'
    )

    with pytest.raises(SecretResolutionError):
        decrypt_secret_fernet(ref, encryption_key='wrong-key', fernet_cls=_FakeFernet)

    monkeypatch.delenv('SELLER_CREDENTIALS_ENCRYPTION_KEY', raising=False)
    with pytest.raises(SecretResolutionError):
        encrypt_secret_fernet('abc', fernet_cls=_FakeFernet)

    with pytest.raises(SecretResolutionError):
        encrypt_secret_fernet('', encryption_key='k', fernet_cls=_FakeFernet)


def test_resolve_secret_payload_decodes_json_and_handles_missing_cryptography(monkeypatch):
    payload_str = json.dumps({'password_1': 'p1', 'password_2': 'p2'})
    monkeypatch.setenv('UNIT_JSON_SECRET', payload_str)
    assert resolve_secret_payload('env://UNIT_JSON_SECRET') == {
        'password_1': 'p1',
        'password_2': 'p2',
    }
    monkeypatch.setenv('UNIT_PLAIN_REF', 'plain-val')
    assert resolve_secret_payload('env://UNIT_PLAIN_REF') == 'plain-val'

    monkeypatch.setenv('UNIT_BAD_JSON', '{bad')
    with pytest.raises(SecretResolutionError):
        resolve_secret_payload('env://UNIT_BAD_JSON')

    # Without cryptography installed, calling without fernet_cls gives clear error
    import importlib.util

    if importlib.util.find_spec('cryptography') is None:
        with pytest.raises(SecretResolutionError, match='cryptography'):
            encrypt_secret_fernet('secret', encryption_key='k')
