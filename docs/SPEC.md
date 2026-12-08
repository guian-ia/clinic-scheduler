# SaaS Multi-Tenant de Agendamento para Clínicas — Especificação Executável (Fases 1 a 5)

> **Destinatário:** agente de código (Antigravity).
> **Idioma:** documentação e interface em pt-BR; identificadores de código em inglês.
> **Mercado:** Brasil (LGPD, fuso `America/Sao_Paulo` por padrão, telefone E.164 `+55`).

---

## 0. Como o agente deve usar este documento

1. Leia o documento inteiro antes de escrever qualquer código.
2. Execute **fase a fase** (§14). Ao fim de cada fase rode os comandos de verificação e só avance se passarem. Registre o resultado em `docs/PROGRESS.md`.
3. Não invente requisitos. Se algo for ambíguo, use o padrão de §20 (Premissas) e registre a decisão em `docs/DECISIONS.md`.
4. Entregue **arquivos completos**, tipados e prontos para produção. Sem `TODO`, sem `pass` e sem trechos soltos em código de produção.
5. Segredos apenas via variáveis de ambiente. Nunca versione `.env`.
6. Python 3.12, `ruff` e `mypy --strict` limpos. TypeScript com `strict: true`.
7. Fixe versões exatas das dependências (`uv lock`, `pip-compile` ou `package-lock.json`) no momento da geração.
8. Para integrações de terceiros (Asaas, WhatsApp Cloud API), consulte a documentação oficial vigente. Se divergir do descrito aqui, siga a oficial e anote em `docs/DECISIONS.md`.
9. Não existe prontuário clínico no MVP. Não crie campos de diagnóstico, CID, evolução ou anexos clínicos.

### 0.1 Skills disponíveis no Antigravity e como usá-las

Invoque a skill **no início do passo ao qual ela se aplica** (não só no fim). As skills orientam o *como*; este documento define o *o quê*. Em caso de conflito, **este documento prevalece**, exceto quando a skill apontar uma falha de segurança: nesse caso corrija e registre em `docs/DECISIONS.md`.

| Skill | Quando invocar neste projeto |
|---|---|
| `concise-planning` | **Início de cada fase:** plano curto com escopo, contratos e ordem de tarefas, antes de codar |
| `threat-modeling-expert` | Fase 2 (fronteiras de confiança: tenant, papéis `app_user`/`app_platform`, portal público) e revisão final na Fase 5 |
| `postgres-best-practices` | Fase 2 e 3: índices, constraints de exclusão, RLS, pool de conexões, particionamento futuro |
| `sql-pro` | Migration inicial, query de disponibilidade, métricas do Super Admin, `EXPLAIN ANALYZE` das consultas de agenda |
| `secrets-management` | Fase 2 (`.env`, segredos, rotação de `DATA_ENCRYPTION_KEY`) e Fase 5 (deploy) |
| `auth-implementation-patterns` | Fase 3: login, JWT curto, refresh rotativo com detecção de reuso, lockout |
| `api-security-best-practices` | Fase 3: validação, rate limit, IDOR, CORS, portal público (OTP, anti-enumeração) |
| `backend-security-coder` | Fase 3: codificação defensiva (OWASP), webhooks (Asaas/WhatsApp), upload de logo |
| `test-driven-development` | Fase 3 e 5: escreva primeiro os testes do §16 de concorrência, RLS, RBAC, status e fuso; depois implemente |
| `systematic-debugging` | Sempre que um teste ou verificação de fase falhar: causa raiz com evidência, sem "chutar" correções |
| `lint-and-validate` | Fim de cada tarefa: `ruff`, `mypy --strict`, `eslint`, `tsc` |
| `nextjs-app-router-patterns` | Fase 4: Server vs Client Components, middleware de subdomínio, cache e revalidação |
| `react-best-practices` | Fase 4: hooks, renderização, componentes reutilizáveis |
| `typescript-expert` | Fase 4: `strict`, tipos derivados do OpenAPI, sem `any` |
| `frontend-api-integration-patterns` | Fase 4: cliente de API tipado, erros `problem+json`, refresh de token, TanStack Query |
| `tailwind-patterns` | Fase 4: design tokens, tema por tenant via variáveis CSS, responsividade mobile-first |
| `shadcn` | Fase 4: componentes acessíveis (dialog, drawer, form, calendário, toasts) |
| `ui-states` | Fase 4: loading, empty, error e success em **toda** lista e formulário |
| `cc-skill-security-review` | Fim das Fases 3, 4 e 5 e antes de qualquer merge/deploy |
| `dependency-management-deps-audit` | Fase 2 (escolha e fixação de versões) e Fase 5 (`pip-audit`, `npm audit`, licenças) |
| `git-pushing` | Ao final de cada tarefa concluída: commits atômicos (`feat:`, `fix:`, `test:`, `docs:`), uma branch por fase e PR/merge só com verificações verdes |

**Sem skill dedicada (siga este documento diretamente):** Docker/Compose, Alembic, FastAPI/SQLAlchemy, worker ARQ, integrações Asaas/WhatsApp, Playwright E2E e observabilidade. Para esses itens, consulte a documentação oficial e registre desvios em `docs/DECISIONS.md`.

**Fluxo recomendado por fase:** `concise-planning` → (modelagem/segurança aplicáveis) → `test-driven-development` → implementação → `lint-and-validate` → `cc-skill-security-review` → `git-pushing`. Escreva o resultado em `docs/PROGRESS.md`.

---

## 1. Visão e escopo

SaaS B2B **multi-tenant** de agendamento para clínicas. Cada clínica é um tenant isolado por `clinic_id`, com slug/subdomínio, logotipo, cor da marca e fuso horário próprios.

### 1.1 Perfis

| Perfil | Escopo |
|---|---|
| **Super Admin** (dono do SaaS) | Clínicas, planos, status de pagamento, métricas globais |
| **Admin da Clínica** | Especialidades, serviços, salas, profissionais, regras de agenda, convênios, equipe e permissões, assinatura |
| **Profissional** | Apenas a própria agenda (dia/semana/mês), bloqueio de horários, histórico básico de atendimentos |
| **Recepção** | Agenda, reagenda, cancela, check-in, fila de espera, cadastro de pacientes |
| **Paciente** | Portal público `/c/{slug}` (ou `{slug}.dominio.com`): agenda, confirma, cancela e reagenda por link com token |

### 1.2 Fora do escopo do MVP

Prontuário eletrônico, faturamento TISS, telemedicina, login de paciente com senha, app nativo, multi-clínica por usuário.

---

## 2. Decisões de arquitetura (raciocínio)

### 2.1 Monólito modular + worker

FastAPI em monólito modular (`scheduling`, `patients`, `billing`, `notifications`) mais um **worker** separado para notificações e webhooks. Microserviços aumentariam custo operacional sem benefício para um MVP. Os módulos ficam isolados por camadas e podem ser extraídos depois.

```mermaid
flowchart LR
  P[Paciente] --> FE
  R[Recepção / Profissional / Admin] --> FE
  S[Super Admin] --> FE
  FE[Next.js<br/>SSR + portal público] -->|HTTPS, JWT| API[FastAPI]
  API --> PG[(PostgreSQL<br/>RLS por clinic_id)]
  API --> RD[(Redis<br/>cache, rate limit, OTP, filas)]
  W[Worker ARQ<br/>outbox, webhooks] --> PG
  W --> RD
  W --> WA[WhatsApp Cloud API]
  W --> EM[E-mail SMTP/Resend]
  ASAAS[Asaas] -->|webhooks| API
  API --> ASAAS
```

### 2.2 Estratégia de multi-tenancy (comparação)

| Critério | **Schema compartilhado + `clinic_id` + RLS** | Schema por tenant | Banco por tenant |
|---|---|---|---|
| Isolamento | Bom (imposto pelo banco) | Muito bom | Máximo |
| Migrations | Uma | N (lento) | N (pior) |
| Custo | Baixo | Médio | Alto |
| Métricas globais | Simples | Difícil | Muito difícil |
| Escala a centenas de clínicas | Sim | Degrada | Só com automação pesada |

**Decisão: schema compartilhado com Row-Level Security.** O banco bloqueia linhas de outro tenant mesmo que o código esqueça um `WHERE`. Regras obrigatórias:

- Três papéis no Postgres:
  - **Dono/migrations** (`POSTGRES_USER`): cria o esquema; é o único que executa Alembic.
  - **`app_user`**: usado pela API nas requisições de tenant. `NOSUPERUSER NOBYPASSRLS`. Nunca é dono das tabelas.
  - **`app_platform`**: `BYPASSRLS`. Usado **somente** por: login/refresh (busca por e-mail), endpoints de Super Admin, webhooks (Asaas/WhatsApp) e worker.
- Todas as tabelas de tenant usam `ENABLE` **e** `FORCE ROW LEVEL SECURITY`.
- Cada transação de tenant executa `SELECT set_config('app.clinic_id', :id, true)` (escopo local à transação).
- Teste automatizado prova o isolamento (§16).

### 2.3 Concorrência de agenda

O conflito de horário é garantido por **constraint de exclusão no Postgres** (`btree_gist`), não por verificação em código. Duas requisições simultâneas para o mesmo slot: uma passa, a outra recebe `409`.

### 2.4 Tempo e fuso

- Persistência sempre em `timestamptz` (UTC).
- Expediente recorrente em `time` **local da clínica**.
- Conversão com `zoneinfo` usando `clinics.timezone`. Regras de antecedência e "não agendar no passado" usam o instante atual em UTC comparado a instantes UTC (a conversão é só para montar slots e exibir).

### 2.5 Notificações: outbox pattern

O agendamento grava um evento em `notification_outbox` **na mesma transação**. O worker consome com `FOR UPDATE SKIP LOCKED`, com retries e backoff. Nada é enviado dentro da requisição HTTP.

### 2.6 Alternativas descartadas

| Alternativa | Motivo |
|---|---|
| Microserviços | Custo e complexidade sem ganho no MVP |
| Schema/banco por tenant | Migrations N× e métricas globais difíceis |
| Verificação de conflito só em código | Condição de corrida no portal público |
| Disparo de WhatsApp na requisição | Latência, perda de mensagem em falha, sem retry |
| n8n como orquestrador do MVP | Outbox + worker cobre o caso; n8n pode consumir webhooks no futuro |

