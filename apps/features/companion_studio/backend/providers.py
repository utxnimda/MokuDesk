"""AI providers for Companion Studio: MokuDesk Shared AI API + Free Cloud/Open-Source Model Presets."""
from __future__ import annotations

import base64
import http.client
import io
import json
import os
from pathlib import Path
import re
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

from PIL import Image

from opendesk_worker.ai import ApiConnection, SharedAI
from opendesk_worker.ai_errors import AiError
from opendesk_worker.ai_http import _base_url, _check_active, _check_key, _ResponseInput, api_connection, list_models_http
from opendesk_worker.ai_storage import config_lock, write_json
from opendesk_worker.secrets import SecretStoreError, WindowsSecretStore

from .imaging import ACTION_PRESETS
from .storage import StudioProviderError, read_studio_file


MAX_IMAGE_WIRE = 24 * 1024 * 1024
MAX_VIDEO_WIRE = 48 * 1024 * 1024
HTTP_CONNECT_TIMEOUT = 15
GEN_TIMEOUT = 180

FREE_PRESETS: dict[str, dict] = {
    'zhipu': {
        'id': 'zhipu',
        'label': '智谱 BigModel（免费 CogVideoX-Flash 图生视频 / CogView）',
        'baseUrl': 'https://open.bigmodel.cn/api/paas/v4',
        'defaultModel': 'cogvideox-flash',
        'models': [
            {'id': 'cogvideox-flash', 'kind': 'video', 'label': 'cogvideox-flash（免费图生视频，推荐）'},
            {'id': 'cogview-3-flash', 'kind': 'image', 'label': 'cogview-3-flash（免费文生动作精灵表）'},
        ],
        'help': '注册智谱开放平台获取免费 API Key，cogvideox-flash 支持直接「单张立绘 → 参考视频 → 透明桌宠」。',
    },
    'siliconflow': {
        'id': 'siliconflow',
        'label': '硅基流动 SiliconFlow（免费 FLUX / Kolors / Wan2.1）',
        'baseUrl': 'https://api.siliconflow.cn/v1',
        'defaultModel': 'black-forest-labs/FLUX.1-schnell',
        'models': [
            {'id': 'black-forest-labs/FLUX.1-schnell', 'kind': 'image', 'label': 'FLUX.1-schnell（免费高速生图）'},
            {'id': 'Kwai-Kolors/Kolors', 'kind': 'image', 'label': 'Kolors 可图（免费中文友好生图）'},
            {'id': 'Wan-AI/Wan2.1-I2V-14B-720P', 'kind': 'video', 'label': 'Wan2.1-I2V（开源图生视频）'},
        ],
        'help': '注册硅基流动获取 Key；FLUX.1-schnell 与 Kolors 长期免费可用，Wan2.1 支持图生视频。',
    },
    'modelscope': {
        'id': 'modelscope',
        'label': '魔搭 ModelScope（每日免费额度 · OpenAI 兼容）',
        'baseUrl': 'https://api-inference.modelscope.cn/v1',
        'defaultModel': 'MusePublic/489_ckpt_FLUX_1',
        'models': [
            {'id': 'MusePublic/489_ckpt_FLUX_1', 'kind': 'image', 'label': 'FLUX.1（魔搭免费额度）'},
        ],
        'help': '使用魔搭社区 Access Token，支持 OpenAI 兼容 /images/generations 接口。',
    },
    'custom': {
        'id': 'custom',
        'label': '自定义兼容接口（含本机推理服务 http://127.0.0.1）',
        'baseUrl': 'http://127.0.0.1:8000/v1',
        'defaultModel': '',
        'models': [],
        'help': '填写任意 OpenAI 兼容图像接口地址（支持本机回环 HTTP 或远程 HTTPS）与模型 ID。',
    },
}


