import json
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path


def _normalize(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value.lower())
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", ascii_only).strip()


@dataclass
class ProductMatchResult:
    product: dict
    confidence: float


@dataclass
class EntityLinkCandidate:
    product: dict
    confidence: float
    matched_alias: str


class ProductService:
    SAFE_FIELDS = ("id", "sku", "name", "category", "price", "currency", "stock")
    ENTITY_NOISE_TERMS = {
        "producto",
        "productos",
        "precio",
        "stock",
        "hay",
        "tienen",
        "tenes",
        "tene",
        "cuanto",
        "cuesta",
        "sale",
        "del",
        "de",
        "el",
        "la",
        "los",
        "las",
        "un",
        "una",
        "quiero",
        "ver",
        "mostrar",
        "dame",
        "lista",
        "catalogo",
        "cual",
        "es",
        "al",
    }

    def __init__(self, products_path: str) -> None:
        self.products_path = Path(products_path)
        self.products = self._load_products()
        self._aliases_by_sku = self._build_alias_index()

    def _load_products(self) -> list[dict]:
        with self.products_path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)

        if not isinstance(data, list):
            raise ValueError("products.json must contain a list")

        return [item for item in data if item.get("active", False)]

    @staticmethod
    def _tokenize(value: str) -> list[str]:
        return re.findall(r"[a-z0-9]{2,}", _normalize(value))

    @classmethod
    def _strip_entity_noise(cls, value: str) -> str:
        tokens = [token for token in cls._tokenize(value) if token not in cls.ENTITY_NOISE_TERMS]
        if not tokens:
            return _normalize(value)
        return " ".join(tokens)

    def _build_aliases(self, product: dict) -> set[str]:
        aliases: set[str] = set()
        sku = _normalize(str(product.get("sku", "")))
        name = _normalize(str(product.get("name", "")))
        category = _normalize(str(product.get("category", "")))
        description = _normalize(str(product.get("description_short", "")))

        if sku:
            aliases.add(sku)
            aliases.add(sku.replace("-", ""))

        if name:
            aliases.add(name)

        if category:
            aliases.add(category)

        name_tokens = [token for token in self._tokenize(name) if len(token) >= 3]
        for token in name_tokens:
            if len(token) >= 4:
                aliases.add(token)

        for index in range(len(name_tokens) - 1):
            aliases.add(f"{name_tokens[index]} {name_tokens[index + 1]}")

        if name_tokens:
            aliases.add(name_tokens[0])
            aliases.add(name_tokens[-1])
            aliases.add(f"{name_tokens[0]} {name_tokens[-1]}")
            if category:
                aliases.add(f"{category} {name_tokens[0]}")

        description_tokens = [token for token in self._tokenize(description) if len(token) >= 5]
        for token in description_tokens[:3]:
            aliases.add(token)

        if "auriculares" in name_tokens:
            aliases.add("auris")
            aliases.add("auriculares")
        if "monitor" in name_tokens:
            aliases.add("monitor")
        if "router" in name_tokens:
            aliases.add("wifi")
            aliases.add("router wifi")
        if "repeater" in name_tokens:
            aliases.add("extensor wifi")

        return {alias for alias in aliases if alias}

    def _build_alias_index(self) -> dict[str, set[str]]:
        aliases_by_sku: dict[str, set[str]] = {}
        for product in self.products:
            sku = str(product.get("sku", ""))
            if not sku:
                continue
            aliases_by_sku[sku] = self._build_aliases(product)
        return aliases_by_sku

    def count(self) -> int:
        return len(self.products)

    def list_active(self) -> list[dict]:
        return list(self.products)

    def to_public_product(self, product: dict) -> dict:
        return {field: product.get(field) for field in self.SAFE_FIELDS}

    def list_categories(self) -> list[str]:
        categories = {_normalize(str(item.get("category", ""))) for item in self.products}
        return sorted(category for category in categories if category)

    @staticmethod
    def _category_variants(category: str) -> set[str]:
        normalized = _normalize(category)
        if not normalized:
            return set()

        variants = {normalized}
        if normalized.endswith("s"):
            variants.add(normalized[:-1])
        else:
            variants.add(f"{normalized}s")
        return {variant for variant in variants if variant}

    def resolve_category(self, query: str) -> str | None:
        query_n = _normalize(query)
        if not query_n:
            return None

        for category in self.list_categories():
            for variant in self._category_variants(category):
                if re.search(rf"\b{re.escape(variant)}\b", query_n):
                    return category
        return None

    def detect_category_catalog_intent(self, query: str) -> str | None:
        query_n = _normalize(query)
        category = self.resolve_category(query_n)
        if not category:
            return None

        for variant in self._category_variants(category):
            patterns = (
                rf"\bque\s+{re.escape(variant)}\s+(?:tien\w*|tene\w*)\b",
                rf"\blos?\s+{re.escape(variant)}\s+que\s+(?:tien\w*|tene\w*)\b",
                rf"\b{re.escape(variant)}\s+que\s+(?:tien\w*|tene\w*)\b",
                rf"\bproductos?\s+de\s+{re.escape(variant)}\b",
                rf"\blista(?:do)?\s+de\s+{re.escape(variant)}\b",
                rf"\b{re.escape(variant)}\s+disponibles?\b",
                rf"\bque\s+hay\s+de\s+{re.escape(variant)}\b",
                rf"\bmostra(?:me|r)\s+{re.escape(variant)}\b",
            )
            if any(re.search(pattern, query_n) for pattern in patterns):
                return category

        return None

    def list_by_category(self, category: str) -> list[dict]:
        category_n = _normalize(category)
        if not category_n:
            return []

        return [
            product
            for product in self.products
            if _normalize(str(product.get("category", ""))) == category_n
        ]

    def get_most_expensive(self) -> dict | None:
        if not self.products:
            return None
        return max(self.products, key=lambda item: float(item.get("price", 0.0)))

    def get_cheapest(self) -> dict | None:
        if not self.products:
            return None
        return min(self.products, key=lambda item: float(item.get("price", 0.0)))

    def find_by_sku(self, query: str) -> ProductMatchResult | None:
        query_clean = _normalize(query).replace(" ", "")
        for product in self.products:
            sku_clean = _normalize(str(product.get("sku", ""))).replace(" ", "")
            if sku_clean and sku_clean == query_clean:
                return ProductMatchResult(product=product, confidence=1.0)
        return None

    def get_by_sku(self, sku: str) -> dict | None:
        sku_n = _normalize(sku)
        for product in self.products:
            product_sku = _normalize(str(product.get("sku", "")))
            if product_sku == sku_n:
                return product
        return None

    def link_entities(self, query: str, limit: int = 3) -> list[EntityLinkCandidate]:
        query_n = _normalize(query)
        if not query_n:
            return []

        sku_match = re.search(r"\b[A-Za-z]{2,5}-\d{3,5}\b", query)
        if sku_match:
            found = self.find_by_sku(sku_match.group(0))
            if found:
                return [
                    EntityLinkCandidate(
                        product=found.product,
                        confidence=1.0,
                        matched_alias=_normalize(str(found.product.get("sku", ""))),
                    )
                ]

        query_core = self._strip_entity_noise(query_n)
        scored: list[EntityLinkCandidate] = []

        for product in self.products:
            sku = str(product.get("sku", ""))
            aliases = self._aliases_by_sku.get(sku, set())
            best_score = 0.0
            best_alias = ""

            for alias in aliases:
                if not alias:
                    continue

                if query_core == alias:
                    score = 1.0
                elif query_core and query_core in alias and len(query_core) >= 4:
                    score = 0.86
                elif alias in query_core and len(alias) >= 5:
                    score = 0.88
                else:
                    score = SequenceMatcher(None, query_core, alias).ratio()

                if score > best_score:
                    best_score = score
                    best_alias = alias

            if best_score >= 0.45:
                scored.append(
                    EntityLinkCandidate(
                        product=product,
                        confidence=best_score,
                        matched_alias=best_alias,
                    )
                )

        scored.sort(key=lambda item: item.confidence, reverse=True)
        return scored[:limit]

    def search(self, query: str, limit: int = 3) -> list[ProductMatchResult]:
        candidates = self.link_entities(query, limit=limit)
        return [
            ProductMatchResult(product=item.product, confidence=item.confidence)
            for item in candidates
        ]