---

## 3. Perfis, permissões (RBAC) e regras de acesso

Papéis fixos: `super_admin`, `clinic_admin`, `professional`, `receptionist`. O Admin pode ajustar permissões da Recepção por `users.permissions` (JSONB). Chaves suportadas: `can_cancel_appointments`, `can_view_patient_contact`, `can_manage_waitlist`, `can_create_walk_in`. Padrão: todas `true`.

| Ação | super_admin | clinic_admin | professional | receptionist |
|---|:-:|:-:|:-:|:-:|
| CRUD de clínicas/planos, métricas globais | ✔ | – | – | – |
| Configurações da clínica (branding, fuso, regras) | – | ✔ | – | – |
| CRUD de equipe/usuários | – | ✔ | – | – |
| CRUD de especialidades, serviços, salas, convênios | – | ✔ | leitura | leitura |
| CRUD de profissionais e expediente | – | ✔ | só o próprio expediente (leitura) | leitura |
| Bloquear horários | – | ✔ | só os próprios | ✔ (de qualquer profissional) |
| Ver agenda | – | todas | **somente a própria** | todas |
| Criar/reagendar/cancelar consulta | – | ✔ | só as próprias (status de atendimento) | ✔ |
| Check-in | – | ✔ | – | ✔ |
| Iniciar/concluir atendimento | – | ✔ | ✔ (próprias) | – |
| Pacientes: criar/editar | – | ✔ | leitura dos próprios pacientes | ✔ |
| Anonimizar/exportar paciente (LGPD) | – | ✔ | – | – |
| Fila de espera | – | ✔ | leitura | ✔ |
| Assinatura/cobrança da clínica | – | ✔ | – | – |
| Logs de auditoria da clínica | – | ✔ | – | – |

**Implementação:** dependency `require_roles(...)` e função `authorize(user, action, resource)` central em `core/rbac.py`. O profissional é filtrado no repository (`professional_id = user.professional_id`), além do RBAC. Teste parametrizado cobre toda a matriz (§16).

---

## 4. Regras de negócio

1. **Passado:** não é possível criar nem reagendar para instante `< now()`.
2. **Antecedência mínima para agendar** (`clinics.min_booking_notice_minutes`, padrão 60). Vale para o portal público; a recepção pode criar **encaixe** (`is_walk_in = true`) dentro da janela.
3. **Horizonte de agendamento** (`clinics.booking_horizon_days`, padrão 60) no portal público.
4. **Conflitos:** o mesmo profissional ou a mesma sala não podem ter dois agendamentos ativos sobrepostos. O intervalo ocupado é `[starts_at, occupied_until)` com `occupied_until = ends_at + buffer`. Status que liberam o slot: `cancelado`, `nao_compareceu`.
5. **Duração** por serviço (`services.duration_minutes`) e **descanso** (`services.buffer_minutes`). Grade de slots a cada `clinics.slot_step_minutes` (padrão 15).
6. **Cancelamento/reagendamento pelo paciente** exige `now <= starts_at - min_cancel_notice_minutes` (padrão 120). A equipe pode cancelar a qualquer momento, com motivo obrigatório.
7. **Reagendamento** é uma alteração transacional do mesmo registro (nova data, novo token, histórico gravado, notificação enviada). A constraint vale também.
8. **Status e transições permitidas:**

```mermaid
stateDiagram-v2
  [*] --> pendente
  pendente --> confirmado
  pendente --> cancelado
  confirmado --> aguardando_atendimento: check-in
  confirmado --> cancelado
  confirmado --> nao_compareceu
  aguardando_atendimento --> em_atendimento
  aguardando_atendimento --> cancelado
  aguardando_atendimento --> nao_compareceu
  em_atendimento --> concluido
  concluido --> [*]
  cancelado --> [*]
  nao_compareceu --> [*]
```

   Transições fora do grafo retornam `422` com código `invalid_status_transition`. Toda transição grava `appointment_status_history` e `audit_logs`.
9. **Pendente expira:** agendamento do portal em `pendente` sem confirmação em `clinics.pending_expiry_hours` (padrão 24, 0 = não expira) é cancelado automaticamente pelo worker.
10. **Fila de espera:** ao cancelar, o worker oferece o slot ao primeiro da fila compatível (profissional/serviço/janela) por notificação com link de aceite válido por 30 minutos.
11. **Limites do plano:** criar profissional acima de `plans.max_professionals` retorna `402/403` (`plan_limit_reached`). Agendamentos/mês acima de `max_appointments_month` bloqueiam novos agendamentos do portal e avisam o admin.
12. **Status da clínica:**
    - `trial`: tudo liberado por 14 dias (configurável).
    - `ativa`: normal.
    - `inadimplente`: tudo funciona, com banner para o admin; carência de 7 dias.
    - `suspensa`: portal público retorna "clínica indisponível"; equipe só acessa a tela de assinatura e exportação de dados; dados **não** são apagados.

---

## 5. Esquema de dados

### 5.1 Diagrama ER (resumo)

```mermaid
erDiagram
  plans ||--o{ clinics : "plano"
  clinics ||--o{ users : ""
  clinics ||--o{ professionals : ""
  clinics ||--o{ patients : ""
  clinics ||--o{ appointments : ""
  clinics ||--o{ subscriptions : ""
  clinics ||--o{ invoices : ""
  professionals }o--o{ services : "professional_services"
  professionals ||--o{ working_hours : ""
  professionals ||--o{ schedule_blocks : ""
  patients ||--o{ appointments : ""
  professionals ||--o{ appointments : ""
  services ||--o{ appointments : ""
  rooms ||--o{ appointments : ""
  insurance_plans ||--o{ appointments : ""
  appointments ||--o{ appointment_status_history : ""
  appointments ||--o{ notification_outbox : ""
  patients ||--o{ patient_consents : ""
  patients ||--o{ waitlist : ""
```

### 5.2 DDL de referência (a migration Alembic inicial deve reproduzir isto com `op.execute` para constraints, RLS, triggers e grants)

