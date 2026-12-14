# Registro de Decisões Arquiteturais (ADRs)

Este documento registra decisões arquiteturais, desvios justificados da especificação (`docs/SPEC.md`) e controles de segurança adotados ao longo das fases.

---

## ADR-001 — Estratégia de Multi-Tenancy e Papéis de Banco (Fase 1 / Fase 2)

- **Contexto:** O sistema atende múltiplas clínicas isoladas por `clinic_id`.
- **Decisão:** Schema compartilhado no PostgreSQL 16 com `ENABLE` + `FORCE ROW LEVEL SECURITY` em todas as tabelas de tenant e na tabela `clinics`. Três papéis distintos:
  1. `POSTGRES_USER` (`clinic_owner`): dono do schema; executa exclusivamente migrations Alembic (`MIGRATION_DATABASE_URL`).
  2. `app_user`: `NOSUPERUSER NOBYPASSRLS`; usado pela API em toda requisição de tenant após `SELECT set_config('app.clinic_id', :cid, true)`.
  3. `app_platform`: `NOSUPERUSER BYPASSRLS`; restrito a login/refresh, Super Admin, webhooks e worker ARQ.
- **Referência:** `docs/SPEC.md` §2.2 e §5.2.

---

## ADR-002 — Endurecimento de Segurança na Fundação (Threat Model — Fase 2)

Aplicando `@threat-modeling-expert` e `@secrets-management` sobre o DDL e infraestrutura iniciais:

1. **Revogação explícita em `refresh_tokens` para `app_user`:**
   - **Motivo:** `refresh_tokens` armazena hashes de tokens de todos os usuários (inclusive `super_admin`) e não possui `clinic_id` nem RLS. Pelo §8.1, apenas o engine `platform` (`app_platform`) consulta/rotaciona refresh tokens.
   - **Ação:** Além dos `REVOKE` descritos no §5.2 (`plans`, `audit_logs`, `appointment_status_history`, `payment_webhook_events`), a migration inicial aplica `REVOKE ALL ON refresh_tokens FROM app_user;`.
2. **Criação segura e idempotente de papéis em `docker/postgres/init/00-roles.sh`:**
   - **Motivo:** Interpolação direta de `${APP_DB_PASSWORD}` em SQL dentro de heredoc pode quebrar ou abrir brecha caso a senha contenha aspas simples ou caracteres especiais.
   - **Ação:** Passagem de variáveis via `psql -v` com `format('... %L ...', :'var')` e `\gexec`, garantindo quoting seguro e idempotência (`WHERE NOT EXISTS`).
3. **Normalização de fim de linha (LF) via `.gitattributes`:**
   - **Motivo:** Em hosts Windows com `core.autocrlf=true`, scripts `.sh` montados em contêineres Alpine falham com CRLF (`\r`).
   - **Ação:** `.gitattributes` fixa `eol=lf` para `.sh`, `.py`, `.sql`, `.yml`, `.ts`, `.tsx`, `Dockerfile` e `Caddyfile`.
4. **Hardening de `resolve_clinic_slug`:**
   - **Motivo:** Funções `SECURITY DEFINER` devem qualificar tabelas com schema explícito e fixar `search_path`.
   - **Ação:** `FROM public.clinics c` com `SECURITY DEFINER SET search_path = public`. Nota operacional (§17.5/§17.6): em bancos gerenciados onde o dono da função não for `SUPERUSER` nem tiver `BYPASSRLS`, `FORCE ROW LEVEL SECURITY` em `clinics` exigiria conceder `BYPASSRLS` ao dono ou usar uma role proprietária adequada.

---

## ADR-003 — Topologia de Rede no Docker Compose (Fase 2)

- **Contexto:** O `SPEC.md` §11.4 define a rede `backend` como `internal: true` e observa que `api` e `worker` precisam de egress externo para Asaas, WhatsApp Cloud API e SMTP.
- **Decisão:**
  - `db` e `redis` permanecem exclusivamente na rede `backend` (`internal: true`), sem exposição de portas em `docker-compose.yml`.
  - `migrate` conecta-se à rede `backend`.
  - `api` e `worker` conectam-se às redes `[backend, web]` para permitir egress seguro às integrações externas.
  - Em `docker-compose.override.yml` (ambiente de desenvolvimento), todas as portas publicadas vinculam-se estritamente a `127.0.0.1` (`5432`, `6379`, `8000`, `3000`). O serviço `frontend` expõe a porta `3000` sem sobrescrever `/app/node_modules` por volume, preservando o runtime `standalone` na Fase 2 (hot-reload de desenvolvimento será ajustado na Fase 4).

---

## ADR-004 — Endpoints de Saúde em `/` e `/api/v1` (Fase 2)

- **Contexto:** O §9.3 lista `/health/live` e `/health/ready` sob o prefixo `/api/v1`, enquanto o `Dockerfile` (§11.2) e os critérios de aceite da Fase 2 (§14) verificam `http://localhost:8000/health/live` e `http://localhost:8000/health/ready` na raiz.
- **Decisão:** Expor ambos os caminhos (`/health/live`, `/health/ready` e `/api/v1/health/live`, `/api/v1/health/ready`) apontando para os mesmos handlers de saúde, garantindo compatibilidade tanto com probes de infraestrutura quanto com clientes versionados OpenAPI.

---

## ADR-005 — Criptografia de Campos Sensíveis e Rotação de Chaves (Fase 2)

- **Contexto:** `patients.birth_date_enc` e `patients.notes_enc` são armazenados como `bytea` criptografado com AES-256-GCM (`EncryptedBytes`) e prefixo de versão para rotação (`§5`).
- **Decisão:**
  - Envelope binário versionado: `b"<key_id>:" + nonce(12 bytes) + ciphertext + gcm_tag(16 bytes)`, utilizando `key_id.encode("ascii")` como Associated Authenticated Data (AAD) no AES-256-GCM para impedir adulteração/downgrade do identificador de chave.
  - `DATA_ENCRYPTION_KEY` define a chave primária padrão (`v1`, 32 bytes em base64). Opcionalmente, `DATA_ENCRYPTION_KEYS` (JSON mapeando `key_id -> base64_32_bytes`) e `DATA_ENCRYPTION_ACTIVE_KEY_ID` habilitam múltiplas chaves simultâneas para rotação sem downtime (novas gravações usam a chave ativa; leituras descriptografam pelo prefixo).
  - Em `ENV=staging|production`, a aplicação falha ao iniciar (`ValidationError`) caso qualquer segredo esteja ausente, contenha placeholders (`change-me*`, `base64-32-bytes`, `Dev@12345`), tenha entropia/tamanho insuficiente (`JWT_SECRET < 64` chars, `DATA_ENCRYPTION_KEY != 32 bytes`) ou reutilize senhas entre papéis do Postgres. Em `ENV=development|test`, placeholders do `.env.example` disparam warning estruturado e usam chave efêmera determinística local apenas para viabilizar o boot via `cp .env.example .env`.
  - `patients.birth_date_enc` armazena string ISO-8601 (`YYYY-MM-DD`) via `EncryptedBytes(TypeDecorator[str])`.