def _valid_provider_settings(data: dict) -> bool:
    active, configs = data.get('activePreset'), data.get('configs')
    if not isinstance(active, str) or active not in FREE_PRESETS or not isinstance(configs, dict):
        return False
    refs = set()
    for preset, entry in configs.items():
        if preset not in FREE_PRESETS or not isinstance(entry, dict) or 'credentialRef' not in entry:
            return False
        # Clearing a previously unused preset creates a reference-only entry.
        if 'baseUrl' in entry:
            try:
                _base_url(entry['baseUrl'])
            except AiError:
                return False
        model = entry.get('model', '')
        if not isinstance(model, str) or len(model) > 256 or any(ord(c) < 32 for c in model):
            return False
        ref = entry['credentialRef']
        if ref is not None:
            if not isinstance(ref, str) or not re.fullmatch('[a-f0-9]{32}', ref) or ref in refs:
                return False
            refs.add(ref)
    return True


class FreeProviderStore:
    """Stores free/custom provider settings with DPAPI-protected keys per preset."""

    def __init__(self, data_dir: Path, *, vault: WindowsSecretStore | None = None):
        self._file = data_dir / 'free_providers.json'
        self._lock = data_dir / 'free_providers.lock'
        self._vault = vault if vault is not None else WindowsSecretStore(
            data_dir / 'credentials', 'opendesk.companion-studio'
        )

    def _read_raw(self) -> dict:
        return read_studio_file(self._file, 64 * 1024, {'schemaVersion': 1, 'activePreset': 'zhipu', 'configs': {}},
                                _valid_provider_settings)

    def public(self) -> dict:
        with config_lock(self._lock):
            return self._public(self._read_raw())

    def _public(self, raw: dict) -> dict:
        out_configs = {}
        for pid, preset in FREE_PRESETS.items():
            saved = raw['configs'].get(pid, {})
            ref = saved.get('credentialRef')
            has_key = bool(ref and self._vault.has(ref))
            out_configs[pid] = {
                'id': pid,
                'label': preset['label'],
                'baseUrl': saved.get('baseUrl') or preset['baseUrl'],
                'model': saved.get('model') if saved.get('model') is not None else preset['defaultModel'],
                'models': preset['models'],
                'help': preset['help'],
                'hasKey': has_key,
            }
        return {
            'activePreset': raw['activePreset'],
            'configs': out_configs,
        }

    def _commit(self, raw: dict, preset_id: str, entry: dict, active: str) -> dict:
        """Keep the previous key live until the replacement configuration is durable."""
        old = raw['configs'].get(preset_id, {}).get('credentialRef')
        new = entry['credentialRef']
        updated = {**raw, 'activePreset': active, 'configs': {**raw['configs'], preset_id: entry}}
        try:
            if self._read_raw() != raw:
                raise StudioProviderError('CONFIG_CHANGED', '渠道配置已变更，请重新加载后再保存。')
            write_json(self._file, updated)
        except Exception:
            if new and new != old:
                try:
                    self._vault.delete(new)
                except (OSError, SecretStoreError):
                    raise StudioProviderError('KEY_CLEANUP', '渠道设置未保存，请检查数据目录中新凭据的清理状态。') from None
            raise
        if old and old != new:
            try:
                self._vault.delete(old)
            except (OSError, SecretStoreError):
                raise StudioProviderError('KEY_CLEANUP', '渠道设置已保存，请检查数据目录中旧凭据的清理状态。') from None
        return self._public(updated)

    def save(self, preset_id: str, *, base_url: str | None = None, model: str | None = None, api_key: str | None = None) -> dict:
        if preset_id not in FREE_PRESETS:
            raise StudioProviderError('INVALID_PRESET', '不支持的免费模型渠道。')
        clean_url = _base_url(base_url or FREE_PRESETS[preset_id]['baseUrl'])
        clean_model = (model or '').strip()
        if len(clean_model) > 256 or any(ord(c) < 32 for c in clean_model):
            raise StudioProviderError('INVALID_MODEL', '模型 ID 格式无效。')
        if api_key is not None:
            _check_key(api_key)
        with config_lock(self._lock):
            raw = self._read_raw()
            entry = dict(raw['configs'].get(preset_id, {}))
            ref = entry.get('credentialRef')
            if api_key:
                try:
                    ref = self._vault.put(api_key)
                except (SecretStoreError, OSError):
                    raise StudioProviderError('SECRET_STORE', '无法保护该渠道的 API Key，请检查 Windows 凭据环境。') from None
            entry.update({'baseUrl': clean_url, 'model': clean_model, 'credentialRef': ref})
            return self._commit(raw, preset_id, entry, preset_id)

    def clear_key(self, preset_id: str) -> dict:
        if preset_id not in FREE_PRESETS:
            raise StudioProviderError('INVALID_PRESET', '不支持的免费模型渠道。')
        with config_lock(self._lock):
            raw = self._read_raw()
            entry = dict(raw['configs'].get(preset_id, {}))
            entry['credentialRef'] = None
            return self._commit(raw, preset_id, entry, raw['activePreset'])

    def resolve_runtime(self, preset_id: str, model_override: str | None = None) -> tuple[str, str, str]:
        if preset_id not in FREE_PRESETS:
            raise StudioProviderError('INVALID_PRESET', '不支持的免费模型渠道。')
        with config_lock(self._lock):
            raw = self._read_raw()
            entry = raw['configs'].get(preset_id, {})
            base_url = _base_url(entry.get('baseUrl') or FREE_PRESETS[preset_id]['baseUrl'])
            model = (model_override or entry.get('model') or FREE_PRESETS[preset_id]['defaultModel']).strip()
            if not model:
                raise StudioProviderError('MODEL_REQUIRED', '请先填写或选择一个模型 ID。')
            ref = entry.get('credentialRef')
            try:
                key = self._vault.get(ref) if ref else ''
            except (SecretStoreError, OSError):
                raise StudioProviderError('SECRET_STORE', '无法读取该渠道的 API Key，请重新保存凭据。') from None
        parsed = urlsplit(base_url)
        is_local = parsed.hostname in ('127.0.0.1', 'localhost', '::1')
        if not key and not is_local:
            raise StudioProviderError('KEY_REQUIRED', f'请先填写并保存「{FREE_PRESETS[preset_id]["label"]}」的免费 API Key。')
        return base_url, key, model


