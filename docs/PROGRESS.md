# Progresso do Projeto — Clinic Scheduler

Este arquivo registra a execução fase a fase de acordo com `docs/SPEC.md` §14.

---

## Fase 1 — Arquitetura e Decisões

- **Status:** Concluída (especificação consolidada em `docs/SPEC.md` §2–§5).

---

## Fase 2 — Fundação, Banco e Migrations

- **Status:** Concluída (todos os critérios de aceite, testes, lint, tipagem e auditoria de dependências aprovados).
- **Branch:** `phase-2/foundation-db-migrations`
- **Skills aplicadas:** `concise-planning`, `threat-modeling-expert`, `postgres-best-practices`, `sql-pro`, `secrets-management`, `dependency-management-deps-audit`, `systematic-debugging`, `lint-and-validate`, `git-pushing`.

### Checklist de Entregáveis (Fase 2)
- [x] Inicialização do repositório Git (`.gitignore`, `.gitattributes` com LF, branch `phase-2/foundation-db-migrations`)
- [x] Threat modeling da fundação multi-tenant e registro em `docs/DECISIONS.md` (ADRs 001–008)
- [x] Estrutura do monorepo (§6), `docker-compose.yml`, `docker-compose.override.yml`, Dockerfiles (`backend/Dockerfile`, `frontend/Dockerfile`), `.env.example`, `docker/postgres/init/00-roles.sh`, `docker/caddy/Caddyfile`, `README.md`
- [x] Dependências fixadas e auditadas (`backend/requirements.txt`, `backend/requirements-dev.txt` via `pip-compile`, `frontend/package-lock.json` via `npm`)
- [x] `config/settings.py` (fail-closed em `staging`/`production`), `core/logging.py` (`structlog` JSON sem PII/credenciais), `core/errors.py` (RFC 7807 `problem+json` + SQLSTATE helper), `core/crypto.py` (AES-256-GCM + keyring para rotação), middlewares (`RequestIdMiddleware`, `SecurityHeadersMiddleware`, `AccessLogMiddleware`)
- [x] Models SQLAlchemy 2.0 das 22 tabelas do §5 (`backend/app/models/`), `database/base.py`, `database/types.py` (`EncryptedBytes`, `CIText`), `database/redis.py`, `database/session.py` (`tenant_sessionmaker` + `platform_sessionmaker`)
- [x] Migration Alembic inicial (`backend/alembic/versions/0001_initial_schema.py`) reproduzindo §5.2 integralmente (extensões, 22 tabelas, 2 constraints `EXCLUDE USING gist`, triggers `forbid_mutation`, `resolve_clinic_slug`, `ENABLE/FORCE ROW LEVEL SECURITY`, grants e `REVOKE ALL ON refresh_tokens FROM app_user`)
- [x] Endpoints `/health/live`, `/health/ready`, `/api/v1/health/*`, `/metrics`, entrypoint/healthcheck do worker ARQ (`app/workers/run.py`, `app/workers/healthcheck.py`) e scaffold standalone do frontend (`frontend/src/app/api/health/route.ts`)
- [x] Suíte de testes da Fase 2 (`backend/tests/unit/` e `backend/tests/integration/test_phase2_db_foundation.py`)

### Correções via `systematic-debugging` durante o aceite
1. `migrate`: `asyncpg` rejeitou múltiplos comandos SQL em uma mesma chamada `op.execute(...)`; migration `0001_initial_schema.py` refatorada para uma instrução por `op.execute(...)` com teste de regressão AST (`test_migration_single_statement.py`).
2. `frontend`: `HEALTHCHECK` com `wget http://localhost:3000/api/health` falhava com `Connection refused` porque o Next.js standalone escuta em IPv4 `0.0.0.0:3000` enquanto o BusyBox `wget` tentava `::1`; alterado para `http://127.0.0.1:3000/api/health`.
3. `ruff` / `mypy`: ajustado `known-first-party` em `pyproject.toml`, extraído `create_redis_client` em `app/database/redis.py` e tipado `WorkerSettings.functions` em `app/workers/run.py`.
4. `test_settings.py`: isoladas variáveis injetadas pelo Compose (`monkeypatch.delenv` + `_env_file=None`) para não contaminar cenários unitários de produção.
5. `pip-audit` / `npm audit`: atualizado `cryptography` para `51.0.1` e `next` para `16.5.1` (`eslint-config-next@16.5.1`), zerando vulnerabilidades conhecidas.

### Verificações Executadas após as últimas alterações de código

| Verificação | Resultado | Resumo |
|---|---|---|
| `docker compose down -v; docker compose up -d --build` | Passou (exit 0) | Build completo e subida limpa; `migrate` encerrou com `Exited (0)` |
| `docker compose ps -a` | Passou (exit 0) | `db`, `redis`, `api`, `worker`, `frontend` = `(healthy)`; `migrate` = `Exited (0)` |
| `curl.exe -fsS http://localhost:8000/health/live` | Passou (200) | `{"status":"ok"}` |
| `curl.exe -fsS http://localhost:8000/health/ready` | Passou (200) | `{"status":"ok","checks":{"database":"ok","redis":"ok"}}` |
| `curl.exe -fsS http://localhost:3000/api/health` | Passou (200) | `{"status":"ok","service":"frontend"}` |
| `psql` (`\d+ appointments`, `pg_roles`, `relforcerowsecurity`) | Passou (exit 0) | 2 constraints `EXCLUDE USING gist`; `app_platform (f, t)` / `app_user (f, f)`; 19 tabelas com `relrowsecurity=t` e `relforcerowsecurity=t` |
| `ruff check .` | Passou (exit 0) | `All checks passed!` |
| `mypy app` | Passou (exit 0) | `Success: no issues found in 37 source files` |
| `RUN_INTEGRATION_TESTS=1 pytest -v` | Passou (exit 0) | `31 passed` (29 unitários + 2 integração contra Postgres/Redis reais) |
| `pip-audit` | Passou (exit 0) | `No known vulnerabilities found` |
| `npm run lint && npm run typecheck && npm run build && npm audit` | Passou (exit 0) | ESLint, TypeScript (`tsc --noEmit`), build Next.js 16.5.1 e `found 0 vulnerabilities` |
