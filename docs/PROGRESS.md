# Progresso do Projeto — Clinic Scheduler

Este arquivo registra a execução fase a fase de acordo com `docs/SPEC.md` §14.

---

## Fase 1 — Arquitetura e Decisões

- **Status:** Concluída (especificação consolidada em `docs/SPEC.md` §2–§5).

---

## Fase 2 — Fundação, Banco e Migrations (+ Ajustes de Fechamento)

- **Status:** Concluída.
- **Branch base:** `phase-2/foundation-db-migrations`
- **Ajustes finais aplicados na branch `phase-3a/auth-tenancy-rbac`:**
  - Migration `0002_grants_and_slug_resolver` (`REVOKE ALL ON refresh_tokens, payment_webhook_events FROM app_user;`, criação do papel `clinic_resolver` `NOLOGIN NOSUPERUSER BYPASSRLS` como owner de `resolve_clinic_slug(citext)`).
  - Expansão de `test_rls_isolation_encryption_immutability_and_exclusion` cobrindo `patients` e `appointments` sem GUC (0 linhas), `INSERT` cross-tenant bloqueado, isolamento entre clínicas A/B, `UPDATE` e `DELETE` em `audit_logs` bloqueados, `EXCLUDE` (`23P01`) para profissional e sala, e teste dedicado `test_resolve_clinic_slug_with_non_superuser_owner`.
  - Registro do ADR-009 (`clinic_resolver`) e ADR-010 (diretrizes Next.js 16 para Fase 4) em `docs/DECISIONS.md`.

---

## Fase 3 — Backend: Bloco 3A (Autenticação, Tenancy e RBAC)

- **Status:** Concluído — aguardando autorização para iniciar o Bloco 3B.
- **Branch:** `phase-3a/auth-tenancy-rbac` (hardening concluído em `phase-3a/hardening-security`)

### Bloco 3A.1 — Hardening de Segurança
- **Status:** Concluído em `phase-3a/hardening-security` — aguardando autorização para iniciar o Bloco 3B.
- **Achados corrigidos:**
  - **F-01:** Removido `--proxy-headers --forwarded-allow-ips=*` de `backend/Dockerfile`, consolidando `extract_client_ip()` + `TRUSTED_PROXIES` como fonte única de IP para rate limiting e `audit_logs`.
  - **F-02:** Adicionada `ServiceUnavailableError` (`503 problem+json` com `request_id`) e tratamento explícito de `RedisError` em `SlidingWindowRateLimiter.check()`.
  - **F-03:** Aplicado `SELECT ... FOR UPDATE` em `AuthRepository.get_user_by_email(..., for_update=True)` para eliminar lost updates no lockout concorrente.
  - **F-04:** Criado `parse_user_permissions` em `app/api/deps.py` com validação estrita `isinstance(v, bool)` (rejeitando strings/inteiros como `"false"`).
  - **F-05 / F-06:** Adicionados testes unitários e de integração (`tests/unit/test_hardening_security.py` e `tests/integration/test_auth_integration.py`), validada cobertura real de `app/services/auth.py` (97% com `COVERAGE_CORE=sysmon`) e documentado plano de sessão por request em `docs/DECISIONS.md` (ADR-013).
- **Skills aplicadas:** `concise-planning`, `test-driven-development`, `auth-implementation-patterns`, `api-security-best-practices`, `backend-security-coder`, `systematic-debugging`, `lint-and-validate`, `cc-skill-security-review`, `git-pushing`.

