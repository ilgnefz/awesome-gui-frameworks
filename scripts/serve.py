#!/usr/bin/env python3
"""本地预览服务：静态文件 + 自动重建。

改完 data/languages/*.json 或换了图标之后不用记得跑 build_data.py——这个服务在
返回 data/frameworks.json 之前会看一眼源文件有没有更新，更新过就先重建再返回。

    python scripts/serve.py              # 默认 http://127.0.0.1:8000
    python scripts/serve.py --port 8080
    python scripts/serve.py --no-build   # 只想当普通静态服务器用

只监听 127.0.0.1，不对外网开放。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
BUILD = ROOT / "scripts" / "build_data.py"
OUTPUT = DATA_DIR / "frameworks.json"
ICON_DIR = ROOT / "assets" / "icons"

_lock = threading.Lock()


def source_stamp() -> float:
    """所有会影响生成物的文件里最新的修改时间。"""
    newest = 0.0
    folders = ((DATA_DIR / "languages", "*.json"), (DATA_DIR, "*.json"), (ICON_DIR, "*"))
    for folder, pattern in folders:
        if not folder.is_dir():
            continue
        for path in folder.glob(pattern):
            if path.is_file() and path != OUTPUT:
                newest = max(newest, path.stat().st_mtime)
    return newest


def needs_rebuild() -> bool:
    if not OUTPUT.is_file():
        return True
    return source_stamp() > OUTPUT.stat().st_mtime


def rebuild(verbose: bool = True) -> tuple[bool, str]:
    with _lock:
        if not needs_rebuild():          # 等锁的时候别人可能已经建好了
            return True, ""
        if verbose:
            print("[build] 正在检查源文件并重建数据……", flush=True)
        started = time.perf_counter()
        proc = subprocess.run([sys.executable, str(BUILD)], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
        if verbose:
            print(f"[build] 重建完成，用时 {time.perf_counter() - started:.1f}s", flush=True)
        return proc.returncode == 0, (proc.stdout + proc.stderr).strip()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self) -> None:
        # 本地预览要的是「改完刷新就变」，别让浏览器自作主张缓存
        self.send_header("Cache-Control", "no-store, must-revalidate")
        super().end_headers()

    def do_GET(self) -> None:
        # 任何页面资源都可能触发重建：改完 JSON 或换了图标，直接刷新页面即可
        ok, log = rebuild()
        if log:
            print(("[build] " + log.splitlines()[0]) if ok else ("[build] 失败：\n" + log), flush=True)
        super().do_GET()


def main() -> int:
    parser = argparse.ArgumentParser(description="本地预览 + 自动重建")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--no-build", action="store_true", help="不自动重建，只当静态服务器")
    args = parser.parse_args()

    if not args.no_build:
        ok, log = rebuild()
        if log:
            print(("[build] " + log.splitlines()[0]) if ok else ("[build] 失败：\n" + log), flush=True)
        if not ok:
            print("[build] 源文件有问题，页面会显示加载失败。修好 data/languages/*.json 后刷新即可。", flush=True)

    try:
        server = ThreadingHTTPServer((args.bind, args.port), Handler)
    except OSError as exc:
        print(f"[serve] 端口 {args.port} 用不了（{exc}）。换一个端口试试：python scripts/serve.py --port 8080",
              flush=True)
        return 1
    print(f"服务 http://{args.bind}:{args.port}/  （Ctrl+C 停止）", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