```sql
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS pgcrypto;  -- gen_random_uuid

-- ===================== PLATAFORMA (sem RLS) =====================
CREATE TABLE plans (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name text NOT NULL UNIQUE,
  price_cents integer NOT NULL CHECK (price_cents >= 0),
  max_professionals integer,                       -- NULL = ilimitado
  max_appointments_month integer,                  -- NULL = ilimitado
  active boolean NOT NULL DEFAULT true
);

CREATE TABLE clinics (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  slug citext NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9]([a-z0-9-]{1,38}[a-z0-9])$'),
  name text NOT NULL,
  logo_url text,
  primary_color text NOT NULL DEFAULT '#0f766e' CHECK (primary_color ~ '^#[0-9a-fA-F]{6}$'),
  timezone text NOT NULL DEFAULT 'America/Sao_Paulo',
  min_booking_notice_minutes integer NOT NULL DEFAULT 60  CHECK (min_booking_notice_minutes >= 0),
  min_cancel_notice_minutes  integer NOT NULL DEFAULT 120 CHECK (min_cancel_notice_minutes >= 0),
  booking_horizon_days       integer NOT NULL DEFAULT 60  CHECK (booking_horizon_days BETWEEN 1 AND 365),
  slot_step_minutes          integer NOT NULL DEFAULT 15  CHECK (slot_step_minutes IN (5,10,15,20,30,60)),
  pending_expiry_hours       integer NOT NULL DEFAULT 24  CHECK (pending_expiry_hours >= 0),
  data_retention_months      integer NOT NULL DEFAULT 60,
  status text NOT NULL DEFAULT 'trial'
         CHECK (status IN ('trial','ativa','inadimplente','suspensa')),
  trial_ends_at timestamptz,
  plan_id uuid REFERENCES plans(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE subscriptions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  clinic_id uuid NOT NULL REFERENCES clinics(id),
  plan_id uuid NOT NULL REFERENCES plans(id),
  gateway text NOT NULL DEFAULT 'asaas',
  gateway_customer_id text,
  gateway_subscription_id text UNIQUE,
  status text NOT NULL CHECK (status IN ('trial','ativa','inadimplente','suspensa','cancelada')),
  current_period_end timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON subscriptions (clinic_id);

CREATE TABLE invoices (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  clinic_id uuid NOT NULL REFERENCES clinics(id),
  subscription_id uuid REFERENCES subscriptions(id),
  gateway_payment_id text UNIQUE,
  amount_cents integer NOT NULL,
  status text NOT NULL CHECK (status IN ('pendente','paga','vencida','cancelada','estornada')),
  due_date date NOT NULL,
  paid_at timestamptz,
  invoice_url text
);
CREATE INDEX ON invoices (clinic_id, due_date DESC);

CREATE TABLE payment_webhook_events (            -- idempotência de webhooks
  id bigserial PRIMARY KEY,
  provider text NOT NULL,
  event_id text NOT NULL,
  event_type text NOT NULL,
  payload jsonb NOT NULL,
  received_at timestamptz NOT NULL DEFAULT now(),
  processed_at timestamptz,
  UNIQUE (provider, event_id)
);

-- ===================== USUÁRIOS =====================
CREATE TABLE users (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  clinic_id uuid REFERENCES clinics(id),          -- NULL = super_admin
  email citext NOT NULL UNIQUE,
  password_hash text NOT NULL,                    -- argon2id
  full_name text NOT NULL,
  role text NOT NULL CHECK (role IN ('super_admin','clinic_admin','professional','receptionist')),
  permissions jsonb NOT NULL DEFAULT '{}'::jsonb,
  active boolean NOT NULL DEFAULT true,
  failed_login_count integer NOT NULL DEFAULT 0,
  locked_until timestamptz,
  last_login_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK ((role = 'super_admin') = (clinic_id IS NULL))
);
CREATE INDEX ON users (clinic_id);

CREATE TABLE refresh_tokens (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  family_id uuid NOT NULL,                        -- detecção de reuso
  token_hash text NOT NULL UNIQUE,                -- SHA-256 do token
  expires_at timestamptz NOT NULL,
  rotated_at timestamptz,
  revoked_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  user_agent text, ip inet
);
CREATE INDEX ON refresh_tokens (user_id);
CREATE INDEX ON refresh_tokens (family_id);

-- ===================== ESTRUTURA DA CLÍNICA =====================
CREATE TABLE specialties (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  clinic_id uuid NOT NULL REFERENCES clinics(id),
  name text NOT NULL,
  active boolean NOT NULL DEFAULT true,
  UNIQUE (clinic_id, name)
);

CREATE TABLE rooms (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  clinic_id uuid NOT NULL REFERENCES clinics(id),
  name text NOT NULL,
  active boolean NOT NULL DEFAULT true,
  UNIQUE (clinic_id, name)
);

CREATE TABLE insurance_plans (                   -- convênios
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  clinic_id uuid NOT NULL REFERENCES clinics(id),
  name text NOT NULL,
  active boolean NOT NULL DEFAULT true,
  UNIQUE (clinic_id, name)
);

CREATE TABLE professionals (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  clinic_id uuid NOT NULL REFERENCES clinics(id),
  user_id uuid UNIQUE REFERENCES users(id),
  specialty_id uuid REFERENCES specialties(id),
  display_name text NOT NULL,
  registration_number text,                      -- CRM/CRO/etc.
  public_bookable boolean NOT NULL DEFAULT true,
  active boolean NOT NULL DEFAULT true
);
CREATE INDEX ON professionals (clinic_id, specialty_id);

CREATE TABLE services (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  clinic_id uuid NOT NULL REFERENCES clinics(id),
  specialty_id uuid REFERENCES specialties(id),
  name text NOT NULL,
  duration_minutes integer NOT NULL CHECK (duration_minutes BETWEEN 5 AND 480),
  buffer_minutes integer NOT NULL DEFAULT 0 CHECK (buffer_minutes BETWEEN 0 AND 120),
  price_cents integer CHECK (price_cents >= 0),
  active boolean NOT NULL DEFAULT true
);
CREATE INDEX ON services (clinic_id, specialty_id);

CREATE TABLE professional_services (
  clinic_id uuid NOT NULL REFERENCES clinics(id),
  professional_id uuid NOT NULL REFERENCES professionals(id) ON DELETE CASCADE,
  service_id uuid NOT NULL REFERENCES services(id) ON DELETE CASCADE,
  PRIMARY KEY (professional_id, service_id)
);

CREATE TABLE working_hours (                     -- hora LOCAL da clínica
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  clinic_id uuid NOT NULL REFERENCES clinics(id),
  professional_id uuid NOT NULL REFERENCES professionals(id) ON DELETE CASCADE,
  weekday smallint NOT NULL CHECK (weekday BETWEEN 0 AND 6),   -- 0 = segunda
  start_time time NOT NULL,
  end_time time NOT NULL,
  CHECK (end_time > start_time)
);
CREATE INDEX ON working_hours (professional_id, weekday);

CREATE TABLE schedule_blocks (                   -- folga, férias, almoço pontual
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  clinic_id uuid NOT NULL REFERENCES clinics(id),
  professional_id uuid NOT NULL REFERENCES professionals(id) ON DELETE CASCADE,
  starts_at timestamptz NOT NULL,
  ends_at timestamptz NOT NULL,
  reason text,
  created_by uuid REFERENCES users(id),
  CHECK (ends_at > starts_at)
);
CREATE INDEX ON schedule_blocks (professional_id, starts_at);

-- ===================== PACIENTES E LGPD =====================
CREATE TABLE patients (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  clinic_id uuid NOT NULL REFERENCES clinics(id),
  full_name text NOT NULL,
  phone_e164 text NOT NULL CHECK (phone_e164 ~ '^\+[1-9][0-9]{7,14}$'),
  email citext,
  birth_date_enc bytea,                          -- criptografado na aplicação (AES-GCM)
  notes_enc bytea,                               -- idem; observações administrativas
  anonymized_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (clinic_id, phone_e164)
);
CREATE INDEX ON patients (clinic_id, full_name);

CREATE TABLE patient_consents (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  clinic_id uuid NOT NULL REFERENCES clinics(id),
  patient_id uuid NOT NULL REFERENCES patients(id),
  purpose text NOT NULL CHECK (purpose IN ('agendamento','whatsapp_lembretes','email_lembretes')),
  policy_version text NOT NULL,
  granted_at timestamptz NOT NULL DEFAULT now(),
  revoked_at timestamptz,
  source_ip inet,
  user_agent text
);
CREATE INDEX ON patient_consents (patient_id, purpose);

-- ===================== AGENDAMENTOS =====================
CREATE TABLE appointments (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  clinic_id uuid NOT NULL REFERENCES clinics(id),
  patient_id uuid NOT NULL REFERENCES patients(id),
  professional_id uuid NOT NULL REFERENCES professionals(id),
  service_id uuid NOT NULL REFERENCES services(id),
  room_id uuid REFERENCES rooms(id),
  insurance_id uuid REFERENCES insurance_plans(id),
  payment_type text NOT NULL DEFAULT 'particular' CHECK (payment_type IN ('particular','convenio')),
  starts_at timestamptz NOT NULL,
  ends_at timestamptz NOT NULL,
  occupied_until timestamptz NOT NULL,           -- ends_at + buffer (calculado no service)
  status text NOT NULL DEFAULT 'pendente'
         CHECK (status IN ('pendente','confirmado','aguardando_atendimento',
                           'em_atendimento','concluido','cancelado','nao_compareceu')),
  source text NOT NULL DEFAULT 'staff' CHECK (source IN ('portal','staff','waitlist')),
  is_walk_in boolean NOT NULL DEFAULT false,
  token_hash text UNIQUE,                        -- SHA-256 do token do paciente
  token_expires_at timestamptz,
  cancelled_reason text,
  reschedule_count integer NOT NULL DEFAULT 0,
  created_by uuid REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK (ends_at > starts_at AND occupied_until >= ends_at),
  CHECK ((payment_type = 'convenio') = (insurance_id IS NOT NULL))
);
CREATE INDEX ON appointments (clinic_id, starts_at);
CREATE INDEX ON appointments (professional_id, starts_at);
CREATE INDEX ON appointments (patient_id, starts_at DESC);
CREATE INDEX ON appointments (clinic_id, status, starts_at);

ALTER TABLE appointments ADD CONSTRAINT no_overlap_professional
  EXCLUDE USING gist (
    professional_id WITH =,
    tstzrange(starts_at, occupied_until, '[)') WITH &&
  ) WHERE (status NOT IN ('cancelado','nao_compareceu'));

ALTER TABLE appointments ADD CONSTRAINT no_overlap_room
  EXCLUDE USING gist (
    room_id WITH =,
    tstzrange(starts_at, occupied_until, '[)') WITH &&
  ) WHERE (room_id IS NOT NULL AND status NOT IN ('cancelado','nao_compareceu'));

CREATE TABLE appointment_status_history (
  id bigserial PRIMARY KEY,
  clinic_id uuid NOT NULL REFERENCES clinics(id),
  appointment_id uuid NOT NULL REFERENCES appointments(id),
  from_status text,
  to_status text NOT NULL,
  changed_by uuid REFERENCES users(id),
  reason text,
  changed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON appointment_status_history (appointment_id, changed_at);

CREATE TABLE waitlist (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  clinic_id uuid NOT NULL REFERENCES clinics(id),
  patient_id uuid NOT NULL REFERENCES patients(id),
  professional_id uuid REFERENCES professionals(id),
  service_id uuid NOT NULL REFERENCES services(id),
  desired_from timestamptz,
  desired_to timestamptz,
  status text NOT NULL DEFAULT 'aguardando' CHECK (status IN ('aguardando','ofertado','atendido','removido')),
  offered_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON waitlist (clinic_id, status, created_at);

-- ===================== NOTIFICAÇÕES (OUTBOX) E AUDITORIA =====================
CREATE TABLE notification_outbox (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  clinic_id uuid NOT NULL REFERENCES clinics(id),
  appointment_id uuid REFERENCES appointments(id),
  patient_id uuid REFERENCES patients(id),
  channel text NOT NULL CHECK (channel IN ('whatsapp','email')),
  template text NOT NULL,
  payload jsonb NOT NULL,
  dedupe_key text NOT NULL UNIQUE,               -- ex.: {appointment_id}:{template}:{starts_at}
  scheduled_for timestamptz NOT NULL DEFAULT now(),
  status text NOT NULL DEFAULT 'pendente'
         CHECK (status IN ('pendente','enviando','enviado','falhou','cancelado')),
  attempts smallint NOT NULL DEFAULT 0,
  next_attempt_at timestamptz NOT NULL DEFAULT now(),
  provider_message_id text,
  last_error text,
  sent_at timestamptz
);
CREATE INDEX ON notification_outbox (status, next_attempt_at);

CREATE TABLE audit_logs (
  id bigserial PRIMARY KEY,
  clinic_id uuid,
  actor_user_id uuid,
  actor_type text NOT NULL DEFAULT 'user' CHECK (actor_type IN ('user','patient','system','platform')),
  action text NOT NULL,                          -- ex.: appointment.reschedule
  entity text NOT NULL,
  entity_id uuid,
  before jsonb,                                  -- SEM dados pessoais (mascarar/omitir)
  after jsonb,
  ip inet,
  request_id text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON audit_logs (clinic_id, created_at DESC);
CREATE INDEX ON audit_logs (entity, entity_id);

CREATE OR REPLACE FUNCTION forbid_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END $$;

CREATE TRIGGER audit_logs_immutable
  BEFORE UPDATE OR DELETE ON audit_logs
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER status_history_immutable
  BEFORE UPDATE OR DELETE ON appointment_status_history
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ===================== RESOLUÇÃO PÚBLICA DE SLUG =====================
CREATE OR REPLACE FUNCTION resolve_clinic_slug(p_slug citext)
RETURNS TABLE (id uuid, slug citext, name text, logo_url text, primary_color text,
               timezone text, status text, booking_horizon_days int, min_booking_notice_minutes int,
               min_cancel_notice_minutes int, slot_step_minutes int)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT c.id, c.slug, c.name, c.logo_url, c.primary_color, c.timezone, c.status,
         c.booking_horizon_days, c.min_booking_notice_minutes, c.min_cancel_notice_minutes,
         c.slot_step_minutes
  FROM clinics c WHERE c.slug = p_slug;
$$;

-- ===================== RLS EM TODAS AS TABELAS DE TENANT =====================
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'users','specialties','rooms','insurance_plans','professionals','services',
    'professional_services','working_hours','schedule_blocks','patients','patient_consents',
    'appointments','appointment_status_history','waitlist','notification_outbox',
    'audit_logs','subscriptions','invoices'
  ] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format($p$
      CREATE POLICY tenant_isolation ON %I
        USING (clinic_id = nullif(current_setting('app.clinic_id', true), '')::uuid)
        WITH CHECK (clinic_id = nullif(current_setting('app.clinic_id', true), '')::uuid)
    $p$, t);
  END LOOP;
END $$;

ALTER TABLE clinics ENABLE ROW LEVEL SECURITY;
ALTER TABLE clinics FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON clinics
  USING (id = nullif(current_setting('app.clinic_id', true), '')::uuid);

-- ===================== GRANTS =====================
GRANT USAGE ON SCHEMA public TO app_user, app_platform;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app_user, app_platform;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app_user, app_platform;
REVOKE INSERT, UPDATE, DELETE ON plans FROM app_user;
REVOKE UPDATE, DELETE ON audit_logs, appointment_status_history FROM app_user, app_platform;
REVOKE ALL ON payment_webhook_events FROM app_user;
GRANT EXECUTE ON FUNCTION resolve_clinic_slug(citext) TO app_user, app_platform;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app_user, app_platform;
```

