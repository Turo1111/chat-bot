# Manual checklist - Demo chatbot local

## 1) Salud de API
- Levantar API y ejecutar `GET /health`.
- Resultado esperado: `status=ok`, `products_loaded=20`, `model=qwen2.5:7b` (o el valor de env).

## 2) Consulta de precio por SKU exacto
- Mensaje: `Cual es el precio del KB-1001?`
- Resultado esperado: responde precio desde JSON y menciona SKU correcto.

## 3) Consulta de stock por nombre exacto
- Mensaje: `Hay stock del Monitor 27 QHD Horizon?`
- Resultado esperado: responde stock exacto desde JSON.

## 4) Consulta ambigua de producto
- Mensaje: `Cuanto sale el monitor?`
- Resultado esperado: pide aclaracion de SKU o nombre exacto, sin inventar precio.

## 5) Consulta FAQ de horarios
- Mensaje: `Que horarios manejan?`
- Resultado esperado: respuesta alineada con seccion de horarios del markdown.

## 6) Consulta FAQ de devoluciones
- Mensaje: `Como funcionan las devoluciones por arrepentimiento?`
- Resultado esperado: menciona plazo de 7 dias corridos.

## 7) Consulta mixta
- Mensaje: `Tienen stock del KB-1013 y cuanto tarda el envio al interior?`
- Resultado esperado: combina stock del JSON + politica de envios de FAQ.

## 8) Ollama caido
- Detener Ollama y repetir una consulta.
- Resultado esperado: fallback claro sin romper la API.

## 9) Consulta agregada de catalogo
- Mensaje: `Dame la lista de productos`.
- Resultado esperado: `intent=product`, `products[]` no vacio y respuesta desde backend (sin depender de Ollama), con resumen enriquecido (categoria, precio y stock).

## 10) Consulta agregada de categorias
- Mensaje: `Que categorias tienen?`.
- Resultado esperado: `intent=product`, `products[]` vacio y listado de categorias disponibles desde backend-rules.

## 11) Consulta agregada por categoria
- Mensaje: `Que monitores tienen?`.
- Resultado esperado: `intent=product`, `products[]` con productos de categoria `monitores` y respuesta deterministica de backend-rules.

## 12) Consulta agregada de mas caro
- Mensaje: `Cual es el producto mas caro?`.
- Resultado esperado: `intent=product`, `products[]` con 1 item y precio maximo del JSON.

## 13) Consulta agregada de mas barato
- Mensaje: `Cual es el mas barato?`.
- Resultado esperado: `intent=product`, `products[]` con 1 item y precio minimo del JSON.

## 14) Consulta de ubicacion del local
- Mensaje: `Donde queda el local?`.
- Resultado esperado: devuelve info util de ubicacion/direccion desde `knowledge/business.md` (con fallback si no hay match literal).

## 15) RFC-008 FAQ-first (Q1)
- Mensaje: `a que hora abren y cierran`
- Resultado esperado: `intent=faq`, contenido de horarios y sin aclaracion de producto.

## 16) RFC-008 FAQ-first (Q2)
- Mensaje: `donde estan ubicados`
- Resultado esperado: `intent=faq`, contenido de ubicacion/direccion y sin desvio a producto.

## 17) RFC-008 FAQ-first (Q3)
- Mensaje: `que horarios manejan?`
- Resultado esperado: `intent=faq` y respuesta alineada con horarios.

## 18) RFC-008 FAQ-first (Q4)
- Mensaje: `como funcionan las devoluciones por arrepentimiento?`
- Resultado esperado: `intent=faq` y menciona devolucion por arrepentimiento de 7 dias corridos.

## 19) RFC-008 mixed dual-domain (Q5)
- Mensaje: `tienen stock del KB-1013 y cuanto tarda el envio al interior?`
- Resultado esperado: `intent=mixed`, respuesta con bloques `Producto:` y `FAQ:` en un solo turno, con `products[]` y `faq_sections[]` no vacios.

## 20) RFC-008 mixed dual-domain (Q6)
- Mensaje: `tenes KB-1001 y hacen factura A?`
- Resultado esperado: `intent=mixed`, respuesta con bloques `Producto:` y `FAQ:` en un solo turno, con ambos dominios presentes.

