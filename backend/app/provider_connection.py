"""Provider-local connection settings. Header values use the existing encrypted store."""
import json
import re
from dataclasses import replace
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, ValidationError

from .providers import normalize_base_url


class ModelRouting(BaseModel):
    url: str = Field(max_length=300)
    protocol: Literal['openai_compatible', 'openai_responses', 'anthropic', 'google']
    key: str | None = None

class ProviderModelOptions(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    type: Literal['chat', 'embedding', 'image']
    inputs: list[Literal['text', 'image', 'video', 'audio']]
    outputs: list[Literal['text', 'image', 'audio', 'video']]
    abilities: list[Literal['tools', 'reasoning']]
    ability_overrides: dict[Literal['tools', 'reasoning'], bool] | None = None
    context: int | None = Field(default=None, gt=0, le=2147483647)
    auto_compact_mode: Literal['inherit', 'fixed', 'off'] = 'inherit'
    auto_compact_tokens: int | None = Field(default=None, strict=True, ge=10000, le=2147483647)
    route: ModelRouting | None = None
    headers: dict[str, str | None] = Field(default_factory=dict)
    body: dict = Field(default_factory=dict)


def connection_key(provider_id):
    return f"connection:{provider_id}"


def read_connection(store, provider_id):
    raw = store.get(connection_key(provider_id))
    return json.loads(raw) if raw else {"headers": {}, "model_urls": {}}


def validated_connection(settings, previous):
    if not isinstance(settings, dict) or set(settings) - {"headers", "model_urls", "model_options"}:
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
    result = {"headers": clean, "model_urls": addresses}
    if "model_options" in settings:
        result["model_options"] = model_options(settings["model_options"], previous.get("model_options", {}))
    elif previous.get("model_options"):
        result["model_options"] = previous["model_options"]
    return result


def public_connection(settings):
    result = {**settings, "headers": dict.fromkeys(settings["headers"])}
    if "model_options" in settings:
        result["model_options"] = {
            key: {**item, "headers": dict.fromkeys(item["headers"]),
                  "route": {**item["route"], "key": None if item["route"]["key"] else ""} if item["route"] else None}
            for key, item in settings["model_options"].items()}
    return result


def apply_connection(config, settings):
    options = settings.get("model_options", {}).get(config.model, {})
    route = options.get("route") or {}
    return replace(config, base_url=route.get("url") or settings["model_urls"].get(config.model, config.base_url),
                   api_key=route.get("key") or config.api_key, provider_kind=route.get("protocol") or config.provider_kind,
                   custom_headers={**settings["headers"], **options.get("headers", {})},
                   custom_body=options.get("body") or None)


def request_headers(config, defaults):
    values = getattr(config, "custom_headers", None)
    if not values:
        return defaults
    return {**{k: v for k, v in defaults.items() if k.lower() not in values}, **values}


def model_options(raw, previous):
    if not isinstance(raw, dict) or len(raw) > 512:
        raise ValueError("模型配置格式不正确")
    result = {}
    for model, data in raw.items():
        if not isinstance(model, str) or not 0 < len(model.strip()) <= 120:
            raise ValueError("模型 ID 无效")
        old = previous.get(model, {})
        if isinstance(data, dict):
            data = {**{k: old[k] for k in ('auto_compact_mode', 'auto_compact_tokens') if k in old}, **data}
        try:
            options = ProviderModelOptions.model_validate(data).model_dump()
        except ValidationError:
            raise ValueError("模型设置格式不正确") from None
        if options['auto_compact_mode'] == 'fixed' and options['auto_compact_tokens'] is None:
            raise ValueError("请填写自动压缩触发上限")
        options['headers'] = validated_connection({'headers': options['headers']},
                                                  {'headers': old.get('headers', {})})['headers']
        route = options['route']
        if route:
            route['url'] = validated_connection({'model_urls': {model: route['url']}}, {'headers': {}})['model_urls'][model]
            if route['key'] is None:
                route['key'] = (old.get('route') or {}).get('key', '')
        result[model] = options
    return result