**Notas de modelagem**

- `occupied_until` é preenchido pelo service. Calcular `timestamptz + interval` dentro da constraint não é permitido (não imutável).
- `before/after` em `audit_logs` **nunca** contém dados pessoais (nome, telefone, e-mail, observações). Registre apenas IDs, campos alterados e valores não sensíveis (status, datas, IDs). Isso permite anonimizar o paciente sem violar o log append-only.
- Campos sensíveis (`birth_date_enc`, `notes_enc`) usam um `TypeDecorator` de SQLAlchemy com AES-256-GCM, chave em `DATA_ENCRYPTION_KEY` e prefixo de versão de chave para rotação. Telefone e e-mail ficam em texto (necessários para busca e envio) e são protegidos por RLS e criptografia de disco do volume.
- Todo índice composto começa por `clinic_id` quando a consulta é de tenant.

---

## 6. Estrutura do projeto (monorepo)

```
clinic-scheduler/
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   ├── deps.py                 # auth, tenant, rbac, sessões
│   │   │   └── v1/
│   │   │       ├── auth.py  clinic.py  users.py  catalog.py  professionals.py
│   │   │       ├── patients.py  appointments.py  availability.py  waitlist.py
│   │   │       ├── billing.py  platform.py  public.py  webhooks.py  health.py
│   │   ├── core/                       # security.py, rbac.py, tenancy.py, errors.py, logging.py, crypto.py
│   │   ├── config/                     # settings.py (pydantic-settings)
│   │   ├── database/                   # base.py, session.py (engine tenant + platform), types.py
│   │   ├── models/                     # SQLAlchemy 2.0 (Mapped[...])
│   │   ├── schemas/                    # Pydantic v2
│   │   ├── services/                   # auth, availability, booking, patients, billing, notifications, audit, lgpd
│   │   ├── repositories/               # um por agregado
│   │   ├── middlewares/                # request_id, security_headers, rate_limit, access_log
│   │   ├── workers/                    # run.py (ARQ), outbox.py, expiry.py, waitlist.py, healthcheck.py
│   │   ├── integrations/               # asaas.py, whatsapp.py, email.py (interfaces + implementações)
│   │   ├── utils/
│   │   └── main.py
│   ├── alembic/ (env.py, versions/)
│   ├── scripts/ (seed.py)
│   ├── tests/ (unit/, integration/, e2e/, conftest.py)
│   ├── alembic.ini
│   ├── requirements.txt  requirements-dev.txt
│   └── Dockerfile
├── frontend/                           # Next.js (App Router) — ver §10
├── docker/
│   ├── postgres/init/00-roles.sh
│   └── caddy/Caddyfile
├── docs/ (ARCHITECTURE.md, DECISIONS.md, PROGRESS.md, LGPD.md, DEPLOY.md, runbooks/)
├── scripts/ (backup.sh, restore.sh)
├── docker-compose.yml
├── docker-compose.override.yml         # dev: portas expostas, hot reload
├── .env.example
└── README.md
```

> O prompt original pede `app/` na raiz. Aqui `app/` fica dentro de `backend/` para conviver com `frontend/` no mesmo repositório. A organização interna (api, core, config, database, models, schemas, services, repositories, middlewares, utils, tests) é a mesma.

---

## 7. Backend: padrões e trechos de referência

### 7.1 Camadas

`router (api) → service → repository → model`. O router só valida entrada/saída (Pydantic) e chama o service. O service concentra regra de negócio e transação. O repository só fala com o banco. Injeção de dependência via `Depends`. Interfaces (`Protocol`) para `NotificationChannel`, `PaymentGateway` e `Clock` (testável).

### 7.2 Sessão por tenant (RLS)

```python
# app/api/deps.py
from collections.abc import AsyncIterator
from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import tenant_sessionmaker, platform_sessionmaker
from app.core.tenancy import TenantContext, get_tenant_context


async def get_tenant_session(
    ctx: TenantContext = Depends(get_tenant_context),
) -> AsyncIterator[AsyncSession]:
    """Sessão do papel app_user, com RLS ativo para ctx.clinic_id."""
    async with tenant_sessionmaker() as session:
        async with session.begin():
            await session.execute(
                text("SELECT set_config('app.clinic_id', :cid, true)"),
                {"cid": str(ctx.clinic_id)},
            )
            yield session  # commit no sucesso, rollback em exceção


async def get_platform_session() -> AsyncIterator[AsyncSession]:
    """Papel app_platform (BYPASSRLS). Usar SOMENTE em auth, super admin, webhooks e worker."""
    async with platform_sessionmaker() as session:
        async with session.begin():
            yield session
```

`get_tenant_context` resolve `clinic_id` do JWT (equipe) ou do slug (portal público, via `resolve_clinic_slug`). Nunca aceite `clinic_id` vindo do corpo da requisição.

### 7.3 Criação de agendamento (conflito tratado no banco)

```python
# app/services/booking.py (trecho essencial)
from sqlalchemy.exc import IntegrityError

EXCLUSION_VIOLATION = "23P01"


async def create_appointment(self, cmd: CreateAppointment, actor: Actor) -> Appointment:
    clinic = await self.clinics.get(cmd.clinic_id)
    service = await self.catalog.get_service(cmd.service_id)
    self.rules.assert_not_in_past(cmd.starts_at, now=self.clock.now())
    if not actor.is_staff:
        self.rules.assert_min_notice(cmd.starts_at, clinic, now=self.clock.now())
        self.rules.assert_within_horizon(cmd.starts_at, clinic, now=self.clock.now())
    self.rules.assert_within_working_hours(cmd, clinic, service)  # inclui blocos de agenda

    ends_at = cmd.starts_at + timedelta(minutes=service.duration_minutes)
    occupied_until = ends_at + timedelta(minutes=service.buffer_minutes)

    try:
        async with self.session.begin_nested():  # SAVEPOINT: preserva a transação externa
            appt = await self.appointments.add(
                Appointment(..., starts_at=cmd.starts_at, ends_at=ends_at,
                            occupied_until=occupied_until, status=Status.PENDENTE)
            )
    except IntegrityError as exc:
        code = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
        if code == EXCLUSION_VIOLATION:
            raise SlotUnavailableError() from exc   # mapeado para HTTP 409
        raise

    await self.history.record(appt, from_status=None, to_status=appt.status, actor=actor)
    await self.audit.record("appointment.create", appt, actor)
    await self.notifications.enqueue_for_appointment(appt, clinic)  # mesma transação (outbox)
    return appt
```

> Verifique em teste qual atributo (`sqlstate` ou `pgcode`) o driver expõe e padronize em `core/errors.py`.

### 7.4 Algoritmo de disponibilidade (`services/availability.py`)

Entrada: `professional_id`, `service_id`, `date_from`, `date_to` (limitado ao horizonte).

1. Para cada dia no intervalo (no fuso da clínica), obter as `working_hours` do dia da semana.
2. Converter cada janela local para UTC (`zoneinfo`).
3. Subtrair `schedule_blocks` e os intervalos `[starts_at, occupied_until)` de agendamentos ativos do profissional (e da sala, se o serviço exigir sala).
4. Gerar candidatos a cada `slot_step_minutes`; manter apenas os que cabem `duration + buffer` inteiros na janela livre.
5. Remover candidatos com `start < now + min_booking_notice` (portal público).
6. Cache no Redis por `(clinic_id, professional_id, service_id, date)` com TTL de 30 s; invalidar na criação/alteração/cancelamento de agendamento e bloqueio. **A constraint do banco continua sendo a fonte da verdade**; o cache nunca decide conflito.

Resposta: slots em UTC (ISO 8601) mais `timezone` da clínica, e o front formata.

### 7.5 Erros

Formato `application/problem+json` (RFC 7807) com `type`, `title`, `status`, `detail`, `code` e `request_id`. Mapear exceções de domínio: `SlotUnavailableError → 409 slot_unavailable`, `PastDateError → 422`, `CancellationWindowError → 422 cancellation_window_closed`, `PlanLimitError → 402 plan_limit_reached`, `ClinicSuspendedError → 403`, `InvalidStatusTransition → 422`. Nunca vazar stack trace nem mensagens do banco.

### 7.6 Logging e observabilidade

`structlog` em JSON com `request_id`, `clinic_id`, `user_id` e latência. **Nunca** logar telefone, e-mail, nome de paciente, tokens ou OTP. Endpoints `/health/live` (processo) e `/health/ready` (Postgres + Redis). Métricas Prometheus em `/metrics` (protegido por rede interna/token): requisições, latência, 409 de conflito, tamanho do outbox, falhas de envio.

---

## 8. Autenticação, sessão e segurança

### 8.1 Autenticação

