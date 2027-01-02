"""Zero-Node OpenSpec 1.x SDD + TDD affected-module verification CLI (stdlib-only)."""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

_REQ_HEADER_RE = re.compile(r'^###\s+Requirement:\s+(.+?)\s*$')
_SCENARIO_HEADER_RE = re.compile(r'^####\s+Scenario:\s+(.+?)\s*$')
_ANY_H2_H3_RE = re.compile(r'^#{1,3}\s+')
_WHEN_RE = re.compile(r'^-\s+\*\*WHEN\*\*\s+.+')
_THEN_RE = re.compile(r'^-\s+\*\*THEN\*\*\s+.+')


def validate_config_yaml(path: Path) -> list[str]:
    """Validate minimal OpenSpec 1.x config.yaml structure without PyYAML."""
    errors: list[str] = []
    if not path.is_file():
        return [f'Missing OpenSpec config file: {path}']
    text = path.read_text(encoding='utf-8')
    lines = text.splitlines()
    has_schema = any(re.match(r'^\s*schema:\s*spec-driven\s*$', ln) for ln in lines)
    if not has_schema:
        errors.append(f'{path}: must declare "schema: spec-driven"')

    context_idx = None
    for idx, ln in enumerate(lines):
        if re.match(r'^context:\s*(\|.*|>.*|\S.+)?$', ln):
            context_idx = idx
            break
    if context_idx is None:
        errors.append(f'{path}: missing top-level "context:" block')
    else:
        first_line = lines[context_idx].split(':', 1)[1].strip()
        if first_line in ('', '|', '|-', '>', '>-'):
            body = []
            for ln in lines[context_idx + 1 :]:
                if ln and not ln[0].isspace():
                    break
                if ln.strip():
                    body.append(ln.strip())
            if not body:
                errors.append(f'{path}: "context:" block must not be empty')
    return errors


def validate_spec_markdown(path: Path) -> list[str]:
    """Validate OpenSpec 1.x Requirement / Scenario / WHEN / THEN syntax."""
    errors: list[str] = []
    if not path.is_file():
        return [f'Missing spec file: {path}']
    lines = path.read_text(encoding='utf-8').splitlines()

    requirements: list[dict[str, Any]] = []
    current_req: dict[str, Any] | None = None
    current_scn: dict[str, Any] | None = None

    for line_no, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        req_match = _REQ_HEADER_RE.match(stripped)
        if req_match:
            current_req = {
                'title': req_match.group(1),
                'line': line_no,
                'body': [],
                'scenarios': [],
            }
            requirements.append(current_req)
            current_scn = None
            continue

        scn_match = _SCENARIO_HEADER_RE.match(stripped)
        if scn_match:
            if current_req is None:
                errors.append(f'{path}:{line_no}: Scenario outside any Requirement block')
                continue
            current_scn = {
                'title': scn_match.group(1),
                'line': line_no,
                'has_when': False,
                'has_then': False,
            }
            current_req['scenarios'].append(current_scn)
            continue

        if _ANY_H2_H3_RE.match(stripped) and not stripped.startswith('### Requirement:'):
            current_req = None
            current_scn = None
            continue

        if current_scn is not None:
            if _WHEN_RE.match(stripped):
                current_scn['has_when'] = True
            elif _THEN_RE.match(stripped):
                current_scn['has_then'] = True
        elif current_req is not None and stripped and stripped != '---':
            current_req['body'].append(stripped)

    if not requirements:
        errors.append(f'{path}: must define at least one "### Requirement:" section')
        return errors

    for req in requirements:
        if not req['body']:
            errors.append(f"{path}:{req['line']}: Requirement '{req['title']}' has empty body")
        if not req['scenarios']:
            errors.append(f"{path}:{req['line']}: Requirement '{req['title']}' must have at least one '#### Scenario:'")
        for scn in req['scenarios']:
            if not scn['has_when']:
                errors.append(f"{path}:{scn['line']}: Scenario '{scn['title']}' missing '- **WHEN** ...'")
            if not scn['has_then']:
                errors.append(f"{path}:{scn['line']}: Scenario '{scn['title']}' missing '- **THEN** ...'")
    return errors


def load_spec_map(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding='utf-8'))


