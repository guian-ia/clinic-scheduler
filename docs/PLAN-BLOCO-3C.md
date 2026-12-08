# Planejamento Técnico — Bloco 3C: Disponibilidade, Agendamento e Máquina de Estados

**Status:** Revisão arquitetural aprovada — **implementação ainda não autorizada**.  
**Branch de referência:** `phase-3b/crud-clinic-catalog-patients`  
**Base normativa:** `docs/SPEC.md` (§3, §4, §5, §7, §9.3, §14, §16) e `docs/DECISIONS.md` (ADR-001 a ADR-013).

---

## 1. Contexto e Situação Atual

O **Bloco 3B** foi concluído e versionado em `phase-3b/crud-clinic-catalog-patients` (com `phase-3a/hardening-security` preservada em `abc6336`). A última validação registrada em `api-dev` obteve **130 testes aprovados**, **86%** de cobertura geral (`COVERAGE_CORE=sysmon`), `ruff check .` limpo, `mypy --strict app` limpo (71 arquivos) e `pip-audit` sem vulnerabilidades.

---

## 2. Objetivo do Bloco 3C

Implementar o **núcleo operacional da agenda interna da clínica**:
1. Cálculo de disponibilidade (`GET /api/v1/availability`) com PostgreSQL como fonte da verdade e Redis como cache opcional (30 s TTL, degradação graciosa).
2. Criação, listagem e detalhamento de agendamentos (`POST/GET /api/v1/appointments`), incluindo encaixes (`is_walk_in`), com garantia transacional contra *double-booking* via constraints GiST `23P01 → 409` em `SAVEPOINT`.
3. Ciclo de vida da consulta: reagendamento transacional, cancelamento com motivo obrigatório, check-in e transições de status (§4.8), com histórico imutável em `appointment_status_history`, auditoria em `audit_logs` e registro atômico na `notification_outbox` (sem worker de envio neste bloco).

---

## 3. Escopo Funcional Revisado

| Item | Classificação | Objetivo & Regras de Negócio (§4) | Atores & Permissões (§3) | Dependências do 3B |
|---|---|---|---|---|
| **3C.1 Disponibilidade** (`GET /availability`) | **Essencial** | Gerar slots em UTC (+ `timezone` da clínica) a cada `slot_step_minutes`, subtraindo `schedule_blocks` e `[starts_at, occupied_until)` de agendamentos ativos (`status NOT IN ('cancelado','nao_compareceu')`), cabendo `duration_minutes + buffer_minutes`. | `clinic_admin`, `receptionist`, `professional` (`CATALOG_READ`, clínica ativa). | `clinics`, `services`, `professionals`, `working_hours`, `schedule_blocks`. |
| **3C.2 Listar e detalhar agenda** (`GET /appointments`, `GET /appointments/{id}`) | **Essencial** | Filtrar por `from`, `to`, `professional_id`, `status` com paginação `limit/offset`. | `clinic_admin` e `receptionist` (`APPOINTMENTS_READ_ALL`); `professional` (`APPOINTMENTS_READ_OWN` + filtro `professional_id = user.professional_id`). | `professionals`, `patients`, `services`, `rooms`, `insurance_plans`. |
| **3C.3 Criar agendamento** (`POST /appointments`) | **Essencial** | Validar `starts_at >= now()` (`422 past_date`), vínculo profissional–serviço, `payment_type='convenio' → insurance_id`, `is_walk_in=true` (`can_create_walk_in`), `SAVEPOINT` capturando `23P01 → 409 slot_unavailable`, gravar `appointment_status_history`, `audit_logs`, `notification_outbox` e invalidar cache. | `clinic_admin`, `receptionist` (`APPOINTMENTS_CREATE`; `APPOINTMENTS_CREATE_WALK_IN` se `is_walk_in=true`). | Todos os cadastros do 3B. |
| **3C.4 Reagendar** (`POST /appointments/{id}/reschedule`) | **Essencial** | Alteração transacional do mesmo registro (`starts_at`, `ends_at`, `occupied_until`, `room_id?`, `reschedule_count += 1`), proibir passado/status terminal (`422`), `SAVEPOINT` `23P01 → 409`, histórico + auditoria + `notification_outbox` + invalidação de cache. | `clinic_admin`, `receptionist` (`APPOINTMENTS_RESCHEDULE`). | `appointments`, `services`, `rooms`. |
| **3C.5 Cancelar** (`POST /appointments/{id}/cancel`) | **Essencial** | Motivo obrigatório (`cancelled_reason`), transição para `cancelado`, histórico + auditoria + `notification_outbox` + invalidação de cache (libera slot). | `clinic_admin`, `receptionist` (`APPOINTMENTS_CANCEL` + `can_cancel_appointments`). | `appointments`, `users.permissions`. |
| **3C.6 Check-in** (`POST /appointments/{id}/check-in`) | **Essencial** | Transição `confirmado → aguardando_atendimento` + histórico + auditoria. | `clinic_admin`, `receptionist` (`APPOINTMENTS_CHECK_IN`). | `appointments`. |
| **3C.7 Transições de status** (`POST /appointments/{id}/status`) | **Essencial** | Validar grafo do §4.8, gravar histórico + auditoria + invalidação de cache quando liberar slot (`nao_compareceu`), e gravar `notification_outbox` **somente** na transição para `confirmado` (se houver canal/consentimento aplicável). | `clinic_admin` (transições operacionais/clínicas); `professional` (`APPOINTMENTS_CLINICAL_STATUS` + `belongs_to_professional`, restrito a `em_atendimento`, `concluido`, `nao_compareceu`). | `appointments`, `professionals`. |
| **3C.8 Cobertura complementar 3B** | **Fora do escopo do 3C** | Ampliação de cobertura de `services/catalog.py` (41%) e `services/users.py` (63%) mantida como atividade separada (apenas antecipar se surgir risco direto ao 3C). | N/A. | Suíte 3B. |