---

## ADR-006 — Pool de Conexões, Migrations e Índices Complementares (Fase 2)

- **Contexto:** Compatibilidade futura com PgBouncer em modo transaction (§13.1), separação rigorosa de papéis e prevenção de scans em FKs e consultas RLS.
- **Decisão:**
  - `backend/alembic/env.py` usa exclusivamente `MIGRATION_DATABASE_URL` (`POSTGRES_USER`), nunca `app_user` ou `app_platform`.
  - Engines `tenant` e `platform` configurados com `pool_pre_ping=True`, `pool_recycle=1800`, tamanhos configuráveis e `statement_cache_size=0` configurável (`DB_STATEMENT_CACHE_SIZE`, padrão `0`) para compatibilidade imediata com PgBouncer transaction pooling.
  - A migration `0001_initial_schema` reproduz integralmente todo o §5.2 (`btree_gist`, `citext`, `pgcrypto`, tabelas, constraints `CHECK` e `EXCLUDE USING gist`, triggers `forbid_mutation`, `resolve_clinic_slug`, RLS + `FORCE RLS`, grants) com uma instrução SQL por `op.execute(...)` (exigência do protocolo de prepared statements do `asyncpg`), e adiciona índices em chaves estrangeiras e índices compostos iniciando por `clinic_id` (`clinics(plan_id)`, `subscriptions(plan_id)`, `invoices(subscription_id)`, `professional_services(clinic_id, service_id)`, `schedule_blocks(clinic_id, professional_id, starts_at)`, `patient_consents(clinic_id, patient_id, purpose)`, `appointments(clinic_id, service_id)`, `appointments(clinic_id, room_id)`, `notification_outbox(clinic_id, status, next_attempt_at)`, `notification_outbox(appointment_id)`).
  - Definido tipo customizado `CIText(UserDefinedType[str])` em `app/database/types.py`, evitando dependência externa não mantida.

---

## ADR-007 — Stubs Executáveis de Worker e Frontend na Fase 2

- **Contexto:** Os critérios de aceite da Fase 2 (§14) exigem `docker compose up -d --build` e `docker compose ps` com `db`, `redis`, `api`, `worker` e `frontend` no estado `healthy`.
- **Decisão:** Entregar entrypoint funcional de worker ARQ (`app/workers/run.py` e `app/workers/healthcheck.py` validando conectividade com Redis/Postgres) e scaffold mínimo de Next.js (`frontend/` com `output: "standalone"` e `/api/health`) na Fase 2. O `HEALTHCHECK` do frontend usa `http://127.0.0.1:3000/api/health` porque o servidor standalone Next.js escuta em IPv4 (`0.0.0.0:3000`) enquanto o `wget` do BusyBox no Alpine resolve `localhost` para `::1` primeiro.

---

## ADR-008 — Remediação de CVEs e Lockfiles Exatos (Fase 2)

- **Contexto:** A execução de `pip-audit` e `npm audit` durante a verificação da Fase 2 identificou vulnerabilidades conhecidas em `cryptography 46.0.7` e em `next@15.5.7` / `postcss` transitivo.
- **Decisão:**
  - Backend: fixado `cryptography>=50.0.0` em `backend/requirements.in` e compilados `backend/requirements.txt` (`cryptography==51.0.1`, `fastapi==0.165.0`, `alembic==1.20.1`, `asyncpg==0.32.0`, etc.) e `backend/requirements-dev.txt` via `pip-compile` em Python 3.12 (`pip-audit`: `No known vulnerabilities found`).
  - Frontend: atualizado para `next@16.5.1` e `eslint-config-next@16.5.1` (com flat config nativa em `frontend/eslint.config.mjs` e `jsx: "react-jsx"` em `frontend/tsconfig.json`), gerado `frontend/package-lock.json` via `npm install --package-lock-only` (`npm audit`: `found 0 vulnerabilities`).
  - Cliente Redis compartilhado centralizado em `app/database/redis.py` (`create_redis_client`) usando `ConnectionPool.from_url` + `Redis(..., auto_close_connection_pool=True)` para eliminar duplicação e atender `mypy --strict`.

---

## ADR-009 — Independência de Superusuário para `resolve_clinic_slug` e Grants `0002` (Fase 2)

- **Contexto:** Na migration `0001`, `resolve_clinic_slug(citext)` (`SECURITY DEFINER`) pertencia ao `POSTGRES_USER`, que no Docker é superusuário e ignora `FORCE ROW LEVEL SECURITY` em `clinics`. Em bancos gerenciados (RDS, Cloud SQL, DigitalOcean), o usuário de migrations não é superusuário e a função retornaria 0 linhas. Além disso, `payment_webhook_events` e `refresh_tokens` devem permanecer inacessíveis ao papel `app_user`.
- **Decisão:**
  - Migration `0002_grants_and_slug_resolver` aplica `REVOKE ALL ON refresh_tokens, payment_webhook_events FROM app_user;`.
  - Criado o papel `clinic_resolver` (`NOLOGIN NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE NOINHERIT`), em `docker/postgres/init/00-roles.sh` e de forma idempotente na migration `0002`, recebendo apenas `USAGE ON SCHEMA public` e `SELECT` estrito nas 11 colunas públicas de `clinics`.
  - Transferida a propriedade de `resolve_clinic_slug(citext)` para `clinic_resolver`, revogando `EXECUTE FROM PUBLIC` e mantendo `EXECUTE` apenas para `app_user` e `app_platform`.

---

## ADR-010 — Diretrizes de Next.js 16 para a Fase 4

- **Contexto:** O frontend foi inicializado com `next@16.5.1` (para eliminar CVEs de versões anteriores).
- **Decisão:** Na Fase 4, o arquivo de interceptação de borda para roteamento de subdomínios `{slug}.dominio` (substituto do antigo `middleware.ts`, seguindo a convenção vigente do Next 16) e as APIs assíncronas de request (`cookies()`, `headers()`, `params`, `searchParams`) deverão seguir estritamente a documentação oficial do Next.js 16, que prevalece sobre qualquer skill que assuma versões anteriores.

---

## ADR-011 — Rotação Atômica de Refresh Token, Janela de Concorrência e Cookies (Bloco 3A)

