#!/usr/bin/env python3
"""Optional local-model enrichment for the LSE console.

Uses Ollama (default http://127.0.0.1:11434) when it is reachable. Everything
stays on this machine - no cloud, no per-token cost. If Ollama is not running,
every function returns None and the console falls back to the deterministic
word-for-word text, so the app works with or without a model.

Standard library only. Configure with environment variables:
    OLLAMA_HOST   default http://127.0.0.1:11434
    OLLAMA_MODEL  default qwen4:latest (override to whatever you have pulled)
"""
import json
import os
import urllib.request

DEFAULT_URL = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
MODEL = os.environ.get("OLLAMA_MODEL", "qwen4:latest")


def available(url=DEFAULT_URL, timeout=3):
    """True if an Ollama server answers on /api/tags."""
    try:
        with urllib.request.urlopen(url + "/api/tags", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def model_name(url=DEFAULT_URL):
    """Return the configured model string (for display/provenance)."""
    return MODEL


def _chat(messages, url=DEFAULT_URL, model=MODEL, timeout=180, json_mode=False):
    payload = {"model": model, "messages": messages, "stream": False}
    if json_mode:
        payload["format"] = "json"
    req = urllib.request.Request(
        url + "/api/chat",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())["message"]["content"]
    except Exception:
        return None


def summarize(item, url=DEFAULT_URL, model=MODEL):
    """Plain-English summary of a council item.

    Returns (text, model) or None if Ollama is down or there is no text.
    """
    if not available(url):
        return None
    parts = []
    if item.get("title"):
        parts.append("Title: " + item["title"])
    if item.get("staff_summary"):
        parts.append("Staff summary (verbatim): " + item["staff_summary"])
    if item.get("fiscal_impact"):
        parts.append("Fiscal impact (verbatim): " + item["fiscal_impact"])
    if not parts:
        return None
    prompt = (
        "You are a careful public-records assistant. Summarize this city council item "
        "in 2-4 plain-English sentences for a taxpayer. State what it is, who pays, "
        "and how much. Do not invent facts; if a number is not present, say so.\n\n"
        + "\n".join(parts))
    out = _chat([{"role": "user", "content": prompt}], url=url, model=model)
    if out is None:
        return None
    return (out.strip(), model)


def extract_amounts(text, url=DEFAULT_URL, model=MODEL):
    """Extract dollar figures from fiscal-impact text.

    Returns a dict like {"amounts": [{"value": 123.0, "label": "..."}]} or None.
    """
    if not available(url) or not text:
        return None
    prompt = (
        "Extract every dollar amount mentioned in this fiscal-impact text. "
        'Return JSON: {"amounts": [{"value": <number>, "label": <short description>}]}. '
        "Use only numbers that are present in the text.\n\n" + text)
    raw = _chat([{"role": "user", "content": prompt}], url=url, model=model, json_mode=True)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (ValueError, KeyError):
        return {"raw": raw}


def scan_bidding(text, url=DEFAULT_URL, model=MODEL):
    """Look for sole-source / non-competitive bidding language in full report text.

    Returns {"found": bool, "quotes": [...]} or None.
    """
    if not available(url) or not text:
        return None
    prompt = (
        "Does this staff report text contain language suggesting a sole-source, "
        "single-bidder, or non-competitive award (for example 'only bid', 'sole source', "
        "'existing contract', 'emergency')? Quote the exact sentence(s). "
        'Return JSON: {"found": true|false, "quotes": [ ... ]}.\n\n' + text)
    raw = _chat([{"role": "user", "content": prompt}], url=url, model=model, json_mode=True)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (ValueError, KeyError):
        return {"raw": raw}
