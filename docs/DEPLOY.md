# Guia Operacional de Deploy — Clinic Scheduler

## Observabilidade e Coletores de Erro

- **Desabilitar captura de variáveis locais e dados de requisição em coletores de erro (ex.: Sentry, Datadog, Rollbar):**
  - Ao integrar qualquer coletor de exceções no futuro, mantenha `include_local_variables=False` (ou equivalente `with_locals=False`) e desabilite captura automática de corpo/headers de requisição (`send_default_pii=False`).
  - Motivo: o frame de validação de configurações (`Settings`) e o dicionário `os.environ` contêm segredos em memória (`JWT_SECRET`, senhas de banco/Redis, chaves AES-256-GCM e tokens de integração).
- **Logging atual (`backend/app/core/logging.py`):**
  - Utiliza `structlog.processors.format_exc_info` + `JSONRenderer()` sem `show_locals=True` em nenhum ambiente (`development`, `test`, `staging`, `production`).
  - `get_settings()` encapsula `ValidationError` em `SettingsConfigurationError` com `from None` (`ADR-029`), garantindo que o `ValidationError` original (e seu canal `exc.errors()["input"]`) não apareça em logs ou tracebacks.