- **Contexto:** Múltiplas abas do navegador podem disparar `POST /auth/refresh` simultaneamente com o mesmo refresh token antes que o novo cookie seja persistido, gerando falso positivo de reuso malicioso.
- **Decisão:**
  - `AuthRepository.get_refresh_token_for_update` executa `SELECT ... FOR UPDATE` sobre `refresh_tokens` na transação de rotação, serializando requisições concorrentes para o mesmo `token_hash`.
  - Se `rotated_at` já estiver preenchido dentro da janela de tolerância (`REFRESH_GRACE_WINDOW_SECONDS = 10` s), o endpoint responde `401 refresh_in_progress` **sem** revogar `family_id`.
  - Qualquer reapresentação após a janela de 10 s revoga toda a `family_id` e registra `auth.refresh_reuse_detected` em `audit_logs` (sem PII).
  - Flag `Secure` do cookie `refresh_token` (`HttpOnly; SameSite=Strict; Path=/api/v1/auth`) é controlada por `COOKIE_SECURE` (padrão `true` fora de `ENV=development`).
  - `X-Forwarded-For` no rate limiting só é considerado quando o peer TCP direto pertence a `TRUSTED_PROXIES`.

---

## ADR-012 — Estratégia Única de Confiança no Proxy e Hardening de Autenticação (Bloco 3A.1)

- **Contexto:** A auditoria independente do Bloco 3A apontou: (F-01) `backend/Dockerfile` usava `--proxy-headers --forwarded-allow-ips=*`, permitindo que o Uvicorn sobrescrevesse `scope["client"]` antes de `extract_client_ip()` validar `TRUSTED_PROXIES`; (F-02) `SlidingWindowRateLimiter` não tratava `RedisError`, retornando `500`; (F-03) `AuthService.login` lia `users` sem lock de linha, causando lost updates em `failed_login_count` sob concorrência; (F-04) `users.permissions` usava coerção `bool(v)` (`bool("false") == True`).
- **Decisão:**
  - **F-01 (Proxy trust):** Removidas as flags `--proxy-headers` e `--forwarded-allow-ips=*` do `CMD` do Uvicorn em `backend/Dockerfile`. O Uvicorn mantém `request.client` como o IP TCP real do peer, e `extract_client_ip(request, settings.TRUSTED_PROXIES)` passa a ser a única fonte de verdade tanto para o rate limiter quanto para `audit_logs` (validando `peer_ip` contra `TRUSTED_PROXIES` e percorrendo `X-Forwarded-For` da direita para a esquerda).
  - **F-02 (Redis fail-closed 503):** Adicionada `ServiceUnavailableError` (`503`, `service_unavailable`, `application/problem+json` com `request_id`) em `app/core/errors.py` e captura explícita de `redis.exceptions.RedisError` (`ConnectionError`, `TimeoutError`, etc.) em `SlidingWindowRateLimiter.check()` com log estruturado seguro (sem credenciais/URLs).
  - **F-03 (Lockout concorrente):** `AuthRepository.get_user_by_email(..., for_update=True)` aplica `SELECT ... FOR UPDATE` em `AuthService.login`, serializando incrementos de `failed_login_count` e aplicação de `locked_until` na mesma transação.
  - **F-04 (`users.permissions` estrito e contrato de escopo 3B/3C):** Extraído `parse_user_permissions` em `app/api/deps.py` exigindo `isinstance(key, str) and isinstance(value, bool)` (ignorando valores não booleanos com warning estruturado, preservando fallback `False`). Nos blocos 3B/3C, toda ação `*_OWN` sobre recursos de profissional deverá continuar exigindo verificação explícita de posse via `belongs_to_professional(user, resource)` além da checagem de papel/permissão.

---

## ADR-013 — Avaliação de Sessões em `get_current_user` + `get_tenant_session` e Cobertura Async (Bloco 3A.1)

- **Contexto:** (F-06) Endpoints autenticados com `get_current_user` + `get_tenant_session` podem abrir duas sessões de banco quando `get_current_user` cria sua própria sessão em vez de compartilhar uma sessão por request. Adicionalmente, (F-05) a auditoria observou cobertura reportada de ~45% em `app/services/auth.py` sob o tracer padrão do `coverage.py` no Python 3.12.
- **Decisão:**
  - **F-06 (Sessão por request):** Mantido o desenho atual no Bloco 3A.1 para preservar compatibilidade total com `dependency_overrides` e isolamento entre `app_platform` (`super_admin`) e `app_user` (`RLS`). Nos blocos 3B+, caso o perfil de latência justifique, a unificação deverá usar cache request-scoped (ex.: `request.state` ou dependência compartilhada de sessão `app_user` já com `SET LOCAL app.current_clinic_id`) sem misturar sessões `app_platform` e `app_user`.
  - **F-05 (Cobertura Python 3.12):** Investigação confirmou que o valor de ~46% ocorria pelo tracer padrão (`ctrace`) do `coverage.py` em corrotinas `async` no Python 3.12. Executando com `COVERAGE_CORE=sysmon`, `app/services/auth.py` alcançou **97%** de cobertura real (apenas 3 linhas não exercitadas: reset de lockout expirado e ramo de token expirado).

---

## ADR-014 — Escopo RBAC por Profissional em `GET /api/v1/availability` (Bloco 3C.2.1)

- **Contexto:** A auditoria do Bloco 3C.2 apontou que um usuário com `Role.PROFESSIONAL` e permissão `Action.CATALOG_READ` conseguia consultar a disponibilidade de outro profissional da mesma clínica, expondo indiretamente a agenda/ocupação de colegas.
- **Decisão:** Em `backend/app/api/v1/availability.py`, além de `require_clinic_permission(Action.CATALOG_READ)`, quando `user.role == Role.PROFESSIONAL` é obrigatório validar `belongs_to_professional(user, professional_id)`, retornando HTTP `403` caso contrário. `clinic_admin` e `receptionist` autorizados continuam podendo consultar qualquer profissional da clínica.

---

## ADR-015 — Grade Fixa de Slots Ancorada no Expediente Original (Bloco 3C.2.1)

- **Contexto:** A versão inicial reiniciava o cursor de geração de slots a partir do fim de bloqueios ou agendamentos (`win_start`), deslocando a grade quando um bloqueio terminava fora de um múltiplo de `slot_step_minutes`.
- **Decisão:** Candidatos de horário passam a ser gerados estritamente como `original_window_start + k * slot_step_minutes` (`k >= 0`) em `generate_grid_slots_for_window` (`backend/app/services/scheduling_rules.py`). O término de bloqueios ou agendamentos nunca desloca a grade.

---

## ADR-016 — Fonte Única de Regras Temporais e Intervalos Semiabertos `[start, end)` (Bloco 3C.2.1)

