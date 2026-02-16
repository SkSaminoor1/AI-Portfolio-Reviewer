from django.shortcuts import render
from selenium import webdriver
from django.conf import settings
import cloudinary
import cloudinary.uploader
import requests
from django.views.decorators.http import require_http_methods
import json
from django.http import JsonResponse
from .models import Review
import os
from pathlib import Path
from urllib.parse import urlparse
import base64
          

def _get_env(name: str) -> str | None:
    value = os.environ.get(name)
    return value if value else None


def _get_openai_key() -> str | None:
    # OpenAI keys are not AIza* (those are typically Google/Gemini keys).
    key = _get_env("OPENAI_API_KEY")
    if not key:
        return None
    if key.startswith("AIza"):
        return None
    return key


def _get_gemini_key() -> str | None:
    # Prefer explicit GEMINI_API_KEY, but if user mistakenly put a Gemini key
    # into OPENAI_API_KEY, auto-detect it.
    key = _get_env("GEMINI_API_KEY")
    if key:
        return key
    maybe = _get_env("OPENAI_API_KEY")
    if maybe and maybe.startswith("AIza"):
        return maybe
    return None


def _cloudinary_enabled() -> bool:
    return all(
        [
            _get_env("CLOUDINARY_CLOUD_NAME"),
            _get_env("CLOUDINARY_API_KEY"),
            _get_env("CLOUDINARY_API_SECRET"),
        ]
    )


if _cloudinary_enabled():
    cloudinary.config(
        cloud_name=_get_env("CLOUDINARY_CLOUD_NAME"),
        api_key=_get_env("CLOUDINARY_API_KEY"),
        api_secret=_get_env("CLOUDINARY_API_SECRET"),
    )


