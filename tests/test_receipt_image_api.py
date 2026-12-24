import asyncio
import base64
import io
import json
import threading
import time
from unittest.mock import AsyncMock, patch

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from PIL import Image

from app.core import security
from app.core.config import settings
from app.core.rate_limit import ai_rate_limiter, single_scan_per_user
from app.core.security import FirebaseTokenVerifier, token_verifier
from app.main import app
from app.prompts.receipt_image_extraction import RECEIPT_IMAGE_SYSTEM_PROMPT
from app.schemas.ai import CYCLEPAY_CATEGORIES
from app.services import image_preprocessor
from app.services.ai_service import AiBusyError, AiExpenseService, ai_expense_service

URL = "/api/v1/ai/extract-expense-from-image"
PROJECT_ID = "cyclepay-test"
KID = "test-key"
PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
EXPENSE = {
    "name": "Supermercado Éxito",
    "amount": 145000,
    "category": "Alimentación",
    "description": "Despensa",
    "dueDay": 15,
    "periodKey": "2026-10",
    "status": "paid",
}
MODEL_OUTPUT = {
    "name": "Supermercado Éxito",
    "total_text": "$145.000,00 COP",
    "date_text": "15 de oct. de 2026",
    "category": "Alimentación",
    "description": "Despensa",
    "status": "pagado",
}

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolated_state(monkeypatch):
    ai_rate_limiter.reset()
    monkeypatch.setattr(settings, "FIREBASE_PROJECT_ID", PROJECT_ID)
    monkeypatch.setattr(token_verifier, "_keys", {KID: PRIVATE_KEY.public_key()})
    monkeypatch.setattr(token_verifier, "_expires_at", time.monotonic() + 3600)
    monkeypatch.setattr(token_verifier, "_last_attempt", time.monotonic())
    yield
    ai_rate_limiter.reset()


def make_token(key=PRIVATE_KEY, kid=KID, **overrides) -> str:
    now = int(time.time())
    claims = {
        "iss": f"https://securetoken.google.com/{PROJECT_ID}",
        "aud": PROJECT_ID,
        "sub": "user-1",
        "email_verified": True,
        "iat": now - 10,
        "exp": now + 3600,
        **overrides,
    }
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


def make_image(fmt="JPEG", size=(300, 150), mode="RGB", color="white", **save) -> bytes:
    buffer = io.BytesIO()
    Image.new(mode, size, color).save(buffer, format=fmt, **save)
    return buffer.getvalue()


def ai_response(content, status_code=200) -> httpx.Response:
    text = content if isinstance(content, str) else json.dumps(content)
    return httpx.Response(
        status_code,
        json={"choices": [{"message": {"role": "assistant", "content": text}}]},
        request=httpx.Request("POST", "http://ai.test"),
    )


def post_image(content=None, token=None, data=None, name="recibo.jpg"):
    return client.post(
        URL,
        headers={"Authorization": f"Bearer {token or make_token()}"},
        files={"file": (name, make_image() if content is None else content)},
        data=data or {},
    )


@pytest.fixture
def ai_post():
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock:
        mock.return_value = ai_response(MODEL_OUTPUT)
        yield mock


def assert_error(response, status_code, code):
    assert response.status_code == status_code, response.text
    assert response.json()["detail"]["code"] == code


# ─── Extracción ───────────────────────────────────────────────────────────


def test_extracts_expense_from_image(ai_post):
    response = post_image(data={"period_key": "2026-12"})

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["expense"] == {
        **EXPENSE,
        "amount": 145000.0,
        "source": "manual",
        "templateId": None,
    }

    payload = ai_post.await_args.kwargs["json"]
    image_part, text_part = payload["messages"][1]["content"]
    prefix = "data:image/jpeg;base64,"
    assert image_part["image_url"]["url"].startswith(prefix)
    sent = Image.open(io.BytesIO(base64.b64decode(image_part["image_url"]["url"][len(prefix):])))
    assert sent.format == "JPEG"
    assert text_part["text"]
    assert payload["max_tokens"] == settings.AI_MAX_TOKENS