def _matches_any_glob(rel_path: str, patterns: list[str]) -> bool:
    for pat in patterns:
        if fnmatch.fnmatch(rel_path, pat):
            return True
        if pat.startswith('**/') and fnmatch.fnmatch(rel_path, pat[3:]):
            return True
        if pat.endswith('/**') and rel_path.startswith(pat[:-3]):
            return True
    return False


def collect_source_modules(repo_root: Path, spec_map: dict[str, Any]) -> list[str]:
    source_root = repo_root / spec_map['source_root']
    excludes = list(spec_map.get('exclude_globs') or [])
    if not source_root.is_dir():
        return []
    modules: list[str] = []
    for py_file in sorted(source_root.rglob('*.py')):
        rel = py_file.relative_to(repo_root).as_posix()
        rel_from_src = py_file.relative_to(source_root).as_posix()
        if _matches_any_glob(rel, excludes) or _matches_any_glob(rel_from_src, excludes):
            continue
        modules.append(rel)
    return modules


def collect_ast_inventory(repo_root: Path, module_paths: list[str]) -> dict[str, Any]:
    total_funcs = 0
    total_classes = 0
    total_methods = 0
    modules_detail: dict[str, dict[str, Any]] = {}
    for rel in module_paths:
        full = repo_root / rel
        if not full.is_file():
            continue
        tree = ast.parse(full.read_text(encoding='utf-8'), filename=rel)
        funcs = [
            node.name
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith('_')
        ]
        classes: dict[str, list[str]] = {}
        methods_count = 0
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and not node.name.startswith('_'):
                methods = [
                    m.name
                    for m in node.body
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and not m.name.startswith('_')
                ]
                classes[node.name] = methods
                methods_count += len(methods)
        total_funcs += len(funcs)
        total_classes += len(classes)
        total_methods += methods_count
        modules_detail[rel] = {'functions': funcs, 'classes': classes}
    return {
        'module_count': len(modules_detail),
        'public_function_count': total_funcs,
        'public_class_count': total_classes,
        'public_method_count': total_methods,
        'modules': modules_detail,
    }


def validate_repo_openspec(repo_root: Path, domains: list[str] | None = None) -> dict[str, Any]:
    """Validate config.yaml, spec-map.json, specs, deltas, module mapping, and test existence."""
    errors: list[str] = []
    config_path = repo_root / 'openspec' / 'config.yaml'
    map_path = repo_root / 'openspec' / 'spec-map.json'

    errors.extend(validate_config_yaml(config_path))
    if not map_path.is_file():
        errors.append(f'Missing spec-map.json: {map_path}')
        return {'ok': False, 'errors': errors, 'unmapped_modules': [], 'domains': [], 'inventory': {}}

    spec_map = load_spec_map(map_path)
    all_domains: dict[str, dict[str, Any]] = spec_map.get('domains') or {}
    if not all_domains:
        errors.append(f'{map_path}: no domains defined')

    selected = list(domains) if domains is not None else list(all_domains.keys())
    for dom in selected:
        if dom not in all_domains:
            errors.append(f'Unknown OpenSpec domain: {dom}')

    mapped_modules: dict[str, list[str]] = {}
    for dom_name, dom_cfg in all_domains.items():
        for dep in dom_cfg.get('depends_on') or []:
            if dep not in all_domains:
                errors.append(f"Domain '{dom_name}' depends_on unknown domain '{dep}'")
        for mod in dom_cfg.get('source_modules') or []:
            mapped_modules.setdefault(mod, []).append(dom_name)
            if not (repo_root / mod).is_file():
                errors.append(f"Domain '{dom_name}' maps missing source module: {mod}")
        if dom_name in selected:
            spec_rel = dom_cfg.get('spec') or ''
            if not spec_rel:
                errors.append(f"Domain '{dom_name}' missing 'spec' field")
            else:
                errors.extend(validate_spec_markdown(repo_root / spec_rel))
            test_files = dom_cfg.get('test_files') or []
            if not test_files:
                errors.append(f"Domain '{dom_name}' must list at least one test file")
            for tf in test_files:
                if not (repo_root / tf).is_file():
                    errors.append(f"Domain '{dom_name}' references missing test file: {tf}")

    for mod, owners in sorted(mapped_modules.items()):
        if len(owners) > 1:
            errors.append(f'Source module mapped to multiple domains ({owners}): {mod}')

    source_modules = collect_source_modules(repo_root, spec_map)
    unmapped = sorted(set(source_modules) - set(mapped_modules.keys()))
    for mod in unmapped:
        errors.append(f'Unmapped source module (add to openspec/spec-map.json): {mod}')

    # Validate delta specs inside openspec/changes/
    changes_dir = repo_root / 'openspec' / 'changes'
    validated_changes: list[str] = []
    if changes_dir.is_dir():
        for delta_spec in sorted(changes_dir.rglob('spec.md')):
            validated_changes.append(delta_spec.relative_to(repo_root).as_posix())
            errors.extend(validate_spec_markdown(delta_spec))

    inventory = collect_ast_inventory(repo_root, source_modules)
    return {
        'ok': not errors,
        'errors': errors,
        'unmapped_modules': unmapped,
        'domains': selected,
        'delta_specs': validated_changes,
        'source_module_count': len(source_modules),
        'mapped_module_count': len(mapped_modules),
        'inventory': inventory,
    }


