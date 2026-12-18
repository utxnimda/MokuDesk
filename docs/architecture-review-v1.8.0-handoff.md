# MokuDesk v1.8.0 工程交接

**当前进度**　框架与六个插件的 39 项改进、Windows 安装专项五步、[I13 临时文件回收](architecture-review-v1.8.0.md#install-scratch)及 [2026-12-18 桌面与全仓复测](architecture-review-v1.8.0.md#desktop-recheck-1218)已在本地实施。最新全量构建（`dist/app-build.json` v2，构建 ID `14dd6646-d197-48de-8e61-4430700c7c78`）已完成便携版首启与同目录二次启动验收，修复并 3/3 轮通过 `--panel-only` 面板复用，全仓自动化、Rust 单测、作品管理器独立套件及新构建私有安装/回收复验全部通过。真实用户安装登记、真实一键快速安装全流程和 UE 交互启动仍受阻。未提交或发布本轮构建。

**接手顺序**　先[核对工作副本](#workspace)，再按[待办与验收标准](#remaining)选择已获授权的任务。排查时查[代码与设计](#design)、[安装事务](#maintenance)和[历史诊断](#diagnosis)。复测见[环境与检查](#environment)、[隔离验收](#reproduce)及[历史证据](#evidence)。

<a id="workspace"></a>

## 1. 确认接手的是哪一份工程

[MokuDesk](../README.md) 是 Windows 本地桌面工作台，源码目录沿用 OpenDesk，应用标识为 `net.nimda.opendesk`。下文的路径相对仓库根目录，示例使用 Windows PowerShell 或 PowerShell 7。无需访问历史对话。

1. 先读 [AGENTS.md](../AGENTS.md)、[工程基本原则](principles.md)、[架构与边界](architecture.md)和 README。涉及作品管理器时另读[子项目规则](../plugins/media-manager/AGENTS.md)。
2. 在根目录执行以下只读检查。原工作副本位于 `D:\MyWorkspace\OpenDesk`，可以在其他目录接手完整的源码快照。

```powershell
git status --short --branch
git rev-parse HEAD
git status --porcelain=v1 --untracked-files=all
```

交接快照在 `main`，HEAD 为 `0e2f360900a55b74db8fa4c13436e07f8afbad65`，无暂存，135 个修改、4 个删除、111 个未跟踪文件（含本文件）。计数仅用于辨认当时的工作区。**仅检出该提交或仅复制 `git diff` 会漏掉未跟踪实现。** 换机时需同时保留修改、删除和新增的源码、测试及文档，核对 [installer-guard.cpp](../apps/framework/desktop/src-tauri/installer-guard.cpp)、[installer-scratch.h](../apps/framework/desktop/src-tauri/installer-scratch.h)、[nsis-scratch.py](../tests/desktop/nsis-scratch.py) 和评审主文档是否齐全。不要清理现有工作树或覆盖原测试证据。真实配置、数据、凭据与缓存不随源码分发。

### 如何读评审记录

| 记录 | 实施结果 | 复核时注意 |
|---|---|---|
| [原 17 项对照](architecture-review-v1.8.0.md#mapping)及[阶段计划](architecture-review-v1.8.0.md#plan) | [A](architecture-review-v1.8.0.md#stage-a) 6 项数据和授权保护，[B](architecture-review-v1.8.0.md#stage-b) 21 项契约、安装和业务一致性，[C](architecture-review-v1.8.0.md#stage-c) 6 项职责拆分，[D](architecture-review-v1.8.0.md#stage-d) 6 项性能与兼容清理 | 共 39 项。第 1–6 节记录发现问题时的证据，第 8 节记录之后的复现、修复和补测 |
| [Windows 生命周期专项](architecture-review-v1.8.0.md#install-plan) | [构建清单](architecture-review-v1.8.0.md#install-step-1) → [归属保护](architecture-review-v1.8.0.md#install-step-2) → [失败回滚](architecture-review-v1.8.0.md#install-step-3) → [中断与并发](architecture-review-v1.8.0.md#install-step-4) → [首启、投递与性能](architecture-review-v1.8.0.md#install-step-5) | I01–I13 单列。§9.3 是初评，§9.6–9.11 逐步更新了行为。§9.11 补充第 5 步留下的两个 DLL 和卸载副本问题 |

### 操作边界

- 按用户指定范围工作。修复缺陷时先补回归，在旧实现上记录失败，再做最小修改和复测。把复现条件、结果、跳过原因和未测范围更新到[评审主文档](architecture-review-v1.8.0.md)。不主动提交、推送、发布或改动其他仓库。
- 不修改或绕过系统安全策略，不提权试错，不按进程名强退程序，不操作正式产品登记或真实资料。此前对真实 HKCU 的许可仅限当次随机登记与清理。新任务涉及真实用户登记、安装或外发时应先确认具体授权范围。
- 测试使用可信本地载荷、随机产品名、私有登记和独立数据根。独立进程仍有当前用户权限。未经授权不调用外部 AI、不外发消息、不做静默下载、安装或版本切换。

<a id="design"></a>

## 2. 从现象定位代码和状态

### 宿主与页签的调用关系

[组合根](../apps/composition/frontend/main.ts)按窗口装配工作台、桌宠、智能面板和辅助窗。Vue 3 与 TypeScript 管理交互、预览和草稿。Tauri 2 与 Rust 持有宿主设置、包选择、会话和受管进程。Python Worker 处理业务和业务数据。框架不能直接导入插件私有实现，空工作台也须可启动。下表中 Rust 模块相对 [src-tauri/src](../apps/framework/desktop/src-tauri/src/)。

| 排查入口 | 关键调用和判定 | 保留这种设计的原因 |
|---|---|---|
| 设置、导航或更新状态倒退 | [App.vue](../apps/framework/frontend/src/App.vue) 装配 `use-navigation.ts`、`use-shell-settings.ts` 和 `use-package-updates.ts`，经 [core/host.ts](../apps/framework/frontend/src/core/host.ts) 调用 [commands](../apps/framework/desktop/src-tauri/src/commands/mod.rs) 中的具名 IPC。Rust 校验来源窗口、参数并持久化 | 迟到的保存响应可能覆盖新预览。保存失败应反馈并恢复对应状态，不能让界面缓存成为第二个写入者 |
| 插件不见、导入重复或首启中断 | [lib.rs](../apps/framework/desktop/src-tauri/src/lib.rs) 初始化包管理器。[Store::new](../apps/framework/desktop/src-tauri/src/module_packages/store/bundled.rs) 核对随附声明和整组包。[store.rs](../apps/framework/desktop/src-tauri/src/module_packages/store.rs) 的 `import_package_with_origin` 保存原件和导入意图，`recover_imports` 核对已发布目录再补登记 | 单文件原子替换覆盖不了解压目录、回执和 `registry.json` 之间的中断。损坏、同 ID 同版本异摘要和不兼容包保留原件及原因，不覆盖可用版本 |
| 切换版本后打不开 | [PackageFrame.vue](../apps/framework/frontend/src/components/PackageFrame.vue) → `openPackage` → [modules_open](../apps/framework/desktop/src-tauri/src/commands/modules.rs) → [ModuleManager::open](../apps/framework/desktop/src-tauri/src/module_packages/activation.rs) → 创建或复用 `Session`。`modules_ui_ready` 复核当前会话、选择及包身份后更新 `confirmed`，失败走 [rollback.rs](../apps/framework/desktop/src-tauri/src/module_packages/rollback.rs) | 已安装、已选择和已确认可用是三种状态。选 B 未打开就重启，仍需知道最近可用的 A。缺少确认、旧包损坏或 `dataSchema` 不兼容时拒绝强行回退。切换程序版本不回滚数据 |
| 插件调用无响应或越权 | iframe → [消息桥](../apps/framework/frontend/src/core/package-broker.ts) → `callPackage` → `modules_call` → [ModuleManager::call](../apps/framework/desktop/src-tauri/src/module_packages/mod.rs) → [Session::call](../apps/framework/desktop/src-tauri/src/module_packages/runtime.rs)。跨插件工具还要在 [tools.rs](../apps/framework/desktop/src-tauri/src/module_packages/tools.rs) 检查授权版本 | 旧页面、已停用版本和撤权前排队的审批均不能产生新执行。页签隐藏仅按[可见性协商](module-packages.md#module-visibility)暂停展示轮询，后台任务继续独立调度 |
| 框架 Worker 超时或退出 | `callWorker` → [worker_call](../apps/framework/desktop/src-tauri/src/commands/host.rs) → [WorkerManager::call](../apps/framework/desktop/src-tauri/src/worker.rs) → [冻结入口](../apps/composition/worker/freeze_entry.py) → [Python 分派](../apps/framework/worker/opendesk_worker/__main__.py)。框架与插件共用 [managed_io.rs](../apps/framework/desktop/src-tauri/src/managed_io.rs) 的有界 JSONL 和持续排空 stderr | 框架 Worker 超时后停止，Web App 停机要处理在途响应。取消请求要等终态，不自动重放可能已执行的写操作。只回收宿主实际拥有的进程树 |

**版本和数据**　[version.json](../config/version.json) 管宿主，插件版本和接口看包内 `manifest.json`，本机安装、选择及确认看数据根的 `module-packages/registry.json`。版本用三段数字，预发布走渠道。远端索引只用于检测，关闭联网或选择仅手动检查时须尊重设置。[distribution.json](../config/distribution.json) 的六项 `publicModules` 是公开范围，`bundledModules` 为空。发行档位另见 [profiles.json](../config/profiles.json)，投到收件箱不代表已经导入或启用。

[数据目录解析](../apps/framework/desktop/src-tauri/src/data_location.rs)优先使用绝对路径 `OPENDESK_DATA_DIR`，再看可执行文件旁的 `opendesk.portable.json`，最后用平台默认目录。切勿用开发工作区代替业务资料目录。这个变量不会隔离 Windows 用户注册表、安装维护锁或所有独立插件缓存。

### 六个公开插件

下表的版本取自交接时源码清单。`hostApi` 为 1 的两个页签使用 SDK 和各自的 Worker，另外四个使用 `hostApi` 2 Web App。只有 DSH 和 T3 声明了包内独立启动入口。适配约束见[包契约](module-packages.md)及 [Web App 契约](module-web-apps.md)。

| 插件与源码版本 | 先看哪里 | 历史问题和回归条件 |
|---|---|---|
| DeepSeek Harness 0.6.3 | [DSH](../plugins/deepseek-harness/) 和 [共享工具桥](../plugins/_shared/python/mokudesk_webapp/mcp_bridge.py) | W01 先复现旧请求出队，随后在临时目标 Worker 上复现撤权后重授同名工具仍执行。旧请求从 2 次降至 0，新授权仍可用 |
| T3 Code 0.3.1 | [安装状态](../plugins/t3-code/backend/t3_code/supervisor.py)、共享 [tasks.py](../plugins/_shared/python/mokudesk_webapp/tasks.py) 与 [handoff.py](../plugins/_shared/python/mokudesk_webapp/handoff.py) | W02–W04 启动前登记停止信号，线程收尾前保留目录锁，安装失败可重试。两插件共享源码、分别冻结，独立端接管后旧任务不得重启服务 |
| 虚拟伙伴 1.12.6 | [runtime.py](../apps/features/virtual_partner/backend/runtime.py) 装配聊天、调度和行为，[PartnerBrain](../apps/features/virtual_partner/backend/memory.py) 管 SQLite，[发送前复核](../apps/features/virtual_partner/backend/bilibili_account.py) | V01–V04 禁用、仅手动和预算对自动整理同样生效。模拟撤权和响应丢失后，按账号和事件记录发送意图，结果未知时不自动重发。重启把遗留运行态标成中断 |
| 桌宠工坊 0.5.1 | [存储](../apps/features/companion_studio/backend/storage.py)、[上传](../apps/features/companion_studio/backend/uploads.py)、[生成](../apps/features/companion_studio/backend/generation.py)、[发布](../apps/features/companion_studio/backend/publication.py) | S01–S04 未知文件版本曾被写回空数据。只在缺失时初始化，拒写时原件不变。上传只能接管一次，项目索引提交决定新产物是否生效，关停等待写线程 |
| UE Launcher 0.2.0 | [状态查询](../plugins/ue-launcher/backend/ue_launcher/service.py)和[交互启动](../plugins/ue-launcher/backend/ue_launcher/processes.py) | U01 按有效构建配置取回执，只有 Development 回执时 DebugGame 应显示未知。配置查询已验证，交互进程能否脱离调用任务另测 |
| 作品管理器 0.10.2 | 稳定 ID `nimda-workspace`。[宿主适配](../plugins/media-manager/integrations/opendesk/nimda_opendesk/controller.py)与[归档提交](../plugins/media-manager/apps/composition/backend/media_manager_app/intake.py) | M01–M03 复制或移动已提交、回读出错时返回 `committed_unverified`，不得重复归档、建链或清理。切换工作区须先接管成功再存选择，保留五种主题兼容 |

<a id="maintenance"></a>

## 3. 安装、升级、卸载和恢复

### 先分清四类记录

| 记录 | 写入方与内容 | 能据此做什么 |
|---|---|---|
| 构建清单与回执 | [desktop.mjs](../scripts/desktop.mjs) 分配构建 ID → [Tauri 配置](../apps/framework/desktop/src-tauri/tauri.conf.json) 生成模板 → [installer-manifest.mjs](../apps/framework/desktop/src-tauri/installer-manifest.mjs) 核对控制流和载荷 → [release-artifacts.mjs](../scripts/release-artifacts.mjs) 记录 `dist/app-build.json` v2 | `installer-manifest.json` 将模板、钩子、插件输入与最终安装包关联。工具链变动要重审模板，安装器与便携目录须来自同一轮构建。相同版本号不能替代构建身份 |
| 安装实例回执 | 卸载键的 `MokuReceipt`、`MokuFile.N`、`MokuHostIdentity` 记录代次、根、清单和各文件身份，动态生成的 `uninstall.exe` 另记实际摘要 | 构建清单说明应该装什么，回执配合当前文件才能证明可以改动什么。仅有同一路径、相同内容或 `existing` 标记均不足以认领文件 |
| 维护锁与事务日志 | 当前用户 `%LOCALAPPDATA%` 下 `.moku-maintenance-MokuDesk\lock` 和 `pending.bin`。见[宿主锁](../apps/framework/desktop/src-tauri/src/maintenance.rs)、[持久日志](../apps/framework/desktop/src-tauri/installer-journal.h)和[登记快照](../apps/framework/desktop/src-tauri/installer-registry.h) | NSIS 安装版宿主持共享锁，维护操作持独占锁。便携版和开发版不持该锁。变更前写意图并刷新，日志由当前用户 DPAPI 保护，锁文件另存长度和尾部校验以发现整条提交记录丢失 |
| 临时映像归属 | 同一维护目录的 `scratch-{GUID}.bin`，由 [installer-scratch.h](../apps/framework/desktop/src-tauri/installer-scratch.h) 逐文件登记 | 仅用于后续回收已证实的临时映像。回收失败不改变安装事务的提交决定。不可从文件名、年龄或目录形状补造旧回执 |

### 顺着实际执行顺序排查

1. **进入维护。** [installer.nsi](../apps/framework/desktop/src-tauri/installer.nsi) 的 `.onInit` 或 `un.onInit` → `MokuAcquire` → [installer-guard.cpp](../apps/framework/desktop/src-tauri/installer-guard.cpp) 的 `Acquire`。独占锁到手后先处理前次临时回执，再核验和恢复未完成事务。`/RECOVER` 在恢复后结束，普通入口恢复成功后还会继续本次维护。
2. **首装或升级。** `Section Install` 通过 [installer-hooks.nsh](../apps/framework/desktop/src-tauri/installer-hooks.nsh) 预检权限、登记、目标卷、空间、目录和文件。完整载荷和动态卸载器先验证再同卷暂存。`MokuPublish` 切换文件，写入并回读登记和归属回执，核对快捷方式后 `MokuCommit`。首装遇未知同名文件就停。升级需原目录、旧回执和全部已记录原件一致，允许新增，拒绝降级、迁目录、旧条目消失或改名。不能为了继续安装而先运行未核实的旧卸载命令。
3. **普通卸载。** `Section Uninstall` 核验安装实例，按独占句柄复核卷、文件 ID、创建时间及完整 SHA-256。`RetireHost` 移走主程序后跳过模板按路径的 `Delete`，[打包检查](../apps/framework/desktop/src-tauri/check-uninstall.mjs)防止模板更新破坏这一顺序。`MokuRemoveOwned` 处理归属已确认的资源、链接及原卸载器，`MokuBeforeUnregister` 再次比对登记，删除并回读卸载键后提交。保留位置记忆、启动项、用户与插件数据、外来文件和可能的空目录。
4. **失败或强退。** 同进程失败由 `State::rollback` 撤回，中断后由 `Journal::recover` 核实构建、根目录及日志。提交前逆序撤回本次新增、移回原件并恢复登记原类型和值。提交后只核验已生效状态并清理可信备份。遇到后来新建的文件，保留双方、`.moku-backup-*`、`.moku-link-*`、锁和日志。不能通过删除日志、覆盖新件或重建回执强行恢复。
5. **回收临时映像。** 加载时核对 `MokuGuard.dll`、`System.dll` 实际映射路径和身份，普通卸载的临时 `Un.exe` 还须匹配已核实的原卸载器摘要。下次同用户、同产品、原临时根维护时检查原进程已退出、回执及目录身份有效、普通单链接文件可独占打开、文件身份及内容未变，在同一句柄上标记删除。拒绝重解析点、硬链接别名、占用、替换及不明归属。禁止扫描清空 TEMP、运行遗留 `Un.exe` 或强制解锁。

**恢复操作会改动文件和登记。** 仅在已确认维护范围、宿主及相关任务退出后，使用产生该次操作的可信原安装包和原 Windows 账户，按[恢复手册](releasing.md#nsis-scratch)执行 `/S /NS /RECOVER`。再次恢复应保持同一结果。退出码 `0` 仍需核对现场。写回执前强退、临时根变化、后续无维护或文件仍占用都可能留下文件。旧现场无回执、空目录及本次恢复进程的新回执可以保留。同一账户能同时伪造本地记录与文件的情形超出当前保护范围。

### 快速安装与随附包是两条路径

- [quick-install.ps1](../scripts/quick-install.ps1) → [quick_install.py](../scripts/quick_install.py) 的 `install` → `verify_edition` → `prepare_host` → `verified_installation` → `deliver`。依次检查 `[edition]`、`[host]`、`[packages]`、`[launch]`。先验整组再调用安装器，核实实际登记路径和文件后，将缺项暂存再独占发布至数据根的 `module-packages/inbox`。同内容复用，异内容保留并报错。启动请求成功只说明已请求创建进程。
- 宿主已装而投递中断时，保留原工程、`.venv`、构建回执和 `dist/editions/<档位>/<版本>`。按[重试手册](releasing.md#quick-resume)用原档位 `-Resume`，离线复核且只补缺项。若有未完成事务，先由原构建恢复，恢复后无匹配安装即停。重试不得重装、重建或替用户启用插件。
- 宿主首启的随附包直接读取发布时声明的清单。先整批核对宿主版本、包身份、摘要、数据兼容性和本地冲突，再依靠导入回执续做，保留用户禁用、固定版本及最近确认记录。默认空清单启动无法覆盖多包逻辑，另见[真实 ZIP 回归](../apps/framework/desktop/src-tauri/src/module_packages/store/bundled_tests.rs)。

<a id="diagnosis"></a>

## 4. 历史问题和诊断结论

“已复现”表示在注明的环境或故障注入点观察到现象。“静态风险”表示从旧代码推导出的后果。后来的隔离测试验证防护有效，也不能据此推断真实用户发生过损失。

| 现象与证据 | 排查结论及判断标准 |
|---|---|
| **已复现**　[卸载同名重建](architecture-review-v1.8.0.md#uninstall-recreated-file)、[首次删除前替换](architecture-review-v1.8.0.md#uninstall-host-identity)、[原地改写](architecture-review-v1.8.0.md#uninstall-host-content) | 原件移走后再按路径删会命中新件。相同字节的副本可有新 ID，原地写又可保留 ID 和时间。分别用同句柄操作、身份匹配、完整摘要检查堵住三个窗口。不能用重新复制的同字节文件替代备份原件 |
| **故障注入已复现**　[I03 部分完成](architecture-review-v1.8.0.md#install-evidence) | 旧实现安装报 `74` 后文件仍在，卸载报 `76` 时主程序已删而登记仍在。当前要求首装只撤回本次新增，升级与卸载恢复整套原件和登记。单看退出码不足以证明回滚成功 |
| **初评静态风险**　[I05、I07、I09、I10](architecture-review-v1.8.0.md#install-risks) | 目录联接可能把操作导出安装树，旧卸载入口可能影响新实例，按目录递归清数据可能影响共享内容。后续私有矩阵验证了拒绝冲突和保留外部对照，已取消递归清数据选项。卷能力失败有注入测试，未逐种实测真实文件系统 |
| **隔离复现**　[卸载器持续占用](architecture-review-v1.8.0.md#install-step-5)和[临时映像残留](architecture-review-v1.8.0.md#install-scratch) | 临时读锁可触发 `85` 与 Win32 `32`，只在获取原卸载器句柄时有限等待，成功后重验。旧现场具体占用者未查明。普通卸载父进程可先返回 `0`，测试应等本版子进程回执并复查文件、卸载键和锁。回执产生时映像仍可能占用 |
| **环境受阻**　[真实登记](architecture-review-v1.8.0.md#windows-registration-recheck) | PowerShell 进程内可申请父键写权限，但普通终端和受管环境启动的同一只读 NSIS 探针均遇 Windows 错误 `5`，预检退出 `73`。不能归因于单一执行平台，具体限制来源未定。私有注册表通过只证明隔离流程 |
| **环境受阻**　[桌面启动](architecture-review-v1.8.0.md#desktop-recheck)和 [UE 启动](architecture-review-v1.8.0.md#registration-faults) | 早期打包版曾随启动方式不同而结果不同。第 5 步便携版 `--smoke-test` 又收到“操作已被用户取消”，没有首启结果。UE 源码与冻结 Worker 均在 `Shell.Application.Windows()` 返回 `0x80070005`，尚未执行 `ShellExecute`。不能直接归因于 Job Object |

**按退出码定位。** `73` 查权限预检，`74/76` 查安装或卸载回读，`77–79` 查主程序占用、访问和移走，`82/83` 分别查身份和内容，`84–87` 依次查安装实例、资源或路径、发布动作、目标卷。`88` 保留冲突双方等待核查，`89` 表示已提交但清理未完，`90` 表示锁忙，`91` 表示恢复未能安全完成。`92` 是隔离中断探针标记。先确认产生代码的进程和阶段，勿将测试子进程的注入码当成安装器故障。详见[退出码和测试模式](releasing.md#registration-modes)。

<a id="environment"></a>

## 5. 开发环境与分层验证

以下命令是接手后的操作参考，按任务选用。只读评审无需安装依赖或构建。新环境的依赖安装、首次构建可能联网，构建会重写输出，先保留原构建和待恢复现场。遇到命令失败先查退出码和日志，停止后续依赖步骤。

| 层次 | 所需环境和检查依据 |
|---|---|
| 源码与前端 | Git、Node.js ≥ 22.12、npm、Windows x64 Python ≥ 3.11。运行 DSH 需 Node.js ≥ 24.9。[CI](../.github/workflows/check.yml) 对照为 Node 24.14.1、Python 3.13.9 x64。以 [package.json](../package.json)、`package-lock.json` 与 [Python 构建依赖](../packaging/requirements-build.txt) 为准 |
| 桌面与冻结 Worker | [Cargo.toml](../apps/framework/desktop/src-tauri/Cargo.toml) 声明 Rust 1.85，按 `Cargo.lock` 使用可满足依赖的 MSVC 工具链。需要 Cargo、Visual Studio C++ x86/x64 工具、Windows SDK。PyInstaller 冻结 Windows x64 Worker。界面验收需要 WebView2 Runtime 和已解锁交互桌面 |
| Windows 安装包 | [构建脚本](../scripts/build-installer-guard.mjs) 通过 `vswhere` 找 MSVC。宿主为 x64，Unicode NSIS 加载的 `MokuGuard.dll` 为 x86。隔离脚本使用 `%LOCALAPPDATA%\tauri\NSIS\makensis.exe`，打包时 PATH 需可找到 Node |
| 可选环境 | 视频用例需要 FFmpeg，虚拟伙伴的 3 项原生传输测试需要匹配的 DSH 运行时。UE 交互探针另行启用。缺依赖时记录跳过原因，不计为通过 |

**首次准备。** 在全新、完整的工作副本根目录逐条执行。`npm ci` 会重建 `node_modules`。已有环境只需先核对 [environment.mjs](../scripts/environment.mjs) 中的解释器选择，环境变量优先于 `.local/dev.json` 的 `python` 绝对路径。新终端要重新指定解释器或沿用已有本地配置。

```powershell
npm ci
py -3.13 -m venv .venv
$env:OPENDESK_PYTHON = (Resolve-Path -LiteralPath '.\.venv\Scripts\python.exe').Path
& $env:OPENDESK_PYTHON -m pip install -r packaging/requirements-build.txt
npm run doctor
```

`py -3.13` 是按 CI 版本选解释器的示例。`doctor` 只探测 Node、Python、Rust、Cargo 的可用性。构建依赖包含运行依赖，仅做源码检查可用 `packaging/requirements-runtime.txt`。

| 任务 | 从根目录执行 | 结果范围 |
|---|---|---|
| 常规回归 | `npm run check` | [检查清单](../scripts/check.mjs)覆盖版本、类型、架构、前端、框架 Worker、安装离线用例及五个插件套件。单跑安装离线回归用 `npm run test:registration`。两者均不做 NSIS 实装 |
| 桌面编译和 Rust 测试 | 在新环境依次 `npm run build:worker`、`npm run build:modules`、`npm run desktop:check`、`npm run desktop:test` | 前两步准备 Tauri 声明资源，后两步使用 Cargo 锁文件。通过这些检查仍需用实际桌面验证窗口和进程 |
| 作品管理器 | 独立 Python 环境按 CI 安装 `plugins/media-manager/packaging/requirements-lock.txt` 及 `pip install --no-deps ./plugins/media-manager/apps/framework/backend`，再按允许的脚本策略运行 [test.ps1](../plugins/media-manager/scripts/test.ps1) 并用 `-Python` 指定该解释器 | 独立套件不在 `npm run check` 内。受策略限制时保留错误，避免使用带执行策略绕过参数的 npm 包装命令 |
| 开发与打包 | `npm run dev:web` 仅看前端，`npm run dev` 启动桌面。`npm run build` 生成本轮构建 ID，构建随附清单、前端和 Worker，再打包 NSIS、便携目录和构建回执 | `dist/MokuDesk/MokuDesk.exe` 为便携主程序，安装版主程序为 `opendesk.exe`。构建不会执行安装或发布。开发桌面也应使用独立数据目录 |

<a id="reproduce"></a>

## 6. 隔离复测入口

### 桌面与插件

先核对便携 EXE 和同轮 `dist/app-build.json` 中 `portableFiles` 的摘要。用 [build-module-fixtures.mjs](../tests/desktop/build-module-fixtures.mjs) 生成测试包，第二条命令的路径参数取第一条最后输出的 `OPENDESK_MODULE_FIXTURES=` 右侧目录。测试包不得进入公开清单。

```powershell
node tests/desktop/build-module-fixtures.mjs
node tests/desktop/smoke.mjs .\dist\MokuDesk\MokuDesk.exe "<含 fixtures.json 的绝对目录>"
```

[桌面脚本](../tests/desktop/smoke.mjs) 在 `.cache/desktop-smoke-*/` 下为各组隔离数据、WebView2 和临时目录，关闭远端检测，检查退出码及 JSON 结果。

<a id="panel-check"></a>

**面板补测已改走正规导入路径（2026-12-18 修复）。** 此前 [smoke.mjs](../tests/desktop/smoke.mjs) 在临时副本覆写随附清单，实测新版发行宿主在面板初始化前触发 `BUNDLED_CATALOG_INVALID: does not match this host build`。现保留 [Store::with_bundles](../apps/framework/desktop/src-tauri/src/module_packages/store/bundled.rs) 的编译期清单校验和空 `bundledModules` 配置不变，由 `--companion-smoke` 经 `OPENDESK_COMPANION_PROVIDER_PACKAGE` 与 `OPENDESK_COMPANION_PROVIDER_SHA256` 校验并走正规导入、选择与启用流程。最新构建已 3/3 轮通过 `--panel-only` 与 `--companion-only` 联测，详见 [§9.12](architecture-review-v1.8.0.md#desktop-recheck-1218)。

**同目录重复启动须单独观察。** 每次重跑整个脚本都会新建数据目录。按以下步骤区分首次启动和重启。

1. 从脚本输出的 `Desktop test directory` 取本轮目录，核对其 `core/smoke-result.json` 与进程退出码。将首轮报告单独留存，记录 `core/module-packages/registry.json` 是否存在及已有选择。空清单且无导入时可以没有登记文件。
2. 仅在本轮独立测试终端中，把 `OPENDESK_DATA_DIR`、`TEMP`、`TMP` 和工作目录指向同一个 `core` 绝对目录，把 `WEBVIEW2_USER_DATA_FOLDER` 指向该目录下的 `webview`。沿用脚本关闭远端检测的设置，不继承开发用的 `OPENDESK_PYTHON`、`OPENDESK_WORKER_SOURCE`、`PYTHONPATH`、`PYTHONHOME` 和 `OPENDESK_MODULE_FIXTURES`。
3. 通过绝对路径再次运行同一份便携 EXE，传入 `--smoke-test`，等待本次进程结束。分别留存两轮退出码、报告和时间，按[验收表](#remaining)比对。以[宿主写报告的位置](../apps/framework/desktop/src-tauri/src/commands/host.rs)核实字段。进程未创建时记录启动方式、系统原文和有无宿主日志，不沿用上一次的报告。

### Windows 安装专项

**先确认模式。** [nsis-registration.py](../tests/desktop/nsis-registration.py) 不加模式参数会访问真实 HKCU。隔离登记必须显式加 `--private-hive`。下列 [nsis-scratch.py](../tests/desktop/nsis-scratch.py) 自带私有注册表，不接受该开关。这些脚本会实际构建、运行及卸载随机测试产品。两个版本都按当前模板重新封装，无法证明历史原装卸载器具备新保护。

**没有历史缓存时**，从完整源码执行 `npm run build`，按默认目标目录取生成的 `apps/framework/desktop/src-tauri/target/release/nsis/x64/installer.nsi`。保留配套 `.nsh`、模板引用的目录及 `installer-manifest.json`。源码里的 `src-tauri/installer.nsi` 还未展开，不能直接传入。另备[可信旧版便携 ZIP 和独立核验过的整包摘要](downloads.md)。以下示例使用原 1.7.0 归档，若缺少输入或来源不明则记录受阻，勿用现算摘要为未知输入背书。

在已设置 `OPENDESK_PYTHON` 的 PowerShell 中准备参数。第一项摘要是旧 ZIP 的，第二项取本次便携主程序的构建记录。确认构建回执和目录都可信并且属于本轮，再执行最后一条专项命令。

```powershell
$template = 'apps/framework/desktop/src-tauri/target/release/nsis/x64/installer.nsi'
node apps/framework/desktop/src-tauri/installer-manifest.mjs check-template $template
if ($LASTEXITCODE -ne 0) { throw '模板与当前基线不符' }
$build = Get-Content -LiteralPath 'dist/app-build.json' -Raw -Encoding UTF8 | ConvertFrom-Json
$exe = @($build.portableFiles | Where-Object { $_.file -eq 'MokuDesk.exe' })
if ($exe.Count -ne 1 -or $exe[0].sha256 -notmatch '^[0-9a-f]{64}$') { throw '无法确认便携主程序摘要' }
$inputs = @(
  '--template', $template,
  '--previous', 'dist/releases/app/1.7.0/MokuDesk_1.7.0_windows-x64_portable.zip',
  '--previous-sha256', 'd6d773542c72346e30936ce8c2c14971aad0c25a0abb8548781146f02b55b7fc',
  '--current', 'dist/MokuDesk',
  '--current-sha256', $exe[0].sha256
)
& $env:OPENDESK_PYTHON -B -X utf8 tests/desktop/nsis-scratch.py @inputs
```

保留 Python 断言。若组包时产品名隔离断言失败，检查生成模板的绝对路径是否仍含 `MokuDesk`，用中性目录名的完整测试副本重新构建，不要移除断言。成功时核对退出码、`PRIVATE SCRATCH CHECKS PASSED` 和本轮 `.cache/MokuTest*/observations/`。仅隔离功能回归可在独立测试终端中设 `$env:MOKU_TEST_FAST_NSIS = '1'` 加速。性能对照需在未设置该变量的环境中使用发行压缩。避免并行组包导致编译超时。

| 同一组 `@inputs` 可用于 | 选择脚本和附加参数 | 关键观察 |
|---|---|---|
| 首装、升级、卸载 | `nsis-registration.py` 用 `--private-hive` 跑正向流程。其他模式与它互斥，每次改选一个选项，如 `--private-busy`、`--private-recreate`、`--private-replace`、`--private-rewrite`、`--private-faults` | 逐项核对回执、两种登记视图、子进程结果和保留文件，确认真实用户下没有测试登记 |
| 资源和目录 | [nsis-resource-safety.py](../tests/desktop/nsis-resource-safety.py) 分别用 `--case matrix`、`--case recreate`、`--case profile` | 检查同名重建、目录联接、硬链接、外来快捷方式和数据标记。冲突时保留备份和新件 |
| 失败与中断 | [nsis-rollback.py](../tests/desktop/nsis-rollback.py) 和 [nsis-interruption.py](../tests/desktop/nsis-interruption.py) 默认矩阵，后者另跑 `--tail-only` | 核对提交前恢复原状、提交后不倒退、重复恢复不重复修改、损坏日志拒绝恢复、并发维护互斥 |
| 性能 | [nsis_performance.py](../tests/desktop/nsis_performance.py) 用 `--rounds 2 --hold-ms 0` 复核 §9.11，测占用和预热按 §9.10 的口径 | 读取 `observations/performance.json`，记录负载、压缩、耗时、维护时长、I/O 和峰值空间，避免把首轮直接称作严格冷缓存 |

<a id="remaining"></a>

## 7. 剩余工作优先级与验收标准

以下是按验证依赖建议的顺序，供接手者与任务发起人选定范围。评审原有 P0–P4 风险级别保持不变。遇到误删、覆盖外来文件、越权执行、无法保全备份等情况应立即停止该轮操作、保留现场，优先补失败回归。

| 建议优先级 | 前提和行动 | 通过标准与应保留的证据 |
|---|---|---|
| 已通过（2026-12-18） · 最新宿主首启和重启 | 已按 §6 分别验证 I13 便携版（`1ec34e5f...`）与最新全量构建（`14dd6646...`） | 两套构建的空随附清单 `core` 与已导入多包 `modules` 均完成首启与同目录连续重启（退出 `0`、`status=passed`、`workerStopped=stopped`、`registry.json` 逐字节不变），详见 [§9.12](architecture-review-v1.8.0.md#desktop-recheck-1218)。非空随附清单发行构建仍另列未覆盖 |
| 已通过（2026-12-18） · 智能面板兼容修复 | 已复现 `BUNDLED_CATALOG_INVALID` 并改为正规导入路径，保留正式构建清单校验 | 最新构建 `14dd6646...` 通过 `--panel-only` 3/3 轮（四点同 HWND `6100592`/`17896796`/`3281646`）与 `--companion-only` 联测，补齐 Rust 与 Node 维护回归 |
| P1 · 真实用户登记与系统列表 | 2026-12-18 复查新构建 `--expect-denied` 仍返回 `73`（PowerShell 内 `RegOpenKeyExW` 为 `0`，Python/NSIS 遇错误 `5`）。需在允许该安装器登记、明确获准的测试账户和交互终端运行 `--verify-apps-list` | “已安装的应用”四次刷新依次为无、唯一 1.7.0、唯一 1.8.0、无。首次指定目录，升级不传 `/D` 且仍在原目录。核对两个登记视图、发布者、卸载命令、子进程回执及自有文件。位置记忆由测试收尾单独核对与清理。若仍返回 `73`，记录受阻，不用私有结果代替 |
| P1 · 真实快速安装全流程 | 已在隔离环境用新构建 `14dd6646...` 与双实包通过非默认目录、第二包私包冲突和 `-Resume` 重试（模拟登记/锁/启动）。需在允许真实安装的独立环境完成实装闭环 | 记录四个阶段输出与安装器调用次数。损坏输入在安装前拒绝，冲突原件不变，重试只补缺项、无重新安装和重复投递。实际开启的 EXE 路径与登记相符，应用内能看到待导入包，未确认前不自动启用 |
| P2 · UE 交互进程 | 2026-12-18 复测仍失败（`Shell.Application.Windows()` 返回 `HRESULT=0x80070005`）。在允许桌面 Shell COM 访问的交互会话设 `OPENDESK_UE_DESKTOP_SMOKE=1` 运行 `npm run test:ue-launcher` | 调用任务退出后，合成 `pythonw` 探针仍能延迟生成 `observed.txt`，内容保留空格及 `&`。不启动真实 UE 工程。若仍在 Shell 查询处失败，记录 HRESULT 和调用路径 |
| P2 · 可选运行时与脚本入口 | 在配置好合规环境的机器分别补 DSH 原生传输 3 项、OpenSSL/PS7 HTTPS 代理与 PowerShell 7 入口（PS 5.1 入口已在 `Process=Bypass` 下通过，默认 `Restricted` 仍受限） | DSH 3 项连本地模拟服务，脚本入口参数保持原样，不触发正式安装。每项分别注明运行、跳过或受阻 |
| P2 · 重启与断电恢复 | 仅在获准、可还原的专用测试环境模拟系统级中断，保留同一账户、原构建、日志和现场快照 | 提交前恢复原文件、登记与链接，提交后保留已生效状态，外来对象不变，重复恢复结果一致。进程强退结果单列，不能推断实际断电表现 |
| P3 · 性能对照 | 同一机器、载荷和发行压缩下区分冷缓存、首轮、预热及占用。不能控制缓存时写明测量限制 | 保留每轮原始数据、采样方式和中位数，比较首装、升级、卸载耗时与峰值，不削弱最终身份或内容校验。原有首轮数据不作为严格冷缓存阈值 |

**每次交付记录**　注明问题编号、构建与输入摘要、系统和隔离方式、最小复现、修改前失败、修改后结果及证据位置。分别报告源码与类型、自动化、构建、桌面实测、未测和受阻项，以及是否提交或发布。平台受阻时保留系统错误、阶段和未执行的操作，不将推测写成根因。

<a id="evidence"></a>

## 8. 可追溯的验证基线

以下是[评审记录](architecture-review-v1.8.0.md#validation)中的分轮结果，不累加。本次交接整理只核对了源码、记录、路径和历史文件摘要，未重新运行这些测试。

| 轮次 | 已验证 | 限制 |
|---|---|---|
| [桌面集成](architecture-review-v1.8.0.md#desktop-acceptance)与[智能面板](architecture-review-v1.8.0.md#smart-panel-recheck) | 作品管理器 5/5 条 Windows 快捷方式复测通过。两个测试插件共存、工坊冻结 Worker 后台任务和退出恢复通过。面板打开、隐藏和复用连续 3 轮通过 | 早期打包版和测试插件的结果，未覆盖最新构建、六个业务插件并发或真实数据迁移 |
| [第 5 步](architecture-review-v1.8.0.md#install-step-5) | `npm run desktop:test` 172 通过、5 忽略。真实 ZIP 验证随附包中断续做。离线快速安装重试两轮，模拟启动 2 次、安装器调用 0 次 | 快速安装测试模拟了登记和启动。PowerShell 7 验证参数传递，5.1 入口受策略限制。第 5 步 GUI 冒烟未完成 |
| [I13 补充验收](architecture-review-v1.8.0.md#install-scratch) | `npm run check` 792 通过、5 跳过，含版本、类型和架构。MSVC x86 插件、NSIS 打包及 67 项构建输入核验通过 | 跳过 5.1 受限入口、DSH 原生运行时 3 项、UE 交互桌面 1 项。复用第 5 步宿主和已有冻结 Worker，未重编 Rust 或重跑桌面套件 |
| [2026-12-18 桌面与全仓复测](architecture-review-v1.8.0.md#desktop-recheck-1218) | 全量重编 `dist/app-build.json` v2（构建 ID `14dd6646-d197-48de-8e61-4430700c7c78`，便携 EXE `5254c046...`，安装包 `1d27599c...`）。两套便携版首启与同目录重启、`--panel-only` 3/3 轮及 `--companion-only` 联测、`npm run check`（792 通过/6 跳过）、`npm run desktop:test`（173 通过/5 忽略）、作品管理器独立套件（Python 137 文件 + JS 79 语法 + 41 文件 805 项）及新构建完整私有安装矩阵（登记 6 模式、资源安全 47+4+1、回滚 20/20、中断 29/29+1/1、I13 临时回收与 2 轮发行压缩性能对照）全部通过；250 项工作区变更完成二进制/私密路径体检（0 命中） | 真实 `HKCU` 创建子键仍遇错误 `5`（退出 `73`），UE 交互桌面仍报 `0x80070005`；隔离快速安装模拟登记/锁/启动；功能回归阶段设 `MOKU_TEST_FAST_NSIS=1`（性能 2 轮为发行压缩）；未覆盖非空随附清单发行构建、DSH 原生运行时 3 项、PS7、OpenSSL/PS7 HTTPS 代理与物理断电 |

### I13 原始现场

以下目录均相对原工作区的 `.cache/`，仅供追溯，可在缺少缓存时按 §6 重新建立独立现场。不要将历史目录中的安装程序当作新构建或用作真实系统清理工具。

| 对照 | 实测结果 | 证据目录 |
|---|---|---|
| 修复前 | 5 次强退后两种 DLL 仍在，卸载副本解除占用后重复恢复仍残留 | `MokuTestd13789cdfd0d72b1/observations/` |
| 修复后 | 9 次强退、2 轮安装卸载、14 次恢复核对通过。读锁释放后可回收，替换、原地改写、父目录变化、链接、损坏或重放回执均未授权误删 | `MokuTest44999def3de020a3/observations/`，重点看 `uninstaller-released.json` 和 `uninstaller-replacement.json` |
| 关联回归 | 中断与并发 29/29、失败重试 20/20、完整提交记录截断 1/1 | 依次为 `MokuTest51fffa5ddd94a268`、`MokuTest6921d5a40e529b27`、`MokuTest8071f7c9c59876ef` |
| 发行压缩 | 两轮首装、升级、卸载后再恢复，三类目标文件均无残留。保留当前进程的两份 DLL 回执 | `MokuTest73ec50e54a416363/observations/performance.json` |

- 构建回执为 `.cache/installer-scratch6-982ad1c3/dist/app-build.json`，构建 ID 为 `1ec34e5f-f57b-421b-ab46-f6d9dab524c3`，安装包 SHA-256 为 `e0523dc85d8c1b8f02deff49e156242a5c0b2b64950a00c92dd1acfa63dedc67`。
- 原隔离测试的 `--template` 为 `.cache/s6-template-982ad1c3/installer.nsi`，`--current` 为 `.cache/installer-step5-01dce224/dist/MokuDesk`，`--current-sha256` 为 `b457e1afee7e0676ed3ff0e07c925eb53c67b25c9be497ead2398e7609b21e6c`。旧版 ZIP 和摘要见 §6。旧模板引用原机器上的钩子与语言文件，单独复制不能复用。源码、路径或工具链改变时重新生成配套输入。
