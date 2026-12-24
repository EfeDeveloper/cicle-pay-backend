import math
import time
from collections import deque
from contextlib import contextmanager
from typing import Deque, Dict, Iterator, Set

from fastapi import Depends, HTTPException, status

from app.core.config import settings
from app.core.security import get_current_uid

WINDOW_SECONDS = 60.0


class SlidingWindowRateLimiter:
    """Límite por clave en memoria. Válido solo con un proceso (un worker)."""

    def __init__(self) -> None:
        self._hits: Dict[str, Deque[float]] = {}

    def hit(self, key: str, limit: int) -> int:
        """Registra un uso. Devuelve 0 si se permite o los segundos de espera."""
        now = time.monotonic()
        cutoff = now - WINDOW_SECONDS

        for stale in [k for k, hits in self._hits.items() if hits[-1] <= cutoff]:
            del self._hits[stale]

        hits = self._hits.get(key, deque())
        while hits and hits[0] <= cutoff:
            hits.popleft()

        if len(hits) >= limit:
            return max(1, math.ceil(hits[0] + WINDOW_SECONDS - now))

        hits.append(now)
        self._hits[key] = hits
        return 0

    def reset(self) -> None:
        self._hits.clear()


ai_rate_limiter = SlidingWindowRateLimiter()


_active_scans: Set[str] = set()


@contextmanager
def single_scan_per_user(uid: str) -> Iterator[None]:
    """Impide que un usuario ocupe la cola del modelo con varias imágenes a la vez."""
    if uid in _active_scans:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "ai_busy",
                "message": "Ya se está procesando otro de tus comprobantes.",
            },
        )
    _active_scans.add(uid)
    try:
        yield
    finally:
        _active_scans.discard(uid)


async def enforce_ai_rate_limit(uid: str = Depends(get_current_uid)) -> str:
    """Autentica al usuario y consume una unidad de su límite de IA."""
    retry_after = ai_rate_limiter.hit(uid, settings.AI_RATE_LIMIT_PER_MINUTE)
    if retry_after:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "rate_limited",
                "message": f"Alcanzaste el límite de escaneos. Intenta de nuevo en {retry_after} s.",
            },
            headers={"Retry-After": str(retry_after)},
        )
    return uid
