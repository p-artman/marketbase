"""Conformance tests for OpenSpec 1.x specs and scripts/verify_sdd_tdd.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / 'scripts') not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / 'scripts'))

import verify_sdd_tdd as verifier  # noqa: E402


def test_real_marketbase_openspec_passes_100_percent():
    report = verifier.validate_repo_openspec(REPO_ROOT)
    assert report['ok'] is True, report['errors']
    assert report['unmapped_modules'] == []
    assert report['mapped_module_count'] == report['source_module_count']
    assert report['inventory']['public_function_count'] > 0


def test_validator_rejects_malformed_config_and_spec(tmp_path):
    bad_cfg = tmp_path / 'config.yaml'
    bad_cfg.write_text('schema: wrong\n', encoding='utf-8')
    errs = verifier.validate_config_yaml(bad_cfg)
    assert any('spec-driven' in e for e in errs)
    assert any('context' in e for e in errs)

    bad_spec = tmp_path / 'spec.md'
    bad_spec.write_text(
        '### Requirement: Broken\nNeeds behavior.\n#### Scenario: Missing clauses\n- **GIVEN** x\n',
        encoding='utf-8',
    )
    spec_errs = verifier.validate_spec_markdown(bad_spec)
    assert any('WHEN' in e for e in spec_errs)
    assert any('THEN' in e for e in spec_errs)


def test_validator_detects_unmapped_module_and_resolves_transitive_dependents(tmp_path):
    (tmp_path / 'src' / 'pkg').mkdir(parents=True)
    (tmp_path / 'src' / 'pkg' / 'core.py').write_text('def f(): pass\n', encoding='utf-8')
    (tmp_path / 'src' / 'pkg' / 'unmapped.py').write_text('def g(): pass\n', encoding='utf-8')
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'test_a.py').write_text('def test_ok(): pass\n', encoding='utf-8')
    (tmp_path / 'openspec' / 'specs' / 'core').mkdir(parents=True)
    (tmp_path / 'openspec' / 'specs' / 'app').mkdir(parents=True)
    (tmp_path / 'openspec' / 'config.yaml').write_text('schema: spec-driven\ncontext: |\n  demo\n', encoding='utf-8')
    valid_spec = '### Requirement: R\nText.\n#### Scenario: S\n- **WHEN** a\n- **THEN** b\n'
    (tmp_path / 'openspec' / 'specs' / 'core' / 'spec.md').write_text(valid_spec, encoding='utf-8')
    (tmp_path / 'openspec' / 'specs' / 'app' / 'spec.md').write_text(valid_spec, encoding='utf-8')
    spec_map = {
        'source_root': 'src',
        'exclude_globs': [],
        'domains': {
            'core': {'spec': 'openspec/specs/core/spec.md', 'depends_on': [], 'source_modules': ['src/pkg/core.py'], 'test_files': ['tests/test_a.py']},
            'app': {'spec': 'openspec/specs/app/spec.md', 'depends_on': ['core'], 'source_modules': [], 'test_files': ['tests/test_a.py']},
        },
    }
    (tmp_path / 'openspec' / 'spec-map.json').write_text(json.dumps(spec_map), encoding='utf-8')

    report = verifier.validate_repo_openspec(tmp_path)
    assert report['ok'] is False
    assert report['unmapped_modules'] == ['src/pkg/unmapped.py']

    impact = verifier.resolve_impacted_domains(spec_map, ['src/pkg/core.py'])
    assert impact['direct'] == ['core']
    assert impact['transitive'] == ['app']
    assert impact['all_domains'] == ['app', 'core']
