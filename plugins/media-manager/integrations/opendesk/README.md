# 作品管理器的 MokuDesk 页签

保留原应用的完整前端和业务后端，程序、业务装配和可写工作区已分层，见[工具说明](../../README.md)。本目录只负责 MokuDesk 接入。插件使用同一后台支持两种展示：MokuDesk 内嵌页签、原 pywebview 独立窗口（1480 × 920）。弹窗关闭后回到嵌入模式；停用模块或退出 MokuDesk 才关闭后台。

## 使用

在兼容 hostApi 2 的 MokuDesk 中打开「功能管理」，导入已构建的 `nimda-workspace-<版本>.ndpkg`，选择并启用。首次打开填写独立数据工作树的绝对路径，该目录应直接包含 `config/` 与 `data/`。之后点击「弹出窗口」或「嵌入页签」切换。

### 在 DSH 中建档和登记收集版本

作品管理器 0.9.2 通过 `tools.describe` v2 提供 16 个工具。连接数据工作区后，在 DSH 的「设置与日志」中重新请求宿主授权并同步工具。可让 DSH「按日漫整理这个目录，先查 Bangumi 和本地版本，列出可选压制组」。DSH 通过 `get_workflow` 读取随包的 `media-intake`，单独建档或登记版本可读取相应技能。宿主确认框逐次展示写操作的计划 ID 和摘要，确认后进入已有的磁盘任务队列。

AI 归档预览列出拟新增的库项。用户未明确指定的新增项先询问，确认后再执行。BD Box 共通特典随正片保留，不单独登记收集。

遇到英文原名和对应的片假名音译，技能先询问采用哪种写法。单版本作品可按明确选择同步更新库名、标准目录和受管快捷方式。音乐整包仅暂存到指定视频版本的 CD 分类，保留原件，不登记新收集。

工作区尚未连接时，工具调用会提示先配置工作区。作品管理器后台重启、切换版本或计划过期后，需重新预览。技能参数和 Codex 本地接入见[工作流说明](../../AI-WORKFLOWS.md)。

DSH 和本地 stdio MCP 都提供只读的 `get_task`。DSH 首次调用最多等 1 秒，快速完成时直接返回原业务结果。大库检索或已确认的保存还在排队、执行时，会先返回 `{"status":"pending","job_id":"…","instructions":"…"}`。用同一个编号调用 `get_task`，每次最多等 2 秒。收到 `completed` 时读取 `result`，收到 `failed` 时读取 `error.code` 和 `error.message`。查询任务不会重新提交操作。本地 stdio MCP 首次等待 10 秒，每次轮询最多等待 8 秒。

任务回执仅属于当前运行的作品管理器工作区实例。它在内存中最多保留 64 项，每个完成结果最多保留 15 分钟；空间不足时优先回收已领取的结果。遇到过期编号、进程重启或丢失写入回执，应先查找作品核实实际记录。关闭页签时，队列取消尚未开始的操作，已经开始的操作完成后才释放工作区。

0.3.1 从干净源码构建正式包，保留本地 0.3.0。0.3.0 将显示名称统一为作品管理器、英文名称统一为 Media Manager，并修复工作区解析、资料版本校验和关闭/启动失败重试。0.2.0 完成源码并入 MokuDesk（当时显示名为“作品管理工具”）；此前 0.1.1 的复制路径修复继续保留。

两种展示共用一个后台和工作区，保存的修改在同一个地方。两个文档会在切换时保留，不丢弃各自当前输入；它们不是同一个浏览器内存，未提交的表单或正在查看的页签不承诺自动搬到另一个视图。主题等受支持的 `nimda.*` / `jp-tv-browse-*` 偏好保存到模块设置，新加载页面时读取共享值。若另一视图已显示旧数据，可使用原页面刷新入口读取已保存内容。

