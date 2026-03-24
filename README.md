# Chatbot Demo Local (FastAPI + Providers)

MVP local para demo de chatbot con:

- Backend en FastAPI (`GET /health`, `POST /chat`)
- Integracion con provider local (Ollama) y fallback opcional a Hugging Face
- Base ficticia de productos en JSON
- Knowledge base de negocio en Markdown
- Frontend web minimo para chatear

## Estructura

```text
app/
  main.py
  models.py
  services/
    chat_service.py
    faq_service.py
    product_service.py
data/products.json
knowledge/business.md
web/index.html
web/app.js
tests/manual/acceptance-checklist.md
tests/scripts/golden_validation.py
requirements.txt
```

## Capa de agentes (entorno de desarrollo)

Este proyecto también se trabajó con una capa de agentes para acelerar análisis e implementación:

- **OpenCode** como framework/agente de ejecución (entorno de trabajo).
- **Engram** como memoria persistente de sesiones, decisiones y RFCs.
- **Orquestación por subagentes** (`task` con perfiles como `explore`, `general`, `sdd-orchestrator`) para delegar análisis, implementación y verificación por fases.
- **Flujo SDD (Spec-Driven Development)** con skills:
  - `sdd-explore`
  - `sdd-propose`
  - `sdd-spec`
  - `sdd-design`
  - `sdd-tasks`
  - `sdd-apply`
  - `sdd-verify`
  - `sdd-archive`

### Nota sobre provider de IA en este repo

- En `.gga`, el provider por defecto actual es `PROVIDER="claude"`.
- `OpenCode` está contemplado como opción válida de provider.
- Esto permite alternar proveedores según contexto sin cambiar la arquitectura del proyecto.

## Desarrollo asistido

Este proyecto fue desarrollado con enfoque de **vibe coding**, bajo mi supervisión como **Fullstack Developer**, **Matias Zurita**.

## Prerequisitos

- Python 3.10+
- Ollama instalado y disponible en CLI

## 1) Preparar entorno Python

Desde la raiz del repo:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 2) Levantar Ollama local

En otra terminal:

```bash
ollama serve
```

Y descargar el modelo por defecto (una sola vez):

```bash
ollama pull qwen2.5:7b
```

Opcional: configurar otro modelo/base URL:

```bash
export OLLAMA_MODEL="qwen2.5:7b"
export OLLAMA_BASE_URL="http://localhost:11434"
```

Config de provider Hugging Face (backend-only):

```bash
export HF_API_TOKEN="hf_xxx"
export HF_MODELS_ALLOWLIST="meta-llama/Llama-3.1-8B-Instruct,mistralai/Mistral-7B-Instruct-v0.3"
export HF_BASE_URL="https://api-inference.huggingface.co/models"
```

Tambien se pueden definir en `./.env`: la API carga ese archivo al iniciar y mantiene prioridad de variables ya exportadas en el entorno.

- `HF_MODELS_ALLOWLIST` define el set permitido para `provider=huggingface`.
- Si `provider=local`, el campo `model` se ignora y no afecta routing.

Flags de routing RFC-008 (todos habilitados por default):

```bash
export RFC008_ROUTING_ENABLED="1"
export RFC008_FAQ_FIRST_ENABLED="1"
export RFC008_DYNAMIC_THRESHOLD_ENABLED="1"
export RFC008_MIXED_CONTRACT_ENABLED="1"
export RFC008_FALLBACK_CONTEXT_ENABLED="1"
export RFC008_ROUTING_LOG_ENABLED="1"
```

## 3) Correr API