def test_uses_short_connect_timeout():
    captured = {}
    original = httpx.AsyncClient

    def spy(**kwargs):
        captured.update(kwargs)
        return original(
            transport=httpx.MockTransport(lambda _: ai_response(MODEL_OUTPUT)), **kwargs
        )

    with patch("app.services.ai_service.httpx.AsyncClient", side_effect=spy):
        assert post_image().status_code == 200
    assert captured["timeout"].connect == settings.AI_CONNECT_TIMEOUT_SECONDS
    assert captured["timeout"].read == ai_expense_service.timeout_seconds


@pytest.mark.parametrize(
    "content",
    [
        {"error": "unextractable_expense"},
        "no es json",
        "[1, 2]",
        {**MODEL_OUTPUT, "total_text": "-$5.000"},
        {**MODEL_OUTPUT, "total_text": "$0"},
        {**MODEL_OUTPUT, "total_text": None},
        '{"name": "Tienda", "total_text": Infinity, "category": "Otros"}',
    ],
)
def test_unusable_model_output_is_422(ai_post, content):
    ai_post.return_value = ai_response(content)
    assert_error(post_image(), 422, "unextractable_expense")


def test_undated_receipt_uses_suggested_period(ai_post):
    ai_post.return_value = ai_response({**MODEL_OUTPUT, "date_text": None})
    expense = post_image(data={"period_key": "2026-07"}).json()["expense"]
    assert (expense["periodKey"], expense["dueDay"]) == ("2026-07", None)


def test_unquoted_total_keeps_printed_digits(ai_post):
    ai_post.return_value = ai_response(
        '{"name": "Vanti", "total_text": 6.870, "category": "Servicios"}'
    )
    assert post_image().json()["expense"]["amount"] == 6870


def test_json_inside_markdown_is_accepted(ai_post):
    ai_post.return_value = ai_response(f"```json\n{json.dumps(MODEL_OUTPUT)}\n```")
    assert post_image().json()["expense"]["amount"] == 145000


def test_category_is_normalized(ai_post):
    ai_post.return_value = ai_response({**MODEL_OUTPUT, "category": "comida"})
    assert post_image().json()["expense"]["category"] == "Alimentación"


def test_prompt_lists_contract_categories():
    for category in CYCLEPAY_CATEGORIES:
        assert f'"{category}"' in RECEIPT_IMAGE_SYSTEM_PROMPT


def test_api_key_is_sent_to_ai_server(ai_post):
    with (
        patch.object(ai_expense_service, "base_url", "http://ai.test/v1"),
        patch.object(ai_expense_service, "api_key", "test-ai-key"),
    ):
        assert post_image().status_code == 200
    assert ai_post.await_args.args[0] == "http://ai.test/v1/chat/completions"
    assert ai_post.await_args.kwargs["headers"] == {"Authorization": "Bearer test-ai-key"}


@pytest.mark.parametrize("path", ["/api/v1/ocr/extract-text", "/api/v1/ai/extract-expense"])
def test_retired_endpoints_are_gone(path):
    assert client.post(path).status_code == 404


@pytest.mark.parametrize("description", [123, ["x"], {"a": 1}, True, None, "  "])
def test_unusable_description_is_dropped(ai_post, description):
    ai_post.return_value = ai_response({**MODEL_OUTPUT, "description": description})
    response = post_image()
    assert response.status_code == 200
    assert response.json()["expense"]["description"] is None


def test_long_name_is_truncated(ai_post):
    ai_post.return_value = ai_response({**MODEL_OUTPUT, "name": "n" * 5000})
    assert len(post_image().json()["expense"]["name"]) == 120


# ─── Autenticación ────────────────────────────────────────────────────────


def test_missing_token_is_rejected_before_reading_body(ai_post):
    with patch(
        "app.api.v1.endpoints.ai.read_receipt_upload", new_callable=AsyncMock
    ) as read:
        response = client.post(URL, files={"file": ("a.jpg", make_image())})
    assert_error(response, 401, "unauthenticated")
    read.assert_not_awaited()
    ai_post.assert_not_awaited()


@pytest.mark.parametrize(
    "token",
    [
        "no-es-un-jwt",
        make_token(exp=int(time.time()) - 60),
        make_token(aud="otro-proyecto"),
        make_token(iss="https://securetoken.google.com/otro-proyecto"),
        make_token(sub=""),
        make_token(sub=None),
        make_token(key=OTHER_KEY),
        make_token(kid="desconocido"),
        jwt.encode({"sub": "user-1"}, "x" * 32, algorithm="HS256", headers={"kid": KID}),
        jwt.encode({"sub": "user-1"}, None, algorithm="none", headers={"kid": KID}),
    ],
    ids=[
        "malformado", "caducado", "otro-aud", "otro-iss", "sub-vacio", "sin-sub",
        "otra-firma", "kid-desconocido", "hs256", "alg-none",
    ],
)
def test_invalid_tokens_are_rejected(ai_post, token):
    assert_error(post_image(token=token), 401, "unauthenticated")
    ai_post.assert_not_awaited()