### Entregáveis do Bloco 3A
- **Autenticação (`core/clock.py`, `core/security.py`, `repositories/auth.py`, `services/auth.py`, `schemas/auth.py`, `api/v1/auth.py`):**
  - `POST /api/v1/auth/login`, `POST /api/v1/auth/refresh`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`.
  - Senhas com `argon2id`, validação de força (>= 10 chars e lista de senhas vazadas) e verificação de hash fictício para anti-enumeração de login.
  - Lockout após 5 falhas consecutivas por 15 minutos usando `Clock` injetável.
  - JWT HS256 (15 min) com validação explícita de algoritmo (`HS256`, rejeita `none`), `exp`, `iat`, `sub`, `role`, `clinic_id`, `professional_id`, `jti`, usuário ativo e vínculo de clínica.
  - Refresh token opaco de 256 bits (`secrets`), armazenado como SHA-256 em `refresh_tokens`, rotação atômica com `SELECT ... FOR UPDATE`, janela de tolerância de 10 s (`401 refresh_in_progress`), revogação de família + auditoria `auth.refresh_reuse_detected` fora da janela, cookie `HttpOnly; SameSite=Strict; Path=/api/v1/auth; Secure` (`COOKIE_SECURE`) e exigência de `X-Requested-With` em `/refresh` e `/logout`.
- **Rate limit (`middlewares/rate_limit.py`):** janela deslizante atômica (Lua) no Redis por IP/e-mail normalizado, `429 problem+json` com `Retry-After` e validação de `TRUSTED_PROXIES` para `X-Forwarded-For`.
- **Tenancy (`core/tenancy.py`, `api/deps.py`):** `TenantContext` exclusivamente via JWT validado, hidratação do usuário dentro da sessão RLS de tenant (`app_user`) ou `platform` (`super_admin`), e dependency `require_active_clinic(allow_suspended=...)`.
- **RBAC (`core/rbac.py`):** enum `Action` e `RBAC_MATRIX` centralizada como dados (§3), suporte a `users.permissions` da Recepção (`can_cancel_appointments`, `can_view_patient_contact`, `can_manage_waitlist`, `can_create_walk_in`) e helper `belongs_to_professional`.
- **Auditoria (`services/audit.py`):** eventos `auth.login_success`, `auth.login_failed`, `auth.lockout`, `auth.refresh_reuse_detected`, `auth.logout` sem PII.
- **Bootstrap (`scripts/create_super_admin.py`):** criação segura de `super_admin` via env/prompt sem senha padrão e bloqueio de duplicidade.

### Pendências (próximos blocos da Fase 3)
- **Bloco 3B** concluído em `phase-3b/crud-clinic-catalog-patients`.
- Blocos 3C a 3F (disponibilidade/agendamento com `409`, portal público com OTP, fila de espera, outbox/worker, Asaas/webhooks e Super Admin) — **não iniciados**, aguardando autorização.

---

## Fase 3 — Backend: Bloco 3B (CRUDs de Clínica, Equipe, Catálogo, Profissionais e Pacientes)

- **Status:** Concluído — aguardando autorização para iniciar o Bloco 3C.
- **Branch:** `phase-3b/crud-clinic-catalog-patients` (originada de `phase-3a/hardening-security`).
- **Skills aplicadas:** `concise-planning`, `api-security-best-practices`, `backend-security-coder`, `postgres-best-practices`, `systematic-debugging`, `lint-and-validate`, `cc-skill-security-review`, `git-pushing`.

### Entregáveis do Bloco 3B
- **Clínica e Auditoria (`api/v1/clinic.py`, `api/v1/audit.py`):** `GET/PATCH /api/v1/clinic`, `POST /api/v1/clinic/logo` (validação de magic bytes PNG/JPEG/WebP, limite 2 MB) e `GET /api/v1/audit-logs` paginado com filtros (`entity`, `action`, `from`, `to`).
- **Equipe (`api/v1/users.py`):** `GET/POST /api/v1/users`, `PATCH/DELETE /api/v1/users/{id}` com validação estrita das chaves de `users.permissions`, bloqueio de auto-desativação (`409`) e bloqueio de criação de `super_admin`.
- **Catálogo (`api/v1/catalog.py`):** CRUD completo paginado (com soft-deactivate) para `/specialties`, `/services`, `/rooms` e `/insurance-plans`, restrito a `clinic_admin` para escrita e leitura para `professional`/`receptionist`.
- **Profissionais (`api/v1/professionals.py`):** CRUD `/professionals` com verificação de limite do plano (`402 plan_limit_reached`), `PUT /professionals/{id}/services`, `GET/PUT /professionals/{id}/working-hours` (sem sobreposição de horários) e `GET/POST/DELETE /professionals/{id}/blocks` com contrato `belongs_to_professional` para `professional`.
- **Pacientes e LGPD (`api/v1/patients.py`):** `GET/POST /patients`, `GET/PATCH /patients/{id}`, `GET /patients/{id}/appointments`, `GET /patients/{id}/export` (`allow_suspended=True`) e `POST /patients/{id}/anonymize`, com telefone E.164 (`phonenumbers`), criptografia transparente AES-256-GCM (`birth_date_enc`, `notes_enc`), mascaramento de contato para recepção sem `can_view_patient_contact` e escopo por profissional (`PATIENTS_READ_OWN`).
- **Ambiente de validação isolado (`backend/Dockerfile.dev`, `docker-compose.override.yml`):** serviço `api-dev` (Python 3.12 Linux) conectado exclusivamente a `db-test` (`tmpfs`) e `redis-test` na rede isolada `test_net`.

### Resultados de Verificação (Bloco 3B)
- **Testes:** `130 passed, 0 failed, 0 skipped` (`RUN_INTEGRATION_TESTS=1 COVERAGE_CORE=sysmon pytest -v --cov=app --cov-report=term-missing` em `api-dev`).
- **Cobertura geral:** **86%** (`3140` statements, `454` miss).
- **Qualidade e Segurança:** `ruff check .` (`All checks passed!`), `mypy --strict app` (`Success: no issues found in 71 source files`), `pip-audit` (`No known vulnerabilities found`).
- **Pendências técnicas conhecidas:** ramos `PATCH`/`DELETE` de `services/catalog.py` (41%) e `PATCH /users/{id}` de `services/users.py` (63%) ainda possuem cobertura parcial nos testes integrados, sem impacto de segurança identificado.

---

## Fase 3 — Backend: Bloco 3C.1 (Máquina de Estados, Regras de Negócio e Schemas)

- **Status:** Implementação concluída na branch `phase-3c/3c1-state-machine-schemas` (aguardando autorização para commits e início do Bloco 3C.2).
- **Entregáveis:**
  - `backend/app/core/appointments.py`: `AppointmentStatus`, `PaymentType`, `AppointmentSource`, `ALLOWED_STATUS_TRANSITIONS` (§4.8), `validate_status_transition`, `authorize_status_transition` (`*_OWN` + `belongs_to_professional`), `should_enqueue_status_change_outbox`, regras temporais com `Clock` injetável (`ensure_not_in_past`, `ensure_min_booking_notice`, `ensure_within_booking_horizon`, `ensure_reschedulable_status`) e helpers de fuso/DST (`zoneinfo`, horários ambíguos e inexistentes).
  - `backend/app/schemas/appointments.py`: schemas Pydantic v2 para disponibilidade, criação, reagendamento, cancelamento com motivo obrigatório, atualização de status, histórico e resposta detalhada de agendamento.
  - `backend/tests/unit/test_bloco3c1_state_machine_and_schemas.py`: testes unitários cobrindo transições válidas/inválidas, RBAC/escopo, política Outbox, `Clock`, DST ambíguo/inexistente e schemas.

---

## Fase 3 — Backend: Bloco 3C.2 + 3C.2.1 (Motor de Disponibilidade, Cache Versionado e Hardening)

- **Status:** Concluído e validado na branch `phase-3c/3c2-availability-service` (aguardando autorização para iniciar o Bloco 3C.3).
- **Entregáveis:**
  - `backend/app/services/scheduling_rules.py`: módulo puro compartilhado (`intervals_overlap`, `validate_booking_interval`, `generate_grid_slots_for_window`) com intervalos semiabertos `[start, end)`, grade fixa ancorada no início original da janela de expediente e suporte a `mode="normal" | "walk_in"`.
  - `backend/app/repositories/availability.py`: consultas tenant-scoped (RLS) para clínica, profissional ativo, serviço ativo, vínculo `professional_services`, `working_hours`, `schedule_blocks` e intervalos `[starts_at, occupied_until)` de agendamentos ativos (liberando `cancelado` e `nao_compareceu`, sem PII de pacientes).
  - `backend/app/services/availability.py`: `AvailabilityService` e `AvailabilityCache` com cálculo em UTC a partir do fuso da clínica (`zoneinfo`), política explícita de DST (`fold=0` no início, `fold=1` no término, `shift_forward` para horários inexistentes), cache Redis versionado `avail:{clinic}:{prof}:v{pv}:cv{cv}:{service}:{day}` (TTL 30 s, contadores `INCR` sem TTL, bypass seguro quando ausentes) e degradação graciosa para PostgreSQL em falhas de Redis ou JSON corrompido.
  - `backend/app/api/v1/availability.py`, `clinic.py`, `catalog.py`, `professionals.py`: endpoint `GET /api/v1/availability` com `Action.CATALOG_READ` e restrição `belongs_to_professional` para `Role.PROFESSIONAL` (`403` ao consultar colega), além de `bump_clinic` e `bump_professional` pós-commit nas mutações relevantes.
  - `backend/tests/unit/test_bloco3c21_scheduling_rules_and_dst.py`, `backend/tests/unit/test_bloco3c2_availability.py` e `backend/tests/integration/test_bloco3c2_availability_integration.py`.
- **Resultados de Verificação (Bloco 3C.2.1 em `api-dev`):**
  - `ruff check .`: `All checks passed!`
  - `mypy --strict app`: `Success: no issues found in 77 source files`
  - `pip-audit`: `No known vulnerabilities found`
  - `pytest -v --cov=app --cov-report=term-missing` (`RUN_INTEGRATION_TESTS=1`, `COVERAGE_CORE=sysmon`): **152 passed, 0 failed, 0 skipped**, cobertura geral **87%**, `app/services/availability.py` **92%**, `app/services/scheduling_rules.py` **96%**, `app/repositories/availability.py` **100%**.
  - **Validações ao vivo:** script DST (`America/Sao_Paulo`, `America/Manaus`, `America/New_York` em `2027-03-14` e `2027-11-07`), `EXPLAIN (ANALYZE, BUFFERS)` em `db-test` como `app_user` com `10.021` agendamentos em transação com `ROLLBACK` (`appointments_31d`: `1.014 ms`), e contagem SQLAlchemy O(1) para 1, 7 e 31 dias (`availability_sql=7` em MISS, `4` em HIT).

---

## Fase 3 — Backend: Bloco 3C.2.2 (Correções de Validação: DST, EXPLAIN Representativo, Redis)

- **Status:** Concluído na branch `phase-3c/3c2-availability-service` (aguardando autorização para o Bloco 3C.3).
- **Entregáveis:**
  - **Item 1 (DST dinâmico):** testes parametrizados em `backend/tests/unit/test_bloco3c21_scheduling_rules_and_dst.py` derivando transições de 2027 diretamente de `zoneinfo` para `America/New_York`, `America/Santiago`, `Australia/Sydney` e `Australia/Lord_Howe` (salto de 30 min), exercitando `nonexistent_policy="shift_forward"` em horários inexistentes, `fold=0`/`fold=1` em horários ambíguos e coerência com `validate_booking_interval`. Documentado adendo ao `ADR-017`.
  - **Item 2 (EXPLAIN representativo):** comparação em `db-test` com `10.415` agendamentos (`400` no profissional-alvo em jan/2027) para 1, 7 e 31 dias (`ADR-020`), confirmando que `ix_appointments_professional_starts` já atende com `Bitmap Index Scan` (7–15 buffers) e adicionando teste de regressão de plano (`test_availability_appointments_query_uses_index_plan`).
  - **Item 3 (Contadores Redis):** inicialização atômica `SET NX` + `GET` com `time.time_ns()`, `--maxmemory-policy volatile-lru` em `docker-compose.yml` e `docker-compose.override.yml`, `ADR-021` e testes integrados de `FLUSHALL`, eviction com chave obsoleta e concorrência (`test_availability_redis_version_init_flush_eviction_and_concurrency`).

---

## Fase 3 — Backend: Bloco 3C.2.3 (Fusos Brasileiros e Fechamentos Finais)

- **Status:** Concluído na branch `phase-3c/3c2-availability-service` (aguardando autorização para o Bloco 3C.3).
- **Entregáveis:**
  - **Item 1 (Fusos brasileiros):** validação de `ClinicUpdateRequest.timezone` contra `zoneinfo.available_timezones()`, confirmação do padrão `America/Sao_Paulo` e `tzdata==2026.6`, testes unitários e integrados para `America/Sao_Paulo`, `America/Manaus`, `America/Rio_Branco` e `America/Noronha` (offset constante em 2027, multi-fuso ignorando header do cliente e DST histórico brasileiro 2018/2019). Registrado `ADR-022`.
  - **Item 2 (Reserva ponta a ponta em DST):** testes integrados (`GET /api/v1/availability` → `AppointmentCreateRequest` + `validate_booking_interval` + persistência RLS no PostgreSQL) para `America/New_York`, `America/Santiago` e `Australia/Sydney` em dias de transição 2027.
  - **Item 3 (EXPLAIN histórico longo):** medição com `14.800` linhas no profissional-alvo (36 meses + jun/2027) e registro das opções no `ADR-023` sem alteração de query/índice.
  - **Item 4 (Warning `redis-py`):** removido argumento depreciado `auto_close_connection_pool=True` em `backend/app/database/redis.py` (`redis==5.3.1`), zerando os 39 warnings correspondentes.

---

## Fase 3 — Backend: Bloco 3C.2.4 (Fechamentos Pós-3C.2.3)

- **Status:** Concluído na branch `phase-3c/3c2-availability-service` (aguardando autorização para o Bloco 3C.3).
- **Entregáveis:**
  - **Item 1 (Ciclo de vida Redis):** `create_redis_client` atualizado para `aioredis.Redis.from_pool(pool)` e validado via `CLIENT LIST` no `lifespan(app)` real (`test_redis_lifespan.py`), fechando conexões no shutdown com `0` warnings (`ADR-024`).
  - **Item 2 (Origem IANA):** diagnosticado em `api-dev` que `/usr/share/zoneinfo` tem prioridade em `TZPATH` (`PYTHONTZPATH=None`), com `tzdata==2026.6` (`IANA_VERSION=2026f`) como fallback (`ADR-025`).
  - **Item 3 (Revisão de fuso):** completados testes dinâmicos históricos de `America/Sao_Paulo` (2018/2019 com `FixedClock` e janela cruzando transição), testes de gap (`America/New_York`, `America/Santiago`, `Australia/Sydney`) e prova de independência de `os.environ["TZ"]` para `America/Manaus`.
  - **Item 4 (Invariante 24 h + limite inferior `starts_at`):** adicionados `MAX_APPOINTMENT_SPAN = timedelta(hours=24)`, `validate_appointment_span`, `ck_appointments_max_span_24h` (`0003_appointment_max_span_check`), limite inferior `starts_at > window_start_utc - MAX_APPOINTMENT_SPAN` em `AvailabilityRepository` e prova de equivalência + `EXPLAIN` realista (`238.896` agendamentos: buffers `429 -> 5..14`, tempo `3.775..7.222 ms -> 0.115..0.232 ms`).

---

## Fase 4 — Infraestrutura de Build: `.dockerignore` por Serviço

- **Status:** Arquivos e documentação criados na branch `phase-4/frontend-preview` (verificação Docker em imagem e commit local sujeitos às permissões do ambiente).
- **Entregáveis:**
  - `frontend/.dockerignore` e `backend/.dockerignore` isolando `node_modules`, `.next`, caches Python/Node, `.git` e `.env` / `.env.*` (mantendo `.env.example`, `package-lock.json`, `next.config.ts`, `tests/`, `alembic/`, `scripts/`, `requirements*.txt` e `pyproject.toml`).
  - Estimativa local de contexto do frontend reduzida de **725,14 MB (32.265 arquivos)** para **447,67 KB / 0,44 MB (49 arquivos)**.
  - Registro do `ADR-026` em `docs/DECISIONS.md` sobre segredos estritamente em runtime (`env_file`/`environment`) e necessidade de rebuild do frontend quando `NEXT_PUBLIC_API_URL` mudar.

---

## Fase 4 — Bloco 4.1.4: Correção de Integração Real Frontend ↔ Backend

- **Status:** Correções e testes implementados em `frontend/` e documentados (`ADR-027`); commit/branch e validação ao vivo contra o backend pendentes das permissões de ambiente.
- **Entregáveis:**
  - `frontend/src/lib/env.ts`: `buildApiUrl` normaliza `NEXT_PUBLIC_API_URL` sem duplicar `/api/v1`.
  - `frontend/src/lib/apiClient.ts`: mapeamento completo de erros (`401 authentication_failed`, `404`, `422`, `429`, `5xx`/rede/timeout) para mensagens em `pt-BR` sem textos crus em inglês.
  - `frontend/src/components/layout/AppShell.tsx`: tela dedicada em `pt-BR` com botão `"Sair"` para usuários sem clínica (`clinic_id === null`, ex.: `super_admin`).
  - `frontend/src/tests/fixtures/backend-routes.json`, `apiClientAndRedirect.test.ts` e `authSession.test.tsx`: teste de contrato contra snapshot das rotas reais do backend e testes de URL/erros/`super_admin`.

---

## Fase 4 / Dev — Seed de Desenvolvimento (`backend/scripts/seed_dev.py`)

- **Status:** Implementado na branch `phase-dev/seed` (aguardando execução em container Docker / `api-dev` fora do sandbox).
- **Entregáveis:**
  - `backend/scripts/seed_dev.py`: seed idempotente em transação única (`platform_sessionmaker`) com guarda `ENV in ("development", "test")`, senha via `SEED_PASSWORD` (Argon2id), planos (`Starter`, `Profissional`, `Business`), 3 clínicas (`Clínica Vida Plena` ativa em `America/Sao_Paulo`, `Odonto Sorriso` trial em `America/Manaus`, `Clínica Horizonte` suspensa), usuários, especialidades, profissionais, serviços, vínculos, salas, convênios, expediente, bloqueio e pacientes criptografados (`EncryptedBytes`, sem CPF/RG) + consentimentos.
  - `backend/tests/unit/test_seed_dev_guard.py` e `backend/tests/integration/test_seed_dev_integration.py`: cobertura da guarda de ambiente (com `Settings` de produção/staging válido e via entrypoint), idempotência, trava de segurança `db-test`, teardown de isolamento, login/me, rotas do Bloco 3B e `GET /api/v1/availability` (`from`/`to` → `slots`).
  - **Segurança de configuração (`ADR-029` e `ADR-030`):** ativado `hide_input_in_errors=True` em `Settings`, `get_settings()` levantando `SettingsConfigurationError` (`from None`) sem expor `exc.errors()["input"]`, validação independente de senhas avulsas e embutidas em URLs (rejeitando caracteres reservados `#`, `@`, `/`, `?`, `:` não codificados e exigindo consistência entre senha avulsa e URL), correção `SIM102`, `docs/DEPLOY.md` (coletores de erro e geração hexadecimal de senhas) e suítes `test_settings_secret_redaction.py` / `test_settings.py`.
  - `.env.example` (`SEED_PASSWORD=Dev@123456`), `docs/DECISIONS.md` (`ADR-028`) e documentação de execução (`docker compose exec api python -m scripts.seed_dev`).
  - **Nota sobre agendamentos:** não incluídos nesta etapa; serão adicionados após o Bloco 3C.3 utilizando o próprio `BookingService`.
  - **Hardening de testes e clínica suspensa (`ADR-031`):** adicionada trava global `db-test`/`clinic_test` em `tests/conftest.py` + `tests/db_guard.py` (`test_db_guard.py`), codificação `quote(..., safe="")` em `Settings` para caracteres especiais em `POSTGRES_PASSWORD`, e bloqueio de login/refresh/`/auth/me` (`403 clinic_suspended`) para clínicas suspensas (`test_auth_suspended_clinic_integration.py`).

