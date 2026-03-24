import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.chat_service import ChatService
from app.services.chat_service import ProviderValidationError
from app.services.faq_service import FaqService
from app.services.product_service import EntityLinkCandidate, ProductService


def _build_chat_service() -> ChatService:
    base_dir = ROOT
    product_service = ProductService(str(base_dir / "data" / "products.json"))
    faq_service = FaqService(str(base_dir / "knowledge" / "business.md"))
    return ChatService(product_service=product_service, faq_service=faq_service)


def _set_env_temp(key: str, value: str | None) -> str | None:
    previous = os.environ.get(key)
    if value is None:
        os.environ.pop(key, None)
    else:
        os.environ[key] = value
    return previous


async def run_cases() -> int:
    chat = _build_chat_service()
    failures: list[str] = []
    responses = []

    all_products = [chat._to_product_match(product) for product in chat.product_service.list_active()]

    # Caso A: lista completa + pagina 2 por cursor (12 siguientes)
    case_a1 = await chat.handle_message("lista completa", session_id="rfc007-A")
    case_a2 = await chat.handle_message("mostrame los 12 siguientes", session_id="rfc007-A")
    responses.extend((case_a1, case_a2))

    if len(case_a1.products) != len(all_products):
        failures.append("Caso A: 'lista completa' no devolvio catalogo completo")

    expected_page_2 = [item.sku for item in all_products[8:20]]
    got_page_2 = [item.sku for item in case_a2.products]
    if got_page_2 != expected_page_2:
        failures.append("Caso A: '12 siguientes' no devolvio pagina 2 consistente del cursor")

    # Caso B: top 5 mas caros + siguiente/anterior preservan estado
    case_b1 = await chat.handle_message("top 5 mas caros", session_id="rfc007-B")
    case_b2 = await chat.handle_message("siguiente", session_id="rfc007-B")
    case_b3 = await chat.handle_message("y el anterior", session_id="rfc007-B")
    responses.extend((case_b1, case_b2, case_b3))

    if len(case_b1.products) != 5:
        failures.append("Caso B: 'top 5 mas caros' no devolvio 5 productos")
    else:
        prices = [item.price for item in case_b1.products]
        if prices != sorted(prices, reverse=True):
            failures.append("Caso B: ranking de caros no esta ordenado desc")

    if not case_b2.products or case_b2.products[0].sku != case_b1.products[1].sku:
        failures.append("Caso B: 'siguiente' no avanzo al indice correcto del ranking")
    if not case_b3.products or case_b3.products[0].sku != case_b1.products[0].sku:
        failures.append("Caso B: 'y el anterior' no volvio al producto previo")

    # Caso C: mas barato en scope efectivo (categoria + filtros previos)
    case_c1 = await chat.handle_message("listame monitores y el mas barato", session_id="rfc007-C")
    responses.append(case_c1)
    if not case_c1.products:
        failures.append("Caso C: no devolvio producto para 'monitores + mas barato'")
    else:
        cheapest_monitor = min(
            [item for item in all_products if item.category == "monitores"],
            key=lambda item: item.price,
        )
        if case_c1.products[0].sku != cheapest_monitor.sku:
            failures.append("Caso C: 'mas barato' no se calculo sobre scope de monitores")

    # Caso D: borde de lista -> "no hay mas" + accion util
    await chat.handle_message("top 2 mas caros", session_id="rfc007-D")
    await chat.handle_message("siguiente", session_id="rfc007-D")
    case_d1 = await chat.handle_message("siguiente", session_id="rfc007-D")
    responses.append(case_d1)
    answer_d = case_d1.answer.lower()
    if "no hay mas" not in answer_d:
        failures.append("Caso D: en limite no devolvio 'no hay mas'")
    if "ranking" not in answer_d and "lista" not in answer_d:
        failures.append("Caso D: en limite no sugirio accion util")

    # Caso E: no leak de metadatos internos en salida final
    leak_tokens = ("intent:", "productos relacionados:", "matching", "confidence", "trace")
    for idx, response in enumerate(responses, start=1):
        lowered = response.answer.lower()
        if any(token in lowered for token in leak_tokens):
            failures.append(f"Caso E.{idx}: leak de metadatos internos en answer")

    web_app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    if "Productos relacionados:" in web_app:
        failures.append("Caso E: frontend filtra metadata interna en canal visible")

    # RFC-008 Q1-Q6: FAQ-first + mixed contract
    case_q1 = await chat.handle_message("a que hora abren y cierran", session_id="rfc008-Q1")
    case_q2 = await chat.handle_message("donde estan ubicados", session_id="rfc008-Q2")
    case_q3 = await chat.handle_message("que horarios manejan?", session_id="rfc008-Q3")
    case_q4 = await chat.handle_message("como funcionan las devoluciones por arrepentimiento?", session_id="rfc008-Q4")
    case_q5 = await chat.handle_message(
        "tienen stock del KB-1013 y cuanto tarda el envio al interior?",
        session_id="rfc008-Q5",
    )
    case_q6 = await chat.handle_message("tenes KB-1001 y hacen factura A?", session_id="rfc008-Q6")

    q1_answer = case_q1.answer.lower()
    if case_q1.intent != "faq":
        failures.append("Caso Q1: no enruto FAQ para 'a que hora abren y cierran'")
    if "09:00" not in case_q1.answer and "18:00" not in case_q1.answer:
        failures.append("Caso Q1: no devolvio contenido de horarios")
    if any(token in q1_answer for token in ("aclaracion", "confirmame", "opciones cercanas")):
        failures.append("Caso Q1: desvio a aclaracion de producto en consulta FAQ")

    if case_q2.intent != "faq":
        failures.append("Caso Q2: no enruto FAQ para consulta de ubicacion")
    q2_answer = case_q2.answer.lower()
    if not any(token in q2_answer for token in ("siempre viva", "caba", "showroom", "direccion", "ubicacion")):
        failures.append("Caso Q2: no devolvio contenido de ubicacion")

    if case_q3.intent != "faq":
        failures.append("Caso Q3: no enruto FAQ para variante de horarios")
    if not any(token in case_q3.answer.lower() for token in ("lunes", "sabados", "horas", "09:00", "18:00")):
        failures.append("Caso Q3: respuesta no alineada a horarios")

    if case_q4.intent != "faq":
        failures.append("Caso Q4: no enruto FAQ para devoluciones")
    if "7 dias" not in case_q4.answer.lower() and "7 dias corridos" not in case_q4.answer.lower():
        failures.append("Caso Q4: no incluyo politica de arrepentimiento de 7 dias")

    for idx, response in enumerate((case_q5, case_q6), start=5):
        if response.intent != "mixed":
            failures.append(f"Caso Q{idx}: no enruto mixed para consulta dual")
        if "Producto:" not in response.answer or "FAQ:" not in response.answer:
            failures.append(f"Caso Q{idx}: respuesta mixed sin bloques obligatorios Producto/FAQ")
        if not response.products:
            failures.append(f"Caso Q{idx}: mixed sin payload de products")
        if not response.faq_sections:
            failures.append(f"Caso Q{idx}: mixed sin payload de faq_sections")

    # RFC-008 fallback context assertions (evidence -> non-empty, no evidence -> empty allowed)
    chat_fallback = _build_chat_service()
    captured_contexts: list[tuple[str, str]] = []

    async def _fake_ask_provider(
        _provider: str,
        _model: str | None,
        _message: str,
        product_context: str,
        faq_context: str,
    ) -> str:
        captured_contexts.append((product_context, faq_context))
        return "fallback-mock"

    chat_fallback._ask_provider = _fake_ask_provider  # type: ignore[assignment]
    source_product = chat_fallback.product_service.list_active()[0]

    chat_fallback.classify_intent = lambda _message: "faq"  # type: ignore[assignment]
    chat_fallback.faq_service.find_relevant = lambda _message, limit=2: []  # type: ignore[assignment]
    chat_fallback._entity_linking = (  # type: ignore[assignment]
        lambda _message, _slots, _state: [
            EntityLinkCandidate(product=source_product, confidence=0.82, matched_alias="kb-1001")
        ]
    )
    await chat_fallback.handle_message("consulta sin ruta directa", session_id="rfc008-F1", provider="local")

    chat_fallback._entity_linking = lambda _message, _slots, _state: []  # type: ignore[assignment]
    chat_fallback.product_service.search = lambda _message, limit=3: []  # type: ignore[assignment]
    await chat_fallback.handle_message("zzzz qqqq", session_id="rfc008-F2", provider="local")

    if len(captured_contexts) < 2:
        failures.append("Caso Fallback: no se capturaron llamadas esperadas a _ask_provider")
    else:
        first_product_ctx, first_faq_ctx = captured_contexts[0]
        if not first_product_ctx and not first_faq_ctx:
            failures.append("Caso Fallback.1: con evidencia disponible se envio contexto vacio a LLM")

        second_product_ctx, second_faq_ctx = captured_contexts[1]
        if second_product_ctx or second_faq_ctx:
            failures.append("Caso Fallback.2: sin evidencia disponible se esperaba contexto vacio")

    # RFC-009: contract + deterministic invariance + fallback-only provider dispatch
    previous_allowlist = _set_env_temp(
        "HF_MODELS_ALLOWLIST",
        "meta-llama/Llama-3.1-8B-Instruct,mistralai/Mistral-7B-Instruct-v0.3",
    )
    try:
        chat_rfc009 = _build_chat_service()

        provider_default, model_default = chat_rfc009.validate_request_provider_model("local", None)
        if provider_default != "local" or model_default is not None:
            failures.append("Caso RFC-009.1: provider default/local no valido")

        provider_local_with_model, normalized_local_model = chat_rfc009.validate_request_provider_model(
            "local",
            "modelo-cualquiera",
        )
        if provider_local_with_model != "local" or normalized_local_model is not None:
            failures.append("Caso RFC-009.2: local con model no se normalizo como esperado")

        try:
            chat_rfc009.validate_request_provider_model("huggingface", None)
            failures.append("Caso RFC-009.3: huggingface sin model debio fallar")
        except ProviderValidationError as exc:
            if exc.code != "model_required_for_provider" or exc.status_code < 400 or exc.status_code >= 500:
                failures.append("Caso RFC-009.3: codigo/estatus inesperado para model faltante")

        try:
            chat_rfc009.validate_request_provider_model("huggingface", "modelo-no-allowlisted")
            failures.append("Caso RFC-009.4: model no allowlisted debio fallar")
        except ProviderValidationError as exc:
            if exc.code != "invalid_model_for_provider" or exc.status_code < 400 or exc.status_code >= 500:
                failures.append("Caso RFC-009.4: codigo/estatus inesperado para model invalido")

        hf_provider, hf_model = chat_rfc009.validate_request_provider_model(
            "huggingface",
            "meta-llama/Llama-3.1-8B-Instruct",
        )
        if hf_provider != "huggingface" or not hf_model:
            failures.append("Caso RFC-009.5: model allowlisted no fue aceptado")

        deterministic_prompt = "que categorias tienen"
        baseline = await chat_rfc009.handle_message(deterministic_prompt, session_id="rfc009-D1")
        local_override = await chat_rfc009.handle_message(
            deterministic_prompt,
            session_id="rfc009-D2",
            provider="local",
            model="ignored-model",
        )
        if baseline.answer != local_override.answer or baseline.intent != local_override.intent:
            failures.append("Caso RFC-009.6: ruta deterministica cambio con provider=local")

        chat_dispatch = _build_chat_service()
        dispatched_calls: list[tuple[str, str | None]] = []

        async def _fake_provider(
            provider: str,
            model: str | None,
            _message: str,
            product_context: str,
            faq_context: str,
        ) -> str:
            dispatched_calls.append((provider, model))
            if provider == "huggingface":
                if not product_context and not faq_context:
                    return "fallback-hf-no-context"
                return "fallback-hf"
            return "fallback-local"

        chat_dispatch._ask_provider = _fake_provider  # type: ignore[assignment]
        await chat_dispatch.handle_message("que categorias tienen", session_id="rfc009-D3", provider="huggingface", model=hf_model)
        if dispatched_calls:
            failures.append("Caso RFC-009.7: dispatcher fue llamado fuera de fallback")

        chat_dispatch.classify_intent = lambda _message: "faq"  # type: ignore[assignment]
        chat_dispatch.faq_service.find_relevant = lambda _message, limit=2: []  # type: ignore[assignment]
        chat_dispatch._entity_linking = lambda _message, _slots, _state: []  # type: ignore[assignment]
        chat_dispatch.product_service.search = lambda _message, limit=3: []  # type: ignore[assignment]
        await chat_dispatch.handle_message(
            "consulta sin match",
            session_id="rfc009-D4",
            provider="huggingface",
            model=hf_model,
        )
        if not dispatched_calls or dispatched_calls[-1][0] != "huggingface":
            failures.append("Caso RFC-009.8: dispatcher no uso provider en fallback")
    finally:
        _set_env_temp("HF_MODELS_ALLOWLIST", previous_allowlist)

    if failures:
        print("RFC-007/008/009 GOLDEN: FAIL")
        for issue in failures:
            print(f"- {issue}")
        return 1

    print("RFC-007/008/009 GOLDEN: PASS (regresion + RFC-008 + RFC-009)")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_cases()))
