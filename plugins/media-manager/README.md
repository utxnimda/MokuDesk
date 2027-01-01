# 作品管理器

作品管理器（原 Nimda）可独立运行，也可作为 MokuDesk 页签使用。模块 ID 为 `nimda-workspace`，使用 `hostApi=2`、`dataSchema=1`。

当前[源码开发版](integrations/opendesk/manifest.json)为 0.22.2。已发布的正式页签见[下载索引](../../docs/downloads.md)。

页签与弹窗共用后台，关闭弹窗返回页签。两视图各自保留未提交的输入，不自动同步表单草稿。独立应用和插件共用单实例锁，避免同时写入同一工作区。

资源库扫描默认跳过 Windows 盘根的 `System Volume Information` 和 `$RECYCLE.BIN`，保留普通子目录中的同名文件夹和自定义排除规则。读取旧缓存时会忽略这两个系统目录的扫描警告和无法读取的空节点，保留其他错误。浏览不会改写快照，也无需为此重新扫描。

## 页面导航

| 页面 | 用途 |
| --- | --- |
| 作品库（默认） | 用卡片或列表浏览和筛选作品，编辑详情、关联资料来源与播放资源。在[Albums（图集）](apps/features/image-manager/README.md)品类中维护多版本图集、离线盘点、自动选封面和阅读本地图集 |
| 人物与组织 | 查询和维护人物、角色、组织及其作品关系 |
| [站点收集](apps/features/site-collection/README.md) | 用列表或封面网格查看 yande.re 的 Pool 和 Post，查漏、导入旧台账、预览补图，手动启动、暂停和继续按编号收集 |
| 库管理 | 在「资源库目录」核对实际目录，在「索引目录」检查或按需生成快捷方式。右上角「库设置」集中展示路径配置、重新读取配置及枚举管理 |

作品库和 Albums 共用卡片、列表两种视图。旧表格偏好会回到卡片。点击作品进入详情进行编辑，图集可在详情查看收集版本、目录和来源。两个页面右上角的「yande.re 下载」都能打开[站点收集](apps/features/site-collection/README.md)的下载面板。输入编号或粘贴详情链接，核对目标和范围后点击「开始下载并登记」。

「站点收集」按站点分页，当前接入 yande.re。在「图集 Pool」可用列表或网格查看已核对的未下载项，也可主动联网浏览最新目录。联网目录的网格会为缺少本地封面的 Pool 显示在线缩略图，本地台账按需开启「在线封面」。在「收集进度」用千号段、百号段和编号格定位，选择连续区间或跨页勾选单独的编号。切换视图、定位和勾选均不会启动下载。

「收集情况」与「目录整理」不再单独显示。旧工作区的年度收集记录、整理收据与完成标记均保留。

「索引目录」默认请求 `GET /api/collection-detail/link-index?lite=1&quick=1`，读取作品资料并枚举快捷方式名。返回的 `target_checked=false` 表示目标未核验，不能当作丢失或有效。快速结果不写入正式索引或快捷方式目标缓存。「核对实际目标」发送 `refresh_links=1`，强制执行完整检查，Windows 每批最多解析 512 个快捷方式。

人物列表浏览和索引查询分别使用 `scan` 和 `inspection` 队列，两者均纳入健康检查与退出排空。保存和修复仍由原磁盘队列串行处理。若在生成目录期间作品资料或配置发生变化，请重新读取目录。

### 人物检索索引

超过 512 条人物记录的工作区将浏览摘要保存在 `data/features/people-catalog/cache/people-browse.idx`。这是带版本、工作区标识和校验和的派生文件，不纳入资料 Git 或发布包。普通刷新按文件标识、大小、写入及变更时间复用摘要，不支持可靠变更标识的文件系统回退到读取内容。翻页时在目录监视有效且未发生变动的情况下可直接复用内存。列表中的实际资料仍按需读取并核对内容摘要，导入、来源归属和写入校验不使用浏览缓存。

