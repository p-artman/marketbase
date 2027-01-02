#!/usr/bin/env python3
"""Root launcher for the MarketBase Tools Hub & Deploy Setup Assistant (demo_shop)."""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
import webbrowser
from collections.abc import Mapping
from pathlib import Path
from typing import Optional

_PAGE_PATHS: dict[str, str] = {
    'wizard': '/admin/seller-wizard/',
    'hub': '/admin/seller-wizard/',
    'demo': '/admin/seller-wizard/?tab=demo',
    'service-setup': '/admin/service-setup/',
    'database-tools': '/admin/database-tools/',
    'admin': '/admin/',
}


def project_paths() -> tuple[Path, Path]:
    repo_root = Path(__file__).resolve().parent
    demo_dir = repo_root / 'examples' / 'demo_shop'
    return repo_root, demo_dir


def _connect_host(host: str) -> str:
    clean = (host or '127.0.0.1').strip() or '127.0.0.1'
    if clean in ('0.0.0.0', '::', '[::]'):
        return '127.0.0.1'
    return clean


def build_assistant_url(host: str, port: int, page: str = 'wizard') -> str:
    """Return the local HTTP URL for the selected superuser Tools Hub page."""
    clean_host = _connect_host(host)
    route = _PAGE_PATHS.get(page, _PAGE_PATHS['wizard'])
    return f'http://{clean_host}:{int(port)}{route}'


