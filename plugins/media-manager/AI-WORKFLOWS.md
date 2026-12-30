# 用 AI 管理作品与收集版本

作品管理器提供五个技能，分别用于新增作品、登记已有资源、[从资源目录归档一部作品](#3-从资源目录归档一部作品)、[图集补收](#4-按-pool-或上传编号补收图集)和[站点收集](#5-记录站点收集进度)。MokuDesk 内的 DSH 与本地 Codex 共用技能和保存逻辑。韩剧人物的语义消歧仍在规划中。

当前版本的「库管理 → 资源库目录 → 目录核对」只用于逐个核对目录、标记或解除完成状态。需要移动或重命名媒体时，通过 `media-intake` 预览并确认归档方案。

## 开始使用

- **在 MokuDesk 中使用**。在「功能管理」导入并启用作品管理器 0.14.0 或更高版本（含站点收集工具），沿用已有的数据工作区。在 DSH「设置与日志」重新请求授权并同步作品管理器工具，即可在对话中说「帮我把《冬日来信》作为韩国电视剧建档，先查重，首播日期暂缺」。DSH 可以按需读取随包技能，预览后由宿主显示本次保存确认。
- **在 Codex 中使用**。按插件 README 准备开发 Python，打开受信任的 MokuDesk 工程，在新会话中使用 `$media-intake`、`$media-add-work`、`$media-add-collection`、`$media-yande-sync` 或 `$media-site-collection`。例如「用 `$media-add-collection` 给《冬日来信》的主收集登记一版 WEB-DL，版本目录是作品根目录下的 WEB-DL」。工程已配置本地 `media-manager` MCP，由 Node 定位工程并启动 Python。服务优先采用显式 `--workspace`，其次读取环境变量 `MEDIA_MANAGER_WORKSPACE_ROOT`，最后使用本工程完整版已选择的工作区。[工程 MCP 配置](../../.codex/config.toml) · [开发环境](README.md#开发环境与空工作区)
- **在其他本地 Agent 中使用**。将 MCP 传输设为 stdio，程序选本工程中 `.venvs/media-manager/Scripts/python.exe` 的绝对路径。参数依次为 `-X`、`utf8`、本工程中 `plugins/media-manager/integrations/mcp/server.py` 的绝对路径、`--workspace`、数据工作区的绝对路径。首次操作前调用 `get_workflow` 取得同一份说明。[MCP 入口](integrations/mcp/server.py)

打开支持接入的作品管理器时，同一工作区的 MCP 写入经该实例的磁盘队列执行。作品管理器关闭时，MCP 在操作期间取得单实例锁。若不兼容的旧版已占用工作区，请先切换到支持当前工具的版本，或关闭旧版再使用本地 MCP。Codex 等 stdio 客户端须在同一连接中预览和保存。DSH 的预览属于本次启用的页签实例。连接中断、页签重启或工作区切换后，先查实际记录，再重新预览。

工程也提供可选的 [PowerShell 启动脚本](scripts/run-mcp.ps1)，供已允许运行本地脚本的环境显式传入 `-WorkspaceRoot` 和 `-Python`。Codex 的默认启动命令直接使用 Node 和工程 Python。

## 现有能力与接入点

| 用户现在做的事 | 程序已经能做什么 | 适合交给 AI 的判断 |
| --- | --- | --- |
| 新增作品 | 作品库的卡片、列表和表格共用作品数据库。编辑服务能预览差异、为新作品分配稳定 ID、按国家和年份归档，写入时检查版本。可以先建作品，以后再关联媒体。 | 用原名、译名、年份、季和外部条目辨认作品。遇到同名候选或英文原名的片假名转写，先让用户选择。 |
| 给作品追加收集项 | 主收集和有标题的补充收集分别保存压制版本。按路径、格式、组和收集位置判重，保留历史年度收集记录。 | 从目录名识别格式、压制组和字幕组，查组别名或联合组，确定归属哪部作品、主收集还是哪个补充标题。 |
| 整理实际文件 | `media-intake` 调用共享后端完成分类、正片与字幕／音轨匹配、逐文件目标修正、预览和归档，保留执行收据。 | 对照同组历史样本，解释各组不同的原始包装，并对通用策略拿不准的文件提出目标。 |
| 整理韩剧与人物 | 已有 TMDB 分季作品及演职员、中文维基补充，以及校验 Wikidata 身份的韩文维基关联。聚合预览能给出字段差异、人物候选、作品关系和未解析行。 | 选对剧和季，解释多语言姓名、演员表记法和角色关系，判断哪些来源值足以采用，逐项说明仍缺什么。 |

实现依据见[作品编辑与版本校验](apps/features/collection-detail/backend/collection_detail/catalog_edit_service.py)、[收集版本判重](apps/features/catalog-library/frontend/batch-resource-dialog.js)、[目录整理规则与执行边界](apps/features/directory-organizer/README.md)和[作品与人物来源](apps/features/catalog-library/README.md)。

## 两个 AI 入口怎样用同一套能力

- **技能归属**。五份技能原件随作品管理器源码和页签包分发。工程的 Codex 技能入口引用插件原件。作品记录仍由外部数据工作区管理。[新增作品](skills/media-add-work/SKILL.md) · [追加收集版本](skills/media-add-collection/SKILL.md) · [目录归档](skills/media-intake/SKILL.md) · [图集补收](skills/media-yande-sync/SKILL.md) · [站点收集](skills/media-site-collection/SKILL.md)
- **工具发现**。DSH 通过宿主 `tools.describe` v2 发现 16 个入口，图集和站点操作复用已有查询、预览和写入入口。本地 stdio MCP 通过 `tools/list` 提供 21 项业务操作和 1 项任务查询，其中图集、站点各有 3 项专用工具。`get_workflow` 返回对应技能及当前库的字段选项。两端用 `find_work` 查找作品，用 `preview_add_work` 或 `preview_add_collection` 建立预览，用 `get_plan` 复查。两端遇到 `pending` 时用 `get_task(job_id)` 查询原任务，取 `completed` 的 `result`，收到 `failed` 时核对错误及实际状态。[页签清单](integrations/opendesk/manifest.json) · [工程关联的 DSH](../../docs/deepseek-harness.md) · [工具定义](apps/composition/backend/media_manager_app/ai_tools.py)
- **保存与复核**。写操作包括保存作品、版本、来源、归档、生成快捷方式、清理源文件、下载并登记图集、保存站点收集变更和重建站点索引。执行时须传回同一会话中的计划编号和原摘要。两个入口都按下方规则核对新增项。DSH 的宿主确认照常执行。扫描和计划通常有效 15 分钟，超过容量或会话结束后需重新预览。[业务实现](apps/features/catalog-library/backend/catalog_library/ai_operations.py) · [宿主参数与写入约束](../../apps/framework/desktop/src-tauri/src/module_packages/tools.rs)

## 新增库项前先确认

各技能都要求 AI 在写入前先核对用户明确要求新增的项目。**用户没有明确指定要新增的任何库项，必须先询问并等到明确答复。** 已明确指定或确认的具体项目不重复询问。整理目录、选择片名或压制组、指定目标盘和同意复制文件，均不授权新增库项。

含新增库项的预览会返回 `new_entries` 和 `confirmation_instructions`。AI 结合这些提示、完整变更明细和用户原话判断授权范围，归档时还需翻完全部版本页。`ready` 仅表示计划可执行，不能代替用户确认。

预览时分列复用项和拟新增项。后者逐项说明所属作品、类型、名称、版本或来源、位置及影响。新作品、主收集版本、补充标题及其版本、来源关联、组简称和人物等都要覆盖。用户可一次确认明确列出的清单或只选择其中几项。若计划混入未获确认的新增项，就缩小范围重新预览。无法拆开时暂停，等待用户明确决定。新发现的项目和归属变化须另行确认。

例如，用户只要求给已有作品新增指定的一版 BDRip。核对后可直接按该要求登记这版。若还缺少组简称或要建立站点关联，先列明这些额外项目并取得确认。系统需要作品标识才能继续预览时，也要先确认建档范围。

## 图集归档依据

站点下载只记录来源和已有文件。自动下载由用户在站点收集页面控制，不由 AI 启动独立后台脚本。确认标题、内容、画师、社团、系列及出版字段前必须逐册联网检索，核实原始书目和发行资料，记录可追溯的来源、字段和核实日期。一个社团可以跨活动发行不同作品，一位画师也可参与多个社团或商业画集。作者与社团、系列与单册、场次与出版编号分别记录。不能确定时保留站点原题和待核实状态。详细归档约定见 [图集补收](skills/media-yande-sync/SKILL.md)。

## 五个技能的用法

### 1. 新增作品

输入可以只是一段描述、片名或可识别的来源条目。先查本地原名、别名、已绑定来源 ID 及季范围，再用地区、年份、类型缩小候选。身份唯一就返回已有作品；同名重拍或不同季应列出区别。有足够依据新建时，服务端预览分配稳定 ID，列出新增字段和未填项。片名已知但开播日期未知时可按现有规则建档，归档年份不能成为首播年份的证据。

保存使用预览里的同一条规范化记录。在写锁内再次查重，同一计划重试可读取已有结果。旧记录缺少稳定 ID 时，用记录位置和内容摘要定位。断线时可按片名、年份或已知标识查回结果。[作品库编辑服务](apps/features/catalog-library/backend/catalog_library/service.py)

#### 选择作品名

涉及命名时共用同一规则。AI 根据发行包装、来源原名和别名判断片假名是否音译自英文。遇到这种片名或副标题时，先列出片假名和英文两种完整写法让用户选主名，如「ギャラクシーエンジェルX」和「Galaxy Angel X」。日语罗马字和英文意译不能当作英文原名。本作品已有明确选择时沿用，不能推及其他作品。

英文每个单词首字母大写，含 A、Of 等短词，保留空格、连字符、标点、缩写和特殊大小写。例如 `Wind -a breath of heart-` 写作 `Wind -A Breath Of Heart-`。用户指定的拼写优先。用两种写法和来源 ID 查重。新作品用选定的 `title` 生成标准目录，把其他核实过的写法放入 `aliases`。导入来源时核对别名，排除会覆盖已选主名的 `name` 字段。

### 2. 追加作品收集项

这里把「收集项」按“某部作品的一版资源”设计，兼容主收集和带标题的补充收集。例如“给这部剧加 A 组 BDRip，特典放在已有的特典收集下”，AI 先取得该作品的收集结构，再给出具体要增加的行。若两个补充标题相似且无法定位，先问清归属。将创建新补充标题的，在新增清单中同时列出标题和版本。未知的组或离线目录可按原有编辑规则保留；新增记录的依据和目录可访问性分别展示。

两个 AI 入口都按规范化相对路径、格式、组及收集位置判重。相同资源重复请求返回原结果，同目录不同组或不同格式可以并存。只追加指定项，保留已有版本、顺序、播放绑定及扩展字段。执行后在作品详情或「作品库 → 表格」核对新增项。登记资源不会移动媒体或生成快捷方式。详见[批量关联行为](apps/features/catalog-library/README.md)。

#### 更改已有作品名

追加版本时复用已有作品标识。只有用户明确要求改名时，才对独立、标准目录的单版本作品调用 `preview_add_collection(operation="rename_work", work_key=作品标识, new_title=新片名)`。核对新旧目录和快捷方式，确认后用 `apply_collection` 提交同一计划。用新旧片名分别查回同一作品，并核对收集路径与链接。多版本、共享或自定义目录需单独核对。

### 3. 从资源目录归档一部作品

用 `$media-intake` 处理一个包含一部作品的发布目录。例如「按日漫整理 `:/下载/[2004][Example][BDRIP][1080P][1-12Fin+SP]`，优先查 Bangumi。先列出已有的版本和盘符，我选压制组后再看归档预览」。DSH 中可以直接描述任务，指定读取 `media-intake` 技能。

#### 对话与执行顺序

1. **先问归类**。用户已明确指定日漫、韩剧等分类时直接沿用，否则先让用户选择。选定后才解析指定目录和查询对应来源。先单列[音乐包](#同系列套装和音乐包)，只对视频执行后续入库流程。Windows 下路径以 `:/` 开头时只在本地固定盘和可移动盘查找相同相对路径，多个匹配请用户选择。扫描范围限定为这一个目录及其子项，方括号按字面处理。下载目录的邻居、快捷方式目标和联接目录均排除在外。
2. **识别作品**。优先使用用户给的站点条目、片名、季和年份。缺失时从发布目录名、正片文件名、集号范围、语言和年份提取检索词。日漫优先查 Bangumi 动画条目，韩剧优先查 TMDB 剧集及季，用中文维基补充。只向站点发送必要检索词。先按现有记录查一次，再用来源 ID、季或集数范围、原名及译名反查，避免罗马字和本地原名各建一份。站点不可用、年份冲突或多个候选相近时，列出可区分的依据。缺少可靠身份时暂停建档。
3. **先确定作品记录**。按[片名规则](#选择作品名)确定主名。唯一命中就复用，新作走 `media-add-work`，只在用户明确指定或确认新增该作品后保存并取得稳定标识，媒体目录可以留空。随后用实际记录引用生成来源差异预览，按获准范围写入站点关联、别名、日期、简介、封面和章节。保护人工修改、已停用的来源和已有播放绑定。来源导入失败可从这条作品继续。只要求预览时，展示拟新增内容，依赖正式记录的来源写入和媒体操作留待执行。
4. **列出已有收集**。读回作品和全部主收集、补充收集，逐版显示格式、组、相对路径、实际盘符和目录、在线状态、快捷方式及其实际目标。标明离线、路径缺失、未绑定、冲突和可复用的项目。再核对同名未登记目录与已有索引，避免建立第二个作品总目录。磁盘离线时保留原绑定，等用户接盘或决定处理方式。
5. **划分收集版本**。同一组正片及随附菜单、片头片尾、扫描图等默认算一版。独立压制、不同分辨率的完整正片集或独立发行包可分多版。多字幕轨、分卷、`SP` 字样本身都不能作为拆版依据。只有用户明确指定或确认建立补充收集时才使用新补充标题。
6. **逐版选择压制组**。先列出每版的格式、分辨率、集数、压制组候选和识别依据，单列字幕组。用户已指定的直接采用；有唯一明确标记时预选，允许在预览中改选。缺少标记、别名有歧义或证据冲突时主动询问，用户可查找库内组、选已登记的联合组、确认新增简称或明确选择「未知，留空」。多版可以统一指定再逐版改选。待选择的版本仅展示识别结果，确定后才按组套用整理规则、判重和生成正式目标。
7. **生成一份归档预览**。沿用已绑定的作品总目录；新作从配置的资源盘中筛选在线、可写且有足够空间的根，优先考虑已有同国家同品类记录的根，再按可用空间推荐，并列出备选。用户改目标后重新预览。单部作品沿用一个物理根目录，每个版本登记相对路径。已有根空间不足时暂停并说明原因，整部作品迁移另行规划。预览显示每版的目标树、文件数、容量、例外、DB 增量、预计快捷方式和处理源目录的选择。按收集位置、相对路径、格式和组复核已有条目，同路径内容冲突单独列出。对本作品在线的已登记版本先核对文件数和大小，一致时再对比全包 SHA-256 及相同文件出现次数。完全相同就提示复用旧版。离线、带链接或读不到的旧目录无法做内容判重。
8. **每次跨盘都问源目录如何处理**。给出「继续做种，原目录和文件名完整保留」「停止做种，全部验证通过后清理」「这次只预览」。不继承上次选择。未选定时停在预览。即使同盘，仍在做种也走保留源文件的复制方式。未经用户明确要求，不操作下载客户端。
9. **确认后归档并回读**。视频 `apply_archive` 会新增收集版本，执行前同时核对获准的文件操作和每个新增库项。用选定目录的文件快照、DB 修订和最终目标锁定计划。同卷且允许移动时复用当前执行器；跨卷或需要保留原件时使用下文的复制流程。文件就位后按 `media-add-collection` 的口径写入新版本，读回再按实际保存结果预检、确认生成并解析快捷方式。最后报告已保存的作品、每版位置、链接结果及源目录去留。

#### 压制组选择与改选

- 用发布目录和正片文件名中的署名匹配[本库组注册表](apps/framework/backend/work_catalog_yaml/media_groups.py)。按简称或全名检索，显示联合组成员和各自角色。已有版本可供比对。下载站名、父目录名、片源格式或外挂字幕署名都不足以认定压制组。
- 例如「这版 BDRip 1080p 共 12 集，未找到压制组署名。要选库里的哪个组、确认新组简称，还是按未知组留空？」草稿区分「待选择」与「已确认留空」。只知道字幕组时保留其角色，联合发布优先使用已有组合简称，避免自动拼造新组码。
- 原组表可通过 `get_workflow(workflow="media-add-collection", group_query="名称或简称", page=1)` 分页查询。压制组、字幕组、联合组共用简称空间，新简称须为 1 至 16 位英文字母或数字。匹配时兼容全半角并忽略大小写。历史记录中独有的组码也会保留占位。
- 先用 `preview_add_collection(operation="register_group", group_kind="release", group_name="组名", press_group="ABC")` 查重。字幕组用 `translation`，联合组用 `combination` 并传 `members`。得到用户对简称的明确确认，再用 `apply_collection` 提交同一计划与摘要。表有变化须重新预览。未登记全名不能直接写入新版本。
- 单作品按格式合计新旧版本。仅有一版时用 `作品名_720p`。同格式多版时保留 JSUM 的裸名，其他组用 `作品名_720p(ABC)`。DB 写组码，链接按模板如 `720p(ABC).lnk`，内部分类名仍省略组码。改组后重新计算计划。
- 如需规范已有版本，先用 `preview_add_collection(operation="normalize_directory", work_key=作品标识, press_path=原版本目录)`。为即将追加的同格式版本整理旧目录时传 `incoming_group`。确认后用 `apply_collection` 同步目录、DB、播放绑定与快捷方式，回查 `db_committed` 和 `shortcuts.status`。该操作只处理单层标准目录，拒绝覆盖目标及替换未受管链接。新收据记录组码，旧收据保留。

#### 收集登记、跨盘复制与恢复

- 归档计划逐文件检查是否遗漏、跨版本重复或目标重名。版本目录创建后才在一次作品编辑中保存各版，保留已有主收集和补充收集。已标记整理完成的目录仅走已有登记与链接核对。
- `preview` 只看方案，不能执行。选 `keep` 时即使同卷也复制。选 `cleanup` 且同卷时直接移动，DB 写入前失败会尝试回滚。移动成功后若快捷方式失败，只补链接。选择跨卷清理时，源文件会保留到独立清理步骤。
- 复制先在目标卷暂存，逐文件核对源文件身份、内容哈希和目标。每版独占发布到目标目录，禁止覆盖。复制校验范围为文件主数据流，不保留 NTFS 权限、备用数据流和原始时间戳。跨卷清理再次核对收据、DB、快捷方式实际目标和源文件。仅清理已验证清单及因此产生的空目录。
- 断线先确认任务是否仍在运行。来源未变化时沿用原映射和策略重新预览，核对 `resuming` 和收据后继续复制或补登记。已入库只缺链接时，用 `get_work_inventory` 携带 `press_paths` 重新预检。单独补链不授权删除。若清理已删部分文件且会话丢失，保留现场，按收据人工核对余下文件。

#### 同系列套装和音乐包

BD Box 和套装共通特典默认随所属正片存放，不单独建作品、主收集、补充收集、来源关联或快捷方式。已有文件保持原位，归属不清先询问。不得自动在第一部作品下追加特典条目。遇到单独登记被拦截时不得换名绕过。

音乐包、原声和 CD 暂只按原包存放，等待用户另定规范。各技能均不为音乐建作品、登记 OST 收集、关联来源或生成快捷方式。

音乐放在对应视频版本目录的 `版本名_CD/原包目录/` 下。已有 `CD` 目录就沿用，用户已经整理好的结构不动。独立包保留原包名、内部层级和文件名，不拆包、不改名。版本归属不清时先询问。视频附带音乐时单列整包及相关附件，保留原件，和正片配套音轨分开核对。

独立音乐包先用 `inspect_release(content="soundtrack", source=目录, category=分类)` 识别，再查询已有作品及收集。只传 `preview_archive(scan_id=扫描编号, work_key=作品标识, cd_press_path=已登记的单层版本目录名, press_groups=[], source_policy="preview")`。确认保留原件后才用 `keep` 生成可执行计划，逐页核对文件和目录，重名或冲突时禁止覆盖。确认后用 `apply_archive` 复制整包，核对 `cd_path` 与 `media`。此时 `db_committed=false` 符合预期，不补链接、不清理源文件。

混合套装的 `preview_archive` 从完整扫描传入 `file_ranges`，只选单部作品的视频及相应附件，排除音乐包。按批内新序号传 `file_targets`，如 `1-12=Disc/` 保留原文件名。每批均保留来源，复制前后核对整包快照。经核实多条目共享总目录时显式传目标盘和 `shared_folder`，同时校验其他登记的路径，禁止覆盖。历史组码在用户确认同名沿用时使用 `preview_add_collection(operation="confirm_catalog", ...)` 及 `apply_collection` 转为正式组，不重复添加。

#### 共用 MCP 工具

下表为目录归档新增的八项工具。DSH 提供 16 项工具，全部选中时正好占满 DSH 的单批授权额度。扫描、来源快照和计划放在服务端。`inspect_release` 和 `get_plan` 的版本每页 8 条，文件每页 12 条，按 `page` 翻页。逐文件调整和附件归属各支持最多 32 项。

| 工具 | 作用 |
| --- | --- |
| `inspect_release` | 扫描指定发布目录，返回逐版组别候选、角色、署名证据、容量与冲突，支持按简称或全名分页查组 |
| `lookup_source` | 按分类搜索站点，选定候选后对已保存作品预览来源差异 |
| `apply_source` | 校验签名快照并保存选中的字段和来源关联 |
| `get_work_inventory` | 汇总既有收集、磁盘与索引，给出可用目标根和缺失链接的预检结果 |
| `preview_archive` | 逐版按组别映射、目标盘和源目录策略生成归档计划，或用 `cd_press_path` 预览独立音乐包暂存 |
| `apply_archive` | 执行已确认的文件计划并生成收据。视频归档同时提交版本、生成快捷方式预览，音乐暂存仅复制整包 |
| `apply_shortcuts` | 按确认范围生成快捷方式并核对实际目标 |
| `cleanup_source` | 仅对已选择清理且完成全部核验的归档收据执行限定清理 |

复用入口见[站点导入](apps/features/catalog-library/backend/catalog_library/providers.py)、[磁盘与 DB 核对](apps/features/collection-detail/backend/collection_detail/catalog_inventory.py)、[快捷方式预检](apps/features/collection-detail/backend/collection_detail/shortcut_service.py)和[现有 MCP 定义](apps/composition/backend/media_manager_app/ai_tools.py)。

#### 按组修正归类

先按[通用规则](apps/features/directory-organizer/backend/directory_organizer/strategies.py)匹配正片、字幕、音轨、菜单和其他附件。对只能归入 Others 的未知目录，从当前工作区选取最近 32 份不超过 1 MiB 的整理收据。仅当同压制组或同联合组、同格式的至少两个独立成功来源一致支持同一目标时才采用。已有目录只体现最终布局，单独的字幕署名和没有原路径的目录均不作为历史映射依据。

`get_plan` 返回逐文件目标和判断原因。用 `file_targets` 修正当次分类时，明确选择优先。多版共享的附件需要指定归属，重新扫描或查组时带上全部 `assignments`。详见[识别和历史规则](apps/features/directory-organizer/backend/directory_organizer/release_inspection.py)及[归档流程](apps/composition/backend/media_manager_app/intake.py)。

#### 隔离验证

[归档集成测试](integrations/mcp/tests/test_intake.py)用脱敏样例模拟 12 集带 `ED30fps` 的正片、4 个 NCOP、1 个 NCED、2 张菜单图和 3 段附加视频。另覆盖改组后旧计划失效、重复包、双版移动、跨卷复制、快捷方式回读和源目录清理。[来源测试](apps/features/catalog-library/tests/test_intake_sources.py)使用模拟站点响应。

### 4. 按 Pool 或上传编号补收图集

使用 [media-yande-sync](skills/media-yande-sync/SKILL.md)。先按当前工作区查收集，再按用户给出的范围查询站点。下面是几种独立用法，编号和路径均为示例。

- 「用 `$media-yande-sync` 查一下 Pool 42 还缺哪些原图，先别下载。」
- 「检查已收 Post 101 的其他分辨率与不同画质，所有确认是同一张图的原图都保留。」
- 「查 Post 101、105、107，看看哪些已经在其他版本里，哪些只要补登记。」
- 「查上传编号 101 到 150，缺的归到图集《散图 A》的 `D:\Illustrations\Set-A`，先给我看计划。」

主标题核实后可用 MCP 的 `preview_album_layout(title)` 只读预览已登记图库中的分组路径。DSH 用 `get_work_inventory`，传 `operation=preview_album_layout` 和 `query=主标题`。预览只给出路径建议，遇到占用、离线或同名需先核对已有图集。

收到 `needs_target` 时，核对候选图集、版本下标和存放目录。普通独占版本读取目录内图片。共享散图用 `Singles/Yande/万号段` 目录和千号段记录，读取范围由受控的 `fileNames` 决定。仅根据文件名猜测的编号、不同内容的同名文件、无法核验的离线目录都不能直接认作已收原图。

查库和预览不下载原图。确认后才执行本批的下载和登记。回执中 `downloaded_ids` 表示本次下载，`verified_ids` 还包括已在目标目录并经核验的图片。重复查询相同范围可检查是否仍有待办。工作区已由旧版占用时，先正常退出旧版或切换至支持图集补收的版本。修改源码不会热更新已经启动的 MCP 会话。

同图补收使用 `preview_yande_sync(variant_of=101)`。DSH 用 `get_plan(post_ids="variants:101")`。可指定已有图集、版本和候选编号。候选在临时目录比对，只有符合条件的画面才会追加到现有版本，低分辨率原件继续保留。通过回执的 `rejected` 核对跳过项。只补同图时不会顺带补收其他页面。

### 5. 记录站点收集进度

使用 [media-site-collection](skills/media-site-collection/SKILL.md) 查询当前工作区的 yande.re 台账。Pool 与 Post 各自记录连续核对位置和缺口。用户意愿、站点核对结果和图库已有登记分别呈现，不能根据最大登记编号推断收齐。首次接入可先预览旧台账，确认后只保存站点记录。

| 要做的事 | 本地 MCP | MokuDesk DSH |
| --- | --- | --- |
| 上次 Post 检查到哪里 | `inspect_site_collection(view="progress", kind="post")` | `get_work_inventory(operation="site_progress", scope="post")` |
| 查看待处理 Pool | `inspect_site_collection(view="pending", kind="pool")` | `get_work_inventory(operation="site_pending", scope="pool")` |
| 预览导入历史记录 | `preview_site_change(action="import_legacy")` | `get_work_inventory(operation="preview_site_import_legacy")` |
| 联网核对一个图集 | `preview_site_change(action="scan", kind="pool", number=42)` | `get_work_inventory(operation="preview_site_scan", scope="pool:42")` |
| 预览关注一段上传编号 | `preview_site_change(action="decision", kind="post", start_id=101, end_id=120, decision="follow")` | `get_work_inventory(operation="preview_site_decision", scope="post:101-120", decision="follow")` |
| 确认保存 | `apply_site_change(plan_id, summary)` | `apply_collection(plan_id, summary)` |

只有站点核对预览 `scan` 会访问 yande.re。通过 `get_plan(plan_id, page)` 核对范围，用户确认后原样传回同会话的 `site_` 计划编号和摘要。检查结果、人工标记和忽略决定只影响站点记录。要下载或补登记，另外按图集补收技能生成 `yande_` 计划并核对授权。

## 后续设计

### 6. 整理韩剧作品与人物

先确认作品身份和季，尊重已有来源选择。用现有聚合服务取得 TMDB、中文维基及有精确跨语言关系的韩文维基证据。作品字段和人物关系分别判断。相同来源身份可复用人物卡，姓名相似只产生候选。角色、演员、同一演员的多个角色以及少年／成年阶段分别保留。

优先补一个工具，让 AI 读取现有解析器留下的原始演员格、角色格、语言、所在行和来源修订。例如单元格里出现斜杠时，AI 可以对照另一语言演员表和本剧演职身份，给出“同一角色的别名”“一人分饰两角”或“证据不足”。建议须引用快照和原文位置。后端核实该行属于本次作品和预览，将解释记录为有来源的 AI 建议，随后进入既有签名预览与离线保存流程。[未解析的演员表行](apps/features/catalog-library/backend/catalog_library/wikipedia_cast.py) · [跨语言身份检查](apps/features/catalog-library/backend/catalog_library/korean_people_source.py)

对缺失、冲突和手工修改分别处理。按获准范围保存有证据的字段，拟新增的人物卡和关系同样先核对确认清单，结果列出采用、保留、待核对和来源失败项。一处要单独处理的现状是，作品聚合刷新会默认补回曾导入后被清空的字段；AI 自动选择时，应利用已有来源历史区分首次缺失和主动清空，无法确认意图时保留原值。人物手动固定值和显示偏好继续生效。验收用同名演员、跨季作品、只有中文证据、手工清空及单个来源不可用的样例；重复运行不能多出人物卡或关系。[作品聚合与字段选择](apps/features/catalog-library/backend/catalog_library/source_sync.py) · [人物匹配与字段采用](apps/features/catalog-library/backend/catalog_library/people_import.py)

韩剧聚合的下一步是用脱敏来源快照核对人物身份和手工值保护，再预览用户指定的作品。[来源快照签名](apps/features/catalog-library/backend/catalog_library/providers.py)