def _http_request(
    base_url: str,
    method: str,
    path: str,
    headers: dict[str, str],
    body: bytes | None,
    cancelled: threading.Event,
    deadline: float,
    max_bytes: int = MAX_IMAGE_WIRE,
    *, proxy_url: str = '',
) -> tuple[int, str, bytes]:
    parsed = urlsplit(base_url)
    check = lambda: _check_active(cancelled, deadline, action='模型生成')
    try:
        check()
        with api_connection(base_url, connect_timeout=HTTP_CONNECT_TIMEOUT,
                            proxy_url=proxy_url, check_active=check) as conn:
            check()
            full_path = parsed.path.rstrip('/') + path
            conn.request(method, full_path, body, headers)
            conn.sock.setblocking(False)
            with http.client.HTTPResponse(_ResponseInput(conn.sock, check), method=method) as resp:
                resp.begin()
                check()
                ctype = resp.getheader('Content-Type') or ''
                chunks = []
                total = 0
                while True:
                    check()
                    part = resp.read(65536)
                    if not part:
                        break
                    total += len(part)
                    if total > max_bytes:
                        raise StudioProviderError('RESPONSE_TOO_LARGE', '上游返回的媒体体积超过安全上限。')
                    chunks.append(part)
                return resp.status, ctype, b''.join(chunks)
    except AiError as exc:
        raise StudioProviderError(exc.code, str(exc)) from None
    except StudioProviderError:
        raise
    except TimeoutError:
        raise StudioProviderError('TIMEOUT', '连接模型服务超时，请稍后重试。') from None
    except (http.client.HTTPException, OSError) as exc:
        raise StudioProviderError('NETWORK', f'请求模型服务失败：{type(exc).__name__}') from None


def _download_media_url(url: str, cancelled: threading.Event, deadline: float,
                        max_bytes: int = MAX_VIDEO_WIRE, *, proxy_url: str = '') -> bytes:
    parsed = urlsplit(url)
    if parsed.scheme not in ('https', 'http') or not parsed.hostname:
        raise StudioProviderError('INVALID_MEDIA_URL', '模型返回的媒体链接格式无效。')
    if parsed.scheme == 'http' and parsed.hostname not in ('127.0.0.1', 'localhost'):
        raise StudioProviderError('INVALID_MEDIA_URL', '仅允许从 HTTPS 下载生成结果。')
    base = f'{parsed.scheme}://{parsed.netloc}'
    path = (parsed.path or '/') + (f'?{parsed.query}' if parsed.query else '')
    status, _ctype, body = _http_request(
        base, 'GET', path, {'User-Agent': 'MokuDesk-CompanionStudio/1.0', 'Accept': '*/*'}, None,
        cancelled, deadline, max_bytes=max_bytes, proxy_url=proxy_url,
    )
    if status != 200:
        raise StudioProviderError('DOWNLOAD_FAILED', f'下载模型生成结果失败（HTTP {status}）。')
    return body