## 21) RFC-008 fallback con contexto
- Caso con evidencia: forzar fallback (por ejemplo con Ollama activo y consulta sin ruta deterministica pero con evidencia FAQ/producto) y verificar que la llamada al modelo incluya contexto no vacio.
- Caso sin evidencia: fallback con consulta sin match alguno; se permite contexto vacio.

## 22) RFC-008 rollback rapido por flags
- Probar `RFC008_ROUTING_ENABLED=0` y reiniciar API.
- Resultado esperado: se desactiva el policy path RFC-008 (sin FAQ-first, sin mixed contractual forzado, sin enriquecimiento de contexto fallback).

## 23) RFC-008 execution record (manual run)
- Fecha: 2026-03-23
- Entorno: API local `http://127.0.0.1:8000` (requests HTTP via `.venv/Scripts/python.exe`), validacion script `.venv/Scripts/python.exe tests/rfc007_golden_validation.py`.
- Telemetria: evidencia de campos `routing_decision` capturada en runtime del servicio (`app.services.chat_service`) para Q1-Q6 y fallback.

| Caso | Resultado | Evidencia breve |
|---|---|---|
| Q1 `a que hora abren y cierran` | PASS | `intent=faq`, responde horarios, sin aclaracion de producto. |
| Q2 `donde estan ubicados` | PASS | `intent=faq`, responde ubicacion/direccion, sin aclaracion de producto. |
| Q3 `que horarios manejan?` | PASS | `intent=faq`, respuesta alineada a horarios, sin aclaracion de producto. |
| Q4 `como funcionan las devoluciones por arrepentimiento?` | PASS | `intent=faq`, incluye politica de 7 dias corridos. |
| Q5 `tienen stock del KB-1013 y cuanto tarda el envio al interior?` | PASS | `intent=mixed`, respuesta con bloques `Producto:` y `FAQ:`, `products[]` y `faq_sections[]` no vacios. |
| Q6 `tenes KB-1001 y hacen factura A?` | PASS | `intent=mixed`, respuesta con bloques `Producto:` y `FAQ:` en un turno. |
| Fallback con evidencia (`faq horizon`) | PASS | Telemetria: `selected_branch=fallback`, `fallback_triggered=true`, `fallback_context_items=1`. |
| Fallback sin evidencia (`faq blorptxyz`) | PASS | Telemetria: `selected_branch=fallback`, `fallback_triggered=true`, `fallback_context_items=0`. |

## 24) RFC-009 provider default/backward compatibility
- API: `POST /chat` con solo `message`.
- Resultado esperado: 200, provider resuelto como `local` y comportamiento preexistente.

## 25) RFC-009 local con model (ignorado)
- API: `POST /chat` con `provider=local` y `model` cualquiera.
- Resultado esperado: 200, sin cambio de routing deterministico.

## 26) RFC-009 huggingface sin model
- API: `POST /chat` con `provider=huggingface` y sin `model`.
- Resultado esperado: 4xx con detalle actionable (`model_required_for_provider`).

## 27) RFC-009 huggingface con model fuera de allowlist
- API: `POST /chat` con `provider=huggingface`, `model` invalido.
- Resultado esperado: 4xx (`invalid_model_for_provider`) y lista de modelos permitidos.

## 28) RFC-009 metadata endpoint
- API: `GET /chat/providers`.
- Resultado esperado: incluye `default_provider`, `providers`, `huggingface_models`; no expone `HF_API_TOKEN` ni secretos.

## 29) RFC-009 UI provider/model
- Frontend: selector de provider visible siempre.
- Resultado esperado: al elegir `local`, selector de model oculto/disabled; al elegir `huggingface`, selector visible y obligatorio antes de enviar.
- Si `GET /chat/providers` devuelve `huggingface_models=[]`, la UI debe mostrar aviso de configuracion y bloquear envio con Hugging Face.

## 30) RFC-009 clase de errores en UI
- Forzar error 4xx (modelo invalido) y 5xx (simular provider caido).
- Resultado esperado: 4xx muestra accion correctiva de provider/model; 5xx sugiere reintentar o cambiar provider.