`POST /api/catalog-library/people-library/browse` 接受可选布尔字段 `rebuild_index`。手动「全量重建索引」传入 `true`，重新解析原始记录并原子替换缓存。索引查询返回 `index_stats`，包含模式、总数、复用、更新、移除和持久化结果。普通读取遇到缓存损坏会从原始资料重新建立并提示，缓存无法保存时可继续浏览，手动重建无法保存则明确失败。修改摘要字段或检索规则后同步递增 `browse_index.VERSION`。

在「库管理 → 资源库目录 → 目录核对」逐个核对目录，可标记完成或解除标记。核对面板不移动或重命名文件。需要整理和归档时使用 [`media-intake`](AI-WORKFLOWS.md#3-从资源目录归档一部作品)，先预览再确认。

## 代码与数据

```text
MokuDesk/
  plugins/media-manager/
    apps/composition/backend/   HTTP 业务装配
    apps/framework/             原应用基础后端与页面壳
    apps/features/              业务代码、页面与测试
    defaults/config/            可公开的空配置模板
    integrations/opendesk/      页签包装、worker、认证与打包入口
    scripts/ packaging/         独立应用启动、测试和构建
  runtime/                      宿主管理的本地运行信息，不进入 Git
  .venvs/media-manager/           构建/开发 Python，不进入 Git
  dist/modules/nimda-workspace/ 页签包、manifest、SHA256SUMS，不进入 Git
  dist/plugins/media-manager/   可选独立桌面包，不进入 Git

<外部数据工作区>/                独立的本地 Git 工作树
  config/                       作品管理器配置
  data/                         作品、人物和收集资料
  legacy-documents/             历史维护记录
```

MokuDesk 源码仓管理程序、测试、空模板、版本 manifest 和公共说明。把独立的数据工作树放在源码仓外，页签和独立程序连接同一个工作树。数据仓自己的忽略规则管理缓存、日志及本机私密文件。`providers.local.yaml` 等访问凭据仅保存在本机。

`MEDIA_MANAGER_APPLICATION_ROOT` 指向本目录，`MEDIA_MANAGER_WORKSPACE_ROOT` 指向外部工作区。配置中的相对数据路径从工作区解析，不依赖启动目录。现有媒体库等外部绝对路径保持原值；移动代码不移动媒体或生成新的快捷方式。

HTTP 路由由 `apps/composition/backend/media_manager_app/application.py` 统一装配。旧 `work_catalog_yaml.jp_tv.browse_app` 保留旧 CLI 和测试导入。前端在独立文档中运行，由作品管理器负责渲染；宿主通过模块 SDK 提供外观，页签和弹窗可跟随宿主或选择自己的配色。独立 EXE 使用作品管理器自己的配色。

## 开发环境与空工作区

以下命令在 MokuDesk 根目录运行，需要 Windows、Python 和 WebView2；Node 依赖使用主仓锁文件安装。

```powershell
python -m venv .venvs/media-manager
& ./.venvs/media-manager/Scripts/python.exe -m pip install -r ./plugins/media-manager/packaging/requirements-lock.txt
& ./.venvs/media-manager/Scripts/python.exe -m pip install --no-deps ./plugins/media-manager/apps/framework/backend
```

已有作品库可以直接连接其数据工作树。需要创建空工作区时，向初始化脚本传入新目录的绝对路径。

```powershell
& ./plugins/media-manager/scripts/init-workspace.ps1 -WorkspaceRoot 'E:\Workspaces\new-catalog'
```

初始化只复制公共模板并建立空数据目录。目标已存在时拒绝执行，不覆盖现有配置或数据。之后在工作区配置中设置需要使用的媒体目录。

## 启动

本机独立启动快捷方式位于本插件目录的 `作品管理器.lnk`，指向已构建的独立程序；它由 Git 忽略，不放在 MokuDesk 根目录。页签内的嵌入与弹出入口保持原用法。

```powershell
# 示例路径请替换为实际数据工作树。Python 可用 -Python 指定。
& ./plugins/media-manager/scripts/run-desktop.ps1 -WorkspaceRoot 'E:\Workspaces\catalog'
# 本地浏览器开发入口
& ./plugins/media-manager/scripts/run.ps1 -WorkspaceRoot 'E:\Workspaces\catalog' -Port 8765
```

MokuDesk 使用已构建、导入并启用的 `nimda-workspace` 包。首次连接填写外部工作区绝对路径；切换工作区需要先停用并重新启用模块。包内不附用户数据库，运行包不要求安装 Python。宿主连接设置通过 `OPENDESK_MODULE_DATA_DIR` 管理，详见[接入说明](integrations/opendesk/README.md)。

## 用 AI 建档与登记收集版本

作品管理器提供建档、登记版本、目录归档、图集补收和站点收集五个技能。用 [`$media-site-collection`](skills/media-site-collection/SKILL.md) 查询站点进度和待处理编号。用 `$media-intake` 可以从一个发布目录识别作品、核对已有版本和磁盘、逐版选择压制组，再预览归档及快捷方式。可选择保留原件继续做种。用 [`$media-yande-sync`](skills/media-yande-sync/SKILL.md) 按 Pool 或上传编号核对已收原图，确认后补图并登记到作品库的图集版本。MokuDesk 的 DSH 从启用的页签读取技能，Codex 使用工程提供的 `media-manager` stdio MCP 配置和同一份技能。工作区选择、示例指令及其他 Agent 的接入方法见[使用说明](AI-WORKFLOWS.md#开始使用)。

AI 归档预览列出拟新增的库项。用户未明确指定的新增项先询问，确认后再执行。BD Box 共通特典随正片保留，不单独登记收集。

遇到英文原名和对应的片假名音译，技能先询问采用哪种写法。单版本作品可按明确选择同步更新库名、标准目录和受管快捷方式。音乐整包仅暂存到指定视频版本的 CD 分类，保留原件，不登记新收集。

## 构建与版本

```powershell
# 页签包，使用主仓构建依赖
$env:OPENDESK_MEDIA_MANAGER_PYTHON = (Resolve-Path ./.venvs/media-manager/Scripts/python.exe).Path
npm run build:module -- media-manager
# 可选独立桌面包
& ./plugins/media-manager/scripts/build-desktop.ps1 -SkipDependencyInstall
```

页签产物位于 `dist/modules/nimda-workspace/<版本>/`，包括 `.ndpkg`、`manifest.json`、`SHA256SUMS`；版本来自 `integrations/opendesk/manifest.json`。构建 Python 也可通过主仓 `.local/dev.json` 的 `mediaManagerPython` 指定。独立桌面包输出到 `dist/plugins/media-manager/standalone/MediaManager` 和对应 ZIP；旁边使用 `media-manager-desktop.yaml`，只记录外部工作区入口。独立包的本机启动配置不应作为通用发布默认配置。

新增兼容能力升 minor，修复升 patch，不兼容变化单独升级并说明迁移。模块版本、宿主 API 和数据 schema 分别维护；同 ID/版本不同摘要不能覆盖。源码、正式发布来源及附件统一由 MokuDesk 主仓记录，原 Nimda 的旧 Git 历史和私人运行报告不嵌入主仓。构建、提交、推送和发布是独立步骤。

## 验证

```powershell
# 完整回归在临时空工作区运行，包含 MokuDesk 适配器
& ./plugins/media-manager/scripts/test.ps1
# 只重跑适配器，不启动真实工作区
$env:MEDIA_MANAGER_TEST_APPLICATION_ROOT = (Resolve-Path ./plugins/media-manager).Path
$env:OPENDESK_TEST_ROOT = (Resolve-Path .).Path
& ./.venvs/media-manager/Scripts/python.exe -m unittest discover -s ./plugins/media-manager/integrations/opendesk/tests -p 'test_*.py'
node --test ./plugins/media-manager/integrations/opendesk/tests/*.test.cjs
```

`test.ps1` 要求根目录已安装锁定的 Node 依赖，适配器 TypeScript 不可用时明确失败。HTTP 契约测试核对路由和业务静态资源挂载。页面切换、目录核对、评分窗口和完整桌面行为仍需单独交互验证。基准入口 `scripts/benchmark.ps1 -WorkspaceRoot <绝对路径>` 会读取指定业务库，只在明确选择该工作区时执行。文档中的构建命令表示可用入口，不表示当前源码已经完成打包或发布。