def _image_to_data_url(image_path: Path, *, max_side: int = 768, fmt: str = 'JPEG') -> str:
    with Image.open(image_path) as im:
        copy = im.convert('RGB' if fmt == 'JPEG' else 'RGBA')
        if max(copy.size) > max_side:
            copy.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        if fmt == 'JPEG':
            copy.save(buf, format='JPEG', quality=88)
            mime = 'image/jpeg'
        else:
            copy.save(buf, format='PNG')
            mime = 'image/png'
    return f'data:{mime};base64,' + base64.b64encode(buf.getvalue()).decode('ascii')


def load_shared_ai_connection() -> ApiConnection:
    try:
        return SharedAI().api_snapshot()
    except AiError as exc:
        raise StudioProviderError(exc.code, str(exc)) from None


def list_shared_ai_models() -> dict:
    api = load_shared_ai_connection()
    try:
        models = list_models_http(api.base_url, api.api_key, threading.Event(), time.monotonic() + 15,
                                  proxy_url=api.proxy_url)
    except AiError as exc:
        raise StudioProviderError(exc.code, str(exc)) from None
    return {'baseUrl': api.base_url, 'savedModel': api.model, 'models': models}


def build_default_prompts(action_id: str, action_hint: str, cols: int, rows: int, bg_mode: str) -> dict:
    preset = ACTION_PRESETS.get(action_id, ACTION_PRESETS['idle'])
    hint = (action_hint or '').strip() or preset['defaultHint']
    total = cols * rows
    bg_phrase = {
        'green': 'solid flat chroma-key pure green (#00FF00) background',
        'teal': 'solid flat chroma-key teal (#00D4B4) background',
        'purple': 'solid flat chroma-key purple (#AA00D2) background',
        'white': 'solid flat pure white (#FFFFFF) background',
    }.get(bg_mode, 'solid flat chroma-key pure green (#00FF00) background')

    sprite_prompt = (
        f'Create a clean {cols}x{rows} ({total}-frame) 2D desktop pet animation sprite sheet of the EXACT same character '
        f'from the reference image, keeping identical face, hairstyle, hair color, outfit, accessories, proportions, and art style. '
        f'Action to animate across the {total} frames (left-to-right, top-to-bottom): {hint}. '
        f'CRITICAL RULES: (1) Exact uniform {cols} columns by {rows} rows grid with NO borders, NO dividing lines, NO text, NO numbers; '
        f'(2) Full-body character centered in every cell with consistent head size and consistent foot baseline across all frames; '
        f'(3) Clear frame-to-frame limb and pose motion that loops smoothly; '
        f'(4) {bg_phrase} with no cast shadows or background scenery so background can be cleanly keyed out.'
    )
    video_prompt = (
        f'Keep the exact character identity, outfit, hairstyle, and art style from the input image. '
        f'Animate the character performing a smooth seamless loop on a clean flat solid chroma background with static camera: '
        f'{hint}. Full body visible, stable center position, natural limb movement, no camera zoom or pan, no text.'
    )
    return {
        'characterAnchor': '',
        'framePlan': [f'第 {i + 1} 帧：{hint}' for i in range(total)],
        'spritePrompt': sprite_prompt,
        'videoPrompt': video_prompt,
    }