独立作品管理器与页签共用原有单实例锁。使用页签前正常关闭独立应用；需要恢复独立使用时，先停用页签或退出 MokuDesk。停用会拒绝新任务、取消排队任务并等待进行中的文件操作完成。错误时保留进程并提示，不强制结束写入。

程序资源随包冻结，真实工作区不复制进包。连接设置及浏览器缓存放在宿主提供的 `OPENDESK_MODULE_DATA_DIR`，模块不要求运行机器安装 Python 或检出源码。源代码模式与独立桌面启动方式保留。

## 构建

从 MokuDesk 根目录使用锁定的 Python 构建环境，以及主仓已安装的 Node 依赖：

```powershell
$env:OPENDESK_MEDIA_MANAGER_PYTHON = (Resolve-Path .venvs/media-manager/Scripts/python.exe).Path
npm run build:module -- media-manager
```

输出版本由 manifest 决定，`dist/modules/nimda-workspace/<版本>/` 包含 `.ndpkg`、`manifest.json` 和 `SHA256SUMS`。底层 `build.mjs` 可用 `--opendesk`、`--project`、`--python`、`--output` 和 `--work` 显式指定输入输出。构建器从 manifest 生成冻结身份，编译原前端资源和后端，并在出包前验证冻结 worker 的身份、HTTP 鉴权和正常关闭。

更改内容后提升本目录 manifest 的三段语义版本；同版本已有产物时构建拒绝覆盖。来源元数据从 MokuDesk 主 Git 读取，未提交或无法完整确定来源时如实标记 dirty。公开范围由主仓分发清单决定，不能递归上传本机工作区或运行目录。

连接设置与偏好新写入扁平的 `schemaVersion: 1`。旧裸对象按版本 1 兼容读取，读取本身不改写；未知版本、错误结构和非法字段会报错并保留原文件。返回给业务页面的偏好不含版本元数据。

## 接入边界

- `worker_entry.py` / `nimda_opendesk`：stdio 控制、原生窗口、应用启动、关闭排空、仅当前本地会话可用的 HTTP 访问。
- `frontend/`：标准模块 SDK 包装页，原应用以独立文档呈现，不向业务 DOM 注入宿主样式。
- `bootstrap.js`：在模块模式中对原同源请求增加会话认证，支持原上传、图片和日志下载；外部请求不附带令牌。
- `module-worker.spec`：仅冻结程序及默认配置，不收集真实配置、数据库、媒体库或操作历史。

HTTP 服务只监听回环地址，每次进程生成会话令牌，入口片段不进入 HTTP 请求/Referer。业务 API 要求会话鉴权，下载资源仅白名单路径接受短期会话参数；外部 Origin 被拒绝。原应用的来源保护继续保留。模块仍是用户信任的本地代码，不是运行任意不可信软件的安全沙箱。

## 验证

```powershell
# 从主插件运行完整回归时会自动包含下面的适配器测试
& ./plugins/media-manager/scripts/test.ps1
# 只重跑适配器
$env:MEDIA_MANAGER_TEST_APPLICATION_ROOT = (Resolve-Path plugins/media-manager).Path
$env:OPENDESK_TEST_ROOT = (Resolve-Path .).Path
& ./.venvs/media-manager/Scripts/python.exe -m unittest discover -s plugins/media-manager/integrations/opendesk/tests -p "test_*.py"
node --test plugins/media-manager/integrations/opendesk/tests/*.test.cjs
```

回归覆盖复制路径、错误提示保留、模式切换不重建 iframe、认证边界和安全关闭。根目录锁定的 TypeScript 不可用时包装页测试明确失败，不再静默跳过。历史 0.1.1 的验证记录不代表当前重构后的构建或桌面验证结果。

单元测试使用假队列/临时工作区，不操作真实媒体目录。`tests/frozen_smoke.py` 由构建器自动执行。桌面验证还应检查嵌入、弹出、关闭弹窗返回、原页面导航、图片及原生目录选择；测试结果不能由冻结构建成功代替。