def resolve_impacted_domains(spec_map: dict[str, Any], changed_files: list[str]) -> dict[str, Any]:
    """Resolve direct and transitive reverse-dependent OpenSpec domains for changed paths."""
    domains: dict[str, dict[str, Any]] = spec_map.get('domains') or {}
    normalized = [f.replace('\\', '/').lstrip('./') for f in changed_files if f.strip()]

    # Global OpenSpec config or map change affects all domains
    if any(f in ('openspec/config.yaml', 'openspec/spec-map.json') for f in normalized):
        all_names = sorted(domains.keys())
        specs = sorted({domains[d]['spec'] for d in all_names if domains[d].get('spec')})
        tests = sorted({tf for d in all_names for tf in (domains[d].get('test_files') or [])})
        return {
            'direct': all_names,
            'transitive': [],
            'all_domains': all_names,
            'specs': specs,
            'test_files': tests,
        }

    direct: set[str] = set()
    for f in normalized:
        for dom_name, dom_cfg in domains.items():
            if f == dom_cfg.get('spec') or f in (dom_cfg.get('source_modules') or []) or f in (dom_cfg.get('test_files') or []):
                direct.add(dom_name)

    reverse_deps: dict[str, set[str]] = {name: set() for name in domains}
    for name, cfg in domains.items():
        for dep in cfg.get('depends_on') or []:
            reverse_deps.setdefault(dep, set()).add(name)

    visited = set(direct)
    queue = list(direct)
    while queue:
        cur = queue.pop(0)
        for dependent in sorted(reverse_deps.get(cur, set())):
            if dependent not in visited:
                visited.add(dependent)
                queue.append(dependent)

    transitive = sorted(visited - direct)
    all_impacted = sorted(visited)
    specs = sorted({domains[d]['spec'] for d in all_impacted if domains[d].get('spec')})
    tests = sorted({tf for d in all_impacted for tf in (domains[d].get('test_files') or [])})
    return {
        'direct': sorted(direct),
        'transitive': transitive,
        'all_domains': all_impacted,
        'specs': specs,
        'test_files': tests,
    }


def get_git_changed_files(repo_root: Path, base: str | None = None) -> list[str]:
    """Collect changed files vs base (or HEAD) plus staged, unstaged, and untracked files."""
    files: set[str] = set()
    cmds = [
        ['git', 'diff', '--name-only', base] if base else ['git', 'diff', '--name-only', 'HEAD'],
        ['git', 'diff', '--cached', '--name-only'],
        ['git', 'ls-files', '--others', '--exclude-standard'],
    ]
    for cmd in cmds:
        res = subprocess.run(cmd, cwd=repo_root, capture_output=True, text=True)
        if res.returncode == 0:
            for ln in res.stdout.splitlines():
                val = ln.strip().replace('\\', '/')
                if val:
                    files.add(val)
    return sorted(files)