def plan_action_with_shared_ai(
    image_path: Path,
    action_id: str,
    action_hint: str,
    cols: int,
    rows: int,
    bg_mode: str,
    text_model: str,
    cancelled: threading.Event,
) -> dict:
    """Ask user's MokuDesk Shared AI model (vision if supported, graceful text fallback) to write a precision prompt."""
    fallback = build_default_prompts(action_id, action_hint, cols, rows, bg_mode)
    api = load_shared_ai_connection()
    model = (text_model or api.model).strip()
    if not model:
        return fallback
    preset = ACTION_PRESETS.get(action_id, ACTION_PRESETS['idle'])
    hint = (action_hint or '').strip() or preset['defaultHint']
    total = cols * rows
    bg_name = {'green': '#00FF00 纯绿幕', 'teal': '#00D4B4 青绿幕', 'purple': '#AA00D2 纯紫幕', 'white': '#FFFFFF 纯白底'}.get(bg_mode, '#00FF00 纯绿幕')

    system_msg = (
        '你是桌面宠物逐帧动画分镜导演。根据角色参考图与目标动作，输出严格 JSON 对象，包含字段：'
        'characterAnchor（英文精确外貌锚定，含发型发色、服装、配饰、画风比例），'
        f'framePlan（长度严格为 {total} 的中文字符串数组，逐帧描述清晰可见的肢体变化且首尾自然衔接），'
        f'spritePrompt（英文生图提示词：要求精确 {cols}x{rows} 等分精灵表、无网格线无文字、每格全身居中且脚底基线一致、{bg_name} 无阴影纯底），'
        'videoPrompt（英文图生视频提示词：固定机位、角色全身居中、循环自然动作、干净纯色背景无镜头晃动）。'
        '只输出纯 JSON，不要代码块。'
    )
    user_text = f'动作类型：{preset["label"]}；动作要求：{hint}；精灵表规格：{cols}列×{rows}行（共{total}帧）；目标去背景色：{bg_name}。'
    img_url = _image_to_data_url(image_path, max_side=512, fmt='JPEG')
    deadline = time.monotonic() + 45

    def call_chat(with_image: bool) -> str:
        user_content: object = (
            [{'type': 'text', 'text': user_text}, {'type': 'image_url', 'image_url': {'url': img_url}}]
            if with_image else user_text
        )
        payload = json.dumps({
            'model': model,
            'messages': [
                {'role': 'system', 'content': system_msg},
                {'role': 'user', 'content': user_content},
            ],
            'temperature': 0.5,
            'max_tokens': 1200,
        }).encode('utf-8')
        headers = {
            'Authorization': f'Bearer {api.api_key}',
            'Content-Type': 'application/json',
            'Accept': 'application/json',
        }
        status, _ctype, body = _http_request(
            api.base_url, 'POST', '/chat/completions', headers, payload, cancelled, deadline,
            max_bytes=2 * 1024 * 1024, proxy_url=api.proxy_url,
        )
        if status != 200:
            raise StudioProviderError('PLAN_HTTP', f'HTTP {status}')
        parsed = json.loads(body.decode('utf-8', 'replace'))
        content = ((parsed.get('choices') or [{}])[0].get('message') or {}).get('content')
        if isinstance(content, list):
            content = ''.join(p.get('text', '') for p in content if isinstance(p, dict))
        return str(content or '').strip()

    raw_text = ''
    try:
        raw_text = call_chat(True)
    except StudioProviderError as error:
        if error.code != 'PLAN_HTTP':
            raise
        try:
            raw_text = call_chat(False)
        except StudioProviderError as error:
            if error.code != 'PLAN_HTTP':
                raise
            return fallback

    match = re.search(r'\{[\s\S]*\}', raw_text)
    if not match:
        return fallback
    try:
        obj = json.loads(match.group(0))
    except json.JSONDecodeError:
        return fallback
    if not isinstance(obj, dict):
        return fallback

    return {
        'characterAnchor': str(obj.get('characterAnchor') or '').strip()[:1000],
        'framePlan': [str(x).strip()[:200] for x in (obj.get('framePlan') or []) if str(x).strip()][:total] or fallback['framePlan'],
        'spritePrompt': str(obj.get('spritePrompt') or '').strip()[:3000] or fallback['spritePrompt'],
        'videoPrompt': str(obj.get('videoPrompt') or '').strip()[:1500] or fallback['videoPrompt'],
    }


