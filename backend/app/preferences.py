"""Owner-scoped learning defaults stored alongside local encrypted settings."""
from __future__ import annotations

import copy
import json
import threading
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .credentials import CredentialStore
from .search_adapters import SearchError
from .search_service import SearchService


class PreferencesError(ValueError):
    pass


class PreferencesService:
    def __init__(self, credentials: CredentialStore, search: SearchService):
        self.credentials = credentials
        self.search = search
        self._lock = threading.RLock()
        self.model_control = None

    def get(self, owner: str) -> dict:
        with self._lock:
            raw = self.credentials.get(f"learning-preferences:{owner}")
            if raw is None:
                return {"conflict_policy": "ask", "search": {"mode": "off"}, "teaching_mode": "stepwise", "teacher_display_name": "老师", "statistics_timezone": None, "show_answer_metrics": False, "suggestion_model": None, "title_model": None}
            try:
                value = json.loads(raw)
                if not isinstance(value, dict):
                    raise ValueError()
                if (value.get('search') or {}).get('mode') in {'off','native'}:
                    value['search']={'mode':value['search']['mode']}
                return self._validate(owner, value, verify_service=False)
            except (ValueError, TypeError, SearchError):
                raise PreferencesError("已保存的学习设置无法读取") from None

    def save(self, owner: str, payload: dict) -> dict:
        with self._lock:
            if isinstance(payload, dict) and 'teaching_mode' not in payload:
                payload = {**payload, 'teaching_mode': self.get(owner)['teaching_mode']}
            if isinstance(payload, dict) and 'teacher_display_name' not in payload:
                payload = {**payload, 'teacher_display_name': self.get(owner)['teacher_display_name']}
            if isinstance(payload, dict) and 'statistics_timezone' not in payload:
                payload = {**payload, 'statistics_timezone': self.get(owner)['statistics_timezone']}
            if isinstance(payload, dict) and 'show_answer_metrics' not in payload:
                payload = {**payload, 'show_answer_metrics': self.get(owner)['show_answer_metrics']}
            previous = self.get(owner)
            if isinstance(payload, dict):
                payload = {**{key: previous[key] for key in ('suggestion_model', 'title_model')}, **payload}
            value = self._validate(owner, payload)
            for key in ('suggestion_model', 'title_model'):
                if value[key] is not None and value[key] != previous[key] and self.model_control is not None:
                    self.model_control.runtime(owner, 'global', 'default', {'model': value[key]})
            self.credentials.set(f"learning-preferences:{owner}", json.dumps(value, ensure_ascii=False))
            return copy.deepcopy(value)

    def _validate(self, owner: str, payload: dict, *, verify_service: bool = True) -> dict:
        if (not isinstance(payload, dict) or not {'conflict_policy', 'search'} <= set(payload)
                or not set(payload) <= {'conflict_policy', 'search', 'teaching_mode', 'teacher_display_name', 'statistics_timezone', 'show_answer_metrics', 'suggestion_model', 'title_model'}):
            raise PreferencesError("学习设置格式不正确")
        models = {}
        for key in ('suggestion_model', 'title_model'):
            choice = payload.get(key)
            if choice is not None and (not isinstance(choice, dict)
                    or set(choice) != {'provider_profile_id', 'provider_model_id'}
                    or any(not isinstance(v, str) or not v.strip() for v in choice.values())):
                raise PreferencesError('请选择有效的功能模型')
            models[key] = copy.deepcopy(choice)
        show_metrics = payload.get('show_answer_metrics', False)
        if not isinstance(show_metrics, bool):
            raise PreferencesError('回答生成信息显示设置必须是开关值')
        timezone = payload.get('statistics_timezone')
        if timezone is not None:
            if not isinstance(timezone, str):
                raise PreferencesError('请选择有效的统计时区')
            timezone = timezone.strip()
            try:
                ZoneInfo(timezone)
            except (ValueError, ZoneInfoNotFoundError):
                raise PreferencesError('请选择有效的统计时区') from None
        name = payload.get('teacher_display_name', '老师')
        if not isinstance(name, str) or len(name.strip()) > 40:
            raise PreferencesError('老师展示名最多40字')
        name = name.strip() or '老师'
        teaching_mode = payload.get('teaching_mode', 'stepwise')
        if teaching_mode not in ('stepwise', 'socratic', 'feynman', 'practice_first', 'project', 'adaptive'):
            raise PreferencesError("默认学习方式不支持")
        policy = payload["conflict_policy"]
        if policy not in ("ask", "balanced", "materials"):
            raise PreferencesError("资料冲突处理方式不支持")
        selection = payload["search"]
        if not isinstance(selection, dict) or not set(selection) <= {"mode", "service_id", "parameters"}:
            raise PreferencesError("联网默认设置格式不正确")
        mode = selection.get("mode")
        if mode not in ("off", "external", "native"):
            raise PreferencesError("联网模式不支持")
        if mode != "external" and set(selection) != {"mode"}:
            raise PreferencesError("当前联网模式不接受服务参数")
        saved = {"mode": mode}
        if mode == "external":
            service_id = selection.get("service_id")
            if service_id is None and 'service_id' not in selection:
                if selection.get('parameters'):
                    raise PreferencesError('请先配置本机外部搜索服务')
                return {"conflict_policy": policy, "search": saved, "teaching_mode": teaching_mode, "teacher_display_name": name, "statistics_timezone": timezone, "show_answer_metrics": show_metrics, **models}
            if not isinstance(service_id, str) or not service_id:
                raise PreferencesError("请选择外部搜索服务")
            settings = self.search.get(owner)
            service = next((row for row in settings["services"] if row["id"] == service_id), None)
            if service is None and verify_service:
                raise PreferencesError("所选搜索服务已不存在，请重新选择")
            parameters = selection.get("parameters", {})
            if len(json.dumps(selection, ensure_ascii=False)) > 20000:
                raise PreferencesError("联网参数过长")
            if service is not None:
                self.search._validate_parameters(self.search._catalog(service["kind"])["search_parameters"], parameters)
            elif not isinstance(parameters, dict):
                raise PreferencesError("联网参数格式不正确")
            saved["service_id"] = service_id
            if parameters:
                saved["parameters"] = copy.deepcopy(parameters)
        return {"conflict_policy": policy, "search": saved, "teaching_mode": teaching_mode, "teacher_display_name": name, "statistics_timezone": timezone, "show_answer_metrics": show_metrics, **models}