- **Contexto:** Para evitar divergência entre o cálculo de disponibilidade (`AvailabilityService`, 3C.2) e a validação transacional de criação/reagendamento (`BookingService`, 3C.3), as regras de domínio precisam existir em um único módulo puro.
- **Decisão:** Criado `backend/app/services/scheduling_rules.py` contendo `intervals_overlap`, `validate_booking_interval` e `generate_grid_slots_for_window`, utilizando intervalos semiabertos `[start, end)` (adjacência permitida, alinhada ao operador `tstzrange('[)')` do PostgreSQL) e diferenciando explicitamente `mode="normal"` (alinhado à grade + `duration + buffer` dentro do expediente) de `mode="walk_in"` (alinhamento dispensado e buffer não restringe o fim do expediente, mas conflitos com bloqueios/agendamentos continuam verificados).

---

## ADR-017 — Política Explícita de Horário de Verão (DST) (Bloco 3C.2.1)

- **Contexto:** Transições de horário de verão (ex.: `America/New_York` em `2027-03-14` e `2027-11-07`) produzem horários locais inexistentes (gap) ou duplicados (ambiguous `fold=0`/`fold=1`).
- **Decisão:** Na conversão de janelas de expediente em `AvailabilityService`, o início da janela ambígua usa `fold=0` (primeira ocorrência), o término da janela ambígua usa `fold=1` (segunda ocorrência, garantindo cobertura completa do expediente sem perda de horas) e horários inexistentes usam `nonexistent_policy="shift_forward"`, mantendo a ordenação monotônica em UTC e sem duplicatas.
  - **Adendo (Bloco 3C.2.2 — Ancoragem sob `shift_forward` e saltos de 30 min):** Quando `original_window_start` cai em um horário local inexistente (gap de spring-forward), `local_wall_time_to_utc(..., nonexistent_policy="shift_forward")` desloca o instante inicial para o instante real equivalente após o salto (ex.: `+60 min` em `America/New_York`, `America/Santiago`, `Australia/Sydney`; `+30 min` em `Australia/Lord_Howe`). A grade fixa `original_window_start + k * slot_step_minutes` passa a ser ancorada nesse instante UTC deslocado, garantindo zero duplicatas, zero sobreposição e aceitação idêntica por `validate_booking_interval` na criação do agendamento. No sentido inverso (criação direta pelo staff com horário local inexistente), `nonexistent_policy="raise"` rejeita o horário inexistente.

---

## ADR-018 — Cache Versionado no Redis para Disponibilidade (`v{pv}:cv{cv}`) (Bloco 3C.2.1)

- **Contexto:** A invalidação por `scan_iter`/`delete` era custosa e não cobria mutações de configuração da clínica (`timezone`, `slot_step_minutes`, `min_booking_notice_minutes`, `booking_horizon_days`) ou catálogo de serviços.
- **Decisão:** Adotadas chaves versionadas `avail:{clinic_id}:{professional_id}:v{pv}:cv{cv}:{service_id}:{YYYY-MM-DD}` com TTL de 30 s, indexadas pelos contadores `avail:ver:prof:{clinic_id}:{professional_id}` e `avail:ver:clinic:{clinic_id}` (sem TTL, incrementados via `INCR` **pós-commit** nas rotas de clínica, catálogo e profissionais). Se qualquer contador estiver ausente no Redis (ex.: restart/eviction), a leitura faz bypass seguro para o PostgreSQL em vez de ler/escrever versões potencialmente defasadas. O cache é usado exclusivamente na leitura (`GET /availability`), nunca para decidir conflito em escrita.

---

## ADR-019 — Semântica de Sala no Motor de Disponibilidade (Bloco 3C.2.1)

- **Contexto:** Agendamentos podem opcionalmente ocupar uma sala (`room_id`), cuja restrição de exclusividade é garantida no PostgreSQL (`EXCLUDE USING gist`).
- **Decisão:** O endpoint `GET /api/v1/availability` continua calculando disponibilidade por `(professional_id, service_id)` sem exigir `room_id`, mantendo o contrato do §7.4. A validação e exclusividade de sala permanecem na etapa de agendamento (`BookingService`, Bloco 3C.3) e na constraint `EXCLUDE` do PostgreSQL.

---

## ADR-020 — Avaliação de Índice Composto Parcial em `appointments` (Bloco 3C.2.2)

- **Contexto:** Avaliado em `db-test` (`10.415` agendamentos distribuídos entre 20 profissionais, com `400` agendamentos no profissional-alvo em jan/2027 e mix de status, executando como `app_user` com RLS e `ANALYZE`) se o índice candidato `(clinic_id, professional_id, starts_at) INCLUDE (occupied_until) WHERE status NOT IN ('cancelado', 'nao_compareceu')` traria ganho frente aos índices existentes.
- **Medição (Baseline vs Candidato):**
  - **1 dia (`rows=11`):** Baseline (`ix_appointments_professional_starts`) = `7` buffers (`0.118 ms`) vs Candidato = `7` buffers (`0.147 ms`).
  - **7 dias (`rows=73`):** Baseline = `10` buffers (`0.201 ms`) vs Candidato = `10` buffers (`0.203 ms`).
  - **31 dias (`rows=320`):** Baseline = `15` buffers (`0.328 ms`) vs Candidato = `16` buffers (`0.285 ms`).
- **Decisão:** **Não criar** o índice candidato nesta etapa. O índice existente `ix_appointments_professional_starts` já atende a consulta com `Bitmap Index Scan`, zero `Seq Scan` e consumo idêntico de buffers (~7–15 blocos), enquanto `appointments` já possui 6 índices B-tree e 2 constraints GiST (`EXCLUDE`). Um 9º índice aumentaria o custo de escrita em `INSERT`/`UPDATE` sem redução de I/O. Mantido teste automatizado de regressão de plano (`EXPLAIN`) garantindo ausência de `Seq Scan`.

---

## ADR-021 — Inicialização Atômica de Contadores de Versão Redis e `volatile-lru` (Bloco 3C.2.2)

- **Contexto:** Contadores `avail:ver:clinic:{cid}` e `avail:ver:prof:{cid}:{pid}` ausentes após `FLUSHALL` ou eviction disparavam bypass na leitura e precisam ser inicializados com segurança sem colidir com chaves de cache ainda existentes no Redis.
- **Decisão:**
  - Na escrita após MISS (`AvailabilityCache._ensure_versions_for_write`), os contadores são inicializados atomicamente via `SET key <seed> NX` seguido de `GET`, eliminando condições de corrida entre requisições concorrentes.
  - O valor inicial usa `time.time_ns()` (nunca `0` fixo): se um contador sofrer eviction ou remoção enquanto chaves antigas (`v{old}:cv{old}`) ainda estiverem no Redis, a reinicialização gera um número estritamente inédito em nanossegundos, impedindo reuso acidental de dados obsoletos.
  - Configurado `--maxmemory-policy volatile-lru` nos serviços `redis` e `redis-test` (`docker-compose.yml` e `docker-compose.override.yml`), garantindo que sob pressão de memória apenas chaves com TTL (slots de 30 s e rate limit) sejam candidatas a eviction, preservando os contadores sem TTL.

