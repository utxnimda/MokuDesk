# 作品管理器的 MokuDesk 页签

本目录负责作品管理器的 MokuDesk 接入。内嵌页签和 pywebview 弹窗（1480 × 920）共用同一后台。关闭弹窗回到嵌入模式，停用模块或退出 MokuDesk 才关闭后台。

## 使用

在兼容 hostApi 2 的 MokuDesk 中打开「功能管理」，导入已构建的 `nimda-workspace-<版本>.ndpkg`，选择并启用。首次打开填写独立数据工作树的绝对路径，该目录应直接包含 `config/` 与 `data/`。之后点击「弹出窗口」或「嵌入页签」切换。

0.22.2 开发版默认打开「作品库」，另有「人物与组织」「站点收集」和「库管理」。在「作品库 → [Albums（图集）](../../apps/features/image-manager/README.md)」管理画集、来源和版本，可自动选封面及阅读本地图片。卡片和列表均可点击图集查看来源和本地目录。在作品库或 Albums 点击「yande.re 下载」打开同一下载队列。0.16.0 支持图集 YAML v2，旧版 JSON 库需显式迁移。图集按主标题首字分组，兼容平铺图库。在「库管理 → 索引目录 → 图集分类索引」可预览和生成多类快捷方式。

在「[站点收集](../../apps/features/site-collection/README.md) → yande.re」查看未下载 Pool、主动联网浏览目录、按号段或自选编号下载、查看进度、暂停和继续。联网浏览时，网格可直接显示缺少本地封面的 Pool 的在线缩略图，不会启动下载任务。多选清单使用 v2 下载断点，旧版无法接管这类任务。作品库、站点台账和普通区间断点格式保持兼容。

在「库管理 → 资源库目录 → 目录核对」可逐个核对目录、标记完成或解除标记。视频移动和改名走 [`media-intake` 归档流程](../../AI-WORKFLOWS.md#3-从资源目录归档一部作品)。

### 在 DSH 中建档和登记收集版本

作品管理器通过 `tools.describe` v2 提供 16 个工具。连接数据工作区后，在 DSH 的「设置与日志」中重新请求宿主授权并同步工具。可让 DSH「按日漫整理这个目录，先查 Bangumi 和本地版本，列出可选压制组」。DSH 通过 `get_workflow` 读取随包的 `media-intake`，单独建档或登记版本可读取相应技能。宿主确认框逐次展示写操作的计划 ID 和摘要，确认后进入已有的磁盘任务队列。

AI 归档预览列出拟新增的库项。用户未明确指定的新增项先询问，确认后再执行。BD Box 共通特典随正片保留，不单独登记收集。

遇到英文原名和对应的片假名音译，技能先询问采用哪种写法。单版本作品可按明确选择同步更新库名、标准目录和受管快捷方式。音乐整包仅暂存到指定视频版本的 CD 分类，保留原件，不登记新收集。

宿主 v2 契约最多允许 16 个工具，每个工具最多 12 个参数。DSH 的 `preview_archive` 将共用目录合并到 `folder_name`。仅在明确同意同系列共用同一个目录时，传入 `target_root` 和 `folder_name="shared:目录名"`。本地 stdio MCP 继续传 `shared_folder`，新作同时指定同名的 `folder_name`。

### 在 DSH 中跟踪站点收集

用 `get_workflow(workflow="media-site-collection")` 读取[站点技能](../../skills/media-site-collection/SKILL.md)。用 `get_work_inventory(operation="site_overview")` 查看本地情况。显式核对走网络队列，保存站点记录用 `apply_collection` 确认 site_ 计划。下载和登记需要另行确认补图计划。

### 在 DSH 中补全 yande.re 图集

用 `get_workflow(workflow="media-yande-sync")` 读取[图集技能](../../skills/media-yande-sync/SKILL.md)。DSH 复用现有工具并保持原有读写权限，MCP 与 DSH 共用同一套查重、下载和登记逻辑。

| 步骤 | DSH | 本地 stdio MCP |
| --- | --- | --- |
| 查询本地收集 | `get_work_inventory(operation="inspect_yande_collection", ...)` | `inspect_yande_collection(...)` |
| 联网查元数据并预览 | `get_plan(pool_id=123)`，不传 `plan_id` | `preview_yande_sync(pool_id=123)` |
| 核对计划 | `get_plan(plan_id=..., page=1)` | 同左 |
| 确认后下载并登记 | `apply_collection(plan_id=..., summary=...)` | `apply_yande_sync(plan_id=..., summary=...)` |

预览时可改用 `start_id` 和 `end_id` 指定闭区间，或用 `post_ids` 传上传编号。DSH 传英文逗号分隔的文本（如 `"123,456"`，最多 500 字符），本地 stdio MCP 传整数数组（如 `[123,456]`）。每批最多 100 个上传编号。确认计划前不下载图片。计划的每页最多列 16 张，预览和执行须在同一会话，15 分钟失效。

### 查询任务与恢复

工作区尚未连接时，工具调用会提示先配置工作区。作品管理器后台重启、切换版本或计划过期后，需重新预览。技能参数和 Codex 本地接入见[工作流说明](../../AI-WORKFLOWS.md)。

DSH 和本地 stdio MCP 都提供只读的 `get_task`。DSH 首次调用最多等 1 秒，快速完成时直接返回原业务结果。大库检索或已确认的保存还在排队、执行时，会先返回 `{"status":"pending","job_id":"…","instructions":"…"}`。用同一个编号调用 `get_task`，每次最多等 2 秒。收到 `completed` 时读取 `result`，收到 `failed` 时读取 `error.code` 和 `error.message`。查询任务不会重新提交操作。本地 stdio MCP 首次等待 10 秒，每次轮询最多等待 8 秒。

任务回执仅属于当前运行的作品管理器工作区实例。它在内存中最多保留 64 项，每个完成结果最多保留 15 分钟；空间不足时优先回收已领取的结果。遇到过期编号、进程重启或丢失写入回执，应先查找作品核实实际记录。关闭页签时，队列取消尚未开始的操作，已经开始的操作完成后才释放工作区。

### 工作区与窗口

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

回归覆盖复制路径、错误提示保留、模式切换不重建 iframe、认证边界和安全关闭。根目录锁定的 TypeScript 不可用时包装页测试明确失败。

单元测试使用假队列和临时工作区，不操作真实媒体目录。`tests/frozen_smoke.py` 由构建器自动执行。桌面验证还应检查嵌入、弹出、关闭弹窗返回、三页导航、图片及目录核对。
