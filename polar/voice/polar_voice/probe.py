"""Pick the fastest chat model the user has connected in omo for the api brain: the same short Korean prompt three
times per model, time to first token first, tokens per second as the tie-break. Only API-key providers can be called
from here; subscription logins belong to omo's own clients and are listed as skipped."""

from __future__ import annotations

import json
import os
import re
import statistics
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .bridge import spool_dir

OMO = Path(os.environ.get("OMO_HOME", Path.home() / ".omo"))
PROMPT = "오늘 기분 어때? 한 문장으로 대답해 줘."
RUNS = 3


@dataclass(frozen=True)
class Model:
    provider: str
    model: str
    url: str  # an OpenAI-style chat completions endpoint


def connected(omo: Path = OMO) -> tuple[list[Model], list[str]]:
    """API-key models from omo's models.json plus the ones omo.jsonc names on those providers; what was skipped."""
    providers = json.loads((omo / "agent" / "models.json").read_text())["providers"]
    auth = omo / "agent" / "auth.json"
    logins = {n for n, e in (json.loads(auth.read_text()) if auth.exists() else {}).items()
              if isinstance(e, dict) and e.get("type") == "oauth"}
    found: dict[tuple[str, str], Model] = {}
    urls: dict[str, str] = {}
    skipped = {f"{name} (subscription login)" for name in logins}
    for name, provider in providers.items():
        for m in provider.get("models", []) if name not in logins else []:
            base = (m.get("baseUrl") or "").rstrip("/")
            if m.get("api") == "openai-completions" and base:
                url = f"{base}/chat/completions"
            elif m.get("api") == "google-generative-ai" and base:
                url = f"{base}/openai/chat/completions"  # Gemini's OpenAI-compatible endpoint, same key
            else:
                skipped.add(f"{name} ({m.get('api')})")
                continue
            urls[name] = url
            found[(name, m["id"])] = Model(name, m["id"], url)
    config = omo / "omo.jsonc"
    for name, model in re.findall(r'"([\w.-]+)/([^"\s]+)"', config.read_text() if config.exists() else ""):
        if name in urls:
            found.setdefault((name, model), Model(name, model, urls[name]))
    return list(found.values()), sorted(skipped)


def key_for(provider: str, omo: Path = OMO) -> str | None:
    """`<PROVIDER>_API_KEY` from the environment, else an api_key entry in omo's auth.json."""
    key = os.environ.get(re.sub(r"\W", "_", provider).upper() + "_API_KEY")
    auth = omo / "agent" / "auth.json"
    if key or not auth.exists():
        return key
    entry = json.loads(auth.read_text()).get(provider) or {}
    return entry.get("key") if entry.get("type") == "api_key" else None


def post(url: str, key: str, body: dict[str, Any]) -> urllib.request.Request:
    return urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    )


def open_chat(url: str, key: str, body: dict[str, Any], timeout: float = 30) -> Any:
    """Sends with reasoning off and, when the model refuses those options (HTTP 400), once more without them."""
    try:
        return urllib.request.urlopen(post(url, key, {**body, "reasoning_effort": "none"}), timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code != 400:
            raise
        plain = {k: v for k, v in body.items() if k != "response_format"}
        return urllib.request.urlopen(post(url, key, plain), timeout=timeout)


def events(url: str, key: str, body: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """The server-sent events of one streamed chat completion."""
    with open_chat(url, key, body) as response:
        for raw in response:
            line = raw.decode("utf-8").strip()
            if line.startswith("data:") and line[5:].strip() != "[DONE]":
                yield json.loads(line[5:])


def measure(m: Model, key: str) -> dict[str, float | bool]:
    ttfts, rates, korean = [], [], True
    body = {"model": m.model, "messages": [{"role": "user", "content": PROMPT}], "max_tokens": 200, "stream": True,
            "stream_options": {"include_usage": True}}
    for _ in range(RUNS):
        start = time.monotonic()
        first, text, chunks, tokens = 0.0, "", 0, 0
        for event in events(m.url, key, body):
            delta = ((event.get("choices") or [{}])[0].get("delta") or {}).get("content") or ""
            if delta:
                first = first or time.monotonic()
                text += delta
                chunks += 1
            tokens = (event.get("usage") or {}).get("completion_tokens") or tokens
        end = time.monotonic()
        if not first:
            raise RuntimeError("no text came back")
        ttfts.append(first - start)
        rates.append((tokens or chunks) / max(end - first, 1e-3))
        korean = korean and bool(re.search("[가-힣]", text))
    return {"ttft": statistics.median(ttfts), "tok_s": statistics.median(rates), "korean": korean}


def rank(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Working Korean answers, fastest first token first (within 50 ms counts as a tie), then more tokens per second."""
    ok = [r for r in rows if "error" not in r and r["korean"]]
    return sorted(ok, key=lambda r: (round(r["ttft"] * 20), -r["tok_s"]))


def probe(cache: Path | None = None) -> dict[str, Any]:
    models, skipped = connected()
    rows = []
    for m in models:
        key = key_for(m.provider)
        if not key:
            skipped.append(f"{m.provider}/{m.model} (no API key)")
            continue
        try:
            rows.append({**asdict(m), **measure(m, key)})
        except Exception as e:  # one broken model must not stop the table
            rows.append({**asdict(m), "error": str(e)[:160]})
    result = {"at": datetime.now().astimezone().isoformat(timespec="seconds"), "pick": rank(rows), "rows": rows,
              "skipped": skipped}
    path = cache or spool_dir() / "brain.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def picked(cache: Path | None = None) -> list[Model]:
    """The ranked models from the last probe, probing first when there is none."""
    path = cache or spool_dir() / "brain.json"
    result = json.loads(path.read_text(encoding="utf-8")) if path.exists() else probe(path)
    return [Model(r["provider"], r["model"], r["url"]) for r in result["pick"]]