---

## Fase 3 — Backend: Bloco 3C.3.1 (Criação de Agendamentos e Idempotência)

- **Status:** Implementado na branch `phase-3c/3c3-agendamentos` (execução de `ruff`, `mypy --strict` e `pytest` no `api-dev` pendente fora do sandbox).
- **Entregáveis:**
  - Migration `0004_idempotency_keys` (tabela `idempotency_keys` com RLS, `FORCE RLS`, grants `app_user`/`app_platform`, expiração 24 h e índice em `expires_at`) + model `IdempotencyKey`.
  - `BookingRepository` (`app/repositories/bookings.py`), `BookingService` (`app/services/bookings.py`) e `POST /api/v1/appointments` (`app/api/v1/appointments.py`, `router.py`), reutilizando `scheduling_rules.validate_booking_interval`, `build_working_windows_for_day`, `SAVEPOINT` + mapeamento `23P01 -> 409 slot_unavailable`, `Idempotency-Key`, RBAC (`APPOINTMENTS_CREATE` / `APPOINTMENTS_CREATE_WALK_IN`), auditoria sem PII e invalidação de cache via `AvailabilityCache.bump_clinic`.
  - Documentação de arquitetura e ameaças no `ADR-032` (`docs/DECISIONS.md`), registrando `notification_outbox` como pendência futura (canal e consentimento).
  - Testes TDD em `tests/unit/test_bloco3c31_idempotency_and_schemas.py` e `tests/integration/test_bloco3c31_booking_create_integration.py`.

