# 目录核对与归档规则

## 核对目录

0.10.0 开发版移除了独立的「目录整理」页。打开「作品数据 → 资源库目录 → 目录核对」，每次核对一个目录，查看对应的作品、压制版本和完成状态。可标记完成或解除标记。该面板不会移动或改名，也不会修改作品、登记版本或生成快捷方式。

核对范围为已配置资源库中的子目录及历史标记记录的原目录。资源库根目录、排除目录和索引输出目录不参与标记。遇到磁盘离线、目录被替换或关联变化，先核对实际路径，再重新读取状态。同名新目录不会继承原标记。

[目录核对服务](../collection-detail/backend/collection_detail/resource_completion.py)通过 `POST /api/collection-detail/resource-libraries/completion` 提供以下操作。旧的 `/api/directory-organizer/*` 路由已移除。

| 请求内容 | 结果 |
| --- | --- |
| `{}` | 读取历史标记列表，不访问各媒体盘 |
| `path` | 核对该目录的身份、现有作品关联和标记，返回可执行操作及 `expected` |
| `path`、布尔值 `completed`、上次核对的 `expected` | 重新校验目录、关联与标记后保存单项目标状态 |

[完成标记](backend/directory_organizer/completion.py)仍保存在工作区 `data/features/directory-organizer/state/completed.json`。只有明确修改标记时才写入。完成状态独立于作品是否入库。

## 整理与归档

