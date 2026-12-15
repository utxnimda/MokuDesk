"""Versioned, strictly validated configuration storage for the T3 Code plugin."""
from __future__ import annotations

from dataclasses import dataclass, asdict
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import parse_qsl, urlsplit

SCHEMA_VERSION = 1
MAX_PATH_LEN = 2048
MAX_TOKEN_LEN = 2048

LAUNCH_MODES = ("managed", "external")
T3_SOURCES = ("auto", "custom")
SOURCE_LAUNCH_MODES = ("built", "dev")
INSTALL_CHANNELS = ("stable", "nightly")
HOME_MODES = ("isolated", "system", "custom")
THEME_MODES = ("host", "independent")
INDEPENDENT_THEMES = ("native", "ocean", "sakura", "light", "dusk", "dark")

ALLOWED_KEYS = frozenset({
    "schemaVersion",
    "launchMode",
    "t3Source",
    "sourceLaunchMode",
    "customT3Path",
    "nodePath",
    "installChannel",
    "homeMode",
    "customHomeDir",
    "workspaceDir",
    "autoStart",
    "externalUrl",
    "themeMode",
    "independentTheme",
    "independentFrosted",
})


class ConfigError(ValueError):
    """Raised when configuration input or stored JSON violates the schema."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class T3Config:
    schemaVersion: int = SCHEMA_VERSION
    launchMode: str = "managed"
    t3Source: str = "auto"
    sourceLaunchMode: str = "built"
    customT3Path: str = ""
    nodePath: str = ""
    installChannel: str = "stable"
    homeMode: str = "isolated"
    customHomeDir: str = ""
    workspaceDir: str = ""
    autoStart: bool = True
    externalUrl: str = ""
    themeMode: str = "host"
    independentTheme: str = "native"
    independentFrosted: bool = False

    def to_public_dict(self) -> dict:
        return asdict(self)


def _check_string(value, field: str, limit: int = MAX_PATH_LEN) -> str:
    if not isinstance(value, str):
        raise ConfigError("INVALID_CONFIG", f"{field} 必须是字符串。")
    if len(value) > limit or "\0" in value or any(ord(ch) < 32 for ch in value):
        raise ConfigError("INVALID_CONFIG", f"{field} 包含非法字符或超出长度限制。")
    return value.strip()


def _check_optional_abs_path(value, field: str) -> str:
    text = _check_string(value, field)
    if not text:
        return ""
    if not Path(text).is_absolute():
        raise ConfigError("INVALID_CONFIG", f"{field} 必须填写绝对路径。")
    return text


def _extract_token_from_param_str(param_str: str) -> str:
    if not param_str:
        return ""
    for key, val in parse_qsl(param_str, keep_blank_values=True):
        if key.lower() == "token" and val:
            if len(val) > MAX_TOKEN_LEN or any(c.isspace() or ord(c) < 32 for c in val):
                raise ConfigError("INVALID_CONFIG", "外部地址中的 token 无效。")
            return val
    return ""


def _redact_param_str(param_str: str) -> str:
    if not param_str:
        return ""
    safe_pairs: list[str] = []
    for pair in param_str.split("&"):
        if "=" in pair:
            key, _val = pair.split("=", 1)
            if key.lower() == "token":
                safe_pairs.append(f"{key}=***")
                continue
        safe_pairs.append(pair)
    return "&".join(safe_pairs)


def validate_external_url(raw: str) -> tuple[str, int, str]:
    """Validate an external loopback T3 Code server or pairing URL.

    Returns (origin, port, pairing_token).
    """
    text = _check_string(raw, "externalUrl", 4096)
    if not text:
        raise ConfigError(
            "INVALID_CONFIG",
            "外部模式必须填写本地 T3 Code 服务或配对地址（如 http://127.0.0.1:3773/pair#token=...）。",
        )
    parsed = urlsplit(text)
    if parsed.scheme != "http" or parsed.username or parsed.password:
        raise ConfigError(
            "INVALID_CONFIG",
            "外部地址只允许无凭据的本机 http://127.0.0.1:<端口> 或 http://localhost:<端口>。",
        )
    host = (parsed.hostname or "").lower()
    if host not in ("127.0.0.1", "localhost"):
        raise ConfigError("INVALID_CONFIG", "外部地址只允许本机回环地址（127.0.0.1 或 localhost）。")
    port = parsed.port
    if not port or not (1 <= port <= 65535):
        raise ConfigError("INVALID_CONFIG", "外部地址必须包含有效端口（1-65535）。")

    token = _extract_token_from_param_str(parsed.fragment) or _extract_token_from_param_str(parsed.query)
    return (f"http://127.0.0.1:{port}", port, token)


def has_external_token(url: str) -> bool:
    if not url:
        return False
    parsed = urlsplit(url)
    for part in (parsed.fragment, parsed.query):
        for pair in part.split("&"):
            if pair.lower().startswith("token=") and len(pair) > 6:
                return True
    return False


def redact_external_url(url: str) -> str:
    """Return a display-safe version of an external URL without leaking its pairing token."""
    if not url:
        return ""
    parsed = urlsplit(url)
    base = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    query = _redact_param_str(parsed.query)
    frag = _redact_param_str(parsed.fragment)
    result = f"{base}?{query}" if query else base
    if frag:
        result = f"{result}#{frag}"
    return result


def validate_config_data(raw: dict) -> T3Config:
    if not isinstance(raw, dict):
        raise ConfigError("INVALID_CONFIG", "配置格式必须是 JSON 对象。")
    unknown = set(raw.keys()) - ALLOWED_KEYS
    if unknown:
        raise ConfigError("INVALID_CONFIG", f"配置包含未知字段：{', '.join(sorted(unknown))}。")

    schema_version = raw.get("schemaVersion", SCHEMA_VERSION)
    if type(schema_version) is not int or schema_version != SCHEMA_VERSION:
        raise ConfigError(
            "CONFIG_SCHEMA_UNSUPPORTED",
            f"不支持的配置版本 {schema_version!r}，已保留原配置文件。",
        )

    launch_mode = _check_string(raw.get("launchMode", "managed"), "launchMode", 32)
    if launch_mode not in LAUNCH_MODES:
        raise ConfigError("INVALID_CONFIG", f"launchMode 仅支持 {', '.join(LAUNCH_MODES)}。")

    t3_source = _check_string(raw.get("t3Source", "auto"), "t3Source", 32)
    if t3_source not in T3_SOURCES:
        raise ConfigError("INVALID_CONFIG", f"t3Source 仅支持 {', '.join(T3_SOURCES)}。")

    source_launch_mode = _check_string(raw.get("sourceLaunchMode", "built"), "sourceLaunchMode", 32) or "built"
    if source_launch_mode not in SOURCE_LAUNCH_MODES:
        raise ConfigError("INVALID_CONFIG", f"sourceLaunchMode 仅支持 {', '.join(SOURCE_LAUNCH_MODES)}。")

    custom_t3_path = _check_optional_abs_path(raw.get("customT3Path", ""), "customT3Path")
    node_path = _check_optional_abs_path(raw.get("nodePath", ""), "nodePath")

    install_channel = _check_string(raw.get("installChannel", "stable"), "installChannel", 32) or "stable"
    if install_channel not in INSTALL_CHANNELS:
        raise ConfigError("INVALID_CONFIG", f"installChannel 仅支持 {', '.join(INSTALL_CHANNELS)}。")

    home_mode = _check_string(raw.get("homeMode", "isolated"), "homeMode", 32)
    if home_mode not in HOME_MODES:
        raise ConfigError("INVALID_CONFIG", f"homeMode 仅支持 {', '.join(HOME_MODES)}。")

    custom_home_dir = _check_optional_abs_path(raw.get("customHomeDir", ""), "customHomeDir")
    workspace_dir = _check_optional_abs_path(raw.get("workspaceDir", ""), "workspaceDir")

    auto_start = raw.get("autoStart", True)
    if not isinstance(auto_start, bool):
        raise ConfigError("INVALID_CONFIG", "autoStart 必须是布尔值。")

    external_url = _check_string(raw.get("externalUrl", ""), "externalUrl", 4096)

    theme_mode = _check_string(raw.get("themeMode", "host"), "themeMode", 32) or "host"
    if theme_mode not in THEME_MODES:
        raise ConfigError("INVALID_CONFIG", f"themeMode 仅支持 {', '.join(THEME_MODES)}。")

    independent_theme = _check_string(raw.get("independentTheme", "native"), "independentTheme", 32) or "native"
    if independent_theme not in INDEPENDENT_THEMES:
        raise ConfigError("INVALID_CONFIG", f"independentTheme 仅支持 {', '.join(INDEPENDENT_THEMES)}。")

    independent_frosted = raw.get("independentFrosted", False)
    if not isinstance(independent_frosted, bool):
        raise ConfigError("INVALID_CONFIG", "independentFrosted 必须是布尔值。")

    if t3_source == "custom" and launch_mode == "managed" and not custom_t3_path:
        raise ConfigError("INVALID_CONFIG", "本地源码仓 / 自定义入口必须填写源码仓库根目录或 t3.exe 的绝对路径。")
    if home_mode == "custom" and launch_mode == "managed" and not custom_home_dir:
        raise ConfigError("INVALID_CONFIG", "自定义 T3CODE_HOME 模式必须填写绝对目录路径。")
    if launch_mode == "external":
        validate_external_url(external_url)

    return T3Config(
        schemaVersion=SCHEMA_VERSION,
        launchMode=launch_mode,
        t3Source=t3_source,
        sourceLaunchMode=source_launch_mode,
        customT3Path=custom_t3_path,
        nodePath=node_path,
        installChannel=install_channel,
        homeMode=home_mode,
        customHomeDir=custom_home_dir,
        workspaceDir=workspace_dir,
        autoStart=auto_start,
        externalUrl=external_url,
        themeMode=theme_mode,
        independentTheme=independent_theme,
        independentFrosted=independent_frosted,
    )


class ConfigStore:
    """Single-authoritative, atomic JSON config store. Never overwrites corrupt/future data."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "config.json"

    def load(self) -> T3Config:
        if not self.path.exists():
            return T3Config()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ConfigError(
                "CONFIG_CORRUPTED",
                f"配置文件损坏或无法读取（已保留原文件，不会覆盖）：{error}",
            ) from error
        return validate_config_data(raw)

    def save(self, config: T3Config) -> T3Config:
        validated = validate_config_data(config.to_public_dict())
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(validated.to_public_dict(), ensure_ascii=False, indent=2) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=str(self.data_dir))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return validated
