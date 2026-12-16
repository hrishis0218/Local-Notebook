"""Small provider clients for the desktop runtime."""
import os

import httpx


def complete(name, settings, messages, limit):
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
