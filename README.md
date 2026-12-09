# Clinic Scheduler — SaaS Multi-Tenant de Agendamento para Clínicas

Plataforma B2B multi-tenant para gestão de agendas clínicas com isolamento por **PostgreSQL Row-Level Security (RLS)**, prevenção transacional de conflitos via **`EXCLUDE USING gist`**, criptografia de campos sensíveis (**AES-256-GCM**) e arquitetura modular (FastAPI + SQLAlchemy 2.0 + ARQ + Next.js).

## Documentação do Projeto

- [Especificação Executável](docs/SPEC.md)
- [Decisões Arquiteturais (ADRs)](docs/DECISIONS.md)
- [Progresso das Fases](docs/PROGRESS.md)
- [Playbook de Engenharia](AGENTS.md)

## Subindo o Ambiente Local (Docker Compose)

```bash
cp .env.example .env
docker compose up -d --build
docker compose ps
curl -fsS http://localhost:8000/health/ready
```

Verificação do banco e papéis:

```bash
docker compose exec db psql -U clinic_owner -d clinic -c "\d+ appointments"
docker compose exec db psql -U clinic_owner -d clinic -c "SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname LIKE 'app_%'"
```

## Variáveis de Ambiente

Consulte `.env.example`. Em `ENV=staging` ou `ENV=production`, a API exige segredos não-padrão com tamanho mínimo (`JWT_SECRET >= 64` chars, `DATA_ENCRYPTION_KEY` base64 de 32 bytes, `METRICS_TOKEN`, e senhas distintas para `POSTGRES_PASSWORD`, `APP_DB_PASSWORD` e `PLATFORM_DB_PASSWORD`).

## Seed de Desenvolvimento (Somente `development` / `test`)

Defina `SEED_PASSWORD` (mínimo 10 caracteres) no `.env` e execute:

```bash
docker compose exec api python -m scripts.seed_dev
```

O script é idempotente, recusa execução quando `ENV` não é `development` ou `test` e não cria `super_admin` (use `python -m scripts.create_super_admin`).
