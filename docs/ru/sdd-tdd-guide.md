# Руководство по SDD (OpenSpec 1.x) и TDD в `marketbase`

> 🌐 **Языки:** [English](../sdd-tdd-guide.md) | **Русский**

> **Дата:** `2027-01-01`  
> **Инструменты:** OpenSpec `1.x` (`openspec/config.yaml`, `openspec/specs/*/spec.md`, `openspec/spec-map.json`), автономный Python-верификатор `scripts/verify_sdd_tdd.py` (работает без Node.js), `pytest` и `ruff`.

---

## 1. Архитектура SDD + TDD

В репозитории используется **разработка на основе спецификаций (SDD, OpenSpec 1.x)** в связке с **разработкой через тестирование (TDD, `pytest`)**:

- `openspec/config.yaml` — контекст проекта, схема `spec-driven`, налоговые (2027 НПД/54-ФЗ/НДС 22%) и безопасностные инварианты (152-ФЗ, HMAC `initData`, `access_token`), а также правила для `proposal`, `specs`, `design`, `tasks`.
- `openspec/specs/<domain>/spec.md` — канонические спецификации поведения (8 доменов):
  1. `core-tax`
  2. `delivery`
  3. `payments`
  4. `messengers`
  5. `notifications`
  6. `django-app`
  7. `admin-database-tools`
  8. `compat-shims`
- `openspec/changes/<change-id>/` — предлагаемые изменения (`proposal.md`, `design.md`, `tasks.md`, дельта-спецификации `specs/<domain>/spec.md`).
- `openspec/spec-map.json` — реестр всех `.py`-модулей под `src/` (100% покрытие без неразмеченных модулей), граф зависимостей `depends_on`, привязка к `test_files` и маркерам `spec_*`.
- `scripts/verify_sdd_tdd.py` — автономная CLI-проверка без Node.js (только stdlib + `pytest`).

### Синтаксис OpenSpec 1.x

Каждая спецификация `spec.md` обязана содержать:
- хотя бы один блок `### Requirement: <Название>` с нормативным описанием (`MUST` / `SHALL` / `SHOULD`);
- хотя бы один блок `#### Scenario: <Название>` внутри каждого требования;
- строки `- **WHEN** ...` и `- **THEN** ...` (допустимы также `- **GIVEN** ...` и `- **AND** ...`).

---

## 2. Локальные команды проверки (без Node.js)

```powershell
# Полная валидация OpenSpec + проверка 100% привязки модулей (без запуска pytest)
python scripts/verify_sdd_tdd.py --validate-specs

# Проверить и протестировать ТОЛЬКО затронутые домены (с учётом обратных зависимостей depends_on)
python scripts/verify_sdd_tdd.py --changed --base origin/main

# Проверить и протестировать один конкретный домен
python scripts/verify_sdd_tdd.py --spec payments

# Полная проверка OpenSpec + AST-инвентаризация + весь набор автономных тестов pytest
python scripts/verify_sdd_tdd.py --all
```

Если на Windows системный каталог `pytest-current` заблокирован, передайте локальные папки:

```powershell
python scripts/verify_sdd_tdd.py --all --basetemp .tmp_pytest --cache-dir .tmp_pytest_cache
```

### Официальный CLI OpenSpec 1.x (когда доступен Node.js)

```bash
npx @fission-ai/openspec@latest validate --all
```

---

## 3. Как добавить новый модуль, спецификацию и тест без дрейфа

1. Создайте или обновите дельту в `openspec/changes/<change-id>/` (или основной `openspec/specs/<domain>/spec.md`).
2. Добавьте путь нового `.py`-модуля в `openspec/spec-map.json` (поле `source_modules` нужного домена). Если модуль не добавить, `verify_sdd_tdd.py` завершится ошибкой `Unmapped source module`.
3. Напишите быстрые автономные модульные тесты в `tests/unit/` (базовые позитивные, граничные и ошибочные сценарии) с маркером `pytest.mark.spec_<domain>`.
4. Запустите:
   ```powershell
   python scripts/verify_sdd_tdd.py --changed --base origin/main
   python -m ruff check --select E,F --ignore E501 <изменённые файлы>
   ```

---

## 4. Готовый шаблон GitHub Actions CI (для ручного добавления)

Файл **не** добавляется автоматически в `.github/workflows/` (чтобы не требовать область доступа SSH `workflow`). При необходимости скопируйте этот шаблон в `.github/workflows/sdd-tdd.yml`:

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