def run_pytest(
    repo_root: Path,
    test_files: list[str] | None,
    *,
    basetemp: str | None = None,
    cache_dir: str | None = None,
) -> int:
    cmd = [sys.executable, '-m', 'pytest', '-m', 'not integration', '-v']
    effective_basetemp = basetemp or os.getenv('SDD_PYTEST_BASETEMP')
    effective_cache = cache_dir or os.getenv('SDD_PYTEST_CACHE_DIR')
    if effective_basetemp:
        cmd.extend(['--basetemp', effective_basetemp])
    if effective_cache:
        cmd.extend(['-o', f'cache_dir={effective_cache}'])
    if test_files is not None:
        cmd.extend(test_files)
    print('Running:', ' '.join(cmd))
    return subprocess.run(cmd, cwd=repo_root).returncode


def _print_validation_report(report: dict[str, Any]) -> None:
    inv = report.get('inventory') or {}
    print(
        f"OpenSpec validation: {'OK' if report['ok'] else 'FAILED'} | "
        f"domains={len(report.get('domains') or [])} | "
        f"modules={report.get('mapped_module_count', 0)}/{report.get('source_module_count', 0)} | "
        f"public_funcs={inv.get('public_function_count', 0)} | "
        f"public_classes={inv.get('public_class_count', 0)} | "
        f"public_methods={inv.get('public_method_count', 0)} | "
        f"delta_specs={len(report.get('delta_specs') or [])}"
    )
    for err in report.get('errors') or []:
        print(f'  ERROR: {err}')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Zero-Node OpenSpec 1.x SDD + TDD verifier')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--validate-specs', action='store_true', help='Validate OpenSpec files and module mapping')
    mode.add_argument('--changed', action='store_true', help='Validate and test only impacted OpenSpec domains')
    mode.add_argument('--spec', metavar='DOMAIN', help='Validate and test a single OpenSpec domain')
    mode.add_argument('--all', action='store_true', help='Validate all specs, print AST summary, run full test suite')
    parser.add_argument('--base', default=None, help='Git base ref for --changed (e.g. origin/main)')
    parser.add_argument('--changed-files', nargs='*', default=None, help='Explicit changed file paths (overrides git)')
    parser.add_argument('--no-pytest', action='store_true', help='Skip pytest execution')
    parser.add_argument('--basetemp', default=None, help='Optional pytest --basetemp directory')
    parser.add_argument('--cache-dir', default=None, help='Optional pytest -o cache_dir directory')
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parents[1]
    if args.validate_specs:
        report = validate_repo_openspec(repo_root)
        _print_validation_report(report)
        return 0 if report['ok'] else 1

    if args.spec:
        report = validate_repo_openspec(repo_root, domains=[args.spec])
        _print_validation_report(report)
        if not report['ok']:
            return 1
        spec_map = load_spec_map(repo_root / 'openspec' / 'spec-map.json')
        tests = spec_map['domains'][args.spec]['test_files']
        return 0 if args.no_pytest else run_pytest(repo_root, tests, basetemp=args.basetemp, cache_dir=args.cache_dir)

    if args.changed:
        changed = args.changed_files if args.changed_files is not None else get_git_changed_files(repo_root, args.base)
        spec_map = load_spec_map(repo_root / 'openspec' / 'spec-map.json')
        impact = resolve_impacted_domains(spec_map, changed)
        print(f'Changed files ({len(changed)}):')
        for f in changed[:40]:
            print(f'  - {f}')
        if len(changed) > 40:
            print(f'  ... (+{len(changed) - 40} more)')
        print(f"Direct domains:     {impact['direct']}")
        print(f"Transitive domains: {impact['transitive']}")
        print(f"Validated specs:    {impact['specs']}")
        print(f"Targeted tests:     {impact['test_files']}")
        if not impact['all_domains']:
            print('No OpenSpec domains impacted by changed files.')
            return 0
        report = validate_repo_openspec(repo_root, domains=impact['all_domains'])
        _print_validation_report(report)
        if not report['ok']:
            return 1
        return 0 if args.no_pytest else run_pytest(repo_root, impact['test_files'], basetemp=args.basetemp, cache_dir=args.cache_dir)

    # --all
    report = validate_repo_openspec(repo_root)
    _print_validation_report(report)
    if not report['ok']:
        return 1
    return 0 if args.no_pytest else run_pytest(repo_root, None, basetemp=args.basetemp, cache_dir=args.cache_dir)


if __name__ == '__main__':
    raise SystemExit(main())
