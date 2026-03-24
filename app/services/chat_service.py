import os
import re
import time
import unicodedata
import uuid
import json
import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.models import ChatResponse, FaqSection, IntentType, ProductMatch
from app.services.faq_service import FaqService
from app.services.product_service import EntityLinkCandidate, ProductService


@dataclass
class SessionState:
    last_query_type: str = "unknown"
    last_filters: dict[str, str] = field(default_factory=dict)
    last_resolved_entities: list[dict] = field(default_factory=list)
    active_result_set_id: str | None = None
    result_cursors: dict[str, "ResultCursor"] = field(default_factory=dict)
    expires_at: float = 0.0


@dataclass
class ResultCursor:
    result_set_id: str
    items: list[str] = field(default_factory=list)
    current_index: int = 0
    page_size: int = 8
    filters: dict[str, str] = field(default_factory=dict)
    sort: str | None = None


@dataclass
class PipelineSlots:
    query_type: str
    aggregate_intent: str | None
    requested_field: str | None
    category: str | None
    nav_direction: str | None
    nav_steps: int
    nav_is_chunk: bool
    rank_limit: int | None


@dataclass
class RoutingDecisionContext:
    intent: str
    query_type: str
    faq_evidence_score: float = 0.0
    product_evidence_score: float = 0.0
    product_link_confidence: float = 0.0
    product_link_threshold_used: float = 0.0
    selected_branch: str = "unknown"
    dual_domain_required: bool = False
    fallback_triggered: bool = False
    fallback_context_items: int = 0
    reason_path: str = "init"