---

## Fase 3 — Backend: Bloco 3C.3.2 (Consulta e Listagem de Agendamentos)

- **Status:** Implementado na branch `phase-3c/3c3-agendamentos` (execução de `ruff`, `mypy --strict` e `pytest` no `api-dev` pendente fora do sandbox).
- **Entregáveis:**
  - `GET /api/v1/appointments` e `GET /api/v1/appointments/{id}` (`app/api/v1/appointments.py`, `app/services/bookings.py`, `app/repositories/bookings.py`, `app/schemas/appointments.py`).
  - Filtros (`from`/`to` convertidos no fuso da clínica via `local_wall_time_to_utc`, `professional_id`, `patient_id`, `status`), validação `<= 366` dias (`422 invalid_date_range`), paginação estável (`starts_at ASC, id ASC`, `limit` 1..100, `offset`, `total`), `JOIN Patient` + `selectinload(status_history)` sem N+1.
  - Escopo RBAC (`APPOINTMENTS_READ_OWN` para `professional` forçando `professional_id` do token e retornando `404` para consultas de colegas; `PATIENTS_CONTACT_VIEW` controlando `phone_e164`/`email`) e bloqueio de clínica suspensa (`require_active_clinic(allow_suspended=False)`).
  - Testes TDD em `tests/unit/test_bloco3c32_list_schemas.py` e `tests/integration/test_bloco3c32_booking_read_integration.py`.

