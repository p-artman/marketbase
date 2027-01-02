#!/usr/bin/env python3
"""Root launcher for the MarketBase Deploy & DB Setup Assistant (demo_shop)."""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from typing import Optional

_PAGE_PATHS: dict[str, str] = {
    'service-setup': '/admin/service-setup/',
    'database-tools': '/admin/database-tools/',
    'admin': '/admin/',
}


def project_paths() -> tuple[Path, Path]:
    repo_root = Path(__file__).resolve().parent
    demo_dir = repo_root / 'examples' / 'demo_shop'
    return repo_root, demo_dir


def build_assistant_url(host: str, port: int, page: str = 'service-setup') -> str:
    """Return the local HTTP URL for the selected superuser admin assistant page."""
    clean_host = (host or '127.0.0.1').strip() or '127.0.0.1'
    route = _PAGE_PATHS.get(page, _PAGE_PATHS['service-setup'])
    return f'http://{clean_host}:{int(port)}{route}'


def is_port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    """Return True when a TCP server is already accepting connections on host:port."""
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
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


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    default_port = int(os.getenv('SETUP_ASSISTANT_PORT', '8092'))
    parser = argparse.ArgumentParser(
        description='Launch the MarketBase Deploy & DB Setup Assistant (demo_shop).'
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
        default='service-setup',
        help='Initial admin page to open (default: service-setup)',
    )
    parser.add_argument(
        '--no-browser',
        action='store_true',
        help='Do not open the browser automatically',
    )
    parser.add_argument(
        '--auto-migrate',
        action='store_true',
        help='Run Django migrations before starting the server',
    )
    parser.add_argument(
        '--check-only',
        action='store_true',
        help='Validate paths/environment and print the target URL without launching',
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    repo_root, demo_dir = project_paths()
    manage_script = demo_dir / 'manage.py'
    src_dir = repo_root / 'src'
    url = build_assistant_url(args.host, args.port, args.page)

    if not manage_script.is_file():
        print(f'ERROR: manage.py not found at {manage_script}', file=sys.stderr)
        return 1

    print('MarketBase Setup Assistant (demo_shop)')
    print(f'  Repo root:    {repo_root}')
    print(f'  Demo dir:     {demo_dir}')
    print(f'  Target URL:   {url}')

    if args.check_only:
        print('Check OK (dry run, server not started).')
        return 0

    if is_port_open(args.host, args.port):
        print(f'Server is already listening on {args.host}:{args.port}.')
        if not args.no_browser:
            webbrowser.open(url)
        return 0

    child_env = os.environ.copy()
    existing_pp = child_env.get('PYTHONPATH', '')
    parts = [str(src_dir), str(demo_dir)] + ([existing_pp] if existing_pp else [])
    child_env['PYTHONPATH'] = os.pathsep.join(parts)

    if args.auto_migrate:
        print('Applying migrations...')
        mig = subprocess.run(
            [sys.executable, str(manage_script), 'migrate', '--noinput'],
            env=child_env,
            cwd=str(demo_dir),
            check=False,
        )
        if mig.returncode != 0:
            return mig.returncode

    print(f'Starting local assistant server on http://{args.host}:{args.port}/ ...')
    proc = subprocess.Popen(
        [sys.executable, str(manage_script), 'runserver', f'{args.host}:{args.port}', '--noreload'],
        env=child_env,
        cwd=str(demo_dir),
    )
    try:
        if wait_for_server(args.host, args.port, timeout_seconds=15.0):
            print(f'Assistant ready: {url}')
            if not args.no_browser:
                webbrowser.open(url)
        else:
            print(
                f'Warning: server did not respond on {args.host}:{args.port} within 15s.',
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