---

## ADR-022 — Fusos Brasileiros como Caso Real e Fusos Sintéticos para DST (Bloco 3C.2.3)

- **Contexto:** O Brasil não adota horário de verão desde o Decreto 9.772/2019, mas o motor de disponibilidade precisa permanecer preparado para eventual retorno por novo decreto.
- **Decisão:**
  - Os fusos brasileiros (`America/Sao_Paulo` como padrão de `clinics.timezone`, `America/Manaus`, `America/Rio_Branco` e `America/Noronha`) constituem o **caso de uso real** do sistema, validados em `ClinicUpdateRequest` contra `zoneinfo.available_timezones()` e garantidos sem deslocamento de slots em 2027 (offset constante o ano todo, independentemente do fuso do cliente).
  - Fusos externos com DST ativo em 2027 (`America/New_York`, `America/Santiago`, `Australia/Sydney`, `Australia/Lord_Howe`) e as transições históricas brasileiras de 2018/2019 (`America/Sao_Paulo`) existem exclusivamente como suíte sintética/histórica para validar o comportamento do motor caso o Brasil volte a adotar DST.

---

## ADR-023 — Medição de `EXPLAIN` com Histórico Longo de 3 Anos (Bloco 3C.2.3)

- **Contexto:** Medido em `db-test` (`19.851` agendamentos totais, sendo `14.800` no profissional-alvo: `14.400` distribuídos em 36 meses anteriores + `400` em jun/2027, como `app_user` com RLS e `ANALYZE`) o plano da query atual de `AvailabilityRepository.list_active_appointment_intervals` (sem limite inferior em `starts_at`).
- **Medição observada (sem alteração de query/índice):**
  - `1d` (`rows=11`): `Seq Scan on appointments`, `Rows Removed by Filter: 19840`, `Buffers: shared hit=485`, `Execution Time: 3.647 ms`.
  - `7d` (`rows=73`): `Seq Scan on appointments`, `Rows Removed by Filter: 19778`, `Buffers: shared hit=485`, `Execution Time: 3.202 ms`.
  - `31d` (`rows=312`): `Seq Scan on appointments`, `Rows Removed by Filter: 19539`, `Buffers: shared hit=485`, `Execution Time: 3.246 ms`.
- **Decisão (opções para aprovação):** Query e índices mantidos inalterados no 3C.2.3. Como há degradação clara para `Seq Scan` quando o histórico do profissional cresce (por ausência de limite inferior em `starts_at`), ficam registradas duas opções para decisão antes de alterar código/migration:
  1. **Limite inferior em `starts_at` na query:** adicionar `Appointment.starts_at >= window_start_utc - timedelta(days=1)` (margem segura maior que a duração+buffer máximos de qualquer serviço) permitindo *range scan* estrito em `(professional_id, starts_at)`.
  2. **Índice parcial com `occupied_until`:** criar índice parcial `(clinic_id, professional_id, occupied_until)` `WHERE status NOT IN ('cancelado', 'nao_compareceu')` ou índice GiST em `(professional_id, tstzrange(starts_at, occupied_until, '[)'))`.
  - **Atualização (Bloco 3C.2.4 — Opção 1 aprovada e mantida):** Implementado o teto global `MAX_APPOINTMENT_SPAN = timedelta(hours=24)` em `scheduling_rules.py` (`validate_appointment_span` + `validate_booking_interval`), `CheckConstraint` `ck_appointments_max_span_24h` (`occupied_until - starts_at <= INTERVAL '24 hours'`, migration `0003_appointment_max_span_check`, `0` linhas inválidas existentes, `upgrade -> downgrade -> upgrade` validado) e limite inferior `Appointment.starts_at > window_start_utc - MAX_APPOINTMENT_SPAN` em `AvailabilityRepository`. Em seed realista (`238.896` agendamentos, `40` profissionais, `3` clínicas, alvo `9.300` = `3.89%`), o plano migrou de `BitmapAnd` (`429` buffers, `3.775–7.222 ms`) para `Index Scan using ix_appointments_professional_starts` (`5–14` buffers, **-96.7% a -98.8% I/O**, `0.115–0.232 ms`, **31x–50x mais rápido**), com equivalência matemática provada por testes automatizados.

---

## ADR-024 — Ciclo de Vida do Pool Redis via `Redis.from_pool` (Bloco 3C.2.4)

- **Contexto:** Após remover `auto_close_connection_pool=True` no 3C.2.3, era necessário comprovar que `await client.aclose()` no `lifespan` efetivamente desconectava o `ConnectionPool` sem gerar warnings.
- **Decisão:** Migrado `create_redis_client` em `backend/app/database/redis.py` para `aioredis.Redis.from_pool(pool)` (`redis==5.3.1`). Validado via `CLIENT LIST` no `redis-test` dentro do `lifespan(app)` real que `await client.aclose()` encerra as conexões TCP no servidor Redis, é idempotente em chamadas repetidas e emite `0` warnings.

---

## ADR-025 — Diagnóstico da Origem da Base IANA (`zoneinfo` vs `tzdata`) (Bloco 3C.2.4)

- **Contexto:** Verificado dentro de `api-dev` que `zoneinfo.TZPATH` inicia em `/usr/share/zoneinfo` (existente, contendo `America/Sao_Paulo`) com `PYTHONTZPATH=None`, tendo prioridade sobre o pacote Python `tzdata==2026.6` (`IANA_VERSION=2026f`).
- **Decisão:** Estratégia atual mantida sem alteração automática (conforme regra do 3C.2.4), ficando registradas para decisão do responsável as opções: (a) manter `/usr/share/zoneinfo` do SO como primário com `tzdata` de fallback; (b) definir `PYTHONTZPATH=""` ou apontar `PYTHONTZPATH` para o pacote `tzdata` para reprodutibilidade estrita por `requirements.txt`; ou (c) remover `tzdata` do SO na imagem.

---

## ADR-026 — Isolamento de Contexto Docker e Segredos em Runtime (`.dockerignore`)

