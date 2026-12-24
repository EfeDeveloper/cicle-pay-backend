import asyncio
import logging
import re
import time
from typing import Any, Dict, Optional

import httpx
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import settings

logger = logging.getLogger(__name__)

FIREBASE_JWKS_URL = (
    "https://www.googleapis.com/service_accounts/v1/jwk/"
    "securetoken@system.gserviceaccount.com"
)
FIREBASE_ISSUER_PREFIX = "https://securetoken.google.com/"
KEYS_FETCH_TIMEOUT_SECONDS = 5.0
KEYS_DEFAULT_TTL_SECONDS = 3600
KEYS_MIN_REFRESH_SECONDS = 60
CLOCK_SKEW_SECONDS = 10


class InvalidTokenError(Exception):
    """El ID token falta, ha caducado o no pertenece a este proyecto."""


class EmailNotVerifiedError(Exception):
    """El token es válido, pero la cuenta no ha verificado su correo."""


class AuthUnavailableError(Exception):
    """No es posible verificar tokens (configuración o claves de Google)."""


class FirebaseTokenVerifier:
    """Verifica ID tokens de Firebase con las claves públicas de Google."""

    def __init__(self) -> None:
        self._keys: Dict[str, Any] = {}
        self._expires_at = 0.0
        self._last_attempt: Optional[float] = None
        self._lock = asyncio.Lock()

    async def _fetch_keys(self) -> None:
        try:
            async with httpx.AsyncClient(timeout=KEYS_FETCH_TIMEOUT_SECONDS) as client:
                response = await client.get(FIREBASE_JWKS_URL)
                response.raise_for_status()
                key_set = jwt.PyJWKSet.from_dict(response.json())
        except (httpx.HTTPError, ValueError, jwt.PyJWTError) as err:
            logger.warning("No se pudieron obtener las claves de Firebase: %r", err)
            raise AuthUnavailableError from err

        max_age = re.search(r"max-age=(\d+)", response.headers.get("cache-control", ""))
        ttl = int(max_age.group(1)) if max_age else KEYS_DEFAULT_TTL_SECONDS
        self._keys = {key.key_id: key.key for key in key_set.keys if key.key_id}
        self._expires_at = time.monotonic() + ttl

    async def _get_key(self, kid: str) -> Any:
        async with self._lock:
            now = time.monotonic()
            expired = now >= self._expires_at
            # Un kid desconocido puede ser una rotación de claves o un token falso:
            # se limita la frecuencia para que no provoque descargas en cada petición.
            may_refresh = (
                self._last_attempt is None
                or now - self._last_attempt >= KEYS_MIN_REFRESH_SECONDS
            )
            if expired or (kid not in self._keys and may_refresh):
                self._last_attempt = now
                await self._fetch_keys()

            key = self._keys.get(kid)
        if key is None:
            raise InvalidTokenError
        return key

    async def verify(self, token: str) -> str:
        """Devuelve el uid del usuario o lanza una excepción."""
        project_id = settings.FIREBASE_PROJECT_ID
        if not project_id:
            logger.error("FIREBASE_PROJECT_ID no está configurado.")
            raise AuthUnavailableError

        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as err:
            raise InvalidTokenError from err

        kid = header.get("kid")
        if header.get("alg") != "RS256" or not isinstance(kid, str):
            raise InvalidTokenError

        key = await self._get_key(kid)
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=project_id,
                issuer=f"{FIREBASE_ISSUER_PREFIX}{project_id}",
                leeway=CLOCK_SKEW_SECONDS,
                options={"require": ["exp", "iat", "aud", "iss", "sub"]},
            )
        except jwt.PyJWTError as err:
            raise InvalidTokenError from err

        uid = claims["sub"]
        if not isinstance(uid, str) or not uid:
            raise InvalidTokenError
        # Sin esto, crear cuentas con correos inventados evitaría el límite por usuario.
        if claims.get("email_verified") is not True:
            raise EmailNotVerifiedError
        return uid


token_verifier = FirebaseTokenVerifier()
_bearer = HTTPBearer(auto_error=False, description="ID token de Firebase")


async def get_current_uid(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
) -> str:
    try:
        if credentials is None:
            raise InvalidTokenError
        return await token_verifier.verify(credentials.credentials)
    except InvalidTokenError as err:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "unauthenticated",
                "message": "Inicia sesión nuevamente para continuar.",
            },
            headers={"WWW-Authenticate": "Bearer"},
        ) from err
    except EmailNotVerifiedError as err:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "email_not_verified",
                "message": "Verifica tu correo para usar el lector de recibos.",
            },
        ) from err
    except AuthUnavailableError as err:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "auth_unavailable",
                "message": "No es posible verificar la sesión en este momento.",
            },
        ) from err
