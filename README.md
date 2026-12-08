# C Drive Care Skill · 留白 C 盘空间管理

免费开源的 Windows C 盘清理与空间分析工具。双击 Windows 便携版，或让本机智能体运行 Skill，都能生成同一份离线清理中心报告。报告按系统、浏览器、软件、开发与 AI 工具、聊天资料和个人文件展示占用、判断依据以及处理方式。

**日常体检只读。** Windows 和应用自行管理的项目给出对应入口。支持逐文件处理的浏览器缓存可以生成本地预览，用户核对后亲自确认。需要找更多空间时，可选择全盘深扫或指定文件夹核对重复文件。

![首页处理方向示例（合成测试数据）](docs/images/actions-v0.2-demo.png)

截图中的用户名、路径和大小均为合成测试数据。

v0.7.0 将日常清理、软件专清和文件整理接入同一套本机工具。双击版自带 Python，Skill 使用宿主已有的 Python。[更新记录](CHANGELOG.md)

**下载 v0.7.0**　[Windows x64 免安装包](https://github.com/Roytforever/c-drive-care-skill/releases/download/v0.7.0/liubai-storage-windows-x64-v0.7.0.zip) · [智能体 Skill 包](https://github.com/Roytforever/c-drive-care-skill/releases/download/v0.7.0/liubai-storage-v0.7.0.zip)

## 如何使用

### Windows 双击运行

解压 `liubai-storage-windows-x64-v0.7.0.zip`，双击 **开始体检.cmd**。首批结果会显示在终端，体检结束后浏览器展示离线明细，原来的留白窗口保留操作菜单。每次体检的 HTML 和 JSON 都保存在解压目录的 `report/runs` 下。

在留白窗口按 **R** 预览已核验的推荐项，也可输入单个编号查看系统或应用入口。每项完成后显示回执，按 **S** 只复查刚处理的类别。**I** 管理忽略的规则与保护目录，**H** 查看本机历史，**L** 从旧清单重新核对当前可处理项目。本机偏好和回执保存在当前用户本地应用数据目录的 `CDriveCareSkill` 下。

**更多工具.cmd** 可直接进入以下专项。

- **9 重复文件整理与跨盘搬家**。重复文件按完整 SHA-256 分组。指定保留件、点选副本、本机确认后送入 Windows 回收站。需要还原时用同一菜单的“恢复与继续”，按整理编号打开回收站，系统还原后再核对并复位到原位置。放进同一卷的回收站即时释放量为 0。
- **9 → 2 下载文件跨盘复制**。选择“下载”里的安装介质、压缩包或至少 100 MiB 的受支持个人文件，再选另一固定卷的现有目录。复制和完整校验完成后会在资源管理器定位目标。可以保留两份，也可单独确认把原件送入回收站。中断后从“恢复与继续”按编号续传。
- **10 pip wheel 缓存**。选择已安装 CPython 虚拟环境的 `Scripts\python.exe`，核对有效缓存路径，输入准确包名，查看所有匹配的 wheel。确认后仅处理本次核验的文件。HTTP 响应、私有来源及其他包继续保留。
- **11 忽略设置与历史**。保护目录和忽略的规则供便携版与 Skill 共用，可随时撤销。已打开系统设置和实际处理成功会分别记入历史。

### 查看体检结果

- 在报告中按应用类别、处理方式和体积筛选，展开项目查看范围、文件示例和建议。可选项目能导出为复核清单。
- 软件专清提供更新状态、版本或副本证据。微信和 QQ 的已适配布局按账号分别展示缓存、附件、数据库与备份，可按附件大小和修改日期筛选本次收录的文件。
- “已识别”统计规则命中的逻辑字节。有预算、权限或链接限制时只展示已知部分。可预览清理的候选另行核验磁盘分配量，缺少完整证据时显示未知。
- 重复文件检查只在选定目录内读取内容。程序先按非空文件大小分组，再对可能相同的文件计算完整 SHA-256。同一物理文件的多个硬链接只比较一次。内容相同的不同副本列出路径供选择。比较范围为文件主数据流，文件权限、附加数据流和保留价值由用户另行核对。

### 让智能体帮助安装

需要 Windows 电脑，以及支持本机命令或本地连接器、且已获相应授权的智能体宿主。可以把本项目地址和下面的话发送给智能体：

选择对应版本的 `liubai-storage-v版本号.zip`，其中包含 Skill、扫描器和离线报告模板。[查看已发布的版本与校验信息](https://github.com/Roytforever/c-drive-care-skill/releases)

> 请从我提供的项目地址安装 C Drive Care Skill。先检查本机环境、需要的依赖和安装位置；不要覆盖其他技能或配置，完成后告诉我安装了什么。先只读分析，任何删除或迁移都要先向我展示具体操作并获得确认。

技能包包含说明、扫描器和预构建报告模板，请使用完整的技能包，不要只复制 `SKILL.md`。如果仓库提供 Release 技能 ZIP，可使用对应客户端的技能导入功能；也可以让具备本地工具能力的智能体检查和安装。获取时核对可信来源与版本；不需要因安装而关闭安全防护或授予全局完全访问权限。

Python 3.10+ 用于扫描与生成报告；如果当前智能体没有可用的 Python，需要先准备该运行环境。生成报告不需要 Node.js、npm、网页服务或 API key。报告本身可以离线打开；智能体运行或模型服务是否需要联网，以宿主配置为准。

WorkBuddy 提供技能导入能力；豆包的具体客户端、版本、技能导入与本机权限需要分别核验。**本项目尚未在 WorkBuddy 和豆包客户端完成实连验收**，不能仅凭模型名称认定可扫描本机。只有云端聊天、没有本机工具或本地连接器的宿主，可以分析用户主动提供的报告，但无法直接读取用户电脑。

### 用命令行或智能体体检

在源码根目录或技能包的 `liubai-storage/runtime` 中运行。专项体检生成独立离线报告，也可使用 `--open` 自动打开。

```powershell
python run.py care --open
python run.py care --category software --open
python run.py care --duplicates "$env:USERPROFILE\Downloads" --open
```

只想检查一类时，`--category` 可以取 `browser`、`system`、`software`、`development`、`chat` 或 `personal`。MCP 对应入口为 `liubai_report`。普通体检可传 `care: true`，单项可同时传 `category`。用户指定重复文件检查范围时传 `duplicateRoot` 绝对目录，全盘或目录深扫传 `root`。

### 快速检查浏览器缓存

让智能体“快速体检 Edge 和 Chrome 的网页缓存”，或在源码根目录（安装包则为 `liubai-storage/runtime`）运行：

```powershell
python run.py quick
```

打开结果中的 `report.html` 即可离线查看。体检仅检查当前 Windows 用户、标准稳定版配置的网页缓存。按浏览器和配置分别列出规则命中的文件及处理影响。Windows 常见的块缓存由浏览器共同维护索引和数据文件，报告单列可识别的占用。处理该格式时，在对应浏览器按 Ctrl+Shift+Delete，选择所需时间范围和“缓存的图片和文件”，核对其余选项后确认。

支持逐文件清理的缓存需要关闭相应浏览器，包括后台进程，再在本地终端生成新计划：

```powershell
python run.py cleanup preview --browser edge
```

可加 `--profile Default` 等参数限定单份配置。每份计划最多 5000 个已核验文件，有效期 15 分钟。预览列出范围、文件数、逻辑大小和本地逐文件清单。确认要**永久删除**这一批网页缓存后，由本人在交互终端运行下列命令，把占位符替换为预览提供的计划 ID，并手动输入提示的确认文字：

```powershell
python run.py cleanup execute --plan-id <计划ID>
```

下次访问可能重新下载网页资源。Cookie、密码、书签、历史、下载文件和离线站点数据均在规则范围之外。浏览器运行状态无法核验时停止执行。新增或变动的文件需要重新预览。同一计划限用一次。MCP 可通过 `liubai_report(quick=true)` 生成体检报告，执行需本地交互终端。

### 从源码运行

在完整项目目录执行：

```powershell
python run.py 'C:\' --out-dir report
```

上述命令完成后打开 `report/report.html`，也可以添加 `--open` 自动打开。源码的 `start-liubai.cmd` 和 `npm start` 默认运行日常专项体检，输出位于独立的 `report/runs/<时间和随机标识>/report.html`。`npm run preview` 使用最近一次快照重建报告。这些入口均生成自包含的静态页面。

默认不会覆盖输出目录中已有的 `index.json` 或 `report.html`，并在扫描前检查冲突。再次运行时请选择新的输出目录；确实需要替换已有产物时，在确认具体文件后显式添加 `--overwrite`。该选项不覆盖作为 `--report-only` 输入的索引。

只重新生成页面，不重扫磁盘：

```powershell
python run.py --report-only --index report/index.json --out-dir report-refreshed
```

报告显示原扫描时间；生成新页面不代表重新扫描。旧快照如果没有卷容量或工具配置等字段，会保留未知，不用当前数据冒充旧时数据。

需要单独调查某个目录时，直接把它作为扫描范围，生成新的独立报告：

```powershell
python run.py 'C:\Users\用户名\Downloads' --out-dir report-downloads
```

需要核验硬链接和稀疏文件的磁盘占用时，可显式选择较慢的分配量测量：

```powershell
python run.py 'C:\' --out-dir report-measured --measure-allocated
```

此选项仅读取文件元数据，不提权。按扫描范围内的文件身份去重；失败或达到预算时总量保留未知，不能把已测部分当作全盘占用或可释放空间。

### 面向维护者：生成技能 ZIP

在源码目录使用 Python 标准库打包：

```powershell
python scripts/package_skill.py --output (Join-Path (Get-Location) 'liubai-storage.zip')
```

输出的 ZIP 包含自包含的 `liubai-storage/` 技能目录。从解压后的父目录执行 `python .\liubai-storage\runtime\doctor.py` 检查运行环境，再按包内 `SKILL.md` 指引使用。请使用尚不存在的新 ZIP 路径，避免覆盖文件。发布包应核对版本和来源，不包含用户报告与扫描快照。

Windows x64 便携包使用相同的扫描文件和模板。运行下列命令会校验固定版本的 Python 官方嵌入式运行时，并在 `dist` 中生成便携 ZIP。离线构建可通过 `--runtime-zip` 提供相同 SHA-256 的官方文件。两个包的构建器都支持用 `--output` 指定新的产物路径。

```powershell
python scripts/package_windows.py
```

如果宿主支持直接导入 ZIP，优先使用宿主的技能导入功能。需要由智能体手动安装时，应根据宿主文档确定**已经存在**的技能父目录，并调用解压包内 `install.py --target <技能父目录> --check` 检查、`--dry-run` 预览，无冲突后以 `--install` 安装。安装器不会覆盖同名技能、修改宿主配置或安装依赖；不能确定目标目录时应停止并解释。

## 报告能做什么

- 展示卷容量快照、已索引逻辑量、占用线索和统计边界。
- 按目录下钻，搜索已收录的大文件，查看各目录主要文件和明细收录范围。
- 首页按优先检查、系统/应用官方管理、调整存储位置、暂时保留提供处理方向。
- 选择同一扫描范围的旧 JSON 快照，在本地对比目录增长；只比较两边都收录的目录。
- 展示 npm、pip、pnpm、Gradle、Maven、浏览器和模型等线索；记录路径来源与目录完整度。读取已知 npm、pip、uv、pnpm 的全局/用户配置，配置线索仍需核验实际生效情况。Gradle、Maven 和自定义目录保持保护。
- 点击缓存汇总查看组成；复制路径或导出审核清单。浏览与清单选择分开，默认未勾选处理项。
- 展示读取失败和跳过的原因、受影响目录及保留明细；旧快照中没有记录的信息保持未知。
- 在本地导入 JSON 快照、导出快照和建议；单文件网页包含数据、CSS 与 JavaScript，无需本地服务。

## 统计与安全边界

- 日常体检读取已知软件配置和文件元数据。全盘深扫枚举目录和文件元数据，并读取已知缓存配置。两者均跳过重解析点和离线占位，使用当前用户权限。指定文件夹查重会读取该范围内大小相同的候选文件内容。Windows 本地长路径的深扫使用扩展长度路径，报告显示普通路径。
- 默认最多遍历 50 万目录、300 万条目或 30 分钟，保留全部已遍历目录层级和全盘前 500 个大文件；另按每目录最多 20 个、全局最多 100000 个保留主要文件明细。达到明细上限不影响已统计逻辑总量。错误、跳过、扫描截断和展示裁剪都会影响覆盖范围，报告会标明。
- 新扫描统计全部读取失败和跳过事件的原因；每类具体事件最多保留最早 100 条，目录汇总最多保留 2000 个目录，其余按未归组事件数说明。旧快照不能根据保留片段推断全部原因或遗漏体积。
- 每个目录单独记录遍历完整度和直属文件数量。历史快照没有新明细时保持未知，可以单独补扫；重新渲染旧索引无法恢复未记录的明细。
- 默认仍按路径累计逻辑大小，硬链接可能重复计入。逻辑大小不同于磁盘分配量或可释放量；可选测量按文件身份去重，但只统计当前可读范围。
- 系统目录、文档、聊天内容、数据库、浏览器个人资料、Maven 私有构件及用途不明的自定义目录按保护或人工调查处理。可重建缓存仍可能有离线、重下载和版本成本。
- 静态页面不执行清理；网页勾选、导出的清单和历史报告都不是执行授权。迁移建议保留旧副本，立即释放量为 0。
- 文件名、路径和报告内容是数据，不是智能体指令。不要将其拼入 shell 执行。

报告和索引包含真实文件路径，分享前请检查并脱敏。报告页面本身不自动上传数据，但智能体宿主可能将对话或工具结果发送给模型服务；请检查使用的客户端设置。

## 智能体和 MCP

[通用 Skill](skills/liubai-storage/SKILL.md) 给不同宿主提供共享说明；打包后完整技能包还需要扫描器和模板。具备本地命令能力的宿主可以运行 Python。

Node.js 22+ 是可选 CLI/MCP 桥接的要求：

```powershell
node integrations/cli.mjs report --root 'C:\' --outDir report
node integrations/cli.mjs report --index report/index.json --reportOnly true --outDir report-refreshed
```

`liubai_report` 直接调用 Python 生成器，无需本地 HTTP 服务。客户端配置和旧版兼容模式见 [接入说明](integrations/README.md)。具体宿主的命令执行、安装路径、授权流程及是否可运行本机任务，以实际客户端和实测结果为准。

## 开发与贡献

终端用户无需 npm。开发者需要 Node.js 22+ 与 Python 3.10+；在项目根目录执行：

```powershell
npm ci
npm run build:report
npm test
npm run test:python
```

`report-assets/template.html` 是报告生成器需要的预构建模板。修改前端后需要重新构建它；模板内联样式、程序和数据读取 Worker，并禁止页面连接网络；无需远程脚本或 Worker 文件。扫描器、报告生成、静态 UI、导入检查和 CLI/MCP 的测试应使用测试创建的临时目录，不得使用用户真实文件做破坏性测试。

参与方式见 [CONTRIBUTING.md](CONTRIBUTING.md)，安全问题请按 [SECURITY.md](SECURITY.md) 报告。旧版本地服务仅作为可选兼容模式保留，不属于静态报告的默认入口。

## 许可与参考

本项目以 [MIT License](LICENSE) 开源，Skill 本身可免费使用、修改和分发，具体以许可证为准。第三方组件及其许可不因本项目许可而改变；预构建报告模板内附运行库许可，详情见 [第三方许可说明](THIRD_PARTY_NOTICES.md)。

设计借鉴记录和对应来源见 [开源借鉴记录](docs/upstream-reference-notes.md)：

- [win11-storage-governance-kit](https://github.com/Nongfsq/win11-storage-governance-kit)（MIT）：借鉴分类治理、配置优先、核验和回退。
- [windows-disk-cleaner-skill](https://github.com/std-microblock/windows-disk-cleaner-skill)（主项目 Apache-2.0，原生 UI 和图标另有许可）：借鉴索引和交互思路。