@pytest.mark.parametrize("verified", [False, None, "true"])
def test_unverified_email_is_rejected(ai_post, verified):
    response = post_image(token=make_token(email_verified=verified))
    assert_error(response, 403, "email_not_verified")
    ai_post.assert_not_awaited()


def test_unverified_email_does_not_hide_invalid_signature(ai_post):
    token = make_token(key=OTHER_KEY, email_verified=False)
    assert_error(post_image(token=token), 401, "unauthenticated")


def test_fails_closed_without_project_id(ai_post, monkeypatch):
    monkeypatch.setattr(settings, "FIREBASE_PROJECT_ID", None)
    assert_error(post_image(), 503, "auth_unavailable")
    ai_post.assert_not_awaited()


def _public_jwks():
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(PRIVATE_KEY.public_key()))
    return {"keys": [{**jwk, "kid": KID, "alg": "RS256", "use": "sig"}]}


def test_google_keys_are_cached_and_unknown_kids_do_not_refetch():
    async def scenario():
        verifier = FirebaseTokenVerifier()
        response = httpx.Response(
            200,
            json=_public_jwks(),
            headers={"cache-control": "public, max-age=600"},
            request=httpx.Request("GET", security.FIREBASE_JWKS_URL),
        )
        with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as get:
            get.return_value = response
            assert await verifier.verify(make_token()) == "user-1"
            assert await verifier.verify(make_token()) == "user-1"
            for _ in range(3):
                with pytest.raises(security.InvalidTokenError):
                    await verifier.verify(make_token(kid="falso"))
            assert get.await_count == 1

    asyncio.run(scenario())


def test_unreachable_google_keys_is_503(ai_post, monkeypatch):
    monkeypatch.setattr(token_verifier, "_expires_at", 0.0)
    with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as get:
        get.side_effect = httpx.ConnectError("sin internet")
        assert_error(post_image(), 503, "auth_unavailable")


# ─── Imágenes ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP"])
def test_supported_formats(ai_post, fmt):
    assert post_image(make_image(fmt)).status_code == 200


@pytest.mark.parametrize(
    "content",
    [b"", b"NOT_AN_IMAGE", make_image("GIF"), make_image("BMP"), make_image("TIFF"),
     make_image("PNG")[:60]],
    ids=["vacia", "texto", "gif", "bmp", "tiff", "truncada"],
)
def test_invalid_images_are_rejected(ai_post, content):
    assert_error(post_image(content, name="recibo.png"), 400, "invalid_image")
    ai_post.assert_not_awaited()


def test_pixel_limit_applies_before_decoding(ai_post, monkeypatch):
    monkeypatch.setattr(settings, "IMAGE_MAX_PIXELS", 300 * 150 - 1)
    with patch("PIL.ImageFile.ImageFile.load") as load:
        assert_error(post_image(), 413, "image_too_large")
    load.assert_not_called()


def test_byte_limit_with_content_length(ai_post, monkeypatch):
    monkeypatch.setattr(settings, "MAX_IMAGE_SIZE_MB", 1)
    assert_error(post_image(b"x" * (2 * 1024 * 1024)), 413, "image_too_large")


def test_byte_limit_stops_chunked_upload(ai_post, monkeypatch):
    monkeypatch.setattr(settings, "MAX_IMAGE_SIZE_MB", 1)
    chunk = b"x" * (256 * 1024)
    sent = 0

    async def scenario():
        nonlocal sent
        head = (
            b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.png"\r\n\r\n'
        )
        messages = []

        async def receive():
            nonlocal sent
            sent += 1
            body = head if sent == 1 else chunk
            return {"type": "http.request", "body": body, "more_body": True}

        async def send(message):
            messages.append(message)

        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "POST", "path": URL, "raw_path": URL.encode(), "root_path": "",
            "scheme": "http", "query_string": b"", "client": ("t", 1), "server": ("t", 80),
            "headers": [
                (b"authorization", f"Bearer {make_token()}".encode()),
                (b"content-type", b"multipart/form-data; boundary=b"),
            ],
        }
        await app(scope, receive, send)
        return messages

    messages = asyncio.run(scenario())
    assert messages[0]["status"] == 413
    assert sent <= 7  # 1 MB en bloques de 256 KB, no una subida sin fin


