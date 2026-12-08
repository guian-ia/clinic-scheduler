# Progresso do Projeto — Clinic Scheduler

Este arquivo registra a execução fase a fase de acordo com `docs/SPEC.md` §14.

---

## Fase 1 — Arquitetura e Decisões

- **Status:** Concluída (especificação consolidada em `docs/SPEC.md` §2–§5).

---

## Fase 2 — Fundação, Banco e Migrations

- **Status:** Implementação concluída — **aguardando validação em runtime (Docker + instalação de dependências)** antes de avançar para a Fase 3.
- **Branch:** `phase-2/foundation-db-migrations`
- **Skills aplicadas:** `concise-planning`, `threat-modeling-expert`, `postgres-best-practices`, `sql-pro`, `secrets-management`, `dependency-management-deps-audit`, `lint-and-validate`, `git-pushing`.

### Checklist de Entregáveis (Fase 2)
- [x] Inicialização do repositório Git (`.gitignore`, `.gitattributes` com LF, branch `phase-2/foundation-db-migrations`)
- [x] Threat modeling da fundação multi-tenant e registro em `docs/DECISIONS.md` (ADRs 001–007)
- [x] Estrutura do monorepo (§6), `docker-compose.yml`, `docker-compose.override.yml`, Dockerfiles (`backend/Dockerfile`, `frontend/Dockerfile`), `.env.example`, `docker/postgres/init/00-roles.sh`, `docker/caddy/Caddyfile`, `README.md`
- [x] Manifestos de dependências (`backend/requirements.in`, `backend/requirements-dev.in`, `backend/requirements.txt`, `backend/requirements-dev.txt`, `backend/pyproject.toml`, `frontend/package.json`) — *pinning transitivo (`pip-compile` / `package-lock.json`) pendente de ambiente com acesso a PyPI/npm*
- [x] `config/settings.py` (fail-closed em `staging`/`production`), `core/logging.py` (`structlog` JSON sem PII/credenciais), `core/errors.py` (RFC 7807 `problem+json` + SQLSTATE helper), `core/crypto.py` (AES-256-GCM + keyring para rotação), middlewares (`RequestIdMiddleware`, `SecurityHeadersMiddleware`, `AccessLogMiddleware`)
- [x] Models SQLAlchemy 2.0 das 22 tabelas do §5 (`backend/app/models/`), `database/base.py`, `database/types.py` (`EncryptedBytes`, `CIText`), `database/session.py` (`tenant_sessionmaker` + `platform_sessionmaker`)
- [x] Migration Alembic inicial (`backend/alembic/versions/0001_initial_schema.py`) reproduzindo §5.2 integralmente (extensões, 22 tabelas, 2 constraints `EXCLUDE USING gist`, triggers `forbid_mutation`, `resolve_clinic_slug`, `ENABLE/FORCE ROW LEVEL SECURITY`, grants e `REVOKE ALL ON refresh_tokens FROM app_user`)
- [x] Endpoints `/health/live`, `/health/ready`, `/api/v1/health/*`, `/metrics`, entrypoint/healthcheck do worker ARQ (`app/workers/run.py`, `app/workers/healthcheck.py`) e scaffold standalone do frontend (`frontend/src/app/api/health/route.ts`)
- [x] Suíte de testes da Fase 2 (`backend/tests/unit/` e `backend/tests/integration/test_phase2_db_foundation.py`)

### Verificações Executadas na Fase 2

| Verificação | Resultado | Observação |
|---|---|---|
| `python -m compileall -q backend\app backend\alembic backend\tests` | Passou (exit 0) | Todos os módulos Python compilam sem erro de sintaxe após as últimas edições |
| Verificação AST/paridade (`backend/app` + `0001_initial_schema.py` + `00-roles.sh`) | Passou (`STATIC_PARITY_OK`) | 22/22 tabelas em `0001_initial_schema.py` e nos models ORM; zero `assert` em `app/`; 100% das funções em `app/` tipadas; LF puro em `00-roles.sh`; zero `TODO`/`FIXME` |
| `python -m pytest backend/tests/unit` | Não concluído (exit 1) | `ModuleNotFoundError: No module named 'pydantic_settings'` no Python global; instalação de dependências em venv foi bloqueada offline/por permissão no host |
| `ruff` / `mypy --strict` / `pip-audit` | Não executados | Ferramentas não instaladas no Python global atual |
| `npm run lint` / `npm run typecheck` / `npm audit` | Não executados | `frontend/node_modules` e `package-lock.json` ainda não instalados |
| `docker compose up -d --build` e aceite SQL (§14) | Não executados | Daemon do Docker Desktop inativo no host (`//./pipe/dockerDesktopLinuxEngine` indisponível) |

### Comandos Pendentes para Aceite Completo da Fase 2
1. Iniciar o Docker Desktop no host.
2. Executar o aceite da Fase 2:
```bash
cp .env.example .env
docker compose up -d --build
docker compose ps
curl -fsS http://localhost:8000/health/ready
docker compose exec db psql -U clinic_owner -d clinic -c "\d+ appointments"
docker compose exec db psql -U clinic_owner -d clinic -c "SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname LIKE 'app_%'"
docker compose exec -e RUN_INTEGRATION_TESTS=1 api pytest -q
```
3. Instalar dependências dev/frontend e rodar `ruff check .`, `mypy app`, `pip-audit`, `npm run lint`, `npm run typecheck`, `npm audit` e gerar `package-lock.json` / lockfile exato.