def _extract_image_bytes_from_json(parsed: dict, cancelled: threading.Event, deadline: float,
                                   *, proxy_url: str = '') -> bytes:
    # Standard OpenAI /images/generations & /images/edits response: {"data": [{"b64_json": ...} | {"url": ...}]}
    data_list = parsed.get('data') or parsed.get('images')
    if isinstance(data_list, list) and data_list:
        first = data_list[0]
        if isinstance(first, dict):
            b64 = first.get('b64_json') or first.get('base64')
            if isinstance(b64, str) and b64:
                return base64.b64decode(b64)
            url = first.get('url')
            if isinstance(url, str) and url:
                if url.startswith('data:image/'):
                    return base64.b64decode(url.split(',', 1)[1])
                return _download_media_url(url, cancelled, deadline, max_bytes=MAX_IMAGE_WIRE, proxy_url=proxy_url)

    # Multimodal chat completion response (e.g. Gemini image / OpenRouter image output)
    choices = parsed.get('choices')
    if isinstance(choices, list) and choices:
        msg = (choices[0] or {}).get('message') or {}
        imgs = msg.get('images')
        if isinstance(imgs, list) and imgs:
            item = imgs[0]
            url = (item.get('image_url') or {}).get('url') if isinstance(item, dict) else None
            if isinstance(url, str):
                if url.startswith('data:image/'):
                    return base64.b64decode(url.split(',', 1)[1])
                return _download_media_url(url, cancelled, deadline, max_bytes=MAX_IMAGE_WIRE, proxy_url=proxy_url)
        content = msg.get('content')
        if isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get('type') == 'image_url':
                    url = (part.get('image_url') or {}).get('url', '')
                    if url.startswith('data:image/'):
                        return base64.b64decode(url.split(',', 1)[1])
                    if url.startswith('http'):
                        return _download_media_url(url, cancelled, deadline, max_bytes=MAX_IMAGE_WIRE, proxy_url=proxy_url)
                if part.get('inline_data') and isinstance(part['inline_data'].get('data'), str):
                    return base64.b64decode(part['inline_data']['data'])
        if isinstance(content, str):
            m_data = re.search(r'data:image/[a-zA-Z0-9+.-]+;base64,([A-Za-z0-9+/=\s]+)', content)
            if m_data:
                return base64.b64decode(re.sub(r'\s+', '', m_data.group(1)))
            m_url = re.search(r'https://[^\s)"\'>]+\.(?:png|jpg|jpeg|webp)(?:\?[^\s)"\'>]*)?', content, re.I)
            if m_url:
                return _download_media_url(m_url.group(0), cancelled, deadline, max_bytes=MAX_IMAGE_WIRE, proxy_url=proxy_url)

    raise StudioProviderError('IMAGE_MISSING', '模型已返回响应，但未包含可解析的图像数据，请确认所选模型支持生图或切换接口模式。')


def _build_multipart(fields: list[tuple[str, str]], file_field: tuple[str, str, str, bytes]) -> tuple[str, bytes]:
    boundary = f'----MokuDeskStudio{uuid4().hex}'
    parts: list[bytes] = []
    for name, value in fields:
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode('utf-8')
        )
    fname, filename, ctype, payload = file_field
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{fname}"; filename="{filename}"\r\nContent-Type: {ctype}\r\n\r\n'.encode('utf-8')
        + payload + b'\r\n'
    )
    parts.append(f'--{boundary}--\r\n'.encode('utf-8'))
    return f'multipart/form-data; boundary={boundary}', b''.join(parts)