---

## 4. Funcionalidades Fora do Escopo do Bloco 3C

- **Bloco 3D:** Portal público (`/public/clinics/{slug}/*`), OTP, Turnstile, tokens públicos e limite mensal `max_appointments_month`.
- **Bloco 3E:** Fila de espera (`/waitlist`), worker ARQ, processamento/envio efetivo da `notification_outbox` (WhatsApp/E-mail) e expiração automática de `pendente`.
- **Bloco 3F:** Cobrança Asaas, `/billing/*`, `/webhooks/*` e Super Admin (`/platform/*`).
- **Atividade separada:** Cobertura complementar de `PATCH/DELETE` em `services/catalog.py` e `services/users.py`.

---

## 5. Arquitetura Técnica e Estratégia de Cache

- **Camadas:** `router (api/v1) → service → repository → model`, preservando `get_tenant_session`, `require_clinic_permission`, `Clock` e `AuditService`.
- **Serviços previstos:**
  - `AvailabilityService` (`app/services/availability.py`): consulta `clinics`, `services`, `working_hours`, `schedule_blocks` e `appointments` no PostgreSQL (**fonte única da verdade**), calcula slots em `zoneinfo.ZoneInfo(clinic.timezone)` e utiliza Redis apenas como cache com **TTL de 30 segundos**.
  - `BookingService` (`app/services/booking.py`): orquestra criação, reagendamento, cancelamento, check-in e transição de status dentro da transação RLS, usando `SAVEPOINT` (`session.begin_nested()`) para conflitos `23P01` e `SELECT ... FOR UPDATE` para transições/reagendamento.
- **Estratégia de Cache e Degradação Graciosa do Redis (Decisão 2.1):**
  - Chave: `avail:{clinic_id}:{professional_id}:{service_id}:{date_iso}` (TTL = `30` s).
  - Timeout curto nas chamadas de cache Redis; qualquer `RedisError` / `TimeoutError` na leitura ou escrita de cache é capturada, registrada em log estruturado (`structlog.warning`, sem URL/credenciais) e **o `AvailabilityService` calcula diretamente no PostgreSQL** retornando `200`.
  - Invalidação: ao criar, reagendar, cancelar ou transicionar para `nao_compareceu` (e nos bloqueios de agenda), remover as chaves da data afetada (falha de invalidação também logada sem abortar a transação principal; TTL máximo de 30 s limita eventual stale).

---