- Senha com **argon2id** (`argon2-cffi`). Política mínima: 10 caracteres, verificação contra lista de senhas vazadas comuns.
- **Access token JWT** curto (15 min), contendo `sub`, `role`, `clinic_id`, `professional_id?`, `jti`. Guardado **em memória** no front.
- **Refresh token** opaco (256 bits aleatórios), em cookie `HttpOnly; Secure; SameSite=Strict; Path=/api/v1/auth`. Só o **hash SHA-256** vai ao banco. Rotação a cada uso, com `family_id`. **Reuso de refresh já rotacionado revoga a família inteira.** Validade de 14 dias.
- Bloqueio progressivo: 5 falhas → `locked_until` de 15 min. Resposta de login **idêntica** para usuário inexistente e senha errada.
- `POST /auth/refresh` e `/auth/logout` exigem header `X-Requested-With` (defesa CSRF adicional ao `SameSite=Strict`).
- Login e refresh usam o engine `platform` apenas para consultar usuário/token; todo o resto da requisição usa sessão de tenant.

### 8.2 Portal público do paciente

- Rate limit por IP e por telefone (Redis, janela deslizante): ex.: 5 OTPs/hora por telefone, 20 requisições/min por IP, limites menores para criação de agendamento.
- **Captcha** (Cloudflare Turnstile ou hCaptcha) no pedido de OTP.
- **OTP** de 6 dígitos, TTL de 5 min, máximo de 5 tentativas, armazenado como hash no Redis, uso único.
- **Anti-enumeração:** respostas idênticas existindo ou não paciente com aquele telefone; sem listar dados de pacientes.
- **Token do paciente** (confirmar/cancelar/reagendar): 256 bits, enviado só por notificação, guardado como hash, validade até a hora da consulta. Nunca na URL de logs (use `Referrer-Policy: no-referrer`).
- Limite de agendamentos pendentes simultâneos por telefone (padrão 3).

### 8.3 Checklist OWASP

| Risco | Mitigação obrigatória |
|---|---|
| Broken Access Control | RBAC central, RLS, filtro por profissional, testes de matriz |
| Injection / SQLi | SQLAlchemy parametrizado; proibido SQL por f-string |
| XSS | React escapa por padrão; proibir `dangerouslySetInnerHTML`; CSP restritiva; sanitizar campos livres no backend |
| CSRF | Cookie `SameSite=Strict` + header customizado; access token em memória (não em cookie) |
| SSRF | Sem fetch de URL arbitrária; `logo_url` só de upload ou domínio da própria storage |
| Auth falha | Rotação de refresh, lockout, argon2id |
| Dados sensíveis | TLS, criptografia de campos, logs sem PII, backups criptografados |
| Rate limiting | Redis, por IP/telefone/usuário |
| CORS | Lista explícita de origens (`CORS_ORIGINS`), sem `*` com credenciais |
| Cabeçalhos | HSTS, `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy`, CSP |
| Uploads (logo) | Tipos permitidos (PNG/JPG/SVG sanitizado/WebP), limite de 1 MB, renomear arquivo |
| Dependências | `pip-audit` e `npm audit` no CI; Dependabot |

---

## 9. Notificações, cobrança e integrações

### 9.1 Notificações (outbox + worker)

- Templates: `appointment_confirmation_request`, `reminder_24h`, `reminder_2h`, `appointment_cancelled`, `appointment_rescheduled`, `waitlist_offer`.
- `dedupe_key` único evita duplicidade em reprocessamentos.
- Worker (ARQ) a cada 10 s: seleciona `status='pendente' AND next_attempt_at <= now()` com `FOR UPDATE SKIP LOCKED`, marca `enviando`, envia, marca `enviado`/`falhou`.
- Retry com backoff exponencial (1 min, 5 min, 30 min, 2 h, 6 h), no máximo 5 tentativas. Depois `falhou` + log de alerta + contador de métrica.
- Cancelamento/reagendamento marca como `cancelado` os lembretes pendentes do agendamento antigo e cria novos.
- **Respeitar consentimento:** só envia WhatsApp se houver `patient_consents` ativo para `whatsapp_lembretes`; senão usa e-mail (se houver consentimento) ou não envia.
- **WhatsApp:** interface `NotificationChannel` com implementação para a **WhatsApp Cloud API oficial (Meta)**, com templates aprovados e opt-in registrado. Webhook de status de entrega em `/webhooks/whatsapp` (verificação de assinatura `X-Hub-Signature-256`). APIs não oficiais não são usadas em produção.
- **E-mail:** SMTP ou Resend, com SPF/DKIM/DMARC no domínio.
- **Respostas inbound** do paciente não são interpretadas no MVP; a confirmação acontece pelo link com token.

### 9.2 Cobrança do SaaS (Asaas)

- Interface `PaymentGateway` com implementação `AsaasGateway` (httpx, timeout e retry). Chave em `ASAAS_API_KEY`; ambiente sandbox vs produção via `ASAAS_BASE_URL`.
- Fluxo: Admin escolhe plano → cria cliente e assinatura no Asaas (Pix, boleto, cartão) → `subscriptions` e `invoices` espelham o estado.
- **Webhook** `POST /webhooks/asaas`: valida o token configurado (header de autenticação do webhook, comparação em tempo constante), grava em `payment_webhook_events` com `UNIQUE (provider, event_id)` para **idempotência**, processa no worker.
- Mapeamento (confirmar com a doc vigente): pagamento confirmado/recebido → `invoices.paga` + clínica `ativa`; vencido → `inadimplente` (carência 7 dias) → `suspensa`; assinatura cancelada → `suspensa`.
- Job diário: expira `trial`, aplica carência, envia aviso ao admin por e-mail.

### 9.3 Endpoints (prefixo `/api/v1`, documentados em OpenAPI)

| Grupo | Rotas |
|---|---|
| **Auth** | `POST /auth/login`, `POST /auth/refresh`, `POST /auth/logout`, `GET /auth/me`, `POST /auth/password/forgot`, `POST /auth/password/reset` |
| **Plataforma** (super_admin) | `GET/POST /platform/clinics`, `GET/PATCH /platform/clinics/{id}`, `POST /platform/clinics/{id}/suspend`, `POST /platform/clinics/{id}/activate`, `GET/POST/PATCH /platform/plans`, `GET /platform/metrics` |
| **Clínica** | `GET/PATCH /clinic`, `POST /clinic/logo` |
| **Equipe** | `GET/POST /users`, `PATCH/DELETE /users/{id}` |
| **Catálogo** | CRUD de `/specialties`, `/services`, `/rooms`, `/insurance-plans` |
| **Profissionais** | CRUD `/professionals`, `PUT /professionals/{id}/services`, `PUT /professionals/{id}/working-hours`, CRUD `/professionals/{id}/blocks` |
| **Pacientes** | `GET/POST /patients`, `GET/PATCH /patients/{id}`, `GET /patients/{id}/appointments`, `POST /patients/{id}/anonymize`, `GET /patients/{id}/export` |
| **Agenda** | `GET /appointments?from&to&professional_id&status`, `POST /appointments`, `GET /appointments/{id}`, `POST /appointments/{id}/reschedule`, `POST /appointments/{id}/cancel`, `POST /appointments/{id}/check-in`, `POST /appointments/{id}/status`, `GET /availability?professional_id&service_id&from&to` |
| **Fila de espera** | `GET/POST /waitlist`, `DELETE /waitlist/{id}`, `POST /waitlist/{id}/offer` |
| **Assinatura** | `GET /billing/subscription`, `POST /billing/subscription`, `GET /billing/invoices` |
| **Auditoria** | `GET /audit-logs` (admin; filtros por entidade/período) |
| **Público** | `GET /public/clinics/{slug}`, `GET /public/clinics/{slug}/catalog`, `GET /public/clinics/{slug}/availability`, `POST /public/clinics/{slug}/otp`, `POST /public/clinics/{slug}/appointments`, `GET /public/appointments/{token}`, `POST /public/appointments/{token}/confirm`, `.../cancel`, `.../reschedule` |
| **Webhooks** | `POST /webhooks/asaas`, `GET/POST /webhooks/whatsapp` |
| **Saúde** | `GET /health/live`, `GET /health/ready` |

Paginação por `limit/offset` (máx. 100) com `total`. Todos os modelos de entrada/saída em Pydantic v2 com validação estrita (telefone E.164 via `phonenumbers`, e-mail, slug, cores hex).

---

## 10. Front-end e fluxos

**Stack:** Next.js (App Router) + TypeScript estrito + TailwindCSS + shadcn/ui + TanStack Query + react-hook-form + zod + date-fns-tz + FullCalendar (visões dia/semana, padrão `timeGrid`).

**Princípios:** mobile-first, acessível (WCAG AA), estados de carregamento/vazio/erro em toda lista, textos pt-BR, formatação com `Intl` (datas, moeda BRL), componentes reutilizáveis em `components/ui` e `components/domain`.

**Tema por tenant:** o layout do portal lê `primary_color` da clínica e define variáveis CSS (`--primary`, `--primary-foreground`). Calcular contraste; se o texto branco ficar abaixo de 4.5:1, usar texto escuro. Logotipo com `next/image`.

**Roteamento por tenant:** middleware do Next mapeia `{slug}.dominio.com` → `/c/{slug}`; em desenvolvimento e no MVP use também o caminho `/c/{slug}`.

### 10.1 Telas

| Área | Telas |
|---|---|
| **Portal do paciente** (`/c/{slug}`) | 1) Escolher especialidade ou profissional → 2) serviço → 3) data e horários livres (tempo real, no fuso da clínica) → 4) dados (nome, WhatsApp, e-mail, nascimento opcional) + consentimentos → 5) validar OTP → 6) **resumo antes de confirmar** → 7) sucesso com opção "adicionar ao calendário". Página `/c/{slug}/agendamento/{token}`: ver, confirmar, cancelar, reagendar |
| **Agenda da clínica** | Visão dia/semana, filtro por profissional e status, cores por status, criação rápida de consulta/encaixe (drawer), menu de ações (check-in, iniciar, concluir, não compareceu, reagendar, cancelar com motivo), indicador de fila de espera. Profissional vê só a própria agenda e pode bloquear horários |
| **Pacientes** | Lista com busca (nome/telefone), detalhe com histórico, consentimentos, anonimizar/exportar (admin) |
| **Fila de espera** | Lista, adicionar, ofertar vaga |
| **Configurações do tenant** | Branding (logo, cor, slug, fuso), regras de agenda (antecedências, horizonte, passo), especialidades, serviços (duração/descanso/preço), salas, convênios, profissionais e expediente, equipe e permissões, assinatura e faturas |
| **Super Admin** | Clínicas (status, plano, trial), planos, métricas globais (clínicas ativas, MRR, agendamentos/mês, inadimplência), ações de suspender/reativar |