class ProviderValidationError(Exception):
    def __init__(self, code: str, message: str, *, status_code: int = 400, allowed_models: list[str] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.allowed_models = allowed_models or []


class ProviderRuntimeError(Exception):
    def __init__(self, code: str, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class ChatService:
    SESSION_TTL_SECONDS = 15 * 60
    AUTO_RESOLVE_THRESHOLD = 0.90
    CONFIRM_THRESHOLD = 0.75
    FAQ_STRONG_MIN = 0.66
    FAQ_MIXED_MIN = 0.33
    PRODUCT_MIXED_MIN = 0.75
    THRESHOLD_EXPLICIT_PRODUCT = 0.75
    THRESHOLD_MIXED_AMBIGUOUS = 0.86
    THRESHOLD_FAQ_LEANING = 0.92

    PRODUCT_HINTS = {
        "producto",
        "productos",
        "sku",
        "precio",
        "stock",
        "disponible",
        "cuesta",
        "sale",
        "comprar",
        "modelo",
        "envio",
        "categoria",
        "categorias",
        "monitor",
        "monitores",
        "cual sigue",
        "segui",
        "siguiente",
        "anteriores",
        "anterior",
        "ese",
        "el otro",
    }
    FAQ_HINTS = {
        "horario",
        "horarios",
        "ubicacion",
        "direccion",
        "devolucion",
        "cambio",
        "garantia",
        "faq",
        "preguntas",
        "factura",
        "post",
        "compra",
        "envio al interior",
    }

    def __init__(self, product_service: ProductService, faq_service: FaqService) -> None:
        self.product_service = product_service
        self.faq_service = faq_service
        self.ollama_base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
        self.ollama_model = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
        self.hf_base_url = os.getenv("HF_BASE_URL", "https://api-inference.huggingface.co/models").rstrip("/")
        self.hf_api_token = os.getenv("HF_API_TOKEN", "").strip()
        self.hf_models_allowlist, self._hf_models_allowlist_normalized = self._parse_hf_models_allowlist(
            os.getenv("HF_MODELS_ALLOWLIST", "")
        )
        self._session_store: dict[str, SessionState] = {}
        self.logger = logging.getLogger(__name__)
        self.rfc008_routing_enabled = self._env_flag("RFC008_ROUTING_ENABLED", True)
        self.rfc008_faq_first_enabled = self._env_flag("RFC008_FAQ_FIRST_ENABLED", True)
        self.rfc008_dynamic_threshold_enabled = self._env_flag("RFC008_DYNAMIC_THRESHOLD_ENABLED", True)
        self.rfc008_mixed_contract_enabled = self._env_flag("RFC008_MIXED_CONTRACT_ENABLED", True)
        self.rfc008_fallback_context_enabled = self._env_flag("RFC008_FALLBACK_CONTEXT_ENABLED", True)
        self.rfc008_routing_log_enabled = self._env_flag("RFC008_ROUTING_LOG_ENABLED", True)

    @staticmethod
    def _env_flag(name: str, default: bool) -> bool:
        raw = os.getenv(name)
        if raw is None:
            return default
        return raw.strip().lower() not in {"0", "false", "no", "off"}

    @staticmethod
    def _normalize_model_id(value: str) -> str:
        collapsed = re.sub(r"\s+", "", value.strip().lower())
        return collapsed

    @classmethod
    def _parse_hf_models_allowlist(cls, raw: str) -> tuple[list[str], set[str]]:
        if not raw.strip():
            return [], set()

        display_list: list[str] = []
        normalized_set: set[str] = set()
        for item in raw.split(","):
            clean = item.strip()
            if not clean:
                continue
            normalized = cls._normalize_model_id(clean)
            if not normalized or normalized in normalized_set:
                continue
            display_list.append(clean)
            normalized_set.add(normalized)
        return display_list, normalized_set

    def provider_metadata(self) -> dict[str, Any]:
        return {
            "default_provider": "local",
            "providers": ["local", "huggingface"],
            "huggingface_models": list(self.hf_models_allowlist),
        }

    def validate_request_provider_model(self, provider: str, model: str | None) -> tuple[str, str | None]:
        provider_value = (provider or "local").strip().lower()
        if provider_value not in {"local", "huggingface"}:
            raise ProviderValidationError(
                "invalid_provider",
                "Provider invalido. Valores permitidos: local, huggingface.",
                status_code=400,
            )

        if provider_value == "local":
            return "local", None

        if not model or not model.strip():
            raise ProviderValidationError(
                "model_required_for_provider",
                "El campo 'model' es obligatorio cuando provider=huggingface.",
                status_code=422,
                allowed_models=list(self.hf_models_allowlist),
            )

        normalized_model = self._normalize_model_id(model)
        if normalized_model not in self._hf_models_allowlist_normalized:
            raise ProviderValidationError(
                "invalid_model_for_provider",
                "El model solicitado no esta permitido para provider=huggingface.",
                status_code=400,
                allowed_models=list(self.hf_models_allowlist),
            )

        for allowed in self.hf_models_allowlist:
            if self._normalize_model_id(allowed) == normalized_model:
                return "huggingface", allowed

        return "huggingface", model.strip()

    @staticmethod
    def _normalize_text(value: str) -> str:
        normalized = unicodedata.normalize("NFKD", value.lower())
        ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
        return re.sub(r"\s+", " ", ascii_only).strip()

    def _cleanup_sessions(self) -> None:
        now = time.time()
        expired = [session_id for session_id, state in self._session_store.items() if state.expires_at < now]
        for session_id in expired:
            self._session_store.pop(session_id, None)

    def _get_or_create_session(self, session_id: str) -> SessionState:
        self._cleanup_sessions()
        key = (session_id or "default").strip() or "default"
        now = time.time()

        state = self._session_store.get(key)
        if state is None or state.expires_at < now:
            state = SessionState()
            self._session_store[key] = state

        state.expires_at = now + self.SESSION_TTL_SECONDS
        return state

    def classify_intent(self, message: str) -> IntentType:
        text = self._normalize_text(message)
        has_product = any(token in text for token in self.PRODUCT_HINTS) or bool(
            re.search(r"\b[A-Za-z]{2,5}-\d{3,5}\b", message)
        ) or self._detect_aggregate_product_intent(message) is not None
        has_faq = any(token in text for token in self.FAQ_HINTS)

        if has_product and has_faq:
            return "mixed"
        if has_product:
            return "product"
        if has_faq:
            return "faq"
        return "mixed"

    @staticmethod
    def _detect_requested_field(message: str) -> str | None:
        text = ChatService._normalize_text(message)
        stock_terms = {"stock", "disponible", "hay", "existencia"}
        price_terms = {"precio", "cuanto", "cuesta", "sale", "valor"}

        if any(term in text for term in stock_terms):
            return "stock"
        if any(term in text for term in price_terms):
            return "price"
        return None

    @staticmethod
    def _detect_navigation(message: str) -> tuple[str | None, int, bool]:
        text = ChatService._normalize_text(message)

        next_chunk = re.search(r"\b(\d{1,2})\s+siguientes?\b", text)
        if next_chunk:
            return "next", max(1, int(next_chunk.group(1))), True

        prev_chunk = re.search(r"\b(\d{1,2})\s+anteriores?\b", text)
        if prev_chunk:
            return "previous", max(1, int(prev_chunk.group(1))), True

        if re.search(r"\b(cual\s+sigue|el\s+que\s+sigue|la\s+que\s+sigue|siguiente|segui)\b", text):
            return "next", 1, False
        if re.search(r"\b(y\s+el\s+anterior|anterior)\b", text):
            return "previous", 1, False

        return None, 1, False

    def _extract_slots(self, message: str, intent: IntentType) -> PipelineSlots:
        aggregate_intent = self._detect_aggregate_product_intent(message)
        requested_field = self._detect_requested_field(message)
        category = self.product_service.resolve_category(message)
        nav_direction, nav_steps, nav_is_chunk = self._detect_navigation(message)
        rank_limit: int | None = None

        if aggregate_intent and aggregate_intent.startswith("top_expensive:"):
            _, raw_limit = aggregate_intent.split(":", maxsplit=1)
            rank_limit = int(raw_limit)

        if nav_direction:
            query_type = "follow_up"
        elif aggregate_intent:
            query_type = "list"
        elif requested_field == "price":
            query_type = "point_price"
        elif requested_field == "stock":
            query_type = "point_stock"
        elif intent == "faq":
            query_type = "faq"
        elif intent == "mixed":
            query_type = "mixed"
        elif intent == "product":
            query_type = "product_lookup"
        else:
            query_type = "unknown"

        return PipelineSlots(
            query_type=query_type,
            aggregate_intent=aggregate_intent,
            requested_field=requested_field,
            category=category,
            nav_direction=nav_direction,
            nav_steps=nav_steps,
            nav_is_chunk=nav_is_chunk,
            rank_limit=rank_limit,
        )

    def _detect_aggregate_product_intent(self, message: str) -> str | None:
        text = self._normalize_text(message)

        top_expensive_match = re.search(
            r"\b(?:mostra(?:me|r)\s+)?(?:los\s+)?(\d{1,2})\s+productos?\s+mas\s+caros?\b",
            text,
        )
        if not top_expensive_match:
            top_expensive_match = re.search(r"\btop\s+(\d{1,2})\s+mas\s+caros?\b", text)
        if not top_expensive_match:
            top_expensive_match = re.search(r"\b(\d{1,2})\s+mas\s+caros?\b", text)
        if top_expensive_match:
            limit = int(top_expensive_match.group(1))
            limit = max(1, min(limit, 20))
            return f"top_expensive:{limit}"

        catalog_patterns = (
            "lista completa",
            "lista de productos",
            "listar productos",
            "listado de productos",
            "lista completa de productos",
            "mostrame la lista completa de productos",
            "catalogo",
            "catalogo de productos",
            "productos disponibles",
            "productos activos",
            "que productos tienen",
            "dame la lista de productos",
        )
        expensive_patterns = (
            "mas caro",
            "producto mas caro",
            "precio mas alto",
            "de mayor precio",
        )
        expensive_ranking_patterns = (
            "productos mas caros",
            "los mas caros",
            "mas caros",
        )
        cheapest_patterns = (
            "mas barato",
            "producto mas barato",
            "precio mas bajo",
            "de menor precio",
        )
        category_patterns = (
            "que categorias tienen",
            "categorias disponibles",
            "lista de categorias",
            "listado de categorias",
            "que categorias manejan",
            "categorias de productos",
        )

        if any(pattern in text for pattern in expensive_patterns):
            return "most_expensive"
        if any(pattern in text for pattern in expensive_ranking_patterns):
            return "top_expensive:5"
        if any(pattern in text for pattern in cheapest_patterns):
            return "cheapest"
        if any(pattern in text for pattern in category_patterns):
            return "categories"

        category_catalog = self.product_service.detect_category_catalog_intent(message)
        if category_catalog:
            return f"category_catalog:{category_catalog}"

        if any(pattern in text for pattern in catalog_patterns):
            return "catalog"
        return None

    def _to_product_match(self, product: dict, confidence: float = 1.0) -> ProductMatch:
        public_product = self.product_service.to_public_product(product)
        return ProductMatch(
            id=int(public_product.get("id") or 0),
            sku=str(public_product.get("sku") or ""),
            name=str(public_product.get("name") or ""),
            category=str(public_product.get("category") or ""),
            price=float(public_product.get("price") or 0.0),
            currency=str(public_product.get("currency") or ""),
            stock=int(public_product.get("stock") or 0),
            confidence=round(float(confidence), 2),
        )

    @staticmethod
    def _format_list_rows(products: list[ProductMatch], limit: int = 8) -> str:
        rows = []
        for item in products[:limit]:
            rows.append(
                f"- nombre: {item.name} | SKU: {item.sku} | precio: {item.currency} {item.price:.2f} | stock: {item.stock}"
            )
        if len(products) > limit:
            rows.append(f"- ... y {len(products) - limit} mas")
        return "\n".join(rows)

    @staticmethod
    def _format_point_answer(product: ProductMatch, field: str) -> str:
        if field == "stock":
            return f"Stock: {product.stock} unidades - {product.name} (SKU {product.sku})."
        return f"Precio: {product.currency} {product.price:.2f} - {product.name} (SKU {product.sku})."

    @staticmethod
    def _build_filters_from_slots(slots: PipelineSlots) -> dict[str, str]:
        filters: dict[str, str] = {}
        if slots.category:
            filters["category"] = slots.category
        if slots.requested_field:
            filters["field"] = slots.requested_field
        return filters

    @staticmethod
    def _merge_filters(previous: dict[str, str], current: dict[str, str]) -> dict[str, str]:
        merged = dict(previous)
        merged.update(current)
        return merged

    @staticmethod
    def _apply_filters(products: list[dict], filters: dict[str, str]) -> list[dict]:
        scoped = list(products)
        category = filters.get("category")
        if category:
            category_n = ChatService._normalize_text(category)
            scoped = [
                product
                for product in scoped
                if ChatService._normalize_text(str(product.get("category", ""))) == category_n
            ]
        return scoped

    @staticmethod
    def _active_cursor(state: SessionState) -> ResultCursor | None:
        if not state.active_result_set_id:
            return None
        return state.result_cursors.get(state.active_result_set_id)

    def _set_active_cursor(
        self,
        state: SessionState,
        products: list[ProductMatch],
        *,
        page_size: int,
        filters: dict[str, str],
        sort: str | None,
    ) -> None:
        if not products:
            return

        result_set_id = uuid.uuid4().hex
        cursor = ResultCursor(
            result_set_id=result_set_id,
            items=[item.sku for item in products],
            current_index=0,
            page_size=max(1, page_size),
            filters=dict(filters),
            sort=sort,
        )
        state.result_cursors[result_set_id] = cursor
        state.active_result_set_id = result_set_id
        state.last_filters = dict(filters)

    def _track_resolution_state(self, state: SessionState, query_type: str, products: list[ProductMatch]) -> None:
        state.last_query_type = query_type
        state.last_resolved_entities = [
            {"sku": item.sku, "name": item.name, "confidence": item.confidence}
            for item in products[:3]
        ]
        state.expires_at = time.time() + self.SESSION_TTL_SECONDS

    def _resolve_follow_up(
        self,
        state: SessionState,
        direction: str,
        steps: int,
        is_chunk: bool,
    ) -> tuple[list[ProductMatch], int, str | None]:
        cursor = self._active_cursor(state)
        if cursor is None:
            return [], 0, "no_context"

        if not cursor.items:
            return [], cursor.current_index, "no_context"

        last_idx = len(cursor.items) - 1
        current = max(0, min(cursor.current_index, last_idx))

        if is_chunk:
            if direction == "next":
                start = current + cursor.page_size
                if start > last_idx:
                    return [], current, "exhausted"
                end = min(last_idx, start + steps - 1)
                indexes = list(range(start, end + 1))
                next_index = start
            else:
                end = current - cursor.page_size
                if end < 0:
                    return [], current, "exhausted"
                start = max(0, end - steps + 1)
                indexes = list(range(start, end + 1))
                next_index = start
        else:
            delta = steps if direction == "next" else -steps
            target = current + delta
            if target < 0 or target > last_idx:
                return [], current, "exhausted"
            indexes = [target]
            next_index = target

        resolved_products: list[ProductMatch] = []
        for idx in indexes:
            sku = cursor.items[idx]
            product = self.product_service.get_by_sku(sku)
            if product:
                resolved_products.append(self._to_product_match(product, confidence=1.0))

        if not resolved_products:
            return [], current, "not_found"

        return resolved_products, next_index, None

    @staticmethod
    def _format_entity_options(candidates: list[EntityLinkCandidate]) -> str:
        if not candidates:
            return ""
        top = candidates[:3]
        options = [f"{item.product.get('name')} (SKU {item.product.get('sku')})" for item in top]
        return ", ".join(options)

    def _entity_linking(self, message: str, slots: PipelineSlots, state: SessionState) -> list[EntityLinkCandidate]:
        linked = self.product_service.link_entities(message, limit=3)
        if linked:
            return linked

        if slots.category:
            category_products = self.product_service.list_by_category(slots.category)
            return [
                EntityLinkCandidate(product=product, confidence=0.7, matched_alias=slots.category)
                for product in category_products[:3]
            ]

        return []

    def _normalize_faq_score(self, matches: list[tuple[object, int]]) -> float:
        if not matches:
            return 0.0
        top_score = max(score for _, score in matches)
        return min(1.0, top_score / 3.0)

    def _has_explicit_product_signal(self, message: str) -> bool:
        text = self._normalize_text(message)
        if re.search(r"\b[A-Za-z]{2,5}-\d{3,5}\b", message):
            return True

        product_nouns = {
            "sku",
            "modelo",
            "monitor",
            "monitores",
            "auriculares",
            "parlante",
            "mouse",
            "teclado",
            "webcam",
            "microfono",
            "hub",
            "ssd",
            "router",
            "repeater",
            "notebook",
            "producto",
            "productos",
        }
        action_terms = {"stock", "precio", "tienen", "tenes", "hay", "cuanto", "cuesta", "sale", "disponible"}

        has_product_noun = any(term in text for term in product_nouns)
        has_action = any(term in text for term in action_terms)
        return has_product_noun and has_action

    @staticmethod
    def _derive_intent_signal(intent: IntentType, explicit_product_signal: bool) -> str:
        if explicit_product_signal:
            return "explicit_product"
        if intent == "mixed":
            return "mixed_ambiguous"
        return "faq_leaning"

    def _resolve_product_link_threshold(
        self,
        intent_signal: str,
        faq_evidence_score: float,
        has_explicit_product_signal: bool,
        dynamic_threshold_enabled: bool,
    ) -> float:
        if has_explicit_product_signal:
            return self.THRESHOLD_EXPLICIT_PRODUCT

        if not dynamic_threshold_enabled:
            return self.CONFIRM_THRESHOLD

        if intent_signal == "explicit_product":
            base = self.THRESHOLD_EXPLICIT_PRODUCT
        elif intent_signal == "mixed_ambiguous":
            base = self.THRESHOLD_MIXED_AMBIGUOUS
        else:
            base = self.THRESHOLD_FAQ_LEANING

        if faq_evidence_score == 0.0:
            base = max(self.CONFIRM_THRESHOLD, base - 0.03)

        return base

    def _qualifies_mixed(self, faq_evidence_score: float, product_confidence: float, mixed_contract_enabled: bool) -> bool:
        if not mixed_contract_enabled:
            return False
        return faq_evidence_score >= self.FAQ_MIXED_MIN and product_confidence >= self.PRODUCT_MIXED_MIN

    @staticmethod
    def _clip_text(text: str, max_chars: int) -> str:
        value = " ".join(text.split())
        if len(value) <= max_chars:
            return value
        return f"{value[: max_chars - 3]}..."

    def _product_line_for_mixed(self, product: ProductMatch, requested_field: str | None) -> str:
        if requested_field in {"price", "stock"}:
            return self._format_point_answer(product, requested_field)
        return (
            f"{product.name} (SKU {product.sku}) - precio {product.currency} {product.price:.2f} - "
            f"stock {product.stock}."
        )

    @staticmethod
    def _faq_line_for_mixed(section: FaqSection) -> str:
        first_line = section.content.splitlines()[0].lstrip("- ").strip()
        return first_line or section.content

    def _compose_mixed_answer(self, product_line: str, faq_line: str) -> str:
        product_block = f"Producto: {self._clip_text(product_line, 320)}"
        faq_block = f"FAQ: {self._clip_text(faq_line, 320)}"
        return self._clip_text(f"{product_block}\n{faq_block}", 700)

    def _build_fallback_context(
        self,
        faq_matches: list[FaqSection],
        linked_entities: list[EntityLinkCandidate],
        fallback_results: list[ProductMatch],
    ) -> tuple[str, str, int]:
        faq_lines: list[str] = []
        product_lines: list[str] = []

        strong_faq = [item for item in faq_matches if item.score >= 1]
        selected_faq = strong_faq[:2] if strong_faq else faq_matches[:1]
        for section in selected_faq:
            snippet = self._clip_text(self._faq_line_for_mixed(section), 180)
            faq_lines.append(f"- {section.title}: {snippet}")

        linked_products = [
            self._to_product_match(item.product, confidence=item.confidence)
            for item in linked_entities
        ]
        selected_products = [item for item in linked_products if item.confidence >= 0.55][:2]
        if not selected_products and linked_products:
            selected_products = linked_products[:1]

        if not selected_products and fallback_results:
            selected_products = [item for item in fallback_results if item.confidence >= 0.55][:2]
            if not selected_products:
                selected_products = fallback_results[:1]

        for product in selected_products:
            product_lines.append(
                f"- {product.name} (SKU {product.sku}) | precio {product.currency} {product.price:.2f} | "
                f"stock {product.stock} | conf {product.confidence:.2f}"
            )

        product_context = "\n".join(product_lines)
        faq_context = "\n".join(faq_lines)
        return product_context, faq_context, len(product_lines) + len(faq_lines)

    def _emit_routing_decision(self, session_id: str, ctx: RoutingDecisionContext) -> None:
        if not self.rfc008_routing_log_enabled:
            return

        payload = {
            "event": "routing_decision",
            "session_id": session_id,
            "intent": ctx.intent,
            "query_type": ctx.query_type,
            "faq_evidence_score": round(ctx.faq_evidence_score, 4),
            "product_evidence_score": round(ctx.product_evidence_score, 4),
            "product_link_confidence": round(ctx.product_link_confidence, 4),
            "product_link_threshold_used": round(ctx.product_link_threshold_used, 4),
            "selected_branch": ctx.selected_branch,
            "dual_domain_required": ctx.dual_domain_required,
            "fallback_triggered": ctx.fallback_triggered,
            "fallback_context_items": ctx.fallback_context_items,
            "reason_path": ctx.reason_path,
        }
        self.logger.info(json.dumps(payload, ensure_ascii=True))

    def _finalize_response(
        self,
        state: SessionState,
        session_id: str,
        response: ChatResponse,
        ctx: RoutingDecisionContext,
    ) -> ChatResponse:
        self._emit_routing_decision(session_id, ctx)
        self._track_resolution_state(state, ctx.query_type, response.products)
        return response

    def _build_aggregate_product_response(
        self,
        aggregate_intent: str,
        state: SessionState,
        slots: PipelineSlots,
    ) -> ChatResponse | None:
        active_cursor = self._active_cursor(state)
        previous_filters = active_cursor.filters if active_cursor else state.last_filters
        current_filters = self._build_filters_from_slots(slots)
        effective_filters = self._merge_filters(previous_filters, current_filters)

        if aggregate_intent == "catalog":
            products = [self._to_product_match(product) for product in self.product_service.list_active()]
            if not products:
                return ChatResponse(
                    answer="No tengo productos activos para listar en este momento.",
                    intent="product",
                    model="backend-rules",
                    products=[],
                    faq_sections=[],
                )

            answer = f"Encontre {len(products)} productos activos:\n{self._format_list_rows(products)}"
            return ChatResponse(
                answer=answer,
                intent="product",
                model="backend-rules",
                products=products,
                faq_sections=[],
            )

        if aggregate_intent == "categories":
            categories = self.product_service.list_categories()
            if not categories:
                return ChatResponse(
                    answer="No tengo categorias de productos disponibles ahora.",
                    intent="product",
                    model="backend-rules",
                    products=[],
                    faq_sections=[],
                )

            return ChatResponse(
                answer=f"Categorias disponibles ({len(categories)}): {', '.join(categories)}.",
                intent="product",
                model="backend-rules",
                products=[],
                faq_sections=[],
            )

        if aggregate_intent.startswith("category_catalog:"):
            _, category = aggregate_intent.split(":", maxsplit=1)
            products = [self._to_product_match(product) for product in self.product_service.list_by_category(category)]
            if not products:
                return ChatResponse(
                    answer=f"No encontre productos activos para la categoria '{category}'.",
                    intent="product",
                    model="backend-rules",
                    products=[],
                    faq_sections=[],
                )

            answer = f"Encontre {len(products)} productos de la categoria '{category}':\n{self._format_list_rows(products)}"
            return ChatResponse(
                answer=answer,
                intent="product",
                model="backend-rules",
                products=products,
                faq_sections=[],
            )

        if aggregate_intent == "most_expensive":
            scoped = self._apply_filters(self.product_service.list_active(), effective_filters)
            product = max(scoped, key=lambda item: float(item.get("price", 0.0))) if scoped else None
            if not product:
                return ChatResponse(
                    answer="No tengo productos activos para comparar precios.",
                    intent="product",
                    model="backend-rules",
                    products=[],
                    faq_sections=[],
                )
            match = self._to_product_match(product)
            return ChatResponse(
                answer=self._format_point_answer(match, "price"),
                intent="product",
                model="backend-rules",
                products=[match],
                faq_sections=[],
            )

        if aggregate_intent.startswith("top_expensive:"):
            _, raw_limit = aggregate_intent.split(":", maxsplit=1)
            limit = max(1, min(int(raw_limit), 20))
            scoped = self._apply_filters(self.product_service.list_active(), effective_filters)
            ranked = sorted(
                scoped,
                key=lambda item: float(item.get("price", 0.0)),
                reverse=True,
            )
            top_ranked = [self._to_product_match(product) for product in ranked[:limit]]
            if not top_ranked:
                return ChatResponse(
                    answer="No tengo productos activos para comparar precios.",
                    intent="product",
                    model="backend-rules",
                    products=[],
                    faq_sections=[],
                )

            answer = (
                f"Top {len(top_ranked)} productos mas caros:\n"
                f"{self._format_list_rows(top_ranked, limit=len(top_ranked))}"
            )
            return ChatResponse(
                answer=answer,
                intent="product",
                model="backend-rules",
                products=top_ranked,
                faq_sections=[],
            )

        if aggregate_intent == "cheapest":
            scoped = self._apply_filters(self.product_service.list_active(), effective_filters)
            product = min(scoped, key=lambda item: float(item.get("price", 0.0))) if scoped else None
            if not product:
                return ChatResponse(
                    answer="No tengo productos activos para comparar precios.",
                    intent="product",
                    model="backend-rules",
                    products=[],
                    faq_sections=[],
                )
            match = self._to_product_match(product)
            return ChatResponse(
                answer=self._format_point_answer(match, "price"),
                intent="product",
                model="backend-rules",
                products=[match],
                faq_sections=[],
            )

        return None

    async def _ask_local(self, user_message: str, product_context: str, faq_context: str) -> str:
        system_prompt = (
            "Sos un asistente para una tienda. "
            "Reglas obligatorias: "
            "1) Nunca inventes precio o stock. "
            "2) Si no hay datos de producto confiables en el contexto, pedi aclaracion. "
            "3) Responde en espanol neutral, breve y util. "
            "4) Si no hay contexto suficiente, reconocelo explicitamente."
        )
        user_prompt = (
            f"Consulta del cliente:\n{user_message}\n\n"
            f"Contexto de productos:\n{product_context or 'Sin datos de productos'}\n\n"
            f"Contexto de negocio/FAQ:\n{faq_context or 'Sin datos de FAQ'}"
        )
        payload = {
            "model": self.ollama_model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "options": {"temperature": 0.2},
        }

        async with httpx.AsyncClient(timeout=45.0) as client:
            response = await client.post(f"{self.ollama_base_url}/api/chat", json=payload)
            response.raise_for_status()
            data = response.json()

        return data.get("message", {}).get("content", "No pude generar una respuesta en este momento.")

    @staticmethod
    def _extract_hf_answer(payload: Any) -> str:
        if isinstance(payload, list) and payload and isinstance(payload[0], dict):
            generated = payload[0].get("generated_text")
            if isinstance(generated, str) and generated.strip():
                return generated.strip()

        if isinstance(payload, dict):
            generated = payload.get("generated_text")
            if isinstance(generated, str) and generated.strip():
                return generated.strip()

        raise ProviderRuntimeError(
            "provider_bad_response",
            "El proveedor respondio con un formato no esperado.",
            status_code=502,
        )

    async def _ask_huggingface(self, model: str, user_message: str, product_context: str, faq_context: str) -> str:
        if not self.hf_api_token:
            raise ProviderRuntimeError(
                "provider_unavailable",
                "El proveedor Hugging Face no esta configurado en este entorno.",
                status_code=502,
            )

        prompt = (
            "Sos un asistente para una tienda. Responde breve y util. "
            "No inventes precio o stock. Si no hay datos, pedi aclaracion.\n\n"
            f"Consulta del cliente:\n{user_message}\n\n"
            f"Contexto de productos:\n{product_context or 'Sin datos de productos'}\n\n"
            f"Contexto de negocio/FAQ:\n{faq_context or 'Sin datos de FAQ'}"
        )
        payload = {
            "inputs": prompt,
            "parameters": {"temperature": 0.2, "return_full_text": False},
        }
        headers = {
            "Authorization": f"Bearer {self.hf_api_token}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=45.0) as client:
                response = await client.post(f"{self.hf_base_url}/{model}", json=payload, headers=headers)
                response.raise_for_status()
                data = response.json()
            return self._extract_hf_answer(data)
        except httpx.TimeoutException as exc:
            raise ProviderRuntimeError(
                "provider_timeout",
                "El proveedor no respondio a tiempo. Intenta nuevamente.",
                status_code=504,
            ) from exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in {401, 403}:
                raise ProviderRuntimeError(
                    "provider_auth_failed",
                    "No se pudo autenticar contra el proveedor seleccionado.",
                    status_code=502,
                ) from exc
            raise ProviderRuntimeError(
                "provider_unavailable",
                "El proveedor no esta disponible en este momento.",
                status_code=502,
            ) from exc
        except ProviderRuntimeError:
            raise
        except Exception as exc:
            raise ProviderRuntimeError(
                "provider_bad_response",
                "El proveedor devolvio una respuesta invalida.",
                status_code=502,
            ) from exc

    async def _ask_provider(
        self,
        provider: str,
        model: str | None,
        user_message: str,
        product_context: str,
        faq_context: str,
    ) -> str:
        if provider == "huggingface":
            if not model:
                raise ProviderValidationError(
                    "model_required_for_provider",
                    "El campo 'model' es obligatorio cuando provider=huggingface.",
                    status_code=422,
                    allowed_models=list(self.hf_models_allowlist),
                )
            return await self._ask_huggingface(model, user_message, product_context, faq_context)
        return await self._ask_local(user_message, product_context, faq_context)

    async def _ask_ollama(self, user_message: str, product_context: str, faq_context: str) -> str:
        return await self._ask_local(user_message, product_context, faq_context)

    async def handle_message(
        self,
        message: str,
        session_id: str = "default",
        provider: str = "local",
        model: str | None = None,
    ) -> ChatResponse:
        state = self._get_or_create_session(session_id)
        intent = self.classify_intent(message)
        slots = self._extract_slots(message, intent)
        decision = RoutingDecisionContext(
            intent=intent,
            query_type=slots.query_type,
            product_link_threshold_used=self.CONFIRM_THRESHOLD,
        )

        faq_first_enabled = self.rfc008_routing_enabled and self.rfc008_faq_first_enabled
        dynamic_threshold_enabled = self.rfc008_routing_enabled and self.rfc008_dynamic_threshold_enabled
        mixed_contract_enabled = self.rfc008_routing_enabled and self.rfc008_mixed_contract_enabled
        fallback_context_enabled = self.rfc008_routing_enabled and self.rfc008_fallback_context_enabled

        if slots.query_type == "follow_up":
            products, next_index, follow_up_error = self._resolve_follow_up(
                state,
                slots.nav_direction or "next",
                slots.nav_steps,
                slots.nav_is_chunk,
            )
            if not products:
                if follow_up_error == "exhausted":
                    response = ChatResponse(
                        answer=(
                            "No hay mas en la lista actual. Si queres, pedi 'anterior', "
                            "un nuevo ranking o una nueva lista base."
                        ),
                        intent="product",
                        model="backend-rules",
                        products=[],
                        faq_sections=[],
                    )
                    decision.selected_branch = "follow_up"
                    decision.reason_path = "follow_up_exhausted"
                    return self._finalize_response(state, session_id, response, decision)

                response = ChatResponse(
                    answer=(
                        "No tengo una lista activa para navegar. Primero pedi una lista base, "
                        "por ejemplo: 'lista completa de productos'."
                    ),
                    intent="product",
                    model="backend-rules",
                    products=[],
                    faq_sections=[],
                )
                decision.selected_branch = "follow_up"
                decision.reason_path = "follow_up_no_context"
                return self._finalize_response(state, session_id, response, decision)

            cursor = self._active_cursor(state)
            if cursor:
                cursor.current_index = next_index

            if slots.requested_field in {"price", "stock"} and len(products) == 1:
                answer = self._format_point_answer(products[0], slots.requested_field)
            elif slots.nav_is_chunk:
                direction_label = "siguientes" if slots.nav_direction == "next" else "anteriores"
                answer = (
                    f"Aca tenes los {len(products)} {direction_label} de la lista activa:\n"
                    + self._format_list_rows(products, limit=len(products))
                )
            else:
                lead = "Sigue este producto:" if slots.nav_direction == "next" else "Este es el anterior:"
                answer = lead + "\n" + self._format_list_rows(products, limit=1)

            response = ChatResponse(
                answer=answer,
                intent="product",
                model="backend-rules",
                products=products,
                faq_sections=[],
            )
            decision.selected_branch = "follow_up"
            decision.reason_path = "follow_up_navigation"
            return self._finalize_response(state, session_id, response, decision)

        if slots.aggregate_intent:
            aggregate_response = self._build_aggregate_product_response(slots.aggregate_intent, state, slots)
            if aggregate_response:
                aggregate_filters: dict[str, str] = {}
                if slots.aggregate_intent.startswith("category_catalog:"):
                    _, category = slots.aggregate_intent.split(":", maxsplit=1)
                    aggregate_filters["category"] = category
                elif slots.aggregate_intent != "catalog":
                    active_cursor = self._active_cursor(state)
                    previous_filters = active_cursor.filters if active_cursor else state.last_filters
                    current_filters = self._build_filters_from_slots(slots)
                    aggregate_filters = self._merge_filters(previous_filters, current_filters)

                if aggregate_response.products:
                    page_size = 8 if slots.aggregate_intent in {"catalog"} or slots.aggregate_intent.startswith("category_catalog:") else len(aggregate_response.products)
                    sort: str | None = None
                    if slots.aggregate_intent in {"most_expensive", "top_expensive:5"} or slots.aggregate_intent.startswith("top_expensive:"):
                        sort = "price_desc"
                    elif slots.aggregate_intent == "cheapest":
                        sort = "price_asc"
                    self._set_active_cursor(
                        state,
                        aggregate_response.products,
                        page_size=page_size,
                        filters=aggregate_filters,
                        sort=sort,
                    )

                decision.selected_branch = "aggregate"
                decision.reason_path = f"aggregate_{slots.aggregate_intent}"
                return self._finalize_response(state, session_id, aggregate_response, decision)

        linked_entities = self._entity_linking(message, slots, state)
        fallback_products: list[ProductMatch] = []
        faq_matches_raw = self.faq_service.find_relevant(message, limit=2)
        faq_matches = [FaqSection(title=section.title, content=section.content, score=score) for section, score in faq_matches_raw]
        faq_evidence_score = self._normalize_faq_score(faq_matches_raw)
        product_link_confidence = linked_entities[0].confidence if linked_entities else 0.0
        product_evidence_score = product_link_confidence
        explicit_product_signal = self._has_explicit_product_signal(message)
        intent_signal = self._derive_intent_signal(intent, explicit_product_signal)
        product_link_threshold = self._resolve_product_link_threshold(
            intent_signal,
            faq_evidence_score,
            explicit_product_signal,
            dynamic_threshold_enabled,
        )

        decision.faq_evidence_score = faq_evidence_score
        decision.product_evidence_score = product_evidence_score
        decision.product_link_confidence = product_link_confidence
        decision.product_link_threshold_used = product_link_threshold

        if (
            faq_first_enabled
            and faq_matches
            and faq_evidence_score >= self.FAQ_STRONG_MIN
            and product_link_confidence < product_link_threshold
            and not explicit_product_signal
        ):
            response = ChatResponse(
                answer=faq_matches[0].content,
                intent="faq",
                model="backend-rules",
                products=[],
                faq_sections=faq_matches,
            )
            decision.selected_branch = "faq"
            decision.reason_path = "faq_first_evidence_gate"
            return self._finalize_response(state, session_id, response, decision)

        mixed_qualified = self._qualifies_mixed(
            faq_evidence_score,
            product_link_confidence,
            mixed_contract_enabled,
        )
        if mixed_qualified and faq_matches and linked_entities:
            top_products = [self._to_product_match(item.product, confidence=item.confidence) for item in linked_entities]
            mixed_answer = self._compose_mixed_answer(
                self._product_line_for_mixed(top_products[0], slots.requested_field),
                self._faq_line_for_mixed(faq_matches[0]),
            )
            response = ChatResponse(
                answer=mixed_answer,
                intent="mixed",
                model="backend-rules",
                products=top_products,
                faq_sections=faq_matches,
            )
            decision.selected_branch = "mixed"
            decision.dual_domain_required = True
            decision.reason_path = "mixed_dual_domain_contract"
            return self._finalize_response(state, session_id, response, decision)

        if intent in {"product", "mixed"} or slots.requested_field:
            if linked_entities:
                top = linked_entities[0]
                top_product = self._to_product_match(top.product, confidence=top.confidence)
                top_products = [self._to_product_match(item.product, confidence=item.confidence) for item in linked_entities]

                if top.confidence >= self.AUTO_RESOLVE_THRESHOLD:
                    if slots.requested_field in {"price", "stock"}:
                        answer = self._format_point_answer(top_product, slots.requested_field)
                    else:
                        answer = "Producto encontrado:\n" + self._format_list_rows([top_product], limit=1)

                    if intent == "mixed" and faq_matches:
                        answer += f"\n\nSobre tu consulta adicional: {faq_matches[0].content}"

                    response = ChatResponse(
                        answer=answer,
                        intent="product" if intent != "faq" else intent,
                        model="backend-rules",
                        products=top_products,
                        faq_sections=faq_matches,
                    )
                    decision.selected_branch = "product"
                    decision.reason_path = "product_auto_resolve"
                    return self._finalize_response(state, session_id, response, decision)

                if product_link_threshold <= top.confidence < self.AUTO_RESOLVE_THRESHOLD:
                    options = self._format_entity_options(linked_entities)
                    answer = (
                        "Creo que te referis a uno de estos productos. Confirmame cual es el correcto: "
                        f"{options}."
                    )
                    response = ChatResponse(
                        answer=answer,
                        intent="product",
                        model="backend-rules",
                        products=top_products,
                        faq_sections=faq_matches,
                    )
                    decision.selected_branch = "product"
                    decision.reason_path = "product_confirmation"
                    return self._finalize_response(state, session_id, response, decision)

                if explicit_product_signal or slots.requested_field or intent == "product":
                    options = self._format_entity_options(linked_entities)
                    answer = (
                        "Necesito una aclaracion para identificar el producto con precision. "
                        f"Opciones cercanas: {options}."
                    )
                    response = ChatResponse(
                        answer=answer,
                        intent="product",
                        model="backend-rules",
                        products=top_products,
                        faq_sections=faq_matches,
                    )
                    decision.selected_branch = "product"
                    decision.reason_path = "product_clarification_required"
                    return self._finalize_response(state, session_id, response, decision)

                if faq_matches:
                    response = ChatResponse(
                        answer=faq_matches[0].content,
                        intent="faq",
                        model="backend-rules",
                        products=top_products,
                        faq_sections=faq_matches,
                    )
                    decision.selected_branch = "faq"
                    decision.reason_path = "faq_over_weak_product"
                    return self._finalize_response(state, session_id, response, decision)

            # Retrieval-first fallback: antes de informar falta de datos, se consulta catalogo.
            fallback_results = self.product_service.search(message, limit=3)
            fallback_products = [
                self._to_product_match(item.product, confidence=item.confidence)
                for item in fallback_results
            ]

            if fallback_products and fallback_products[0].confidence >= product_link_threshold and (
                explicit_product_signal or slots.requested_field or intent == "product"
            ):
                answer = "Te comparto lo mas cercano que encontre:\n" + self._format_list_rows(fallback_products, limit=3)
                response = ChatResponse(
                    answer=answer,
                    intent="product",
                    model="backend-rules",
                    products=fallback_products,
                    faq_sections=faq_matches,
                )
                decision.selected_branch = "product"
                decision.product_link_confidence = fallback_products[0].confidence
                decision.product_evidence_score = fallback_products[0].confidence
                decision.reason_path = "product_search_fallback"
                return self._finalize_response(state, session_id, response, decision)

            if slots.requested_field in {"price", "stock"} or intent == "product" or explicit_product_signal:
                option_products = fallback_products
                if not option_products:
                    option_products = [
                        self._to_product_match(product, confidence=0.5)
                        for product in self.product_service.list_active()[:3]
                    ]

                options = ", ".join([f"{item.name} (SKU {item.sku})" for item in option_products[:3]])
                response = ChatResponse(
                    answer=(
                        "Necesito una aclaracion para identificar el producto con precision. "
                        f"Opciones cercanas: {options}."
                    ),
                    intent="product",
                    model="backend-rules",
                    products=option_products,
                    faq_sections=faq_matches,
                )
                decision.selected_branch = "product"
                decision.reason_path = "product_clarification_search"
                return self._finalize_response(state, session_id, response, decision)

            if faq_matches:
                response = ChatResponse(
                    answer=f"Sobre tu consulta, esto es lo que tengo: {faq_matches[0].content}",
                    intent="faq",
                    model="backend-rules",
                    products=fallback_products,
                    faq_sections=faq_matches,
                )
                decision.selected_branch = "faq"
                decision.reason_path = "faq_after_product_search"
                return self._finalize_response(state, session_id, response, decision)

            response = ChatResponse(
                answer=(
                    "No pude identificar el producto con la informacion actual. "
                    "Pasame SKU o nombre exacto y lo resuelvo al toque."
                ),
                intent="product",
                model="backend-rules",
                products=fallback_products,
                faq_sections=[],
            )
            decision.selected_branch = "product"
            decision.reason_path = "product_no_match"
            return self._finalize_response(state, session_id, response, decision)

        if faq_matches:
            response = ChatResponse(
                answer=faq_matches[0].content,
                intent="faq",
                model="backend-rules",
                products=[],
                faq_sections=faq_matches,
            )
            decision.selected_branch = "faq"
            decision.reason_path = "faq_direct"
            return self._finalize_response(state, session_id, response, decision)

        # Fallback general solo si no hay ruta deterministica.
        product_context = ""
        faq_context = ""
        fallback_context_items = 0
        if fallback_context_enabled:
            if not fallback_products and not linked_entities:
                fallback_results = self.product_service.search(message, limit=3)
                fallback_products = [
                    self._to_product_match(item.product, confidence=item.confidence)
                    for item in fallback_results
                ]
            product_context, faq_context, fallback_context_items = self._build_fallback_context(
                faq_matches,
                linked_entities,
                fallback_products,
            )

        try:
            answer = await self._ask_provider(
                provider,
                model,
                message,
                product_context=product_context,
                faq_context=faq_context,
            )
            response_model = self.ollama_model if provider == "local" else (model or "huggingface")
            response = ChatResponse(
                answer=answer,
                intent=intent,
                model=response_model,
                products=[],
                faq_sections=[],
            )
            decision.selected_branch = "fallback"
            decision.fallback_triggered = True
            decision.fallback_context_items = fallback_context_items
            decision.reason_path = "llm_fallback"
            return self._finalize_response(state, session_id, response, decision)
        except (ProviderValidationError, ProviderRuntimeError):
            raise
        except Exception:
            response = ChatResponse(
                answer=(
                    "No tengo suficiente contexto para responder con precision ahora mismo. "
                    "Si queres, probamos con una consulta mas concreta."
                ),
                intent=intent,
                model="backend-rules",
                products=[],
                faq_sections=[],
            )
            decision.selected_branch = "fallback"
            decision.fallback_triggered = True
            decision.fallback_context_items = fallback_context_items
            decision.reason_path = "llm_fallback_exception"
            return self._finalize_response(state, session_id, response, decision)