```bash
source .venv/bin/activate
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Prueba rapida:

```bash
curl http://localhost:8000/health
```

## 4) Abrir frontend web

En otra terminal:

```bash
python3 -m http.server 5500 --directory web
```

Abrir en navegador:

```text
http://localhost:5500
```

## Regla de negocio implementada

- El bot no inventa precio/stock.
- Precio/stock salen siempre de `data/products.json`.
- En respuestas de catalogo solo se exponen campos no sensibles: `id`, `sku`, `name`, `category`, `price`, `currency`, `stock`.
- Si consulta de precio/stock no matchea producto de forma confiable, el bot pide SKU o nombre exacto.
- Consultas agregadas de productos (`lista de productos`, `mas caro`, `mas barato`) se resuelven en backend de forma deterministica y no llaman a Ollama.
- Consultas agregadas de categorias (`que categorias tienen`) y por categoria (`que monitores tienen`, `productos de audio`, etc.) se resuelven en backend de forma deterministica y no llaman a Ollama.
- Consultas de ubicacion (`donde queda el local`, `direccion`, `ubicacion`, `sucursal`) priorizan FAQ/knowledge con normalizacion de acentos y sinonimos.
- Flujo conversacional de catalogo: `normalizacion -> intent+slots -> entity linking -> policy engine -> update de estado`.
- Estado de sesion minimo con TTL de 15 minutos: `last_query_type`, `last_result_set` (SKUs), `last_rank_index`, `last_filters`, `last_resolved_entities`.
- Entity linking con umbrales: `>=0.90` resolucion automatica, `0.75-0.89` confirmacion breve, `<0.75` aclaracion con opciones.
- Seguimiento deictico en catalogo (`cual sigue`, `ese`, `el otro`) sobre el ultimo set de resultados por `session_id`.
- RFC-008 aplica policy-first con FAQ-first cuando la evidencia FAQ es fuerte y la evidencia de producto es debil.
- RFC-008 usa umbral dinamico de linking de producto segun senal de intent (`explicit_product`, `mixed_ambiguous`, `faq_leaning`).
- RFC-008 exige contrato de respuesta `mixed` con dos bloques obligatorios y ordenados: `Producto:` y `FAQ:`.
- RFC-008 enriquece contexto de fallback LLM: si hay evidencia FAQ/producto, `_ask_ollama` recibe contexto no vacio.
- RFC-008 emite telemetria `routing_decision` por consulta con: `intent`, `faq_evidence_score`, `product_evidence_score`, `product_link_confidence`, `product_link_threshold_used`, `selected_branch`, `dual_domain_required`, `fallback_triggered`, `fallback_context_items`.
- RFC-009 agrega contrato por request para `provider` (`local|huggingface`) y `model` (obligatorio solo en `huggingface`).
- RFC-009 mantiene intacto el routing deterministico: el cambio de provider ocurre solo en fallback LLM.
- RFC-009 valida en backend que el `model` para Hugging Face este en allowlist.

## Contrato API RFC-009

`POST /chat` acepta:

```json
{
  "message": "texto",
  "session_id": "default",
  "provider": "local",
  "model": "meta-llama/Llama-3.1-8B-Instruct"
}
```

Reglas:
- `provider` por default: `local`.
- `provider=local`: `model` es opcional e ignorado.
- `provider=huggingface`: `model` es obligatorio y debe estar allowlisted por backend.

Metadata para frontend:

```text
GET /chat/providers
```

Devuelve `default_provider`, `providers` y `huggingface_models` sin secretos.

### Nota de API para sesion

`POST /chat` acepta opcionalmente `session_id` (default `default`) para mantener contexto conversacional por 15 minutos.

## Checklist manual

Ver `tests/manual/acceptance-checklist.md`.

## Validacion liviana (sin framework)

Sin framework de tests configurado, se incluye una validacion ejecutable:

```bash
python tests/scripts/golden_validation.py
```

El script ahora cubre regresion RFC-007 + acceptance RFC-008 (Q1-Q6), contrato mixed y chequeos de contexto fallback.

## Validacion RFC-009 (manual/API)

```bash
curl -sS -X POST http://localhost:8000/chat -H "Content-Type: application/json" -d '{"message":"hola"}'
curl -sS -X POST http://localhost:8000/chat -H "Content-Type: application/json" -d '{"message":"hola","provider":"local","model":"cualquier-cosa"}'
curl -sS -X POST http://localhost:8000/chat -H "Content-Type: application/json" -d '{"message":"hola","provider":"huggingface"}'
curl -sS -X POST http://localhost:8000/chat -H "Content-Type: application/json" -d '{"message":"hola","provider":"huggingface","model":"modelo-no-permitido"}'
curl -sS http://localhost:8000/chat/providers
```

Resultado esperado:
- primer y segundo request: 200 (default/local).
- tercer y cuarto request: 4xx con detalle actionable.
- metadata endpoint expone providers/modelos permitidos sin token.
- si `huggingface_models` viene vacio, la UI muestra aviso de configuracion y no permite enviar con Hugging Face hasta cargar allowlist.

## Limitaciones del MVP

- Matching fuzzy simple (no embeddings, no reranker).
- FAQ por keywords sobre markdown (sin vector DB).
- Sin autenticacion ni persistencia de conversaciones.
