# 作品管理器与本地统一工程

作品管理器（原 Nimda）保留独立 UI、业务功能和原内部包名，作为 `nimda-workspace` 页签接入。显示名变更不改变方法、数据 schema、单实例锁或用户偏好键。当前源码版本为 0.10.2，要求 hostApi 2，dataSchema 1。已发布版本见[下载索引](downloads.md)。

0.10.2 支持最多 10 万条、合计 4 GiB 的人物与角色记录。大库按需加载人物详情，单条仍限制为 512 KiB。单部作品最多保存 1,500 项人员与角色关联。年度作品数据与单个人物资料继续使用原路径、文件扩展名和字段结构，支持以严格 JSON 语法保存的 YAML。旧版的人物列表和来源索引有 1 万条限制，超过后请使用扩容版访问。

## 目录与版本库

| 目录 | 内容 | 管理方式 |
|---|---|---|
| `plugins/media-manager` | 代码、测试、空配置模板、构建入口 | MokuDesk Git |
| 数据工作区的 `config/` | 作品库配置 | 独立本地 Git，访问凭据仅保存在本机 |
| 数据工作区的 `data/` | 正式作品、人物、收集资料与原始来源 | 独立本地 Git，缓存、日志、锁文件按该工作区策略忽略 |
| 数据工作区的 `legacy-documents/` | 旧应用包含实际资料的维护记录 | 独立本地 Git |
| 数据工作区的 `legacy-backups/` | 原始备份副本 | 仅本地，版本库忽略 |
| 宿主数据目录 | MokuDesk 设置、插件安装、版本选择和工作区连接 | 仅本地，Git 忽略 |
| 宿主便携目录 | 快捷方式指向的 EXE 与数据目录标记 | 仅本地，Git 忽略 |
| `dist` | 可审核的干净 EXE、安装器与独立插件包 | 构建产物，不入源码 Git |
| `.venvs/media-manager` | 插件专用构建环境 | 本机依赖，不入 Git |
| `.local` | 迁移清单、旧代码历史备份、构建设置 | 仅本地，Git 忽略 |

源码和数据各使用一个 Git 工作树。把数据工作树放在源码仓外，在 MokuDesk 页签中选择其绝对路径。该目录应直接包含 `config/` 和 `data/`。查看代码变动时打开 MokuDesk 仓库，查看作品或人物资料变动时打开数据工作树。凭据和本机缓存应由数据仓自身的忽略规则保护。

本机插件独立启动快捷方式放在 `plugins/media-manager/作品管理器.lnk`，工程根目录只保留宿主的 `MokuDesk.lnk`。快捷方式由 Git 忽略。独立程序通过其启动配置连接同一数据工作区。

## 结构与构建

作品管理器默认打开「作品库」。从「人物与组织」维护人物资料，从「作品数据」访问收集列表、索引目录和资源库目录。旧工作区中的「收集情况」和「目录整理」入口不再显示，原有收集记录和目录完成标记保留，无需修改个人配置或迁移数据库。

在「作品数据 → 资源库目录」选中目录，点击「目录核对」查看实际路径及其关联的收集版本。也可以直接输入路径或选择历史标记。只有显式点击标记或解除按钮才会修改标记。目录离线、身份改变或遇到链接时请先到磁盘核实。移动、改名和登记继续通过 AI 归档流程预览并确认。

作品管理器提供作品建档、资源版本登记和目录归档三个技能。目录归档可核对站点来源和磁盘，逐版选择压制组，预览归档、登记与快捷方式。MokuDesk 内的 DSH 通过宿主桥接调用，Codex 和其他本地 Agent 通过 stdio MCP 调用。技能随插件源码和页签包维护，保存结果写入所选数据工作区。[技能用法与接入说明](../plugins/media-manager/AI-WORKFLOWS.md)

AI 归档预览列出拟新增的库项。用户未明确指定的新增项先询问，确认后再执行。BD Box 共通特典随正片保留，不单独登记收集。

遇到英文原名和对应的片假名音译，技能先询问采用哪种写法。单版本作品可按明确选择同步更新库名、标准目录和受管快捷方式。音乐整包仅暂存到指定视频版本的 CD 分类，保留原件，不登记新收集。

