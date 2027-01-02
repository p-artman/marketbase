"""Reusable middleware for adaptive cookies and mini-app CSP framing headers."""

from __future__ import annotations

from collections.abc import Sequence

from django.conf import settings

DEFAULT_MINIAPP_FRAME_ANCESTORS: tuple[str, ...] = (
    "'self'",
    'https://web.telegram.org',
    'https://*.telegram.org',
    'https://t.me',
    'https://web.max.ru',
    'https://*.max.ru',
)


class AdaptiveCookieMiddleware:
    """Adapt session/CSRF cookies for plain HTTP dev/LAN while keeping HTTPS WebView attributes.

    Place ABOVE ``SessionMiddleware`` so cookies set on plain HTTP requests drop
    ``Secure`` and downgrade ``SameSite=None`` to ``Lax`` (browsers drop ``SameSite=None``
    cookies without ``Secure``), while HTTPS requests retain ``Secure; SameSite=None`` for
    Telegram and MAX Mini App WebViews.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if not request.is_secure():
            for cookie in response.cookies.values():
                cookie['secure'] = False
                if str(cookie.get('samesite', '')).lower() == 'none':
                    cookie['samesite'] = 'Lax'
        return response


class MiniAppSecurityHeadersMiddleware:
    """Apply strict clickjacking protection on /admin/ and CSP frame-ancestors on mini-app routes.

    Admin routes receive ``X-Frame-Options: DENY`` and ``frame-ancestors 'none'``.
    Storefront / mini-app routes omit ``X-Frame-Options`` and emit an explicit CSP
    ``frame-ancestors`` allowlist covering Telegram and MAX WebApp hosts (configurable via
    ``settings.MINIAPP_FRAME_ANCESTORS``).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def _frame_ancestors(self) -> str:
        configured = getattr(settings, 'MINIAPP_FRAME_ANCESTORS', None)
        if configured is None:
            origins: Sequence[str] = DEFAULT_MINIAPP_FRAME_ANCESTORS
        elif isinstance(configured, str):
            origins = [part.strip() for part in configured.replace(',', ' ').split() if part.strip()]
        else:
            origins = list(configured)
        return ' '.join(origins) if origins else "'self'"

    @staticmethod
    def _upsert_csp_directives(response, frame_ancestors: str) -> None:
        defaults = {
            'frame-ancestors': frame_ancestors,
            'object-src': "'none'",
            'base-uri': "'self'",
        }
        existing = (response.get('Content-Security-Policy') or '').strip()
        parts = [p.strip() for p in existing.split(';') if p.strip()] if existing else []
        existing_names = {p.split()[0].lower() for p in parts if p.split()}
        filtered = [p for p in parts if p.split()[0].lower() != 'frame-ancestors']
        filtered.append(f"frame-ancestors {defaults['frame-ancestors']}")
        for key in ('object-src', 'base-uri'):
            if key not in existing_names:
                filtered.append(f'{key} {defaults[key]}')
        response['Content-Security-Policy'] = '; '.join(filtered)

    def __call__(self, request):
        response = self.get_response(request)
        path = request.path or ''
        if path == '/admin' or path.startswith('/admin/'):
            response['X-Frame-Options'] = 'DENY'
            self._upsert_csp_directives(response, "'none'")
        else:
            if 'X-Frame-Options' in response:
                del response['X-Frame-Options']
            self._upsert_csp_directives(response, self._frame_ancestors())
        return response