使用 [`media-intake`](../../../skills/media-intake/SKILL.md) 从发布目录归档。技能调用共享后端核对作品和版本、压制组及历史收据，先预览逐文件目标和拟新增库项，再按确认范围执行。音乐原包只暂存到指定视频版本的 CD 目录，不新建收集项。具体操作见[归档工作流](../../../AI-WORKFLOWS.md#3-从资源目录归档一部作品)。

## 版本目录命名

[命名规则](../../framework/backend/work_catalog_yaml/media_groups_naming.py)按同一作品的格式分别计数，主收集和补充收集一起计算，`720P` 和 `720p` 视为同一种格式。只有一版时使用 `作品名_格式`。同格式有多版时，JSUM 沿用 `作品名_格式`，其他已登记组使用 `作品名_格式(组简称)`。例如同时收录 JSUM、VCB 两版 BDRip 和任意一版 DVDRip 时，分别使用 `作品名_BDRip`、`作品名_BDRip(VCB)` 和 `作品名_DVDRip`。

新增或修改组别时按简称表查重，新简称须经用户确认。添加同格式版本需要调整旧目录时，先核实并同步旧目录和收集路径，再重新预览。已有目标目录不会自动合并。整理收据记录每版组码，旧收据仍按原目录名识别。

## 自动分类约定

自动整理统一使用 `作品名_压制格式_分类名`，例如 `魔法少女リリカルなのは_BDRip_Disc`；下级分类目录不重复附加压制组。标准命名的整理目标提供作品名和格式，非标准手填目标则使用已确认的作品元数据。通用基类按注册的分类函数数组依次筛选，首次匹配即确定归属；默认只有下表 11 类。旧的 `Other` 统一进入 `Others`。平铺正片与字幕也进入 Disc，PV / Interview / EV 等未注册的独立文件夹整体进入 Others，不保留压制组专用例外；需要例外时由独立派生类注册后选择。压制组仍作为数据库字段保留，不再决定默认整理算法。

对于 `SP` / `SPs` 等混合发布包装目录（大小写不敏感，BDRip / DVDRip 等格式共用），分类函数处理其直属文件与资源文件夹，不再套回 SP / SPs。例如 `SPs/Menu01.mkv` → `作品_BDRip_Menu/Menu01.mkv`、`sp/NCOP01.mkv` → `作品_DVDRip_OP+ED/NCOP01.mkv`。编号预告如 `Preview01v2`、`Trailer1` 属于未注册特典，进入 Others 而非正片 Disc。CDs / Scans 本身匹配 CD / Image，整体继承类别并以新分类根替换包装层。独立文件夹一旦匹配就保持内部层级，例如 `SPs/Menu/01.mkv` → `作品_BDRip_Menu/Menu/01.mkv`、`CDs/Album/01.flac` → `作品_BDRip_CD/Album/01.flac`；未知 `Unknown/{01.mkv,cover.jpg}` 整体进入 `作品_BDRip_Others/Unknown/`，不按内部扩展名拆散。规则通过基类复用，手工目标仍优先。同名目标必须手动解决，不能覆盖。

| 分类 | 自动处理约定 |
| --- | --- |
| `OP+ED` | 文件名有明确 OP、ED、Opening、Ending 等片头片尾标记的视频 |
| `CD` | 音乐、音频资源；能与正片明确对应的外置音轨随正片进入 Disc |
| `Music` | 人工整理目录，内部完整保留，不作为新音频的自动目标 |
| `Menu` | 有明确 Menu 菜单标记的资源 |
| `CM` | 有明确 CM 广告标记的视频、字幕或目录 |
| `Others` | 所有未匹配资源的最终兜底；未知独立目录整体收纳 |
| `Disc` | 正片及其解压字幕、配套音轨；同集存在多个资源时新建 `作品名_压制格式_集数` 子目录，已有分集 / 手工版本目录保留并复用 |
| `Fonts` | 字体文件及明确的字体资源 |
| `Subs` | 字幕压缩包；解压字幕应与对应正片同目录 |
| `Booklet` | 人工整理目录，内部完整保留，不作为新图片的自动目标 |
| `Image` | 图片类资源 |

Other / Others 作为未分类容器，其直属文件和文件夹在再次整理时重新经过分类数组，因此新增 CM 等规则可以接管以前落入兜底的资源；其中仍未匹配的独立子文件夹继续整体保留在 Others 内。对于原在 Others 的视频 / 字幕，不能仅凭扩展名就改判正片：没有明确集数依据时继续保留 Others（如 Beck 的 `MOON ON THE WATER`、`SLIP OUT` 两个视频）；CM / OP+ED 等明确类型仍正常识别。此保护通过基类 `can_promote_from_others` 提供，特定派生类可覆盖其正片认定规则。

Disc 平铺的正片及同集字幕 / 外置音轨统一进入分集目录，例如 `Beck_BDRip_Disc/Beck_BDRip_01/`；`[Live_01]` 等明确集数标记可识别。新建分集目录的集数至少两位，按当前压制目录实际正片中的最大集数统一补零：最多 99 为 `01`，出现 100 为 `001`，出现 1000 为 `0001`，依次类推。只有单个正片而无同集配套资源时不额外建集目录；没有正片时不凭字幕单独创建分集目录。已有 `_01`、`作品_BDRip_01` 和手工版本目录不再嵌套；归属不明确的字幕或音轨仍需手动指定。字幕 / 音轨先找同父目录正片，再查找其他明确匹配，音乐专辑不会仅因曲目编号相同被归入 Disc。

分类及分集目录复用相同作品 / 格式前缀，不包含压制组。标准别名（如 `bd-rip`）仍规范为 `BDRip`；`R2Jraw` 正确识别为压制格式，不并入作品名，也不转为 `r2jraw`。未登记的手工格式保留确认的大小写，不作全量小写转换。

Music / Booklet 的人工保护优先于内部文件类型识别；分类根按规范统一命名，但内部内容不重筛、不拆分。任意层级的 `_Music` / `_Booklet` 或带作品前缀的同类标记，以及直属的 Music / Booklet 都受保护。原始专辑包 `CDs/专辑/Booklet` 中的普通附属目录跟随整个专辑，不拆开封面与音频。已有 Subs 中的解压字幕需要与实际正片唯一匹配后才建议移动；不能唯一匹配时提示手动选择。字幕或音轨匹配多个最终分集目录时仍需手动指定目标。已手动标记的目录须先解除标记才能修改文件目标。修改后须重新预览并确认。

分类实现位于 `category_rules.py`：`filter_music`、`filter_booklet`、`filter_cd`、`filter_subs`、`filter_fonts`、`filter_menu`、`filter_cm`、`filter_op_ed`、`filter_image`、`filter_disc`、`filter_others` 均可由派生类覆盖。输入是只读的 `ResourceContext`，返回 `CategoryMatch` 或 `None`；调用 `register_category("新类型", self.filter_new, before="Disc")` 注册扩展，名称自动用于目标目录，不必修改执行器或新增硬编码后缀。规则顺序决定优先级，Others 固定最后，派生兜底返回 None 也不会丢失资源。

媒体完成状态独立于 DB 是否匹配或待补齐；缺少 DB 记录不表示媒体需要重排。父作品目录只作为查找线索，子目录已明确指向剧场版、续作时，不会仅凭父目录同名就绑定到 TV 记录。

## 后端与数据

| 位置 | 职责 |
| --- | --- |
| [分类规则](backend/directory_organizer/category_rules.py)与[整理策略](backend/directory_organizer/strategies.py) | 分类、命名、分集和配套资源关联 |
| [发布包识别](backend/directory_organizer/release_inspection.py) | 压制组、格式与历史收据匹配 |
| [目录快照](backend/directory_organizer/snapshots.py)与[计划服务](backend/directory_organizer/service.py) | 只读扫描、路径校验、文件指纹与版本检查 |
| [同卷执行器](backend/directory_organizer/execution.py) | 排他移动、逐文件收据、失败回滚与空目录清理 |
| [复制流程](backend/directory_organizer/archive_transfer.py) | 跨盘或保留原件做种时复制并校验 |
| [作品编辑](../collection-detail/backend/collection_detail/catalog_edit_service.py)与[快捷方式服务](../collection-detail/backend/collection_detail/shortcut_service.py) | 共用作品数据库和受管索引规则 |

执行前复核来源快照、文件签名、完成标记和作品版本。已有文件不覆盖，冲突项先核对。快捷方式单独预检和确认。历史收据保留在工作区 `data/features/directory-organizer/history/`。中断或结果不明时，先对照收据、实际文件及库内记录，再重新预览，避免重复写入。