def generate_sprite_image(
    *,
    base_url: str,
    api_key: str,
    model: str,
    image_path: Path,
    prompt: str,
    api_mode: str,
    cancelled: threading.Event,
    image_size: str = '1024x1024',
    proxy_url: str = '',
    on_progress=None,
) -> Image.Image:
    """Generate a sprite sheet via OpenAI-compatible /images/edits, /chat/completions, or /images/generations."""
    if image_size not in ('1024x1024', '1536x1024', '1024x1536') or (api_mode == 'chat_image' and image_size != '1024x1024'):
        raise StudioProviderError('INVALID_IMAGE_SIZE', '当前接口不支持指定的精灵表尺寸。')
    deadline = time.monotonic() + GEN_TIMEOUT
    auth_headers = {'Accept': 'application/json'}
    if api_key:
        auth_headers['Authorization'] = f'Bearer {api_key}'

    if on_progress:
        on_progress(f'正在调用模型 {model}（{api_mode}）生成动作精灵表…')

    if api_mode == 'edits':
        with Image.open(image_path) as im:
            rgba = im.convert('RGBA')
            if max(rgba.size) > 1024:
                rgba.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            rgba.save(buf, format='PNG')
            png_bytes = buf.getvalue()
        ctype, body = _build_multipart(
            [('model', model), ('prompt', prompt), ('n', '1'), ('size', image_size)],
            ('image', 'character.png', 'image/png', png_bytes),
        )
        headers = {**auth_headers, 'Content-Type': ctype}
        status, resp_ct, raw = _http_request(base_url, 'POST', '/images/edits', headers, body, cancelled, deadline, proxy_url=proxy_url)
    elif api_mode == 'chat_image':
        img_url = _image_to_data_url(image_path, max_side=768, fmt='PNG')
        payload = json.dumps({
            'model': model,
            'messages': [{
                'role': 'user',
                'content': [
                    {'type': 'text', 'text': prompt},
                    {'type': 'image_url', 'image_url': {'url': img_url}},
                ],
            }],
        }).encode('utf-8')
        headers = {**auth_headers, 'Content-Type': 'application/json'}
        status, resp_ct, raw = _http_request(base_url, 'POST', '/chat/completions', headers, payload, cancelled, deadline, proxy_url=proxy_url)
    else:
        payload = json.dumps({
            'model': model,
            'prompt': prompt,
            'n': 1,
            'size': image_size,
        }).encode('utf-8')
        headers = {**auth_headers, 'Content-Type': 'application/json'}
        status, resp_ct, raw = _http_request(base_url, 'POST', '/images/generations', headers, payload, cancelled, deadline, proxy_url=proxy_url)

    if status != 200:
        err_detail = ''
        try:
            err_obj = json.loads(raw.decode('utf-8', 'replace'))
            err_detail = str((err_obj.get('error') or {}).get('message') or err_obj.get('message') or '')[:180]
        except Exception:
            pass
        raise StudioProviderError(
            'IMAGE_API_HTTP',
            f'生图接口返回 HTTP {status}{("：" + err_detail) if err_detail else "，请检查模型 ID、额度或切换接口模式。"}',
        )

    if resp_ct.lower().startswith('image/'):
        img_bytes = raw
    else:
        parsed = json.loads(raw.decode('utf-8', 'replace'))
        img_bytes = _extract_image_bytes_from_json(parsed, cancelled, deadline, proxy_url=proxy_url)

    try:
        with Image.open(io.BytesIO(img_bytes)) as im:
            return im.convert('RGBA')
    except Exception:
        raise StudioProviderError('IMAGE_DECODE', '模型返回的图像文件无法解码，请更换模型重试。') from None