def _normalize_url(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        raise ValueError("Domain is required")
    parsed = urlparse(raw)
    if not parsed.scheme:
        raw = "https://" + raw
        parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Only http/https URLs are supported")
    if not parsed.netloc:
        raise ValueError("Invalid URL")
    return raw


def _sanitize_filename(url: str) -> str:
    return (
        url.replace("http://", "")
        .replace("https://", "")
        .replace("/", "_")
        .replace(":", "_")
    )


def _save_screenshot_locally(screenshot_bytes: bytes, filename_base: str) -> str:
    screenshots_dir = Path(settings.MEDIA_ROOT) / "screenshots"
    screenshots_dir.mkdir(parents=True, exist_ok=True)
    file_path = screenshots_dir / f"{filename_base}.png"
    file_path.write_bytes(screenshot_bytes)
    return f"{settings.MEDIA_URL}screenshots/{file_path.name}"


def _build_absolute_media_url(request, media_url: str) -> str:
    # media_url is expected to start with settings.MEDIA_URL
    return request.build_absolute_uri(media_url)


# Create your views here.
def take_screenshot(url, request=None):
    options = webdriver.ChromeOptions()
    options.add_argument("--headless")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    browser = webdriver.Chrome(options=options)

    browser.get(url)

    total_height = browser.execute_script("return document.body.parentNode.scrollHeight")

    browser.set_window_size(1200, total_height)

    screenshot = browser.get_screenshot_as_png()

    browser.quit()

    sanitized_url = _sanitize_filename(url)

    if _cloudinary_enabled():
        upload_response = cloudinary.uploader.upload(
            screenshot,
            folder="screenshots",
            public_id=f"{sanitized_url}",
            resource_type="image",
        )
        return upload_response["url"], screenshot

    local_media_url = _save_screenshot_locally(screenshot, sanitized_url)
    if request is not None:
        return _build_absolute_media_url(request, local_media_url), screenshot
    return local_media_url, screenshot


def _openai_enabled() -> bool:
    return bool(_get_openai_key())


def _gemini_enabled() -> bool:
    return bool(_get_gemini_key())


def _gemini_model() -> str:
    # Allow override. If not set, we will auto-pick a working model for the key.
    value = _get_env("GEMINI_MODEL")
    if not value:
        return ""
    return value


def _normalize_gemini_model_name(model: str) -> str:
    model = (model or "").strip()
    if model.startswith("models/"):
        return model[len("models/") :]
    return model


def _list_gemini_models(api_key: str) -> list[dict]:
    url = "https://generativelanguage.googleapis.com/v1beta/models"
    response = requests.get(url, params={"key": api_key}, timeout=30)
    if response.status_code >= 400:
        return []
    data = response.json()
    models = data.get("models")
    return models if isinstance(models, list) else []


def _pick_gemini_model_from_list(models: list[dict]) -> str | None:
    # Prefer newer/flash models that support generateContent.
    candidates: list[str] = []
    for m in models:
        if not isinstance(m, dict):
            continue
        name = m.get("name")
        methods = m.get("supportedGenerationMethods") or []
        if not isinstance(name, str):
            continue
        if "generateContent" not in methods:
            continue
        candidates.append(_normalize_gemini_model_name(name))

    if not candidates:
        return None

    # Heuristics: prefer flash, then 1.5, then anything.
    for needle in ("flash", "1.5", "pro"):
        for c in candidates:
            if needle in c:
                return c
    return candidates[0]


def _openai_model() -> str:
    # Allow overriding because accounts may have different model access.
    return _get_env("OPENAI_MODEL") or "gpt-4o-mini"


def _format_openai_http_error(response: requests.Response) -> str:
    retry_after = response.headers.get("retry-after")
    try:
        data = response.json()
    except Exception:
        data = None

    message = None
    code = None
    error_type = None
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            message = err.get("message")
            code = err.get("code")
            error_type = err.get("type")

    parts = [f"OpenAI request failed ({response.status_code})."]
    if message:
        parts.append(message)
    if error_type or code:
        extra = " / ".join([p for p in [error_type, code] if p])
        parts.append(f"({extra})")

    if response.status_code == 429:
        parts.append("This is usually a rate limit or insufficient quota.")
        if retry_after:
            parts.append(f"Retry-After: {retry_after}s")

    parts.append("Check OPENAI_API_KEY, billing/quota, and OPENAI_MODEL.")
    return " ".join(parts)


def get_review_openai(image_bytes: bytes) -> str:
    api_key = _get_openai_key()
    if not api_key:
        return "OpenAI API key is not configured. Set OPENAI_API_KEY to enable AI reviews."

    data_url = "data:image/png;base64," + base64.b64encode(image_bytes).decode("ascii")
    payload = {
        "model": _openai_model(),
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "Take a good look at the image. It is a full screenshot of a portfolio website. "
                            "Give a detailed review of the portfolio: what is good, what is bad, and what to improve."
                        ),
                    },
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ],
        "max_tokens": 700,
        "temperature": 0.2,
    }

    try:
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        # Small retry/backoff for transient 429/5xx.
        for attempt in range(3):
            response = requests.post(
                "https://api.openai.com/v1/chat/completions",
                headers=headers,
                json=payload,
                timeout=90,
            )
            if response.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                # Prefer Retry-After when present; otherwise exponential backoff.
                retry_after = response.headers.get("retry-after")
                try:
                    sleep_seconds = int(retry_after) if retry_after else (2 ** attempt)
                except ValueError:
                    sleep_seconds = (2 ** attempt)
                import time

                time.sleep(min(sleep_seconds, 10))
                continue
            break

        if response.status_code >= 400:
            return _format_openai_http_error(response)
        data = response.json()
        return (
            data.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
            .strip()
            or "OpenAI returned an empty response."
        )
    except requests.RequestException as exc:
        return f"OpenAI request error: {exc}"


def _format_gemini_http_error(response: requests.Response) -> str:
    retry_after = response.headers.get("retry-after")
    try:
        data = response.json()
    except Exception:
        data = None

    # Gemini errors often show up as {"error": {"message": ..., "status": ...}}
    message = None
    status = None
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            message = err.get("message")
            status = err.get("status")

    parts = [f"Gemini request failed ({response.status_code})."]
    if message:
        parts.append(message)
    if status:
        parts.append(f"({status})")
    if response.status_code == 429:
        parts.append("This is usually a rate limit or insufficient quota.")
        if retry_after:
            parts.append(f"Retry-After: {retry_after}s")

    parts.append("Check GEMINI_API_KEY and GEMINI_MODEL.")
    return " ".join(parts)


