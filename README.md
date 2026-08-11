# local-browser-callback-demo

本机浏览器登录回调（**loopback redirect**）的最小可运行示例。

适用场景：CLI / 桌面工具需要「打开系统浏览器完成登录，再把凭证收回本机进程」，又不想部署公网回调服务。

## 它解决什么问题

很多登录发生在浏览器里（账号密码、SSO、OAuth）。CLI 进程本身没有页面，常见做法是：

1. 在本机 `127.0.0.1` 起一个**临时 HTTP 服务**
2. 打开系统默认浏览器，进入登录页，并把本机 callback 地址作为参数带上
3. 登录成功后，**浏览器**跳回 `http://127.0.0.1:<port>/callback?...`
4. CLI 从 query 中读出中间凭证，再按需向服务端换取最终 token
5. 关闭临时服务，释放端口

关键点：云端登录服务**不会主动连接**你的电脑；它只是返回 `Location: http://127.0.0.1:...`，由**本机浏览器**完成跳转。

```text
CLI                         浏览器                      登录服务
 │  起 127.0.0.1:port         │                           │
 │  open(login?callback=…) ─►│                           │
 │  event.wait()             │  用户登录 ───────────────►│
 │                           │◄── 302 到 127.0.0.1 ──────│
 │◄── GET /callback?token ───│                           │
 │  event.set() / 关服务      │                           │
```

## 快速开始

依赖：Python 3.10+（仅标准库，无第三方包）

```bash
git clone git@github.com:caozhaoliang/local-browser-callback-demo.git
cd local-browser-callback-demo

python3 local_browser_callback_demo.py
# 或指定超时
python3 local_browser_callback_demo.py --timeout-sec 120
```

运行后会：

1. 在本机随机端口启动临时 HTTP
2. 自动打开浏览器进入演示登录页
3. 点击「模拟登录成功」
4. 终端打印 `token` / `user_name`
5. 临时服务关闭

## 代码结构（单文件）

| 部分 | 作用 |
|------|------|
| `LocalCallbackReceiver` | 起服务、开浏览器、等回调、finally 清理 |
| `threading.Event` | HTTP 线程 `set()`，主线程 `wait()` |
| 共享 `result` 字典 | 只传业务数据；Event 只负责唤醒 |
| `/login` | 自包含假登录页（离线可跑） |
| `/callback` | 接收 `token`、`userName` |
| `build_demo_login_url` | 演示用：指向本机 `/login` |
| `build_external_login_url` | 模板：拼真实登录服务 URL |

## 核心代码骨架

```python
event = threading.Event()
result = {}

# HTTP 工作线程（浏览器回调时）
result["token"] = token
event.set()

# 主线程
server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
try:
    webbrowser.open(login_url)
    if not event.wait(timeout=timeout_sec):
        raise RuntimeError("timeout")
    return result["token"]
finally:
    server.shutdown()
    server.server_close()
```

## 接入真实登录服务

把 `login_url_factory` 换成外部地址即可，例如：

```python
from local_browser_callback_demo import (
    LocalCallbackReceiver,
    build_external_login_url,
)

AUTH_LOGIN = "https://auth.example.com/login"

receiver = LocalCallbackReceiver()
payload = receiver.wait_for_callback(
    login_url_factory=lambda cb: build_external_login_url(AUTH_LOGIN, cb),
    timeout_sec=300,
)

# payload.token 通常是一次性中间票，应再调服务端换最终 access_token
print(payload.token, payload.user_name)
```

真实 OAuth / 企业登录一般还需要：

- 预注册 / 允许 `http://127.0.0.1` 作为 redirect（或对方支持的 callback 白名单）
- 使用 `state`、PKCE 等防 CSRF / 拦截
- **不要把 URL 上的中间 token 当作长期 API 凭证**；应再换取最终 token 并安全存储

## 生命周期与资源

| 时机 | 行为 |
|------|------|
| 成功回调 | `finally` 中 `shutdown` + `server_close` |
| 超时 | 同上 |
| 异常 | 同上 |
| 进程被强杀 | OS 回收端口与内存 |

临时服务**不是**常驻后台；一次运行对应一次「启动 → 等待 → 关闭」。

## 安全提示

1. 仅监听 `127.0.0.1`，避免把回调暴露到局域网
2. 回调里的 token 视为短时、一次性凭证
3. 生产环境建议增加 `state` 校验，防止恶意页面伪造回调
4. 正式凭证应通过 HTTPS 服务端接口换取，并注意文件权限（如 `0600`）

## 与公网 callback 的区别

| | 本机 loopback（本仓库） | 公网域名 callback |
|--|------------------------|-------------------|
| 谁接回调 | 本机临时 HTTP | 你部署的 Web 服务 |
| 是否要公网入口 | 否 | 是 |
| 典型场景 | CLI、桌面工具 | Web 应用 |
| 是否「改个 URL 就变成 OAuth」 | 否；OAuth 还需 client、scope、换票等 | 否；还需预注册 redirect_uri 等 |

## License

MIT