def is_port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    """Return True when a TCP server is already accepting connections on host:port."""
    try:
        with socket.create_connection((_connect_host(host), int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def wait_for_server(host: str, port: int, timeout_seconds: float = 15.0) -> bool:
    """Wait until the launched Django development server begins listening."""
    deadline = time.monotonic() + max(0.5, float(timeout_seconds))
    while time.monotonic() < deadline:
        if is_port_open(host, port, timeout=0.3):
            return True
        time.sleep(0.25)
    return False


def is_interactive() -> bool:
    """Return True when stdin is attached to an interactive terminal."""
    try:
        return bool(sys.stdin and sys.stdin.isatty())
    except (AttributeError, ValueError):
        return False


def resolve_runtime_environment(
    *,
    repo_root: Path,
    demo_dir: Path,
    data_dir: Optional[str | Path] = None,
    base_env: Optional[Mapping[str, str]] = None,
    create_dirs: bool = False,
) -> tuple[dict[str, str], Optional[Path], str]:
    """Build subprocess environment honoring ``--data-dir``, local data env vars, and settings module."""
    env = dict(os.environ if base_env is None else base_env)
    explicit_settings = (env.get('DJANGO_SETTINGS_MODULE') or '').strip()
    raw_data_dir = (
        str(data_dir).strip()
        if data_dir is not None and str(data_dir).strip()
        else (env.get('MARKETBASE_LOCAL_DATA_DIR') or env.get('ARTMARKET_LOCAL_DATA_DIR') or '').strip()
    )
    resolved_data_dir = Path(raw_data_dir).expanduser().resolve() if raw_data_dir else None

    src_dir = repo_root / 'src'
    pp_parts = [str(src_dir), str(demo_dir)]

    if resolved_data_dir is not None:
        env['MARKETBASE_LOCAL_DATA_DIR'] = str(resolved_data_dir)
        env.setdefault('ARTMARKET_LOCAL_DATA_DIR', str(resolved_data_dir))
        if create_dirs:
            resolved_data_dir.mkdir(parents=True, exist_ok=True)
            (resolved_data_dir / 'media').mkdir(parents=True, exist_ok=True)
        local_settings_file = resolved_data_dir / 'local_settings.py'
        if local_settings_file.is_file():
            pp_parts.insert(0, str(resolved_data_dir))
            if not explicit_settings:
                env['DJANGO_SETTINGS_MODULE'] = 'local_settings'
        env.setdefault('MARKETBASE_DB_BACKUP_DIR', str(resolved_data_dir / 'db_backups'))
        data_env_file = resolved_data_dir / '.env'
        if data_env_file.is_file() and not (env.get('MARKETBASE_ENV_FILE') or '').strip():
            env['MARKETBASE_ENV_FILE'] = str(data_env_file)

    settings_module = (env.get('DJANGO_SETTINGS_MODULE') or 'demo_project.settings').strip()
    env['DJANGO_SETTINGS_MODULE'] = settings_module

    existing_pp = (env.get('PYTHONPATH') or '').strip()
    if existing_pp:
        pp_parts.append(existing_pp)
    env['PYTHONPATH'] = os.pathsep.join(pp_parts)
    return env, resolved_data_dir, settings_module


def format_createsuperuser_command(
    *,
    data_dir: Optional[Path] = None,
    settings_module: str = 'demo_project.settings',
) -> str:
    """Return a clear copy-paste command for creating a Django superuser."""
    parts = [sys.executable, 'examples/demo_shop/manage.py', 'createsuperuser']
    cmd = ' '.join(parts)
    if data_dir is not None or settings_module != 'demo_project.settings':
        prefix = []
        if data_dir is not None:
            prefix.append(f'MARKETBASE_LOCAL_DATA_DIR="{data_dir}"')
        if settings_module != 'demo_project.settings':
            prefix.append(f'DJANGO_SETTINGS_MODULE={settings_module}')
        return f'{" ".join(prefix)} {cmd}'
    return cmd


def check_active_superuser(
    manage_script: Path,
    *,
    env: Mapping[str, str],
    cwd: Path,
) -> Optional[bool]:
    """Return True if an active superuser exists, False if none, None if check could not complete."""
    probe = (
        'from django.contrib.auth import get_user_model; '
        'U = get_user_model(); '
        "print('HAS_SUPERUSER=1' if U.objects.filter(is_superuser=True, is_active=True).exists() else 'HAS_SUPERUSER=0')"
    )
    res = subprocess.run(
        [sys.executable, str(manage_script), 'shell', '-c', probe],
        env=dict(env),
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return None
    output = (res.stdout or '') + '\n' + (res.stderr or '')
    if 'HAS_SUPERUSER=1' in output:
        return True
    if 'HAS_SUPERUSER=0' in output:
        return False
    return None


def maybe_prompt_superuser(
    manage_script: Path,
    *,
    env: Mapping[str, str],
    cwd: Path,
    no_admin_prompt: bool,
    data_dir: Optional[Path],
    settings_module: str,
) -> None:
    """Check for an active superuser and guide the user cleanly (no hardcoded passwords)."""
    has_su = check_active_superuser(manage_script, env=env, cwd=cwd)
    if has_su is True or has_su is None:
        return

    cmd_hint = format_createsuperuser_command(data_dir=data_dir, settings_module=settings_module)
    print('')
    print('NOTE: No active admin superuser was found in this database.')
    print('An admin login is needed to open /admin/seller-wizard/ and /admin/service-setup/.')

    if not no_admin_prompt and is_interactive():
        try:
            answer = input('Create an admin superuser now? [Y/n]: ').strip().lower()
        except (EOFError, KeyboardInterrupt):
            print('')
            answer = 'n'
        if answer in ('', 'y', 'yes', 'д', 'да'):
            print('Launching Django createsuperuser (your password is NOT logged or stored anywhere else)...')
            res = subprocess.run(
                [sys.executable, str(manage_script), 'createsuperuser'],
                env=dict(env),
                cwd=str(cwd),
                check=False,
            )
            if res.returncode == 0:
                print('Superuser created successfully.')
                return
            print(f'createsuperuser exited with code {res.returncode}. You can run it later:')
            print(f'  {cmd_hint}')
            return

    print('You can create one anytime with:')
    print(f'  {cmd_hint}')
    print('')


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    default_port = int(os.getenv('SETUP_ASSISTANT_PORT', '8092'))
    parser = argparse.ArgumentParser(
        description='Launch the MarketBase Tools Hub & Deploy Setup Assistant (demo_shop).'
    )
    parser.add_argument('--host', default='127.0.0.1', help='Bind host (default: 127.0.0.1)')
    parser.add_argument(
        '--port',
        type=int,
        default=default_port,
        help=f'Bind port (default: {default_port})',
    )
    parser.add_argument(
        '--page',
        choices=tuple(_PAGE_PATHS.keys()),
        default='wizard',
        help='Initial Tools Hub page to open (default: wizard)',
    )
    parser.add_argument(
        '--data-dir',
        default=None,
        help='Optional local data directory (uses local_settings.py if present inside it)',
    )
    parser.add_argument(
        '--no-browser',
        action='store_true',
        help='Do not open the browser automatically',
    )
    parser.add_argument(
        '--no-migrate',
        '--skip-migrate',
        dest='no_migrate',
        action='store_true',
        help='Skip automatic Django migrations before launching (auto-migrate is ON by default)',
    )
    parser.add_argument(
        '--auto-migrate',
        action='store_true',
        help='Backward-compatible flag (migrations now run automatically by default)',
    )
    parser.add_argument(
        '--no-admin-prompt',
        action='store_true',
        help='Do not prompt interactively to create a superuser when none exists',
    )
    parser.add_argument(
        '--no-pause',
        action='store_true',
        help='Accepted for launcher wrapper scripts (disables pause on error in .bat)',
    )
    parser.add_argument(
        '--check-only',
        action='store_true',
        help='Validate paths/environment and print the target URL without launching or modifying DB',
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    repo_root, demo_dir = project_paths()
    manage_script = demo_dir / 'manage.py'
    url = build_assistant_url(args.host, args.port, args.page)

    if not manage_script.is_file():
        print(f'ERROR: manage.py not found at {manage_script}', file=sys.stderr)
        return 1

    child_env, resolved_data_dir, settings_module = resolve_runtime_environment(
        repo_root=repo_root,
        demo_dir=demo_dir,
        data_dir=args.data_dir,
        create_dirs=False,
    )

    print('MarketBase Setup Assistant (demo_shop)')
    print(f'  Repo root:    {repo_root}')
    print(f'  Demo dir:     {demo_dir}')
    if resolved_data_dir is not None:
        print(f'  Data dir:     {resolved_data_dir}')
    print(f'  Settings:     {settings_module}')
    print(f'  Auto-migrate: {"off (--no-migrate)" if args.no_migrate else "on (default)"}')
    print(f'  Target URL:   {url}')

    if args.check_only:
        print('Check OK (dry run, server not started).')
        return 0

    probe_host = _connect_host(args.host)
    if is_port_open(probe_host, args.port):
        print(f'Assistant/server is already running at {url} ({probe_host}:{args.port}).')
        if not args.no_browser:
            webbrowser.open(url)
        return 0

    if resolved_data_dir is not None:
        child_env, resolved_data_dir, settings_module = resolve_runtime_environment(
            repo_root=repo_root,
            demo_dir=demo_dir,
            data_dir=args.data_dir,
            create_dirs=True,
        )

    if not args.no_migrate:
        print('Applying database migrations (migrate --noinput)...')
        mig = subprocess.run(
            [sys.executable, str(manage_script), 'migrate', '--noinput'],
            env=child_env,
            cwd=str(demo_dir),
            check=False,
        )
        if mig.returncode != 0:
            print(
                f'ERROR: Database migration failed with exit code {mig.returncode}. '
                'Fix the error above or pass --no-migrate to skip.',
                file=sys.stderr,
            )
            return mig.returncode

    maybe_prompt_superuser(
        manage_script,
        env=child_env,
        cwd=demo_dir,
        no_admin_prompt=args.no_admin_prompt,
        data_dir=resolved_data_dir,
        settings_module=settings_module,
    )

    print(f'Starting local assistant server on http://{probe_host}:{args.port}/ ...')
    proc = subprocess.Popen(
        [sys.executable, str(manage_script), 'runserver', f'{args.host}:{args.port}', '--noreload'],
        env=child_env,
        cwd=str(demo_dir),
    )
    try:
        if wait_for_server(probe_host, args.port, timeout_seconds=15.0):
            print(f'Assistant ready: {url}')
            if not args.no_browser:
                webbrowser.open(url)
        else:
            print(
                f'Warning: server did not respond on {probe_host}:{args.port} within 15s.',
                file=sys.stderr,
            )
        print('Press Ctrl+C or close this window to stop the setup assistant.')
        return proc.wait()
    except KeyboardInterrupt:
        print('\nStopping MarketBase Setup Assistant...')
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        return 0


if __name__ == '__main__':
    raise SystemExit(main())