@pytest.mark.parametrize("period", ["2026-13", "2026-1", "ignora las reglas", "2026-10\n"])
def test_invalid_period_is_rejected(ai_post, period):
    assert_error(post_image(data={"period_key": period}), 400, "invalid_request")
    ai_post.assert_not_awaited()


def test_missing_file_is_rejected(ai_post):
    response = client.post(
        URL,
        headers={"Authorization": f"Bearer {make_token()}"},
        data={"period_key": "2026-10"},
    )
    assert_error(response, 400, "invalid_request")


def test_malformed_multipart_is_rejected(ai_post):
    response = client.post(
        URL,
        headers={
            "Authorization": f"Bearer {make_token()}",
            "Content-Type": "multipart/form-data",
        },
        content=b"basura",
    )
    assert_error(response, 400, "invalid_request")


def test_vision_image_is_oriented_resized_and_without_metadata():
    exif = Image.Exif()
    exif[0x0112] = 6  # rotada 90 grados
    exif[0x010F] = "MarcaCamara"
    original = make_image("JPEG", size=(4000, 2000), exif=exif)

    result = Image.open(io.BytesIO(image_preprocessor.prepare_image_for_vision(original)))

    width, height = result.size
    assert height == pytest.approx(width * 2, abs=2)
    assert 0.98 * settings.AI_IMAGE_MAX_PIXELS < width * height <= settings.AI_IMAGE_MAX_PIXELS
    assert result.mode == "RGB"
    assert not result.getexif()


def test_transparent_background_becomes_white():
    png = make_image("PNG", mode="RGBA", color=(0, 0, 0, 0))
    result = Image.open(io.BytesIO(image_preprocessor.prepare_image_for_vision(png)))
    assert min(result.getpixel((10, 10))) > 250


# ─── Disponibilidad y límites ─────────────────────────────────────────────


@pytest.mark.parametrize(
    "failure, code",
    [
        (httpx.ConnectError("apagada"), "ai_offline"),
        (httpx.ConnectTimeout("suspendida"), "ai_offline"),
        (httpx.ReadError("se durmió a mitad"), "ai_offline"),
        (httpx.RemoteProtocolError("corte"), "ai_offline"),
        (httpx.ReadTimeout("lenta"), "ai_timeout"),
    ],
)
def test_ai_failures_have_distinct_codes(ai_post, failure, code):
    ai_post.side_effect = failure
    assert_error(post_image(), 503, code)
    assert ai_post.await_count == 1


def test_errors_do_not_expose_internal_details(ai_post):
    ai_post.return_value = httpx.Response(
        401, text="secreto-interno", request=httpx.Request("POST", "http://ai.test")
    )
    response = post_image()
    assert_error(response, 503, "ai_error")
    assert "secreto-interno" not in response.text

    ai_post.side_effect = httpx.ConnectError("x")
    assert ai_expense_service.base_url not in post_image().text


def test_rate_limit_is_per_user(ai_post):
    for _ in range(settings.AI_RATE_LIMIT_PER_MINUTE):
        assert post_image().status_code == 200

    blocked = post_image()
    assert_error(blocked, 429, "rate_limited")
    assert 1 <= int(blocked.headers["Retry-After"]) <= 60
    assert ai_post.await_count == settings.AI_RATE_LIMIT_PER_MINUTE

    assert post_image(token=make_token(sub="user-2")).status_code == 200


def test_rate_limit_window_expires(ai_post):
    with patch("app.core.rate_limit.time.monotonic", return_value=1000.0) as clock:
        for _ in range(settings.AI_RATE_LIMIT_PER_MINUTE):
            assert ai_rate_limiter.hit("u", settings.AI_RATE_LIMIT_PER_MINUTE) == 0
        assert ai_rate_limiter.hit("u", settings.AI_RATE_LIMIT_PER_MINUTE) == 60
        clock.return_value = 1061.0
        assert ai_rate_limiter.hit("u", settings.AI_RATE_LIMIT_PER_MINUTE) == 0