- **Contexto:** Sem `.dockerignore` por serviço, o `COPY . .` dos Dockerfiles incluía `node_modules`, `.next`, caches locais e eventuais arquivos `.env*` locais no contexto de build (725+ MB no frontend), gerando risco de vazamento de segredos na imagem e lentidão no build.
- **Decisão:**
  - Adicionados `frontend/.dockerignore` e `backend/.dockerignore` excluindo dependências locais, artefatos de build/cache, `.git` e qualquer `.env` / `.env.*` (preservando `.env.example`, `package-lock.json`, `next.config.ts`, `tests/`, `alembic/`, `scripts/`, `requirements*.txt` e `pyproject.toml`).
  - **Segredos apenas em runtime:** credenciais e segredos (`JWT_SECRET`, senhas de banco/Redis, chaves de criptografia) entram nos contêineres exclusivamente via `env_file` / `environment` do Docker Compose em tempo de execução, nunca via `COPY` ou `ARG`/`ENV` na imagem.
  - **`NEXT_PUBLIC_API_URL` no build:** `NEXT_PUBLIC_API_URL` é uma variável pública injetada via `ARG`/`ENV` no estágio de build do Next.js (`frontend/Dockerfile`) e embutida no bundle gerado; qualquer alteração nessa URL exige rebuild da imagem `frontend`.

---

## ADR-027 — Normalização de URL `/api/v1`, Erros em `pt-BR` e Conta de Plataforma sem Clínica (Bloco 4.1.4)

- **Contexto:** Quando `NEXT_PUBLIC_API_URL` incluía o sufixo `/api/v1` (ex.: `http://localhost:8000/api/v1`), `buildApiUrl("/api/v1/auth/login")` gerava `/api/v1/api/v1/auth/login`, causando `404 Not Found` no FastAPI e exibindo `"Not Found"` em inglês na UI. Além disso, contas `super_admin` possuem `clinic_id = null` e não devem acessar telas operacionais de clínica.
- **Decisão:**
  - `buildApiUrl` (`frontend/src/lib/env.ts`) é o ponto único de construção de URL e remove duplicação de `/api/v1` quando `NEXT_PUBLIC_API_URL` já termina em `/api/v1` (com ou sem barra final).
  - `parseProblemDetail` e `ApiClient` (`frontend/src/lib/apiClient.ts`) garantem mapeamento integral para mensagens em português brasileiro (nunca expondo textos técnicos crus em inglês como `"Not Found"` ou `"Internal Server Error"`).
  - Quando `/api/v1/auth/me` retorna `clinic_id === null` (ex.: `super_admin`), `AppShell` exibe uma tela dedicada informando que a conta é da plataforma e oferecendo apenas o botão `"Sair"`, sem acionar refresh nem logout automático.

---

## ADR-028 — Seed de Desenvolvimento Idempotente e Guarda de Ambiente (`scripts/seed_dev.py`)

- **Contexto:** Para validar login de clínicas, catálogo, profissionais, pacientes e disponibilidade contra o FastAPI real em desenvolvimento sem usar dados reais ou `super_admin`, é necessário um script de seed reproduzível e seguro.
- **Decisão:**
  - **Guarda obrigatória de ambiente:** `scripts/seed_dev.py` valida `ENV in ("development", "test")` antes de inicializar qualquer engine/sessão e encerra com código `1` em `staging` ou `production`.
  - **Segurança de credenciais:** lê `SEED_PASSWORD` do ambiente (mínimo 10 caracteres validados por `validate_password_strength`), aplica `hash_password` (Argon2id) e nunca imprime ou registra a senha em logs/saída.
  - **Idempotência e atomicidade:** executa via `platform_sessionmaker` (`app_platform`, `BYPASSRLS`) em transação única com upsert por chaves naturais (`Plan.name`, `Clinic.slug`, `User.email`, `(clinic_id, phone_e164)` em `Patient`, etc.), garantindo contagens estáveis em reexecuções.
  - **Agendamentos:** propositalmente adiados até a conclusão do Bloco 3C.3 para utilizar o `BookingService` oficial.

---

## ADR-029 — Ocultação de Valores de Entrada em Erros de Configuração (`hide_input_in_errors` + `SettingsConfigurationError`)

- **Contexto:** Em falhas de validação de `Settings` (`pydantic.ValidationError`), o Pydantic v2 incluía `input_value={...}` em `str(exc)` e mantém o campo `"input"` em `exc.errors()` com o dicionário bruto do ambiente (incluindo `SEED_PASSWORD`, `JWT_SECRET`, URLs com senha embutida `DATABASE_URL`/`REDIS_URL` e tokens).
- **Decisão:**
  - Configurado `hide_input_in_errors=True` em `Settings.model_config` (`backend/app/config/settings.py`), removendo valores de entrada de `str(exc)`, `repr(exc)` e `traceback.format_exception(exc)`.
  - `exc.errors()` bruto **nunca** deve ser logado ou serializado (por conter `"input"`). `get_settings()` captura `ValidationError` e levanta `SettingsConfigurationError(format_settings_validation_error(exc)) from None` (suprimindo `__context__` e `__cause__`), usando `exc.errors(include_input=False, include_url=False, include_context=False)`.
  - Entrypoints (`scripts/seed_dev.py`, `scripts/create_super_admin.py` e `alembic/env.py`) tratam `SettingsConfigurationError` e `ValidationError` sem expor valores de entrada.
  - Registrado em `docs/DEPLOY.md` o requisito de desativar captura de variáveis locais em futuros coletores de erro.
  - **Nota complementar (lacuna em URLs e opção futura de DSN):** identificou-se que caracteres reservados (`#`, `@`, `/`, `?`, `:`) não codificados em senhas dentro de URLs interpoladas pelo Compose quebravam `urlparse` (ex.: `#` iniciava fragmento, retornando senha `None` e mascarando validações). O validador agora rejeita caracteres reservados não codificados na senha da URL e exige consistência entre a senha avulsa e a senha decodificada da URL em `staging`/`production`. **Opção futura:** montar a DSN por componentes (`URL.create(...)` do SQLAlchemy / parâmetros separados do Redis) diretamente no código Python, eliminando interpolação de senha em string no `docker-compose.yml`.

---

## ADR-030 — ACHADO DE SEGURANÇA: Validação Independente de Senhas Avulsas e URLs em `Settings`

- **Achado:** Em `backend/app/config/settings.py` (`_validate_production_secrets`), quando `MIGRATION_DATABASE_URL`, `DATABASE_URL`, `PLATFORM_DATABASE_URL` ou `REDIS_URL` estavam definidas, a checagem de placeholder/tamanho (`_is_placeholder` e `len < 12`) era executada **apenas** sobre a senha extraída da URL, ignorando `POSTGRES_PASSWORD`, `APP_DB_PASSWORD`, `PLATFORM_DB_PASSWORD` e `REDIS_PASSWORD` caso viessem com `"change-me"` no ambiente.
- **Decisão:**
  - `_validate_production_secrets` passa a validar **independentemente** tanto a senha embutida na URL (quando a URL estiver presente) quanto a senha avulsa (sempre que informada não vazia, ou obrigatória quando a URL estiver ausente).
  - Isolamento hermético garantido também em `tests/unit/test_settings_secret_redaction.py` via limpeza de todas as chaves de `Settings.model_fields` antes de cada teste.

---

