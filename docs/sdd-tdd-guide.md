# Guide to SDD (OpenSpec 1.x) and TDD in `marketbase`

> 🌐 **Languages:** **English** | [Русский](ru/sdd-tdd-guide.md)

> **Date:** `2027-01-01`  
> **Tooling:** OpenSpec `1.x` (`openspec/config.yaml`, `openspec/specs/*/spec.md`, `openspec/spec-map.json`), standalone Python verifier `scripts/verify_sdd_tdd.py` (works without Node.js), `pytest`, and `ruff`.

---

## 1. SDD + TDD Architecture

The repository uses **Spec-Driven Development (OpenSpec 1.x)** paired with **Test-Driven Development (`pytest`)**:

- `openspec/config.yaml` — project context, the `spec-driven` schema, tax invariants (2027 NPD / 54-FZ / 22% VAT), security invariants (152-FZ, HMAC `initData`, `access_token`), and rules for `proposal`, `specs`, `design`, and `tasks`.
- `openspec/specs/<domain>/spec.md` — canonical behavioral specifications (8 domains):
  1. `core-tax`
  2. `delivery`
  3. `payments`
  4. `messengers`
  5. `notifications`
  6. `django-app`
  7. `admin-database-tools`
  8. `compat-shims`
- `openspec/changes/<change-id>/` — proposed changes (`proposal.md`, `design.md`, `tasks.md`, and delta specifications in `specs/<domain>/spec.md`).
- `openspec/spec-map.json` — registry of all `.py` modules under `src/` (100% coverage with no unmapped modules), the `depends_on` dependency graph, and mappings to `test_files` and `spec_*` markers.
- `scripts/verify_sdd_tdd.py` — zero-Node CLI verification tool (stdlib + `pytest` only).

### OpenSpec 1.x Syntax

Every `spec.md` specification must contain:
- at least one `### Requirement: <Title>` block with a normative description (`MUST` / `SHALL` / `SHOULD`);
- at least one `#### Scenario: <Title>` block inside each requirement;
- `- **WHEN** ...` and `- **THEN** ...` lines (`- **GIVEN** ...` and `- **AND** ...` are also allowed).

---

## 2. Local Verification Commands (Without Node.js)

```powershell
# Full OpenSpec validation + 100% module mapping check (without running pytest)
python scripts/verify_sdd_tdd.py --validate-specs

# Validate and test ONLY affected domains (including reverse depends_on dependents)
python scripts/verify_sdd_tdd.py --changed --base origin/main

# Validate and test one specific domain
python scripts/verify_sdd_tdd.py --spec payments

# Full OpenSpec validation + AST inventory + complete offline pytest suite
python scripts/verify_sdd_tdd.py --all
```

If the system `pytest-current` directory is locked on Windows, pass local directories:

```powershell
python scripts/verify_sdd_tdd.py --all --basetemp .tmp_pytest --cache-dir .tmp_pytest_cache
```

### Official OpenSpec 1.x CLI (When Node.js Is Available)

```bash
npx @fission-ai/openspec@latest validate --all
```

---

## 3. How to Add a New Module, Spec, and Test Without Drift

1. Create or update a delta in `openspec/changes/<change-id>/` (or directly in the canonical `openspec/specs/<domain>/spec.md`).
2. Add the new `.py` module path to `openspec/spec-map.json` (in the `source_modules` field of the corresponding domain). If the module is omitted, `verify_sdd_tdd.py` fails with `Unmapped source module`.
3. Write fast offline unit tests in `tests/unit/` (happy-path plus boundary and error scenarios) marked with `pytest.mark.spec_<domain>`.
4. Run:
   ```powershell
   python scripts/verify_sdd_tdd.py --changed --base origin/main
   python -m ruff check --select E,F --ignore E501 <changed files>
   ```

---

## 4. Ready-to-Use GitHub Actions CI Template (Manual Setup)

This file is **not** added automatically under `.github/workflows/` (to avoid requiring the `workflow` SSH scope). If needed, copy this template to `.github/workflows/sdd-tdd.yml`:

```yaml
name: SDD & TDD Checks

on:
  pull_request:
    branches: [main]
  push:
    branches: [main]

jobs:
  verify:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: actions/setup-python@v5
        with:
          python-version: '3.12'
      - name: Install dependencies
        run: |
          python -m pip install --upgrade pip
          pip install -e . pytest pytest-django ruff
      - name: Validate OpenSpec 1.x & run unit tests
        run: python scripts/verify_sdd_tdd.py --all
      - name: Django system & migration checks
        run: |
          python examples/demo_shop/manage.py check
          python examples/demo_shop/manage.py makemigrations --check --dry-run
      - name: Ruff lint
        run: ruff check --select E,F --ignore E501 src tests scripts
```
