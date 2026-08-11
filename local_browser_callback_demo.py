#!/usr/bin/env python3
"""本机浏览器登录回调（loopback redirect）最小可运行示例。

适用场景
    CLI / 桌面工具需要“打开系统浏览器完成登录，再把凭证收回本机进程”，
    又不想部署公网回调服务。

核心思路
    1. 在 127.0.0.1 随机端口启动临时 HTTP 服务
    2. 打开浏览器，登录成功后由浏览器 302/跳转到本机 callback
    3. 回调 Handler 解析 query，写入共享结果，并用 threading.Event 唤醒主线程
    4. finally 中 shutdown + server_close，确保端口与线程被释放

运行
    python3 local_browser_callback_demo.py
    python3 local_browser_callback_demo.py --timeout-sec 60

说明
    本脚本完全自包含：用本机临时服务同时提供“假登录页”和“回调页”，
    不依赖任何外部 OAuth / auth-proxy。接入真实登录时，只需把
    build_demo_login_url 换成远端登录地址（见 build_external_login_url），
    并保留 callback 参数即可。
"""

from __future__ import annotations

import argparse
import secrets
import threading
import webbrowser
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, quote, urlencode, urlsplit


@dataclass(frozen=True)
class CallbackPayload:
    """浏览器回调带回的参数。"""

    token: str
    user_name: str
    callback_url: str
    login_url: str


