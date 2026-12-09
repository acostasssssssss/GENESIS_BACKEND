from datetime import datetime, timezone
import re
import unicodedata

from app.domain.entities.memory import MemoryFactEntity

_STOPWORDS: frozenset[str] = frozenset(
    {
        # Español
        "el", "la", "los", "las", "un", "una", "unos", "unas",
        "de", "del", "al", "en", "con", "sin", "por", "para", "sobre",
        "entre", "hacia", "desde", "hasta", "segun", "contra",
        "y", "e", "o", "u", "ni", "pero", "sino", "que", "cual", "cuales",
        "quien", "quienes", "donde", "cuando", "cuanto", "como",
        "es", "son", "era", "fue", "ser", "esta", "estan", "estar",
        "hay", "tiene", "tienen", "tengo", "puedes", "puede", "puedo",
        "hacer", "haz", "dime", "dame", "quiero", "necesito",
        "mi", "mis", "tu", "tus", "su", "sus", "nuestro", "nuestra",
        "me", "te", "se", "le", "les", "lo", "nos",
        "este", "esta", "estos", "estas", "ese", "esa", "esos", "esas",
        "aqui", "ahi", "alli", "hoy", "ayer", "manana", "ahora",
        "si", "no", "ya", "muy", "mas", "menos", "bien", "mal",
        "hola", "buenas", "buenos", "dias", "tardes", "noches",
        "gracias", "porfa", "favor", "oye", "genesis", "jenesis",
        "hora", "dia", "fecha", "tiempo", "tal", "todo", "nada",
        # Inglés
        "the", "and", "for", "with", "from", "this", "that", "these", "those",
        "what", "which", "who", "where", "when", "how", "why",
        "is", "are", "was", "were", "be", "been", "being",
        "have", "has", "had", "do", "does", "did", "can", "could", "will", "would",
        "to", "of", "in", "on", "at", "by", "as", "an", "or", "not", "but",
        "my", "your", "his", "her", "our", "their", "me", "you", "it",
        "hi", "hello", "hey", "thanks", "please", "time",
    }
)

_PROJECT_KEYWORDS: frozenset[str] = frozenset(
    {
        "creditrack", "genesis", "backend", "frontend", "mobile",
        "ruta", "rutas", "carpeta", "carpetas", "proyecto", "proyectos",
        "repo", "repos", "repositorio", "repositorios", "path", "paths",
        "api", "app", "deploy", "deployment", "branch", "rama", "ramas",
        "git", "github", "puerto", "servidor", "docker", "tauri",
        "vite", "fastapi", "postgres", "postgresql", "neon", "sqlite",
        "saas", "codigo", "codebase", "build", "test", "tests",
    }
)

_CORE_FALLBACK_CATEGORIES: frozenset[str] = frozenset(
    {"identidad", "preferencias", "profile", "preference"}
)

_PROJECT_CATEGORIES: frozenset[str] = frozenset({"proyectos", "project"})


def normalize_text(text: str) -> str:
    """Minúsculas, sin tildes y solo caracteres alfanuméricos separados por espacio."""
    decomposed = unicodedata.normalize("NFD", (text or "").lower())
    without_accents = "".join(
        ch for ch in decomposed if unicodedata.category(ch) != "Mn"
    )
    cleaned = re.sub(r"[^a-z0-9]+", " ", without_accents)
    return re.sub(r"\s+", " ", cleaned).strip()


def tokenize(text: str) -> list[str]:
    """Tokeniza un texto normalizado descartando stopwords y tokens de 1 carácter."""
    norm = normalize_text(text)
    if not norm:
        return []
    return [tok for tok in norm.split() if len(tok) >= 2 and tok not in _STOPWORDS]


def _recency_timestamp(fact: MemoryFactEntity) -> float:
    raw = fact.updated_at if fact.updated_at is not None else fact.created_at
    if isinstance(raw, datetime):
        if raw.tzinfo is None:
            return raw.replace(tzinfo=timezone.utc).timestamp()
        return raw.timestamp()
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc).timestamp()
            return parsed.timestamp()
        except ValueError:
            return 0.0
    return 0.0