## ADR-031 — Bloqueio de Autenticação, Refresh e `/auth/me` para Clínica Suspensa e Trava de Banco de Teste

- **Contexto:** Clínicas com `status = 'suspensa'` ainda conseguiam obter tokens em `POST /api/v1/auth/login`, renovar sessão em `POST /api/v1/auth/refresh` e consultar `GET /api/v1/auth/me`. Além disso, testes de integração sem trava global podiam executar contra o banco de desenvolvimento.
- **Decisão:**
  - **Erro `403 clinic_suspended` (`problem+json`) após autenticação válida:** em `AuthService.login`, a verificação de `Clinic.status == 'suspensa'` ocorre **somente após** `verify_password` bem-sucedido; senhas incorretas continuam retornando `401 authentication_failed` genérico para não vazar o estado da clínica a chamadores não autenticados. Em `AuthService.refresh`, o status da clínica é verificado antes de rotacionar ou emitir novos tokens. Mensagem exibida ao usuário: *"Clínica suspensa. Regularize sua assinatura ou contate o suporte."* Regularização pelo administrador: (1) pagamento pelo link da fatura (`invoices.invoice_url`), com reativação automática via webhook Asaas (Bloco 3F), ou (2) reativação manual pelo Super Admin.
  - **`GET /api/v1/auth/me`:** passa a exigir `require_active_clinic(allow_suspended=False)`, mantendo `get_current_user` + `allow_suspended=True` disponível apenas para rotas explícitas como exportação LGPD (`/patients/{id}/export`) e preservando `super_admin` (`clinic_id=None`).
  - **Trava global de banco de teste (`tests/db_guard.py` + `tests/conftest.py`):** todo teste marcado com `@pytest.mark.integration` valida que `DATABASE_URL`, `PLATFORM_DATABASE_URL`, `MIGRATION_DATABASE_URL` e `SELECT current_database()` apontam exclusivamente para `host='db-test'` e `db='clinic_test'`.
  - **Codificação RFC 3986 de URLs:** `_build_postgres_url` e `REDIS_URL` em `Settings` usam `urllib.parse.quote(..., safe="")` para preservar `#`, `@`, `:`, `/`, `%` e espaço sem perda na decodificação com `unquote`.

---

## ADR-032 — Bloco 3C.3: Agendamentos, Idempotência Transacional, Concorrência e Modelo de Ameaças

- **Contexto:** O Bloco 3C.3 implementa a escrita e leitura de agendamentos (`POST /api/v1/appointments` no 3C.3.1, seguido de listagem, transições de status e reagendamento).
- **Decisões:**
  - **Idempotência transacional (`idempotency_keys`, migration `0004_idempotency_keys`):** tabela dedicada no PostgreSQL com RLS + `FORCE ROW LEVEL SECURITY` e grants para `app_user` e `app_platform`. Armazena `key_hash` (SHA-256) e `request_hash` (SHA-256 do payload canônico) escopados por `(clinic_id, user_id, route, key_hash)`, além de `appointment_id` e `status_code` **sem PII** (no replay, o `AppointmentResponse` é remontado a partir do agendamento). Concorrência com a mesma chave usa `INSERT ... ON CONFLICT DO NOTHING` — requisições paralelas recebem o agendamento criado ou `409 idempotency_in_progress`, nunca duplicata; payload divergente retorna `409 idempotency_conflict`.
  - **Expiração e limpeza (24 h):** chaves expiram após 24 h (`expires_at`, índice `ix_idempotency_keys_expires_at`); chaves expiradas são removidas sob demanda na reutilização da mesma chave e permanecem com limpeza periódica em lote (`DELETE FROM idempotency_keys WHERE expires_at <= now()`) pendente para o Bloco 3E (worker ARQ).
  - **Replay e relógio dedicado:** o replay idempotente devolve `201 Created` (mesmo código da criação original, com o `AppointmentResponse` remontado a partir do registro persistido). O `BookingService` e as rotas `/appointments` usam `get_booking_clock` separado de `get_clock` da autenticação para permitir testes determinísticos de tempo sem afetar a validação `iat`/`exp` do JWT.
  - **Concorrência de horário:** garantida no banco pelas `ExcludeConstraint` (`no_overlap_professional` e `no_overlap_room`) dentro de `SAVEPOINT` (`begin_nested()`), devolvendo ao cliente o código uniforme `409 slot_unavailable` (`problem+json`) e distinguindo a constraint violada apenas em log estruturado interno.
  - **`notification_outbox`:** propositalmente fora do escopo do Bloco 3C.3; permanece como pendência futura para o Bloco 3E (respeitando canal e consentimento ativo em `patient_consents`).
- **Modelo de Ameaças e Mitigações:**
  - *IDOR / Cross-tenant:* `ConfigDict(extra="forbid")` rejeita `clinic_id` no body (`422`); `clinic_id` vem sempre do JWT (`AuthenticatedUser`); `get_tenant_session` aplica `app.clinic_id` + RLS (`404` para IDs externos).
  - *Escalonamento de privilégio:* `is_walk_in=True` exige `Action.APPOINTMENTS_CREATE_WALK_IN` (`403` sem permissão); `require_active_clinic(allow_suspended=False)` bloqueia clínica suspensa mesmo com token antigo (`403 clinic_suspended`).
  - *Replay de `Idempotency-Key`:* escopo por `(clinic_id, user_id, route, key_hash)` impede replay entre clínicas ou usuários distintos.
  - *Exposição de PII:* `AuditService` grava apenas UUIDs, horários e status (sem nome, telefone ou e-mail).

---

## ADR-033 — Bloco 3D: Portal Público, OTP/HMAC, Entrega Desacoplada e `resolve_appointment_token`