## 6. Modelo de Dados e Proteção do Histórico

Todas as tabelas necessárias já existem em `0001_initial_schema`:
- `appointments` (com `no_overlap_professional` e `no_overlap_room` via GiST `EXCLUDE`).
- `appointment_status_history` (**append-only**): já protegida no PostgreSQL pelo trigger `status_history_immutable` (`BEFORE UPDATE OR DELETE ON appointment_status_history`) e por `REVOKE UPDATE, DELETE ON audit_logs, appointment_status_history FROM app_user, app_platform;` (migration `0001_initial_schema`). Toda alteração de status grava `from_status`, `to_status`, `changed_by`, `reason` e `changed_at` na mesma transação, garantindo coerência com `appointments.status`.
- `notification_outbox`: já existente com RLS e `FORCE ROW LEVEL SECURITY` para `app_user`.

**Planejamento de Migrations:** nenhuma migration necessária. Apenas confirmar grants de `app_user` sobre `appointments`, `appointment_status_history` e `notification_outbox` em `db-test`.

---

## 7. Contrato da Transactional Outbox (`notification_outbox`)

Inspeção de `app/models/operations.py`, `0001_initial_schema.py` e `docs/SPEC.md` (§9.1) confirmou compatibilidade integral com a separação entre **histórico operacional** (`appointment_status_history`, que registra todas as transições) e **comunicação ao paciente** (`notification_outbox`):
- **Eventos que geram registros na Outbox (na mesma transação):**
  - `appointment.created` (template `appointment_confirmation_request`)
  - `appointment.rescheduled` (template `appointment_rescheduled`)
  - `appointment.cancelled` (template `appointment_cancelled`)
  - `appointment.status_changed`: **somente** na transição para `confirmado` (quando aplicável e comunicável ao paciente).
- **Eventos exclusivamente operacionais (sem registro na Outbox):**
  - `aguardando_atendimento`, `em_atendimento`, `concluido` e `nao_compareceu` (este último até existir regra de negócio explícita). Continuam registrados em `appointment_status_history` e `audit_logs`.
- **Regras de geração e consentimento (§9.1):**
  - Respeitar `channel IN ('whatsapp','email')` e consentimentos ativos em `patient_consents` (`whatsapp_lembretes`, `email_lembretes`); caso não exista canal configurado ou consentido, **não** criar registros artificiais na `notification_outbox`.
  - Preservar `dedupe_key` determinística (`appt:{id}:{evento}:{canal}:v{reschedule_count}:{status}`), `payload` sem PII desnecessária, sem worker/envio e sem alteração de schema ou RLS neste bloco.

---

## 8. Matriz de Permissões RBAC (Alinhada ao SPEC §3 e `core/rbac.py`)

| Operação / Endpoint | `super_admin` | `clinic_admin` | `professional` | `receptionist` |
|---|---|---|---|---|
| `GET /availability` | – | ✔ (`CATALOG_READ`) | ✔ (`CATALOG_READ`) | ✔ (`CATALOG_READ`) |
| `GET /appointments`, `GET /appointments/{id}` | – | ✔ (`APPOINTMENTS_READ_ALL`) | ✔ **somente próprias** (`APPOINTMENTS_READ_OWN` + `belongs_to_professional`) | ✔ (`APPOINTMENTS_READ_ALL`) |
| `POST /appointments` (normal) | – | ✔ (`APPOINTMENTS_CREATE`) | – | ✔ (`APPOINTMENTS_CREATE`) |
| `POST /appointments` (`is_walk_in=true`) | – | ✔ (`APPOINTMENTS_CREATE_WALK_IN`) | – | ✔ se `can_create_walk_in=true` |
| `POST /appointments/{id}/reschedule` | – | ✔ (`APPOINTMENTS_RESCHEDULE`) | – | ✔ (`APPOINTMENTS_RESCHEDULE`) |
| `POST /appointments/{id}/cancel` | – | ✔ (`APPOINTMENTS_CANCEL`) | – | ✔ se `can_cancel_appointments=true` |
| `POST /appointments/{id}/check-in` | – | ✔ (`APPOINTMENTS_CHECK_IN`) | – | ✔ (`APPOINTMENTS_CHECK_IN`) |
| `POST /appointments/{id}/status` | – | ✔ (operacional/clínica) | ✔ **somente próprias** e apenas para `em_atendimento`, `concluido`, `nao_compareceu` (`APPOINTMENTS_CLINICAL_STATUS` + `belongs_to_professional`) | – |