class MemoryRelevanceSelector:
    """Selector ligero y determinista de recuerdos relevantes dentro de un presupuesto."""

    def __init__(self, max_items: int = 6, max_chars: int = 1800) -> None:
        self._max_items = max(1, int(max_items))
        self._max_chars = max(64, int(max_chars))

    def select_facts(
        self,
        user_message: str,
        facts: list[MemoryFactEntity],
        max_items: int | None = None,
    ) -> list[MemoryFactEntity]:
        if not facts:
            return []

        limit = max(1, int(max_items)) if max_items is not None else self._max_items

        pinned: list[MemoryFactEntity] = []
        unpinned: list[MemoryFactEntity] = []
        for fact in facts:
            if getattr(fact, "is_pinned", False):
                pinned.append(fact)
            else:
                unpinned.append(fact)

        pinned.sort(
            key=lambda f: (int(f.importance), _recency_timestamp(f)),
            reverse=True,
        )

        if len(pinned) >= limit:
            return pinned[:limit]

        remaining_slots = limit - len(pinned)
        query_tokens = set(tokenize(user_message))
        project_hits = query_tokens & _PROJECT_KEYWORDS

        scored_unpinned: list[tuple[float, int, float, MemoryFactEntity]] = []

        if query_tokens:
            for fact in unpinned:
                norm_key = normalize_text(fact.key.replace("_", " "))
                norm_cat = normalize_text(fact.category)
                norm_content = normalize_text(fact.content)

                key_tokens = set(tokenize(norm_key))
                cat_tokens = set(tokenize(norm_cat))
                content_tokens = set(tokenize(norm_content))

                score = 0.0

                key_overlap = query_tokens & key_tokens
                cat_overlap = query_tokens & cat_tokens
                content_overlap = query_tokens & content_tokens

                score += len(key_overlap) * 6.0
                score += len(cat_overlap) * 3.0
                score += len(content_overlap) * 1.5

                # Coincidencia por subcadena para tokens >= 4 (ej. "creditrack" en "creditrackpaths")
                for tok in query_tokens:
                    if len(tok) < 4:
                        continue
                    if tok not in key_overlap and tok in norm_key:
                        score += 4.0
                    if tok not in content_overlap and tok in norm_content:
                        score += 1.0

                # Afinidad de proyecto/contexto
                if project_hits:
                    all_fact_tokens = key_tokens | cat_tokens | content_tokens
                    matched_project = bool(project_hits & all_fact_tokens) or any(
                        p in norm_key or p in norm_content for p in project_hits
                    )
                    if matched_project:
                        score += 4.0
                        if (fact.category or "").strip().lower() in _PROJECT_CATEGORIES:
                            score += 2.0

                if score > 0.0:
                    scored_unpinned.append(
                        (score, int(fact.importance), _recency_timestamp(fact), fact)
                    )

        if scored_unpinned:
            scored_unpinned.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
            chosen_unpinned = [item[3] for item in scored_unpinned[:remaining_slots]]
            return [*pinned, *chosen_unpinned]

        # Fallback para mensajes genéricos ("hola", "qué hora es", sin matches léxicos):
        # solo recuerdos fijados + hasta 2 recientes de identidad/preferencias.
        core_candidates = [
            f
            for f in unpinned
            if (f.category or "").strip().lower() in _CORE_FALLBACK_CATEGORIES
        ]
        core_candidates.sort(
            key=lambda f: (_recency_timestamp(f), int(f.importance)),
            reverse=True,
        )
        fallback_slots = min(2, remaining_slots)
        return [*pinned, *core_candidates[:fallback_slots]]

    def format_context(
        self,
        facts: list[MemoryFactEntity],
        max_items: int | None = None,
        max_chars: int | None = None,
    ) -> str | None:
        if not facts:
            return None

        limit_items = (
            max(1, int(max_items)) if max_items is not None else self._max_items
        )
        limit_chars = (
            max(16, int(max_chars)) if max_chars is not None else self._max_chars
        )

        lines: list[str] = []
        current_len = 0

        for fact in facts[:limit_items]:
            line = f"- [{fact.category}] {fact.key}: {fact.content}"
            separator_len = 1 if lines else 0

            if current_len + separator_len + len(line) <= limit_chars:
                lines.append(line)
                current_len += separator_len + len(line)
                continue

            # Si no cabe completo:
            remaining = limit_chars - current_len - separator_len
            if not lines:
                # Garantiza al menos el primer recuerdo truncado dentro del presupuesto
                if limit_chars <= 3:
                    lines.append(line[:limit_chars])
                else:
                    lines.append(line[: limit_chars - 3].rstrip() + "...")
                break
            if remaining >= 40 and getattr(fact, "is_pinned", False):
                lines.append(line[: remaining - 3].rstrip() + "...")
            break

        return "\n".join(lines) if lines else None

    def build_memory_context(
        self,
        user_message: str,
        facts: list[MemoryFactEntity],
        max_items: int | None = None,
        max_chars: int | None = None,
    ) -> str | None:
        selected = self.select_facts(
            user_message=user_message,
            facts=facts,
            max_items=max_items,
        )
        return self.format_context(
            facts=selected,
            max_items=max_items,
            max_chars=max_chars,
        )