---

## Fase 3 — Backend: Bloco 3C.3.3 (Transições de Status e Cancelamento)

- **Status:** Implementado na branch `phase-3c/3c3-agendamentos` (execução de `ruff`, `mypy --strict` e `pytest` no `api-dev` pendente fora do sandbox).
- **Entregáveis:**
  - `POST /api/v1/appointments/{id}/status` e `POST /api/v1/appointments/{id}/cancel` (`app/api/v1/appointments.py`) delegando ao método central `BookingService.transition_status` (`app/services/bookings.py`).
  - `BookingRepository.get_appointment_for_update` (`SELECT ... FOR UPDATE` sob RLS) prevenindo corridas entre transições simultâneas.
  - Validação centralizada via `authorize_status_transition` (RBAC + escopo `belongs_to_professional` + máquina de estados do 3C.1), motivo obrigatório (`>= 3` chars) para `cancelado` persistido em `cancelled_reason`, histórico append-only `appointment_status_history` e auditoria sem PII na mesma transação.
  - Invalidação pós-commit em Redis via `AvailabilityCache.bump_professional` apenas quando `target in SLOT_RELEASING_STATUSES` (`cancelado`, `nao_compareceu`).
  - `ConfigDict(extra="forbid")` em `AppointmentCancelRequest` e `AppointmentStatusUpdateRequest`.
  - Testes TDD em `tests/unit/test_bloco3c33_status_and_cancel.py` e `tests/integration/test_bloco3c33_booking_status_integration.py`.