---

## 9. Requisitos Técnicos Obrigatórios (Timezone, Concorrência, Segurança, Auditoria)

- **Timezone (§4, §7.4):** Toda clínica possui `clinics.timezone` (IANA). `working_hours` (horários locais semanais) são combinados com a data local no fuso da clínica via `zoneinfo.ZoneInfo` e convertidos para UTC antes de subtrair `schedule_blocks` e `appointments`. Armazenamento sempre em `TIMESTAMPTZ` (UTC). Testes devem cobrir múltiplos fusos (ex.: `America/Sao_Paulo`, `America/Manaus`), horários ambíguos (`fold=0`/`fold=1`) e horários inexistentes em transição de horário de verão.
- **Concorrência:** `SAVEPOINT` (`begin_nested()`) + captura de SQLSTATE `23P01` (`SlotUnavailableError → 409`) garantindo preservação da sessão externa. `SELECT ... FOR UPDATE` em reagendamento/cancelamento/check-in/status.
- **Segurança & Auditoria:** `require_clinic_permission(..., allow_suspended=False)`, RLS + `FORCE RLS`, filtro `belongs_to_professional`, rejeição de referências de outro tenant, auditoria sem PII.

---

## 10. Estratégia de Testes e Critérios de Aceite por Subetapa

1. **Subetapa 3C.1 — Regras de Domínio, Máquina de Estados e Schemas:**
   - *Testes:* matriz completa do grafo §4.8 (válidas e `422 invalid_status_transition`), validação de payloads.
   - *Aceite:* unitários 100% aprovados, `ruff` e `mypy --strict` limpos.
2. **Subetapa 3C.2 — `AvailabilityService` e `GET /availability`:**
   - *Testes:* múltiplos fusos, horários ambíguos/inexistentes, subtração de `schedule_blocks` e `occupied_until`, cache TTL 30 s, **simulação de Redis indisponível com fallback direto para PostgreSQL + recuperação**.
   - *Aceite:* `GET /availability` retorna `200` mesmo com Redis fora do ar.
3. **Subetapa 3C.3 — `BookingService` (`POST/GET /appointments`, `GET /appointments/{id}`):**
   - *Testes:* **concorrência real (`asyncio.gather`) para conflito de profissional e conflito de sala** (apenas 1 `201` e 1 `409`), verificação do `SAVEPOINT`, `is_walk_in` com/sem `can_create_walk_in`, atomicidade de `appointment_status_history` + `audit_logs` + `notification_outbox`, isolamento RLS cross-tenant e `*_OWN`.
   - *Aceite:* 0 *double-bookings* e histórico consistente.
4. **Subetapa 3C.4 — `reschedule`, `cancel`, `check-in`, `status` e Regressão:**
   - *Testes:* cancelamento com/sem `can_cancel_appointments`, `professional` bloqueado em `cancel`/`reschedule`/`check-in` e em `status` de outro profissional (`403`), tentativa de `UPDATE`/`DELETE` em `appointment_status_history` bloqueada pelo Postgres, invalidação de cache após mutações, regressão integral dos 130 testes anteriores + `ruff`, `mypy --strict`, `pip-audit`.
   - *Aceite:* 100% dos testes aprovados com `COVERAGE_CORE=sysmon` em `api-dev`.

---

## 11. Riscos Residuais e Coerência com o SPEC

- **Riscos residuais:** falha de invalidação de cache Redis em cenário de queda momentânea mantém slot cacheado por no máximo 30 s (mitigado porque a constraint GiST `23P01` no PostgreSQL impede qualquer gravação conflitante).
- **Coerência com `docs/SPEC.md`:** A política da Outbox está 100% alinhada ao §9.1 (`appointment_confirmation_request`, `appointment_cancelled`, `appointment_rescheduled` e respeito a `patient_consents`), sem contradições e sem pendências arquiteturais abertas para iniciar a implementação após autorização.