- **Contexto:** Planejamento arquitetural e endurecimento de segurança do Portal Público do Paciente (`/api/v1/public/*`, dividido em subblocos 3D.1, 3D.2 e 3D.3). *Nota: este ADR registra decisões arquiteturais aprovadas; cada subbloco só é considerado implementado após sua entrega e validação específicas.*
- **Decisões:**
  - **Token público e notificações (3D.2 / 3D.3):**
    - Gerar token criptográfico de 256 bits (`secrets.token_urlsafe(32)`), persistindo exclusivamente o hash `SHA-256` em `appointments.token_hash`, com `token_expires_at = starts_at`.
    - Nunca expor tokens crus em respostas HTTP de produção/staging (`SPEC.md §8.2`).
    - Utilizar porta desacoplada (`NotificationPort`), com adaptador fake em `development`/`test` (sem exposição em respostas HTTP nem em logs) e integração futura com `notification_outbox` e worker ARQ no **Bloco 3E**.
    - **Exceção transitória para WhatsApp:** disparo síncrono mínimo via WhatsApp Cloud API é permitido **exclusivamente para OTP** no Bloco 3D.2 (condicionado à validação técnica de credenciais, template aprovado e egress de rede); em `production`/`staging`, operar em modo *fail-closed* com HTTP `503` caso não exista canal real configurado. Agendamentos, lembretes e demais notificações não devem ser disparados sincronamente no caminho principal, permanecendo destinados ao Bloco 3E.
  - **OTP e identificação do paciente (3D.2):**
    - OTP de 6 dígitos validado atomicamente durante a criação pública (`POST /public/clinics/{slug}/appointments`, sem endpoint `/otp/verify` separado), com TTL de `300` s, máximo de `5` tentativas e consumo único atômico via Redis Lua.
    - Segredo exclusivo `OTP_HMAC_SECRET` independente de `JWT_SECRET`, usando HMAC-SHA256 com domínio por `(clinic_id, phone_e164)`; chaves Redis sem telefone em texto puro (`otp:{clinic_id}:{phone_hmac}`).
    - Rate limiting deslizante por IP e por `(clinic_id, phone_hmac)`, anti-enumeração (respostas idênticas no `/otp`) e prevenção de replay.
    - Lookup de paciente por `(clinic_id, phone_e164)` dentro da sessão tenant (`app_user`) sob RLS.
    - **Ressalva técnica sobre comparação em Lua:** a comparação de comprimento fixo (64 chars hex) no script Lua evita *early-exit* do operador `==`, mas não constitui garantia criptográfica formal de tempo constante em nível de hardware; a segurança apoia-se na combinação de segredo restrito ao servidor Python, limite de 5 tentativas com `DEL` imediato e rate limiting.
  - **Estados de clínica, teto de OTP e política de `trial` (3D.1 / 3D.2):**
    - `trial`, `ativa` e `inadimplente`: permitidos no portal público (`SPEC.md §4.12`). Em clínicas `trial`, o canal WhatsApp para OTP fica **desabilitado por padrão** (`WHATSAPP_ALLOW_TRIAL_OTP=false`) para evitar custo e abuso antes da assinatura paga.
    - Teto global de OTP por clínica: `OTP_CLINIC_HOURLY_LIMIT` (padrão `50`) e `OTP_CLINIC_DAILY_LIMIT` (padrão `200`) via janela deslizante Redis, emitindo HTTP `429` genérico sem PII e métrica `otp_budget_exceeded_total{clinic}`.
    - Rate limiting de leitura vs escrita/auth: endpoints públicos somente leitura (`GET /public/clinics/{slug}*`) degradam em modo *fail-open* quando o Redis cai; emissão de OTP, criação pública e login/refresh operam estritamente em modo *fail-closed* (`503`).
    - `suspensa`: bloqueada com HTTP `403` (`clinic_unavailable`); slug inexistente retorna HTTP `404` (`clinic_not_found`).
    - Respeitar `plans.max_appointments_month` na criação pública (`NULL` = ilimitado).
  - **Resolução do token público (3D.3 — migration planejada `0005_appointment_token_resolver`):**
    - Função SQL dedicada `public.resolve_appointment_token(p_token_hash text)` `SECURITY DEFINER`, `SET search_path = pg_catalog`, referências totalmente qualificadas (`public.appointments`), `REVOKE ALL FROM PUBLIC` e `GRANT EXECUTE TO app_user`.
    - Role proprietária dedicada `token_resolver` (`NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`) com **`BYPASSRLS` estritamente necessário** para localizar o agendamento sob `FORCE ROW LEVEL SECURITY` antes de `app.clinic_id` estar definido, e privilégio mínimo (`GRANT SELECT (id, clinic_id, token_hash) ON public.appointments`).
    - Retorno estrito a `(appointment_id, clinic_id)` sem PII; toda leitura e mutação subsequente executa exclusivamente via `tenant_sessionmaker` (`app_user`) sob RLS e `FORCE ROW LEVEL SECURITY`.
  - **Hardening transversal de logs e headers (3D.1):**
    - `AccessLogMiddleware` mascara segmentos de token em `/api/v1/public/appointments/<redacted>`.
    - `SecurityHeadersMiddleware` garante `Referrer-Policy: no-referrer` e `Cache-Control: no-store` também nos endpoints públicos sensíveis (`/api/v1/public/appointments/`, `/api/v1/public/clinics/*/otp` e `/api/v1/public/clinics/*/availability`).

---

## ADR-034 — Controle de Concorrência em Agendamentos, Locks Consultivos Ordenados e Prevenção de Deadlock (`40P01`)

- **Contexto:** Sob escrita concorrente no mesmo horário, duas transações simultâneas que passavam pela validação inicial executavam `INSERT INTO appointments` em paralelo; ao inserir nas duas constraints GiST `EXCLUDE` (`no_overlap_professional` e `no_overlap_room`), ambas podiam adquirir entrada no índice e aguardar o XID uma da outra (`ShareLock on transaction`), gerando `40P01 DeadlockDetectedError` (9/30 falhas na medição baseline) e resposta HTTP `500` em vez de `409 slot_unavailable`.
- **Decisões:**
  - **Locks consultivos ordenados (`pg_advisory_xact_lock`):** antes de validar o slot e executar `INSERT`/`UPDATE`, todos os caminhos de escrita (`create_appointment`, `create_portal_appointment`, `reschedule_appointment`) configuram `SET LOCAL lock_timeout` (`BOOKING_LOCK_TIMEOUT_SECONDS=3.0`) e adquirem locks consultivos transacionais determinísticos de 64 bits (`blake2b` com prefixos `"prof:"` e `"room:"`) **deduplicados e ordenados de forma crescente**. Todo caminho que escreva horário, profissional ou sala **deve** seguir a ordem global: (1) `portal_month_limit:{clinic_id}`, (2) advisory locks `prof:`/`room:` ordenados, (3) `SELECT ... FOR UPDATE`.
  - **Reverificação no reagendamento:** após adquirir os advisory locks e o `FOR UPDATE`, `reschedule_appointment` reverifica se `professional_id` e `room_id` permanecem idênticos aos lidos antes do lock; se alterados concorrentemente, aborta com `409 slot_unavailable`.
  - **Rede de segurança e defesa em profundidade:** as constraints GiST `no_overlap_professional` e `no_overlap_room` permanecem ativas; `_persist_new_appointment`, `reschedule_appointment` e aquisição de locks capturam `DBAPIError` para `23P01` (`EXCLUSION_VIOLATION`), `40P01` (`DEADLOCK_DETECTED`), `40001` (`SERIALIZATION_FAILURE`) e `55P03` (`LOCK_NOT_AVAILABLE`), revertem o `SAVEPOINT`, incrementam métricas Prometheus sem PII (`booking_conflicts_total{reason}`, `booking_deadlocks_total`) e retornam `409 slot_unavailable`.



