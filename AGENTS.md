# AGENTS.md — Fullstack Senior Engineering Playbook

## Stack & Arquitetura Padrão
- **Backend:** Python, FastAPI, SQLAlchemy (async), Alembic, Pydantic v2, arquitetura em camadas (Routers -> Services -> Repositories -> Models), princípios Clean Code, SOLID, DRY e KISS.
- **Banco de Dados:** PostgreSQL / Supabase com isolamento multi-tenant via Row-Level Security (RLS) e funções RPC `SECURITY DEFINER` quando aplicável.
- **Frontend:** Next.js (App Router), React, TypeScript (strict), TailwindCSS e Shadcn/UI.
- **Infraestrutura:** Docker, Docker Compose e Git com commits atômicos.

---

## Orquestração Automática de Skills (`C:\Users\DEV\.agents\skills`)

Sempre que iniciar uma tarefa, selecione e aplique silenciosamente as skills correspondentes ao contexto antes de escrever código:

1. **Planejamento e Arquitetura (Toda nova feature ou refatoração):**
   - Acionar `@concise-planning` para estruturar o plano técnico, contratos de API e impacto no banco antes da implementação.
   - Acionar `@threat-modeling-expert` quando envolver multi-tenancy, permissões, webhooks ou fluxos financeiros/sensíveis.

2. **Backend, APIs e Segurança:**
   - Acionar `@api-security-best-practices` e `@backend-security-coder` para validação de payloads, rate limiting, prevenção de IDOR/injection e tratamento seguro de erros.
   - Acionar `@auth-implementation-patterns` para fluxos de autenticação, JWT, OAuth2 e controle de sessão.
   - Acionar `@secrets-management` para garantir que chaves e credenciais fiquem estritamente em variáveis de ambiente.

3. **Banco de Dados e Migrations (PostgreSQL / Supabase):**
   - Acionar `@postgres-best-practices` e `@sql-pro` para modelagem relacional, criação de índices compostos/parciais, prevenção de queries N+1 e políticas RLS.

4. **Frontend, UI e Integração:**
   - Acionar `@nextjs-app-router-patterns` e `@react-best-practices` para separar Server Components e Client Components, cache/revalidação e evitar re-renders desnecessários.
   - Acionar `@typescript-expert` para tipagem estrita ponta a ponta (sem `any`).
   - Acionar `@frontend-api-integration-patterns` e `@ui-states` para consumo tipado da API com estados explícitos de *loading*, *empty*, *error* e *success*.
   - Acionar `@tailwind-patterns` e `@shadcn` para composição de componentes responsivos e acessíveis.

5. **Qualidade, Depuração, Revisão e Entrega:**
   - Acionar `@systematic-debugging` para investigar bugs com base em logs, stack traces e evidências reais antes de propor correções.
   - Acionar `@test-driven-development` e `@lint-and-validate` para garantir cobertura de testes e conformidade de lint/tipagem.
   - Acionar `@cc-skill-security-review` e `@dependency-management-deps-audit` antes de finalizar PRs ou adicionar novas dependências.
   - Acionar `@git-pushing` para organizar commits limpos e seguros.

---

## Regras Inegociáveis de Entrega
1. Entregar arquivos completos e prontos para produção; nunca truncar código com placeholders (`# TODO`, `// ... resto do código`).
2. Toda tabela com dados de clientes/organizações deve prever `tenant_id` (ou `user_id`), índices adequados e políticas de isolamento.
3. Validar inputs na borda (Pydantic no backend e Zod/TypeScript no frontend).