def generate_free_video(
    *,
    preset_id: str,
    base_url: str,
    api_key: str,
    model: str,
    image_path: Path,
    prompt: str,
    out_video_path: Path,
    cancelled: threading.Event,
    on_progress=None,
) -> Path:
    """Generate a real reference MP4 video via Zhipu cogvideox-flash (free) or SiliconFlow Wan2.1-I2V."""
    deadline = time.monotonic() + 240
    headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    }
    img_data_url = _image_to_data_url(image_path, max_side=768, fmt='JPEG')

    if preset_id == 'zhipu':
        if on_progress:
            on_progress(f'正在向智谱提交免费图生视频任务（{model}）…')
        body = json.dumps({
            'model': model,
            'prompt': prompt,
            'image_url': img_data_url,
            'quality': 'speed',
            'with_audio': False,
        }).encode('utf-8')
        status, _, raw = _http_request(base_url, 'POST', '/videos/generations', headers, body, cancelled, deadline, max_bytes=2 * 1024 * 1024)
        if status != 200:
            msg = raw.decode('utf-8', 'replace')[:180]
            raise StudioProviderError('VIDEO_SUBMIT_FAILED', f'智谱图生视频提交失败（HTTP {status}）：{msg}')
        resp = json.loads(raw.decode('utf-8', 'replace'))
        task_id = str(resp.get('id') or '').strip()
        if not task_id:
            raise StudioProviderError('VIDEO_SUBMIT_FAILED', '智谱未返回异步任务 ID。')

        video_url = ''
        for attempt in range(1, 75):
            _check_active(cancelled, deadline, action='等待视频生成')
            if on_progress:
                on_progress(f'智谱 {model} 正在渲染参考视频（第 {attempt} 次查询）…')
            time.sleep(3.0)
            _check_active(cancelled, deadline, action='等待视频生成')
            st, _, poll_raw = _http_request(base_url, 'GET', f'/async-result/{task_id}', headers, None, cancelled, deadline, max_bytes=2 * 1024 * 1024)
            if st != 200:
                continue
            poll = json.loads(poll_raw.decode('utf-8', 'replace'))
            tstatus = str(poll.get('task_status') or '').upper()
            if tstatus == 'SUCCESS':
                results = poll.get('video_result') or []
                if isinstance(results, list) and results and isinstance(results[0], dict):
                    video_url = str(results[0].get('url') or '')
                break
            if tstatus == 'FAIL':
                raise StudioProviderError('VIDEO_GEN_FAILED', '智谱视频生成任务失败，请调整动作描述后重试。')
        if not video_url:
            raise StudioProviderError('VIDEO_TIMEOUT', '等待智谱视频渲染超时或未返回视频地址。')
    elif preset_id == 'siliconflow':
        if on_progress:
            on_progress(f'正在向硅基流动提交图生视频任务（{model}）…')
        body = json.dumps({
            'model': model,
            'prompt': prompt,
            'image': img_data_url,
            'image_size': '1280x720',
        }).encode('utf-8')
        status, _, raw = _http_request(base_url, 'POST', '/video/submit', headers, body, cancelled, deadline, max_bytes=2 * 1024 * 1024)
        if status != 200:
            msg = raw.decode('utf-8', 'replace')[:180]
            raise StudioProviderError('VIDEO_SUBMIT_FAILED', f'硅基流动图生视频提交失败（HTTP {status}）：{msg}')
        resp = json.loads(raw.decode('utf-8', 'replace'))
        req_id = str(resp.get('requestId') or '').strip()
        if not req_id:
            raise StudioProviderError('VIDEO_SUBMIT_FAILED', '硅基流动未返回 requestId。')

        video_url = ''
        for attempt in range(1, 75):
            _check_active(cancelled, deadline, action='等待视频生成')
            if on_progress:
                on_progress(f'硅基流动 {model} 正在渲染参考视频（第 {attempt} 次查询）…')
            time.sleep(3.0)
            _check_active(cancelled, deadline, action='等待视频生成')
            st, _, poll_raw = _http_request(
                base_url, 'POST', '/video/status', headers,
                json.dumps({'requestId': req_id}).encode('utf-8'),
                cancelled, deadline, max_bytes=2 * 1024 * 1024,
            )
            if st != 200:
                continue
            poll = json.loads(poll_raw.decode('utf-8', 'replace'))
            pstatus = str(poll.get('status') or '')
            if pstatus == 'Succeed':
                vids = ((poll.get('results') or {}).get('videos') or [])
                if isinstance(vids, list) and vids and isinstance(vids[0], dict):
                    video_url = str(vids[0].get('url') or '')
                break
            if pstatus == 'Failed':
                raise StudioProviderError('VIDEO_GEN_FAILED', str(poll.get('reason') or '视频生成失败。'))
        if not video_url:
            raise StudioProviderError('VIDEO_TIMEOUT', '等待硅基流动视频渲染超时或未返回视频地址。')
    else:
        raise StudioProviderError('VIDEO_UNSUPPORTED', '当前渠道未声明图生视频接口，请选用智谱 cogvideox-flash、硅基流动 Wan2.1，或使用精灵表生图模式。')

    if on_progress:
        on_progress('正在下载生成的参考视频并准备转透明桌宠…')
    video_bytes = _download_media_url(video_url, cancelled, deadline, max_bytes=MAX_VIDEO_WIRE)
    out_video_path.parent.mkdir(parents=True, exist_ok=True)
    out_video_path.write_bytes(video_bytes)
    return out_video_path
