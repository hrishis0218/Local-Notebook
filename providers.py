"""Small provider clients for the desktop runtime."""
import os

import httpx


def build_request(name, settings, messages, limit):
    provider, _, model = name.partition('/')
    if not model:
        model, provider = name, 'openai'
    key = settings.get('api_key') or os.getenv(provider.upper() + '_API_KEY', '')
    headers = {'Authorization': 'Bearer ' + key} if key else {}
    payload = dict(model=model, messages=messages, max_tokens=limit)
    if provider == 'anthropic':
        url = 'https://api.anthropic.com/v1/messages'
        headers = {'x-api-key': key, 'anthropic-version': '2023-06-01'}
        payload['system'] = '\n'.join(m['content'] for m in messages if m['role'] == 'system')
        payload['messages'] = [m for m in messages if m['role'] != 'system']
    elif provider in ('ollama_chat', 'ollama'):
        url = settings.get('api_base', 'http://localhost:11434') + '/api/chat'
        payload = dict(model=model, messages=messages, stream=False, options=dict(num_ctx=8192, num_predict=limit))
    else:
        bases = {'groq': 'https://api.groq.com/openai/v1', 'openai': 'https://api.openai.com/v1', 'openrouter': 'https://openrouter.ai/api/v1',
                 'gemini': 'https://generativelanguage.googleapis.com/v1beta/openai'}
        if provider not in bases:
            raise ValueError('This provider requires the source installation with LiteLLM.')
        if provider == 'openai' and not settings.get('api_base'):
            payload['max_completion_tokens'] = payload.pop('max_tokens')
        url = settings.get('api_base', bases[provider]) + '/chat/completions'
    return provider, url, headers, payload


def complete(name, settings, messages, limit):
    provider, url, headers, payload = build_request(name, settings, messages, limit)
    response = httpx.post(url, headers=headers, json=payload, timeout=180)
    if response.status_code == 429:
        raise ValueError("Provider rate limit reached. Wait before retrying or select another model.")
    response.raise_for_status()
    return answer(response.json(), provider)


def answer(result, provider):
    if not isinstance(result, dict):
        raise ValueError("Unexpected response from the model.")
    if result.get("error"):
        raise ValueError("Provider reported an error. Check the selected model and quota.")
    choice = (result.get('choices') or [{}])[0] or {}
    message = result if provider == 'anthropic' else (choice.get('message') or result.get('message') or {})
    body = message.get('content')
    if isinstance(body, list):
        body = '\n'.join(part['text'] for part in body if isinstance(part, dict)
                         and part.get('type') in ('text','output_text') and isinstance(part.get('text'),str))
    reason = str(choice.get('finish_reason') or result.get('stop_reason') or result.get('done_reason') or 'unknown')[:60]
    if message.get('refusal') or reason.lower() in ('content_filter','safety','blocked','recitation'):
        raise ValueError("The provider declined the request. Try a more specific question.")
    if reason.lower() in ('length','max_tokens','max_output_tokens'):
        if isinstance(body,str) and body.strip():
            return body + '\n\n[Response cut short by the model output limit.]'
        raise ValueError("Output limit reached before any answer. Ask for a short outline or switch models.")
    if isinstance(body,str) and body.strip():
        return body
    raise ValueError(f"No answer text received (finish reason {reason}). Try a shorter question or another model.")


def delta(event, provider):
    """Normalise native desktop events and LiteLLM's OpenAI-compatible chunks."""
    if event.get("error"):
        raise ValueError("The provider interrupted the response.")
    if provider == "anthropic":
        part = event.get("delta") or {}
        return part.get("text", ""), part.get("stop_reason")
    if provider in ("ollama", "ollama_chat"):
        return (event.get("message") or {}).get("content", ""), event.get("done_reason") or ("stop" if event.get("done") else None)
    choice = (event.get("choices") or [{}])[0]
    part = choice.get("delta") or choice.get("message") or {}
    if part.get("refusal"):
        raise ValueError("The provider declined the request.")
    return part.get("content") or "", choice.get("finish_reason")


async def events(info, messages, limit):
    import json
    name, settings, _ = info
    if os.getenv("NOTEBOOK_DESKTOP") != "1":
        import litellm
        response = await litellm.acompletion(model=name, messages=messages, max_tokens=limit,
                                             stream=True, num_retries=0, timeout=180, drop_params=True, **settings)
        try:
            async for event in response:
                yield delta(event.model_dump() if hasattr(event, "model_dump") else dict(event), "litellm")
        finally:
            if hasattr(response, "aclose"):
                await response.aclose()
        return
    provider, url, headers, payload = build_request(name, settings, messages, limit)
    payload["stream"] = True
    async with httpx.AsyncClient(timeout=180) as client:
        async with client.stream("POST", url, headers=headers, json=payload) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if line.startswith("data:"):
                    line = line[5:].strip()
                elif not line.startswith("{"):
                    continue
                if line == "[DONE]":
                    break
                yield delta(json.loads(line), provider)