### 10.2 Wireframe do portal (mobile)

```
┌──────────────────────────┐
│ [logo] Clínica Vida Plena│
├──────────────────────────┤
│ 1 Especialidade  ●○○○○   │
│ ┌──────────────────────┐ │
│ │ Clínica Geral      > │ │
│ │ Cardiologia        > │ │
│ │ Ortopedia          > │ │
│ └──────────────────────┘ │
│  Passo seguinte: serviço │
└──────────────────────────┘
        ▼ (ao chegar no passo 6)
┌──────────────────────────┐
│ Resumo                   │
│ Dra. Helena Duarte       │
│ Consulta cardiológica    │
│ qua, 10/12 · 14:30–15:00 │
│ (horário de São Paulo)   │
│ ☐ Aceito a Política...   │
│ ☐ Receber lembretes WA   │
│ [   Confirmar agendamento]│
└──────────────────────────┘
```

### 10.3 Wireframe da agenda (desktop)

```
┌─────────┬───────────────────────────────────────────────┐
│ Agenda  │ [Dia|Semana] ◄ 10/12 ► Prof:[Todos▾] Status:[▾]│ [+ Consulta]
│ Pacient.├───────┬───────────────┬───────────────┬───────┤
│ Fila    │ 08:00 │ Dra. Helena   │ Dr. Rafael    │ ...   │
│ Config. │ 08:30 │ ▇ M. Souza ✔  │ ▇ J. Lima ⏳   │       │
│ Assin.  │ 09:00 │ ▇ A. Costa ▶  │               │       │
└─────────┴───────┴───────────────┴───────────────┴───────┘
 ✔ confirmado  ⏳ pendente  ▶ em atendimento  ✖ cancelado
```

---

## 11. Docker e infraestrutura

### 11.1 `docker/postgres/init/00-roles.sh`

```bash
#!/bin/bash
set -euo pipefail
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
  CREATE ROLE app_user     LOGIN PASSWORD '${APP_DB_PASSWORD}'      NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
  CREATE ROLE app_platform LOGIN PASSWORD '${PLATFORM_DB_PASSWORD}' NOSUPERUSER BYPASSRLS   NOCREATEDB NOCREATEROLE;
EOSQL
```

### 11.2 `backend/Dockerfile`

```dockerfile
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install -r requirements.txt
RUN useradd --system --uid 10001 appuser
COPY --chown=appuser:appuser . .
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -fsS http://localhost:8000/health/live || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips=*"]
```

### 11.3 `frontend/Dockerfile` (multi-stage, `output: "standalone"` no `next.config`)

```dockerfile
FROM node:20-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

FROM node:20-alpine AS build
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
ARG NEXT_PUBLIC_API_URL
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
RUN npm run build

FROM node:20-alpine AS run
WORKDIR /app
ENV NODE_ENV=production PORT=3000
RUN addgroup -S app && adduser -S app -G app
COPY --from=build --chown=app:app /app/.next/standalone ./
COPY --from=build --chown=app:app /app/.next/static ./.next/static
COPY --from=build --chown=app:app /app/public ./public
USER app
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD wget -qO- http://localhost:3000/api/health || exit 1
CMD ["node", "server.js"]
```

### 11.4 `docker-compose.yml`

```yaml
name: clinic-scheduler

x-backend: &backend
  build: ./backend
  restart: unless-stopped
  env_file: .env
  environment: &backend-env
    DATABASE_URL: postgresql+asyncpg://app_user:${APP_DB_PASSWORD}@db:5432/${POSTGRES_DB}
    PLATFORM_DATABASE_URL: postgresql+asyncpg://app_platform:${PLATFORM_DB_PASSWORD}@db:5432/${POSTGRES_DB}
    MIGRATION_DATABASE_URL: postgresql+asyncpg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@db:5432/${POSTGRES_DB}
    REDIS_URL: redis://:${REDIS_PASSWORD}@redis:6379/0
  networks: [backend]
  depends_on:
    db: { condition: service_healthy }
    redis: { condition: service_healthy }

services:
  db:
    image: postgres:16-alpine
    restart: unless-stopped
    environment:
      POSTGRES_USER: ${POSTGRES_USER}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      POSTGRES_DB: ${POSTGRES_DB}
      APP_DB_PASSWORD: ${APP_DB_PASSWORD}
      PLATFORM_DB_PASSWORD: ${PLATFORM_DB_PASSWORD}
    volumes:
      - pgdata:/var/lib/postgresql/data
      - ./docker/postgres/init:/docker-entrypoint-initdb.d:ro
    networks: [backend]
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U ${POSTGRES_USER} -d ${POSTGRES_DB}"]
      interval: 10s
      timeout: 5s
      retries: 10

  redis:
    image: redis:7-alpine
    restart: unless-stopped
    command: ["redis-server", "--requirepass", "${REDIS_PASSWORD}", "--appendonly", "yes"]
    environment:
      REDISCLI_AUTH: ${REDIS_PASSWORD}
    volumes:
      - redisdata:/data
    networks: [backend]
    healthcheck:
      test: ["CMD-SHELL", "redis-cli ping | grep -q PONG"]
      interval: 10s
      timeout: 3s
      retries: 10

  migrate:
    <<: *backend
    restart: "no"
    command: ["alembic", "upgrade", "head"]
    healthcheck: { disable: true }

  api:
    <<: *backend
    depends_on:
      migrate: { condition: service_completed_successfully }
      db: { condition: service_healthy }
      redis: { condition: service_healthy }
    networks: [backend, web]

  worker:
    <<: *backend
    command: ["python", "-m", "app.workers.run"]
    depends_on:
      migrate: { condition: service_completed_successfully }
      db: { condition: service_healthy }
      redis: { condition: service_healthy }
    healthcheck:
      test: ["CMD", "python", "-m", "app.workers.healthcheck"]
      interval: 30s
      timeout: 5s
      retries: 3

  frontend:
    build:
      context: ./frontend
      args:
        NEXT_PUBLIC_API_URL: ${NEXT_PUBLIC_API_URL}
    restart: unless-stopped
    env_file: .env
    networks: [web]
    depends_on: [api]

  proxy:                       # produção: TLS automático
    image: caddy:2-alpine
    profiles: ["production"]
    restart: unless-stopped
    ports: ["80:80", "443:443"]
    volumes:
      - ./docker/caddy/Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy_data:/data
      - caddy_config:/config
    networks: [web]
    depends_on: [api, frontend]

networks:
  backend:
    internal: true            # db/redis sem acesso externo
  web: {}

volumes:
  pgdata:
  redisdata:
  caddy_data:
  caddy_config:
```

> Observação: a rede `backend` é `internal`, então `api`/`worker` que precisam de internet (Asaas, WhatsApp, SMTP) devem **também** estar em `web` (ou em uma rede `egress`). Ajuste os serviços `worker` e `migrate` conforme necessário e documente em `docs/DECISIONS.md`.

`docker-compose.override.yml` (dev): expõe `api:8000`, `frontend:3000`, `db:127.0.0.1:5432`, monta volumes de código com `--reload`.

### 11.5 `.env.example`

```dotenv
ENV=development                       # development | staging | production
APP_NAME=clinic-scheduler
LOG_LEVEL=INFO

# Postgres
POSTGRES_USER=clinic_owner
POSTGRES_PASSWORD=change-me
POSTGRES_DB=clinic
APP_DB_PASSWORD=change-me-app
PLATFORM_DB_PASSWORD=change-me-platform

# Redis
REDIS_PASSWORD=change-me-redis

# Segurança
JWT_SECRET=change-me-min-64-chars
ACCESS_TOKEN_MINUTES=15
REFRESH_TOKEN_DAYS=14
DATA_ENCRYPTION_KEY=base64-32-bytes
CORS_ORIGINS=http://localhost:3000
COOKIE_DOMAIN=localhost
PUBLIC_BASE_DOMAIN=localhost:3000

# Captcha
TURNSTILE_SECRET=

# WhatsApp Cloud API (Meta)
WHATSAPP_PHONE_NUMBER_ID=
WHATSAPP_ACCESS_TOKEN=
WHATSAPP_APP_SECRET=
WHATSAPP_VERIFY_TOKEN=

# E-mail
SMTP_HOST=
SMTP_PORT=587
SMTP_USER=
SMTP_PASSWORD=
EMAIL_FROM=agenda@seudominio.com

# Asaas
ASAAS_BASE_URL=https://sandbox.asaas.com/api/v3
ASAAS_API_KEY=
ASAAS_WEBHOOK_TOKEN=

# Frontend
NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1

# Seed (somente development)
SEED_PASSWORD=Dev@12345
```

### 11.6 `requirements.txt` (lista; fixe versões ao gerar)

`fastapi`, `uvicorn[standard]`, `sqlalchemy[asyncio]>=2`, `asyncpg`, `alembic`, `pydantic>=2`, `pydantic-settings`, `argon2-cffi`, `pyjwt`, `cryptography`, `redis`, `arq`, `httpx`, `structlog`, `prometheus-client`, `phonenumbers`, `email-validator`, `aiosmtplib`, `tzdata`, `python-multipart`.
Dev: `pytest`, `pytest-asyncio`, `pytest-cov`, `httpx`, `faker`, `ruff`, `mypy`, `pip-audit`, `freezegun` (ou `Clock` injetável).

---

## 12. Segurança e LGPD (operacional)