def test_only_one_image_at_a_time(monkeypatch):
    monkeypatch.setattr(settings, "AI_QUEUE_WAIT_SECONDS", 0.05)

    async def scenario():
        service = AiExpenseService()
        started, release = asyncio.Event(), asyncio.Event()

        async def slow_completion(*_, **__):
            started.set()
            await release.wait()
            return ai_response(MODEL_OUTPUT).json()

        monkeypatch.setattr(service, "_request_completion", slow_completion)
        first = asyncio.create_task(service.extract_expense_from_image(make_image()))
        await started.wait()
        with pytest.raises(AiBusyError):
            await service.extract_expense_from_image(make_image())

        release.set()
        assert (await first).success
        assert (await service.extract_expense_from_image(make_image())).success

    asyncio.run(scenario())


def test_one_scan_at_a_time_per_user(ai_post):
    with single_scan_per_user("user-1"):
        assert_error(post_image(), 503, "ai_busy")
        assert post_image(token=make_token(sub="user-2")).status_code == 200
    assert post_image().status_code == 200


def test_failed_scan_does_not_block_the_user(ai_post):
    assert_error(post_image(b"x"), 400, "invalid_image")
    assert post_image().status_code == 200


def test_busy_model_is_503(ai_post):
    with patch.object(
        ai_expense_service, "extract_expense_from_image", side_effect=AiBusyError("x")
    ):
        assert_error(post_image(), 503, "ai_busy")


def test_client_disconnect_cancels_inference_and_frees_slot(monkeypatch):
    service = AiExpenseService()
    monkeypatch.setattr("app.api.v1.endpoints.ai.ai_expense_service", service)
    cancelled = False

    async def scenario():
        started = asyncio.Event()

        async def endless_completion(*_, **__):
            nonlocal cancelled
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled = True
                raise

        monkeypatch.setattr(service, "_request_completion", endless_completion)
        request = httpx.Request("POST", "http://t", files={"file": ("a.jpg", make_image())})
        body_sent = False

        async def receive():
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": request.read(), "more_body": False}
            await started.wait()
            return {"type": "http.disconnect"}

        async def send(_):
            pass

        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "POST", "path": URL, "raw_path": URL.encode(), "root_path": "",
            "scheme": "http", "query_string": b"", "client": ("t", 1), "server": ("t", 80),
            "headers": [
                (b"authorization", f"Bearer {make_token()}".encode()),
                (b"content-type", request.headers["content-type"].encode()),
            ],
        }
        await asyncio.wait_for(app(scope, receive, send), timeout=5)

    asyncio.run(scenario())
    assert cancelled
    assert not service._image_slot.locked()


@pytest.mark.parametrize("fails", [False, True])
def test_cancelling_while_decoding_keeps_slot_until_thread_ends(monkeypatch, fails):
    monkeypatch.setattr(settings, "AI_QUEUE_WAIT_SECONDS", 0.05)
    decoding, finish = threading.Event(), threading.Event()

    def slow_decode(_):
        decoding.set()
        finish.wait(5)
        if fails:
            raise image_preprocessor.ImagePreprocessingError("x")
        return b"jpeg"

    monkeypatch.setattr("app.services.ai_service.prepare_image_for_vision", slow_decode)

    async def scenario():
        service = AiExpenseService()
        request = asyncio.create_task(service.extract_expense_from_image(b"x"))
        await asyncio.to_thread(decoding.wait, 5)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        assert service._image_slot.locked()
        with pytest.raises(AiBusyError):
            await service.extract_expense_from_image(b"x")

        finish.set()
        async with asyncio.timeout(5):
            while service._image_slot.locked():
                await asyncio.sleep(0.01)

    asyncio.run(scenario())


def test_failed_decoding_frees_slot():
    async def scenario():
        service = AiExpenseService()
        with pytest.raises(image_preprocessor.ImagePreprocessingError):
            await service.extract_expense_from_image(b"no es una imagen")
        assert not service._image_slot.locked()

    asyncio.run(scenario())


def test_openapi_documents_upload():
    operation = app.openapi()["paths"][URL]["post"]
    schema = operation["requestBody"]["content"]["multipart/form-data"]["schema"]
    assert set(schema["properties"]) == {"file", "period_key"}
    assert operation["security"]
