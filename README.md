# TCP Socket 多人聊天室

按《计算机网络实验课程设计_2026Fall.docx》实现的 C/S 桌面聊天室。使用 Python 标准库 `socket`、`threading`、`sqlite3`、`tkinter`，终端日志使用 Loguru。

已接入真实 AI Agent：每日北京时间 **08:00**，或在群内发送 **`@AI总结`**，读取过去 24 小时的群聊，生成简要摘要，并把各用户相关的待办清单分别通过 **Agent 私聊** 发送。模型实际请求服务端工具，界面可查看真实调用记录；AI 失败不影响基本聊天。

## 快速启动

环境：Python 3.10 或更高版本，带 Tk。推荐 Windows；Linux 需要桌面环境及发行版提供的 `python3-tk`。所有命令在项目根目录执行。

首次运行前安装依赖：

```powershell
python -m pip install -r requirements.txt
```

1. 启动服务端：

   ```powershell
   python -m chatroom.server
   ```

2. 再打开三个终端，各启动一个客户端：

   ```powershell
   python -m chatroom.client
   ```

3. 在三个客户端分别注册不同账号，然后登录。默认连接 `127.0.0.1:9009`。密码 6～128 位；用户名 1～20 位，支持中文、字母、数字、下划线和短横线。`Agent` 是保留名。同一账号不能重复在线。

Windows 也可双击 `start_server.bat`，再双击三次 `start_client.bat`。需确保 `python` 在 PATH 中。

### 终端日志

服务端和客户端默认将 INFO 及以上日志实时输出到终端（stderr），包含时间、级别、线程和代码位置。记录启动与关闭、连接与断开、注册登录、消息投递及 Agent 任务；不打印密码、API 密钥、聊天正文或图片内容。异常堆栈关闭局部变量展示。

需要查看历史查询等调试日志时：

```powershell
python -m chatroom.server --log-level DEBUG
python -m chatroom.client --log-level DEBUG
```

`--log-level` 支持 `DEBUG`、`INFO`（默认）、`WARNING`、`ERROR`。

### AI 配置

当前电脑已保存当前 Windows 用户可解密的 API 密钥，源码不包含密钥。默认接口为用户提供的 `https://cf.api.fan/v1`，模型为该接口已实际验证可用的 `deepseek-v4-flash`。**重启服务端和客户端后即可使用。**

换电脑、换 Windows 用户或更新密钥时，在服务端电脑运行：

```powershell
python -m chatroom.credentials
```

按隐藏输入提示粘贴密钥。非 Windows 可通过 `CHATROOM_AI_API_KEY` 环境变量提供密钥。只需服务端配置，客户端不接触密钥。没有密钥时自动关闭 AI，仍可聊天及查看已有 AI 私聊记录。

支持 `CHATROOM_AI_BASE_URL`、`CHATROOM_AI_MODEL`、`CHATROOM_AI_DAILY_HOUR` 等环境变量；详见 [Agent 配置与工作流程](docs/AGENT.md)。定时功能在服务端内运行，08:00 时需服务端和网络可用；当天较晚启动会补执行一次，重启不会重复发送当天定时结果。

局域网部署：服务端默认监听 `0.0.0.0:9009`；客户端填写服务端电脑的局域网 IP，或执行：

```powershell
python -m chatroom.client --host 192.168.1.20 --port 9009
```

按实际 IP 替换示例地址。Windows 如提示防火墙，允许 Python 在所用的专用网络接收连接。服务器地址 `0.0.0.0` 仅用于监听，客户端不能把它当作目标地址。

自定义服务端配置：

```powershell
python -m chatroom.server --host 0.0.0.0 --port 9010 --db data/demo.db
```

## 功能使用

