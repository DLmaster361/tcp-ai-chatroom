# TCP Socket 多人聊天室

基于 TCP Socket 的 C/S 桌面聊天室，接入真实 AI Agent：每日北京时间 **08:00**，或在群内发送 **`@AI总结`**，读取过去 24 小时的群聊，生成简要摘要，并把各用户相关的待办清单分别通过 **Agent 私聊** 发送。Agent 功能需要配置 deepseek access-key，未配置时仅基本聊天功能可用。

## 快速启动

环境：Windows；Python 3.10+。

首次运行前安装依赖：

```powershell
python -m pip install -r requirements.txt
```

1. 启动服务端：

   ```powershell
   python -m chatroom.server
   ```

2. 启动客户端：

   ```powershell
   python -m chatroom.client
   ```

## 进阶配置

### 1. 配置 AI 密钥

AI 配置只在服务端电脑进行，客户端不需要密钥。未配置密钥时自动关闭 AI，基本聊天及已有 AI 私聊记录仍可使用。

**方式一：Windows 加密保存，适合长期使用**

```powershell
python -m chatroom.credentials
```

该命令会隐藏输入，按提示粘贴 API Key。密钥使用 Windows DPAPI 加密，保存在 `%LOCALAPPDATA%\TcpChatroom\agent-key.dpapi`，不写入源码。以后直接启动服务端即可读取；换电脑、换 Windows 用户或更新密钥时，重新运行第一条命令。

**方式二：环境变量，适合临时测试或非 Windows 环境**

```powershell
$env:CHATROOM_AI_API_KEY = '替换为你的 API Key'
```

`CHATROOM_AI_API_KEY` 优先于本机加密文件，明文存储，仅对当前 PowerShell 窗口及从它启动的进程生效，关闭窗口后不会保留。需要取消临时覆盖时，在停止服务端后执行以下命令，再重新启动：

```powershell
Remove-Item Env:CHATROOM_AI_API_KEY -ErrorAction SilentlyContinue
```

### 2. 更换模型接口和模型

- `CHATROOM_AI_BASE_URL`：接口基础地址，默认 `https://cf.api.fan/v1`。必须使用 HTTPS；填写基础路径，不要附加 `/chat/completions`，程序会自动拼接。地址不能包含账号密码、查询参数或片段。
- `CHATROOM_AI_MODEL`：接口支持的模型名称，默认 `deepseek-v4-flash`。模型需支持函数调用和 JSON 输出，密钥需与所选接口匹配。

默认地址是第三方兼容接口；按实际服务商提供的地址和模型名替换。以下示例显式设置当前默认值：

```powershell
$env:CHATROOM_AI_BASE_URL = 'https://cf.api.fan/v1'
$env:CHATROOM_AI_MODEL = 'deepseek-v4-flash'
```

### 3. 调整 AI 开关和每日总结

- `CHATROOM_AGENT_ENABLED`：默认 `1`。设为 `0` 完全关闭 AI，包括手动和定时总结；基本聊天及已有总结记录不受影响。
- `CHATROOM_AI_SCHEDULE`：默认 `1`。设为 `0` 仅关闭每日定时总结，仍可在群聊发送 `@AI总结` 或点击“AI 总结过去 24 小时”手动触发。
- `CHATROOM_AI_DAILY_HOUR`：默认 `8`，取值为 `0`～`23` 的整数，始终按北京时间解释，与电脑本地时区无关。它只调整每日执行时刻，每次仍总结此前 24 小时的群聊。

### 4. 配置监听地址、端口和数据库

服务端支持以下启动参数：

- `--host`：监听地址，默认 `0.0.0.0`，接受本机及局域网连接；改为 `127.0.0.1` 时只接受本机连接。
- `--port`：TCP 端口，默认 `9009`。端口被占用时可换用其他可用端口，客户端必须填写相同端口。
- `--db`：SQLite 数据库文件，默认 `data/chat.db`。相对路径按启动命令时的当前目录解析；指定新文件会使用独立数据库，不会自动迁移原有账号和聊天记录。

### 5. 调整终端日志级别

服务端和客户端都使用 Loguru 打印日志，支持 `--log-level`：`DEBUG` 用于查看历史查询等调试信息，`INFO` 为日常运行默认值，`WARNING` 只保留警告和错误，`ERROR` 只保留错误。异常日志包含堆栈，关闭局部变量展示。

```powershell
python -m chatroom.server --log-level DEBUG
python -m chatroom.client --host 127.0.0.1 --port 9009 --log-level DEBUG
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

## 声明

本项目属于课程作业，采用 Vibe Coding 方式开发。项目的代码质量与架构设计未考虑长期维护需求，不建议将其作为 AI 的学习资料、代码生成参考或架构设计依据。