class LocalCallbackReceiver:
    """启动本机临时 HTTP，接收浏览器登录回调。"""

    def __init__(self, *, host: str = "127.0.0.1", port: int = 0) -> None:
        """初始化接收器。

        Args:
            host: 监听地址，默认仅本机 loopback。
            port: 端口；0 表示由操作系统分配空闲端口。
        """
        self.host = host
        self.port = port

    def wait_for_callback(
        self,
        *,
        login_url_factory: Callable[[str], str],
        timeout_sec: int = 300,
        opener: Callable[[str], Any] | None = None,
    ) -> CallbackPayload:
        """打开登录页并阻塞等待浏览器回调。

        Args:
            login_url_factory: 接收 callback_url，返回最终要打开的登录 URL。
            timeout_sec: 等待回调超时秒数。
            opener: 打开浏览器的可调用对象；默认 webbrowser.open，便于测试注入。

        Returns:
            回调中解析到的 token 等信息。

        Raises:
            RuntimeError: 服务启动失败或等待超时。
        """
        event = threading.Event()
        result: dict[str, str] = {}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                # 静默访问日志，避免干扰 CLI 输出
                return

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlsplit(self.path)
                path = parsed.path.rstrip("/") or "/"
                params = parse_qs(parsed.query)

                # 1) 假登录页：演示“登录成功后跳回 callback”
                if path == "/login":
                    callback = (params.get("callback") or [""])[0]
                    user_name = (params.get("user") or ["demo-user"])[0]
                    self._write_login_page(callback_url=callback, user_name=user_name)
                    return

                # 2) 回调页：解析 token，通知主线程
                if path == "/callback":
                    token = (params.get("token") or [""])[0].strip()
                    user_name = (
                        params.get("userName")
                        or params.get("user_name")
                        or [""]
                    )[0].strip()
                    if token:
                        result["token"] = token
                        result["user_name"] = user_name
                        event.set()
                        self._write_html("已收到登录回调，可以关闭此页面。")
                        return
                    self._write_html("本地回调服务已启动，请继续完成浏览器登录。")
                    return

                self.send_error(404, "Not Found")

            def _write_login_page(self, *, callback_url: str, user_name: str) -> None:
                """渲染一个最小登录页；点击后带着 token 跳到 callback。"""
                if not callback_url:
                    self._write_html("缺少 callback 参数。")
                    return

                # 模拟登录成功后由“认证方”签发的一次性中间票
                demo_token = secrets.token_urlsafe(16)
                query = urlencode({"token": demo_token, "userName": user_name})
                # callback 可能已是完整 URL
                joiner = "&" if "?" in callback_url else "?"
                redirect_to = f"{callback_url}{joiner}{query}"

                body = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <title>Demo Login</title>
  <style>
    body {{ font-family: system-ui, sans-serif; max-width: 420px; margin: 48px auto; }}
    button {{ padding: 10px 16px; font-size: 14px; cursor: pointer; }}
    code {{ background: #f4f4f4; padding: 2px 6px; }}
  </style>
</head>
<body>
  <h2>Demo 登录页</h2>
  <p>这是自包含演示。点击按钮将跳回本机 callback，并附带一次性 token。</p>
  <p>用户：<code>{_html_escape(user_name)}</code></p>
  <p><a href="{_html_escape(redirect_to)}"><button type="button">模拟登录成功</button></a></p>
</body>
</html>"""
                self._write_bytes(body.encode("utf-8"), content_type="text/html; charset=utf-8")

            def _write_html(self, message: str) -> None:
                body = (
                    "<html><head><meta charset='utf-8'></head>"
                    f"<body><h3>{_html_escape(message)}</h3></body></html>"
                ).encode("utf-8")
                self._write_bytes(body, content_type="text/html; charset=utf-8")

            def _write_bytes(self, body: bytes, *, content_type: str) -> None:
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        try:
            server = ThreadingHTTPServer((self.host, self.port), Handler)
        except OSError as exc:
            raise RuntimeError(f"本地回调服务启动失败: {exc}") from exc

        actual_host, actual_port = server.server_address[:2]
        callback_url = f"http://{actual_host}:{actual_port}/callback"
        login_url = login_url_factory(callback_url)

        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            (opener or webbrowser.open)(login_url)
            if not event.wait(timeout=max(timeout_sec, 0)):
                raise RuntimeError(
                    "等待浏览器回调超时；请确认登录页会跳转到 127.0.0.1 的 callback 地址"
                )
            return CallbackPayload(
                token=result["token"],
                user_name=result.get("user_name", ""),
                callback_url=callback_url,
                login_url=login_url,
            )
        finally:
            # 成功 / 超时 / 异常都会走到这里，避免端口与线程泄漏
            server.shutdown()
            server.server_close()


def build_demo_login_url(callback_url: str) -> str:
    """构造自包含演示用的登录 URL（本机假登录页）。

    接入真实 OAuth / auth-proxy 时，改成类似：

        return (
            "https://auth.example.com/login"
            f"?callback={quote(callback_url, safe='')}"
        )
    """
    # 从 callback 反推同源的 /login，保证演示可离线运行
    parts = urlsplit(callback_url)
    base = f"{parts.scheme}://{parts.netloc}"
    query = urlencode({"callback": callback_url, "user": "demo-user"})
    return f"{base}/login?{query}"


def build_external_login_url(auth_base: str, callback_url: str) -> str:
    """构造指向外部登录服务的 URL（收藏模板用）。

    Args:
        auth_base: 外部登录入口，如 https://auth.example.com/login
        callback_url: 本机临时 callback，如 http://127.0.0.1:54321/callback
    """
    return f"{auth_base}?callback={quote(callback_url, safe='')}"


def _html_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="本机浏览器登录回调演示")
    parser.add_argument(
        "--timeout-sec",
        type=int,
        default=120,
        help="等待浏览器回调的超时时间（秒）",
    )
    args = parser.parse_args()

    print("启动本机临时回调服务，并打开浏览器…")
    receiver = LocalCallbackReceiver()
    payload = receiver.wait_for_callback(
        login_url_factory=build_demo_login_url,
        timeout_sec=args.timeout_sec,
    )

    print("回调成功（临时 HTTP 服务已关闭）")
    print(f"  login_url   : {payload.login_url}")
    print(f"  callback_url: {payload.callback_url}")
    print(f"  user_name   : {payload.user_name}")
    print(f"  token       : {payload.token}")
    print()
    print("下一步（真实场景）通常是：用该中间 token 调服务端换取最终 access_token，")
    print("而不是把 URL 上的 token 直接当作长期 API 凭证。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