def get_review_gemini(image_bytes: bytes) -> str:
    api_key = _get_gemini_key()
    if not api_key:
        return "Gemini API key is not configured. Set GEMINI_API_KEY to enable AI reviews."

    prompt = (
        "Take a good look at the image. It is a full screenshot of a portfolio website. "
        "Give a detailed review: what is good, what is bad, and what to improve."
    )

    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": prompt},
                    {
                        "inline_data": {
                            "mime_type": "image/png",
                            "data": base64.b64encode(image_bytes).decode("ascii"),
                        }
                    },
                ],
            }
        ],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 800},
    }

    configured_model = _normalize_gemini_model_name(_gemini_model())

    def _call(model_name: str) -> requests.Response:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
        return requests.post(
            url,
            params={"key": api_key},
            json=payload,
            timeout=90,
        )

    try:
        # First try: configured model; otherwise auto-pick a model.
        model_to_use = configured_model
        if not model_to_use:
            model_to_use = _pick_gemini_model_from_list(_list_gemini_models(api_key)) or "gemini-1.5-flash"

        for attempt in range(3):
            response = _call(model_to_use)

            if response.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                retry_after = response.headers.get("retry-after")
                try:
                    sleep_seconds = int(retry_after) if retry_after else (2 ** attempt)
                except ValueError:
                    sleep_seconds = (2 ** attempt)
                import time

                time.sleep(min(sleep_seconds, 10))
                continue

            # If the model name is invalid for this key/project, auto-discover a working one and retry once.
            if response.status_code == 404 and attempt < 2:
                models = _list_gemini_models(api_key)
                picked = _pick_gemini_model_from_list(models)
                if picked and picked != model_to_use:
                    model_to_use = picked
                    continue

            if response.status_code >= 400:
                return _format_gemini_http_error(response)

            data = response.json()
            # Expected shape: candidates[0].content.parts[0].text
            candidates = data.get("candidates") or []
            if candidates and isinstance(candidates[0], dict):
                content = candidates[0].get("content") or {}
                parts = content.get("parts") or []
                if parts and isinstance(parts[0], dict):
                    text = (parts[0].get("text") or "").strip()
                    if text:
                        return text
            return "Gemini returned an empty response."

        return "Gemini request failed after retries."
    except requests.RequestException as exc:
        return f"Gemini request error: {exc}"

def get_review(screenshot_url: str, screenshot_bytes: bytes | None = None):
    url = "https://general-runtime.voiceflow.com/state/user/testuser/interact?logs=off"

    payload = {
        "action": {
            "type": "intent",
            "payload": {
                "query": screenshot_url,
                "intent": { "name": "review_intent" },
                "entities": []
            }
        },
        "config": {
            "tts": False,
            "stripSSML": True,
            "stopAll": True,
            "excludeTypes": ["block", "debug", "flow"]
        },
        "state": { "variables": { "x_var": 1 } }
    }
    headers = {
        "accept": "application/json",
        "content-type": "application/json",
        "Authorization": _get_env("VOICEFLOW_API_KEY") or ""
    }

    if not headers["Authorization"]:
        if screenshot_bytes is not None and _gemini_enabled():
            return get_review_gemini(screenshot_bytes)
        if screenshot_bytes is not None and _openai_enabled():
            return get_review_openai(screenshot_bytes)
        return (
            "No review provider configured. Set VOICEFLOW_API_KEY (Voiceflow), GEMINI_API_KEY (Gemini), or OPENAI_API_KEY (OpenAI)."
        )

    response = requests.post(url, json=payload, headers=headers, timeout=60)
    data = response.json()

    review_text = ""

    for item in data:
        if item['type'] == 'text' and 'payload' in item and 'slate' in item['payload'] and 'content' in item['payload']['slate']:
            review_text = item['payload']['slate']['content'][0]['children'][0]['text']
            break

    # print(review_text)
    return review_text

@require_http_methods(["POST"])
def submit_url(request):
    try:
        data = json.loads(request.body)
        domain = data.get("domain")
        normalized = _normalize_url(domain)

        website_screenshot, screenshot_bytes = take_screenshot(normalized, request=request)
        website_review = get_review(website_screenshot, screenshot_bytes)

        new_review_object = Review.objects.create(
            site_url=normalized,
            site_image_url=website_screenshot,
            feedback=website_review,
        )

        response_data = {
            "website_screenshot": website_screenshot,
            "website_review": website_review,
            "review_id": new_review_object.id,
        }
        return JsonResponse(response_data)
    except ValueError as exc:
        return JsonResponse({"status": "error", "message": str(exc)}, status=400)
    except Exception as exc:
        return JsonResponse(
            {
                "status": "error",
                "message": "Server error while generating review",
                "details": str(exc),
            },
            status=500,
        )

@require_http_methods(["POST"])
def feedback(request):
    data = json.loads(request.body)
    review_id = data.get('id')
    type = data.get('type')

    try:
        review = Review.objects.get(id=review_id)
        review.user_rating = type
        review.save()

        return JsonResponse({"status": "success", "message": "Feedback submitted"})
    except Review.DoesNotExist:
        return JsonResponse({"status": "error", "message": "Review not found"})
    
def index(request):
    return render(request, 'index.html')