- **Próximo passo autorizado (mediante aprovação):** Bloco 3C.3.4 (`POST /api/v1/appointments/{id}/reschedule`).

---

## Fase 3 — Backend: Bloco 3C.3.4 (Reagendamento de Consultas)

- **Status:** Concluído e validado na branch `phase-3c/3c3-agendamentos`.
- **Entregáveis:**
  - `POST /api/v1/appointments/{appointment_id}/reschedule` (`app/api/v1/appointments.py`) protegido por `require_clinic_permission(Action.APPOINTMENTS_RESCHEDULE)` (`clinic_admin` e `receptionist`; `professional` bloqueado com `403`, clínica suspensa bloqueada com `403 clinic_suspended`).
  - `AppointmentRescheduleRequest` (`app/schemas/appointments.py`) com `ConfigDict(extra="forbid")`, normalização UTC de `starts_at` e limpeza de `reason`.
  - `AvailabilityRepository.list_active_appointment_intervals` (`app/repositories/availability.py`) com `exclude_appointment_id` para permitir reagendamento sobrepondo o próprio intervalo anterior sem conflito falso.
  - `BookingService.reschedule_appointment` e helper compartilhado `_validate_slot_for_professional` (`app/services/bookings.py`): `SELECT ... FOR UPDATE`, `ensure_reschedulable_status`, validação de passado/antecedência/horizonte/expediente/bloqueios/conflitos, atualização atômica sob `SAVEPOINT` (`23P01` -> `409 slot_unavailable`), incremento de `reschedule_count`, registro em `appointment_status_history` e `audit_logs` sem PII, e `AvailabilityCache.bump_professional` pós-commit.
  - Testes TDD em `tests/unit/test_bloco3c34_reschedule_schemas.py` e `tests/integration/test_bloco3c34_booking_reschedule_integration.py`.
- **Fechamento:** validação aprovada em `api-dev` (Ruff limpo, Mypy strict em 83 arquivos, 18 testes específicos aprovados, 250/250 na suíte completa com 89% de cobertura, `git diff --check` limpo).

---

## Fase 3 — Backend: Bloco 3C.3.5 (Check-in de Agendamentos)

