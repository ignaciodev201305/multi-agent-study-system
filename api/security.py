"""Seguridad proporcional a uso personal: token local, ids válidos y límites por sesión."""

import re
import secrets
import time
from collections import deque

from fastapi import HTTPException, status
from fastapi.responses import JSONResponse

from config import settings
from config.settings import AUTH_MAX_FAILURES_PER_MINUTE, MAX_PDF_SIZE_BYTES, WS_MAX_TURNS_PER_MINUTE

THREAD_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,100}")

# El token viaja como subprotocolo porque el navegador no permite cabeceras en el WebSocket.
WS_APP_SUBPROTOCOL = "study.v1"
WS_TOKEN_SUBPROTOCOL_PREFIX = "token."

# Archivos del cliente web compilado: se sirven sin token porque no llevan datos.
WEB_CLIENT_PATHS = re.compile(r"/((assets|icons)/.*|index\.html|sw\.js|manifest\.webmanifest|logo\.png)?")


def is_valid_thread_id(thread_id: str) -> bool:
    """Indica si el id cumple el formato permitido."""
    return THREAD_ID_PATTERN.fullmatch(thread_id) is not None


def validate_chat_id(chat_id: str) -> None:
    """Rechaza con 400 un id de chat con formato inválido."""
    if not is_valid_thread_id(chat_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="chat_id_invalido",
        )


def token_matches(candidate: str | None) -> bool:
    """Compara el token recibido con APP_TOKEN en tiempo constante."""
    # Sin token configurado se rechaza toda conexión.
    if not settings.APP_TOKEN or candidate is None:
        return False
    return secrets.compare_digest(candidate.encode(), settings.APP_TOKEN.encode())


def websocket_token(subprotocols: list[str]) -> str | None:
    """Extrae el token de los subprotocolos del WebSocket."""
    for protocol in subprotocols:
        if protocol.startswith(WS_TOKEN_SUBPROTOCOL_PREFIX):
            return protocol[len(WS_TOKEN_SUBPROTOCOL_PREFIX):]
    return None


# Salud pública mínima: solo lectura, sin datos ni credenciales.
HEALTH_PATH = "/healthz"


class TokenAuthMiddleware:
    """Exige `Authorization: Bearer <APP_TOKEN>` en HTTP; el WS se valida en su endpoint."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        # Los preflight CORS no llevan cabeceras de autenticación.
        if scope["type"] != "http" or scope.get("method") == "OPTIONS":
            await self.app(scope, receive, send)
            return

        # Solo el path exacto de salud, en lectura, sin token.
        if scope.get("path") == HEALTH_PATH and scope.get("method") in ("GET", "HEAD"):
            await self.app(scope, receive, send)
            return

        is_read = scope.get("method") in ("GET", "HEAD")
        if settings.SERVE_WEB_CLIENT and is_read and WEB_CLIENT_PATHS.fullmatch(scope["path"]):
            await self.app(scope, receive, send)
            return

        authorization = dict(scope.get("headers", [])).get(b"authorization", b"").decode("latin-1")
        scheme, _, candidate = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token_matches(candidate.strip()):
            if too_many_auth_failures():
                response = JSONResponse(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    content={"detail": "Demasiados intentos fallidos. Espera un minuto."},
                )
            else:
                response = JSONResponse(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    content={"detail": "Token inválido o ausente."},
                    headers={"WWW-Authenticate": "Bearer"},
                )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)


class TurnRateLimiter:
    """Ventana deslizante en memoria: acota el gasto si algo envía mensajes en bucle."""

    def __init__(self, max_turns: int = WS_MAX_TURNS_PER_MINUTE, window_seconds: float = 60.0):
        self.max_turns = max_turns
        self.window_seconds = window_seconds
        self._turns: dict[str, deque] = {}

    def allow(self, thread_id: str) -> bool:
        """Registra el turno si la sesión no superó el límite de la ventana."""
        now = time.monotonic()
        turns = self._turns.setdefault(thread_id, deque())
        while turns and now - turns[0] > self.window_seconds:
            turns.popleft()
        if len(turns) >= self.max_turns:
            return False
        turns.append(now)
        return True

    def forget(self, thread_id: str) -> None:
        """Olvida los turnos registrados de una sesión."""
        self._turns.pop(thread_id, None)


# Global y no por IP: el uso es personal y un token válido siempre pasa.
_AUTH_FAILURES_KEY = "auth"
_auth_failures = TurnRateLimiter(max_turns=AUTH_MAX_FAILURES_PER_MINUTE)


def too_many_auth_failures() -> bool:
    """Registra un intento fallido e indica si se superó el tope de la ventana."""
    return not _auth_failures.allow(_AUTH_FAILURES_KEY)


def reset_auth_failures() -> None:
    """Olvida los intentos fallidos registrados."""
    _auth_failures.forget(_AUTH_FAILURES_KEY)


UPLOAD_MULTIPART_OVERHEAD_BYTES = 64 * 1024
MAX_UPLOAD_REQUEST_BYTES = MAX_PDF_SIZE_BYTES + UPLOAD_MULTIPART_OVERHEAD_BYTES


class _UploadRequestTooLarge(Exception):
    """Interrumpe el parseo cuando el cuerpo supera el límite de subida."""


async def _send_upload_too_large(scope, receive, send) -> None:
    response = JSONResponse(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        content={"detail": "El pdf supera el tamaño maximo"},
    )
    await response(scope, receive, send)


class PdfUploadBodyLimitMiddleware:
    """Limita el cuerpo multipart antes de que FastAPI parsee o almacene el PDF."""

    def __init__(self, app, *, max_body_bytes: int):
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope, receive, send):
        is_pdf_upload = (
            scope.get("type") == "http"
            and scope.get("method") == "POST"
            and re.fullmatch(r"/chats/[^/]+/pdfs/?", scope.get("path", "")) is not None
        )
        if not is_pdf_upload:
            await self.app(scope, receive, send)
            return

        content_lengths = [
            value
            for name, value in scope.get("headers", [])
            if name.lower() == b"content-length"
        ]
        try:
            declared_lengths = [int(value) for value in content_lengths]
        except ValueError:
            declared_lengths = []
        if declared_lengths and max(declared_lengths) > self.max_body_bytes:
            await _send_upload_too_large(scope, receive, send)
            return

        received_bytes = 0

        async def limited_receive():
            nonlocal received_bytes
            message = await receive()
            if message.get("type") == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > self.max_body_bytes:
                    raise _UploadRequestTooLarge
            return message

        try:
            await self.app(scope, limited_receive, send)
        except _UploadRequestTooLarge:
            await _send_upload_too_large(scope, receive, send)
