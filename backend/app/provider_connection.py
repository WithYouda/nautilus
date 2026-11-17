"""Provider-local connection settings. Header values use the existing encrypted store."""
import json
import re
from dataclasses import replace
from urllib.parse import urlsplit

from .providers import normalize_base_url


def connection_key(provider_id):
    return f"connection:{provider_id}"


def read_connection(store, provider_id):
    raw = store.get(connection_key(provider_id))
    return json.loads(raw) if raw else {"headers": {}, "model_urls": {}}


def validated_connection(settings, previous):
    if not isinstance(settings, dict) or set(settings) - {"headers", "model_urls"}:
        raise ValueError("连接设置格式不正确")
    headers, urls = settings.get("headers", {}), settings.get("model_urls", {})
    if not isinstance(headers, dict) or len(headers) > 32 or not isinstance(urls, dict) or len(urls) > 256:
        raise ValueError("请求头或模型地址数量不正确")
    clean = {}
    for name, value in headers.items():
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9!#$%&'*+.^_`|~-]{1,100}", name):
            raise ValueError("请求头名称不正确")
        key = name.lower()
        if key in clean or key in {"host","connection","content-length","transfer-encoding","upgrade","trailer","proxy-authorization","proxy-connection","keep-alive","te","expect"}:
            raise ValueError("请求头名称重复或由网络连接管理")
        if value is None:
            value = previous["headers"].get(key)
        if not isinstance(value, str) or len(value) > 4096 or any(not 32 <= ord(c) <= 126 for c in value):
            raise ValueError("请填写有效的请求头值")
        clean[key] = value
    addresses = {}
    for model, url in urls.items():
        if not isinstance(model, str) or not 0 < len(model.strip()) <= 120 or not isinstance(url, str) or len(url) > 300:
            raise ValueError("请填写模型 ID 和连接地址")
        parts = urlsplit(url)
        if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
            raise ValueError("模型地址不能包含凭据、查询参数或片段")
        addresses[model.strip()] = normalize_base_url(url)
    return {"headers": clean, "model_urls": addresses}


def public_connection(settings):
    return {**settings, "headers": dict.fromkeys(settings["headers"])}


def apply_connection(config, settings):
    return replace(config, base_url=settings["model_urls"].get(config.model, config.base_url),
                   custom_headers=settings["headers"])


def request_headers(config, defaults):
    values = getattr(config, "custom_headers", None)
    if not values:
        return defaults
    return {**{k: v for k, v in defaults.items() if k.lower() not in values}, **values}
