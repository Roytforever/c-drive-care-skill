# 通用 CLI / MCP：静态报告优先

默认使用 **liubai_report**，直接调用 Python 生成器，无需本地 HTTP 服务。Node.js 22+ 用于桥接，Python3.10+ 用于扫描。

```powershell
node integrations/cli.mjs report --care true
node integrations/cli.mjs report --category software
node integrations/cli.mjs report --duplicateRoot "$env:USERPROFILE\Downloads"
node integrations/cli.mjs report --root 'C:\' --outDir report
node integrations/cli.mjs report --index report/index.json --reportOnly true --outDir report-refreshed
```

默认体检按应用分类，返回 `actions`、已核验的 `knownEstimatedBytes`、覆盖状态和产物路径，详细证据在本次 `index.json` 的 `careReport`。对用户选择的 `duplicateRoot` 仅执行该目录的内容比较。源目录、旧快照和浏览器专项继续沿用各自的入口。

`liubai_preview` 共用本机规则和忽略设置。`kind=history` 返回本机回执。`browser` 接受 browser 和可选 profile。`pip-list` 接受所选 venv 的 python 路径，`pip` 另需准确的 package 名。`duplicates` 接受 root、keeper 和 copies 路径数组。`move` 接受 source 和另一固定卷的 destination 目录。桥接只开放预览，本人在留白窗口确认。示例命令为 `node integrations/cli.mjs preview --kind history`。

返回 report/index 的绝对路径、fileUri、扫描状态和来源。生成后双击 HTML 离线浏览；桥接不会自动打开网页或操作缓存/配置。MCP report 参数为 root、index、outDir、reportOnly、overwrite、measureAllocated；reportOnly=true 必须提供 index，overwrite 仅在明确需要替换输出时设为 true，默认拒绝覆盖已有产物。

WorkBuddy 等支持 stdio MCP 的客户端可合并以下配置。路径改为实际安装位置，不能覆盖已有其他服务器配置。

```json
{"mcpServers":{"liubai-storage":{"command":"node","args":["C:/path/to/c-drive-care-skill/integrations/mcp.mjs"]}}}
```

通用操作约束在 `skills/liubai-storage/SKILL.md`。未在 WorkBuddy/豆包客户端完成实连验收；普通聊天产品是否具备本地工具入口取决于产品，不能把模型支持与宿主能力混为一谈。

MCP 支持 2025-11-25 及此前三个已列协商版本，stdio 只输出 JSON-RPC。没有执行或删除工具。导出内容可能包含个人文件路径，宿主可能向模型服务发送工具结果，请按用户范围使用。

## 可选 V1 兼容模式

原 liubai_status / caches / files / scan / cancel_scan / plan 六个工具仍保留，明确需要 `npm run serve:legacy` 启动本机服务。它们不是静态报告依赖。LIUBAI_URL 仅对这些旧工具生效，只允许本机地址；非法 URL 不阻断 liubai_report。

旧服务计划需要其独立 UI 人工确认。静态 HTML 中的复选框和 JSON 建议不会被服务当作执行凭据。

`measureAllocated=true` 仅适用于显式新扫描，用于按文件身份去重测量分配量；与 reportOnly 不能同时使用，耗时会增加。

传入 `quick:true` 可生成当前用户 Edge 和 Chrome 网页缓存体检报告。可以指定新的 outDir。浏览器规则决定范围，此模式只生成报告，清理确认留在本地交互终端。