- **Status:** Concluído e validado na branch `phase-3c/3c3-agendamentos`.
- **Entregáveis:**
  - `POST /api/v1/appointments/{appointment_id}/check-in` (`app/api/v1/appointments.py`) protegido por `require_clinic_permission(Action.APPOINTMENTS_CHECK_IN)` (`clinic_admin` e `receptionist`; `professional` bloqueado com `403`, clínica suspensa bloqueada com `403 clinic_suspended`).
  - Reutilização integral de `BookingService.transition_status(..., to_status=AppointmentStatus.AGUARDANDO_ATENDIMENTO)` (`confirmado -> aguardando_atendimento`), com `SELECT ... FOR UPDATE`, gravação atômica de `appointment_status_history` e `audit_logs` sem PII, e preservação do cache Redis (check-in não libera slot).
  - Testes TDD em `tests/unit/test_bloco3c35_check_in.py` e `tests/integration/test_bloco3c35_check_in_integration.py` (positivos, negativos, concorrência via `asyncio.gather` e rollback atômico).
- **Fechamento:** validação aprovada em `api-dev` (`ruff check .` limpo, `mypy --strict app scripts` em 83 arquivos sem erros, 18/18 testes específicos aprovados, 268/268 na suíte completa com 89% de cobertura, `git diff --check` limpo).

---

## Fase 3 — Backend: Bloco 3D.1 (Fundação do Portal Público, Catálogo, Disponibilidade e Hardening)

- **Status:** Concluído na branch `phase-3d/public-portal` (documentação de decisões em `ADR-033`).
- **Entregáveis:**
  - `GET /api/v1/public/clinics/{slug}`, `GET /api/v1/public/clinics/{slug}/catalog` e `GET /api/v1/public/clinics/{slug}/availability` (`app/api/v1/public.py`, registrado em `app/api/v1/router.py`).
  - `PublicPortalService` (`app/services/public_portal.py`) e `PublicRepository` (`app/repositories/public.py`) usando `resolve_clinic_slug(citext)` sob `app_user`, bloqueando `suspensa` (`403 clinic_unavailable`), liberando `trial`/`ativa`/`inadimplente` (`200`), aplicando `set_config('app.clinic_id', ...)` para RLS e delegando disponibilidade ao `AvailabilityService`.
  - Schemas positivos `PublicClinicResponse`, `PublicProfessionalResponse`, `PublicServiceResponse` e `PublicCatalogResponse` (`app/schemas/public.py`) com `ConfigDict(extra="forbid")`, sem dados internos/PII.
  - Rate limiting por IP (`60 req/min/IP` via `SlidingWindowRateLimiter`, operando em modo *fail-closed* `503` quando o Redis está indisponível).
  - Hardening de logs e headers: `redact_public_path` em `AccessLogMiddleware` (`app/middlewares/access_log.py`) mascarando tokens em `/api/v1/public/appointments/<redacted>` e `Cache-Control: no-store` + `Referrer-Policy: no-referrer` em `SecurityHeadersMiddleware` (`app/middlewares/security_headers.py`) para `/api/v1/public/appointments/`, `.../otp` e `.../availability`.
  - Testes TDD em `tests/unit/test_bloco3d1_public_schemas_and_logging.py` e `tests/integration/test_bloco3d1_public_catalog_and_availability_integration.py`.
- **Limitações / próximo passo:** OTP, adaptador WhatsApp, criação pública (`3D.2`) e autoatendimento por token (`3D.3`, incluindo migration `0005_appointment_token_resolver`) **não** foram implementados nesta etapa e aguardam autorização para o Bloco 3D.2.

---

## Fase 3 — Backend: Bloco 3D.2 (OTP, Antifraude e Criação Pública de Agendamentos)

- **Status:** Concluído na branch `phase-3d/public-portal`.
- **Entregáveis:**
  - `POST /api/v1/public/clinics/{slug}/otp` e `POST /api/v1/public/clinics/{slug}/appointments` (`app/api/v1/public.py`, schemas `PublicOtp*` e `PublicAppointmentCreate*` em `app/schemas/public.py`).
  - `OtpService` (`app/services/otp.py`): OTP numérico de 6 dígitos, TTL `300` s, máximo de `5` tentativas, consumo único atômico via script Lua no Redis (comparação de comprimento fixo sem *early-exit* de `==`), `OTP_HMAC_SECRET` exclusivo e independente de `JWT_SECRET`, chave `otp:{clinic_id}:{phone_hmac}` sem PII e falha *fail-closed* (`503`) em indisponibilidade do Redis.
  - Rate limiting deslizante (`SlidingWindowRateLimiter`): por IP (`20 req/min` no `/otp`, `15 req/5min` no `/appointments`) e por `(clinic_id, phone_hmac)` (`5 req/hora` no `/otp`), com respostas anti-enumeração.
  - `TurnstileVerifier` (`app/integrations/turnstile.py`): `CloudflareTurnstileVerifier` (`2s`/`5s` timeout), `FailClosedTurnstileVerifier` (`503` em `staging`/`production` sem `TURNSTILE_SECRET`) e `FakeTurnstileVerifier` em `development`/`test`.
  - `NotificationPort` (`app/integrations/notifications.py`) + `WhatsAppOtpAdapter` (`app/integrations/whatsapp.py`): envio síncrono mínimo exclusivo para OTP via Meta Cloud API (`WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_OTP_TEMPLATE_NAME`, idioma `pt_BR`, sem `+`, timeout `2s`/`5s`, *fail-closed* `503` sem credenciais/template e remoção da chave OTP no Redis em caso de falha); em `development`/`test` utiliza `FakeNotificationAdapter` sem expor código ou token em respostas HTTP ou logs.
  - `PublicPortalService.create_public_appointment` + `BookingService.create_portal_appointment` (`app/services/public_portal.py`, `app/services/bookings.py`, `app/repositories/public.py`): lookup/upsert de paciente por `(clinic_id, phone_e164)` sob sessão tenant RLS (`app_user`), limite mensal `plans.max_appointments_month` protegido por `pg_advisory_xact_lock`, limite de agendamentos `pendente` simultâneos por telefone (`PUBLIC_MAX_PENDING_APPOINTMENTS_PER_PHONE`, padrão `3`), registro de consentimentos LGPD (`PatientConsent`), token público 256 bits persistido somente como `SHA-256` (`token_hash`, `token_expires_at = starts_at`) e reutilização integral de validação de slots, `SAVEPOINT` `23P01 -> 409 slot_unavailable`, histórico e auditoria.
  - Testes TDD em `tests/unit/test_bloco3d2_otp_and_whatsapp.py` e `tests/integration/test_bloco3d2_public_booking_integration.py`.
