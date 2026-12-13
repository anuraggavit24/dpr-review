"""LLM providers behind one interface. The LLM only extracts; it never judges.

Gemini (default) and xAI Grok are implemented over plain REST with httpx, so
SDK churn does not break the pipeline. Swap providers with DPR_LLM=gemini|grok.

Free-tier reality: request-per-minute and per-day caps are enforced by the
provider and change over time. Every call goes through a minimum interval
(DPR_LLM_MIN_INTERVAL_S) and retries 429/5xx with exponential backoff. The
extractor caches every response on disk, so a document is extracted once.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional

import httpx


class LLMError(RuntimeError):
    pass


class LLMProvider:
    name = "base"
    model = ""

    def generate_json(self, prompt: str, schema: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError


def _strip_fences(text: str) -> str:
    text = text.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    return m.group(1) if m else text


class _Throttle:
    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._last = 0.0

    def wait(self):
        dt = time.monotonic() - self._last
        if dt < self.min_interval:
            time.sleep(self.min_interval - dt)
        self._last = time.monotonic()


def _post_with_retry(client: httpx.Client, url: str, *, headers: Dict, body: Dict, throttle: _Throttle,
                     max_tries: int = 6) -> httpx.Response:
    delay = 4.0
    last: Optional[httpx.Response] = None
    for attempt in range(max_tries):
        throttle.wait()
        try:
            resp = client.post(url, headers=headers, json=body)
        except httpx.TransportError as exc:
            if attempt == max_tries - 1:
                raise LLMError(f"network error: {exc!r}") from exc
            time.sleep(delay)
            delay = min(delay * 2, 90)
            continue
        if resp.status_code in (429, 500, 502, 503, 504):
            last = resp
            ra = resp.headers.get("retry-after")
            wait = float(ra) if ra and ra.replace(".", "", 1).isdigit() else delay
            print(f"[llm] HTTP {resp.status_code}, retrying in {wait:.0f}s ({attempt + 1}/{max_tries})")
            time.sleep(wait)
            delay = min(delay * 2, 90)
            continue
        return resp
    raise LLMError(f"gave up after {max_tries} tries: HTTP {last.status_code if last else '?'} "
                   f"{last.text[:300] if last else ''}")


def _is_schema_field_error(text: str) -> bool:
    t = text.lower()
    return any(k in t for k in ("unknown name", "cannot find field", "invalid json payload",
                                "responseformat", "response_format", "responsejsonschema", "not supported"))


class GeminiProvider(LLMProvider):
    """Gemini generateContent over REST with JSON-schema structured output.

    The structured-output request field has changed names across API revisions.
    We try the current form first and fall back to the older forms, then
    remember which one the endpoint accepted.
    """
    name = "gemini"

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None,
                 base_url: Optional[str] = None, min_interval: Optional[float] = None):
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not self.api_key:
            raise LLMError("GEMINI_API_KEY is not set (get a free key at aistudio.google.com)")
        self.model = model or os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
        self.base_url = (base_url or os.environ.get("GEMINI_BASE_URL",
                                                    "https://generativelanguage.googleapis.com/v1beta")).rstrip("/")
        self.throttle = _Throttle(min_interval if min_interval is not None
                                  else float(os.environ.get("DPR_LLM_MIN_INTERVAL_S", "4")))
        self.client = httpx.Client(timeout=httpx.Timeout(180.0, connect=20.0))
        self._style: Optional[int] = None

    def _config(self, style: int, schema: Dict) -> Dict:
        if style == 0:
            return {"temperature": 0, "responseFormat": {"text": {"mimeType": "application/json", "schema": schema}}}
        if style == 1:
            return {"temperature": 0, "responseMimeType": "application/json", "responseJsonSchema": schema}
        return {"temperature": 0, "responseMimeType": "application/json"}

    def generate_json(self, prompt: str, schema: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{self.base_url}/models/{self.model}:generateContent"
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}
        # Style 2 (schema only in the prompt, not enforced by the API) is a weaker
        # contract; it is never used silently (red-team fix 14).
        allow_loose = os.environ.get("DPR_ALLOW_UNSCHEMA", "0") in ("1", "true", "yes")
        styles = [self._style] if self._style is not None else ([0, 1, 2] if allow_loose else [0, 1])
        errors: List[str] = []
        for style in styles:
            text_prompt = prompt
            if style == 2:
                text_prompt += "\n\nReturn ONLY JSON matching this JSON Schema:\n" + json.dumps(schema)
            body = {"contents": [{"role": "user", "parts": [{"text": text_prompt}]}],
                    "generationConfig": self._config(style, schema)}
            resp = _post_with_retry(self.client, url, headers=headers, body=body, throttle=self.throttle)
            if resp.status_code == 400 and self._style is None and _is_schema_field_error(resp.text):
                # only fall back when the API rejected the request FORMAT, not the content
                errors.append(resp.text[:300])
                continue
            if resp.status_code >= 400:
                raise LLMError(f"Gemini HTTP {resp.status_code}: {resp.text[:500]}")
            if self._style is None and style > 0:
                print(f"[llm] Gemini structured-output request form #{style} in use")
            self._style = style
            data = resp.json()
            try:
                parts = data["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts)
            except (KeyError, IndexError) as exc:
                reason = (data.get("promptFeedback") or {}).get("blockReason") or \
                         (data.get("candidates") or [{}])[0].get("finishReason")
                raise LLMError(f"Gemini returned no content (reason: {reason})") from exc
            try:
                return json.loads(_strip_fences(text))
            except json.JSONDecodeError as exc:
                raise LLMError(f"Gemini returned invalid JSON: {text[:300]}") from exc
        raise LLMError("Gemini rejected every schema-enforced request form"
                       + ("" if allow_loose else " (set DPR_ALLOW_UNSCHEMA=1 to allow prompt-only schema)")
                       + ": " + " || ".join(errors))

    @property
    def structured_style(self) -> Optional[int]:
        return self._style


class GrokProvider(LLMProvider):
    """xAI Grok via its OpenAI-compatible chat completions endpoint."""
    name = "grok"

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None,
                 base_url: Optional[str] = None, min_interval: Optional[float] = None):
        self.api_key = api_key or os.environ.get("XAI_API_KEY")
        if not self.api_key:
            raise LLMError("XAI_API_KEY is not set")
        self.model = model or os.environ.get("XAI_MODEL", "grok-3-mini")
        self.base_url = (base_url or os.environ.get("XAI_BASE_URL", "https://api.x.ai/v1")).rstrip("/")
        self.throttle = _Throttle(min_interval if min_interval is not None
                                  else float(os.environ.get("DPR_LLM_MIN_INTERVAL_S", "4")))
        self.client = httpx.Client(timeout=httpx.Timeout(180.0, connect=20.0))

    def generate_json(self, prompt: str, schema: Dict[str, Any]) -> Dict[str, Any]:
        body = {
            "model": self.model, "temperature": 0,
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "extraction", "schema": schema, "strict": False}},
        }
        resp = _post_with_retry(self.client, f"{self.base_url}/chat/completions",
                                headers={"Authorization": f"Bearer {self.api_key}"}, body=body,
                                throttle=self.throttle)
        if resp.status_code >= 400:
            raise LLMError(f"Grok HTTP {resp.status_code}: {resp.text[:500]}")
        text = resp.json()["choices"][0]["message"]["content"]
        try:
            return json.loads(_strip_fences(text))
        except json.JSONDecodeError as exc:
            raise LLMError(f"Grok returned invalid JSON: {text[:300]}") from exc


def get_provider(name: Optional[str] = None) -> LLMProvider:
    name = (name or os.environ.get("DPR_LLM", "gemini")).lower()
    if name == "gemini":
        return GeminiProvider()
    if name in ("grok", "xai"):
        return GrokProvider()
    raise LLMError(f"unknown provider '{name}' (use gemini or grok)")
