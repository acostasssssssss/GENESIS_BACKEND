from dataclasses import dataclass
import re
import unicodedata


@dataclass(frozen=True)
class ExtractedMemory:
    category: str
    key: str
    content: str
    importance: int = 3


_EXPLICIT_TRIGGER_RE = re.compile(
    r"(?:^|[\s,.;:])"
    r"(?:por\s+favor\s+)?"
    r"(?:recuerda|acuerdate|acuérdate|"
    r"guarda\s+en\s+(?:tu\s+)?memoria|"
    r"anota\s+en\s+(?:tu\s+)?memoria|"
    r"no\s+(?:te\s+)?olvides|"
    r"ten\s+en\s+cuenta)"
    r"\s+(?:de\s+)?que\s+(?P<body>.+)$",
    re.IGNORECASE,
)

_DIRECT_MY_FACT_RE = re.compile(
    r"^\s*mi\s+(?P<subject>[a-zA-ZáéíóúüñÁÉÍÓÚÜÑ0-9\s_-]{2,45}?)\s+"
    r"(?:es|son)\s+(?P<value>.{1,180})$",
    re.IGNORECASE,
)

_KEY_VALUE_CLAUSE_RE = re.compile(
    r"^(?P<subject>[a-zA-ZáéíóúüñÁÉÍÓÚÜÑ0-9\s_-]{2,60}?)\s+"
    r"(?:es|son|est[aá]\s+en|queda\s+en|corre\s+en|usa)\s+"
    r"(?P<value>.{1,200})$",
    re.IGNORECASE,
)

_LEADING_ARTICLES_RE = re.compile(
    r"^(?:el|la|los|las|un|una|mi|mis|tu|tus|su|sus|nuestro|nuestra)\s+",
    re.IGNORECASE,
)

_QUESTION_START_RE = re.compile(
    r"^\s*(?:¿|qu[eé]\b|cu[aá]l(?:es)?\b|qui[eé]n(?:es)?\b|d[oó]nde\b|cu[aá]ndo\b|c[oó]mo\b|recuerdas\b)",
    re.IGNORECASE,
)

_IDENTITY_HINTS: tuple[str, ...] = (
    "nombre", "apellido", "correo", "email", "mail", "telefono", "celular",
    "ciudad", "pais", "profesion", "cargo", "edad", "cumpleanos", "usuario",
    "github", "soy",
)
_PROJECT_HINTS: tuple[str, ...] = (
    "puerto", "backend", "frontend", "proyecto", "repo", "repositorio",
    "ruta", "carpeta", "rama", "branch", "servidor", "api", "database",
    "base_de_datos", "creditrack", "genesis", "url", "host", "deploy",
    "mobile", "docker", "postgres", "sqlite",
)
_PREFERENCE_HINTS: tuple[str, ...] = (
    "favorit", "prefier", "preferencia", "editor", "ide", "tema", "idioma",
    "voz", "estilo", "tono", "framework", "lenguaje",
)
_ROUTINE_HINTS: tuple[str, ...] = (
    "rutina", "horario", "reunion", "desayuno", "almuerzo", "gimnasio",
    "gym", "diario", "todos_los_dias", "manana", "tarde", "noche",
)


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def _slugify(text: str, max_len: int = 64) -> str:
    cleaned = _LEADING_ARTICLES_RE.sub("", text.strip())
    norm = _strip_accents(cleaned)
    slug = re.sub(r"[^a-z0-9]+", "_", norm).strip("_")
    if len(slug) > max_len:
        slug = slug[:max_len].rstrip("_")
    return slug


def _infer_category(text: str) -> str:
    norm = _strip_accents(text)
    if any(hint in norm for hint in _PROJECT_HINTS):
        return "proyectos"
    if any(hint in norm for hint in _PREFERENCE_HINTS):
        return "preferencias"
    if any(hint in norm for hint in _IDENTITY_HINTS):
        return "identidad"
    if any(hint in norm for hint in _ROUTINE_HINTS):
        return "rutina"
    return "general"


def _clean_value(raw: str) -> str:
    return raw.strip().rstrip(".!;,").strip()


def extract_explicit_memory(message: str) -> ExtractedMemory | None:
    """Detecta instrucciones explícitas de memoria en español sin llamar al LLM.

    Ejemplos:
      - "recuerda que el puerto del backend es 8000"
      - "guarda en memoria que mi rama de pruebas es deployment"
      - "no olvides que mi correo principal es carlos@ejemplo.com"
      - "mi editor favorito es VS Code"
    """
    raw = (message or "").strip()
    if not raw or len(raw) < 6:
        return None

    # No extraer memoria de preguntas
    if raw.endswith("?") or _QUESTION_START_RE.match(raw):
        return None

    # 1. Patrón explícito: "recuerda que...", "guarda en memoria que...", "no olvides que..."
    explicit_match = _EXPLICIT_TRIGGER_RE.search(raw)
    if explicit_match:
        body = _clean_value(explicit_match.group("body"))
        if not body:
            return None

        kv_match = _KEY_VALUE_CLAUSE_RE.match(body)
        if kv_match:
            subject = kv_match.group("subject").strip()
            value = _clean_value(kv_match.group("value"))
            key = _slugify(subject)
            if key and value:
                category = _infer_category(f"{subject} {value}")
                return ExtractedMemory(
                    category=category,
                    key=key,
                    content=value[:240],
                    importance=4,
                )

        # Fallback si no tiene formato "X es Y": genera clave corta y guarda la frase completa
        words = [w for w in _strip_accents(body).split() if len(w) >= 3]
        key = _slugify(" ".join(words[:4]) if words else body[:32])
        if key:
            category = _infer_category(body)
            return ExtractedMemory(
                category=category,
                key=key,
                content=body[:240],
                importance=3,
            )
        return None

    # 2. Patrón declarativo directo: "mi <clave> es <valor>"
    direct_match = _DIRECT_MY_FACT_RE.match(raw)
    if direct_match:
        subject = direct_match.group("subject").strip()
        value = _clean_value(direct_match.group("value"))
        key = _slugify(subject)
        if key and value:
            category = _infer_category(f"{subject} {value}")
            return ExtractedMemory(
                category=category,
                key=key,
                content=value[:240],
                importance=3,
            )

    return None
