class DomainError(Exception):
    """Error base de dominio en GÉNESIS."""


class SessionNotFoundError(DomainError):
    """Se lanza cuando una sesión de conversación no existe."""


class LLMConfigurationError(DomainError):
    """Se lanza cuando el proveedor de LLM no está configurado correctamente."""


class LLMProviderError(DomainError):
    """Se lanza cuando falla la comunicación con el proveedor de LLM."""


class TTSProviderError(DomainError):
    """Se lanza cuando falla la síntesis de voz en el proveedor TTS."""