插件继续保留 `apps/framework` 和 `apps/features`；HTTP 业务装配集中到 `apps/composition/backend/media_manager_app/application.py`，旧入口只承担兼容转发。资源根与数据工作区分别解析，不依赖当前工作目录。前端仍在自己的文档内运行，宿主不改动业务 DOM。

开发、独立启动、合成数据测试、Python 锁文件及依赖初始化详见[插件 README](../plugins/media-manager/README.md)。主仓 `.local/dev.json` 可配置 `mediaManagerPython`，也可使用环境变量 `OPENDESK_MEDIA_MANAGER_PYTHON`。统一命令 `npm run build:module -- media-manager` 输出 `.ndpkg`、`manifest.json`、`SHA256SUMS` 到 `dist/modules/nimda-workspace/<版本>`。

插件 source 元数据读取 MokuDesk 的实际 Git 身份。旧 Nimda 的 Git 历史含真实资料，保留在本机备份，不作为子模块或历史合并导入主仓。既有模块 ID 不变；更新独立 manifest 即可，不要求每次升级宿主。主仓公开分发清单允许独立发布本插件；当前 App 随附清单为空，作品管理器继续通过独立包导入。

## 数据迁移历史

2026-10-25 的 SVN r195 和 r196 保留了旧 Nimda 的资料搬迁和命名历史，当时的本地工作副本位于 `workspaces/media-manager`。现在通过独立数据 Git 管理这些资料。外部媒体目录由作品库配置单独引用。

## 名称与兼容

中文显示名为“作品管理器”，英文名称为 Media Manager。源码位于 `plugins/media-manager`，构建环境位于 `.venvs/media-manager`。独立程序为 `MediaManager.exe`，启动配置为 `media-manager-desktop.yaml`。统一构建命令使用 media-manager 别名。

已安装的包继续使用稳定 ID nimda-workspace；包文件、runtime 数据和 Git 版本标签按该 ID 追溯。nimda.* 控制方法、浏览器偏好键、原单实例锁及旧环境变量/启动配置名是明确兼容接口，不作为新的产品名称。这样旧设置和旧版本继续可识别，新旧程序仍不能同时写同一资料库。

规范环境变量为 MEDIA_MANAGER_APPLICATION_ROOT / MEDIA_MANAGER_WORKSPACE_ROOT；旧 NIMDA_* 仅在规范名缺失时读取，同时配置不同路径会报错。新启动配置不存在才查旧 nimda-desktop.yaml；存在但损坏或版本未知时拒绝加载。新构建 Python 使用 OPENDESK_MEDIA_MANAGER_PYTHON 或 .local/dev.json 的 mediaManagerPython，旧键仍可兼容。

嵌入页签、弹出窗口和独立 EXE 的区别及建议见[应用接入与展示模式](application-modes.md)。

## 选择外观

从 MokuDesk 打开作品管理器后，可在顶部「外观」选择「跟随 MokuDesk」或「独立配色」。跟随时，宿主切换海盐极光、樱月星光、晴空晶白、暮霭柔暗、曜石暗夜或调整磨砂，会同步到作品页签和弹出窗口。选择独立配色后，可在「色调」选择作品管理器的九种配色之一。切换回宿主再切回来，会恢复上次选的独立色调。

从 `MediaManager.exe` 单独启动时，直接使用顶部的「色调」和「字体」。单独启动不需要运行 MokuDesk。

## 本机运行与公开分发

宿主的便携数据目录由 EXE 同目录的 `opendesk.portable.json` 指定。例如，本地完整版的 `run/MokuDesk-full` 使用 `../full-runtime`。作品管理器的作品库另有工作区路径。更换宿主时，在新页签连接旧页签或独立程序实际使用的工作区，即可继续使用原库。公开 `dist/MokuDesk` 无便携标记；发布审计会拒绝包含本机标记、runtime 或数据的 App 目录。WebView2 缓存仍由系统本地应用目录管理。

导入包与选择包分别处理；保留既有已安装版本和个人设置，新增版本需通过正常包校验。退出时等待后台任务完成，再复制、备份或迁移工作区。发布前应审阅源码、从干净提交构建及审核附件。代码仓和数据仓的提交、推送均由用户单独授权。