- **Papéis LGPD:** a clínica é **controladora**; o SaaS é **operador**. Incluir no onboarding os Termos de Uso e um **DPA** (acordo de tratamento de dados) para a clínica aceitar, com registro de versão e data.
- **Dado sensível (art. 11):** dados de agendamento de saúde são tratados como sensíveis. Coletar o mínimo (nome, contato, nascimento opcional); sem prontuário no MVP.
- **Consentimento no portal:** checkboxes **não pré-marcados**, separados por finalidade (agendamento; lembretes por WhatsApp; lembretes por e-mail), com versão da política, data/hora, IP e user-agent registrados.
- **Direitos do titular:** `GET /patients/{id}/export` (JSON) e `POST /patients/{id}/anonymize` (substitui nome/telefone/e-mail por valores irreversíveis, zera campos criptografados, define `anonymized_at`, mantém agendamentos para histórico e financeiro).
- **Retenção:** `clinics.data_retention_months` (padrão 60). Job mensal anonimiza pacientes sem atividade além do prazo. **Valide o prazo com assessoria jurídica.**
- **Auditoria:** toda criação, alteração, reagendamento, cancelamento e mudança de status gera `audit_logs` (quem, quando, o quê, antes/depois **sem PII**), append-only (trigger + revoke).
- **Criptografia:** TLS em trânsito; campos sensíveis em AES-256-GCM; disco do volume e backups criptografados.
- **Incidentes:** `docs/runbooks/incident.md` com passos de contenção, avaliação e notificação à ANPD e aos titulares quando aplicável.
- **Páginas obrigatórias:** Política de Privacidade, Termos de Uso, contato do encarregado (DPO) por clínica.
- Este documento é orientação técnica e **não substitui revisão jurídica**.

---

## 13. Escalabilidade e custos

### 13.1 Escalabilidade

- API sem estado: escala horizontal atrás do proxy. Worker escala por réplicas (`SKIP LOCKED` evita duplicidade).
- Índices por `(clinic_id, ...)` e `(professional_id, starts_at)`. Consultas de agenda sempre com intervalo de datas.
- PgBouncer (modo transaction) quando passar de ~100 conexões. **Cuidado:** `set_config(..., true)` é local à transação e é compatível com o modo transaction.
- Cache de slots no Redis (TTL curto); CDN para estáticos e logos.
- Particionar `audit_logs` e `notification_outbox` por mês quando crescerem; arquivar `enviado` com mais de 90 dias.
- Backup diário (`pg_dump`) mais WAL archiving quando houver clientes pagantes; **teste de restauração mensal**.

### 13.2 Custos (estimativas de ordem de grandeza; confirme preços vigentes)

| Item | Faixa aproximada |
|---|---|
| VPS 4 GB / 2 vCPU (Hostinger ou DigitalOcean) para MVP | US$ 15–30/mês |
| Banco gerenciado (opcional) | a partir de ~US$ 15/mês |
| Domínio + DNS | ~R$ 40–80/ano |
| E-mail transacional | camada gratuita a ~US$ 20/mês |
| WhatsApp Cloud API | cobrança por mensagem/conversa pela Meta (varia por categoria e país); **principal custo variável** |
| Asaas | tarifa por cobrança recebida (Pix/boleto/cartão) |
| Captcha (Turnstile) | gratuito |

Reduza o custo do WhatsApp oferecendo e-mail como padrão nos planos menores e WhatsApp nos planos superiores.

---

## 14. Plano de implementação por fases

> **Fase 1 (Arquitetura e decisões)** já está neste documento (§2–§5). Implemente as Fases 2 a 5 na ordem. Ao fim de cada uma, rode os comandos de verificação e atualize `docs/PROGRESS.md`.

### Fase 2 — Fundação, banco e migrations

**Skills:** `concise-planning`, `threat-modeling-expert`, `postgres-best-practices`, `sql-pro`, `secrets-management`, `dependency-management-deps-audit`, `lint-and-validate`, `git-pushing`.

**Entregáveis**
- Estrutura do monorepo (§6), `docker-compose.yml`, `docker-compose.override.yml`, Dockerfiles, `.env.example`, `docker/postgres/init/00-roles.sh`.
- `config/settings.py` (pydantic-settings, falha ao subir se faltar segredo em `production`), `core/logging.py`, `core/errors.py`, middlewares (`request_id`, headers de segurança, access log).
- Models SQLAlchemy 2.0 de todo o §5, `database/session.py` (engines `tenant` e `platform`), `database/types.py` (`EncryptedBytes`).
- Migration Alembic inicial **reproduzindo o §5.2 integralmente** (extensões, constraints de exclusão, triggers, RLS, grants, função `resolve_clinic_slug`) e executada pelo papel dono.
- `/health/live` e `/health/ready`.

**Aceite**
```bash
cp .env.example .env
docker compose up -d --build
docker compose ps                     # db, redis, api, worker, frontend = healthy
curl -fsS localhost:8000/health/ready
docker compose exec db psql -U $POSTGRES_USER -d $POSTGRES_DB -c "\d+ appointments"   # mostra as 2 EXCLUDE
docker compose exec db psql -U $POSTGRES_USER -d $POSTGRES_DB -c "SELECT rolname, rolbypassrls FROM pg_roles WHERE rolname LIKE 'app_%'"
```

### Fase 3 — Backend

**Skills:** `concise-planning`, `test-driven-development`, `auth-implementation-patterns`, `api-security-best-practices`, `backend-security-coder`, `postgres-best-practices`, `sql-pro`, `systematic-debugging`, `lint-and-validate`, `cc-skill-security-review`, `git-pushing`.

**Entregáveis**
1. `core/security.py` (argon2id, JWT, refresh com rotação e detecção de reuso), `api/v1/auth.py`, lockout, rate limit.
2. `core/tenancy.py`, `core/rbac.py` e dependencies (`require_roles`, filtro por profissional).
3. CRUD de clínica, equipe, catálogo, profissionais (expediente, serviços, bloqueios), convênios, pacientes (com criptografia de campos e LGPD export/anonimização).
4. `availability` e `booking` (regras do §4, constraint → `409`), reagendamento, cancelamento com janela, máquina de status, histórico e auditoria.
5. Portal público: catálogo, disponibilidade, OTP, agendamento, confirmação/cancelamento/reagendamento por token, captcha, rate limit, anti-enumeração.
6. Fila de espera com oferta automática ao cancelar.
7. Outbox + worker (retries, backoff, dedupe, consentimento) com `WhatsAppChannel` e `EmailChannel` + `FakeChannel` para testes/dev.
8. Cobrança: `PaymentGateway`/`AsaasGateway`, webhook idempotente, ciclo de status da clínica, job de trial/carência, limites de plano.
9. Super Admin: clínicas, planos, métricas.
10. OpenAPI completo (tags, exemplos, schemas de erro).

**Aceite**
```bash
docker compose exec api alembic upgrade head
docker compose exec api pytest -q --cov=app --cov-fail-under=80
docker compose exec api ruff check . && docker compose exec api mypy app
open http://localhost:8000/docs
```

### Fase 4 — Front-end

**Skills:** `concise-planning`, `nextjs-app-router-patterns`, `react-best-practices`, `typescript-expert`, `frontend-api-integration-patterns`, `tailwind-patterns`, `shadcn`, `ui-states`, `lint-and-validate`, `cc-skill-security-review`, `git-pushing`.

**Entregáveis**
- Projeto Next.js com Tailwind, shadcn/ui, cliente de API tipado (gerado do OpenAPI), TanStack Query, auth em memória + refresh por cookie.
- Todas as telas do §10.1, tema por tenant, middleware de subdomínio, estados de loading/vazio/erro, acessibilidade (foco, labels, contraste), responsivo.
- Testes de componentes críticos e **E2E Playwright**: (a) paciente agenda pelo portal e o horário aparece na agenda; (b) recepção faz check-in; (c) profissional não vê agenda de outro; (d) usuário de outra clínica não acessa dados.

**Aceite**
```bash
docker compose exec frontend npm run lint && npm run typecheck && npm run test
npx playwright test
# manual: http://localhost:3000/c/vida-plena  (fluxo completo no celular, 375 px)
```

### Fase 5 — Seed, testes finais, docs e deploy

**Skills:** `concise-planning`, `test-driven-development`, `systematic-debugging`, `threat-modeling-expert` (revisão final), `secrets-management`, `dependency-management-deps-audit`, `cc-skill-security-review` (obrigatória antes do deploy), `lint-and-validate`, `git-pushing`.

**Entregáveis**
- `scripts/seed.py` (§15), recusa rodar com `ENV=production`.
- Suíte completa de testes (§16) passando.
- `README.md`, `docs/ARCHITECTURE.md`, `docs/LGPD.md`, `docs/DEPLOY.md`, runbooks (restore, incidente, rotação de chaves).
- `scripts/backup.sh` e `scripts/restore.sh`, `docker/caddy/Caddyfile`.
- Pipeline de CI (GitHub Actions): lint, mypy, testes, `pip-audit`, `npm audit`, build das imagens.

**Aceite (end-to-end do zero)**
```bash
docker compose down -v
cp .env.example .env
docker compose up -d --build
docker compose exec api python -m scripts.seed
docker compose exec api pytest -q
# Abrir /c/vida-plena, agendar, ver na agenda do admin, fazer check-in, concluir.
```

---

## 15. Dados mockados (seed realista, somente `development`)

Senha de todos os usuários de seed: valor de `SEED_PASSWORD`.

**Planos:** Starter (R$ 99,00; até 3 profissionais; 300 agendamentos/mês), Profissional (R$ 249,00; até 15; 2.000), Business (R$ 499,00; ilimitado).

**Super Admin:** `super@plataforma.dev`.

**Clínica 1 — "Clínica Vida Plena"** (`slug: vida-plena`, `America/Sao_Paulo`, plano Profissional, status `ativa`, cor `#0f766e`)
- Admin: `admin@vidaplena.dev` · Recepção: `recepcao@vidaplena.dev` (Camila Nunes)
- Especialidades: Clínica Geral, Cardiologia, Dermatologia
- Profissionais: Dra. Helena Duarte (Cardiologia), Dr. Rafael Moreira (Clínica Geral), Dra. Beatriz Albuquerque (Dermatologia). Cada um com login `profissional`.
- Serviços: Consulta clínica (30 min, buffer 0, R$ 220), Consulta cardiológica (40 min, buffer 5, R$ 350), Retorno (20 min, R$ 0), Consulta dermatológica (30 min, buffer 10, R$ 300)
- Salas: Consultório 1, 2 e 3. Convênios: Particular, Unimed Exemplo, Saúde Total Exemplo
- Expediente: seg–sex 08:00–12:00 e 13:30–18:00; Dra. Beatriz apenas ter/qui 09:00–17:00
- Bloqueio: Dr. Rafael de folga na próxima sexta à tarde

