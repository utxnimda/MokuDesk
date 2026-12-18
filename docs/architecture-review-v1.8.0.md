# MokuDesk v1.8.0 框架与插件架构评审及改进计划

> **评审基线**　`main` · `0e2f360` · 宿主 `v1.8.0` · [公开清单](../config/distribution.json)中的 6 个插件
>
> **原计划实施状态**　39 项均已在本地实施，含[阶段 A](#stage-a) 6 项、[阶段 B](#stage-b) 21 项、[阶段 C](#stage-c) 6 项、[阶段 D](#stage-d) 6 项。阶段 B 遗留的 5 条 Windows 快捷方式用例已复测通过。安装升级、页签共存、后台任务及异常恢复见[桌面集成验收](#desktop-acceptance)与[三项遗留复核](#desktop-recheck)。12 月 17 日[智能面板单独复测](#smart-panel-recheck)连续 3 轮通过。[Windows 安装登记复核](#windows-registration-recheck)已覆盖私有注册表中的首装、升级和卸载。[补充验收](#registration-followup)已核实卸载成功回执。[登记故障回归](#registration-faults)已修复发布者错误、卸载项残留仍报成功的问题。[文件占用复测](#uninstall-busy)已通过短暂及持续占用回归，普通卸载连续 4 轮通过。[卸载竞争回归](#uninstall-late-reader)已验证检查后新出现的读锁不会导致卸载入口丢失。[同名文件回归](#uninstall-recreated-file)已复现并修复主程序删除后再次按路径误删新文件的问题。[文件身份](#uninstall-host-identity)和[原地改写](#uninstall-host-content)回归已验证卸载器会保留同名替换文件和内容被修改的主程序。真实用户登记和 UE 交互启动仍受阻。
>
> **Windows 安装专项**　[生命周期评审](#install-lifecycle)新增 13 项，单独跟踪。[运行证据](#install-evidence)记录了安装报错后文件仍在、卸载报错时主程序已删但登记仍在的两种情况。见[风险与优先级](#install-risks)、[恢复设计](#install-recovery)和[实施计划](#install-plan)。[第 1 步](#install-step-1)已完成构建基线、安装清单和文件归属记录的隔离验收。[第 2 步](#install-step-2)已接入文件归属校验并完成隔离验证。[第 3 步](#install-step-3)已实现同一进程内的备份、失败回滚和恢复验证。[第 4 步](#install-step-4)已通过进程中断、重复恢复和并发互斥的隔离验证。[第 5 步](#install-step-5)已实现首启预检、快速安装重试和临时文件回收，附隔离性能实测及桌面启动限制。[后续回收验证](#install-scratch)覆盖进程退出后遗留的 DLL 和卸载副本。12 月 18 日[桌面与全仓复测](#desktop-recheck-1218)完成便携版首启与同目录二次启动验收、复现并修复 `--panel-only` 与编译期随附清单校验的冲突并连续 3 轮通过面板复用，完成最新全量构建、全仓自动化、作品管理器独立套件及新构建私有安装/回收复验。真实用户登记、真实一键安装闭环和 UE 交互启动仍受阻。
>
> **阅读顺序**　[桌面集成验收](#desktop-acceptance) · [阶段 D 结果](#stage-d) · [阶段 C 结果](#stage-c) · [阶段 B 结果](#stage-b) · [阶段 A 结果](#stage-a) · [原始风险](#priorities) · [原 17 项对照](#mapping) · [宿主](#host) · [工程契约](#contracts) · [六个插件](#plugins) · [性能与清理](#performance) · [实施计划](#plan) · [验证记录](#validation) · [规模统计](#metrics)

<a id="priorities"></a>

## 1. 结论与评审范围

**保留 Vue / TypeScript、Rust / Tauri、Python Worker 三层架构和独立版本化的 `.ndpkg`。优先修复用户数据被覆盖、撤权后旧请求仍可出队、禁用后仍触发调度，以及外部回复缺少最终确认的问题。** 安装、版本切换和任务退出随后补齐异常恢复。公共代码抽取应以两套实现通过同一组回归用例为前提。

### 1.1 阶段 A 的四项优先风险

| 编号 | 操作及用户影响 | 原评审证据 | 通过条件 |
|---|---|---|---|
| [S01](#s01) · P0 | 桌宠工坊用旧格式保存，已有项目索引和渠道配置可能被覆盖 | 已复现两类文件记录丢失。未发现物理素材被删除的证据 | 遇到未知版本或损坏文件，拒绝写入且原件逐字节不变 |
| [W01](#w01) · P0 | DSH、T3 撤销业务工具后，旧请求仍能出队 | 已复现到出队。宿主授权残留为静态分析，未执行真实工具 | 撤权确认后，旧授权下未执行的业务请求均不能进入目标 Worker |
| [V01](#v01) · P0 | 虚拟伙伴显示已停用，仍可启动自动记忆整理 | 已复现到调度入口，模型调用已模拟 | 禁用或仅手动时，自动触发产生零次模型请求和记忆写入 |
| [V02](#v02) · P0 | 生成期间关闭自动回复，仍可能外发。响应丢失又可能重复处理 | 静态分析，未连接真实账号 | 发送前复核授权，结果未知时不自动重发 |

建议将以上事项作为对应功能下一次发布前的检查重点。**P0 表示潜在后果和处置顺序，证据强度单列。** 对仅有静态证据的风险，先用可控替身验证触发条件，若无法触发，记录保护路径并重新定级。

### 1.2 如何解读证据

- **已复现**　执行过相关生产代码，记录实际输入和结果。若使用临时目录、模拟依赖、仅验证到某一步，会列明边界。隔离复现不等同于桌面端整条链路实测。
- **静态分析**　源码支持所列分支、状态差异或时序风险，尚未在完整运行环境观察到后果。结构改进也归在此类。
- **待测量**　可以在源码定位轮询、资源分配等行为，性能损失及收益仍需测量。
- **环境受阻**　验证命令未通过且环境因素尚未排除，单列在[验证记录](#validation)，不据此认定产品缺陷。

原评审合并和拆分后共 **39 个评审条目**。按修复前的初审口径，其中 9 项有隔离复现或局部验证，26 项依据静态分析，4 项等待性能测量。局部验证包括准入、出队和记录键差异等中间结果。原 17 项已映射到这些条目，不重复计数。

| 建议优先级 | 条目数 | 排序依据 |
|---|---:|---|
| P0 | 4 | 数据丢失、授权失效或未经当前意愿的外部操作 |
| P1 | 23 | 功能不可用、错误状态持久化、关键路径无法恢复或跨插件反复出现的可靠性问题 |
| P2 | 9 | 兼容性、可维护性、用户体验和有明确测量方法的性能改进 |
| P3 | 1 | 成本与收益尚需数据支持的架构替换 |
| P4 | 2 | 历史资源、辅助提示与文档清理 |

本次沿“打包 → 导入 → 选择 → Worker 启动 → 页面就绪 → 调用与撤权 → 停机或移交 → 重启恢复”审查宿主，并抽查六个插件的主要写入和后台任务。没有逐行审阅全部源码，也没有完成完整桌面回归。第 1–6 节的评审行号以 `0e2f360` 检出为准。第 8.1–8.4 节分别记录各阶段验证结果，拆分后的代码入口见[阶段 C](#stage-c)，优化前后的实测数据见[阶段 D](#stage-d)。第 8.5 节记录后续桌面集成实测，前文的未测范围按当时的阶段保留。

### 1.3 保留的边界与需要明确的状态

依据[工程原则](principles.md)、[架构与边界](architecture.md)、[模块包契约](module-packages.md)及[版本维护](versioning.md)，建议保持以下职责。

| 状态 | 权威拥有者 | 建议约束 |
|---|---|---|
| 包身份、选择、激活 | Rust 包管理器 | 版本与 SHA-256 绑定。安装成功、用户选中、UI 确认分别记录。切换代码时仍拒绝不兼容的 `dataSchema` |
| 窗口、会话、受管进程 | Rust 宿主 | 延续 [Job Object](../apps/framework/desktop/src-tauri/src/process_job.rs) 和会话身份校验。仅回收自己拥有的进程，独立运行移交须等原持有者释放锁 |
| 跨页签工具 | Rust 执行边界 | 延续写操作逐次确认及跨页签调用的并发控制。前端、MCP 列表和队列只持有可失效的授权快照 |
| 业务任务、数据库、外部操作 | 各插件 Worker | 业务规则留在插件。取消请求、实际退出、外部已受理、本地已确认分别可查 |
| 页面可见性、草稿与反馈 | Vue 和公开 SDK | 页面隐藏不释放共享会话。草稿等后端确认后再清空，显示状态能从权威来源刷新 |
| 分发范围 | 组合根和显式发布清单 | 保留独立打包、来源绑定和关闭联网检测的能力。禁止静默下载、安装或切换，不能从本机缓存推断公开范围 |

框架不能反向导入业务实现。独立 Worker 仍持有当前用户的系统权限。摘要用于校验内容身份，导入来源仍须可信。

<a id="mapping"></a>

## 2. 原 17 项逐项对照

原编号保留用于查找历史讨论。**当前优先级以对应新条目为准**，同一行拆出的工作可分别排期。新增问题直接纳入后续对应章节。

| 原编号 | 原议题 | 建议处理及新编号 | 当前优先级 |
|---|---|---|---|
| `P0-1` | 预发布版本规则 | [H05](#h05) 先约定版本和渠道，再统一比较、打包与导入 | P1 |
| `P0-2` | 下载写盘、替换、取消 | [H06](#h06) 修下载任务，[H01](#h01) 补目录发布后的注册恢复 | P1 |
| `P0-3` | 窗口、依赖门禁、CI | [H08](#h08) 按窗口角色校验，[G02](#g02) 补依赖检查，[G05](#g05) 补工坊后端测试。独立的执行撤权见 [W01](#w01) | P1，撤权 P0 |
| `P1-1` | 两个 Web App 复用 | [W04](#w04) 先统一撤权、任务和移交的行为，再提取共同实现 | P1 |
| `P1-2` | Rust RPC 与文件操作 | [H09](#h09) 共享传输和替换原语，保留不同停机策略 | P1 |
| `P1-3` | Manifest 与 Settings | [G01](#g01) 共享边界样例，[S01](#s01) 先保护插件私有文件 | P1，覆盖风险 P0 |
| `P1-4` | 伙伴网络层与目录布局 | [V05](#v05) 在插件内按协议复用，[G02](#g02) 明确两类目录边界 | P1 / P2 |
| `P2-1` | StaticServer | [E01](#e01) 先测空闲唤醒与并发资源加载 | P3 |
| `P2-2` | 多源更新 | [E02](#e02) 跨轮复用和有界并发，[H07](#h07) 先修仅手动检查 | P2，检查策略 P1 |
| `P2-3` | 光场与指针事件 | [E03](#e03) 按实际遮挡范围决定是否停帧 | P2 |
| `P2-4` | 后台 iframe | [E04](#e04) 协商可见性，仅降频展示轮询 | P2 |
| `P3-1` | Rust 大文件 | [H10](#h10) 按命令、目录服务、激活与恢复拆分 | P2 |
| `P3-2` | App.vue 与 HostAdapter | [H03](#h03) 先隔离路由，[H11](#h11) 再拆状态编排 | P1 / P2 |
| `P3-3` | 业务大类 | [V05](#v05)、[S04](#s04)、[M01](#m01) 按调度、发布、归档边界处理 | 故障 P1，结构 P2 |
| `P4-1` | 旧风格及示例 | [E05](#e05) 查明入口、示例和兼容读取后再删 | P4 |
| `P4-2` | 注册脚本数据化 | [G03](#g03) 先保证失败无残留，[G04](#g04) 补生成到冻结验收 | P1 |
| `P4-3` | 规则、主题与提示 | [M03](#m03) 修实际主题适配，[E06](#e06) 再同步文档提示 | P2 / P4 |

<a id="host"></a>

## 3. 框架与宿主

### 3.1 安装、激活与用户选择

<a id="h01"></a>

#### H01 · P1 · 静态分析 · 正式目录与安装注册表可能分离

> **[阶段 B 已实施](#stage-b)**　安装意图、回执和正式目录可在重开时核对，冲突原件保留。以下为修复前记录。

[store.rs](../apps/framework/desktop/src-tauri/src/module_packages/store.rs#L652) 先解压并发布不可变目录，再写 `receipt.json` 和提交注册表。目录发布后若写回执或提交失败，或进程意外退出，可能留下没有索引的目录。相同包重试会走 `PACKAGE_STORE_CONFLICT`，即使原包摘要一致也缺少可验证的自动恢复路径。

- **改进**　发布前保存安装意图及 ID、版本、摘要、目标路径。重启后核对原件、回执和目录内容，只补全可确证属于本次事务的注册。未知目录、异摘要冲突均保留并提示，按事务清理自己创建的暂存文件。
- **验收**　在解压、发布、写回执和注册表提交之间分别中断。相同事务重试最多产生一个安装记录，原有可用版本和用户选择保持不变，不自动激活。

<a id="h02"></a>

#### H02 · P1 · 静态分析 · 首次就绪前重启会丢失回退目标

> **[阶段 B 已实施](#stage-b)**　已选版本与最近就绪版本分别保存，重启后仍可验证回退目标。以下为修复前记录。

[版本切换](../apps/framework/desktop/src-tauri/src/module_packages/mod.rs#L723) 在 UI 报告就绪前持久化选择，`ui_fallback` 保存在运行时槽位中。[持久化结构](../apps/framework/desktop/src-tauri/src/module_packages/store.rs#L106)没有独立记录最近确认版本。[加载失败处理](../apps/framework/desktop/src-tauri/src/module_packages/mod.rs#L983)需要内存中的回退目标。同进程已有回退逻辑，其保证不能延伸到重启后。

| 检查点 | 现有风险 | 建议的持久状态 |
|---|---|---|
| A 已就绪，选择 B，尚未首次打开 | B 已写入选择记录 | 已选 B，最近确认 A |
| 重启后 B 首次打开失败 | 内存中的 A 已丢失 | 校验 A 的摘要、可用性与数据兼容性，允许恢复并明确提示原因 |
| B 未确认又改选 C | 未确认版本可能被误当作可回退目标 | 保留 A，只接受 C 当前会话的就绪确认 |
| 无确认版本或 A 的数据格式已不兼容 | 缺少可用回退目标 | 给出可操作的失败状态，保留数据和原包，不强制回退 |

**验收**　覆盖同进程、重启、连续选择、首次安装、旧会话迟到、[前端 open 失败](../apps/framework/frontend/src/components/PackageFrame.vue#L145)与 UI 握手超时。旧注册表升级时不得凭空认定未确认版本已经成功。

<a id="h03"></a>

#### H03 · P1 · 已复现准入，页面影响为静态分析 · 内置导航与插件共用字符串 ID

> **[阶段 B 已实施](#stage-b)**　内置页与插件路由已分开，五个历史同名包均可导入和重开。以下为修复前记录。

用合成 manifest 调用 [validateManifest](../scripts/module-pack.mjs#L24) 和 [canOpenPackage](../apps/framework/frontend/src/core/packages.ts#L175)，`workspace`、`settings`、`packages`、`version`、`diagnostics` 均通过这两层检查。[宿主导航](../apps/framework/frontend/src/App.vue#L474)与[插件显示条件](../apps/framework/frontend/src/App.vue#L722)共用字符串，存在同名页面与 iframe 同时匹配的风险。未安装同名包实测。

**改进与验收**　内置页与插件使用带类型的路由，兼容历史同名包，统一新 ID 的保留名策略。用五个名称验证安装、导航、重启和历史收藏，进入设置等内置页时不得误开插件。

<a id="h04"></a>

#### H04 · P1 · 静态分析 · 删除当前桌宠模型后可能留下失效选择

> **[阶段 B 已实施](#stage-b)**　先持久化默认选择，再凭删除记录清理模型目录。异常可重试。以下为修复前记录。

[删除命令](../apps/framework/desktop/src-tauri/src/lib.rs#L215)先删除模型，再读取和保存当前选择。后续步骤失败时，重试可能因[文件已不存在](../apps/framework/desktop/src-tauri/src/companion_store.rs#L528)跳过设置修复。

**改进与验收**　先暂存模型，提交新选择后清理。失败时恢复或保留待处理记录。分别模拟设置读写失败、窗口通知失败、重启、重复删除，确保选择指向可用模型或明确的默认状态，其他模型保持不变。

### 3.2 版本、联网与下载

<a id="h05"></a>

#### H05 · P1 · 静态分析 · 预发布渠道与可安装版本不一致

> **[阶段 B 已实施](#stage-b)**　模块包统一使用三段数字，预发布由渠道标识。以下为修复前记录。

[索引生成](../scripts/catalog.mjs#L290)和 [Rust 索引解析](../apps/framework/desktop/src-tauri/src/module_packages/catalog.rs#L49)支持带后缀的模块版本。按字符串比较会得到 `beta.10 < beta.2`，与数字段应有的顺序相反。[打包](../scripts/module-pack.mjs#L28)、[导入](../apps/framework/desktop/src-tauri/src/module_packages/store.rs#L158)、[本地扫描](../apps/framework/desktop/src-tauri/src/module_packages/scanner.rs#L32)和[前端比较](../apps/framework/frontend/src/core/packages.ts#L122)使用三段数字版本。`channel=beta` 与版本带后缀是两个维度。未核实线上存在此类不兼容产物。

**建议及待定决策**　短期保持包版本为三段数字，用渠道标识预发布，索引提前过滤不可导入版本并说明原因。若决定支持后缀，须同时更新构建、分发、索引、缓存、导入、扫描及排序，避免只改一端。

**验收**　以同一批样例覆盖稳定版、纯数字 beta 渠道、`beta.2`、`beta.10`、关闭预发布及异摘要冲突。支持后缀时验证 `beta.2 < beta.10 < 正式版`，否则展示前明确拒绝。用本地索引走通用户确认下载、导入和选择。

<a id="h06"></a>

#### H06 · P1 · 静态分析 · 下载 ID、取消与文件替换的失败边界不完整

> **[阶段 B 已实施](#stage-b)**　下载 ID、取消与提交阶段分开检查，应用包与插件界面均等待真实终态。以下为修复前记录。

- [任务登记](../apps/framework/desktop/src-tauri/src/module_packages/catalog.rs#L1276)直接插入 ID，重复 ID 可覆盖旧取消标记。登记后建目录失败可能残留记录，流结束又早于最终导入或替换完成。
- [已有安装器](../apps/framework/desktop/src-tauri/src/module_packages/catalog.rs#L1432)摘要命中时会直接复用。需要替换时[先删除再改名](../apps/framework/desktop/src-tauri/src/module_packages/catalog.rs#L1507)，后一步失败会失去旧文件。[流式写入](../apps/framework/desktop/src-tauri/src/module_packages/catalog.rs#L1596)、同步刷盘和缓存哈希可能占用异步执行线程，卡顿幅度未测。

**改进与验收**　限制 ID 并拒绝并发重名，用作用域清理覆盖所有早退分支。区分可取消的下载与已开始提交的阶段，明确返回最终结果。把阻塞操作移出异步执行线程，同目录验证后再替换。并发测试重复 ID、建目录失败、取消与完成竞态、摘要错误和替换失败。核对旧文件、临时文件、结束事件和 IPC 响应时间。

<a id="h07"></a>

#### H07 · P1 · 静态分析 · “仅手动检查”在冷启动时仍可能访问索引

> **[阶段 B 已实施](#stage-b)**　仅手动模式不主动拉取，设置变化会清理旧计时器。以下为修复前记录。

[设置页](../apps/framework/frontend/src/components/SettingsPage.vue#L188)将周期 0 标为“仅手动检查”。[App.vue](../apps/framework/frontend/src/App.vue#L571)在联网检测开启时安排启动检查，周期判断只应用于后续定时器。[Rust 缓存](../apps/framework/desktop/src-tauri/src/module_packages/catalog.rs#L1049)将 0 解释为超长有效期，[无匹配缓存](../apps/framework/desktop/src-tauri/src/module_packages/catalog.rs#L1093)时仍可发起请求。这里涉及索引检测，未发现由此自动安装或切换插件。

**改进与验收**　统一判断关闭、仅手动、定时三种模式。设置变化时重建或撤销启动与周期计时器。通过本地假源计数，覆盖空缓存、切换镜像、冷启动、关闭后重新开启。仅手动模式下主动点击前应为零请求，关闭检测后不应因旧计时器联网。

### 3.3 IPC、权限与职责

<a id="h08"></a>

#### H08 · P1 · 静态分析 · 部分命令缺少一致的窗口来源复核

> **[阶段 B 已实施](#stage-b)**　为 24 个命令补充窗口与参数检查，保留会话和能力校验。以下为修复前记录。

[main 权限配置](../apps/framework/desktop/src-tauri/capabilities/main.json#L5)已限制主窗命令。[Worker](../apps/framework/desktop/src-tauri/src/lib.rs#L694)、[模块管理](../apps/framework/desktop/src-tauri/src/lib.rs#L1150)及[会话命令](../apps/framework/desktop/src-tauri/src/lib.rs#L1361)的显式来源检查与设置、目录命令不同。部分路径另有方法、令牌和会话身份校验。现有证据仅支持纵深校验不一致，未证明越权。

**改进与验收**　建立“命令 × 允许窗口 × 参数 × 会话要求”用例，按命令复核角色和字段。覆盖主窗、桌宠、菜单、智能面板及辅助窗的合法和非法组合，保留多窗口读取设置等既有能力。对工具执行另验 W01。

<a id="h09"></a>

#### H09 · P1 · 静态分析 · 通信和文件替换重复，生命周期策略不同

> **[阶段 C 已实施](#stage-c)**　受管进程通信、单文件写入和目录发布已复用，握手与停机策略分开保留。以下为修复前记录。

[框架 Worker](../apps/framework/desktop/src-tauri/src/worker.rs#L122) 与[插件 Worker](../apps/framework/desktop/src-tauri/src/module_packages/runtime.rs#L454)都使用受管进程和有界 JSONL 帧。前者传输超时会结束进程且不重放，后者停机时还要处理在途响应。[设置写入](../apps/framework/desktop/src-tauri/src/settings.rs#L648)和[包注册表](../apps/framework/desktop/src-tauri/src/module_packages/store.rs#L397)分别实现临时文件、刷盘与替换。目录缓存已使用 `atomic_json`，H06 涉及安装器文件。

**改进与验收**　共享帧限长、分段读取、stderr 排空、受管启动及文件替换。握手、超时处置、停机等待由调用方决定。测试分段帧、超限、断线、超时、在途停机和替换失败，非幂等请求不自动重放。单文件替换仍需配合 H01 的跨文件恢复。

<a id="h10"></a>

#### H10 · P2 · 静态分析 · Rust 宿主职责集中

> **[阶段 C 已实施](#stage-c)**　已分批拆出命令、窗口、索引、下载、激活和回退，保留原 IPC 名称及会话归属。以下为修复前记录。

[lib.rs](../apps/framework/desktop/src-tauri/src/lib.rs)汇集命令、窗口、托盘和验证模式。[catalog.rs](../apps/framework/desktop/src-tauri/src/module_packages/catalog.rs)同时承担版本、来源、下载和缓存。[mod.rs](../apps/framework/desktop/src-tauri/src/module_packages/mod.rs)负责激活、批量处理与停机。

**改进与验收**　先固定 H01、H02、H06、H08 的行为测试，再依次隔离命令适配、窗口事件、索引解析、下载及回退。保持 IPC 名称、错误语义、锁顺序和会话所有权，逐次运行 `desktop:check` 与 `desktop:test`。

<a id="h11"></a>

#### H11 · P2 · 静态分析 · 前端状态编排与 HostAdapter 职责过宽

> **[阶段 C 已实施](#stage-c)**　已拆分设置、包更新和导航，修复保存回滚、旧响应和卸载清理问题。以下为修复前记录。

[App.vue](../apps/framework/frontend/src/App.vue#L203)集中处理设置预览、更新、下载、桌宠与导航。[HostAdapter](../apps/framework/frontend/src/core/host.ts#L91)的众多可选方法增加了测试替身偏离生产接口的风险。

**改进与验收**　先处理 H03、H07，再把设置、包更新、导航分别提取为可测试的组合函数。按能力组合宿主接口，保留旧调用方式。验证保存失败恢复、切换标签时旧响应失效、卸载清理与无插件启动，不以文件行数作为通过条件。

<a id="contracts"></a>

## 4. 跨语言契约、插件开发与发布

<a id="g01"></a>

#### G01 · P1 · 静态分析 · 同一 manifest 在不同入口的可接受范围不同

> **[阶段 B 已实施](#stage-b)**　共享边界样例覆盖生成、索引、导入和前端转发。以下为修复前记录。

| 字段 | [打包脚本](../scripts/module-pack.mjs#L24) | 其他入口 |
|---|---|---|
| `id` | 小写字母起始，数字和分段连字符，不允许点 | [Rust](../apps/framework/desktop/src-tauri/src/module_packages/store.rs#L148)允许部分带点 ID，上限 80 字节。[索引](../scripts/catalog.mjs#L16)限 64 字符 |
| `label` | 最长 100 个 JavaScript UTF-16 码元 | [Rust](../apps/framework/desktop/src-tauri/src/module_packages/store.rs#L237)限 160 个 UTF-8 字节，多字节标签可能被拒 |
| `methods` | 小写字母与数字组成的点分段 | [Rust](../apps/framework/desktop/src-tauri/src/module_packages/store.rs#L274)还接受大写、下划线和连字符。[前端代理](../apps/framework/frontend/src/core/package-broker.ts#L116)的语法范围又不同 |

**改进与验收**　先维护跨端共用的合法与非法样例，明确发布入口允许更严格的条件，保证能打包的有效声明可导入、可调用。加入中文长标签、超长 ID、保留前缀、版本、旧包及两种 API 的边界用例。给设置枚举、默认值、SDK 与主题适配增加同源断言，再评估生成校验器。插件私有文件保护独立落实 S01。

<a id="g02"></a>

#### G02 · P1 · 静态分析 · 扫描覆盖与依赖方向检查存在差距

> **[阶段 B 已实施](#stage-b)**　补齐 plugins 源码目录和 Python 后端包的依赖检查。以下为修复前记录。

[检查范围](../scripts/check-boundaries.mjs#L346)包括 `apps` 和公开插件接入目录。[归属识别](../scripts/check-boundaries.mjs#L38)主要依赖 `features` 路径，框架反向依赖 `plugins` 的情形缺少等价约束。现有检查通过只能证明已覆盖规则成立。

**改进与验收**　按真实解析路径识别业务目录。为 TS/Vue、Python 和 Rust 各加反向依赖失败样例和合法组合根样例，运行 `node scripts/check-boundaries.mjs --self-test`。保留[显式源码映射](../scripts/distribution.mjs#L6)，现有两类目录无需为统一路径整体搬迁。

<a id="g03"></a>

#### G03 · P1 · 已复现 · 注册命令报错后公开清单可能已改变

> **[阶段 B 已实施](#stage-b)**　默认只登记源码，显式指定公开范围。写入异常时还原配置。以下为修复前记录。

在内存文件系统中用不存在的 `--profile` 调用注册逻辑。[plugin-ops.mjs](../scripts/plugin-ops.mjs#L146)先修改模块定义、写入 `publicModules`，再校验档位。观察到报错后模拟清单保留新增 ID。没有更改真实清单或发布附件。

**改进与验收**　先校验 ID、源码路径、档位、别名、公开范围和所有目标文件，再统一写入，失败时恢复原件。将模块定义移出字符串拼接代码，保持[发行清单 v1 的字段约束](../scripts/distribution.mjs#L32)。临时目录验证无效档位、中途写失败、重复注册及成功注册，比较每个文件的前后摘要。新增定义不应隐式扩大公开范围。

<a id="g04"></a>

#### G04 · P1 · 静态分析 · 外部插件模板与冻结验收不匹配

> **[阶段 B 已实施](#stage-b)**　两种模板已在临时项目中生成、登记、打包并通过冻结握手。以下为修复前记录。

[外部模板](../scripts/new-plugin.mjs#L73)声明 `hostApi: 2` 和 `webApp: true`，但[生成的服务](../scripts/new-plugin.mjs#L251)仅注册示例业务方法。[冻结校验](../scripts/module-pack.mjs#L155)还要求 `module.webapp` 和 `module.prepareShutdown` 等运行时能力。现有 `doctor` 不能单独证明握手可用。未实际生成和冻结新模板。

**改进与验收**　提供完整最小 Web App 接入，或明确提示尚需实现的接口并在构建前检查。不要把保留方法塞进 `manifest.methods`。在临时项目中分别执行内部与外部模板的生成、注册、打包、冻结启动、身份握手和停机，确认测试模块不会进入公开清单。

<a id="g05"></a>

#### G05 · P1 · 静态分析 · 默认检查未运行工坊独立后端套件，替身也可能偏离生产接口

> **[阶段 A 已验证](#stage-a)**　默认检查已调用工坊独立套件，已增加真实凭据接口回归。以下为修复前记录。

[默认检查](../scripts/check.mjs#L2)和[工作流](../.github/workflows/check.yml#L38)未调用 [test:companion-studio](../package.json#L18)，现有[前端测试](../tests/frontend/companion-studio.test.ts)不能代替该套件。工坊后端单独运行通过，但 S02 仍可复现。作品管理器已有[单独的 CI 任务](../.github/workflows/check.yml#L126)。

**改进与验收**　把工坊后端测试纳入默认检查，单列依赖缺失导致的跳过项。为共享服务增加真实适配器契约测试，保留故障模拟。CI 日志需能区分前端、后端、桌面测试、跳过项和环境受阻项。用已知错误调用验证测试能失败。

<a id="plugins"></a>

## 5. 六个插件的设计及缺陷

版本取自本次源码中的 manifest。实际安装版本和用户当前选择可能不同。

| 插件及源码入口 | 版本 | hostApi / dataSchema | 重点 |
|---|---|---|---|
| [DeepSeek Harness](../plugins/deepseek-harness/integrations/opendesk/manifest.json) | 0.6.3 | 2 / 1 | W01、W02、W04，含独立窗口移交 |
| [T3 Code](../plugins/t3-code/integrations/opendesk/manifest.json) | 0.3.1 | 2 / 1 | W01–W04，另有 CLI 安装异常 |
| [虚拟伙伴](../apps/features/virtual_partner/manifest.json) | 1.12.6 | 1 / 2 | V01–V05，含智能陪伴共享会话 |
| [桌宠工坊](../apps/features/companion_studio/manifest.json) | 0.5.1 | 1 / 1 | S01–S04，另见宿主模型删除 H04 |
| [UE Launcher](../plugins/ue-launcher/integrations/opendesk/manifest.json) | 0.2.0 | 2 / 1 | U01，构建配置与回执一致性 |
| [作品管理器](../plugins/media-manager/integrations/opendesk/manifest.json) | 0.10.2 | 2 / 1 | M01–M03，稳定包 ID 为 `nimda-workspace` |

### 5.1 DeepSeek Harness 与 T3 Code

<a id="w01"></a>

#### W01 · P0 · 已复现出队，最终授权风险为静态分析 · 撤权没有贯穿调用链

> **[阶段 A 已验证](#stage-a)**　已增加授权版本、队列清退和最终派发复核。隔离 Worker 实测旧请求到达次数由 2 降为 0。以下为修复前记录。

[DSH 界面](../plugins/deepseek-harness/integrations/opendesk/frontend/App.vue#L365)和 [T3 界面](../plugins/t3-code/integrations/opendesk/frontend/App.vue#L367)清空业务工具时会保留宿主发现等元工具。两个 Python 桥接实现只在工具和元工具都关闭时完整清理待处理请求。Rust [按令牌保存授权](../apps/framework/desktop/src-tauri/src/module_packages/tools.rs#L880)，[拒绝空授权列表](../apps/framework/desktop/src-tauri/src/module_packages/tools.rs#L807)，[执行前复核](../apps/framework/desktop/src-tauri/src/module_packages/tools.rs#L975)依赖该表。当前清空路径未同步撤销宿主中的业务授权。

| 隔离复现 | 清空前 | 保留元工具并清空后 | 再次轮询 |
|---|---|---|---|
| [DSH McpToolBridge](../plugins/deepseek-harness/backend/deepseek_harness/mcp_bridge.py#L373) | 预置 1 条已授权读请求 | 工具数 0 | 取出 1 条旧请求 |
| [T3 McpToolBridge](../plugins/t3-code/backend/t3_code/mcp_bridge.py#L371) | 同上 | 工具数 0 | 取出 1 条旧请求 |

测试模拟服务端，只观察队列，未调用真实目标工具，未证明写操作绕过审批。

- **改进**　由宿主明确撤销业务授权并更新授权版本，桥接层同步清退待执行请求。执行前同时核对会话和授权版本。已经开始的调用保留实际结果，不能伪报取消完成。独立保留元工具及写操作逐次确认。
- **验收**　覆盖清空、部分撤权、重新授权同名工具、已出队未派发、审批期间撤权和晚到结果。两款插件分别断言旧业务请求到达目标 Worker 的次数为 0，合法元工具仍可用。

<a id="w02"></a>

#### W02 · P1 · 静态分析 · 子进程尚未登记时可能提前报告停机完成

> **[阶段 B 已实施](#stage-b)**　启动、取消、回调和收尾均在停机与移交检查范围内。以下为修复前记录。

[DSH](../plugins/deepseek-harness/backend/deepseek_harness/supervisor.py#L934)与 [T3](../plugins/t3-code/backend/t3_code/supervisor.py#L953)先启动源码任务线程，再登记子进程句柄。[DSH 停机](../plugins/deepseek-harness/backend/deepseek_harness/supervisor.py#L1030)及 [T3 停机](../plugins/t3-code/backend/t3_code/supervisor.py#L1284)依赖已登记进程。启动间隙的取消请求可能丢失，影响独立窗口接管和目录锁释放。

**改进与验收**　启动前登记任务和停止信号，创建进程前后都检查取消。等待线程收尾、进程退出和锁释放后再报告就绪。用同步屏障固定创建前、创建后未登记和进程结束待收尾三个时点，分别测试取消、退出和移交。超时保留明确的未完成状态。

<a id="w03"></a>

#### W03 · P1 · 已复现 · T3 安装线程结束后仍显示运行中

> **[阶段 B 已实施](#stage-b)**　准备目录、启动线程、清理及回调异常均有终态。以下为修复前记录。

临时数据目录中用同名普通文件阻止创建 `runtime-cli/versions`，调用真实 [start_install](../plugins/t3-code/backend/t3_code/supervisor.py#L1053)。[目录创建](../plugins/t3-code/backend/t3_code/supervisor.py#L1152)位于异常处理范围之前。观察到 `FileExistsError`、线程已退出、状态仍为 `running`、网络请求 0 次。后续启动会命中运行中判断。

**改进与验收**　将目录准备、线程启动失败和资源清理纳入同一生命周期。目录冲突、权限失败、取消和回调失败都要有明确终态。移除故障条件后可以在同一会话重试，不能遗留阻止移交的假运行状态。

<a id="w04"></a>

#### W04 · P1 · 静态分析 · 两个插件重复维护任务、工具桥与移交逻辑

> **[阶段 C 已实施](#stage-c)**　两款插件共享源码并各自冻结，移交、升级和原生窗口均已隔离复测。以下为修复前记录。

[相似度数据](#similarity)说明存在复用候选，W01、W02 说明共同缺陷已经跨插件出现。建议先共享授权与队列、任务登记与取消、独立窗口移交，再评估代理、外观订阅、打包脚本。保留 [DSH](../plugins/deepseek-harness/backend/deepseek_harness/proxy.py#L277) 与 [T3](../plugins/t3-code/backend/t3_code/proxy.py#L290) 不同的认证、探活、安装和上游适配。

**验收**　两个插件分别通过相同的故障用例，各自独立冻结、安装、升级和移交。验证宿主退出后独立窗口继续运行，回到宿主时只有一个数据锁持有者。框架不得依赖插件私有代码，也不将删减行数作为验收门槛。

### 5.2 虚拟伙伴

<a id="v01"></a>

#### V01 · P0 · 已复现调度准入 · 停用和仅手动设置未覆盖记忆整理

> **[阶段 A 已验证](#stage-a)**　阈值触发与定时触发共用自动执行规则和每日额度。以下为修复前记录。

[聊天完成](../apps/features/virtual_partner/backend/runtime.py#L238)和[部分探索行为完成](../apps/features/virtual_partner/backend/runtime.py#L429)均可尝试触发整理。[阈值路径](../apps/features/virtual_partner/backend/runtime.py#L435)在非桌面模式下检查空闲、冷却、模型目标和待整理数量后直接启动，绕过[常规调度](../apps/features/virtual_partner/backend/memory.py#L1568)中的启用、自动开关、安静时间与预算判断。[界面](../apps/features/virtual_partner/frontend/BehaviorWorkspace.vue#L543)展示“仅手动”或“已停用”，[原测试](../apps/features/virtual_partner/tests/test_brain_and_behaviors.py#L195)却允许关闭自动执行后按阈值触发。

**隔离复现**　在临时 SQLite 中设置 `enabled=false`、`autoEnabled=false`，写入 5 条待整理记录。模拟可用模型、空闲状态及执行入口，实际调度函数返回 `True`，调用启动入口 1 次。未访问模型服务，未验证真实模型产生的长期记忆变更。

**改进与验收**　让定时、阈值、聊天完成和探索完成共用自动执行检查，原子预留预算。若产品确需独立自动整理，应另设默认关闭的显式授权。补齐禁用、仅手动、预算耗尽、安静时间、并发触发和桌面模式组合，禁止场景断言零调用，允许场景只扣一次预算。

<a id="v02"></a>

#### V02 · P0 · 静态分析 · B 站回复在外发前缺少策略复核和结果未知处理

> **[阶段 A 已验证](#stage-a)**　已用模拟外发复现并修复。提交前复核授权并记录意图，重启后不自动重发结果未知的消息。以下为修复前记录。

[收件箱行为](../apps/features/virtual_partner/backend/runtime.py#L874)先读取策略，经过消息拉取和模型生成后，[发送分支](../apps/features/virtual_partner/backend/runtime.py#L935)仍依据旧值。[评论提交及回查](../apps/features/virtual_partner/backend/bilibili_account.py#L1406)之间存在结果不确定窗口。生成期间关闭自动回复、停止任务或更换账号，可能影响最终操作。远端已受理但响应丢失时，下轮检查也可能重复处理。

**改进与验收**　按账号和收件箱事件保存操作意图。发送前重新检查当前账号、授权、取消和处理记录。区分未发送、已受理、已确认、结果未知。未知结果先核查或交给用户确认，不自动重发。用模拟服务阻塞生成后撤权，断言发帖次数为 0。模拟远端受理后断线、回查失败和重启，断言不产生第二次提交。

<a id="v03"></a>

#### V03 · P1 · 已复现数据库重开后的残留状态 · 行为记录缺少中断恢复

> **[阶段 B 已实施](#stage-b)**　新实例独占数据库后收尾中断行为，不重放外发。以下为修复前记录。

[行为状态](../apps/features/virtual_partner/backend/memory.py#L1617)写入 `running` 后，如果[关闭](../apps/features/virtual_partner/backend/runtime.py#L1945)发生在结果落库之前，[启动恢复](../apps/features/virtual_partner/backend/memory.py#L614)主要处理消息表。临时数据库中直接写入运行中行为，关闭并重开后仍为 `running`。[前端按钮](../apps/features/virtual_partner/frontend/BehaviorWorkspace.vue#L570)可能持续禁用。未实测强制退出桌面应用。

**改进与验收**　启动时确认旧执行者已退出，再将本地未完成任务标记为中断，涉及外发的任务保留结果未知。保留尝试次数和历史记录。模拟关闭、崩溃和重复启动，确保合法手动执行可恢复，外部操作不会重放。

<a id="v04"></a>

#### V04 · P1 · 静态分析 · 对话完成、落库与跨窗口草稿确认不同步

> **[阶段 B 已实施](#stage-b)**　持久化成功后报告完成，按请求和草稿版本处理确认。以下为修复前记录。

[回复结束](../apps/features/virtual_partner/backend/runtime.py#L228)先更新内存状态，随后[写 SQLite](../apps/features/virtual_partner/backend/memory.py#L1411)。异常处理仅覆盖 `StoreError`，数据库异常可能留下 `running` 记录，[下一次发言](../apps/features/virtual_partner/backend/memory.py#L1291)仍会被阻止。[主视图](../apps/features/virtual_partner/frontend/ChatWorkspace.vue#L298)发出发送事件就清空草稿，另一窗口占用共享会话导致请求被拒时，用户还可能丢失输入。

**改进与验收**　提交成功再报告完成，数据库失败时保留可恢复状态。按话题和请求 ID 确认发送后再清空对应草稿。模拟写入失败、智能面板与主页同时发送、切换话题和迟到确认，验证不误清新草稿、失败可见、恢复后可继续对话。

<a id="v05"></a>

#### V05 · P2 · 静态分析 · 调度、执行、持久化与平台访问混杂

> **[阶段 C 已实施](#stage-c)**　聊天、调度、行为和平台访问已拆分，保留 SQLite 单一写入者。以下为修复前记录。

`PartnerRuntime` 同时处理聊天、调度、模型、平台行为和线程。[B 站账号](../apps/features/virtual_partner/backend/bilibili_account.py#L97)、[AcFun 账号](../apps/features/virtual_partner/backend/acfun_account.py#L127)、[内容读取](../apps/features/virtual_partner/backend/bilibili.py#L56)、[媒体读取](../apps/features/virtual_partner/backend/bilibili_media.py#L52)的连接、超时和内容处理有重叠，各自还存在协议差异。

**改进与验收**　V01–V04 先固定行为。保留 `PartnerBrain` 对 SQLite 的写入权，拆出聊天执行、统一调度、行为执行和平台适配。先在插件内复用连接限制、总时限与有界读取，账号凭据、响应解析、外发策略仍归各适配器。用离线替身覆盖拒绝目标、超时、响应超限、凭据隔离、终止与恢复。

### 5.3 桌宠工坊

<a id="s01"></a>

#### S01 · P0 · 已复现 · 未知文件版本被当作空数据写回

> **[阶段 A 已验证](#stage-a)**　仅缺失文件允许初始化，版本异常与损坏文件拒写。以下为修复前记录。

[项目索引](../apps/features/companion_studio/backend/service.py#L168)和[渠道配置](../apps/features/companion_studio/backend/providers.py#L93)将未知版本等异常与文件缺失合并处理。后续[创建项目](../apps/features/companion_studio/backend/service.py#L371)或[保存渠道](../apps/features/companion_studio/backend/providers.py#L130)会把默认结构连同新记录写回。

| 临时文件及前置条件 | 调用 | 实际观察 |
|---|---|---|
| `projects.json`，合法 JSON、`schemaVersion=2`、已有条目 | 使用合成小图片创建项目 | 版本变为 1，仅剩新项目，旧索引记录消失 |
| `free_providers.json`，合法 JSON、`schemaVersion=2`、已有条目 | 保存不带新 Key 的配置 | 版本变为 1，旧渠道记录消失 |

复现直接调用业务层。未验证宿主允许不兼容 `dataSchema` 的包切换。此处关注插件内部文件版本，包级兼容检查无法代替文件级校验。

**改进与验收**　仅文件不存在时初始化。未知版本、损坏内容、字段类型错误均保留原件并给出恢复提示。旧版迁移需明确支持。保存前复核版本，失败后比较原始字节及已有记录。用同一组样例检查其他插件的持久化入口，未验证前不推定存在同样缺陷。

<a id="s02"></a>

#### S02 · P1 · 已复现 · 生产凭据接口与测试替身不一致

> **[阶段 A 已验证](#stage-a)**　已切换到真实 `put/get` 接口并补齐配置失败时的凭据回滚。以下为修复前记录。

[FreeProviderStore](../apps/features/companion_studio/backend/providers.py#L139)使用 `save(ref, key)`、[读取时](../apps/features/companion_studio/backend/providers.py#L181)使用 `load(ref)`。[WindowsSecretStore](../apps/framework/worker/opendesk_worker/secrets.py#L64)提供 `put(secret) → ref`、`get(ref)`、`has`、`delete`。[FakeVault](../apps/features/companion_studio/tests/test_studio.py#L33)实现了业务方假设的接口。

**隔离复现**　临时目录、真实适配器、虚构非空 Key。保存抛出 `AttributeError: 'WindowsSecretStore' object has no attribute 'save'`。独立套件 16 项通过。读取分支的不匹配由静态分析确认。

**改进与验收**　使用真实接口返回的引用，配置提交成功后再删除旧引用，提交失败时清理新引用。测试替身受公共接口约束。补充真实适配器的保存、读取、更换、清除及写配置失败回滚，校验日志不含明文。

<a id="s03"></a>

#### S03 · P1 · 静态分析 · 关闭和多文件发布之间缺少可靠的完成确认

> **[阶段 B 已实施](#stage-b)**　发布记录关联目录身份，关停等待写入线程，重开时按项目索引恢复。以下为修复前记录。

[close](../apps/features/companion_studio/backend/service.py#L160)请求取消后没有完整等待后台线程结束。[动作提交](../apps/features/companion_studio/backend/service.py#L629)有普通异常下的备份处理，进程在多个文件替换之间退出仍可能留下不完整版本。

**改进与验收**　关闭时停止新任务、请求取消并等待写入阶段完成。提交前保存可恢复记录，以完整版本切换作为生效点。模拟取消、替换中断、重启和重复恢复，旧版或新版至少有一套完整可用，用户可见的项目索引和产物一致。

<a id="s04"></a>

#### S04 · P2 · 静态分析 · 上传会话、生成和导出混在同一服务

> **[阶段 C 已实施](#stage-c)**　已分离上传、生成和发布，补充长度核对、单次接管、中止和回收。以下为修复前记录。

[上传开始](../apps/features/companion_studio/backend/service.py#L260)校验声明大小，但会话仅保存上限及已写字节。[完成阶段](../apps/features/companion_studio/backend/service.py#L309)没有对照最初声明的总字节数。中途放弃、结束后继续追加以及残留文件需要明确处理。

**改进与验收**　把上传、生成、发布拆成可单测的职责，前端 [StudioApp.vue](../apps/features/companion_studio/frontend/StudioApp.vue)对应拆分预览、参数和导出。保存声明长度，明确完成、消费、中止与过期状态。覆盖少传、多传、重复结束、完成后追加和重启清理，禁止清理已被任务接管的文件。

### 5.4 UE Launcher

<a id="u01"></a>

#### U01 · P2 · 已复现记录键差异，展示影响为静态分析 · 编辑器构建状态可能取错配置

> **[阶段 B 已实施](#stage-b)**　编辑器构建状态按当前配置取回执，缺失时显示未知。以下为修复前记录。

[构建选项](../plugins/ue-launcher/backend/ue_launcher/recipes.py#L63)支持 `DebugGame`。[回执](../plugins/ue-launcher/backend/ue_launcher/receipts.py#L56)按可执行文件路径和配置区分，已验证相同路径、不同配置得到不同键。差异本身符合设计。风险出在[扫描目标](../plugins/ue-launcher/backend/ue_launcher/catalog.py#L223)采用 `Development`，[状态查询](../plugins/ue-launcher/backend/ue_launcher/service.py#L207)使用原目标，而[启动面板](../plugins/ue-launcher/integrations/opendesk/frontend/LaunchPanel.vue#L113)允许覆盖构建配置，状态仍绑定原目标。

**改进与验收**　构建、保存回执、查询和展示使用同一个有效配置。准备只有其中一种配置回执的相同路径样本，来回切换、加载预设及重新扫描，不得借用另一种配置的结果。未实际编译 UE 工程或实测面板。

### 5.5 作品管理器

保留[独立应用边界](../plugins/media-manager/AGENTS.md)、串行写入、资源扫描分代发布和工作区互斥。`integrations/opendesk` 负责宿主适配，归档和资料一致性仍归业务应用。独立应用入口、页签和托管弹窗分别验证，继续兼容 `nimda-workspace` 和 `nimda.*`。

<a id="m01"></a>

#### M01 · P1 · 静态分析 · 归档提交成功后回读失败，调用方可能只看到整体失败

> **[阶段 B 已实施](#stage-b)**　提交后回读失败保留回执并阻止重放。原 5 条快捷方式用例已在[桌面集成验收](#desktop-acceptance)通过。以下为修复前记录。

[复制或移动并登记](../plugins/media-manager/apps/composition/backend/media_manager_app/intake.py#L128)成功后，[回读验证](../plugins/media-manager/apps/composition/backend/media_manager_app/intake.py#L419)先于结果构造。如果验证抛错，[外层计划](../plugins/media-manager/apps/composition/backend/media_manager_app/intake.py#L233)可能没有缓存已提交结果。移动路径已有文件回执，缺口在于对调用方表达提交事实。

**改进与验收**　提交后立即保存计划 ID、作品身份、提交状态和回执，再独立记录验证、快捷方式和清理结果。验证失败应显示“已提交，待核对”，阻止重复归档和后续清理。使用临时作品库分别模拟复制与移动，提交后注入读取异常，重复查询和执行同一计划不得再次移动或写入数据库。

<a id="m02"></a>

#### M02 · P1 · 静态分析 · 自动重连与工作区切换相互冲突

> **[阶段 B 已实施](#stage-b)**　下次启动可切换工作区，加载成功后才保存新选择。以下为修复前记录。

[启动](../plugins/media-manager/integrations/opendesk/nimda_opendesk/controller.py#L170)自动连接上次选择，[连接后界面](../plugins/media-manager/integrations/opendesk/frontend/main.ts#L76)隐藏输入。当前工作区有效时，停用再启用仍可能回到 A。[配置流程](../plugins/media-manager/integrations/opendesk/nimda_opendesk/controller.py#L241)在新应用接管成功前就保存选择。

**改进与验收**　提供断开或下次启动切换入口。待写任务结束、锁移交且新工作区加载成功后才提交新选择。以 A、B 两套临时目录验证 A 有效时切 B、B 加载失败、目录冲突和重启，不得误写另一资料库。独立启动另测显式路径与已有桌面配置的优先级。

<a id="m03"></a>

#### M03 · P2 · 静态分析 · 暮霭柔暗主题在适配层被过滤

> **[阶段 B 已实施](#stage-b)**　五种配色、弹窗同步及重开通过隔离验证。以下为修复前记录。

[宿主 SDK](../apps/framework/module-sdk/src/index.ts#L35)包含 `dusk`，[Python 适配层](../plugins/media-manager/integrations/opendesk/nimda_opendesk/security.py#L157)和[页面桥接](../plugins/media-manager/integrations/opendesk/nimda_opendesk/bootstrap.js#L105)仅接受另外四种配色。

**改进与验收**　同步两端枚举、样式映射与测试。验证五种主题在嵌入页、托管弹窗、重开页面和运行中切换时一致，未知主题仍走明确的拒绝或兼容策略。实际渲染尚未检查。

<a id="performance"></a>

## 6. 运行成本、兼容性与历史清理

以下性能项先记录同一硬件、窗口大小、主题、页签数和空闲时长下的基线，再决定是否改实现。本次没有测得功耗、帧率、网络提速或体积收益。

<a id="e01"></a>

#### E01 · P3 · 待测量 · 静态资源服务的周期唤醒

> **[阶段 D 已实施](#stage-d)**　静态服务按事件接收连接，限制并发，停机等待在途请求。以下为修复前记录。

[StaticServer](../apps/framework/desktop/src-tauri/src/module_packages/static_server.rs#L87)使用独立线程，在非阻塞接收返回 `WouldBlock` 后休眠 15ms，连接在该线程串行处理。仅统计实际启动了该服务的实例。先比较 0、1、多个实例下的线程唤醒、空闲 CPU、资源加载尾延迟和退出时长。收益明确再尝试事件驱动监听与有界并发，回归路径限制、CSP、身份前缀和停机释放。

<a id="e02"></a>

#### E02 · P2 · 待测量 · 多源检查串行等待

> **[阶段 D 已实施](#stage-d)**　每轮最多并发检查三个来源，结果保持原顺序，旧轮次失效，缓存先裁剪再写入。以下为修复前记录。

[每轮检查](../apps/framework/desktop/src-tauri/src/module_packages/catalog.rs#L1078)已共用一个 HTTP 客户端，[循环结束](../apps/framework/desktop/src-tauri/src/module_packages/catalog.rs#L1157)最多持久化一次缓存，随后才裁剪条目。可改进点是跨轮复用、慢源阻塞和裁剪顺序。先修 H07，再用一个慢源、三个快源及失效源测总耗时和首个可用结果。试验有界并发，保留源优先级、ETag、来源绑定、代理变更及离线语义。裁剪后再保存，旧轮次不得覆盖新设置。

<a id="e03"></a>

#### E03 · P2 · 待测量 · 宿主光场与指针事件

> **[阶段 D 已实施](#stage-d)**　隐藏时不排帧，运行中响应减少动态效果，工作台指针位置每帧最多写入一次。以下为修复前记录。

[光场](../apps/framework/frontend/src/components/LumenBackdrop.vue#L321)使用动画帧循环，[指针处理](../apps/framework/frontend/src/App.vue#L667)更新根样式。插件不透明时，宿主导航等区域仍可能可见。先用性能记录比较透明、实底、窗口最小化和减少动态效果四种场景。仅在光场完全不可见时暂停，指针更新按帧合并。核对帧回调、GPU 时间、样式重算和恢复首帧，避免切回闪烁。

<a id="e04"></a>

#### E04 · P2 · 待测量 · 后台页面保活与轮询

> **[阶段 D 已实施](#stage-d)**　DSH 和 T3 按协商暂停后台展示轮询，保留 MCP 和业务任务。以下为修复前记录。

[宿主](../apps/framework/frontend/src/App.vue#L725)用 `v-show` 保留 iframe，文档可见性不能独立表示页签前后台。[DSH](../plugins/deepseek-harness/integrations/opendesk/frontend/App.vue#L654)和 [T3](../plugins/t3-code/integrations/opendesk/frontend/App.vue#L660)都有 1.5 秒展示状态轮询，另有独立的 [MCP 轮询](../plugins/deepseek-harness/integrations/opendesk/frontend/App.vue#L266)。

**改进与验收**　SDK 以可选能力协商通知初始可见性及变化，沿用 [generation 的字符串类型](../apps/framework/module-sdk/src/index.ts#L43)，忽略旧会话通知。仅暂停或降低展示类轮询，回到前台立即刷新。测量 IPC 次数及恢复延迟，验证新旧宿主与插件组合、后台 MCP 请求、运行中任务和智能陪伴均不受影响。

<a id="e05"></a>

#### E05 · P4 · 静态分析 · 历史样式、示例与旧入口

> **[阶段 D 已实施](#stage-d)**　清理旧布局和无人引用的资源，保留旧配置读取，组合根接管示例预览。以下为修复前记录。

[工作台样式](../apps/framework/frontend/src/workbench-styles.css)、[个性化样式](../apps/framework/frontend/src/personalization.css)及 [lumen.css](../apps/framework/frontend/src/lumen.css)含旧风格选择器。基线文件 `ExpeditionMap.vue:38`内部仍引用资源，是否可删取决于组件入口。`ModuleFrame` 与 `core/discovery.ts`还涉及开发示例和依赖规则豁免。

**改进与验收**　先核实动态入口、测试、示例和历史设置兼容。决定保留或迁移示例后成组清理。保留旧配置反序列化。比较 `build:web` 产物，在五种主题、磨砂开关和桌宠窗口下复核显示，避免按匹配行数直接删除。

<a id="e06"></a>

#### E06 · P4 · 静态分析 · 规范和辅助脚本提示滞后

> **[阶段 D 已实施](#stage-d)**　同步五套主题及 Python 辅助命令，增加一致性测试。以下为修复前记录。

[协作规则](../AGENTS.md)、[架构说明](architecture.md)和[包契约](module-packages.md)仍列四种配色。[Python 入口](../scripts/python.mjs#L41)的错误提示未列出工坊测试。建议跟随 M03 核对开发规则和帮助文案，统一 `ocean`、`sakura`、`light`、`dusk`、`dark`，验证帮助选项与实际入口一致。

<a id="plan"></a>

## 7. 实施计划与验收顺序

优先级描述风险，阶段描述依赖和执行顺序。阶段 A–D 均先补回归测试再修复行为，阶段 D 另对照同一负载测量。下表保留各阶段原定范围和退出条件，现行验证结果以第 8 节为准。原三阶段估时未覆盖新增故障场景，暂不沿用。

| 阶段 | 工作范围与建议分工 | 依赖和退出条件 |
|---|---|---|
| A · 已实现并通过本地回归 | 工坊 [S01](#s01)、[S02](#s02) 与测试 [G05](#g05)。宿主和两款 Web App [W01](#w01)。虚拟伙伴 [V01](#v01)、[V02](#v02) | [验证记录](#stage-a)覆盖原件不变、凭据可用、禁用零调用、撤权零新执行、未知结果不重发。未执行发布或部署 |
| B · 版本与安装 · [已实施](#stage-b) | 包契约 [H05](#h05)、[G01](#g01)，下载与联网 [H06](#h06)、[H07](#h07)，安装与确认 [H01](#h01)、[H02](#h02) | 先统一可接受输入，再测下载和导入。目录发布恢复通过后，再做首次打开前重启、连续切换与旧数据兼容测试 |
| B · 宿主与工程工具 · [已实施](#stage-b) | 宿主 [H03](#h03)、[H04](#h04)、[H08](#h08)，工程 [G02](#g02)、[G03](#g03)、[G04](#g04) | 与安装修复并行。验证同名导航、多窗口身份、模型删除失败恢复、注册失败零残留，以及两种模板的生成与冻结 |
| B · 插件任务 · [已实施](#stage-b) | DSH 与 T3 [W02](#w02)、[W03](#w03)，伙伴 [V03](#v03)、[V04](#v04)，工坊 [S03](#s03) | 先测启动、取消和安装失败，再验独立窗口移交。伙伴与工坊分别注入数据库写入、任务中断和产物替换故障 |
| B · 插件数据与界面 · [已实施](#stage-b) | 作品管理器 [M01](#m01)、[M02](#m02)、[M03](#m03)，UE [U01](#u01) | 先验归档回执与工作区互斥。主题传递和 UE 配置查询可独立回归。同一计划不得重复提交，同一路径的构建结果不能串用 |
| C · 提取公共实现 · [已实施](#stage-c) | 宿主 [H09](#h09)、[H10](#h10)、[H11](#h11)。两款 Web App [W04](#w04)。虚拟伙伴 [V05](#v05)。工坊 [S04](#s04) | 对应的 A、B 阶段回归用例先通过。按单一职责分批迁移。分别验证旧 IPC、独立冻结包、空工作台、窗口接管和业务数据格式，确认宿主没有引入业务依赖 |
| D · 测量和清理 · [已实施](#stage-d) | [E01](#e01)、[E02](#e02)、[E03](#e03)、[E04](#e04)、[E05](#e05)、[E06](#e06) | 性能基线可提前采集。实施前明确目标指标，对照相同场景复测。无显著收益可保留实现。示例引用与兼容策略确认后再清理，补齐主题和使用文档 |

### 7.1 产品选择与适用条件

| 涉及编号 | 建议默认方案 | 需要重新评估的条件 |
|---|---|---|
| H05 | 已采用。当前包版本保持三段数字，预发布使用渠道区分 | 需承载带后缀的正式发布链时再全链路扩展 |
| V01 | 已采用。聊天后整理遵循行为开关、安静时间和预算 | 若单独提供自动整理，应有独立设置和明确调用提示 |
| W04 | 已采用。共享源码，按插件分别冻结和回归 | 引入公共运行时依赖前另评估多版本兼容与离线分发 |
| G02、E05 | 已采用。保留目录和稳定包身份，开发示例由组合根按需加载，移除框架内的旧入口和豁免 | 示例若需演示实际安装、升级或 Worker 生命周期，改用独立测试包 |

建议按问题编号记录后续决议、负责人、关联变更和验收证据。每项先记录失败条件，再附修复后结果。尚未验证的场景保留原证据标签。

Windows 安装器的文件归属、失败回滚和中断恢复按[专项计划](#install-plan)另行实施。I01–I13 不并入原 39 项，也不计入 A–D 的通过结果。

<a id="validation"></a>

## 8. 验证记录与未覆盖范围

<a id="stage-a"></a>

### 8.1 阶段 A · 2026-12-16 本地验证

**范围**　仅 `S01`、`S02`、`G05`、`W01`、`V01`、`V02`。各条路径先补回归测试，在原实现上确认失败后再改生产代码。下列结果针对本地工作区，原评审的风险级别和复现记录保留供对照。没有实施阶段 B、C、D。

| 编号 | 先在旧实现观察到的失败 | 修复与复测结果 |
|---|---|---|
| [S01](#s01) | 未知文件版本、损坏结构及提交前改变版本时，读写没有被可靠拒绝 | [工坊文件读取](../apps/features/companion_studio/backend/storage.py#L15)仅在缺失时初始化。项目和渠道文件校验版本及字段，提交前再次检查。拒写后原件字节保持不变，项目索引写入失败时回收本次新建素材 |
| [S02](#s02) | 移除错误的 FakeVault 后，生产适配器调用 `save/load` 报 `AttributeError` | [凭据提交](../apps/features/companion_studio/backend/providers.py#L141)改用 `put/get`，写入失败回收新引用，写入成功后清理旧引用。用临时目录、虚构 Key 和真实 Windows DPAPI 测试读写、更换、清空、回滚及错误脱敏 |
| [G05](#g05) | 模拟默认脚本调用，工坊后端套件调用次数为 0 | [默认检查](../scripts/check.mjs#L2)现调用 1 次，[现有 CI](../.github/workflows/check.yml#L34)通过同一入口运行。工坊套件由 16 增至 24 项并全部通过。另模拟无 FFmpeg 环境，视频用例明确跳过 |
| [W01](#w01) | 两个桥清空后仍能取出旧业务请求。先部分撤权再重授同名工具，模拟等待审批的写请求和已准备的读请求均到达临时目标 Worker，合计 2 次 | [宿主授权](../apps/framework/desktop/src-tauri/src/module_packages/tools.rs#L821)每次变更都更新版本并拒绝过期审批。SDK 与两个插件透传原授权版本，清退未派发业务请求，保留启用的元工具和已派发请求的真实回执。[目标 Worker 计数回归](../apps/framework/desktop/src-tauri/src/module_packages/tools.rs#L1362)中旧请求由 2 降至 0，新授权读请求成功 1 次 |
| [V01](#v01) | 禁用、仅手动及安静时间仍可触发整理。每日限额为 1 时两条路径可启动 2 次 | [阈值与定时调度](../apps/features/virtual_partner/backend/memory.py#L1647)共用启用检查和原子预算预留。禁用场景无自动执行，允许时仅消费一次额度，桌面模式继续由原有时钟调度 |
| [V02](#v02) | 模拟生成期间撤权、取消、换号仍可提交。发送响应丢失或回查失败后重启可重复提交 | [最终发送准入](../apps/features/virtual_partner/backend/bilibili_account.py#L1363)复核账号、凭据、授权、额度和任务状态。[SQLite 回执](../apps/features/virtual_partner/backend/memory.py#L824)按账号与事件 ID 在提交前记录意图。阻止场景为 0 次提交，已受理或结果未知的同一事件在重启后没有第二次提交 |

**补测发现与处理**　首轮默认检查在虚拟伙伴的两个新增用例处失败。模拟提交后中断，重开时缺少待核对提示。模拟回查返回未知状态，批次仍继续提交下一条。已补齐两种处理和换号后的授权重置，核对提示通过行为结果和日志返回。最终以修复后的整轮结果为准。

| 最终本地检查 | 结果 |
|---|---|
| `npm run check` | 通过，含版本一致性检查、版本测试 67 项、类型检查、架构检查（209 个源文件）、前端 221 项和框架 Worker 27 项。下列插件套件也由此入口执行 |
| 工坊与虚拟伙伴 | [工坊后端](../apps/features/companion_studio/tests/test_studio.py) 24 通过。[行为调度](../apps/features/virtual_partner/tests/test_brain_and_behaviors.py#L328)与[收件箱](../apps/features/virtual_partner/tests/test_bilibili_account.py#L114)等伙伴测试共 85 项，82 通过，3 项可选原生 DSH 运行时测试跳过 |
| DSH、T3 与 UE | DSH 前端 5、后端 36 通过。T3 前端 5、后端 23 通过。UE 26 通过，1 项交互式桌面测试跳过。均由默认检查运行 |
| `npm run desktop:test` | Rust 测试编译成功，104 通过、2 忽略（独立进程子测试入口、冻结包原生窗口验证）。目标为隔离的本地计数 Worker，写审批通过准备及确认两个步骤模拟，未操作原生对话框 |
| W01 分层联测 | [DSH](../plugins/deepseek-harness/tests/test_mcp_bridge.py#L68)、[T3](../plugins/t3-code/tests/test_mcp_bridge.py) 的 MCP 测试分别 7、6 项通过，已计入各自后端套件。另用临时探针检查 Worker 注册与参数、两个 Vue 组件的授权同步、撤权顺序、旧版本透传、缺版本拒绝和同步失败后的宿主撤权。通过真实 SDK、MessageChannel、PackageFrame 和模拟桌面适配器验证新旧握手与授权版本传递。 |

**使用与验证边界**

- W01 的完整保证需要宿主和两个相应插件都更新。新版调用插件在旧宿主上拒绝建立业务授权。旧插件沿用原协议，无法自动获得新队列语义。撤权不能撤回已开始执行的调用。
- V02 限于 B 站收件箱自动回复。已提交但结果不明时需人工核对，若后续仍拉到原事件会再次提示。回执表是本地增量结构，旧插件无法识别新增回执。没有使用真实账号、外部发帖或真实模型。
- S02 保留同一渠道留空 Key 沿用原凭据的既有行为。更改服务地址前应先清除旧 Key 或明确更换凭据，避免后续主动生成时把旧凭据带到新地址。未对外发起验证。
- 本次未执行冻结包构建、发布构建、桌面多窗及真实原生审批、远端 CI。前端变更限于协议和操作逻辑，未进行桌面主题目视验证。作品管理器不在阶段 A 范围，未重新运行其独立套件。

<a id="stage-b"></a>

### 8.2 阶段 B · 2026-12-16 本地验证

**范围**　21 项，沿用阶段 A 工作区。各条线先增加回归测试并执行，再修改对应实现。下表的“修复前”区分旧代码实际失败与缺少新接口导致的测试无法编译或加载。后者只说明原实现缺少可测试的契约，不能据此推断真实用户损失或越权。第 3–5 节保留评审基线的原始证据。

#### 版本、分发和安装

| 编号 | 修复前 | 当前行为与回归证据 |
|---|---|---|
| [H05](#h05) | 索引会接受无法打包、安装的带后缀模块版本 | [索引](../scripts/catalog.mjs)与[桌面解析](../apps/framework/desktop/src-tauri/src/module_packages/catalog/document.rs)只接受三段数字。覆盖稳定版、数字 beta、排除预发布、拒绝 `beta.2` 和 `beta.10`、同版本异摘要。本地回环源走通数字 beta 下载、导入与单独选择，下载本身不启用插件。 |
| [G01](#g01) | 同一批样例在 JS、Rust 与前端转发得到不同结果，保留方法可到达转发层 | [共用样例](../tests/fixtures/package-contract.json)覆盖中文标签、ID、版本、方法、数据版本、旧包和两种 API。还核对默认设置、SDK 和样式中的枚举。[JS](../tests/versioning/package-contract.test.mjs)与[前端](../tests/frontend/package-contract.test.ts)验证入口差异，导入端保留不兼容包的诊断 |
| [H06](#h06) | 建目录失败后 ID 未释放，重复 ID 和取消时序用例失败。两处界面都没有区分取消请求是否受理 | [下载实现](../apps/framework/desktop/src-tauri/src/module_packages/catalog/download.rs)区分接收、取消和提交。异步写入，阻塞式校验和提交移到独立线程。回环源覆盖重名、目录失败、校验时取消、进入提交后拒绝取消、错误摘要、同长度落盘内容被替换、替换失败与缓存复用。检查终态、旧文件和临时文件。[两个界面](../tests/frontend/download-cancel.test.ts)均以原任务结果为准，迟到确认不覆盖结果 |
| [H07](#h07) | 仅手动且缓存为空时，自动检查实际访问了本地假源 | [定时器](../apps/framework/frontend/src/core/packages.ts)随设置重建或撤销。回环源累计请求次数依次为冷启动 0、点击检查 1、换镜像后被动刷新 1、关闭后显式检查 1、恢复定时 2。主动添加源时的地址探测单独处理 |
| [H01](#h01) | 发布目录与回执、注册表之间注入失败后，重开不能正确收尾 | [导入与恢复](../apps/framework/desktop/src-tauri/src/module_packages/store.rs)先留原件和安装意图，重开或再次导入时复核来源包、身份、摘要、文件清单和已有回执。中断解压清理本次暂存，已发布的合法内容只补登一次，原选择不变。修改过的目录、未知目录、错误回执与损坏原件均不自动接管 |
| [H02](#h02) | 已确认 A、选 B 未打开就重启，无法还原 A | [会话](../apps/framework/desktop/src-tauri/src/module_packages/activation.rs)与[回退](../apps/framework/desktop/src-tauri/src/module_packages/rollback.rs)仅在当前会话就绪时更新最近确认版本。重启后首次打开失败、B 未就绪又改选 C、加载超时均覆盖。无确认记录、旧包损坏或数据版本不兼容时不强制恢复。打开阶段回退会通知目录刷新 |

#### 宿主和开发工具

| 编号 | 修复前 | 当前行为与回归证据 |
|---|---|---|
| [H03](#h03) | 合成包与内置页同名可通过准入。原代码没有独立路由接口，新测试初次加载失败 | [路由](../apps/framework/frontend/src/core/navigation.ts)区分内置目标和插件 ID。新建、登记保留五个内置名称。Rust 实际安装五个合成包，重建管理器后逐个打开并确认就绪。[前端](../tests/frontend/package-navigation.test.ts)重载目录后仍按 ID 定位。两套配色各 31 次点击，内置页触发 0 次插件挂载，同名插件各挂载 1 次。未发现单独的历史收藏存储入口 |
| [H04](#h04) | 原顺序先删模型，缺少可注入设置失败的接口。新增测试最初编译失败 | [命令](../apps/framework/desktop/src-tauri/src/commands/companions.rs)先持久化默认选择，原目录在此之前保持可用。再由[模型仓库](../apps/framework/desktop/src-tauri/src/companion_store.rs)写删除记录、改名、清理，缩小设置仍引用已移走目录的窗口。注入读写失败保持原件，通知失败后重开与重试仍有有效默认状态。只有匹配删除记录的暂存目录可清理，其他模型及同前缀未知目录保留 |
| [H08](#h08) | 两层校验不一致，新增请求检查接口在旧版不存在，初次编译失败 | [命令矩阵](../apps/framework/desktop/src-tauri/src/commands/command_boundary_tests.rs)核对 24 个命令与主窗、桌宠、菜单、智能面板、辅助窗、未知窗口。依据现有能力清单验证合法来源、额外字段、缺字段及空令牌。授权和会话存活仍由业务入口复核，保留合法跨窗口设置读取。没有扩大能力清单 |
| [G02](#g02) | 直接引用 `plugins` 和经 Python 包名导入均漏报 | [边界检查](../scripts/check-boundaries.mjs)解析相对路径、仓库路径和 Python 搜索路径，识别插件归属。TS、Vue、Python、Rust 反向依赖样例拦截，组合根样例通过。仍限静态可解析依赖 |
| [G03](#g03) | 不存在的档位报错后仍改变定义和公开清单 | [登记命令](../scripts/plugin-ops.mjs)改用[源码映射](../config/module-sources.json)，默认仅本地登记。先校验目标、路径、别名、清单与档位，再暂存写入。无效输入及在最后一份配置替换处注入失败时，所有配置与脚本字节不变。成功重复登记无重复项。回滚覆盖可捕获的写入错误，未模拟多文件写入时整机掉电 |
| [G04](#g04) | 外部模板注册表只有三个业务方法，缺少 Web App 能力。无效声明也能留下目录 | [生成器](../scripts/new-plugin.mjs)创建目录前先校验声明。外部模板有[本机只读预览服务](../scripts/webapp-template.py)，使用随机路径，响应重复停机请求。[测试](../tests/versioning/plugin-registration.test.mjs)在临时项目生成两种模板，校验 HTTP 预览、私有登记、Vite 构建、PyInstaller 冻结、身份匹配和停机。未改变真实公开清单及档位 |

#### 插件任务、数据与界面

| 编号 | 修复前 | 当前行为与回归证据 |
|---|---|---|
| [W02](#w02) | 暂停在进程创建与登记之间，或回调尚未结束时，可提前报告停机完成或允许移交 | [DSH](../plugins/deepseek-harness/tests/test_task_lifecycle.py)与[T3](../plugins/t3-code/tests/test_task_lifecycle.py)在启动前登记线程及停止信号。用同步屏障控制创建前、创建后未登记、退出待收尾三个时点。超时报 `SHUTDOWN_PENDING`，线程退出前保留目录锁 |
| [W03](#w03) | 目录异常、线程启动失败后安装状态残留。旧目录清理失败还可能误报成功 | [T3 安装](../plugins/t3-code/backend/t3_code/supervisor.py)统一结束安装状态。权限、目录冲突、线程失败、取消、清理失败后可重试。清理失败不激活，已安装后刷新失败保留安装结果并提示。W02、W03 定向测试 DSH 8 项、T3 11 项通过 |
| [V03](#v03) | 重开 SQLite 后仍显示 `running` | [恢复逻辑](../apps/features/virtual_partner/backend/memory.py)在新实例取得独占权后记为 `interrupted`，保留预算、来源和已有外发回执。旧线程未退出时仍持锁。反复重开只追加一次中断记录，允许后续手动执行 |
| [V04](#v04) | 注入 SQLite 写失败仍报告完成，面板占用导致主页草稿误清 | [回复提交](../apps/features/virtual_partner/backend/chat.py)落库后报告完成，持续失败时主视图和面板显示原因。恢复后先处理残留状态。[会话回归](../tests/frontend/virtual-partner-app.test.ts)覆盖话题切换、拒绝、迟到确认和编辑新草稿，复用请求 ID 更换内容时拒绝确认 |
| [S03](#s03) | 关停可早于写入收尾，替换中断后产物与索引不一致。补测发现过期恢复记录会误处理已换目录 | [工坊服务](../apps/features/companion_studio/backend/service.py)停止接单并等待写线程。[发布](../apps/features/companion_studio/backend/publication.py)先准备完整动作目录，以项目索引提交为生效点。注入提交前后中断，重开和重复恢复均保有完整版本。目录身份不符时拒绝恢复并保留现场 |
| [M01](#m01) | 临时库实际复制和移动成功后注入回读错误，旧实现向调用方抛出整体失败 | [归档](../plugins/media-manager/apps/composition/backend/media_manager_app/intake.py)提交后先保留结果，回读失败返回 `committed_unverified` 并阻止快捷方式和后续清理。[三条回归](../plugins/media-manager/integrations/mcp/tests/test_intake.py)覆盖复制、移动、回执索引写失败。同会话重复查询或执行不再次提交。重启后旧计划失效，保留原媒体回执及成功写入的最小历史索引供核对 |
| [M02](#m02) | 已连接 A 时缺少主动切换入口，加载 B 前就可能写入新选择 | [工作区选择](../plugins/media-manager/integrations/opendesk/nimda_opendesk/controller.py)使用一次性“下次启动切换工作区”，停用再启用时选择。B 接管成功后才写配置，保存失败仍保留当前实例锁。测试覆盖切换、加载失败、锁冲突、重启和独立启动显式路径冲突 |
| [M03](#m03) | `dusk` 被 Python 拒绝并由页面过滤，样式映射缺失。补测发现暗色按钮前景色不合适 | [页面桥](../plugins/media-manager/integrations/opendesk/nimda_opendesk/bootstrap.js)与[适配器](../plugins/media-manager/integrations/opendesk/nimda_opendesk/security.py)接受五种主题，未知主题继续拒绝。嵌入、弹窗和重开均有回归。隔离 Chrome 验证五种配色与磨砂、透明开关的 20 个组合，检查深浅色按钮和文字 |
| [U01](#u01) | 只有 Development 回执，切到 DebugGame 仍可显示最新 | [状态查询](../plugins/ue-launcher/backend/ue_launcher/service.py)按有效配置返回回执，保留原默认字段。[面板](../plugins/ue-launcher/tests/launch-panel.test.ts)缺少目标配置回执时显示未知。服务定向 4 项、Vue 2 项通过，浏览器验证预设、重新扫描与反复切换 |

#### 最终验证与限制

| 检查 | 结果 |
|---|---|
| `npm run check` | 通过。版本一致性、类型检查、架构检查通过，版本与工具测试 98 项、宿主前端 235 项通过。另跑 `node scripts/check-boundaries.mjs --self-test` 通过，扫描 211 个源码文件 |
| 默认套件中的插件和 Worker | Worker 27 项、工坊 27 项、DSH 前端 5 项和 Python 44 项、T3 前端 5 项和 Python 34 项通过。伙伴 89 项中通过 86 项，跳过未配置原生 DSH 的 3 项。UE 前端 2 项通过，Python 28 项中通过 27 项，跳过需交互桌面的 1 项 |
| `npm run desktop:test`、`npm run desktop:check` | Rust 120 项通过，0 失败，2 项按原配置忽略。桌面开发配置编译检查通过，未构建宿主安装包 |
| H06 存储锁竞争 | [取消回归](../apps/framework/desktop/src-tauri/src/module_packages/catalog/tests.rs)在另一线程独占安装存储锁时发起下载并取消，解锁前已收到唯一的 `cancelled` 终态，回环源请求为 0。开发测试构建单独复跑 5 次，参数校验至取消受理为 30.3–51.5 µs，至任务返回为 91.4–260.7 µs。样本仅覆盖后端调用，不含 WebView、IPC 传输或界面渲染，未设性能阈值 |
| 临时模板构建 | 设置 `OPENDESK_TEST_FREEZE=1` 后执行 `node --test tests/versioning/plugin-registration.test.mjs`，5 项通过。构建对象仅为临时模板，未更新业务包版本、分发清单或实际安装目录 |
| 作品管理器独立验证 | **完整套件未全部通过。** `npm run test:media-manager` 在 `test_group_rename.py` 停止。沿用相同隔离方式继续逐文件跑完，Python 137 个文件中 134 个通过（按文件计，含用例跳过），另 3 个文件有 5 条用例失败。JS 语法检查 79 个文件、测试 41 个文件全部通过，M01 新增的 3 条归档回归通过 |
| 快捷方式环境失败 | `test_group_rename.py` 1 条、`test_intake.py` 3 条、`test_title_rename.py` 1 条。创建 Windows `.lnk` 时 PowerShell `Add-Type` 报 `A required privilege is not held by the client`，单独调用也复现。未调整系统权限，未跳过或削弱原断言。后续[桌面集成验收](#desktop-acceptance)已复核通过 |
| 界面与故障注入边界 | 隔离 Chromium 用临时数据和模拟宿主桥检查 `ocean`、`dark` 下的导航、伙伴草稿、工作区切换入口和 UE 预设。作品管理器另测五种配色。浅色 `ocean` 部分按钮的文字对比度估算为 4.09–4.32∶1，保留现有浅色样式，未做完整无障碍验收。进程与落盘中断采用同步屏障、注入错误或构造中间状态。未实测断电、原生桌面窗口联动、真实 UE 启动、在线账号、外部 AI、远端 CI 或发布流程 |

**兼容性**　H02 读取旧 `registry.json` 时不推断旧版本已经就绪。新宿主首次确认后会写入可选的 `confirmed`。旧宿主严格拒绝未知字段，直接降级宿主读取含该字段的注册表会失败。插件版本回退与宿主降级是两项独立操作。

<a id="stage-c"></a>

### 8.3 阶段 C · 2026-12-16 本地验证

**范围与顺序**　沿用阶段 A、B 工作区，仅处理下列 6 项。先运行相关基线，再补测试并在原实现上执行，最后分批迁移。拆分期间新发现的时序和文件占用问题也先补回归。下表区分原实现已通过的兼容性约束与测试实际复现的错误。第 3–5 节保留原评审证据，新增复现不能用于推断用户已发生数据损失。

#### 宿主框架

| 编号 | 修复前证据 | 实施与复核 |
|---|---|---|
| [H09](#h09) | 分段读取、帧长边界、断线及 Web App 在途停机用例固定了原行为。隔离 Python Worker 向 stderr 先写空行再写 220 万字节，原宿主停止排空，后续请求报 `WORKER_DISCONNECTED` | [共用传输](../apps/framework/desktop/src-tauri/src/managed_io.rs)负责受管启动、请求限长、保留分段响应和持续排空 stderr。[框架 Worker](../apps/framework/desktop/src-tauri/src/worker.rs)超时停止进程，测试写入计数为 1。[Web App](../apps/framework/desktop/src-tauri/src/module_packages/runtime.rs)停机时继续读取在途回复。握手、超时处置和停机仍分别决定 |
| [H09](#h09) 落盘 | 设置与注册表都有临时文件替换逻辑。新增测试验证原有落盘字节、中文内容、目标冲突和原件保留 | [单文件写入](../apps/framework/desktop/src-tauri/src/atomic_file.rs)统一独占创建临时文件、刷盘、同目录替换和失败清理。[安装意图](../apps/framework/desktop/src-tauri/src/module_packages/store.rs)仍负责跨文件恢复。目录发布的额外复现见下文 |
| [H10](#h10) | Rust 基线 120 通过、2 忽略。新增 [71 个 IPC 名称快照](../apps/framework/desktop/src-tauri/src/commands/command_boundary_tests.rs)和[锁竞争及回退](../apps/framework/desktop/src-tauri/src/module_packages/tests.rs)测试，拆分前均通过 | 分五批迁移[命令适配](../apps/framework/desktop/src-tauri/src/commands/mod.rs)、[窗口事件](../apps/framework/desktop/src-tauri/src/window_events.rs)、[索引解析](../apps/framework/desktop/src-tauri/src/module_packages/catalog/document.rs)与[来源](../apps/framework/desktop/src-tauri/src/module_packages/catalog/sources.rs)、[下载](../apps/framework/desktop/src-tauri/src/module_packages/catalog/download.rs)、[激活](../apps/framework/desktop/src-tauri/src/module_packages/activation.rs)与[回退](../apps/framework/desktop/src-tauri/src/module_packages/rollback.rs)。逐批执行桌面编译检查与 Rust 测试。注册表、每模块锁和会话仍由同一管理器持有。名称快照属于源码检查 |
| [H11](#h11) | 前端基线 235 项通过。首批 4 条新增测试均复现错误，涉及工作台保存失败不回滚、迟到保存覆盖新预览、目录响应倒序覆盖及卸载后仍发送就绪通知 | 拆出[设置与预览](../apps/framework/frontend/src/core/use-shell-settings.ts)、[包更新](../apps/framework/frontend/src/core/use-package-updates.ts)及[导航](../apps/framework/frontend/src/core/use-navigation.ts)。[HostAdapter](../apps/framework/frontend/src/core/host.ts)由 7 组能力接口组合，保留旧调用方式与同名包语义 |
| [H11](#h11) 异步交错 | 拆分中又复现离开后返回同一页签弹出旧结果、无关设置通知覆盖待保存外观、慢启动时回放旧桌宠状态、订阅错误被刷新清除及关闭提示后仍弹窗 | [11 条生命周期回归](../tests/frontend/shell-lifecycle.test.ts)使用真实 Vue 生命周期与可控宿主替身，覆盖空工作台、切换、关闭提示和联网、卸载、失败恢复与订阅重试。启动完成前不响应聚焦扫描 |

#### 插件与共享源码

| 编号 | 修复前证据 | 实施与复核 |
|---|---|---|
| [W04](#w04) | 两插件原有授权及任务回归 32 项通过。新增同一组移交测试后，各出现 1 项失败、1 项异常。旧探测返回后仍能越过移交启动服务。二次激活确认接管后，若未轮询状态，原页签无法收回目录 | 共用 [MCP 授权与队列](../plugins/_shared/python/mokudesk_webapp/mcp_bridge.py)、[任务](../plugins/_shared/python/mokudesk_webapp/tasks.py)、[移交](../plugins/_shared/python/mokudesk_webapp/handoff.py)及[独立窗口控制](../plugins/_shared/python/mokudesk_webapp/desktop_control.py)。启动前复核所有权，确认独立端激活后即记录接管。认证、代理、探活、安装仍归各插件。[相同故障用例](../plugins/_shared/tests/webapp_contract.py)在两边分别执行，定向回归合计 40 项通过 |
| [V05](#v05) | 原后端 86 通过、3 跳过。旧实现接受可解析但截断的 AcFun 响应、从超限网页取封面、放行非法 CDN 端口 | [运行时](../apps/features/virtual_partner/backend/runtime.py)装配[聊天](../apps/features/virtual_partner/backend/chat.py)、[调度](../apps/features/virtual_partner/backend/scheduler.py)、[行为](../apps/features/virtual_partner/backend/behaviors.py)和平台适配。SQLite 仍由 `PartnerBrain` 写入。[传输](../apps/features/virtual_partner/backend/transport.py)复用地址解析并发限制、目标检查、时限与有界读取。账号凭据、解析和外发规则分开。[9 条离线回归](../apps/features/virtual_partner/tests/test_transport.py)覆盖拒绝目标、超时、截断、超限、凭据隔离、Range、停流与恢复 |
| [S04](#s04) | 原后端 27 项通过。新增用例复现少传、多传、未完成即消费、重复结束、完成后追加和临时文件残留。前端新增 7 条中 4 条在旧实现失败，包括回执串会话和卸载后仍创建项目 | 拆出[上传](../apps/features/companion_studio/backend/uploads.py)、[生成](../apps/features/companion_studio/backend/generation.py)、[发布](../apps/features/companion_studio/backend/publication.py)。[前端](../apps/features/companion_studio/frontend/StudioApp.vue)分离参数、预览、导出和[传输](../apps/features/companion_studio/frontend/upload.ts)。声明、累计和实际长度必须相符，匹配的任务只能接管一次。[后端 12 条](../apps/features/companion_studio/tests/test_upload_sessions.py)及[前端 7 条](../tests/frontend/companion-studio-upload.test.ts)回归覆盖中止、接管、线程启动失败、过期、崩溃与重开 |

**工坊兼容性**　[方法清单](../apps/features/companion_studio/manifest.json)新增 `studio.upload.abort`，保留原方法及项目、导出格式。未接管的上传空闲满 30 分钟，下一次操作触发回收。已接管文件留给任务结束时释放。重启清理仅处理可取得独占锁的旧工作目录及可识别的临时文件，无所有权标记的历史文件继续保留。详见[上传与任务接管](companion-assets.md)。

#### 冻结包、升级与窗口移交

| 验收点 | 实测结果与边界 |
|---|---|
| 独立分发 | DSH `0.6.3`、T3 `0.3.1` 分别构建本地 `.ndpkg`，检查包内文件、摘要及 PyInstaller 归档。两包各携带 4 个共享模块，无另一插件或测试代码依赖。冻结验证中发现 DSH 启动类型判断漏迁，补齐后重新冻结并复测。宿主不导入共享插件包 |
| Windows 目录发布 | 首次 T3 移交测试在安装目录重命名时出现系统错误 5，另一次在准备独立缓存时也出现错误 5。另补回归，用 Windows 句柄占用目录 2.3 秒，原 2 秒等待超时报错 32。篡改源文件也复现校验失败后遗留暂存目录。两条在修复前均失败。测试确认了短时占用的处理缺口，未定位现场占用者 |
| 处理策略 | [安装](../apps/framework/desktop/src-tauri/src/module_packages/store.rs)和[独立缓存](../apps/framework/desktop/src-tauri/src/module_packages/standalone.rs)共用目录发布逻辑。仅在 Windows 错误 5、32、33 时重试重命名，等待预算 5 秒。既有安装目标仍报冲突，已有缓存须重新核验。失败时仅清理本次创建的暂存目录，保留清理错误。未放宽目录权限或重放整个导入。两条回归通过 |
| 并发发布 | 新增故障注入，在目标检查之后、重命名之前创建另一份目录并返回 `AlreadyExists`。修复前错误直接上抛，修复后复查目标并交给调用方区分安装冲突和缓存校验。验证两份内容均未被覆盖，篡改缓存仍会拒绝使用。此项模拟并发时序 |
| 安装与升级 | 两款均通过 `frozen_web_app_upgrade_preserves_data_and_session_ownership`。以 `0e2f360` 源码在临时副本标记为 `0.0.1` 冻结旧包，模拟同一 ID 和数据版本升级。使用独立临时存储，逐包核对摘要、导入后旧选择不变、显式切换后旧令牌失效，以及重开后新选择和数据标记保留。该旧包仅用于模拟升级 |
| 独立窗口与锁 | 两款均通过 `frozen_application_survives_host_shutdown`。Rust 测试宿主执行停机并释放模块管理器后，按子进程 PID 核验原生 WebView2 窗口仍可见、独立端已就绪且本地 Node 模拟服务仍在运行，随后正常关闭测试窗口。另以独立进程验证移交期间仅一个数据锁持有者、重开只读、归还后可重新持锁及配置字节不变 |
| 静态页签与数据 | 虚拟伙伴、工坊分别用临时副本构建 Vite 前端并冻结 Worker，解包后验证握手、停机和重启。伙伴可读取行为状态。工坊用合成 PNG 验证少传拒绝、中止、完整上传、重复完成拒绝、创建项目及重启读取 |

#### 阶段 C 最终验证与限制

| 检查 | 结果 |
|---|---|
| 源码、版本与类型 | `npm run check` 通过，含 `version:check`、`typecheck`、架构扫描。另跑 `node scripts/check-boundaries.mjs --self-test` 通过。[边界检查](../scripts/check-boundaries.mjs)覆盖 274 个源码文件，含共享 Python 包及两款插件的后端，禁止框架直接导入插件私有实现。仅验证静态依赖规则 |
| 默认自动化 | 版本与工具 98、宿主前端 253、Worker 27、工坊后端 39 项通过。DSH 前端 5 和后端 48、T3 前端 5 和后端 38 项通过。伙伴通过 95 项，未配置原生 DSH 运行时跳过 3 项。UE 前端 2、后端 27 项通过，需要交互式桌面的 1 项跳过。定向回归已计入对应套件 |
| Rust 与桌面编译 | `npm run desktop:test` 129 通过、0 失败、3 默认忽略。两项需指定冻结包的测试已按上表分别为两款插件单独运行，另一项为所有权回归调用的子进程入口。`npm run desktop:check` 通过 |
| 构建与界面 | `npm run build:web` 通过，输出到独立临时目录。Chrome 在 `ocean`、`dark` 下检查宿主与工坊的控件和文字。宿主用模拟桌面桥及插件容器验证空工作台、五个同名插件与内置页切换、订阅失败重试，每种配色各执行 31 次点击。原生 WebView2 验证范围仅为上表两款独立窗口 |
| 未覆盖 | 未构建或安装正式宿主安装包，未用完整桌面宿主做多窗口联动。未连接真实上游、在线账号或外部 AI，未跑远端 CI。未重跑作品管理器独立套件，当时遗留的 5 条快捷方式用例已在[后续验收](#desktop-acceptance)复核通过 |

未更改宿主或插件版本、`hostApi`、`dataSchema` 及分发清单。测试包仅在隔离目录中使用，不能用同 ID、同版本的不同摘要覆盖已安装包。阶段 C 完成时尚未实施阶段 D。

<a id="stage-d"></a>

### 8.4 阶段 D · 2026-12-16 本地验证

基线为本地完成阶段 C 后、各项改动前的实现。先加回归用例并记录失败，再修改实现并按相同负载复测。第 6 节保留初审时的优先级与证据类型。以下数据区分真实回环请求、浏览器模拟和虚拟时钟，不能外推为整机功耗或线上延迟。

#### E01、E02 · 静态服务与多源索引

Windows 调试构建，本机回环，优化前后各三轮，表中取中位数。静态服务预热后空闲 2 秒，再轮转发出 64 次串行 4 KiB GET。多源强制检查使用一个 240 ms 慢源、三个各 40 ms 快源、一个等 80 ms 后返回 HTTP 503 的失效源，每次响应关闭连接。

| 观测项 | 改动前 | 改动后 |
|---|---:|---:|
| E01 · 0 / 1 / 4 个实例空闲时 `accept` 返回次数 | 0 / 108 / 401 | 0 / 0 / 0 |
| E01 · 1 / 4 个实例 GET p95（ms） | 24.928 / 24.046 | 1.320 / 1.191 |
| E01 · 1 / 4 个实例空闲退出（ms） | 15.627 / 47.584 | 0.442 / 1.388 |
| E01 · 一条请求头不完整时另一 GET 耗时（ms） | 2,000.390 | 24.648 |
| E02 · 并发来源峰值 | 1 | 3 |
| E02 · 第一份索引解析且校验完成（ms） | 260.54 | 53.58 |
| E02 · 整轮报告返回（ms） | 516.72 | 263.01 |

- **E01 已复现。** 原实现空闲轮询，残缺请求会阻塞后续请求。新增测试首次 3 项失败。[静态服务](../apps/framework/desktop/src-tauri/src/module_packages/static_server.rs)改用套接字就绪和停机信号唤醒，每实例最多两个请求，保留路径、身份前缀和 CSP 校验。停机等待在途读写，半包场景仍约 201 ms。追加断连测试后修正了接收阶段把连接中止、重置当成永久故障的问题。最终单轮复测三种实例数的空闲返回均为 0，连续取消四次后正常 GET 通过。
- [静态服务测试](../apps/framework/desktop/src-tauri/src/module_packages/static_server/probes.rs)含单独运行的 Windows 探针。空闲返回数只反映应用的接收循环。进程 CPU 对照自身波动 0–62.5 ms，计时粒度不足以量化节能。未测操作系统所有线程的调度唤醒次数。
- **E02 已复现。** 旧响应可覆盖新镜像，离线检查会残留已移除的缓存，旧错误也会跟随新地址。另用真实存储锁复现了缓存提交后仍返回失效报告。[索引检查](../apps/framework/desktop/src-tauri/src/module_packages/catalog.rs)按轮次取消旧查询，来源有界并发，镜像仍依次尝试。按原优先级汇总，ETag 绑定实际地址，先裁剪再统一保存，返回前再次确认轮次。客户端每轮按需创建并共享，不跨轮保留代理配置。前端仍一次接收完整报告，表中第一份索引的时间只在 Rust 内部可见。
- [索引回归](../apps/framework/desktop/src-tauri/src/module_packages/catalog/tests/rounds.rs)新增 7 项，整个索引套件 16 项通过。另复现了正常取消误报失败，以及用户在检查过程中忽略版本后横幅重现。[前端](../apps/framework/frontend/src/core/use-package-updates.ts)只过滤明确的旧轮取消，按最新已保存设置显示宿主与插件的忽略状态。清空忽略列表可恢复提示。[宿主生命周期测试](../tests/frontend/shell-lifecycle.test.ts)共 15 项通过。

在已配置的 Rust 构建环境下可分别复跑两项探针。计时值用于相同负载对照，回归断言检查行为和并发边界。

```powershell
cargo test --locked --offline --manifest-path apps/framework/desktop/src-tauri/Cargo.toml --lib module_packages::static_server::probes::measure_static_servers -- --ignored --exact --test-threads=1 --nocapture
cargo test --locked --offline --manifest-path apps/framework/desktop/src-tauri/Cargo.toml --lib module_packages::catalog::tests::rounds::mixed_sources_keep_priority_and_limit_concurrency -- --exact --test-threads=1 --nocapture
```

#### E03、E04 · 页面显示与后台工作

- **E03 已复现。** [光场测试](../tests/frontend/lumen-backdrop.test.ts)与宿主指针测试合计 5 项先失败。原来初始隐藏仍排帧，打开后修改减少动态效果无效，120 次指针移动产生 240 次样式写入。现在[光场](../apps/framework/frontend/src/components/LumenBackdrop.vue)最多保留一个待执行帧，隐藏时取消，恢复、换色与调整尺寸时重绘。减少动态效果时保持静态。[工作台](../apps/framework/frontend/src/App.vue)仅在指针光效可见时处理每帧最后一个位置，同一用例写入 2 次。
- 隔离 Chrome 使用真实 WebGL2 和模拟宿主，在工作台上覆盖透明或实底区域。每种场景 12 帧、每帧 20 次指针事件，每次强制读取渐变样式。两种场景的坐标写入都从 480 降到 24，观测到的渐变变化均从 240 降到 12。导航仍可见，两种场景均保留 12 次绘制。模拟隐藏 5 帧时新旧实现都无绘制，坐标写入从 200 降至 0。恢复后下一帧均绘制 1 次。运行中切至减少动态效果时，新实现静态重绘一次，随后 12 帧的连续绘制由 12 次降到 0。
- WebGL 计时查询各 15 个有效样本，中位数分别为 0.0670 和 0.0673 ms，未见明确单帧 GPU 收益。样式变化次数不等于浏览器内部重算次数。单次恢复观测 15.6 / 17.2 ms，不据此判断闪烁或帧率。隐藏和减少动态效果通过测试事件模拟，未验证原生窗口最小化。
- **E04 已复现。** 宿主与 SDK 的 5 项新增用例中 3 项先失败，DSH 和 T3 各有 6 项新增用例、各 5 项先失败。[主页面](../apps/framework/frontend/src/components/PackageFrame.vue)与 [SDK](../apps/framework/module-sdk/src/visibility.ts)通过[可选能力](module-packages.md#module-visibility)协商初始状态和变更。旧端未协商时沿用既有行为，旧会话通知无效。保留 iframe、首次初始化、在途业务任务及独立 MCP 轮询，不改变智能陪伴调度。
- [共用模拟测试](../plugins/_shared/tests/webapp-visibility.ts)以虚拟时钟运行 30 秒，以下均为**每款插件**发往模拟桥的调用数。安装进行中，前台的状态 / 日志 / MCP 查询保持 20 / 20 / 75，后台由 20 / 20 / 75 降至 0 / 0 / 75。安装在后台完成的场景由 20 / 1 / 75 降至 0 / 0 / 75。固定切换时点下，返回前台到发起首次状态请求由 1,500 ms 降至同一时刻。未测真实进程往返耗时。

#### E05、E06 · 兼容性与维护入口

- **E05 静态核查和构建实测。** 核对导入、动态入口、测试和旧配置读取后，移除不再加载的旧风格规则、`expedition.css`、`ExpeditionMap.vue` 和专用 WebP。后两者本来就未进入 Web 产物。保留 11 个历史风格值到 Lumen 的兼容读取，Rust 设置回归通过。移除框架内闲置的 `core/discovery.ts` 和反向依赖豁免，保留 `ModuleFrame` 与示例。由[组合根](../apps/composition/frontend/dev-example.ts)按开发开关加载，隔离浏览器已看到示例且桌面按钮禁用。生产构建即使显式设置示例开关也未包含该入口。
- 同一 `npm run build:web` 下 CSS 从 206,750 降至 156,214 字节（约 −24.4%，gzip 36.39 → 28.95 kB），JS 从 426,351 增至 427,456 字节，HTML 和六张 PNG 合计大小不变。五套主题分别开关磨砂，对比工作台、桌宠组件各 10 组及设置页 1 组。关闭过渡动画并校验、对齐 Vue 构建生成的作用域标识后，21 组中抽取的 22 项计算样式均无差异。检查了浅色和深色截图，未验证原生桌宠窗口点击穿透或逐像素一致性。
- **E06 已复现。** [维护测试](../tests/versioning/maintenance.test.mjs)先检出旧样式、缺失的配色说明、未接通的开发示例和 Python 帮助不全。协作规则及开发文档统一为 `ocean`、`sakura`、`light`、`dusk`、`dark`。[Python 入口](../scripts/python.mjs)按同一模式表生成帮助，包含工坊测试，帮助和非法参数均不依赖 Python 探测。最终 4 项通过。

#### 阶段 D 最终验证与限制

| 检查 | 本地结果 |
|---|---|
| 版本、类型和边界 | `npm run check` 包含版本校验、版本与工具 102 项、类型检查、架构扫描。另跑 `node scripts/check-boundaries.mjs --self-test` 通过，扫描 276 个源码文件 |
| 自动化 | 宿主前端 266、Worker 27、工坊 39 项通过。DSH 前端 11、后端 48 项通过，T3 前端 11、后端 38 项通过。伙伴 95 项通过、3 项缺原生 DSH 运行时跳过。UE 前端 2、后端 27 项通过、1 项需交互桌面跳过。定向测试与默认套件不重复计数 |
| Rust 与构建 | `npm run desktop:test` 142 通过、0 失败、4 默认忽略，其中静态服务诊断已另跑。两项冻结包用例及一个子进程入口默认忽略。`npm run desktop:check`、`npm run build:web` 通过。DSH 和 T3 包装页分别通过 Vite 生产模式内存构建 |
| 未覆盖 | 未重跑作品管理器独立套件，5 条 Windows 快捷方式用例已在[后续验收](#desktop-acceptance)补测。未重做冻结包、安装升级、原生多窗口联动、真实代理切换或外网验证。未使用真实账户、私人数据或外部 AI，未运行远端 CI |

本阶段没有更改宿主与插件版本、`hostApi`、`dataSchema` 或公开分发范围。未进行安装或发布。

<a id="desktop-acceptance"></a>

### 8.5 桌面集成验收 · 2026-12-16

**结论**　阶段 B 的 5 条 Windows 快捷方式用例均已通过。隔离安装文件升级、两个测试插件同时运行、工坊冻结 Worker 后台任务、临时宿主与打包版宿主中断恢复均通过。安装器登记失败仍报成功的问题已修复。[三项遗留复核](#desktop-recheck)中的[智能面板就绪与窗口复用](#smart-panel-recheck)已在解锁桌面通过。[安装登记复核](#windows-registration-recheck)补齐了隔离环境的正向读写证据。真实当前用户的卸载列表仍待验证。

首轮使用 Windows x64 工作区源码，在独立目录构建宿主、前端、冻结 Worker、便携包和 NSIS 安装包。每组用独立的应用数据目录，升级和恢复在组内复用原目录。桌面运行隔离 WebView2 数据，关闭远端索引自动检测。测试包未加入[分发清单](../config/distribution.json)，未更改版本、系统权限或正式安装，未使用私人资料、真实账号或外部 AI。

#### 先复核作品管理器的 5 条遗留用例

原实现使用 PowerShell `Add-Type` 动态编译，创建真实 `.lnk` 时再次报 `A required privilege is not held by the client`。在临时作品库重复原断言，保留真实 Windows Shell 读写。

| 入口 | 原用例复测 | 结果 |
|---|---|---|
| [分组改名](../plugins/media-manager/apps/features/catalog-library/tests/test_group_rename.py) | 受管快捷方式替换及原位重定向 | 1/1 通过 |
| [MCP 归档](../plugins/media-manager/integrations/mcp/tests/test_intake.py) | 合集显式选择与共享、改组后复制及建链、多版本与同卷移动 | 3/3 通过 |
| [MCP 标题改名](../plugins/media-manager/integrations/mcp/tests/test_title_rename.py) | 选定标题再只改大小写，保留来源和旧名检索 | 1/1 通过 |

#### 本轮新增缺陷与回归

以下问题均先在旧实现上观察失败并补回归，再修复并重跑。保留原 39 项编号和风险基线。

| 场景 | 修复前证据 | 修复与验证 |
|---|---|---|
| Windows 快捷方式 | 动态编译失败，批量读取异常或漏行时缺少明确的逐项失败信息 | [存储层](../plugins/media-manager/apps/framework/backend/work_catalog_yaml/storage/windows_shortcuts.py)改用限时子进程中的 `Shell.Application`，写入后回读目标并排他改名，读取按路径报告失败。[3 条新增回归](../plugins/media-manager/apps/framework/tests/test_storage_windows_shortcuts.py)验证 Unicode 实际读写、子进程失败、损坏或缺失记录 |
| 深目录只改大小写 | 34 字符目录换成 47 字符中转名后，子文件路径增至 261 字符，第二次改名和回退均可能失败 | [分组](../plugins/media-manager/apps/features/catalog-library/backend/catalog_library/group_rename.py)与[标题](../plugins/media-manager/apps/features/catalog-library/backend/catalog_library/title_rename.py)共用同目录且不长于原名的临时名，拒绝冲突。新增 3 条回归覆盖嵌套标题、分组回滚和第二步失败后复原。同深度原用例通过 |
| 原生桌宠菜单 | 打包版在取全局光标位置时报告 `failed to get cursor position`，菜单无法打开 | [菜单定位与回归](../apps/framework/desktop/src-tauri/src/companion_menu.rs)仅在读取失败时记告警并使用桌宠窗口中心，继续按缩放和工作区边界定位。窗口位置也不可用时返回错误。重建后命中降级日志，菜单就绪、复用和边界检查通过 |
| 工坊生成与重新抠图 | 强退旧冻结 Worker 后，原有 11 个产物摘要未变，但生成进度 75% 时的原图和两帧共 17,941 字节未回收。新增[进程回归](../apps/features/companion_studio/tests/test_upload_sessions.py)在两种任务上均失败 | [任务服务](../apps/features/companion_studio/backend/service.py)把暂存目录放在[上传会话](../apps/features/companion_studio/backend/uploads.py)的进程锁保护下。下次启动仅回收有归属标记且锁已释放的暂存内容。活跃进程和旧版无标记目录保留。新冻结包连续 3 轮通过 |

#### 安装升级、多插件与运行时恢复

| 验收项 | 实测结果与适用范围 |
|---|---|
| 首轮宿主文件安装和升级 | 使用本节登记修复前的模板。校验本地 1.7.0 便携归档，使用本轮构建的 1.8.0。以当前 Tauri NSIS 模板和独立测试产品标识分别封装两套原始文件，跳过快捷方式和 WebView2 下载。隔离安装 1.7.0、同目录显式 `/UPDATE` 到 1.8.0，再次启动。各版本安装文件逐项核对 SHA-256，日志依次为 1.7.0、1.8.0、1.8.0，三次 Vue 挂载、IPC、Worker 往返及停机通过 |
| 跨版本状态 | 每次安装文件校验完成后另放入测试清单和包。首轮卸载后外加的 5 个测试包留在隔离缓存。工坊、虚拟伙伴、`test-lab`、`test-extra` 4 个 ID 的选择及启停状态保留。新版清单默认启用 `test-lab 1.1.0`，旧选择仍为禁用的 1.0.0。版本和回执各由 4 增至 5，重启无重复。4 份数据标记摘要、深色主题、磨砂、关闭远端检测和忽略版本设置保留 |
| 默认工作台与多插件 | 打包宿主起始清单为空。真实 WebView2 页签与冻结 Worker 完成往返，`test-lab` 从 1.0.0 切到 1.1.0 再回退，旧会话被拒。1.2.0 页面握手超时后恢复已确认的 1.0.0，2.0.0 不兼容原包保留且不执行，禁用后调用被拒。全程 `test-extra` 的 PID 和令牌不变。这里同时运行的是两个测试插件，四个 ID 的安装记录不代表四个插件同时运行 |
| 原生窗口 | 辅助窗与所属页签使用同一 Worker 和令牌，关闭不停止 Worker，重开创建新一代窗口，切换所属版本关闭旧窗。桌宠显隐、重开、缩放、模式切换、菜单复用、过期请求拒绝均通过。未做透明度像素检查 |
| 工坊后台任务 | [冻结包验收](../apps/features/companion_studio/tests/frozen_acceptance.py)使用合成图片和真实 stdio 协议。生成中能响应探活，成功结果可解码为 6 帧 512×512 APNG。进度至少 75% 时请求取消，等待实际取消终态，原摘要与修订不变。并发动作一项完成、一项取消。忙时停机、未结束上传、强退后重启清理、重新抠图到 384×384 均通过。每轮使用 3 个 Worker 进程 |
| 临时宿主异常退出 | [Windows 进程回归](../apps/framework/desktop/src-tauri/src/module_packages/tests/crash_recovery.rs)使用实际 `ModuleManager`、临时宿主和测试 Worker。1.2.0 已发布但尚未写入插件注册表时中断宿主，Worker 与子进程在 5 秒内释放独占锁。重启只补记一次，1.1.0 仍未确认，重试加载失败后回到已确认的 1.0.0。再重启核对 3 份回执及原数据，定向连续 3 轮通过 |

<a id="desktop-recheck"></a>

#### 三项遗留验收复核 · 2026-12-16

| 验收项 | 上轮受阻原因和本轮排查 | 本轮结论 |
|---|---|---|
| Windows 安装登记 | 初次隔离安装虽复制了文件，NSIS 同进程诊断确认 `WriteRegStr` 失败，`SHCTX` 与 `HKCU` 均读回空值，安装器却返回成功。当前执行环境允许读取 `HKCU\Software` 和卸载登记父键，两个注册表视图申请创建子键均返回 Windows 错误 5。只读对照能找到两处父键 | **已修复误报成功，真实正向登记受阻。** 更新后的隔离首装和覆盖测试均在复制宿主前以 73 退出。旧版文件未被替换，未产生新登记。次日的[正向复核](#windows-registration-recheck)单列私有注册表与真实用户结果 |
| 智能面板就绪与复用 | 用相同 1.8.0 宿主和虚拟伙伴 1.12.6 冻结包复测。开始时 Windows 通知状态为 5，面板阶段日志出现“锁屏/勿扰态”，结束时为 1。单独复测前后均为 1，握手、控制、快照、停机正常，`Companion panel chat not ready` 仍可复现 | **12 月 16 日受阻，次日[单独复测通过](#smart-panel-recheck)。** [宿主保护判断](../apps/framework/desktop/src-tauri/src/companion_panel.rs#L68)在系统报告用户不在场时阻止打开。[该状态](https://learn.microsoft.com/en-us/windows/win32/api/shellapi/ne-shellapi-query_user_notification_state)也可能来自屏保或非活动会话，不能确定锁屏原因。[前端状态回归](../tests/frontend/smart-panel-lifecycle.test.ts)用模拟 IPC 验证恢复后打开聊天、收起、切至动态、再次受保护时隐藏、恢复后手动重开，面板只读一次初始状态。未将模拟结果计作原生窗口复用通过 |
| 打包版宿主强退 | 同一份 EXE 用 `Start-Process` 再次在创建宿主日志前返回“操作已被用户取消”。直接创建子进程后正常启动。证据仅定位到启动方式差异。原脚本等待 Worker 启动时，选择记录可能尚未写入 | **连续 3 轮通过。** [强退回归](../tests/desktop/crash-recovery.ps1)等待选择已落盘，核实父子关系和各包摘要对应的路径，仅终止本次创建的宿主。两个受管 Worker 均在 5 秒内退出。同目录重启后前端、IPC、探活及停机通过 |

**强退后的状态**　`test-lab` 选定 1.2.0、已确认 1.0.0。另一插件 `test-extra` 已启动 Worker，尚未打开页面，仍未确认。重启前后 `registry.json` 摘要一致，4 个版本、5 份回执和对应包原件、两份数据标记全部保留。重启用 `--smoke-test` 初始化宿主，未主动重开失败页签。重新打开并报告加载失败后回退的证据来自上表临时宿主测试。

**安装器回归**　[登记测试](../tests/desktop/nsis-registration.py)在旧模板上复现真实拒写仍成功、模拟错误版本仍成功。随后接入 [Tauri 配置](../apps/framework/desktop/src-tauri/tauri.conf.json)与 [NSIS 检查](../apps/framework/desktop/src-tauri/installer-hooks.nsh)。测试使用随机产品标识，未运行正式产品安装器，未更改系统安全策略、权限或正式安装。

| 运行方式 | 实际检查及结果 |
|---|---|
| 默认严格模式 | 检查真实当前用户安装位置、卸载登记字段及清理。本机首装返回 73，严格模式报告失败，不自动切换模拟 |
| `--expect-denied` | 在真实拒写环境中保留隔离目录下 1.7.0 的 EXE，再用 1.8.0 尝试覆盖。预检返回 73，旧文件摘要不变，目录内无新增文件。该负向用例通过 |
| `--fixture-ini` | 仅在测试模板中用 INI 文件代替登记读写，跳过 Windows 写权限预检并保留安装后回读。1.7.0 安装、1.8.0 不传 `/D` 的 `/UPDATE` 自动找回目录、字段检查、卸载清理通过 |
| `--fixture-bad-version` | 模拟登记版本为 0.0.0，安装后回读返回 74，测试产品可卸载。这是当时复制后未回滚的结果，当前行为见[第 3 步](#install-step-3) |

**复跑入口**　使用本地可信的已打包宿主和安装模板。强退需要空随附清单及下文生成的五个测试包。面板需 Windows 允许交互，保留系统保护逻辑。登记脚本需 Windows x64、Python 3.11 及 Tauri 的 NSIS 构建工具，默认执行真实登记，失败时不会自动降级。所有[登记模式](releasing.md#registration-modes)互斥。

```text
pwsh -NoProfile -File tests/desktop/crash-recovery.ps1 -Executable <MokuDesk.exe> -Sha256 <宿主摘要> -Fixtures <测试包目录>
node tests/desktop/smoke.mjs <MokuDesk.exe> --companion-only <virtual-partner-版本.ndpkg> <伙伴包摘要>
python tests/desktop/nsis-registration.py --template <生成的installer.nsi> --previous <旧便携包.zip> --previous-sha256 <旧归档摘要> --current <新便携目录> --current-sha256 <新宿主EXE摘要>
```

**复核检查**　`npm run check` 共 668 项通过、4 项环境跳过（虚拟伙伴 3 项、UE 1 项）。宿主前端由 266 增至 267 项，含定向复跑的 37 项面板及桌宠测试。类型、版本、架构边界自测和桌面编译检查通过，Rust 144 通过、5 默认忽略。打包版默认工作台、插件、桌宠三组通过。沿用同一 Release 宿主，在隔离构建副本中重打 NSIS 包，确认包含新的检查脚本。未重新冻结全部插件或复跑作品管理器，未测试真实断电、六个业务插件同时运行或真实数据迁移。

<a id="smart-panel-recheck"></a>

#### 智能面板单独复测 · 2026-12-17

**通过，3/3 轮。** Windows 桌面已解锁，每轮开始和结束时通知状态均为 5。使用 1.8.0 Release 宿主、虚拟伙伴 1.12.6 冻结包和独立的应用及 WebView2 数据目录。桌宠保持启用，主动任务暂停，远端检测关闭。各轮均收到伙伴快照并正常停止 Worker，未触发聊天发送或菜单就绪事件。

| 轮次 | 聊天显示 | 聊天隐藏 | 动态显示 | 动态隐藏 |
|---|---:|---:|---:|---:|
| 1 | 8916958 | 8916958 | 8916958 | 8916958 |
| 2 | 7802922 | 7802922 | 7802922 | 7802922 |
| 3 | 4395084 | 4395084 | 4395084 | 4395084 |

表中数字为原生窗口句柄（HWND）。每轮单独启动进程，四个检查点均要求窗口存在、句柄相同，可见性依次为真、假、真、假。两个视图打开时还核验了原生窗口无边框、当前视图快照和桌宠快捷聊天就绪。隐藏由宿主调用，未模拟人工点击关闭按钮。

**排查与回归**　旧 `--companion-only` 入口首次在桌宠菜单就绪阶段超时，尚未执行智能面板检查。原样重跑通过，另用 Windows 只读观察确认同一测试进程的句柄 4132940 连续两次显示和隐藏。菜单超时原因未确定，未改菜单实现。旧验收仅比较窗口总数，无法排除销毁后重建。先补[四步断言](../tests/desktop/smoke.mjs#L93)，旧打包宿主即使返回 `smartPanelReadyAndReused=true` 也会因缺少句柄记录而失败。再更新[宿主验收逻辑](../apps/framework/desktop/src-tauri/src/companion_smoke.rs#L13)，等待伙伴快照就绪，单独执行面板流程并逐步读取窗口句柄和可见性。未更改正式面板行为或系统安全策略。

**复跑**　使用包含本次验收改动的 Windows 宿主。原 `--companion-only` 仍覆盖桌宠菜单，单独验收面板使用下列命令。

```text
node tests/desktop/smoke.mjs <MokuDesk.exe> --panel-only <virtual-partner-版本.ndpkg> <伙伴包SHA256>
```

本次离线重编 Release 宿主并沿用已验证的前端资源和冻结包。版本检查和脚本语法检查通过，面板相关前端测试 9 项、Rust 测试 5 项通过。未重跑全套检查、安装登记或强退验收。

<a id="windows-registration-recheck"></a>

#### Windows 安装登记正向复核 · 2026-12-17

**结论**　隔离测试包在 Windows 私有应用注册表中完成了首次安装、原目录升级和卸载清理。真实 `HKCU` 仍在首装预检时拒绝访问。要验收当前用户的“已安装的应用”列表，仍需在允许该安装器登记的 Windows 环境中运行带 `--verify-apps-list` 的[交互检查](#registration-followup)，核对列表新增、版本更新和卸载后消失。

**环境对照**　Agent 默认沙箱使用不同身份。在获准的桌面环境中，PowerShell 进程内的 .NET 和 `RegOpenKeyExW` 都能以创建子键权限打开两个父键。Python 请求同样权限时，`HKCU\Software` 和 `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall` 在两个视图均返回 Windows 错误 `5`，查询值可读。Agent 分别用 PowerShell、Python 启动同一只读 NSIS 探针，均在检查 `Software` 时收到错误 `5` 并退出 `73`。普通终端对照记录相同。默认严格模式用随机产品实跑，首装退出 `73`，未复制宿主或产生登记。**拒绝现象不限于 Agent 沙箱**，现有证据无法确定具体限制来源。未改系统安全策略、注册表权限或正式安装。

**隔离方法**　[登记测试](../tests/desktop/nsis-registration.py)增加独立的 `--private-hive` 模式。仅在测试包的安装和卸载初始化阶段通过 [RegLoadAppKeyW](https://learn.microsoft.com/en-us/windows/win32/api/winreg/nf-winreg-regloadappkeyw) 打开独立文件，用 [RegOverridePredefKey](https://learn.microsoft.com/en-us/windows/win32/api/winreg/nf-winreg-regoverridepredefkey) 将各自进程的 HKCU 指向该文件。两段初始化代码的只读探针均在标记匹配时返回 `0`，不匹配时返回 `75`。保留实际 NSIS 权限预检、登记读写和安装后回读。观察脚本在安装前、每次安装后及卸载后检查真实 HKCU 均无该随机产品的发布者键和卸载项。

| 步骤 | 私有注册表实测 |
|---|---|
| 首装 1.7.0 | 仅首次传 `/D` 指定隔离目录。64 位和 32 位视图均读到版本 1.7.0，安装位置记忆正确，主程序摘要与旧归档中的 EXE 一致 |
| 升级 1.8.0 | 传 `/UPDATE`，不传 `/D`，自动找回原目录并替换主程序。两个视图均读到 1.8.0。两次都逐项核对名称、版本、发布者、主程序名、带引号的安装路径和卸载命令 |
| 普通卸载 | 按已登记的卸载路径执行 `/S`，主程序、卸载器和两个视图的卸载项均消失。常规卸载保留安装位置记忆 |
| 测试收尾 | 脚本核对随机产品、路径及键内容后清理专属位置键和空发布者键，复查两个视图均无残留。此步单列，不计为卸载器自动清理 |

**卸载复现**　测试初版先打包，随后创建私有文件并立即首装。新文件下出现过卸载父进程返回 `0` 而 30 秒后程序和登记仍存在，外部观察到一次卸载子进程返回 `2`。这些轮次均判失败，随后单独执行卸载并核实清理。固定同一对压缩包和同一目标路径时，沿用已清理的文件通过，换全新文件立即测试可复现，显式关闭句柄和刷新文件也未消除失败。创建后等待 12 秒再首装的单次对照通过。

**准备顺序回归**　先用回归用例复现打包开始时私有文件尚未准备好，再将私有文件初始化、标记回读移到打包前。未加入固定等待或卸载重试。采用原有压缩方式，用两个新随机产品分别跑完全流程，首次 `/S` 卸载 **2/2 通过**。其中一轮还直接观察到临时目录下的 `Un.exe` 返回 `0`。现有证据只支持私有测试环境对执行时序敏感，无法确定子进程首次退出 `2` 的底层原因。

**登记清理复查**　对本次 12 个测试包标识逐个查询，真实 HKCU 的 64 位和 32 位视图均无对应卸载项或发布者键。9 个使用私有文件的标识另行重新打开各自的注册表文件复查，两个视图亦无对应卸载项或发布者键。拒写用例特意保留的旧版文件以及本地测试包与日志仍在忽略的 `.cache` 目录中。

**模板回归**　旧模板即使没有加载检查脚本，仍保留条件宏调用。先用模拟编译器确认旧模板会进入编译步骤，再补[回归测试](../tests/desktop/test_nsis_registration.py)，让验收脚本在编译前核对唯一的 `installer-hooks.nsh` 引用、脚本内容与两处宏调用。修复后旧模板在编译前被拒绝，当前模板通过。3 项模板回归和 1 项准备顺序回归通过，未改产品代码。

**复跑**　在上文登记命令末尾加 `--private-hive` 验证私有注册表，不加参数检查真实用户登记字段，加 `--verify-apps-list` 才会停下来核对系统列表。使用 Windows x64、当前构建生成的模板、1.7.0 便携归档与 1.8.0 便携目录。执行 `npm run test:registration` 可单独运行离线回归。`--expect-denied` 和 `--fixture-bad-version` 分别按预期得到 `73`、`74`。`npm run version:check` 通过，该轮未重编宿主、运行前端类型检查或全套测试。

<a id="registration-followup"></a>

#### 安装登记和桌面用例补充验收 · 2026-12-17

**仍受阻的两项**　真实用户登记仍在创建子键预检时被拒绝。另行启用 UE 交互用例后，调用桌面 Shell 时被拒绝。两项均未改系统策略、登记权限或正式安装，均未计入通过。

| 检查 | 本轮证据 |
|---|---|
| 真实 HKCU | 复用相同摘要的只读 NSIS 探针，打开 `Software` 父键时仍收到错误 `5`，退出 `73`。Python 对两个父键的 32 位、64 位视图均能查询值，申请创建子键均失败。检查对应时段的 Windows 应用、Defender、AppLocker 日志未找到与测试路径匹配的事件，未确定具体原因 |
| 系统列表 | 旧脚本核对字段后立即升级、卸载，无法据此判定设置页可见性。新增 [`--verify-apps-list`](releasing.md#registration-modes)，在真实登记前、首装后、升级后、卸载后分别等待人工观察。模拟回答顺序和错误版本清理已通过。交互终端识别通过，`NUL` 输入和四种互斥参数均在打包前拒绝。未在真实设置页完成四次观察 |
| Windows 私有注册表 | 另用全新测试产品首装 1.7.0，不传 `/D` 升级至 1.8.0。两种视图均读到对应版本。首次 `/S` 卸载时，直接观察到子进程退出 `0`，收到 `uninstalled-1.8.0.ok`，文件和卸载项均已清除 |
| 旧时序诊断 | 独立诊断包在打包后才创建用于登记的私有文件。安装、升级、卸载三次 `RmGetList` 均返回 `0`，占用数均为零。此轮未复现子进程退出 `2`。该对照修改了临时包的文件占用检查，不能排除早先失败轮次存在文件占用 |
| 反例及残留复核 | 拒写保护 `73` 保留旧文件，INI 版本不符 `74` 后卸载通过，INI 正向流程通过。本轮另查 5 个随机标识，两个用户注册表视图均无测试项。两个用于登记的私有文件也已复查，无对应残留 |
| UE 启动器 | 用 `OPENDESK_UE_DESKTOP_SMOKE=1` 单独运行[跨任务启动测试](../plugins/ue-launcher/tests/test_jobs.py#L235)。临时探针的调用方退出 `1`，定位到 [`Shell.Application.Windows()`](../plugins/ue-launcher/backend/ue_launcher/processes.py#L158) 返回 `0x80070005`，尚未执行 `ShellExecute`。直接运行 Windows PowerShell 能读取桌面，经普通 Python 和受管构建任务调用时均失败，无法仅归因于 Job Object。未启动实际 UE 工程 |

**先复现再修复**　[离线测试](../tests/desktop/test_nsis_registration.py)复现了卸载器提前消失会跳过检查、缺少本版成功回执仍通过、INI 原件丢失被判作登记清除等问题。[登记脚本](../tests/desktop/nsis-registration.py)仅给测试包添加 [NSIS 卸载成功回调](https://nsis.sourceforge.io/Docs/Chapter4.html)，同时核对本版回执、主程序和卸载器消失、完整卸载项删除。位置记忆仍由测试脚本单独核实和清理。默认检查已接入 `npm run test:registration`，不会自动安装测试包。

**自动化范围**　指定已核验的伙伴运行时后，`npm run check` 共 682 项通过，1 项跳过（UE 交互启动），版本、类型和架构检查均通过。该轮包含 10 条登记用例。随后补测 `NUL` 输入误判，单独复跑 `npm run test:registration` 共 11 条通过，不重复累计。 [HTTPS 代理回归](../tests/worker/test_ai_proxy.py)在 OpenSSL CLI 不可用时通过 PowerShell 在独立临时目录生成证书，仅本次测试客户端信任。伙伴插件使用 [PyPI Windows x64 运行时 0.2.3a3](https://pypi.org/project/deepseek-harness-runtime-bin/0.2.3a3/)，校验发行包和项目固定的 EXE 摘要后，仅为测试进程设置路径，3 条原生传输用例均连接本地模拟服务。未调用外部 AI、重编宿主、重跑作品管理器套件或执行远端 CI。

<a id="registration-faults"></a>

#### 登记故障回归与冻结 Worker 复测 · 2026-12-17

**已复现并修复两处误报**　先运行[私有故障包](../tests/desktop/nsis-registration.py#L543)，再修改[安装器钩子](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L479)。使用已有的 x64 Tauri 模板副本，将钩子引用指向当前源文件，重新编译随机测试包。两次修复后实跑结果一致。

| 私有注册表故障注入 | 修复前 | 修复后 |
|---|---|---|
| 写入错误的 `Publisher` | 安装器返回 `0`，实际发布者与配置不符 | 安装后回读发布者，不符返回 `74`。此时文件已经复制 |
| 跳过测试卸载项删除，保留实际键 | 卸载器返回 `0` 并生成成功回执 | [卸载后检查](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L565)按目标视图打开卸载键，仅键不存在时通过。实测残留返回 `76`，无成功回执 |

当时按[登记命令](#desktop-recheck)选 `--private-faults` 复跑。现版验收条件见[第 3 步](#install-step-3)。该模式用 `_?=` 原地运行卸载器，直接读取退出码。卸载器文件仍留在测试目录，脚本确认故意保留的登记属于该随机产品后单独清除。正常卸载仍按原有 `/S` 子进程路径验收，两个模式分开计。

**修复占用检查前的普通卸载**　两轮新产品均首装 1.7.0，再以 `/UPDATE` 升至 1.8.0，不传 `/D`，两个视图读回版本正确。首次普通卸载 **1/2 通过**。后续独立复测见[文件占用检查](#uninstall-busy)。

- 一轮在 30 秒内未收到成功回执，主程序、卸载器和卸载项仍在。清理前，观察进程的 `RmStartSession` 返回 `29`，另行独占读取本次主程序成功。核对路径和摘要后单独运行该包的卸载器，收到回执，文件和登记清除。未取得首次失败时的子进程退出码和占用状态，后续清理不计入首轮通过。
- 另一轮使用全新产品，直接观察到 `Un.exe` 退出 `0`，收到 `uninstalled-1.8.0.ok`，主程序、卸载器和卸载项均已删除。此前将私有文件准备提前的措施未消除所有间歇性失败。
- 独立诊断包增加阶段日志，遇占用即停止。三次 `RmGetList` 均返回 `0` 且占用数为零，卸载子进程退出 `0`，记录到卸载键已消失。该包未复现失败，不能排除首次失败时存在占用，根因未定。

**收尾复核**　只读复查本轮 9 个随机标识在真实 HKCU 中的发布者键及卸载项，另打开 6 个私有文件核实所有者标记及对应键。两种视图均无测试产品登记残留。测试包、拒写对照的旧 EXE 和日志保留在 Git 忽略的 `.cache` 中。

**环境复测**　真实用户注册表仍允许查询，创建子键权限检查返回错误 `5`。只读 NSIS 探针和隔离 `/UPDATE` 拒写用例均返回 `73`，旧程序摘要不变。保留旧程序的证据限于本次覆盖方式，未测试手动选择先卸载再安装。INI 正常流程和版本错误 `74` 均通过。真实首装、升级、卸载及系统设置列表的四次观察仍待具备相应权限的 Windows 会话验证。

**UE 启动器**　[源码用例](../plugins/ue-launcher/tests/test_jobs.py#L235)和[发布包](downloads.md)中的 0.2.0 冻结 Worker 均在 [桌面 Shell 查询](../plugins/ue-launcher/backend/ue_launcher/processes.py#L158)返回 `0x80070005`，未执行 `ShellExecute`。冻结包在模拟宿主的受管 Windows Job 中通过身份、19 项能力、回环服务和临时工程扫描。唯一可运行目标为自建探针，`ue.start` 从运行转为失败，未产生标记。停机时 `ready=true`、`active=0`，Worker 退出 `0`。未启动 Tauri 窗口、真实 UE 工程、P4 或构建任务，未验证交互程序能否在调用方退出后存活。

**自动化**　[离线登记回归](../tests/desktop/test_nsis_registration.py)先复现再修复模板漏接卸载钩子、两版摘要相同导致替换无法判定、部分安装或缺回执中断残留复查、故障测试提前报成功和模拟首装回执版本不符等问题。收尾保留原始错误并附加独立检查结果。最终 `npm run check` 含登记回归 17 项，共 **689 通过、1 跳过**，版本、类型及架构检查通过。跳过的 UE 交互用例单独启用后失败，结果见上。未重编宿主或冻结插件，未重跑 Rust、作品管理器独立套件或远端 CI。

<a id="uninstall-busy"></a>

#### 普通卸载的文件占用复测 · 2026-12-17

**已定位一条失败路径**　诊断包在 `un.onInit` 入口开始记录。实测私有注册表加载、映射、所有者、安装路径均正确，随后 Windows Restart Manager 的 `RmGetList` 返回 `234`，所需记录数为 1。此时还没有执行主程序删除。原 Tauri 模板在静默模式下会请求强制关闭占用进程。诊断包移除了这条调用，遇占用立即返回测试码 `77`，观察到子进程确实退出 `77`。后续单独清理成功。固定两个包的摘要与安装目录，另换 3 个私有文件，均未出现占用，首次卸载均通过。

这次确认了文件占用能导致卸载中断。没有记录占用者的身份，不能把其他轮次的退出码 `2` 或缺少回执都归因于同一原因。

**先复现再修复**　同一诊断包中，持续占用和占用 0.7 秒均触发立即中止。第一版等待逻辑在放锁后仍报占用。复用同一查询会话与新开会话的三次对照结果一致，持锁时均为 `234`，放锁后原会话仍为 `234`，新会话均为 `0`。因此[项目钩子](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L216)每次复查都重新建立并结束查询会话。只在检测到占用时等待，约 4 秒仍未释放则中止。安装与卸载均不强制关闭其他进程。NSIS 3.13 预处理确认两处调用均已替换。

| 修复后检查 | 实测结果 |
|---|---|
| [持续占用](../tests/desktop/nsis-registration.py#L973) | 首装 1.7.0、原目录升级到 1.8.0 后持有主程序。普通 `/S` 卸载子进程返回 `77`，主程序摘要、卸载器和版本登记保留，没有成功回执 |
| 短暂占用 | 第二次单独发起 `/S`，等第二个子进程写出独立占用标记后再持锁 0.7 秒。放锁后同一子进程返回 `0`，收到成功回执，文件和卸载项均消失。未额外发起第三次卸载 |
| 独占打开备用检查 | 无安装探针模拟无法建立 Restart Manager 会话。文件缺失、空闲、短暂占用后释放均返回 `0`，持续占用返回 `77`，目标类型不正确返回 `78`，原文件内容不变 |
| 普通首装、升级、卸载 | 用另一对没有占用标记的隔离包，固定产品和路径、更换私有文件。连续 **4/4** 轮首次普通卸载通过，每轮均观察到实际子进程退出 `0` 并核对回执、文件和卸载项 |
| 升级时持续占用 | 另起一轮，旧主程序被持有时执行 `/UPDATE` 返回 `77`。1.7.0 主程序、卸载器摘要与版本登记保持不变。释放后重新发起升级至 1.8.0，普通卸载及登记清理通过 |

**验收脚本**　按[登记命令](#desktop-recheck)选择 [`--private-busy`](releasing.md#registration-modes) 复跑卸载占用场景。仅测试包增加失败回执，观察端直接报告子进程错误码，旧回执或缺失的第二次占用标记均判失败。[离线回归](../tests/desktop/test_nsis_registration.py#L477)覆盖延迟启动和模板检查位置。更换模板时若项目宏无法覆盖原检查，编译会报错。占用检查放行后新出现的读锁见[后续复测](#uninstall-late-reader)。

**验证范围**　本轮只读检查真实 HKCU 下的 9 个随机标识，另复查 14 份私有文件的所有者和登记。32 位、64 位视图均无测试产品残留。真实预检仍返回 Windows 错误 `5`，退出 `73`，未完成系统列表正向验收。拒写保护、私有故障包、两种 INI 用例均在本轮等待逻辑调整期间通过。最终 `npm run check` 共 **695 通过、1 跳过**，其中登记回归 **23/23**，版本、类型、架构检查通过。默认跳过 UE 交互用例，本轮没有重新启用。复用已有宿主文件和 x64 模板编译隔离包，未重新构建宿主、发布安装器、冻结插件或重跑 Rust 和作品管理器独立套件。

<a id="uninstall-late-reader"></a>

#### 卸载检查通过后主程序再次被打开 · 2026-12-17

**已复现并修复**　先在 [`--private-busy` 回归](../tests/desktop/nsis-registration.py#L946)中增加同步步骤。仅测试包在占用检查通过后暂停，观察脚本打开主程序并持有不允许删除的读句柄，再通知同一个卸载子进程继续。升级后的版本为 1.8.0，普通卸载走 `/S`，直接观察实际子进程退出码。

| 注入相同读锁 | 修复前 | 修复后 |
|---|---|---|
| 子进程及回执 | 退出 `0`，生成成功回执 | 退出 `79`，仅有失败回执 |
| 主程序和卸载器 | 主程序残留，卸载器已删除 | 两个文件均保留，摘要未变 |
| 卸载项 | 已删除，失去原卸载入口 | 仍登记 1.8.0，解除占用后可重试 |

**修复位置**　原模板在主程序删除失败后仍继续清理资源和登记，等到卸载后钩子再判断已无法保留入口。[卸载前钩子](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L560)标记卸载区段，[文件检查宏](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L279)最初在放行后调用 `DeleteFileW` 并检查路径，现已改为[核对身份后按句柄删除](#uninstall-host-identity)。删除失败或不能确认路径已消失时中止，明确缺失的主程序允许继续清理。NSIS 预处理确认新增删除操作只在卸载区段展开。[模板回归](../tests/desktop/test_nsis_registration.py#L63)先复现再拦截缺失、晚于文件检查、误放到安装段及重复声明四种错误。

**复验**　同一隔离产品接着验证持续占用退出 `77`、短暂占用释放后退出 `0`。另一对未插入同步步骤的包从 1.7.0 升至 1.8.0，使用四个独立私有文件，首次普通卸载 **4/4 通过**。另一次在卸载前移开主程序，仍能清理卸载器和登记。准备该用例时归档上一份私有文件一度返回 Windows 错误 `32`，确认目录为空后重新归档并执行用例。此前卸载已完成。私有故障包、两个 INI 用例和拒写保护通过。修复前遗留的测试主程序已核对摘要并单独清理。复查本轮 7 个随机标识及 8 份私有文件，两个视图均无测试产品登记残留。

**后续复核**　这一轮验证了读锁。静态分析发现，主程序删除后，Tauri 模板仍会再次删除相同路径。该风险已在[同名文件复测](#uninstall-recreated-file)中复现并修复。

**自动化与环境**　`npm run check` 共 **696 通过、1 跳过**，其中登记回归 **24/24**，版本、类型及架构检查通过。单独启用默认跳过的 UE 交互用例，桌面 Shell 查询仍返回 `0x80070005`。真实 HKCU 预检仍因 Windows 错误 `5` 退出 `73`，系统应用列表正向验收未完成。本轮复用已构建的宿主及 x64 模板，重新编译隔离 NSIS 包，未重编宿主、冻结插件或重跑 Rust 和作品管理器独立套件。

<a id="uninstall-recreated-file"></a>

#### 卸载时原路径出现同名新文件 · 2026-12-17

**已复现并修复**　卸载钩子用 `DeleteFileW` 删除主程序并确认路径消失后，Tauri 模板又对相同路径执行了一次 `Delete`。第二次按路径删除可能命中刚放入的新文件，即使卸载成功回执和登记清理都正常。

**回归方法**　先增加 [`--private-recreate`](releasing.md#registration-modes)，用 Windows 私有注册表包首装 1.7.0、原目录升级到 1.8.0，再运行普通 `/S` 卸载。仅测试包在确认原文件消失后、返回模板前，把预先关闭的无关数据文件移到原路径，避免读锁阻止删除。观察端核对实际子进程、回执、[文件标识与 SHA-256](../tests/desktop/nsis-registration.py#L699)、安装目录和登记。此方法固定了触发顺序，未测量自然并发下的发生概率。

| 同一时序 | 修复前 | 修复后 |
|---|---|---|
| 卸载子进程和回执 | 退出 `0`，有成功回执 | 两个独立产品均退出 `0`，有成功回执 |
| 同名新文件 | 已移到目标路径，随后被误删，回归失败 | 两轮均保留原文件标识和摘要。首轮另查目录，第二轮自动核对目录中仅剩该文件 |
| 卸载器和卸载项 | 均已移除 | 均已移除，其他资源清理正常 |

**修复及构建检查**　[卸载宏](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L279)保留原有错误处理，确认删除成功或文件已明确不存在后用 `Goto +2` 跳过模板紧邻的重复删除。安装和升级的文件检查不执行该跳转。[构建脚本](../apps/framework/desktop/src-tauri/check-uninstall.mjs)按 NSIS 实际调用行校验卸载区段及下一条指令。[离线回归](../tests/desktop/test_nsis_registration.py#L600)覆盖插入指令、缺失或重复删除、续行注释、调用行错位。向真实模板副本插入一条 `DetailPrint` 后，`makensis` 返回 `1`，未生成安装包。

**更早的重建时机**　另用无安装登记的 NSIS 探针将同名文件放在 `DeleteFileW` 返回后、`GetFileAttributesW` 确认前。卸载返回 `79`，新文件的标识与内容均未变化。此时重试前需先核对同名文件归属。首次删除前原主程序被替换的情况已在[下一轮](#uninstall-host-identity)复现并修复。

**相邻流程**　无故障注入的首装、升级、卸载通过。检查后新增读锁及持续占用分别返回 `79`、`77` 并保留主程序、卸载器和登记，短暂占用解除后同一子进程返回 `0`。错误发布者与残留卸载项分别返回 `74`、`76`。INI 正常流程及版本错误用例通过。只读复查 8 个随机产品标识及 6 份私有注册表，真实 HKCU 和私有文件的两个视图均无对应登记。测试证据保留在忽略的 `.cache` 中，包括两份同名测试文件及故障用例原地运行的卸载器。

**验证范围**　`npm run check` 共 **699 通过、1 跳过**，含登记回归 **27/27**。版本、类型和架构检查通过。使用已有 x64 模板与宿主文件重新编译隔离 NSIS 包。未修改系统安全策略，未写入正式产品登记。未重编宿主和插件、未运行 Rust 或作品管理器独立套件。真实用户应用列表和默认跳过的 UE 交互用例本轮未复测。

<a id="uninstall-host-identity"></a>

#### 首次删除前原主程序已被同名文件替换 · 2026-12-17

**已复现并修复**　原来的占用检查只能判断检查当时是否有进程在使用该路径。先补 [`--private-replace` 回归](../tests/desktop/nsis-registration.py#L911)，在检查放行后、第一次删除前移走原主程序并放入已关闭的无关文件。修复前 `DeleteFileW` 按路径误删了替换文件，卸载子进程退出 `0`、写出成功回执，卸载器和登记也被清掉。另有两项[离线检查](../tests/desktop/test_nsis_registration.py#L573)在修复前失败。

**身份登记与删除**　[安装后钩子](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L479)每次首装或升级都写入并回读卸载键内的 `MokuHostIdentity`。其版本为 `v1`，包含[卷序列号和完整的 128 位文件 ID](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_id_info)及创建时间。[卸载钩子](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L279)以独占方式打开既有文件，拒绝目录及重解析点，在同一句柄上核对身份并调用 [SetFileInformationByHandle](https://learn.microsoft.com/en-us/windows/desktop/api/fileapi/nf-fileapi-setfileinformationbyhandle) 请求删除。关闭句柄后仍检查路径是否消失，继续跳过模板的重复删除。身份无法确认时停止清理，不回退到按路径删除。

**隔离包验收**　用新钩子分别打包 1.7.0 和 1.8.0 宿主，在 Windows 私有注册表中首装、原目录升级，随后普通 `/S` 卸载。两个随机产品均通过替换、等内容副本、身份缺失和恢复重试。第二轮另用 [Windows API](../tests/desktop/nsis_observations.py#L91) 独立比对两版登记，均与实际文件一致，并加入损坏登记用例。下表记录第二轮实际子进程结果。

| 场景 | 退出码 | 文件与登记 |
|---|---|---|
| 占用检查后换入无关文件 | `82` | 替换文件的标识和 SHA-256 未变，移走的原件仍在 |
| 启动卸载前换入字节完全相同的副本 | `82` | 副本的文件标识不同，保留副本 |
| 恢复原件，分别移除或损坏身份记录 | 各 `82` | 原件保留。以上四次均无成功回执，卸载器和资源清单摘要未变，仍登记 1.8.0 |
| 恢复原件及正确登记后重试 | `0` | 收到成功回执，主程序、卸载器及卸载项清理完成 |

**时序补测**　另用只操作临时文件的 NSIS 探针，核对身份后、提交删除前尝试重命名，Windows 返回共享冲突 `32`。关闭句柄后、确认路径消失前重建文件，卸载返回 `79`，直接重试返回 `82`，两次均保留新文件。原程序明确缺失时允许继续清理。完整隔离包另复测了确认路径消失后的重建、普通卸载及占用场景，读锁、持续占用和释放后对应退出码仍为 `79`、`77`、`0`。错误发布者、残留卸载键及两个 INI 用例均符合预期。

**边界**　保护范围是完成身份登记后的主程序文件。旧包已生成的卸载器不会自动更新。这轮只检查文件身份。原地改写的误删风险已在[下一轮](#uninstall-host-content)复现并修复。文件系统无法提供所需标识时，安装后登记检查失败返回 `74`。遇到 `82` 时的处理见[发布手册](releasing.md#registration-modes)。

**收尾与自动化**　只读复查本轮 9 个随机标识和 7 份私有注册表，真实 HKCU 及私有文件的 32、64 位视图均无对应发布者键和卸载项。隔离包、故障样本和日志留在忽略的 `.cache` 中。最终 `npm run check` 共 **702 通过、1 跳过**，其中登记回归 **30/30**，版本、类型及架构检查通过。复用已有宿主及 x64 模板编译隔离 NSIS 包，未改系统安全策略或正式产品登记，未重编正式宿主和插件，未跑 Rust 及作品管理器独立套件。真实用户应用列表与默认跳过的 UE 交互用例未复测。

<a id="uninstall-host-content"></a>

#### 主程序原地改写后被卸载器误删 · 2026-12-17

**已复现并修复**　先增加 [`--private-rewrite` 回归](../tests/desktop/nsis-registration.py#L886)，用私有注册表包首装 1.7.0、原目录升级到 1.8.0。观察脚本原地改写主程序中间的一个字节，恢复修改时间，核实卷、文件 ID、创建时间、大小、修改时间均未变，SHA-256 已变。关闭写句柄后执行普通 `/S` 卸载。修复前实际子进程退出 `0`，产生成功回执，改写后的文件、卸载器和卸载项都消失。两项[离线测试](../tests/desktop/test_nsis_registration.py#L542)也在修复前失败。

**内容校验**　[构建脚本](../apps/framework/desktop/src-tauri/check-uninstall.mjs#L30)读取 Tauri 打包主程序使用的 `MAINBINARYSRCPATH`，[将完整 SHA-256 嵌入卸载器](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L281)。身份登记格式保持不变。核实身份后，[卸载宏](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L50)从同一独占句柄通过 [ReadFile](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-readfile) 每次最多读取 64 KiB，按实际字节数调用 [BCryptHashData](https://learn.microsoft.com/en-us/windows/win32/api/bcrypt/nf-bcrypt-bcrypthashdata)。只有成功读至文件末尾并且完整摘要匹配，才在该句柄上提交删除。摘要不符、读取或计算失败返回 `83`，保留文件、资源和卸载入口。文件身份不符仍优先返回 `82`。

| 修复后的测试 | 结果 |
|---|---|
| 原地改写中间一个字节 | 子进程返回 `83`，改写后的文件标识、内容保持不变 |
| 恢复后改写最后一个字节 | 子进程返回 `83`。两次均无成功回执，卸载器和资源清单摘要不变，仍登记 1.8.0 |
| 再次原地恢复原始字节 | 子进程返回 `0`，收到成功回执，主程序、卸载器和卸载项清理完成 |

**临时文件探针**　另用 65,537 字节文件验证分块边界。只改最后一个字节时返回 `83`。恢复后，在核对内容与提交删除之间尝试重命名，Windows 返回共享冲突 `32`。关闭句柄后、确认路径消失前重建文件，卸载返回 `79`，直接重试返回 `82`，新文件始终保留。另一次让首块 65,536 字节恰好等于完整的参考文件，第二次读取注入无效句柄，Windows 返回错误 `6`。卸载返回 `83`，未进入删除步骤，文件保持不变。

**适用范围**　此保护针对使用新钩子打包的主程序。用户自行修改或重新签名主程序后也会触发内容不匹配，处理方式见[发布手册](releasing.md#registration-modes)。不覆盖其他资源文件、卸载器本身被替换或旧安装包已有的卸载程序。

**相邻流程与收尾**　普通首装、升级、卸载通过。同名替换、等内容副本、身份登记缺失或损坏均返回 `82`，确认删除后重建的同名文件仍被保留。占用场景首轮记录到读锁失败回执 `79`，未直接捕获第一个子进程的退出码。另起一轮直接确认新增读锁、持续占用和释放后分别退出 `79`、`77`、`0`。错误发布者返回 `74`，残留卸载项返回 `76`，两种 INI 用例通过。只读复查本轮 10 个随机标识和 8 份私有注册表，真实 HKCU 及私有文件的两种视图均无对应发布者键或卸载项。隔离包、故障样本及日志留在忽略的 `.cache` 中。

**自动化与环境**　`npm run check` 共 **705 通过、1 跳过**，登记回归 **33/33**，版本、类型及架构检查通过。复用已有宿主和 x64 模板编译隔离 NSIS 包，未改系统安全策略或正式产品登记。未重新构建正式宿主和插件，未跑 Rust 和作品管理器独立套件，未复测真实用户应用列表或默认跳过的 UE 交互用例。

#### 首轮验证入口与计数

| 入口 | 结果 |
|---|---|
| `npm run test:media-manager` | 两轮完整执行通过。每轮 Python 137 个文件通过，5 条符号链接权限用例、1 条跨卷用例跳过，与原 5 条 `.lnk` 无重叠。JS 语法检查 79 个文件，41 个测试文件共 805 项通过。最后一条改名失败回归加入后，另跑上述 3 个原文件和存储测试，48 通过、跨卷 1 跳过，未与整轮相加 |
| `npm run check` | 版本、类型、架构检查通过，另跑边界自测通过，扫描 278 个源码文件。版本与工具 102、宿主前端 266、框架 Worker 27、工坊 40、DSH 59、T3 49、虚拟伙伴 95、UE 29，共 667 项通过。伙伴原生 DSH 运行时 3 项、UE 交互式桌面 1 项跳过 |
| `npm run desktop:check`、`npm run desktop:test` | 编译检查和 Rust 格式检查通过，测试 144 通过、0 失败、5 默认忽略。忽略项为 2 个子进程入口、2 项需外供冻结包的测试和 1 项性能探针 |
| [构建测试包](../tests/desktop/build-module-fixtures.mjs)与[打包宿主验收](../tests/desktop/smoke.mjs) | 在 Windows x64 构建环境执行下方命令。使用可信的本地便携目录，第二个参数取第一条输出的目录。默认运行空工作台、插件和桌宠，追加虚拟伙伴包与摘要才要求智能面板就绪。工坊独立执行，不计入默认套件 |

```text
node tests/desktop/build-module-fixtures.mjs
node tests/desktop/smoke.mjs <MokuDesk.exe> <测试包目录> [virtual-partner-版本.ndpkg SHA256]
python apps/features/companion_studio/tests/frozen_acceptance.py --package <工坊.ndpkg> --sha256 <SHA256>
```
### 8.6 原始评审基线

以下是 `0e2f360` 上的历史记录，仅用于与阶段 A、B、C、D 对照。

| 验证入口 | 结果与范围 |
|---|---|
| `npm run check` | 通过，含 `version:check`、版本测试 67 项、类型检查、架构检查、前端 218 项、框架 Worker 27 项及下列四个插件套件。架构检查报告覆盖 208 个源文件 |
| `test:dsh` / `test:t3-code` | DSH 前端 5、后端 32 通过。T3 前端 5、后端 19 通过 |
| `test:partner` | 69 项中 66 通过，3 项因可选 DSH 原生运行时未配置而跳过 |
| `test:ue-launcher` | 27 项中 26 通过，1 项需要交互式 Windows 桌面而跳过 |
| `npm run desktop:test` | Rust 测试编译并执行，103 通过，2 忽略。未验证每种桌面会话或冻结包路径 |
| `npm run test:companion-studio` | 另行执行，16 通过。真实适配器问题见 S02 |
| 六个公开 manifest | 通过当前 JS `validateManifest` 检查。未覆盖所有边界输入、冻结后握手与导入 |
| `npm run test:media-manager` | **未全部通过，环境受阻。** 标准脚本在第一个失败文件处中止。另用同一测试辅助逻辑及临时工作区续跑，后续 121 个 Python 测试文件与 41 个 JS 测试文件通过，另有两个 Python 测试文件失败。这里按文件计数，包含用例跳过的文件 |

### 8.7 原始评审中的作品管理器待复核项

出现失败的三个文件为 [test_group_rename.py](../plugins/media-manager/apps/features/catalog-library/tests/test_group_rename.py)、[test_intake.py](../plugins/media-manager/integrations/mcp/tests/test_intake.py) 和 [test_title_rename.py](../plugins/media-manager/integrations/mcp/tests/test_title_rename.py)。日志中均出现创建 Windows `.lnk` 时的 `Add-Type: A required privilege is not held by the client`。后续已重跑三个文件及完整套件，结果见[第 8.5 节](#desktop-acceptance)。该历史失败不能证明或排除 M01 的提交后回读问题。

### 8.8 原始评审未覆盖的验证

未进行完整安装包及六插件冻结发布构建、实际安装升级、真实多窗口与强制退出回归、全部主题渲染、耗电与帧率测量、真实 AI 调用、真实账号外发、线上索引核验或 UE 编译。未使用真实作品库和私人凭据做故障注入。自动化通过、隔离复现和待做的桌面验证分别记录。

<a id="install-lifecycle"></a>

## 9. Windows 安装、升级与卸载专项设计评审 · 2026-12-17

**建议先解决两个问题。每次改动前，安装器能否证明目标属于这一次安装？如果下一步失败，用户还能从哪里恢复？** 当前卸载钩子已能保护主程序，但其余文件、卸载入口和登记仍可分别变化。最先要覆盖的场景是旧版仍可用时升级失败，以及同名资源已经被别人替换时卸载。两者都需要在第一次覆盖或删除之前作出决定。

本节基于 `0e2f360` 之上的本地工作区，独立列出 I01–I13，沿用[第 1.2 节的证据和优先级口径](#priorities)。第 9.1–9.4 节保留实施前的证据、风险和设计。已变化的入口链接指向当前实现，复测结果以各步验收记录为准。实施后证据分列在[第 1 步](#install-step-1)、[第 2 步](#install-step-2)、[第 3 步](#install-step-3)、[第 4 步](#install-step-4)和[第 5 步](#install-step-5)。

<a id="install-evidence"></a>

### 9.1 运行证据及其边界

| 证据 | 观察到的结果 | 不能据此认定的事项 |
|---|---|---|
| 已复现并修复 · 主程序 | [占用](#uninstall-busy)和[检查后新增读锁](#uninstall-late-reader)可分别触发 `77`、`79`。[删除后重建](#uninstall-recreated-file)不再二次删除。[首次删除前替换](#uninstall-host-identity)含等内容副本返回 `82`。[原地改写](#uninstall-host-content)修复前误删并报成功，修复后中间和末字节改写均返回 `83`，恢复原件后返回 `0` | 范围限于带当前钩子的主程序卸载。未验证安装时覆盖已有文件、资源、卸载器自身或历史发行包 |
| 已复现 · 安装失败后仍有文件 | [私有故障用例](../tests/desktop/nsis-registration.py#L543)注入错误 `Publisher`。原先返回 `0`，现在返回 `74`。当时主程序摘要正确、卸载器存在、错误值可读 | [误报已修复](#registration-faults)。当时脚本接着主动运行卸载器，没有证明首装自动撤销或升级自动还原旧版 |
| 已复现 · 卸载失败后状态分裂 | 评审时同一用例用 `_?=` 原地运行卸载器并故意保留卸载项。主程序已消失，键仍在，返回 `76` 且无成功回执。此模式的卸载器文件仍在，脚本随后单独清除测试键 | 已能报错。未证明普通卸载子进程中途退出后仍有可用修复入口，也未证明自动续做 |
| 隔离正向通过 | [首装、升级与卸载](#windows-registration-recheck)使用随机产品和私有注册表，首装指定目录，再以 `/S /NS /UPDATE` 原目录升级 1.7.0 → 1.8.0，普通卸载核对实际子进程回执及落盘结果 | [组包脚本](../tests/desktop/nsis-registration.py#L211)用便携文件重写两版载荷和删除清单，跳过 WebView2。没有执行历史原装卸载器。`.ok`、`.failed` 来自[测试注入](../tests/desktop/nsis-registration.py#L389)，不能供正式包恢复 |
| 其他层已验证 | [页签导入中断](#desktop-acceptance)重启后只补记一次，[宿主强退](#desktop-recheck)后受管 Worker 退出，重启时页签注册表及原件保持 | 两项均未在 NSIS 复制、写 Windows 登记、删除或回滚途中终止进程 |
| 环境受阻 | [真实 HKCU 对照](#windows-registration-recheck)中普通终端和 Agent 启动的探针均遇错误 `5`，预检返回 `73`。[覆盖升级拒写](#registration-faults)时旧主程序摘要不变 | 限制来源未定。真实登记与设置页四次观察仍待验收。拒写结果只适用于已测路径，未覆盖先卸旧版 |

### 9.2 入口和实际写入顺序

[打包配置](../apps/framework/desktop/src-tauri/tauri.conf.json#L36)接入 NSIS 钩子、外部 Worker 和两个资源目录。[发布回执](../scripts/release-artifacts.mjs#L135)核对安装包整体和便携目录。两者都不能说明某台机器上某个同名文件由谁创建。

**生成脚本对照**　下表行号取自本机 `.cache/registration-positive-1217/hook-retest-fec20845/installer.nsi`，SHA-256 前 16 位 `7600fd87507156ae`。这是隔离验收组包前引用当前钩子的 x64、`currentUser` 模板副本。逐项比对得到 66 条 `File /a` 和相同的 66 个删除目标，含 64 个 `_internal` 文件、`bundled-modules\app-manifest.json` 和 `opendesk-worker.exe`，另有主程序及动态生成的卸载器。工作区 `src-tauri/target/release/nsis/x64/installer.nsi` 也标为 1.8.0，但未引入项目钩子，只有 65 条，少 `_internal\api-ms-win-core-kernel32-legacy-l1-1-1.dll`。这是本地生成物差异，无法据此判定已发布 EXE 的内容。重新构建后按下列函数和指令定位。

| 入口与模板行号 | 当前顺序和边界 |
|---|---|
| 取得安装包 | [版本页](../apps/framework/frontend/src/components/VersionPage.vue#L80)和[下载器](../apps/framework/desktop/src-tauri/src/module_packages/catalog/download.rs#L525)校验下载并供用户定位，未自动执行。另一条[快速安装路径](../scripts/quick_install.py#L278)调用 `/S`，退出码为零后另行投递插件并可能启动宿主 |
| 首装、重装和路径选择 · `.onInit` 478–519、1000–1004 | 默认 `%LOCALAPPDATA%\MokuDesk`，可从 `HKCU\Software\nimda\MokuDesk` 恢复路径或通过 `/D` 指定。卸载后通常会保留记忆路径。该值与系统卸载项分开，目录可能已被复用 |
| 先卸旧版 · `PageReinstall` 与 `PageLeaveReinstall` 184–394 | 交互升级、降级可选择先卸，同版维护也有卸载选项。NSIS 分支读取 `UninstallString`，追加 `_?=` 原地执行，检查返回码和主程序是否仍在，随后按旧目录中的固定路径删除 `uninstall.exe`。这早于目录页和新包预检。`/P` 有单独调用路径，WiX 迁移分支先于 `/UPDATE` 判断 |
| 直接安装或覆盖 · `WebView2` 553–643、`Install` 645–789 | 非 WiX 的 `/UPDATE` 跳过旧版卸载。非更新模式若缺少 WebView2，可先下载并执行引导程序。`SetOutPath` 后才做[登记预检](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L447)和[主程序占用检查](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L216)。依次写主程序、资源、Worker、卸载器、记忆路径，按旧 `MainBinaryName` 清理异名文件，再写卸载项和开始菜单项。静默或被动安装在此处理桌面快捷方式，交互安装还可在完成页选择。安装段最后[回读主程序身份和登记](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L479)，其中 `MokuHostIdentity` 只记录主程序身份，未回读整套文件的摘要。对卸载器文件仅检查是否存在 |
| 卸载 · `Uninstall` 831–923 | [编译守卫](../apps/framework/desktop/src-tauri/check-uninstall.mjs#L5)校验主程序删除指令布局并生成预期摘要。[卸载宏](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L279)在同一独占句柄核实身份和内容，提交删除并跳过模板下一条 `Delete`。确认路径缺失也会继续。其后资源、Worker 和卸载器逐项按路径删除，安装目录只尝试非递归移除 |
| 卸载收尾 · 925–991、快捷方式 1017–1080 | 非更新时按目标检查快捷方式并清理同名 `Run` 值。产品卸载键按名称删除。仅非更新且勾选清数据时才清记忆路径并递归删除两个默认数据目录。[卸载后检查](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L565)只确认目标视图的卸载键不存在，未逐项核实资源结果 |

<a id="install-risks"></a>

### 9.3 风险、优先级和改进方案

以下 13 项分为 6 项 P0、4 项 P1、2 项 P2 和 1 项 P3。P0 优先阻止不可逆的误删、覆盖和未经确认的执行。P1 处理安装不可用、登记不一致和恢复中断。P2 验证兼容性及缓存行为，P3 先测量。**下表只有 [I03](#i03) 的两种部分完成状态有故障注入实证。** 其余后果按静态推断或待测量记录，不计作已发生的用户损失。

| 编号与证据 | 触发条件及后果 | 建议改进 |
|---|---|---|
| <a id="i01"></a>**I01 · P0** 资源删除 · 静态 | 844–923 按路径删除随附清单、依赖库和 [Worker](../apps/framework/desktop/src-tauri/src/worker.rs#L189)。同名副本或原地改写件可能被删。资源被锁时主程序可能已经删除，后续仍可能撤销登记 | 卸载前检查全部目标。逐项按安装回执核对身份与摘要，再从同一受控句柄移走原件。发现冲突先保留，删除失败保留恢复入口并报告具体残留 |
| <a id="i02"></a>**I02 · P0** 卸载器本身 · 静态 | 343–388 依据登记启动旧命令并按路径收尾，919 也按路径删除卸载器。文件在执行前或旧进程退出后被换，可能运行或删除错误文件 | 新安装器独立校验旧命令、根目录、文件和参数，防止检查后调换。不能依靠已被替换的程序自证。旧包缺可信依据时停止自动调用，改由可信安装介质修复。收尾也按原身份核实 |
| <a id="i04"></a>**I04 · P0** 首装冲突和升级覆盖 · 静态 | 645–749 在记忆目录或指定目录直接写入，主程序占用检查未验证归属。若改名并迁目录，会按登记的旧名在**新目录**删除文件，旧版独有的依赖又可能遗留。安装后记录身份不能挽回已覆盖的文件 | 首装同名未知文件阻止写入。升级先比较旧回执、新清单和现场文件。改名、迁目录、旧版独有文件都只处理经验证的旧根内原件。提交前核对整套落盘内容 |
| <a id="i05"></a>**I05 · P0** 目录重定向 · 静态 | [主程序身份读取](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L15)拒绝末端目录和重解析点。安装根、祖先目录或 `_internal` 被替换成目录联接时，路径操作可能落到树外 | 逐层验证根和父目录，约束最终卷及目录身份。执行期间保持目录稳定，拒绝重解析点、路径越界、冲突别名和来源不明的多硬链接文件。无法证明边界时停止 |
| <a id="i09"></a>**I09 · P0** 显式清数据 · 静态 | 434–468、973–987 勾选清理后递归删除 Roaming 和 Local 下的 `net.nimda.opendesk`。[运行时数据根](../apps/framework/desktop/src-tauri/src/data_location.rs#L19)可由 `OPENDESK_DATA_DIR`、便携标记或[平台默认值](../apps/framework/desktop/src-tauri/src/lib.rs#L354)决定。[独立插件缓存](../apps/framework/desktop/src-tauri/src/module_packages/standalone.rs#L6)另用固定 Local 路径。可能误清共享内容，同时留下实际数据 | 普通卸载、升级及回滚始终保留数据。显式清理独立列出路径、类别、共享及占用状态，再确认。外部目录、私人原包、独立进程使用中的缓存和未认领内容默认保留，不按标识递归清空 |
| <a id="i11"></a>**I11 · P0** 快速安装 · 原静态分析，[补测](#install-step-5) | 原脚本（[现行入口](../scripts/quick-install.ps1#L64)）用 `Copy-Item -Force` 将 `packages/*.ndpkg` 写入固定的 Roaming 收件箱，可能覆盖用户原包。中断时可能只投递一部分，非默认安装还可能启动默认路径的旧程序 | 先核对[档位清单](../scripts/build-edition.mjs#L140)和摘要，按已验证的安装位置、[实际收件箱](../apps/framework/desktop/src-tauri/src/module_packages/scanner.rs#L313)操作。逐包暂存、独占发布，同内容去重，异内容保留原件报冲突。分别报告宿主安装和插件投递结果，重试只补缺项。移除隐式调整安装文件完整性级别的步骤 |
| <a id="i03"></a>**I03 · P1** 失败回滚 · 部分已复现 | [已观察到](#install-evidence) `74` 后文件仍在、`76` 后程序已删而键仍在。先卸旧版后取消、预检失败、写满磁盘或复制中断导致无可用版本，均为静态推断 | 将预检、备份和可用恢复入口前移至旧版卸载之前。改为暂存验证后切换，首装只撤回本次新增，升级恢复整套旧版，卸载保留可重试状态 |
| <a id="i06"></a>**I06 · P1** 中断恢复 · 静态 | 宿主文件、卸载器、键值及快捷方式分步变更，未见跨步骤持久日志。中断后重跑可能把半成品当旧版，或在回滚时覆盖后来新建的文件 | 同一产品和用户只允许一个安装操作。首次变更前持久化意图，逐步核验。恢复进程独立于被替换目录，按[提交点](#install-recovery)决定撤销或继续收尾 |
| <a id="i10"></a>**I10 · P1** 旧入口和新登记 · 静态 | [缺主程序时允许继续](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L319)。若旧目录 A 的卸载器仍在，新目录 B 已登记，A 可能删除 B 的同名卸载键及 `Run` 值。快捷方式虽核对目标，迁移旧目标仍早于 `/NS`、`/UPDATE` 的跳过创建判断 | 在文件缺失时也核对安装实例、代次、根和当前登记。修改前再读，逐值比较类型与内容，保留其他写入者的值。快捷方式核对文件身份、目标和参数，明确各模式是否允许迁移 |
| <a id="i12"></a>**I12 · P1** 首启随附包 · [已复现](#install-step-5) | [初始化](../apps/framework/desktop/src-tauri/src/module_packages/store/bundled.rs#L58)在清单缺失时跳过。[逐包导入](../apps/framework/desktop/src-tauri/src/module_packages/store/bundled.rs#L139)只校验宿主版本格式，导入后才比较包身份并逐项提交选择。后项异常可能留下部分状态。[当前默认清单为空](../config/distribution.json#L3) | 对声明有随附包的构建先检查整组完整性、宿主版本、身份和数据兼容性，复用[导入前身份校验](../apps/framework/desktop/src-tauri/src/module_packages/store.rs#L720)。分开记录导入与激活，保留用户已选和禁用状态，重启只补未完成项 |
| <a id="i07"></a>**I07 · P2** 文件系统能力 · 静态 | 身份读取依赖卷标识、128 位文件 ID 和创建时间。目标卷不支持所需查询时，可能复制后才返回 `74`。未实测不同文件系统 | 在目标卷独占创建自有临时文件，验证身份、重命名和清理能力。无法满足时在覆盖前拒绝并说明可用目录或便携选项，不降级为按名称删除 |
| <a id="i13"></a>**I13 · P2** 更新下载和临时文件 · [部分已复现](#install-step-5) | [下载缓存](../apps/framework/desktop/src-tauri/src/module_packages/catalog/download.rs#L533)按文件名复用或替换，同名异摘要可能被覆盖。[临时文件清理](../apps/framework/desktop/src-tauri/src/module_packages/catalog/download.rs#L238)依赖正常释放，强退可能遗留 `.part`。模板 568–581 在下载 WebView2 前直接删除固定临时文件 | 按版本和摘要隔离下载，用本次独占临时目录，冲突不覆盖。只回收已确认归属且无活跃写入者的临时文件。共享运行时由其安装器管理 |
| <a id="i08"></a>**I08 · P3** 全量校验成本 · [本机实测](#install-step-5) | [现有摘要计算](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L50)只针对主程序。扩大到全部资源后，耗时、临时空间和持锁时间均未知 | 先测冷、热缓存下首装、升级、卸载的总字节、峰值空间、耗时和占用等待。优先减少重复读取，保留最终对象的完整校验 |

<a id="install-recovery"></a>

### 9.4 归属判断、回滚和中断恢复设计

**建议将写入和清理的控制权集中到安装流程。** 在当前模板上只补 `POSTINSTALL` 或 `POSTUNINSTALL` 已经太晚。先用受版本控制的 NSIS 模板接管维护页、文件切换和卸载顺序，必要时由独立的 Windows 辅助程序执行受限文件操作和恢复。由安装器调用，绑定当前产品、操作和根目录，不向插件或前端开放任意路径操作。保留既有数据标识和插件契约。

#### 什么情况下可以改动一个文件

1. **构建时列出预期内容。** 从实际 NSIS 输入生成带版本的清单，记录规范化相对路径、用途、大小和 SHA-256。核对安装、迁移和卸载指令，保留模板、钩子、清单与最终安装包摘要。[检查模板](../tests/desktop/nsis-registration.py#L57)应在打包时执行，[复用旧包](../scripts/build-edition.mjs#L88)也要证明来源一致。动态生成的卸载器单独验证来源并在生成后记录。
2. **安装时记录实际归属。** 回执绑定用户、产品、安装实例、代次、版本、规范根目录及其卷和目录 ID。逐文件记录操作结果、卷、完整文件 ID、创建时间和实际摘要。分别记录本次创建的目录、快捷方式和登记值。只接纳本次确实写入并与预期相符的对象。磁盘上的可写回执只能辅助判断，不能独自授权执行旧命令或扩大删除范围。
3. **维护时比较旧回执、新清单和现场。** 新增路径必须空闲。旧版原件身份和内容均匹配才能替换或退役。新清单未列的陌生文件原样保留，目录只移除自己创建且已空的部分。原件缺失时先核实代次和事务记录，区分已完成、待修复与无权读取。即使字节相同，身份变化也按冲突处理。旧包缺回执时先保留原目录，给出换空目录安装或使用可信介质修复的路径，不扫描后批量认领。
4. **实际修改时再核对。** 防止预检后文件被换。原件在同一受控句柄上完成校验和移走，新件发布禁止覆盖刚出现的文件。中途发现冲突停在可恢复状态，不按原路径补删。缺少可靠归属、登记已换代或日志损坏时保留现场并说明下一步。

#### 在哪一步认定操作完成

将恢复日志、已验证的修复入口放在安装树和可选数据清理范围之外。按用户和产品串行化安装、升级、卸载及恢复，协调宿主和 Worker 停机，拒绝并发启动到混合版本，不按进程名批量终止。先检查目标、空间、依赖、登记权限和占用。无法接管的旧卸载器或 WiX 迁移单独提示，禁止自动先卸。

- **准备**　新文件同卷暂存并逐项验证。持久化操作 ID、旧版与目标代次、步骤、原件备份位置、登记值原类型和内容或原本不存在、快捷方式原状及预期新值。每次破坏性写入前记录意图并刷盘，写后回读再记录完成。
- **提交**　只有宿主、Worker、资源、卸载入口和必要登记均符合目标状态，才持久化提交标记。升级切换前保留可恢复的旧版。卸载先将确认归属的文件移至可恢复位置，最后撤销当前实例登记，核实后提交。提交前保持独立修复入口可用。可选快捷方式、插件投递、数据清理及外部运行时分别报告结果。
- **恢复**　下次启动安装器、修复工具或宿主前先检查未完成操作。遇到“已写意图，未写结果”，先读现场判断操作是否已生效。只对仍与本次写入结果一致的对象执行逆操作。出现第三种内容就停止并列出冲突。回滚步骤也记录进度，重复执行不能吞掉新文件、重复登记或重复导入。

| 操作 | 提交前失败或重启 | 提交后中断 |
|---|---|---|
| 首装 | 逆序撤回已确认的本次新增，恢复原键值和链接。原目录内其他对象保持不变 | 核对已提交版本和修复入口，只回收本次暂存 |
| 升级、重装、迁目录 | 恢复整套旧文件、旧卸载器、记忆路径、登记与快捷方式。核实旧版能启动 Worker。不可确认时禁止启动混合版本，提供修复入口 | 保持新版，继续清理已确认归属的旧件。不得用旧包覆盖已变更的插件数据 |
| 卸载 | 登记撤销前后均能按日志逆序还原被移走的原件及入口。恢复时路径已被重占就保留双方，提示人工处理 | 继续清理隔离区和旧入口。待重启、占用、冲突和清理失败单独列出，未核实前不报全部清理成功 |

[页签导入恢复](../apps/framework/desktop/src-tauri/src/module_packages/store.rs#L544)可借鉴意图与回执核对方式。宿主安装事务不接管页签仓库、个人数据和共享 WebView2。宿主启动后如发现数据格式不支持降级，应保留数据并提示兼容版本。单文件原子替换、进程强退恢复和实际断电后的持久性应分别验收。

<a id="install-plan"></a>

### 9.5 实施顺序与退出条件

**每步先写回归，保留修复前的失败证据，再改实现。** 采用随机产品、私有注册表、临时目录和合成数据。先校验测试包与正式模板的差异，测试不得提前替产品回滚或清理。`--private-faults` 已拆分成两个独立用例，卸载故障从完整安装开始。[第 3 步](#install-step-3)还核对恢复后的文件身份、内容、登记、快捷方式及重试结果。静态分支若无法触发，记录阻止它的条件并重新定级。第 1–5 步已实施，各步实测范围与尚未验证项见下文。

| 顺序与范围 | 先补的回归 | 通过条件 |
|---|---|---|
| [1 · 已实施](#install-step-1) · 固定基线和归属清单，支撑 I01–I07、I10 | 对照[离线用例](../tests/desktop/test_nsis_registration.py)与[隔离组包](../tests/desktop/nsis-registration.py#L192)，加入缺钩子、错模板、冗余删除、资源增减、主程序改名、同版异包和旧包无回执 | 正式构建和复用入口均能拒绝不一致清单。隔离包只允许已列明的测试改写。保留操作前后文件身份、摘要、键值、链接、数据标记及实际子进程结果 |
| [2 · 已实施](#install-step-2) · 阻断误删和越界，I01、I02、I04、I05、I09–I11、I13 | Worker、依赖库、清单和卸载器分别做同名替换、同内容副本、原地改写、检查后重建、锁定。覆盖父目录联接、A 缺主程序而 B 已登记、同名用户包和临时文件、改动过的链接、共享数据根及勾选清理 | 未确认归属时在首次破坏性操作前停止。竞争发生在操作中时保留新对象和修复入口。安装目录外的对照文件、用户包、B 的登记及独立插件数据逐项不变。既有主程序回归仍通过 |
| [3 · 已实施](#install-step-3) · 可撤销的安装、升级和卸载，I03、I04、I06、I07、I10 | 完成第 2 步后覆盖空目录、非空目录、先卸后取消、同版重装、升级、降级、迁目录和 WiX 分流。分别测交互、`/P`、`/S`、`/S /NS /UPDATE`。注入依赖失败、卷能力不足、空间不足、第 N 个文件失败、`73`、`74`、`76` 和快捷方式失败 | 首装回滚后无本次文件及登记残留。升级失败旧版整套可用且原数据不变。卸载失败仍可修复。回滚无法完成时明确报出冲突对象和恢复入口。故障撤销后重试可完成 |
| [4 · 已实施](#install-step-4) · 中断和并发恢复，I03、I06 | 在写意图后、移动旧件后、复制中、只写入部分键值、撤销登记后、提交标记前后、回滚及清理中分别终止本次测试进程。加入双安装、安装与卸载竞争、恢复时再次中断及日志损坏 | 由独立入口连续恢复两次，结果一致。无冲突时仅保留一套有效登记和对应的完整版本，或已确认卸载。有冲突时保留现场且不误报成功。先测进程强退，断电另在可还原的隔离环境验证 |
| [5 · 已实施](#install-step-5) · 首启与外围流程，I08、I11–I13 | 第 2 步后可并行测快速安装中途退出、非默认路径、已缓存同名异包、随附两包中第二包损坏、首次启动中断及重复启动。待文件流程稳定后测全量校验成本 | 不启动错误路径，不覆盖私人包，不重复导入或重置选择。宿主、插件、清理各有可核查结果。报告可复测的耗时和空间基线 |

**发布前另验**　重新构建带当前钩子的交付候选包，核对包内清单和真实历史版本的迁移路径。复跑 `npm run test:registration`、`npm run check`、涉及的 Rust 测试与隔离故障矩阵。普通卸载要观察实际子进程和最终文件、两种登记视图，单列原地 `_?=` 的结果。在允许正常登记的 Windows 环境用随机产品按[登记手册](releasing.md#registration-modes)执行 `--verify-apps-list`，记录安装前、首装后、升级后、卸载后四次观察。继续保留拒写对照，不修改系统安全策略。未完成的实机验证保持待验。

<a id="install-step-1"></a>

### 9.6 第 1 步验证结果 · 构建基线、清单和归属记录 · 2026-12-17

**已实施并完成隔离验收。** 现在可以从安装包追溯到本次构建的模板、钩子和文件清单，再核对安装现场的文件身份与内容。记录中的 `existing` 表示安装前已存在同名路径，不能据此认定原件属于产品。本节记录第 1 步结束时的结果。当时保留原有删除和覆盖行为。现在的处理见[第 2 步](#install-step-2)。

#### 已实现的记录与判定

| 环节 | 校验内容和结果 |
|---|---|
| 构建输入 | [生成器](../apps/framework/desktop/src-tauri/installer-manifest.mjs#L43)核对 x64 当前用户模板、项目钩子、主程序来源和名称、各阶段顺序、写入及删除目标。[控制流基线](../apps/framework/desktop/src-tauri/installer-manifest.mjs#L187)只排除已逐项核实的可变资源操作和构建参数。再与 Worker、运行库及随附资源目录逐项比对。工具链改变时需重审模板 |
| 安装包与复用 | [构建入口](../scripts/desktop.mjs#L11)为每轮分配 ID。`makensis` 编译前后复核输入，[完成打包时](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L457)将最终 EXE 摘要写入 `installer-manifest.json`。[构建回执](../scripts/release-artifacts.mjs#L135)升级为 `dist/app-build.json` v2。发布暂存和[档位复用](../scripts/build-edition.mjs#L88)均重新核对来源与清单。旧回执缺少证据时需重新构建 |
| 首装与升级 | 占用检查通过后[记录同名路径原状](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L360)，仅将已有的完整回执标为待完成。安装后从同一文件句柄读取身份和 SHA-256，核对[实际文件](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L426)和构建预期。卸载键中的 `MokuFile.N` 逐项写入并回读，最后发布 `MokuReceipt`。该头记录代次、清单摘要、版本、数量和根目录身份，结合当前用户、产品与 `InstallLocation` 定位安装实例 |
| 归属边界 | 每项含代次、用途、相对路径、卷、完整文件 ID、创建时间、实际摘要和安装前状态。`new` 表示曾确认路径缺失，`unknown` 表示无法确认。`uninstall.exe` 动态生成，只记录实际身份和摘要。旧包无回执、待完成、代次不一致或现场不符均不能作为归属证明。本步只采集证据，下一步用它判断是否允许覆盖或删除 |
| 隔离观察 | [组包脚本](../tests/desktop/nsis-registration.py#L192)先检查原模板，使用随机测试标识、固定目标、便携输入和测试探针。[独立校验](../tests/desktop/nsis_observations.py#L16)核对重命名的主程序、全部资源、清单与安装包摘要。[私有观察器](../tests/desktop/nsis-registration.py#L448)在各步前后记录文件、登记、快捷方式和合成数据标记，在测试清理前保存失败现场。普通卸载区分成功回执、失败回执和结果未观测，原地运行单列退出码 |

#### 先失败再修复的证据

- [构建和复用回归](../tests/versioning/installer-baseline.test.mjs)先验证旧入口接受了缺回执、同版异包、旧构建结果或不匹配的共享文件。修复后在覆盖档位输出和生成发布归档之前拒绝。
- [模板和文件回归](../tests/versioning/installer-manifest.test.mjs)先验证原检查会放过多余删除。复查时在安装和卸载段外额外插入一条资源删除指令，发现过滤范围过宽。修复后在 `.onInit` 重复删除、在 WebView2 段额外复制、未知子目录、路径别名、主程序改名和资源增减不一致均被拒绝。另补了重装开始前旧回执失效的顺序检查，未实跑同版重装中断。
- 私有首装初次返回 `74`。快照显示基础登记存在、归属头缺失。NSIS 的 `==` 按字符串比较，无法匹配目录属性的 `16` 和 `0x10`。补回归后改用整数比较，重跑首装和升级均能独立核对根目录及全部文件身份。
- 实际 Tauri 打包后，首轮构建回执核对失败。该工具在打包时临时写入 `NSS` 包类型，随后还原为 `UNK`。[新增校验](../apps/framework/desktop/src-tauri/installer-manifest.mjs#L154)只在内存中重建唯一标记的变化，分别计算两个完整文件的摘要。标记歧义和其他字节差异均拒绝。运行时以实际 NSIS 载荷摘要为准。
- [登记与观察回归](../tests/desktop/test_nsis_registration.py#L117)先暴露 INI 模拟跳过全部预检、缺少归属核对、测试清单可被替换或缺失等问题。修复后 INI 只跳过真实登记权限探测，观察器使用已验证的清单副本。旧包没有记录时保留未知状态。

#### 最终验证

| 验证范围 | 结果 |
|---|---|
| 实际打包与复用 | 在独立 `.cache` 目录用已有 x64 宿主和冻结 Worker 执行 `tauri bundle --ci --bundles nsis`。67 个构建输入包括主程序、Worker、64 个运行库文件和随附清单。便携目录逐项比对、v2 回执回读、空测试档位 `--skip-host` 复用均通过，同名异内容安装包被拒绝。本次安装包 SHA-256 前 16 位为 `d92742558368df70` |
| 私有注册表首装及升级 | 1.7.0 首装核实 67 项，含动态生成的卸载器。原目录升级到 1.8.0 后核实 68 项，其中 67 个路径原已存在，新增 `_internal/api-ms-win-core-kernel32-legacy-l1-1-1.dll`。根目录身份保持，代次变化，两个登记视图版本正确 |
| 普通卸载及测试收尾 | 六份前后快照显示合成标记摘要不变，测试产品的桌面和开始菜单链接始终缺失。卸载后目标文件数为零，收到子进程成功回执，未直接观测的退出码留空。卸载项消失，测试脚本另行核实和清理记忆路径。INI 对照单独通过 |
| 自动化 | `npm run check` 共 **728 通过、4 跳过**，版本一致性、类型和架构检查通过。含版本与构建 120 项、登记 42 项，其中本步新增 17 项 Node 回归、9 项登记回归。沙箱内 Python 无法启动，改用普通用户环境复跑。3 项跳过因可选 DSH 原生运行时未配置，另 1 项要求交互式 UE 桌面环境 |

**验收边界**　隔离安装使用本轮钩子和两版便携载荷，未运行正式安装器或历史原装卸载器。未重编 Rust 宿主、冻结 Worker 或六个插件，未跑 Rust、作品管理器独立套件、真实 HKCU 正向登记及 Windows 设置页观察。未修改系统安全策略、正式产品登记或执行发布。

<a id="install-step-2"></a>

### 9.7 第 2 步验证结果 · 阻断资源误删、错误覆盖和目录越界 · 2026-12-17

**判定规则**　只有构建清单、同代安装记录和当前文件三者吻合才允许处置已有文件。首装不接管同名文件，即使内容相同也保留。升级仅支持原目录中的兼容清单，可以新增路径。旧版无完整回执、旧文件不在新清单、主程序改名或换目录时停止。第 9.1–9.4 节中的模板行号、默认模板行为及静态分级保留为实施前记录。

#### 先补回归得到的失败证据

| 风险 | 修改前或复查中实际观察 |
|---|---|
| I01、I04 | [资源测试](../tests/desktop/nsis-resource-safety.py)在随机目录和私有注册表实跑。首装将 22 字节同名 Worker 覆盖为 2,603,663 字节。另一组原地改写 Worker，原位卸载删除改写件。两次均返回 0。分别见本地 `.cache/MokuTest6e226fc4ce572caf` 和 `.cache/MokuTest5289aeb5c97acf3e` 中的 `conflict.json` |
| I10 | 第一轮保护仅核对部分登记。改发布者、加入陌生值、加入带值子键，三次原位卸载均从 68 个文件变为仅剩正在运行的卸载器，且登记消失。补查登记字段、类型、额外值和子键，操作中重新读取 |
| I05、I13 | [下载测试](../apps/framework/desktop/src-tauri/src/module_packages/catalog/tests.rs)复现同名异内容被覆盖、取消误删重建的临时文件、联接指向的外部目录多出文件。仅以 `FILE_READ_ATTRIBUTES` 打开的目录仍可被移走。加入目录列举访问并禁止共享删除后，目录改名被挡住 |
| I02、I09、I11、I13 | [模板回归](../tests/versioning/installer-template.test.mjs)和[快速安装回归](../tests/desktop/test_quick_install.py)先暴露不受控旧命令、按路径移除、共享目录清理及强制覆盖等入口。旧模板递归清理用户数据、真实快速安装覆盖私人包与 WebView2 临时文件误删只有静态证据，未对真实环境执行破坏性复现 |

#### 本步实现

- [构建检查](../apps/framework/desktop/src-tauri/installer-manifest.mjs)核对[模板](../apps/framework/desktop/src-tauri/installer.nsi)中的解压与清理清单、调用顺序和固定控制流。[编译器入口](../scripts/build-installer-guard.mjs)把相对路径、用途和摘要编入当前包专用的 x86 Unicode NSIS 插件。构建回执还核对插件源码和编译脚本。用同一 NSIS 进程持有文件句柄及私有注册表映射。
- [文件保护](../apps/framework/desktop/src-tauri/installer-guard.cpp)逐层打开并保持本地固定磁盘上的目录，核对最终路径、根身份和对象类型。重解析点、路径别名及多硬链接文件拒绝处理。只从包内清单选取目标，校验登记、代次、身份与完整 SHA-256。由[安装钩子](../apps/framework/desktop/src-tauri/installer-hooks.nsh)在旧回执失效或主程序删除前调用。先核对全部已有目标和解压到临时目录的载荷，再按已核对的句柄处置原文件，新文件只用独占新建。重新出现的同名文件不会按路径再删。
- 取消直接调用旧卸载命令、按旧名删除和递归清理共享数据的选项。普通卸载保留目录、位置记忆、启动项及用户数据。只创建缺失的快捷方式，按安装根、链接文件身份和完整内容核对，修改过的链接保留。WebView2 下载改用本次插件临时目录内的随机文件名。错误码及构建要求见[发布手册](releasing.md#registration-modes)。
- [快速安装](../scripts/quick-install.ps1)移除完整性级别调整，按[档位与安装回执](../scripts/quick_install.py)验证安装包及实际宿主位置，收件箱同名同内容复用，异内容报冲突，拒绝投递到重定向目录。存在便携标记且未显式指定数据根时提示手动导入。[Windows 下载](../apps/framework/desktop/src-tauri/src/module_packages/catalog/download.rs)持有目录和本次临时文件句柄，无替换发布，取消时仅按该句柄清理。

#### 隔离验收与复查

| 层次 | 可核实结果 |
|---|---|
| [资源矩阵](../tests/desktop/nsis-resource-safety.py) | 47 个冲突场景均在破坏性操作前停止，现场记录在 `.cache/MokuTest05d5e97546ecec18/observations/`。其中 37 次为 `85`，10 次为 `84`。原位 `_?=` 正向卸载只保留运行中的卸载器，正常首装、原目录升级和 `/S` 卸载完成且目标文件数为零。保留 `_internal`、`bundled-modules` 两个空目录。对 Worker、`_internal/base_library.zip`、随附清单和卸载器验证首装同名、升级前异内容替换、等内容副本、原地改写及占用。前三类另测卸载，拒绝执行被改动或锁定的卸载器。还覆盖 Worker 硬链接、根或父目录联接、缺失回执、旧主程序名、A 缺主程序而 B 已登记及三种外来登记。检查前后文件身份、摘要、两种登记视图、外部对照和数据标记 |
| 删除后重建 | `--case recreate` 仅在私有测试包中注入重建。按原句柄删除成功后分别放回 Worker、运行库、清单和卸载器的同名文件。四组均收到子进程失败回执 `86`，新文件及登记保留。前三组的原卸载器仍在，最后一组不再执行重建的卸载器。首轮拒绝共享写时，测试自身的改名也被挡住，未计为成功。改为禁止共享删除并在操作前复查各级目录。每次先核实新对象实际到达目标路径，再比较身份和 SHA-256。普通 `/S` 以子进程回执为准 |
| 快捷方式与共享根 | `--case profile` 将桌面、开始菜单、Local 和 Roaming 指到私有目录，NSIS 生成两条真实 `.lnk`。开始菜单原件清除，编辑过的桌面链接及两处独立插件数据逐项不变。勾选清理入口已经移除，按模板回归验证，无对应交互动作 |
| [主程序与登记回归](../tests/desktop/nsis-registration.py) | `--private-busy` 验证检查后新增读锁返回 `79`、持续占用返回 `77`，短暂占用释放后正常卸载。`--private-replace` 的检查后调换、同内容副本、身份缺失和损坏均为 `82`，`--private-rewrite` 的中间和末字节改写均为 `83`，恢复后正常卸载。`--private-recreate` 保留 52 字节的新文件。`--private-faults` 两组相互独立，错误发布者安装 `74` 后卸载 `84`，现场不变。另一组完整安装后注入卸载项残留，返回 `76`。INI 模拟正向通过，错误版本为 `74` 后 `84` |
| 构建与自动化 | Tauri x64 `bundle --ci --bundles nsis`、便携目录及 v2 回执复核通过。构建 ID `b70a2e5f-3772-4108-902d-e6fc9e7057e4`，67 项构建输入，安装后另记卸载器。`npm run check` **747 通过、4 跳过**，版本、类型、架构检查均通过，含版本与构建 126 项、登记与外围脚本 55 项。4 项跳过涉及未配置的可选 DSH 原生运行时和 UE 交互桌面。`npm run desktop:test` 148 通过、5 忽略。其中 Rust 索引与下载 20 项。快速安装 6 项使用合成文件或源码检查 |

**回执与文件释放**　重跑主程序替换及改写时，测试曾在子进程写出失败回执后马上读取回执或原卸载器，遇到 `PermissionError`。回执不能证明所有文件已释放。[观察器回归](../tests/desktop/test_nsis_registration.py)覆盖回执短暂不可读、保留文件仍被占用和持续拒绝。测试端仅读取时遇到该异常才等待，最多 5 秒，持续失败按原异常报告。仍要求原始错误码、文件身份、摘要和登记逐项相符。两组隔离复跑通过。

**复测条件**　普通卸载曾在删除前间歇返回 `85`。为保护临时占用中的文件，仅对取得句柄时的共享冲突短暂重试，成功后仍须核对身份和摘要，不重试按名删除。早期失败没有记录具体持有者。并行组包曾触发 120 秒编译超时，改为限制并发，仅将 `makensis.exe` 上限调至 300 秒，安装与卸载运行上限保持 120 秒。同一轮并发下前端测试初始化也曾超时，未改前端或测试阈值，降低并发重跑整套检查通过。Rust 首次链接在默认临时目录报 `LNK1104`，仅在测试进程使用工程 `.cache` 临时目录后通过。

**验收边界**　本轮安装操作使用随机产品、私有 Windows 注册表或 INI，宿主和 Worker 复用已有二进制。两版载荷都使用当前保护逻辑组包。没有运行历史原装卸载器、正式安装器、真实账户正向登记、Windows 设置页观察、联网安装 WebView2、真实快速安装或真实收件箱投递。未改变系统安全策略，未发布。

**第 2 步结束时的边界**　确认原件后才允许移除，无法保证后续写入一定成功。`86` 或登记失败时可能已经移除部分原文件，也可能留下本次文件。若卸载器路径已被重建，保留登记也不能证明该路径可安全运行。此时应保留现场，从可信安装介质核实修复，不能直接启动同名程序。当前用户的回执用于核对归属，无法抵御同时伪造本地登记和文件的写入者。登记复查及后续操作仍有时间窗口。其后补充的备份与回滚见[第 3 步](#install-step-3)。持久日志和中断恢复见[第 4 步](#install-step-4)。批量投递重试、首启、强退遗留文件回收和性能评估见[第 5 步](#install-step-5)。

<a id="install-step-3"></a>

### 9.8 第 3 步验证结果 · 安装、升级和卸载失败后的备份与恢复 · 2026-12-17

**结论**　安装器或卸载器仍在运行且能处理错误时，提交前失败会撤回本次新增、移回原件并恢复登记。遇到同名新件就保留双方，继续恢复其他对象。提交后清理失败单独报告。I03、I04、I07、I10 本步只覆盖下列路径。I06 的跨进程恢复见[第 4 步](#install-step-4)。

#### 先补回归，再核对失败现场

- [登记回归](../tests/desktop/test_nsis_registration.py)对照第 2 步留存的前后快照。私有首装返回 `74` 后仍有 68 个文件、卸载项和位置记忆，见 `.cache/MokuTest08e5ab3b83121488/observations/02-after-install.json`。完整安装后卸载返回 `76`，68 个文件只剩原地运行的卸载器，登记仍在，见 `.cache/MokuTest20ddb750fc621e05/observations/04-after-uninstall.json`。
- [文件与登记断言](../tests/desktop/test_nsis_rollback.py)要求还原前后的根目录身份、文件身份和摘要、两个登记视图的类型与内容、快捷方式和模拟数据一致。等内容副本、只有错误码、仍发成功回执都不算恢复。第 2 步的 Worker 重建现场虽以 `86` 拒绝，主程序已移除，原 Worker 没有备份。
- [模板](../tests/versioning/installer-template.test.mjs)与[构建](../tests/versioning/installer-manifest.test.mjs)回归先检出暂存、预检、回滚和提交顺序缺口。[原生登记测试](../tests/versioning/installer-registry.test.mjs)还覆盖没有写入任何值时，不能删除其他操作新建的空键。追加私有 WiX 对照时，原逻辑遇同名同发布者的 GUID 登记仍返回 `0`。追加“卸载项已删除”探针时，原测试包未触发该故障，仍收到成功回执。后者是注入点缺失，未据此认定真实系统出现过该故障。

#### 备份、提交和恢复规则

1. [模板](../apps/framework/desktop/src-tauri/installer.nsi)把完整载荷和动态卸载器解到本次插件临时目录。[文件保护](../apps/framework/desktop/src-tauri/installer-guard.cpp#L546)核对清单、原件、位置、版本和目录身份，检查目标卷空间，并用临时对象验证同卷改名、身份保持和删除。新文件在安装根的 `.moku-backup-<唯一标识>` 内逐项复制校验，全部就绪后才切换。拒绝降级、迁目录和未经验证的旧安装。[同名 WiX 登记](../apps/framework/desktop/src-tauri/installer-guard.cpp#L429)会提示改用原 MSI 维护工具，不执行登记里的命令。
2. [替换和卸载](../apps/framework/desktop/src-tauri/installer-guard.cpp#L613)按已校验句柄移动原件，目标有文件就停止。普通卸载把原卸载器留到最后，原地 `_?=` 对照保留正在运行的文件。卸载涉及的自有链接在同一父目录备份为 `.moku-link-<唯一标识>`。[登记快照](../apps/framework/desktop/src-tauri/installer-registry.h)保存在进程内，区分键值缺失、原类型与原始内容。写入前后复核当前值，撤销卸载登记前再次比对。
3. [提交](../apps/framework/desktop/src-tauri/installer-guard.cpp#L805)前同时核对新增、备份和预期登记。开始变更后检测到提交前失败时，经[回滚入口](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L94)逆序撤回仍属本次的文件、移回旧件并恢复登记。只尝试删除本次创建且身份仍匹配的空目录。首次安装与升级保留其他文件、应用和插件数据。用户在完成页单独选择创建桌面链接时，安装已经提交，失败只提示。
4. **冲突要保留现场**　`88` 表示登记快照、比对或恢复无法安全完成。核对错误详情指向的路径，停止启动同名文件。先将后来出现的对象单独保留，再按原回执核对备份的文件 ID 和 SHA-256，确认原路径空闲后在同卷移回原件。无法确认时保留备份，人工核查。登记冲突不能靠覆盖键值修复。提交后清理失败返回 `89`，核对已生效状态，不回退已提交的版本。具体操作见[发布手册](releasing.md)。

#### Windows 隔离验证

| 场景 | 验证结果 |
|---|---|
| [失败与重试矩阵](../tests/desktop/nsis-rollback.py) | **20/20 通过**。最终复测记录在 `.cache/MokuTestad5193de752fc0d3/observations/`。首装覆盖目录不存在、已有空目录、已有私人文件。注入依赖失败 `1`、登记权限 `73`、空间或卷能力不足 `87`、第 3 个文件发布失败和快捷方式失败 `86`、登记失败 `74`。覆盖同版重装、1.7.0 升级 1.8.0、降级和换目录拒绝、WiX 拦截。卸载移走部分文件后失败 `86`、撤销登记后失败 `76` 都能恢复并重试。升级冲突 `88` 先取证，再模拟人工隔离新 Worker、移回原件，重试升级及卸载成功，新件仍在 |
| [登记故障](../tests/desktop/nsis-registration.py) | `--private-faults` 独立验证错误发布者 `74` 后无本次文件、卸载项或位置记忆，同包重试成功。原地卸载登记残留 `76` 后恢复 68 个文件和登记，原卸载器重试成功。分别见 `.cache/MokuTest4d7ffcb73e84ba26`、`.cache/MokuTest70be7a8ac0f40a49`。INI 正向与错版本对照均通过，无关节保留 |
| 模式与取消 | `--wizard` 在非静默目录页回调模拟取消，返回 `2`，旧版及数据逐项未变。随后单独用 `/P /NS /UPDATE` 升级并卸载通过，见 `.cache/MokuTest734e5f13abb867a3`。第 2 步已移除先卸旧版的路径。标准压缩 `--private-hive` 复测 `/S`、`/S /NS /UPDATE` 和普通卸载子进程，两个视图均核对通过，见 `.cache/MokuTest7f52d44be4f94a9d` |
| [第 2 步保护复测](../tests/desktop/nsis-resource-safety.py) | **47 个冲突、1 组模拟用户目录、4 类重建全部通过**。Worker、运行库、清单和卸载器路径被新件占用时，子进程均返回 `88`，保留新件和对应原件备份，恢复其他文件及登记。私有测试日志核对实际备份路径。主程序占用、同名重建、替换、原地改写四组也通过 |
| 提交后清理 | `--cleanup-only` 在本次备份目录放入无关回执文件，返回 `89`。新版及登记已生效，该版本卸载器可以执行，卸载后无关文件仍在。见 `.cache/MokuTest7d0a2c1451c102cb` |
| 构建与自动化 | 独立目录运行 Tauri x64 `bundle --ci --bundles nsis`，便携目录和 v2 构建回执校验通过。构建 ID `f91f24c9-679d-42e4-be08-2536ca91ebfc`，67 个输入，安装后另记卸载器。版本与构建 129 项、登记离线测试 60 项通过。 `npm run desktop:test` **148 通过、5 忽略** |

**全仓检查**　`npm run check` 最终整轮 **755 通过、4 跳过**，版本一致性、类型和架构检查通过。3 项依赖可选的 DSH 原生运行时，1 项要求交互式 Windows 桌面。前两轮分别在 UE 启动器等待异步构建完成的 8 秒期限、DeepSeek Harness 子进程进入运行状态的 15 秒期限内未达到预期。未改插件或放宽超时，整轮重跑均通过，未确定超时根因。

**验证边界**　使用随机产品名、私有 Windows 注册表或 INI 和测试目录，两版便携载荷都用当前模板重打包，多组故障测试用 zlib 加速。依赖、权限、卷能力与空间失败在私有包注入，未下载 WebView2、改系统安全策略、写满磁盘或安装真实 MSI。已验证旧版原件、登记、快捷方式恢复和后续维护可用，未实际启动恢复出的宿主或 Worker。目录页使用回调模拟取消，未人工点击。未运行正式安装包、历史原装卸载器、真实 HKCU 正向登记或 Windows 设置页验收。打包复用已有宿主和冻结 Worker，未重新构建完整分发包或发布。

**第 3 步结束时的边界**　当时登记检查与写入之间仍有竞争窗口，内存快照随进程结束而丢失。进程中断、并发维护、跨进程日志与重复恢复结果见[第 4 步](#install-step-4)，物理断电未验证。首启、批量投递、强退遗留清理和性能验收见[第 5 步](#install-step-5)。

<a id="install-step-4"></a>

### 9.9 第 4 步验证结果 · 进程中断恢复和并发保护 · 2026-12-17

**结论**　I03、I06 已覆盖安装、升级和卸载进程意外退出后的恢复。原安装目录之外的可信安装包提供独立入口。使用**产生该操作的同一构建**执行 `/S /NS /RECOVER`，只处理未完成记录。无记录时返回 `0`，不安装、不升级、不卸载。常规维护入口也先检查和恢复，成功后才继续本次操作。锁冲突返回 `90`，无法核验或恢复返回 `91`。见[发布手册](releasing.md#registration-modes)。

#### 先补回归得到的证据

| 问题 | 修改前或联调时实际观察 |
|---|---|
| 恢复命令误入安装流程 | [隔离测试](../tests/desktop/nsis-interruption.py)用第 3 步模板重打 1.7.0。无日志时 `/RECOVER` 进入安装 Section，被隔离目录检查以 `71` 拦截。显式加测试目录 `/D=` 后返回 `0` 却新增 67 个文件。见 `.cache/MokuTestb31b15c32718c558/observations/` |
| 恢复中再次中断 | [登记回归](../tests/versioning/installer-registry.test.mjs)复现卸载键只重建部分值、首装撤到空键时再恢复返回 `88`。另验证重建过程中第三方写入陌生值后，不能继续合并原登记 |
| 恢复进度无法写入 | 初版恢复只取得日志的读和删除权限。部分登记后中断，再恢复从 68 个文件撤到 67 个就返回 `91`，日志长度停在 84,886 字节。已为待恢复日志单独取得读、写和删除权限，保留普通文件的访问约束 |
| 丢失完整提交记录 | 日志逐条校验仍可能接受被截短的完整前缀。`.cache/MokuTest37b1b3b240f01d4b/observations/lost-commit-refusal.json` 记录了截去最后一条提交记录后，恢复返回 `0` 却将已提交的 68 个文件撤至 0。新增独立尾部校验，宿主也拒绝仅剩非空锁记录的情况 |

#### 实现与判定规则

1. [维护入口](../apps/framework/desktop/src-tauri/installer.nsi)在读取记忆路径及执行维护操作前，先在当前用户本地应用数据目录的 `.moku-maintenance-MokuDesk` 中独占打开 `lock`。[Windows 宿主](../apps/framework/desktop/src-tauri/src/maintenance.rs)按 Tauri 的 NSIS 标记识别安装版，[启动入口](../apps/framework/desktop/src-tauri/src/lib.rs#L271)在创建插件、Worker 和单实例路由前取得共享读锁，持有至退出。等待用户正常关闭应用，不按进程名强退。安装器启动宿主前释放独占锁。便携版及开发版不使用这把锁。
2. [持久日志](../apps/framework/desktop/src-tauri/installer-journal.h#L165)在移动原件或写登记前记录本次标识、构建清单摘要、根目录身份和原登记。新件复制时先设置关闭即删除，校验并记下身份、摘要后才解除。逐项记录发布和原件移动意图、链接备份、登记预期值、撤销登记、提交决定及恢复进度。每条记录使用当前用户的 Windows 数据保护接口保护并关联前一条，写入后刷新。另在独占锁文件保存日志长度与尾部校验信息，正常收尾后锁文件为空，`pending.bin` 移除。
3. [恢复入口](../apps/framework/desktop/src-tauri/installer-journal.h#L216)先核对整份日志、构建、允许处理的路径和根目录身份。提交前按现场身份及摘要逆序撤回本次新增，移回原件，按原类型和值恢复登记。已移回的原件可再次核验。提交后核对已生效的文件和登记，只清理可确认的备份。恢复中发现同名新件就保留双方及日志，待解除冲突后重试。已核验并完成的恢复动作不重复破坏新对象。
4. [登记恢复](../apps/framework/desktop/src-tauri/installer-registry.h#L209)重建卸载键时通过注册表键的 class 元数据原子标记本次操作，只补齐同一操作已核验的部分登记。重建键会保留该 class 标记。首装回滚时用临时归属标记区分本次撤空的键与第三方空键，成功后移除。登记值的原始类型和内容保持不变。

#### 隔离验证与构建

| 范围 | 结果 |
|---|---|
| [中断、恢复和互斥](../tests/desktop/nsis-interruption.py) | **29/29 通过**。见 `.cache/MokuTest6065be2976077e9c/observations/`。首装、升级和卸载分别覆盖意图写入后、复制中、移走原件后、登记只写部分、撤销登记后、提交前后、回滚与清理中断等适用阶段。恢复文件或登记时再次中断，重新恢复并连续执行两次，核对根身份、文件 ID 和摘要、双视图键值类型、链接与模拟用户数据。正常升级入口可先恢复再继续。暂停持锁安装器，同时尝试第二个安装、独立恢复及原地卸载，均返回 `90`，持锁安装器继续完成 |
| 日志与冲突 | 模拟同名文件重占、单字节日志损坏均返回 `91`，保留证据，排除冲突或撤销测试损坏后完成恢复。另做 **1/1** 完整提交记录截断对照，返回 `91` 且已提交安装不变，恢复日志后两次恢复一致，随后可卸载。见 `.cache/MokuTest074da885273cbbfd/observations/lost-commit-refusal.json` |
| 既有安装回归 | 本次重编的 1.8.0 宿主配合 1.7.0 载荷通过[第 3 步](#install-step-3) **20/20** 失败与重试矩阵，见 `.cache/MokuTest1de21aebab5ec69b`。标准压缩私有包首装、原地升级、普通卸载子进程及登记双视图核验通过，见 `.cache/MokuTest34ff67dc80ac997f` |
| 宿主和构建 | Windows 宿主锁回归 **5/5**，覆盖多实例共享、独占互斥、日志残留、非空锁、异常锁文件及非安装版。最小探针实测 `UNK` 和 `NSS` 分别识别为无安装标记和 NSIS。已离线重编启用 `tauri/custom-protocol` 的发行宿主，独立目录 Tauri NSIS 打包、67 项便携输入及 v2 构建回执核验通过。构建 ID `916e2853-a0c9-4d7f-ac56-0c7db94797e8` |
| 自动化 | `npm run check` **764 通过、4 跳过**，含 133 项版本与构建、65 项登记离线检查。版本一致性、类型及架构检查通过。3 项跳过因未配置可选 DSH 原生环境，1 项需要交互桌面。`npm run desktop:test` **153 通过、5 忽略**。MSVC x86 插件及私有注册表、INI 回归通过 |

**证据边界**　测试使用随机产品、私有 Windows 注册表和临时用户目录。中断探针只编入重定向注册表的隔离包，在指定位置由测试进程自行退出，`92` 用于辨认测试中断。卸载启动器可能先返回 `0`，另核对实际子进程发出的标记及锁释放。中断矩阵用当前模板和已有的两版便携载荷重打包，压缩使用 zlib。宿主启动保护通过锁回归和标记探针验证，未在正式用户环境启动安装版宿主。发行构建复用已有前端和冻结 Worker，未发布或写入正式产品登记。

**未验证与后续**　已验证进程退出后的恢复，未实测整机重启、物理断电、磁盘损坏或每条系统调用之间的任意中断。无法验证的残缺日志、构建不符、登记或路径冲突要求保留现场。该锁协调遵守协议的进程，无法阻止其他程序直接改写文件或登记，也不能覆盖未集成此保护的历史发行版。首启、批量投递、强退清理和性能验收见[第 5 步](#install-step-5)。

<a id="install-step-5"></a>

### 9.10 第 5 步验证结果 · 首启、快速安装、批量投递、强退清理和性能 · 2026-12-17

**结论**　随附页签先整批核验，依靠已有导入回执恢复。快速安装把宿主、收件箱投递和启动请求分开报告。Windows 下载和投递临时文件由创建句柄回收。隔离测试覆盖了真实进程退出、文件系统和私有登记。受限的脚本入口、未能启动的桌面冒烟和临时文件回收边界见下文。

#### 修复前复现与修复后验收

| 编号 | 新增回归先复现的行为 | 修复与实测 |
|---|---|---|
| I11 · 安装与重试 | [快速安装回归](../tests/desktop/test_quick_install.py)中，第二包损坏时仍请求运行安装器，旧脚本也没有跳过重建的重试入口。开发中还发现恢复后无登记仍会再次安装、缺少日志能力的旧回执仍能进入恢复路径 | [调用安装器前](../scripts/quick_install.py#L311)核对档位、构建记录、全部校验项、包内 ID 与版本。遇到未完成维护时由安装器核对日志并恢复，之后须重新取得锁、复查登记及逐文件身份和内容。[离线重试](../scripts/quick-install.ps1#L64)只认原构建，拒绝无登记、不同构建、被替换的 Worker 或卸载器。只向核实的实际安装路径请求启动 |
| I11 · 批量投递 | 第二包复制时子进程以 `93` 退出，先前已发布第一包，另留半个 `.part`。修复初版在改名前过早撤销删除标记，强退留下完整临时包 | [投递](../scripts/quick_install.py#L119)先检查全部目标，暂存并核验所有缺项，再逐包按句柄独占改名。改名后才解除关闭删除标记，复查文件身份和摘要。复制中断不发布前缀，发布中断可补缺，晚到的同名文件和用户原包不被覆盖。投递成功与用户导入、启用分别确认 |
| I12 · 随附包 | [真实 ZIP 回归](../apps/framework/desktop/src-tauri/src/module_packages/store/bundled_tests.rs)复现第二包损坏或身份不符仍留下前一包、接受其他宿主版本、重复启动漏检已有副本损坏等问题 | [首启入口](../apps/framework/desktop/src-tauri/src/module_packages/store/bundled.rs#L58)核对构建声明，发行构建还嵌入清单原文。先校验整组摘要、身份、数据兼容性和本地冲突。子进程导入第一包后以 `73` 退出，保留 1 个版本及 1 条导入记录，选择与确认均为 0。重启后共 2 个版本、2 项选择、0 项确认。再次启动 `registry.json` 逐字节相同。另验已有选择、禁用与确认不变 |
| I13 · 下载 | [下载回归](../apps/framework/desktop/src-tauri/src/module_packages/catalog/tests.rs)复现跨版本同名冲突、不可信目录组件、误用硬链接和可定位临时文件。跳过析构时遗留临时宿主附件与插件包 | [宿主附件缓存](../apps/framework/desktop/src-tauri/src/module_packages/catalog/download.rs#L493)按版本和摘要分目录，旧平铺附件仍可定位。[临时文件](../apps/framework/desktop/src-tauri/src/module_packages/catalog/download.rs#L238)在独占目录创建时绑定关闭删除标记。Windows 子进程以 `71` 退出后 `.part` 和临时 `.ndpkg` 均消失，已发布附件、外来文件、并发下载均保留 |
| I13 · 安装暂存 | 复查第 4 步的隔离中断目录，22 个目录共残留 1,285 个载荷文件。正常退出的早期性能样本也留下 9 份 `MokuGuard.dll`。清理载荷后追加断言，再复现 4 份暂存快捷方式残留 | [载荷](../apps/framework/desktop/src-tauri/installer-guard.cpp#L572)整组验证后、修改安装目录前按原句柄标记删除。[暂存快捷方式](../apps/framework/desktop/src-tauri/installer-guard.cpp#L679)限定在当前插件所在目录，核实普通单链接文件后按句柄清理。正常提交和回滚等路径在最后一次调用后卸载插件，允许 NSIS 清理。中断测试在恢复前即检查残留，不由测试代清 |

**离线实包**　以现有 `minimal` 0.30.0 档位核对双包投递，并以第 4 步的 1.8.0 安装包和构建回执、`virtual-partner` 1.12.6 与 `companion-studio` 0.5.1 重组隔离档位。模拟非默认目录登记、动态卸载器及启动，在临时数据根连续两次运行 Python 重试，核验 68 项，用时 172 / 110 ms，安装器调用 0 次，模拟启动请求 2 次。包的文件身份及摘要保持一致。见 `.cache/quick-step5-fo9x652v/observations.json`。未在真实用户目录运行一键安装。

#### I08 · 性能验收

[私有测量脚本](../tests/desktop/nsis_performance.py)运行于 Windows x64 10.0.26100、AMD64 Family 26 Model 68、Python 3.11.9，保持发行压缩配置。每组跑 5 个完整周期，分别是首轮、3 轮预热和 1 轮占用。每轮核对文件清单、登记、卸载及维护锁。下表使用最终代码生成的私有测试包，1.7.0 首装 66 项、62,799,256 字节，原地升级到本步重编的 1.8.0，67 项、63,567,968 字节，再卸载。记录见 `.cache/MokuTestf28f19788a7779fb/observations/performance.json`。

| 场景 | 总耗时 ms | 维护区间 ms | 占用检查 ms | 进程读 / 写 MiB | 峰值 / 额外空间 MiB |
|---|---:|---:|---:|---:|---:|
| 首轮 · 首装 | 5171 | 4474 | 0.4 | 487.62 / 181.07 | 120.41 / 120.41 |
| 首轮 · 升级 | 6127 | 5424 | 17.9 | 673.16 / 183.38 | 181.96 / 121.91 |
| 首轮 · 卸载 | 1496 | 885 | 15.2 | 223.65 / 0.67 | 61.31 / 0.53 |
| 预热中位数 · 首装 | 5047 | 4618 | 0.4 | 487.62 / 181.07 | 120.57 / 120.41 |
| 预热中位数 · 升级 | 5755 | 5421 | 18.6 | 673.16 / 183.38 | 182.12 / 121.91 |
| 预热中位数 · 卸载 | 1472 | 974 | 18.2 | 223.65 / 0.67 | 61.31 / 0.37 |
| 短暂占用 · 升级 | 6914 | 6405 | 521.4 | 673.16 / 183.38 | 182.12 / 121.91 |

**相同载荷下的前后对照**　另固定 1.7.0 及第 4 步的 1.8.0（67 项、63,522,400 字节），对比修改前与减少重复读取后。对照用 `/NS` 跳过快捷方式，测量在补充暂存快捷方式清理之前完成。原始记录分别见 `.cache/MokuTest6a976a48c0a0b421/observations/performance.json` 和 `.cache/MokuTestef79ccc60166c6cd/observations/performance.json`。

| 预热中位数 | 改前 → 改后耗时 ms | 改前 → 改后读量 MiB | 读量减少 |
|---|---:|---:|---:|
| 首装 | 4,786 → 4,527 | 547.64 → 487.59 | 11.0% |
| 升级 | 5,682 → 5,559 | 793.61 → 672.83 | 15.2% |
| 卸载 | 1,265 → 1,025 | 284.20 → 223.46 | 21.4% |

- **优化范围**　[移动已有文件](../apps/framework/desktop/src-tauri/installer-guard.cpp#L613)只在独占句柄持续有效时复用已核验摘要。[发布](../apps/framework/desktop/src-tauri/installer-guard.cpp#L342)改名后检查身份，重开目标读句柄并重新核验。仍校验备份、回滚对象、提交时的内容与登记。计时受本机负载影响，部分采样与其他回归并行，3 次预热结果仅作本机基线。
- **时间口径**　首轮新建隔离现场，不主动预热。构建、输入摘要和系统缓存仍可影响结果，未清理系统缓存，无法证明严格冷缓存。预热轮先读入安装器或卸载器和当前安装树。总耗时从发起进程到退出，异步卸载等到子进程成功回执且维护锁可用。维护区间从取得锁并完成入口检查到提交完成，未含最终界面回调。另在升级首次检测到占用后继续持有读句柄 350 ms。
- **字节口径**　进程读写取实际执行维护的进程到提交时的 I/O 计数，包含缓存读取及探针开销。每次遍历后间隔约 10 ms，统计安装树、维护目录和私有临时目录的逻辑文件长度。额外空间为峰值减操作前基数。实测目录正在删除时可短暂拒绝访问，移动文件也可能被一次遍历重复计入，已加[计量回归](../tests/desktop/test_nsis_performance.py)和有限重采样。改后峰值须连续两次读到，改前为单次采样。采样可能漏掉瞬时峰值，不能当作磁盘实际读写或安装所需空间上限。

#### 构建、回归与剩余边界

| 范围 | 本轮结果 |
|---|---|
| 全仓与类型 | `npm run check` **791 通过、5 跳过**。版本、类型、架构检查通过。含 134 项版本与构建、[登记与安装离线回归](../tests/desktop/) 91 通过、1 跳过。快速安装 27 项中 26 项通过，PowerShell 7 的 `-File` 隔离参数录制通过，Windows PowerShell 5.1 受本机执行策略限制跳过。另 3 项依赖 DSH 可选运行时，1 项需要交互桌面 |
| 桌面代码 | `npm run desktop:test` **172 通过、5 忽略**。其中 Store 28 项、Catalog 25 项，分别含新增 14、5 项。离线发行模式编译、MSVC x86 插件、Tauri NSIS 和便携目录打包、构建回执复核通过。复用原有前端和冻结 Worker。构建 ID `ed612957-75f6-4819-a925-4f4bf7745ded`，安装包 SHA-256 `2cc9ceffcc60e63722470d4686afc7e8864fbad9c59f9cef89f6a40c6c19cfac`，位于 `.cache/installer-step5-01dce224/` 下 |
| 私有登记 | 当前模板与两版便携载荷生成的测试安装器已验证首装、升级和普通卸载，两个登记视图均清空。检查后出现读锁返回 `79`，持续占用返回 `77`，短暂占用释放后同一子进程完成卸载。发布者与卸载残留注入分别返回 `74`、`76`，撤销注入后可重试。见 `.cache/MokuTest68e2a697c24e87dd`、`.cache/MokuTest90347a5553b34e80`、`.cache/MokuTest034a5062f567181b` |
| [失败与重试](../tests/desktop/nsis-rollback.py) | **20/20 通过**，含安装失败、升级、卸载、冲突与撤销故障后的正常重试。见 `.cache/MokuTest11f9b224860c1ce1/observations/` |
| [中断与并发](../tests/desktop/nsis-interruption.py) | **29/29 通过**，另有 **1/1** 截去完整提交记录时拒绝恢复。每次中断后、恢复前检查安装载荷和暂存快捷方式。见 `.cache/MokuTestd68d7b98b1626a83`、`.cache/MokuTest6576ed64e24bda63`。中断、占用和回滚等专项用例采用隔离包 zlib 加速，性能实测保留发行压缩 |

**占用与重试**　并行运行中断和回滚两组时，各有一次打开 `uninstall.exe` 失败，子进程返回 `85`。改为分开运行后回滚组又出现一次。三次均在预设故障点之前停止。复查中断和回滚快照无变化，另一次逐项复查升级后的 69 个文件记录完全一致。现场为 `.cache/MokuTest0c2e68e666511a87`、`.cache/MokuTest29cc7e87990703ae` 和 `.cache/MokuTestaf41dd738028410e`，早期日志未记录具体占用者或底层系统错误。

新增[卸载器占用对照](../tests/desktop/nsis-registration.py#L973)，在收到卸载预检信号后继续持有读句柄 1.8 秒，修复前触发 `85`（`.cache/MokuTeste068512ae21ccff5`）。[获取句柄](../apps/framework/desktop/src-tauri/installer-guard.cpp#L234)时仅为异步卸载子进程检查原卸载器的共享冲突提供约 4 秒等待，其他文件仍约 1 秒。新句柄仍须通过身份与摘要校验，不重试按名删除。现在短暂占用解除后同一子进程卸载成功，持续占用时返回 `85`、记录 `Win32 32`，文件及登记均保留。对照证明了共享冲突可以触发此现象，无法追溯前三次的实际持有者。

**第 5 步结束时的清理边界**　Windows 句柄保护覆盖新版本创建的投递和下载临时文件，以及经过校验的 NSIS 暂存文件。下载强退可留下空的 `.receive-UUID` 目录。NSIS 完成解压但还未核验时发生中断，仍可能留下未接管的载荷。进程强退时已加载的插件 DLL 和 NSIS 自身的卸载副本不在清单内。两组中断试验共留下 32 份 `MokuGuard.dll`、32 份 `System.dll`，未发现 `payload` 文件或暂存 `.lnk`。最终性能组没有遗留 `MokuGuard.dll`，仍见 1 份 NSIS 自复制的 `Un.exe`。未按路径、文件名或时间扫描清理旧现场、正式临时目录或用户下载。未验证 Unix 强退、断电和整机重启。此后新增的归属回执及回收验收见[第 9.11 节](#install-scratch)。

**桌面与发布边界**　当前发行配置的随附列表为空，多包首启以 Rust Store 和真实测试 ZIP 运行。尝试以独立数据目录启动本轮便携版 `--smoke-test` 时，Windows 返回“操作已被用户取消”，未取得桌面首启或重复启动结果。没有调整或绕过系统策略，未联网执行快速安装，未写入正式产品登记，未发布。

<a id="install-scratch"></a>

### 9.11 I13 补充验收 · 强退及卸载后回收 NSIS 临时文件 · 2026-12-17

**结论**　新安装器在下一次同产品维护时核验并回收有归属回执、原进程已退出且可独占打开的 `MokuGuard.dll`、`System.dll` 和 `Un.exe`。卸载后没有下一次安装时，可等卸载子进程退出，再从[原安装包运行 /RECOVER](releasing.md#nsis-scratch)。不会自动启动常驻清理进程。上次没有文件身份回执的旧现场继续保留。

#### 修复前的证据

- 强退绕过 NSIS 的常规退出清理，插件 DLL 在进程运行期间仍被映射。普通卸载中，原安装目录的 `uninstall.exe` 会启动临时副本。父进程返回、卸载登记消失或收到成功回执都无法证明该副本已经退出。
- 只读复查第 5 步中断现场 `.cache/MokuTestd68d7b98b1626a83` 与 `.cache/MokuTest6576ed64e24bda63`，除 32 对 DLL 外各有一份 `~nsu1.tmp/Un.exe`，性能现场另有一份。抽查 `System.dll` 与本机构建工具中的 Unicode 插件摘要相同，卸载副本与安装时记录的原卸载器摘要相同。仅凭相同内容不能证明仍是当时生成的副本。
- 先增加[私有回归](../tests/desktop/nsis-scratch.py)和[恢复后残留检查](../tests/desktop/nsis-interruption.py#L31)。旧实现实跑 5 次强退，普通恢复和释放读锁后恢复都未清掉两种 DLL。卸载副本解除占用后再恢复两次仍在，测试失败。见 `.cache/MokuTestd13789cdfd0d72b1/observations/`。

#### 归属与回收条件

1. [维护入口](../apps/framework/desktop/src-tauri/installer-guard.cpp#L886)取得同产品维护锁后，只枚举该产品维护目录里的 `scratch-{GUID}.bin`。先处理前次回执，再为本进程的插件建立回执。回执独立于 `pending.bin`，不改变安装提交、失败回滚或日志恢复的判定。
2. [记录归属](../apps/framework/desktop/src-tauri/installer-scratch.h#L50)时核对当前进程实际映射的映像及打开句柄的规范路径。原位卸载不登记自复制文件。普通卸载的临时映像还须与[本次已核实的原卸载器](../apps/framework/desktop/src-tauri/installer-guard.cpp#L905)摘要一致。回执使用当前用户的 Windows DPAPI 保护，绑定回执自身路径和身份、产品、进程、临时根、直接子目录、文件身份和 SHA-256。允许的文件名来自编译进程序的三项枚举。
3. [回收时](../apps/framework/desktop/src-tauri/installer-scratch.h#L109)检查原进程已退出，固定目录层级并复核目录身份。以独占读删句柄拒绝重解析点及多硬链接，核验文件 ID、创建时间和完整内容，最后在同一句柄上设置删除标记。不会递归清空目录、按名称重试删除、强制关闭其他进程或安排开机删除。
4. 回执损坏、文件或目录被替换、进程状态不明、仍被占用及访问失败时保留现场。已确认回收或原目标已不存在时移除相应有效回执。当前进程的回执可能留到下一次维护。退出码 `0` 只表示维护操作成功。未能核实的回执及空目录可继续存在。

#### Windows 私有验证结果

| 验收 | 结果与证据 |
|---|---|
| 强退和卸载副本 | [专项用例](../tests/desktop/nsis-scratch.py)通过 **9 次强退、2 轮安装卸载、14 次恢复核对**。无占用的两种 DLL 可回收。两种 DLL 及实际卸载副本在读锁存在时保留，释放后下一次恢复回收，重复恢复结果一致。见 `.cache/MokuTest44999def3de020a3/observations/` |
| 误删防护 | 同名同内容新 ID 的 DLL 及 `Un.exe`、保留文件 ID 和修改时间的原地改写、硬链接、目录联接、仅更换父目录后放回原始 DLL、无回执同形路径和无关文件均保留。损坏、改名和复制重放回执不能授权删除，事务恢复仍通过 |
| 历史回归 | 中断与并发 **29/29**，失败与重试 **20/20**，完整提交记录截断 **1/1**。后者在普通卸载后另执行恢复并确认现场一致。见 `.cache/MokuTest51fffa5ddd94a268`、`.cache/MokuTest6921d5a40e529b27`、`.cache/MokuTest8071f7c9c59876ef` |
| 发行压缩对照 | [性能脚本](../tests/desktop/nsis_performance.py)以 `--rounds 2 --hold-ms 0` 完成两个首装、升级、卸载周期，最后在计时区间外用同一私有临时根执行恢复。三个目标文件均无残留，安装及登记快照不变。主中断组和本组各留下当前恢复进程的两份 DLL 回执。见 `.cache/MokuTest73ec50e54a416363/observations/` |
| 全仓与构建 | `npm run check` **792 通过、5 跳过**，含版本、类型、架构和构建基线检查。跳过 Windows PowerShell 5.1 受限入口、可选 DSH 运行时 3 项和交互桌面 1 项。MSVC x86 插件、Tauri NSIS 打包、67 项清单和回执核验通过，已核对新增头文件摘要。构建 ID `1ec34e5f-f57b-421b-ab46-f6d9dab524c3`，安装包 SHA-256 `e0523dc85d8c1b8f02deff49e156242a5c0b2b64950a00c92dd1acfa63dedc67` |

**范围**　所有安装验收使用私有注册表、随机产品名和独立临时根。未扫描或清理真实用户临时目录。回执写成前被终止、临时根改变或后续不再维护时仍可能留存文件。同一 Windows 用户能够同时伪造本地记录与文件的场景不在保护范围内。发行打包复用第 5 步宿主和既有 Worker，未重编 Rust、运行桌面 GUI 或发布。

<a id="desktop-recheck-1218"></a>

### 9.12 便携版首启重启、智能面板兼容修复与全仓复测 · 2026-12-18

**结论**　I13 便携版及最新全量构建的便携版均在交互桌面通过首启与同目录二次启动验收。复现并修复了 `smoke.mjs --panel-only` 改写随附清单与编译期清单校验冲突的缺陷，不削弱 `bundled.rs` 正式校验，连续 3 轮通过面板四点同 HWND 复用。全仓 `npm run check`、`npm run desktop:test`、作品管理器独立套件及新构建私有安装/临时回收回归全部通过。真实 `HKCU` 创建子键仍遇 Windows 错误 `5`（退出 `73`），UE 交互桌面探针仍遇 `0x80070005`。未提交或发布。

#### 1. 便携版首启、多包与同目录连续启动

- **I13 便携构建复核**（`.cache/installer-scratch6-982ad1c3/dist/MokuDesk/MokuDesk.exe`，构建 ID `1ec34e5f-f57b-421b-ab46-f6d9dab524c3`，便携 EXE SHA-256 `b457e1afee7e0676ed3ff0e07c925eb53c67b25c9be497ead2398e7609b21e6c`，67/67 便携文件核验 0 差异，随附清单为空）：使用本次新建隔离测试包 `.cache/desktop-test-TThnoA`，在 `.cache/desktop-smoke-An5jL0` 通过 Node `spawnSync` 直接拉起，未复现“操作已被用户取消”。
  - **空随附清单（`core`）**：首启与同目录二次启动均退出 `0`，各有全新 `smoke-result.json`（`status=passed`、`frontendMounted=true`、`ipc=true`、`settingsRoundTrip=true`、`sharedAiSettings=true`、`workerStopped=stopped`，Worker 两次探活 PID 依次为 `40260→62348` 与 `5276→29704`），两轮后均未产生 `registry.json`。
  - **已导入多测试包（`modules`）**：`--module-smoke` 退出 `0` 并持久化 4 个已安装版本、5 条导入回执（含 1 条不兼容 `rejected` 原件）及 `selections`/`confirmed`；同目录连续两次 `--smoke-test` 均退出 `0`，`registry.json` SHA-256（`7e564573...`）与 `module-packages/` 238 个文件逐字节无变化。
  - **基础桌宠（`companion`）**：退出 `0`，菜单复用、过期代次拒绝与禁选保护通过；无残留测试进程。证据留存于 `.cache/desktop-smoke-An5jL0/evidence/`。
- **最新全量构建复核**（`dist/MokuDesk/MokuDesk.exe`，构建 ID `14dd6646-d197-48de-8e61-4430700c7c78`，便携 EXE SHA-256 `5254c0464bf7173e38a8339d6c5f5857df6c4ba2bbd2111df40c66921e8b625a`，安装包 SHA-256 `1d27599cb8005097a5207436814c5457c42aa493b28d406577a000099f171f57`）：在 `.cache/desktop-smoke-bcaBP6` 重复完整 `smoke.mjs`、`core` 同目录二次启动（PID `7896/58476` → `79228/1240`）与 `modules` 同目录重启（`registry.json` SHA-256 `98d581fb...` 逐字节一致），全部退出 `0`。

#### 2. 智能面板 `--panel-only` 兼容冲突复现与修复

- **修复前复现**　用 I13 便携版运行旧 `smoke.mjs --panel-only`（输入 `.cache/accept-1216/build/dist/modules/virtual-partner/1.12.6/virtual-partner-1.12.6.ndpkg`，SHA-256 `47b70cac...`），退出码 `1`，`companion-smoke-result.json` 报 `Companion provider snapshot not ready`，`.cache/desktop-smoke-tASe9e/companion/logs/framework.jsonl` 记录 `modules.initialize` 错误 `BUNDLED_CATALOG_INVALID: does not match this host build`。新增维护测试[回归用例](../tests/versioning/maintenance.test.mjs#L55)在旧脚本上先确认失败。
- **最小修复**　保留 [bundled.rs](../apps/framework/desktop/src-tauri/src/module_packages/store/bundled.rs) 的编译期清单原文与数量校验及空 `bundledModules` 配置不变。[companion_smoke.rs](../apps/framework/desktop/src-tauri/src/companion_smoke.rs) 仅在 `--companion-smoke` 隔离模式下接受 `OPENDESK_COMPANION_PROVIDER_PACKAGE` 与 `OPENDESK_COMPANION_PROVIDER_SHA256`（校验绝对路径、非重解析点、完整 SHA-256 及 `companion-feedback.json` 提供方一致），走正规 `import_package` → `select` → `set_enabled` 并派发 `modules-changed`。[smoke.mjs](../tests/desktop/smoke.mjs) 改为直接运行未修改的原版便携 EXE。补充 Rust 单测覆盖缺失配对、相对路径、摘要不符、拒绝导入及配置不匹配。
- **修复后实测（3/3 + 联测）**　使用最新全量构建 `dist/MokuDesk/MokuDesk.exe`（`14dd6646...`）与同一虚拟伙伴包：
  - `--panel-only` 连续 **3/3 轮通过**，每轮四点（`chat` 显示/隐藏、`feed` 显示/隐藏）均保持同一原生 HWND：第 1 轮 `6100592`（`.cache/desktop-smoke-vaUSCP`）、第 2 轮 `17896796`（`.cache/desktop-smoke-4VyRxE`）、第 3 轮 `3281646`（`.cache/desktop-smoke-WnN0rD`）。
  - `--companion-only` 完整联测通过（`.cache/desktop-smoke-fAMIIw`），同时覆盖桌宠、原生右键菜单与智能面板。

#### 3. Windows 登记、隔离安装与全仓自动化复测

| 检查项 | 结果与证据 |
|---|---|
| 全量构建 | `npm run build`（移除外部注入的只读 `CARGO_TARGET_DIR`，临时目录指向 `.cache/tmp-build`）完整构建前端、冻结 Worker、Release 宿主、MSVC x86 插件、NSIS 安装包、66 项便携目录与 `dist/app-build.json` v2（构建 ID `14dd6646-d197-48de-8e61-4430700c7c78`）。`apps/framework/desktop/src-tauri/target/release/nsis/x64/installer.nsi` 通过 `installer-manifest.mjs check-template` |
| 真实 `HKCU` 核查 | 使用新构建运行 `nsis-registration.py --expect-denied` 通过，真实 `HKCU` 首装预检仍返回 `73`、保留旧文件、双视图无测试登记（`.cache/MokuTest2ef38de8508fef92`）。只读核实：`whoami` 为 `High Mandatory Level`，`HKCU:\Software` 与 `Uninstall` ACL 对当前用户为 `FullControl`，PowerShell 进程内 `RegOpenKeyExW(..., KEY_CREATE_SUB_KEY)` 四个视图均返回 `0`，而 Python `.venv\Scripts\python.exe` 与 NSIS 探针均返回 Windows 错误 `5`。未更改系统安全策略，真实用户登记及“已安装的应用”列表仍受阻 |
| 新构建私有安装与 I13 | 设 `MOKU_TEST_FAST_NSIS=1`（仅功能回归）在新模板与新 `dist/MokuDesk` 上验证全套私有矩阵：`nsis-registration.py` 正向 `--private-hive`（`.cache/MokuTestd3dc62b07391d768`）及 `--private-busy` / `--private-recreate` / `--private-replace` / `--private-rewrite` / `--private-faults` 5/5 全部通过；`nsis-resource-safety.py` 的 `matrix`（47/47，`.cache/MokuTest0d40219c2e0e96b8`）、`recreate`（4/4）与 `profile`（1/1，`.cache/MokuTest9beb2febb519a75f`）全部通过；`nsis-rollback.py` 20/20 通过（`.cache/MokuTesta2174c5fc836695e`）；`nsis-interruption.py` 29/29（`.cache/MokuTest4306a2a1b324f3f4`）+ 提交记录截断 1/1（`.cache/MokuTeste72739bb0f81e9c6`）+ `--tail-only` 1/1（`.cache/MokuTest05c04ce5d7435afc`）全部通过；`nsis-scratch.py` 全部通过（`.cache/MokuTestf2c27767ee2dc635`）。取消 `MOKU_TEST_FAST_NSIS` 后以发行压缩运行 `nsis_performance.py --rounds 2 --hold-ms 0` 通过（首轮 / 预热耗时：首装 5,523 / 5,167 ms、升级 6,658 / 6,373 ms、卸载 1,282 / 1,386 ms，卸载后临时映像回收核验通过，见 `.cache/MokuTest7321de6cb04e78d4/observations/performance.json`） |
| 隔离快速安装闭环 | 在 `.cache/quick-latest-1218-hj26l169` 用新构建 `14dd6646...` 及真实双包（`virtual-partner` 1.12.6、`companion-studio` 0.5.1）验证非默认安装目录、第二包同名私包冲突保护（保留私包且不发布第一包）、移开冲突后离线 `-Resume` 补全（163.5 ms）及二次复用（111.3 ms），安装器调用 0 次，启动路径指向非默认目录。登记、锁与进程启动为隔离模拟，未在真实用户安装目录执行 |
| `npm run check` | **792 通过、6 跳过**（本会话 PATH 补入本机 Git；`version:check`、136 项 `test:versioning`、`typecheck`、`test:architecture` 283 源文件、前端 267、Worker 26/1 跳、登记 91/1 跳、工坊 40、DSH 11+48、T3 11+38、伙伴 95/3 跳、UE 2+27/1 跳）。在当前 `Process=Bypass` 会话下 Windows PowerShell 5.1 离线重试测试通过；跳过项为 `test_ai_proxy`（缺 OpenSSL/PS7）、`test_quick_install`（缺 PS7）、伙伴可选 DSH 原生运行时 3 项及 UE 交互桌面 1 项 |
| `desktop:check` 与 `desktop:test` | `npm run desktop:check` 通过；`npm run desktop:test` **173 通过、0 失败、5 忽略**（含新增 `companion_smoke` 测试） |
| 作品管理器独立套件 | `plugins/media-manager/scripts/test.ps1`（使用 `.venvs\media-manager\Scripts\python.exe`）全部通过：Python **137/137 文件通过**（5 条符号链接权限 + 1 条跨卷用例按预期环境跳过，5 条 `.lnk` 快捷方式用例通过），JS 语法检查 **79/79**，JS 测试 **41/41 文件共 805 项通过** |
| UE 交互进程复核 | 设 `OPENDESK_UE_DESKTOP_SMOKE=1` 复跑 `npm run test:ue-launcher`，`test_desktop_launch_outlives_callers_job` 仍失败；只读探针复现 `Shell.Application.Windows()` 返回 `HRESULT=0x80070005 line=4 msg=拒绝访问。` |

**仍未覆盖范围**　真实 `HKCU` 用户登记与 Windows“已安装的应用”四次刷新、允许真实安装环境中的一键快速安装全流程、非空 `bundledModules` 发行构建的便携 EXE 启动、UE 交互进程成功脱离调用 Job、DSH 原生运行时 3 项、PowerShell 7 与默认 `Restricted` 策略下的 PS 5.1 入口、系统重启/物理断电恢复、冷缓存性能重测。本次未执行 Git 提交、推送或公开发布。

<a id="metrics"></a>

## 附录 A · 规模与复用依据

### A.1 原始评审基线的源码规模

基于 `git ls-files apps plugins scripts tests`，统计 `.ts`、`.vue`、`.rs`、`.py`、`.mjs`、`.js`、`.css` 的物理行，含测试、注释和空行，末尾换行不额外计一行。排除 `node_modules`、`target`、`dist`、`.venv`、`.tools`、`.cache`、`vendor`、`binaries` 目录。原稿总计与分项未对齐，以下采用同一次扫描汇总。文件数表示仓库规模，不代表逐行评审覆盖率。

| 路径 | 文件数 | 物理行 |
|---|---:|---:|
| `apps/framework/desktop` | 26 | 18,406 |
| `apps/framework/frontend` | 65 | 15,049 |
| `apps/framework/worker` | 14 | 1,548 |
| `apps/framework/module-sdk` | 9 | 985 |
| `apps/composition` 与 `apps/features/_examples` | 5 | 101 |
| `apps/features/virtual_partner` | 54 | 20,131 |
| `apps/features/companion_studio` | 14 | 4,928 |
| `plugins/deepseek-harness` | 27 | 9,158 |
| `plugins/t3-code` | 26 | 9,410 |
| `plugins/ue-launcher` | 22 | 3,046 |
| `plugins/media-manager` | 389 | 106,650 |
| `scripts` | 23 | 4,160 |
| `tests` | 38 | 5,910 |
| **总计** | **712** | **199,482** |

<a id="similarity"></a>

### A.2 DSH 与 T3 的 15 组文件

以下沿用原稿的配对统计，本轮未重新计算相似度。原稿以剔除空行、注释和长度不超过 6 的短行后的行集合计算 Jaccard 相似度。两侧原统计行数合计分别为 7,362 和 8,159，计行口径与 A.1 独立。集合相似度不能直接换算成可删除的行数、开发工时或性能收益。

| 相对文件路径（包名已对应） | `deepseek-harness` 行数 | `t3-code` 行数 | 行集合相似度 | 建议评估方向 |
|---|---:|---:|---:|:---:|
| `backend/*/mcp_bridge.py` | 596 | 594 | **95.9%** | 优先统一撤权与请求生命周期 |
| `integrations/opendesk/build.mjs` | 140 | 140 | **90.7%** | 共享打包步骤，保留依赖清单 |
| `backend/*/service.py` | 461 | 464 | **80.2%** | 先固定业务差异 |
| `backend/*/proxy.py` | 792 | 917 | **75.2%** | 按上游认证策略拆分 |
| `integrations/opendesk/worker_entry.py` | 157 | 157 | **67.6%** | 共享启动和退出检查 |
| `integrations/opendesk/frontend/state.ts` | 292 | 308 | **66.9%** | 提取纯状态转换 |
| `backend/*/desktop.py` | 103 | 111 | **61.9%** | 共用移交约定 |
| `check.mjs` | 30 | 30 | **61.9%** | 共用检查入口 |
| `backend/*/desktop_control.py` | 137 | 172 | **58.0%** | 统一移交和锁释放语义 |
| `backend/*/config.py` | 257 | 289 | **58.0%** | 保留产品配置校验 |
| `integrations/opendesk/frontend/style.css` | 636 | 673 | 50.5% | 抽取共同样式变量 |
| `integrations/opendesk/frontend/App.vue` | 1,403 | 1,445 | 46.6% | 局部组合函数 |
| `backend/*/supervisor.py` | 1,073 | 1,327 | 36.9% | 任务登记、取消与回收 |
| `backend/*/theme_bridge.py` | 712 | 755 | 24.4% | 保留定制 |
| `backend/*/probe.py` | 573 | 777 | 19.1% | 保留定制 |
