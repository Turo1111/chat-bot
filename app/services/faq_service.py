import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path


def _normalize(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value.lower())
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", ascii_only).strip()


def _tokenize(value: str) -> set[str]:
    tokens = {
        token
        for token in re.findall(r"[a-z0-9]{3,}", _normalize(value))
        if token not in FAQ_STOPWORDS
    }
    for token in list(tokens):
        canonical = TOKEN_SYNONYMS.get(token)
        if canonical:
            tokens.add(canonical)
    return tokens


TOKEN_SYNONYMS = {
    "direccion": "ubicacion",
    "donde": "ubicacion",
    "queda": "ubicacion",
    "local": "ubicacion",
    "sucursal": "ubicacion",
    "showroom": "ubicacion",
    "retiro": "ubicacion",
    "hora": "horarios",
    "abren": "horarios",
    "cierran": "horarios",
}

FAQ_STOPWORDS = {
    "que",
    "como",
    "para",
    "con",
    "por",
    "del",
    "las",
    "los",
    "una",
    "uno",
}


@dataclass
class Section:
    title: str
    content: str
    tokens: set[str]


class FaqService:
    def __init__(self, markdown_path: str) -> None:
        self.markdown_path = Path(markdown_path)
        self.sections = self._parse_sections()

    def _parse_sections(self) -> list[Section]:
        raw = self.markdown_path.read_text(encoding="utf-8")
        parts = re.split(r"^##\s+", raw, flags=re.MULTILINE)
        sections: list[Section] = []

        for part in parts[1:]:
            lines = part.splitlines()
            if not lines:
                continue

            title = lines[0].strip()
            content = "\n".join(lines[1:]).strip()
            tokens = _tokenize(f"{title} {content}")
            sections.append(Section(title=title, content=content, tokens=tokens))

        return sections

    def find_relevant(self, query: str, limit: int = 3) -> list[tuple[Section, int]]:
        query_normalized = _normalize(query)
        query_tokens = _tokenize(query)
        if not query_tokens:
            return []

        scored: list[tuple[Section, int]] = []
        for section in self.sections:
            overlap = len(query_tokens.intersection(section.tokens))
            if overlap > 0:
                scored.append((section, overlap))

        if not scored and self._is_location_query(query_normalized):
            scored = self._location_fallback_matches()

        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:limit]

    @staticmethod
    def _is_location_query(query_normalized: str) -> bool:
        location_keywords = (
            "ubicacion",
            "direccion",
            "donde",
            "local",
            "sucursal",
            "showroom",
            "queda",
        )
        return any(keyword in query_normalized for keyword in location_keywords)

    def _location_fallback_matches(self) -> list[tuple[Section, int]]:
        fallback: list[tuple[Section, int]] = []
        for section in self.sections:
            title_n = _normalize(section.title)
            content_n = _normalize(section.content)
            if "ubicacion" in title_n or "showroom" in content_n or "direccion" in content_n:
                fallback.append((section, 1))
        return fallback