**Clínica 2 — "Odonto Sorriso"** (`slug: odonto-sorriso`, **`America/Manaus`** para testar fuso, plano Starter, status `trial`, cor `#7c3aed`)
- Admin: `admin@odontosorriso.dev` · 2 profissionais, 2 salas, serviços de 30 e 60 min

**Clínica 3 — "Clínica Horizonte"** (`slug: horizonte`, status `suspensa`) — para testar bloqueio do portal.

**Pacientes (≈ 25 por clínica, telefones fictícios `+5511999990001` em sequência, e-mails `@exemplo.dev`):** nomes brasileiros variados (ex.: Marina Souza, João Lima, Ana Costa, Pedro Almeida, Luciana Ferreira, Carlos Eduardo Rocha, Fernanda Ribeiro, Bruno Tavares).

**Agendamentos (≈ 60 por clínica ativa)** distribuídos entre ontem e +14 dias, cobrindo **todos os 7 status**, incluindo: encaixe, convênio, reagendados (`reschedule_count > 0`), um `nao_compareceu`, um cancelado dentro e outro fora da janela, e 3 pessoas na fila de espera. Gerar sem conflitos (o seed usa o próprio serviço de booking). Não usar CPF/RG reais em nenhum dado.

---

## 16. Testes obrigatórios (critérios de aceite)

**Backend (`pytest`, banco real via Compose)**

| Teste | Verifica |
|---|---|
| `test_concurrent_booking` | 20 requisições simultâneas ao mesmo slot → **exatamente 1** sucesso e 19 × `409` |
| `test_professional_overlap` / `test_room_overlap` | Conflito por profissional e por sala (inclui buffer) |
| `test_cancelled_frees_slot` | Cancelado/não compareceu libera o horário |
| `test_rls_isolation` | Com `app.clinic_id` da clínica A, `SELECT` sem `WHERE` **nunca** retorna linhas da B; `INSERT` com `clinic_id` da B falha; sem GUC retorna 0 linhas |
| `test_rbac_matrix` | Matriz do §3 parametrizada por papel × rota |
| `test_professional_sees_only_own` | Profissional não lê/edita agenda alheia |
| `test_past_and_notice_rules` | Passado, antecedência mínima, horizonte |
| `test_cancel_window` | Paciente fora da janela é bloqueado; equipe cancela com motivo |
| `test_timezone` | Slots corretos em `America/Sao_Paulo` e `America/Manaus` |
| `test_status_transitions` | Todas as transições válidas e inválidas |
| `test_otp_limits` | TTL, tentativas, uso único, rate limit |
| `test_anti_enumeration` | Respostas idênticas com/sem paciente existente |
| `test_refresh_reuse_detection` | Reuso revoga a família |
| `test_login_lockout` | Bloqueio após 5 falhas |
| `test_audit_immutable` | `UPDATE/DELETE` em `audit_logs` falha mesmo para o dono |
| `test_audit_no_pii` | `before/after` sem nome/telefone/e-mail |
| `test_plan_limits` | `max_professionals` e agendamentos/mês |
| `test_suspended_clinic` | Portal indisponível; equipe restrita |
| `test_asaas_webhook_idempotency` | Mesmo `event_id` duas vezes → um efeito; token inválido → 401 |
| `test_outbox_retry_and_dedupe` | Backoff, limite de tentativas, sem duplicidade, respeita consentimento |
| `test_lgpd_anonymize_export` | Anonimização irreversível e export completo |
| `test_encryption_roundtrip` | Campos `*_enc` cifrados no banco e legíveis na API |

Cobertura mínima de 80% em `services/` e `core/`. **Frontend:** lint, typecheck, testes de componentes e E2E Playwright (§14, Fase 4).

---

## 17. Deploy

Padrão em todos os destinos: `docker compose --profile production up -d` com `.env` de produção, proxy Caddy (ou o proxy do PaaS) e backup diário.

### 17.1 Docker (qualquer VPS)

1. Provisione Ubuntu LTS, crie usuário não-root, ative `ufw` (22, 80, 443) e `fail2ban`, desative login SSH por senha.
2. Instale Docker Engine + plugin Compose.
3. Clone o repositório, copie `.env.example` para `.env` com segredos fortes (`openssl rand -base64 48`).
4. `docker compose --profile production up -d --build` e `docker compose exec api python -m scripts.seed` **apenas em staging**.
5. Crie o primeiro super admin por script dedicado (`scripts/create_super_admin.py`), sem senha padrão.

### 17.2 Coolify

Crie um recurso **Docker Compose** apontando para o repositório. Defina as variáveis do `.env` no painel, marque `api` e `frontend` com domínios e deixe o Coolify emitir TLS. Postgres e Redis ficam como serviços internos com volume persistente (ou use o Postgres gerenciado do Coolify e ajuste `DATABASE_URL`). Habilite backups agendados do banco.

### 17.3 EasyPanel

Crie um projeto e adicione serviços: Postgres, Redis, `api` (build de `backend/`), `worker` (mesma imagem, comando do worker) e `frontend` (build de `frontend/`). Configure variáveis, domínios e HTTPS no painel. Execute `alembic upgrade head` como comando de deploy/pré-start. Ative backups.

### 17.4 Hostinger VPS

Siga o §17.1 (KVM 2 ou superior recomendado). Use o firewall do painel além do `ufw`, aponte o DNS e ative backup/snapshot semanal da VPS **além** do backup lógico do banco.

### 17.5 DigitalOcean

Droplet com o §17.1, ou **Managed PostgreSQL** (aponte `DATABASE_URL`/`MIGRATION_DATABASE_URL`, crie os papéis `app_user`/`app_platform` manualmente) e **Spaces** para backups e logos. Use VPC e firewall do Cloud.

### 17.6 AWS (quando a escala exigir)

ECS Fargate (api, worker, frontend) + ALB + ACM (TLS), **RDS PostgreSQL** (Multi-AZ), ElastiCache Redis, S3 (logos e backups), Secrets Manager, CloudWatch, WAF no ALB. Migrations como tarefa one-shot antes do deploy. Recomendado apenas após validar o produto, pelo custo e complexidade.

### 17.7 DNS e subdomínios

- Registro `A` para `app.seudominio.com` e `*.seudominio.com` (curinga) apontando para o servidor.
- **Certificado curinga exige desafio DNS** (no Caddy, via plugin do seu provedor de DNS). Se não for viável no início, use o formato `app.seudominio.com/c/{slug}` e adicione subdomínios depois.
- Domínio próprio por clínica (`agenda.clinicax.com.br`) é evolução futura (campo `custom_domain` + emissão automática de TLS).

### 17.8 Backup e restauração

`scripts/backup.sh`: `pg_dump -Fc` diário, criptografado (age/gpg), enviado a bucket externo, retenção de 30 dias. `scripts/restore.sh` + `docs/runbooks/restore.md`. **Teste de restauração mensal** registrado em `docs/PROGRESS.md`.

---

## 18. Checklists

### 18.1 Implementação
- [ ] Monorepo e Compose sobem do zero com um comando
- [ ] Papéis `app_user`/`app_platform` criados; `app_user` sem BYPASSRLS
- [ ] Migration inicial completa (EXCLUDE, RLS, triggers, grants)
- [ ] Models, schemas, repositories e services por módulo
- [ ] Auth com refresh rotativo e detecção de reuso
- [ ] RBAC e filtro por profissional
- [ ] Disponibilidade e booking com `409` por constraint
- [ ] Portal público com OTP, captcha e rate limit
- [ ] Outbox, worker, retries e consentimento
- [ ] Asaas com webhook idempotente e ciclo de status
- [ ] Auditoria append-only sem PII
- [ ] LGPD: consentimentos, export, anonimização, retenção
- [ ] Front: portal, agenda, pacientes, fila, configurações, super admin
- [ ] OpenAPI publicado e revisado
- [ ] Seed realista funcionando

### 18.2 Testes
- [ ] Concorrência (20 → 1 sucesso)
- [ ] Isolamento por RLS (com SQL cru)
- [ ] Matriz RBAC completa
- [ ] Fuso (São Paulo e Manaus), passado, antecedência, janela de cancelamento
- [ ] Transições de status
- [ ] OTP, rate limit, anti-enumeração, lockout, reuso de refresh
- [ ] Webhooks idempotentes
- [ ] Anonimização e export
- [ ] E2E Playwright dos 4 fluxos
- [ ] Cobertura ≥ 80% em `services/` e `core/`

### 18.3 Deploy
- [ ] Segredos fortes e únicos; `.env` fora do Git
- [ ] `ENV=production`; seed desativado
- [ ] TLS e HSTS ativos; CORS restrito
- [ ] Firewall, SSH por chave, `fail2ban`
- [ ] db e redis sem exposição pública
- [ ] Healthchecks e restart policy ativos
- [ ] Backup diário criptografado + restauração testada
- [ ] SPF/DKIM/DMARC configurados
- [ ] Templates do WhatsApp aprovados e webhooks configurados (Meta e Asaas)
- [ ] Política de Privacidade, Termos e DPA publicados
- [ ] Monitoramento e alertas (erros, outbox parado, falha de backup)
- [ ] Rotação de chaves documentada

---

## 19. Documentação a gerar

`README.md` (visão, como rodar, variáveis, comandos, contas de seed), `docs/ARCHITECTURE.md` (diagramas do §2), `docs/DECISIONS.md` (decisões e desvios), `docs/PROGRESS.md` (resultado por fase), `docs/LGPD.md`, `docs/DEPLOY.md`, `docs/runbooks/{restore,incident,key-rotation}.md`.

---

## 20. Premissas (padrões adotados; altere em `docs/DECISIONS.md` se necessário)

1. Cada usuário pertence a **uma** clínica (exceto super admin).
2. O paciente **não tem login**; usa OTP e link com token.
3. Sem prontuário clínico e sem faturamento TISS no MVP.
4. Cobrança do SaaS via **Asaas**; WhatsApp via **Cloud API oficial da Meta**.
5. Convênio é um cadastro simples (`insurance_plans`) e um vínculo no agendamento; sem regras de cobertura.
6. Hosting inicial em VPS com Docker Compose; AWS apenas se necessário.
7. n8n não faz parte do MVP; pode consumir webhooks futuramente.
8. Prazos de retenção e textos legais devem ser validados por assessoria jurídica.
9. Preços e limites de terceiros mudam: confirme nos sites oficiais antes de contratar.
