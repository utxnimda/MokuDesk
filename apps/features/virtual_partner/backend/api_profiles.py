"""Versioned local API profiles and their opaque credential references."""
from __future__ import annotations

from contextlib import contextmanager
import hmac
import os
from pathlib import Path
import re
import threading
from uuid import uuid4

from opendesk_worker.ai_errors import AiError as ProviderError
from opendesk_worker.ai_http import _base_url, _check_key, _model
from opendesk_worker.ai_storage import MISSING as _MISSING, config_lock, read_json as _read, write_json
from opendesk_worker.secrets import SecretStoreError, WindowsSecretStore


DEFAULT_BASE = 'https://api.openai.com/v1'
MAX_PROFILES = 16
MAX_MODEL_COUNT = 2048
MAX_CONFIG_BYTES = 18 * 1024 * 1024
ACTIVE_PROFILE = object()

def _profile_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', value):
        raise ProviderError('INVALID_PROFILE', 'API 配置编号无效。')
    return value


def _profile_name(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 80 or not value.strip().isprintable():
        raise ProviderError('INVALID_PROFILE', '请填写 1 至 80 个可显示字符作为 API 名称。')
    return value.strip()


def _config_error(filename=None):
    return ProviderError('CONFIG_FORMAT', f'伙伴连接文件格式无效或版本不兼容，请检查{filename or "原文件"}。')


def _validate_connection(row):
    if row['baseUrl'] != _base_url(row['baseUrl']):
        raise ValueError
    _model(row['model'])
    ref = row['credentialRef']
    if ref is not None and (not isinstance(ref, str) or not re.fullmatch(r'[a-f0-9]{32}', ref)):
        raise ValueError


def _validate_profiles(state):
    try:
        if (not isinstance(state, dict) or set(state) != {'schemaVersion', 'activeId', 'profiles'}
                or type(state['schemaVersion']) is not int or state['schemaVersion'] != 2
                or not isinstance(state['profiles'], list) or len(state['profiles']) > MAX_PROFILES):
            raise ValueError
        ids, refs = set(), set()
        for row in state['profiles']:
            if not isinstance(row, dict) or set(row) != {'id', 'name', 'baseUrl', 'model', 'credentialRef', 'models'}:
                raise ValueError
            _validate_connection(row)
            if _profile_id(row['id']) in ids or _profile_name(row['name']) != row['name']:
                raise ValueError
            ids.add(row['id'])
            ref = row['credentialRef']
            if ref is not None:
                if ref in refs:
                    raise ValueError
                refs.add(ref)
            models = row['models']
            if models is not None and (not ref or not isinstance(models, list) or len(models) > MAX_MODEL_COUNT
                                       or len({_model(model) for model in models}) != len(models)):
                raise ValueError
        active = state['activeId']
        if (ids and _profile_id(active) not in ids) or (not ids and active is not None):
            raise ValueError
    except (ValueError, ProviderError):
        raise _config_error() from None


def _find(state, profile_id):
    if profile_id is ACTIVE_PROFILE:
        profile_id = state['activeId']
    if profile_id is None:
        return None
    _profile_id(profile_id)
    for row in state['profiles']:
        if row['id'] == profile_id:
            return row
    raise ProviderError('PROFILE_NOT_FOUND', '找不到此 API 配置，请重新打开连接设置。')


class ApiProfiles:
    def __init__(self, directory: Path, *, vault=None):
        directory = Path(directory)
        if not directory.is_absolute():
            raise ValueError('An absolute module data directory is required.')
        directory.mkdir(parents=True, exist_ok=True)
        self._file = directory / 'connections.json'
        # Older partners can still edit the shared API profiles and their credentials.
        self._inference_file = directory / 'model-engine.json'
        self._vault = vault if vault is not None else WindowsSecretStore(directory / 'credentials', 'opendesk.virtual-partner')
        self._lock = threading.Lock()
        self._draft_salt = os.urandom(32)
        self._draft_catalog = None  # One successful draft lookup, bound to its credentials for the next save.

    @contextmanager
    def _transaction(self):
        # The local configuration helper and the worker may run in different processes.
        with self._lock, config_lock(self._file.with_suffix('.lock')):
            yield self._load()

    def _load(self):
        state = _read(self._file, MAX_CONFIG_BYTES)
        if state is not _MISSING:
            _validate_profiles(state)
            return state
        state = {'schemaVersion': 2, 'activeId': None, 'profiles': []}
        legacy = _read(self._file.with_name('connection.json'), 16384)
        if legacy is _MISSING:
            return state
        try:
            if (not isinstance(legacy, dict) or set(legacy) != {'schemaVersion', 'baseUrl', 'model', 'credentialRef'}
                    or type(legacy['schemaVersion']) is not int or legacy['schemaVersion'] != 1 or not legacy['credentialRef']):
                raise ValueError
            _validate_connection(legacy)
        except (ProviderError, ValueError):
            raise _config_error() from None
        # A downgraded writer can rotate and delete its own ref. Give v2 a separate copy.
        reference = self._put(self._saved_key(legacy)) if self._vault.has(legacy['credentialRef']) else None
        row = {'id': 'legacy', 'name': '默认 API', 'baseUrl': legacy['baseUrl'], 'model': legacy['model'],
               'credentialRef': reference, 'models': None}
        state.update(activeId=row['id'], profiles=[row])
        self._write(state, new_ref=reference)
        return state

    def _write(self, state, new_ref=None, *, path=None):
        path = self._file if path is None else path
        try:
            write_json(path, state)
        except ProviderError:
            if new_ref:
                self._vault.delete(new_ref)
            raise

    def _put(self, key):
        try:
            return self._vault.put(key)
        except (SecretStoreError, OSError):
            raise ProviderError('KEY_UNAVAILABLE', 'Windows 无法保护此 Key，请检查系统凭据环境后重试。') from None

    def _saved_key(self, row):
        if not row or not self._vault.has(row['credentialRef']):
            raise ProviderError('KEY_REQUIRED', '请为此 API 配置输入 Key。')
        try:
            key = self._vault.get(row['credentialRef'])
            if not key:
                raise ValueError
            _check_key(key)
            return key
        except (SecretStoreError, OSError, ValueError, ProviderError):
            raise ProviderError('KEY_UNAVAILABLE', '无法读取此连接的 Key，请重新保存。') from None

    def _public(self, row):
        if row is None:
            return {'baseUrl': DEFAULT_BASE, 'model': '', 'hasKey': False}
        return {'baseUrl': row['baseUrl'], 'model': row['model'], 'hasKey': self._vault.has(row['credentialRef'])}

    def _profiles(self, state):
        return {'activeId': state['activeId'], 'profiles': [
            {'id': row['id'], 'name': row['name'], **self._public(row)} for row in state['profiles']
        ]}

    def public(self):
        with self._transaction() as state:
            return self._public_active(state, self._inference_mode())

    def _inference_mode(self):
        # Called under the same inter-process lock as the associated profile snapshot.
        value = _read(self._inference_file, 1024)
        if value is _MISSING:
            return 'api'
        if (not isinstance(value, dict) or set(value) != {'schemaVersion', 'inferenceMode'}
                or type(value['schemaVersion']) is not int or value['schemaVersion'] != 1
                or value['inferenceMode'] not in ('api', 'dsh')):
            raise _config_error(self._inference_file.name)
        return value['inferenceMode']

    def _public_active(self, state, mode):
        view = self._public(_find(state, ACTIVE_PROFILE))
        if mode != 'api':
            view['inferenceMode'] = mode
        return view

    def set_inference_mode(self, mode):
        if mode not in ('api', 'dsh'):
            raise ProviderError('INVALID_MODE', '请选择 API 直连或 DSH 推理。')
        with self._transaction() as state:
            if self._inference_mode() != mode:
                self._write({'schemaVersion': 1, 'inferenceMode': mode}, path=self._inference_file)
            return self._public_active(state, mode)

    def profiles(self):
        with self._transaction() as state:
            return self._profiles(state)

    def select_profile(self, profile_id):
        with self._transaction() as state:
            row = _find(state, _profile_id(profile_id))
            if row['id'] != state['activeId']:
                state['activeId'] = row['id']
                self._write(state)
            return self._profiles(state)

    def cache_for(self, profile_id):
        with self._transaction() as state:
            return _find(state, _profile_id(profile_id))['models']

    def save(self, base_url, model, api_key=None):
        return self._save(ACTIVE_PROFILE, None, base_url, model, api_key, create=False)

    def save_profile(self, profile_id, name, base_url, model, api_key=None, *, create=False):
        if type(create) is not bool:
            raise ProviderError('INVALID_PROFILE', 'API 配置的新增标志无效。')
        return self._save(_profile_id(profile_id), _profile_name(name), base_url, model, api_key, create)

    def _save(self, profile_id, name, base_url, model, api_key, create):
        base_url, model = _base_url(base_url), _model(model)
        _check_key(api_key)
        with self._transaction() as state:
            legacy_call = profile_id is ACTIVE_PROFILE
            if legacy_call:
                mode = self._inference_mode()
                profile_id = state['activeId'] or uuid4().hex
                create = state['activeId'] is None
            row = next((item for item in state['profiles'] if item['id'] == profile_id), None)
            if create and row is not None:
                if ((name, base_url, model) == (row['name'], row['baseUrl'], row['model']) and api_key
                        and hmac.compare_digest(api_key, self._saved_key(row))):
                    return self._profiles(state)
                raise ProviderError('PROFILE_CONFLICT', '该编号已用于另一份 API 配置，请重新新建。')
            if row is None and not create:
                raise ProviderError('PROFILE_NOT_FOUND', '找不到此 API 配置，请重新打开连接设置。')
            if create and len(state['profiles']) >= MAX_PROFILES:
                raise ProviderError('PROFILE_LIMIT', f'最多可保存 {MAX_PROFILES} 个 API 配置。')
            if not api_key and (not row or base_url != row['baseUrl'] or not self._vault.has(row['credentialRef'])):
                raise ProviderError('KEY_REQUIRED', '请为此 API 配置输入 Key。')
            if row is None:
                row = {'id': profile_id, 'name': '默认 API', 'credentialRef': None, 'models': None}
                state['profiles'].append(row)
            prior = row['credentialRef']
            if api_key:
                row['credentialRef'] = self._put(api_key)
                draft_id = None if create else profile_id
                stamp = self._draft_stamp(draft_id, base_url, api_key)
                row['models'] = self._draft_catalog[1] if self._draft_catalog and stamp == self._draft_catalog[0] else None
            row.update(name=name or row['name'], baseUrl=base_url, model=model)
            state['activeId'] = profile_id
            self._write(state, new_ref=row['credentialRef'] if api_key else None)
            self._draft_catalog = None
            if prior and prior != row['credentialRef']:
                try:
                    self._vault.delete(prior)
                except OSError:
                    raise ProviderError('KEY_CLEANUP', '配置已保存，但清理旧凭据失败，请检查凭据目录。') from None
            return self._public_active(state, mode) if legacy_call else self._profiles(state)

    def _draft_stamp(self, profile_id, base_url, api_key):
        return profile_id, base_url, hmac.digest(self._draft_salt, api_key.encode('ascii'), 'sha256')
