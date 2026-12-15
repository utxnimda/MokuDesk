"""Authoritative service layer for the DeepSeek Harness MokuDesk hostApi 2 plugin."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
import webbrowser

from .config import ConfigError, ConfigStore, DshConfig, redact_external_url, validate_config_data
from .desktop_control import read_desktop_state
from .mcp_bridge import McpToolBridge
from .probe import probe_environment
from .proxy import ReverseProxyServer
from .supervisor import DshSupervisor


class DataLock:
    """Single-instance file lock scoped to OPENDESK_MODULE_DATA_DIR."""

    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.file = (directory / ".instance.lock").open("a+b")
        try:
            self.file.seek(0, 2)
            if not self.file.tell():
                self.file.write(b"0")
                self.file.flush()
            self.file.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.file.close()
            raise RuntimeError("DATA_BUSY: DeepSeek Harness 数据目录正被另一个实例使用。") from error

    def close(self) -> None:
        if self.file.closed:
            return
        self.file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        finally:
            self.file.close()


class DshService:
    """Coordinates config, environment probing, local reverse proxy, and process supervision."""

    def __init__(self, data_dir: Path, *, version: str = "0.1.0", desktop: bool = False):
        self.data_dir = Path(data_dir)
        if not self.data_dir.is_absolute():
            raise ValueError("Host must provide an absolute module data directory.")
        self.version = version
        self._lock = threading.RLock()
        self._desktop = desktop
        self._delegated = False
        self._handoff_pending = False
        self._handoff_was_running = False
        self._closed = False
        try:
            self._data_lock: DataLock | None = DataLock(self.data_dir)
        except RuntimeError:
            if desktop or read_desktop_state(self.data_dir) is None:
                raise
            self._data_lock = None
            self._delegated = True
        self.config_store = ConfigStore(self.data_dir)
        self.proxy = ReverseProxyServer(
            log_callback=self._on_proxy_log,
            theme_update_handler=self._handle_standalone_theme_update if desktop else None,
            theme_context_provider=self._theme_context_snapshot,
        )
        self.mcp = McpToolBridge(version=version)
        self.supervisor = DshSupervisor(
            self.data_dir,
            self.proxy,
            mcp_info_provider=None if desktop else lambda: (self.mcp.url, self.mcp.token),
        )
        self._config: DshConfig = DshConfig()
        self._config_error: str | None = None
        self._last_probe = None
        self._auto_start_attempted = False
        self._host_palette: str = "ocean"
        self._host_frosted: bool = False
        self._load_host_theme_cache()
        self._load_initial_config()

    def _host_theme_cache_path(self) -> Path:
        return self.data_dir / ".host-theme.json"

    def _load_host_theme_cache(self) -> None:
        path = self._host_theme_cache_path()
        if not path.exists():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                pal = raw.get("palette")
                if pal in ("ocean", "sakura", "light", "dusk", "dark"):
                    self._host_palette = pal
                if isinstance(raw.get("frosted"), bool):
                    self._host_frosted = raw["frosted"]
        except (OSError, json.JSONDecodeError):
            pass

    def _save_host_theme_cache(self, palette: str, frosted: bool) -> None:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            payload = json.dumps({"palette": palette, "frosted": frosted}, ensure_ascii=False) + "\n"
            fd, tmp_name = tempfile.mkstemp(prefix=".host-theme-", suffix=".tmp", dir=str(self.data_dir))
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(payload)
                    handle.flush()
                os.replace(tmp_name, self._host_theme_cache_path())
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
        except OSError:
            pass

    def _theme_context_snapshot(self) -> dict:
        with self._lock:
            return {
                "standalone": self._desktop,
                "themeMode": self._config.themeMode,
                "independentTheme": self._config.independentTheme,
                "independentFrosted": self._config.independentFrosted,
                "hostPalette": self._host_palette,
                "hostFrosted": self._host_frosted,
            }

    def _handle_standalone_theme_update(self, payload: dict) -> dict:
        allowed = {"themeMode", "independentTheme", "independentFrosted"}
        patch = {k: payload[k] for k in allowed if k in payload}
        if not patch:
            raise ConfigError("INVALID_CONFIG", "未提供有效的风格字段。")
        self.configure(patch)
        palette, frosted, transparent_host = self.proxy.current_theme()
        return {
            "palette": palette,
            "frosted": frosted,
            "transparentHost": transparent_host,
            **self._theme_context_snapshot(),
        }

    def _sync_proxy_theme(self) -> tuple[str, bool, bool]:
        with self._lock:
            config = self._config
            host_palette = self._host_palette
            host_frosted = self._host_frosted
        if config.themeMode == "host":
            # In standalone window mode there is no parent WebGL2 canvas; keep the
            # last synced MokuDesk palette/frosted look with built-in ambient gradient.
            return self.proxy.set_theme(host_palette, host_frosted, not self._desktop)
        transparent_host = (not self._desktop) and (config.independentTheme == host_palette)
        return self.proxy.set_theme(config.independentTheme, config.independentFrosted, transparent_host)

    def sync_host_theme(self, palette: str, frosted: bool = False) -> dict:
        clean_palette = palette if palette in ("ocean", "sakura", "light", "dusk", "dark") else "ocean"
        clean_frosted = bool(frosted)
        with self._lock:
            self._host_palette = clean_palette
            self._host_frosted = clean_frosted
        self._save_host_theme_cache(clean_palette, clean_frosted)
        applied_palette, applied_frosted, applied_transparent = self._sync_proxy_theme()
        return {
            "palette": applied_palette,
            "frosted": applied_frosted,
            "transparentHost": applied_transparent,
        }

    def _on_proxy_log(self, message: str) -> None:
        self.supervisor.append_log("proxy", message)

    def _load_initial_config(self) -> None:
        try:
            self._config = self.config_store.load()
            self._config_error = None
        except ConfigError as error:
            # Never overwrite a corrupted or future-version config file.
            self._config = DshConfig()
            self._config_error = error.message
            self.supervisor.append_log("system", f"配置加载失败：{error.message}")
        self._sync_proxy_theme()

    def start_webapp(self) -> str:
        """Called by MokuDesk host's module.webapp control RPC; binds proxy & MCP immediately (<1s)."""
        if not self._desktop:
            self.mcp.start()
        url = self.proxy.start()
        self.refresh_probe()
        self._maybe_auto_start()
        return url

    def _maybe_auto_start(self) -> None:
        with self._lock:
            if self._delegated or self._auto_start_attempted or self._config_error or not self._config.autoStart:
                return
            self._auto_start_attempted = True
            config = self._config
            probe = self._last_probe
        if config.launchMode == "managed":
            if probe and probe.dsh.available:
                try:
                    self.supervisor.start(config, probe=probe)
                except Exception as error:
                    self.supervisor.append_log("system", f"自动启动失败：{error}")
            else:
                self.proxy.set_status_message("未检测到 DeepSeek Harness (dsh)，请在控制面板安装或配置路径。")
        elif config.launchMode == "external" and config.externalUrl:
            try:
                self.supervisor.start(config, probe=probe)
            except Exception as error:
                self.supervisor.append_log("system", f"自动连接外部实例失败：{error}")

    def refresh_probe(self) -> dict:
        with self._lock:
            config = self._config
        result = probe_environment(
            self.data_dir,
            dsh_source=config.dshSource,
            custom_dsh_path=config.customDshPath,
            node_path=config.nodePath,
            source_launch_mode=config.sourceLaunchMode,
        )
        with self._lock:
            self._last_probe = result
        return result.to_dict()

    def status(self) -> dict:
        with self._lock:
            config = self._config
            config_error = self._config_error
            probe = self._last_probe
        if probe is None:
            probe_dict = self.refresh_probe()
        else:
            probe_dict = probe.to_dict()
        public_config = config.to_public_dict()
        # Never echo raw launch token in routine status polling.
        public_config["externalUrlRedacted"] = redact_external_url(config.externalUrl)
        public_config["hasExternalToken"] = "token=" in config.externalUrl.lower()
        public_config["externalUrl"] = redact_external_url(config.externalUrl)
        standalone = self.standalone_status() if self._delegated else {"running": False, "ready": False}
        return {
            "version": self.version,
            "dataDir": str(self.data_dir),
            "config": public_config,
            "configError": config_error,
            "probe": probe_dict,
            "runtime": self.supervisor.snapshot(),
            "mcp": self.mcp.snapshot(include_token=False),
            "standalone": {**standalone, "delegated": self._delegated, "pending": self._handoff_pending},
        }

    def _require_owner(self) -> None:
        if self._closed:
            raise RuntimeError("SHUTTING_DOWN: 模块正在关闭。")
        if self._data_lock is None:
            raise RuntimeError("STANDALONE_RUNNING: 请先关闭 DSH 独立窗口，再点击「返回 MokuDesk」。")

    def _claim_owner(self) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("SHUTTING_DOWN: 模块正在关闭。")
            if self._handoff_pending:
                raise RuntimeError("STANDALONE_STARTING: 独立窗口正在接管，请等待启动完成。")
            if self._data_lock is None:
                self._data_lock = DataLock(self.data_dir)
                self._delegated = False
                self._load_initial_config()

    def prepare_standalone(self) -> dict:
        with self._lock:
            if self._closed:
                raise RuntimeError("SHUTTING_DOWN: 模块正在关闭。")
            existing = read_desktop_state(self.data_dir, activate=True) if self._delegated else None
            if existing is not None:
                return {"ready": True, "existing": True}
            if self._handoff_pending:
                raise RuntimeError("STANDALONE_STARTING: 上一次独立启动尚未确认，请稍后重试。")
            self._claim_owner()
            self._require_owner()
            if self._config_error:
                raise ConfigError("CONFIG_CORRUPTED", self._config_error)
            snapshot = self.supervisor.snapshot()
            if snapshot["install"]["state"] == "running" or snapshot["sourceTask"]["state"] == "running":
                raise RuntimeError("DSH_BUSY: 请等待安装或源码任务结束后，再独立运行。")
            self._handoff_was_running = snapshot["state"] in ("running", "starting")
            stopped = self.supervisor.stop(wait=True)
            if stopped["state"] == "stopping":
                raise RuntimeError("DSH_STOPPING: 托管实例尚未退出，未交出数据目录。")
            self.mcp.sync_tools([], host_meta_enabled=False)
            self._handoff_pending = True
            self._delegated = True
            self._data_lock.close()
            self._data_lock = None
            self.supervisor.append_log("system", "已停止托管实例并交出数据目录，等待 DSH 独立窗口接管。")
            return {"ready": True, "existing": False}

    def standalone_status(self) -> dict:
        state = read_desktop_state(self.data_dir)
        if state is not None:
            self._handoff_pending = False
            return state
        return {"running": False, "ready": False}

    def cancel_standalone(self) -> dict:
        with self._lock:
            if read_desktop_state(self.data_dir) is not None:
                raise RuntimeError("STANDALONE_RUNNING: 独立实例已经接管，保留其运行状态。")
            self._handoff_pending = False
            self._claim_owner()
            restart = self._handoff_was_running
            self._handoff_was_running = False
        return self.start_dsh() if restart else self.status()

    def configure(self, params: dict) -> dict:
        with self._lock:
            self._require_owner()
            if self._config_error:
                raise ConfigError(
                    "CONFIG_LOCKED",
                    f"现有配置文件异常且受保护，请修复或备份移走后重试：{self._config_error}",
                )
            merged = self._config.to_public_dict()
            # If user didn't touch a redacted external URL, keep existing real URL intact.
            if (
                isinstance(params, dict)
                and "externalUrl" in params
                and params["externalUrl"] == redact_external_url(self._config.externalUrl)
            ):
                params = {**params, "externalUrl": self._config.externalUrl}
            if not isinstance(params, dict):
                raise ConfigError("INVALID_CONFIG", "配置参数必须是对象。")
            merged.update(params)
            merged["schemaVersion"] = 1
            validated = validate_config_data(merged)
            saved = self.config_store.save(validated)
            self._config = saved
        self._sync_proxy_theme()
        self.refresh_probe()
        return self.status()

    def start_dsh(self) -> dict:
        self._claim_owner()
        with self._lock:
            if self._config_error:
                raise ConfigError("CONFIG_CORRUPTED", self._config_error)
            config = self._config
        probe = probe_environment(
            self.data_dir,
            dsh_source=config.dshSource,
            custom_dsh_path=config.customDshPath,
            node_path=config.nodePath,
            source_launch_mode=config.sourceLaunchMode,
        )
        with self._lock:
            self._last_probe = probe
        self.supervisor.start(config, probe=probe)
        return self.status()

    def stop_dsh(self) -> dict:
        self._require_owner()
        self.supervisor.stop(wait=True)
        return self.status()

    def restart_dsh(self) -> dict:
        self._require_owner()
        self.supervisor.stop(wait=True)
        return self.start_dsh()

    def install_cli(self) -> dict:
        self._require_owner()
        with self._lock:
            config = self._config
        self.supervisor.start_install(config)
        return self.status()

    def cancel_install(self) -> dict:
        self._require_owner()
        self.supervisor.cancel_install()
        return self.status()

    def source_install(self) -> dict:
        self._require_owner()
        with self._lock:
            config = self._config
        self.supervisor.start_source_task(config, "install", on_succeeded=self.refresh_probe)
        return self.status()

    def source_build(self, *, restart_after: bool = False) -> dict:
        self._require_owner()
        with self._lock:
            config = self._config

        def after_build() -> None:
            self.refresh_probe()
            if restart_after:
                self.restart_dsh()

        self.supervisor.start_source_task(config, "build", on_succeeded=after_build)
        return self.status()

    def cancel_source_task(self) -> dict:
        self._require_owner()
        self.supervisor.cancel_source_task()
        return self.status()

    def logs(self, limit: int = 200) -> dict:
        return {"entries": self.supervisor.get_logs(limit=limit)}

    def open_external_browser(self) -> dict:
        origin = self.proxy.origin
        if not origin or not origin.startswith("http://127.0.0.1:"):
            raise RuntimeError("PROXY_NOT_READY: 代理服务尚未启动。")
        snap = self.supervisor.snapshot()
        if snap["state"] != "running":
            raise RuntimeError("DSH_NOT_RUNNING: DeepSeek Harness 尚未就绪。")
        webbrowser.open(f"{origin}/")
        return {"opened": True, "url": f"{origin}/"}

    def mcp_sync(self, tools: list, *, host_meta_enabled: bool | None = None) -> dict:
        self._require_owner()
        return self.mcp.sync_tools(tools, host_meta_enabled=host_meta_enabled)

    def mcp_poll(self) -> dict:
        return {"calls": self.mcp.poll_calls()}

    def mcp_respond(self, call_id: str, ok: bool, result: object = None, error: str = "") -> dict:
        return self.mcp.respond_call(call_id, ok, result=result, error=error)

    def prepare_shutdown(self) -> dict:
        self.mcp._fail_all_pending("MokuDesk 正在关闭。")
        return self.supervisor.prepare_shutdown()

    def close(self) -> None:
        self._closed = True
        try:
            self.mcp.close()
        finally:
            try:
                self.supervisor.close()
            finally:
                if self._data_lock is not None:
                    self._data_lock.close()
                    self._data_lock = None