- **群聊**：选择“全体群聊”，输入文字，Enter 发送、Shift+Enter 换行。服务器向所有已登录客户端广播，包括发送者。
- **私聊**：点击左侧其他用户名；或点击“按用户名打开私聊”，输入已注册账号。私聊只推送给双方，其他用户无法读取会话。收到其他会话消息时显示未读数。
- **持久化与检索**：消息自动保存到服务端 SQLite。切换会话加载最近 30 条，点击“更早记录”逐页加载。关键词搜索当前会话的文字消息；“最近记录”退出搜索。图片按消息计入历史，可再次显示。关键词按字面匹配，`%`、`_` 不作为通配符。
- **表情和图片**：点击“表情”插入 Unicode 表情，或使用“发送图片”。支持 PNG、GIF，文件不超过 1 MiB，宽高不超过 4096，像素总数不超过 800 万。GIF 显示静态首帧。图片在聊天区缩略显示，不依赖本机原文件路径。
- **撤回**：从“撤回自己的消息”下拉框选择消息并确认。只允许作者撤回，不限时；双方或群成员同步看到占位提示。服务器清空原文字或图片内容，重启后仍保持撤回状态，搜索不返回被撤回内容。
- **异常断线**：正常退出立即移除在线用户；进程被结束或 Socket 关闭后由服务器清理。无 FIN/RST 的网络中断最多约 60 秒由心跳超时判断。客户端可重新登录，自动加载历史。
- **AI 总结与待办**：群内发送 `@AI总结`，或点击“AI 总结过去 24 小时”。群里收到简短摘要，每个已注册用户分别收到自己的待办，无明确任务则显示暂无。左侧“Agent · 我的 AI 总结”可查看，离线用户登录会看到未读提示。兼容 `@Agent 总结`。
- **真实工具记录**：点击“Agent 调用记录”，查看任务状态、固定的 24 小时时间窗口、`read_group_history` 真实执行的参数、条数与来源编号。不会读取其他用户私聊。已撤回消息、过去的 Agent 输出及总结指令不送入总结。

数据默认在 `data/chat.db`，服务端重启或客户端退出不会删除。备份时先停止服务端，再复制整个 `data` 目录。测试使用临时数据库，不污染正式数据。

## 运行测试

基础及网络集成测试：

```powershell
python -m unittest tests.test_chatroom -v
```

桌面集成测试（需要可用桌面，会临时打开三个窗口并自动关闭）：

```powershell
$env:CHATROOM_GUI_TEST = '1'
python -m unittest tests.test_client -v
Remove-Item Env:CHATROOM_GUI_TEST
```

`python -m unittest discover -v` 默认跳过桌面和真实 API 测试。Agent 自动化测试使用明确注入的测试后端，默认不会扣真实接口用量。测试覆盖分帧、三客户端并发、权限、异常断线、重启恢复、检索分页、表情图片、撤回、08:00 调度去重、模型失败隔离及按用户投递。

真实 API 端到端测试（会产生接口用量，使用临时库中的模拟群聊）：

```powershell
$env:CHATROOM_LIVE_AI_TEST = '1'
python -m unittest tests.test_agent.LiveAgentTests -v
Remove-Item Env:CHATROOM_LIVE_AI_TEST
```

## 项目结构

```text
chatroom/
  protocol.py    长度前缀分帧及 JSON 编解码
  server.py      TCP 监听、身份校验、在线管理、转发与权限
  storage.py     SQLite、密码散列、历史检索和撤回
  transport.py   客户端网络线程、发送队列、心跳
  client.py      Tkinter 桌面界面
  agent.py       Agent 工作线程、真实工具、提示词、总结校验、每日调度
  ai_provider.py HTTPS 模型接口及配置
  credentials.py Windows DPAPI 加密密钥存储
tests/           网络与桌面集成测试
docs/            设计说明、验收步骤与实际验证记录
```

详见 [设计说明](docs/DESIGN.md)、[验收与展示步骤](docs/ACCEPTANCE.md) 和 [测试记录](docs/TESTING.md)。

这是课程实验版本：通信为明文 TCP，未实现 TLS、注册速率限制或互联网部署所需的运维防护。撤回不能删除接收者已经截图或另行保存的内容。建议在本机或可信局域网展示。
