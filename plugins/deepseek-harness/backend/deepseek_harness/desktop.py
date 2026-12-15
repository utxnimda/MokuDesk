"""Independent desktop entry: owns its native window, data lock and DSH process tree."""
from __future__ import annotations

import html
import logging
import os
from pathlib import Path
import sys
import threading
import time

from .desktop_control import DesktopControl, read_desktop_state
from .service import DshService


_BOOT_PALETTES = {
    "ocean": ("#eaf4ff", "#0f172a"),
    "sakura": ("#fdfafa", "#252333"),
    "light": ("#f5f8fd", "#0f172a"),
    "dusk": ("#1e2536", "#f3f6fc"),
    "dark": ("#0b0e15", "#edf2fa"),
    "native": ("#101827", "#edf2fa"),
}


def _page(title: str, message: str, palette: str = "native") -> str:
    bg, fg = _BOOT_PALETTES.get(palette, _BOOT_PALETTES["native"])
    return ("<!doctype html><html lang='zh-CN'><meta charset='utf-8'><title>DSH</title>"
            "<style>body{font:16px system-ui;margin:12vh auto;max-width:680px;padding:32px;"
            f"background:{bg};color:{fg}}}p{{line-height:1.8;white-space:pre-wrap}}</style>"
            f"<h1>{html.escape(title)}</h1><p>{html.escape(message)}</p></html>")


def main(data_dir: Path, version: str) -> int:
    if not data_dir.is_absolute():
        raise ValueError("Independent desktop requires an absolute data directory.")
    if read_desktop_state(data_dir, activate=True) is not None:
        return 0
    # No MokuDesk SDK, host iframe or native JS API is exposed in this window.
    import webview

    service = DshService(data_dir, version=version, desktop=True)
    initial_palette, _frosted, _transparent = service.proxy.current_theme()
    window_bg, _fg = _BOOT_PALETTES.get(initial_palette, _BOOT_PALETTES["native"])
    closing = threading.Event()
    window = webview.create_window("DeepSeek Harness · 独立运行",
        html=_page("DeepSeek Harness", "正在启动独立应用…\n退出 MokuDesk 不会关闭此窗口。", initial_palette),
        width=1480, height=940, min_size=(920, 640), background_color=window_bg, text_select=True)

    def activate() -> None:
        if not closing.is_set():
            window.show()
            window.restore()

    control = DesktopControl(data_dir, service.supervisor.snapshot, activate)
    startup: threading.Thread | None = None

    def bootstrap() -> None:
        try:
            service.start_webapp()
            if service.supervisor.snapshot()["state"] == "idle":
                service.start_dsh()
            while not closing.wait(0.2):
                state = service.supervisor.snapshot()
                if state["state"] == "running":
                    window.load_url(service.proxy.origin + "/")
                    return
                if state["state"] in ("error", "exited", "idle"):
                    raise RuntimeError(state["error"] or "DSH 未能启动，请检查配置及运行环境。")
        except Exception as error:
            logging.error("DSH desktop startup failed; category=%s", type(error).__name__)
            if not closing.is_set():
                window.load_html(_page("DSH 启动失败", str(error) + "\n关闭独立窗口后，可回到 MokuDesk 的设置与日志检查配置。"))

    def started() -> None:
        nonlocal startup
        control.ready.set()
        startup = threading.Thread(target=bootstrap, name="dsh-desktop-start", daemon=True)
        startup.start()

    def on_closing(*_args) -> None:
        closing.set()
        control.ready.clear()

    window.events.closing += on_closing
    storage = data_dir / "desktop-webview"
    storage.mkdir(parents=True, exist_ok=True)
    try:
        control.start()
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.start(started, gui="edgechromium", debug=False, private_mode=False, storage_path=str(storage))
        return 0
    finally:
        closing.set()
        service.prepare_shutdown()
        if startup is not None:
            startup.join(timeout=5)
        # Keep discovery and the data lock until the owned DSH tree has stopped.
        try:
            service.close()
        finally:
            control.close()