- **Limitações / próximo passo:** `WhatsAppOtpAdapter` não foi validado contra a API real da Meta por ausência de credenciais/template de produção no ambiente de testes (validado com `httpx.MockTransport`). Autoatendimento por `{token}` (`GET/confirm/cancel/reschedule`), `resolve_appointment_token` e migration `0005_appointment_token_resolver` pertencem ao **Bloco 3D.3** e não foram iniciados.

---

## Fase 3 — Hardening de Concorrência (Eliminação de Deadlocks `40P01` em Agendamentos)

- **Status:** Concluído na branch `phase-3d/public-portal` (`ADR-034`).
- **Entregáveis:**
  - `compute_booking_lock_keys` e `BookingRepository.acquire_advisory_locks` (`app/services/bookings.py`, `app/repositories/bookings.py`) aplicando `pg_advisory_xact_lock` ordenado por profissional/sala antes da validação de slot e `INSERT`/`UPDATE` em `create_appointment`, `create_portal_appointment` e `reschedule_appointment` (ordem global: limite mensal → advisory locks ordenados → `FOR UPDATE`).
  - Mapeamento defensivo de `40P01` (`DEADLOCK_DETECTED`) e `40001` (`SERIALIZATION_FAILURE`) em `app/core/errors.py` e `_handle_booking_db_conflict` para `409 slot_unavailable` com rollback do `SAVEPOINT`.
  - Contadores Prometheus sem PII (`app/core/metrics.py`): `booking_conflicts_total{reason}` e `booking_deadlocks_total`.
  - Testes TDD unitários (`tests/unit/test_booking_concurrency_and_deadlock.py`) e matriz de concorrência `N = 20` (`tests/integration/test_booking_concurrency_matrix_integration.py`).

---

## Fase 3 — Endurecimento do Bloco 3D.2 e Adendo de Concorrência (`ADR-034`)

- **Status:** Concluído na branch `phase-3d/public-portal`.
- **Entregáveis:**
  - Teto global de OTP por clínica (`OTP_CLINIC_HOURLY_LIMIT=50`, `OTP_CLINIC_DAILY_LIMIT=200`) com métrica `otp_budget_exceeded_total{clinic}`, bloqueio padrão de WhatsApp OTP para clínicas `trial` (`WHATSAPP_ALLOW_TRIAL_OTP=false`) e política *fail-open* apenas para leitura pública (`GET /public/clinics/{slug}*`) mantendo OTP/criação/login *fail-closed* (`503`).
  - `FakeNotificationAdapter` restrito a `ENV in ("development", "test")` gravando na lista Redis `dev:messages:{clinic_id}` (TTL 300 s, nunca em logs/HTTP) + CLI `python -m scripts.dev_last_message --clinic <slug> --phone <E164>`.
  - `Settings` exigindo `TURNSTILE_SECRET` e `OTP_HMAC_SECRET` (distinto de `JWT_SECRET`) em `staging`/`production`.
  - Proteção de paciente existente (não sobrescreve nome/e-mail no portal), recusa uniforme `404` de profissionais inativos ou `public_bookable=False` em `/availability`, e testes de `TRUSTED_PROXIES` / `X-Forwarded-For`.
  - Adendo de concorrência: `SET LOCAL lock_timeout` (`BOOKING_LOCK_TIMEOUT_SECONDS=3.0`, SQLSTATE `55P03 -> 409` + `booking_conflicts_total{reason="lock_timeout"}`) e reverificação de `professional_id`/`room_id` após `FOR UPDATE` em `reschedule_appointment`.
  - Atualizações em `.env.example`, `docs/DECISIONS.md` (`ADR-031`, `ADR-033`, `ADR-034`) e `docs/DEPLOY.md`.
