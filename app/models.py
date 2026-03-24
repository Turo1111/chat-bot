from typing import Literal

from pydantic import BaseModel, Field


IntentType = Literal["product", "faq", "mixed"]
ChatProvider = Literal["local", "huggingface"]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    session_id: str = Field(default="default", min_length=1, max_length=128)
    provider: ChatProvider = "local"
    model: str | None = None


class ProductMatch(BaseModel):
    id: int
    sku: str
    name: str
    category: str
    price: float
    currency: str
    stock: int
    confidence: float


class FaqSection(BaseModel):
    title: str
    content: str
    score: int


class ChatResponse(BaseModel):
    answer: str
    intent: IntentType
    model: str
    products: list[ProductMatch] = Field(default_factory=list)
    faq_sections: list[FaqSection] = Field(default_factory=list)
