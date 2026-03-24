import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.models import ChatRequest, ChatResponse
from app.services.chat_service import ChatService, ProviderRuntimeError, ProviderValidationError
from app.services.faq_service import FaqService
from app.services.product_service import ProductService


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_PRODUCTS = BASE_DIR / "data" / "products.json"
KNOWLEDGE_BUSINESS = BASE_DIR / "knowledge" / "business.md"


def _load_dotenv_if_present(env_path: Path) -> None:
    if not env_path.exists() or not env_path.is_file():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", maxsplit=1)
        env_key = key.strip()
        if not env_key or env_key in os.environ:
            continue

        env_value = value.strip().strip('"').strip("'")
        os.environ[env_key] = env_value


_load_dotenv_if_present(BASE_DIR / ".env")

product_service = ProductService(str(DATA_PRODUCTS))
faq_service = FaqService(str(KNOWLEDGE_BUSINESS))
chat_service = ChatService(product_service=product_service, faq_service=faq_service)

app = FastAPI(title="Local Demo Chatbot", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "model": chat_service.ollama_model,
        "products_loaded": product_service.count(),
    }


@app.post("/chat", response_model=ChatResponse)
async def chat(payload: ChatRequest) -> ChatResponse:
    try:
        provider, model = chat_service.validate_request_provider_model(payload.provider, payload.model)
        return await chat_service.handle_message(
            payload.message,
            payload.session_id,
            provider=provider,
            model=model,
        )
    except ProviderValidationError as exc:
        detail: dict = {"code": exc.code, "message": exc.message}
        if exc.allowed_models:
            detail["allowed_models"] = exc.allowed_models
        raise HTTPException(status_code=exc.status_code, detail=detail) from exc
    except ProviderRuntimeError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc


@app.get("/chat/providers")
def chat_providers() -> dict:
    return chat_service.provider_metadata()
