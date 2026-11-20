# xbskill 跨平台运行时协议

## 适用范围

本协议管理 xbskill 在 Windows、macOS 与 Linux 上调用 Python 脚本、使用 Skills CLI、校验安装结果和报告依赖缺口的方式。脚本型专科与维护命令在执行前读取本文件；文件缺失时报告绝对路径并停止脚本步骤。

## 功能与依赖分层

| 使用场景 | Python 3.10+ | Node.js 22.20+ |
|---|---:|---:|
| 纯文本诊断、写作、沟通与决策专科 | 否 | 否 |
| 套件校验、`xb-config` 持久配置、`xb-save`、`xb-memory`、`xb-sync`、`xb-knowledge`、`xb-role-knowledge` | 是 | 否 |
| 通过 `npx skills` 安装或更新 | 否 | 是 |
| 手动复制完整 `skills/` 套件 | 校验时使用 | 否 |
| `xb-lucky` 本地排盘 | 可选数据集工具需要 | 是，另需用户授权安装 `iztro` 2.6.3 |

所有随包 Python 脚本的必需依赖只使用标准库。`xb-lucky` 的 `.zst` 数据读取可复用现有 Python `zstandard`，否则需要用户自行安装 `zstd`；缺任一项只停止压缩数据对照，不影响核心排盘。缺少 Node.js 时可改用手动复制；缺少 Python 3.10+ 时，脚本型功能与安装校验必须停止。用户明确选择调用强度和保存提示后可仅在当前会话使用纯文本专科，并明确告知未持久化；持久配置已有但不能校验时须报告依赖缺口，禁止静默改成另一档。

## Python 3 解析

文档中的 `<PYTHON3>` 是经验证的 Python 3.10+ 启动命令占位符，禁止把它作为字面命令执行。

1. macOS / Linux：只接受 `python3`；先运行 `python3 --version`，版本低于 3.10 时说明 Python 版本不够，并在日志中保留诊断代码 `E_RUNTIME_PYTHON_VERSION`。
2. Windows：优先 `py -3`，其次 `python`；候选命令必须返回 Python 3.10+。
3. 找不到合格解释器时用日常语言说明需要安装或启用 Python 3.10 及以上版本；诊断代码 `E_RUNTIME_PYTHON_MISSING` 与已检查命令写入日志。用户要求排查细节时再展示。
4. 已解析命令在当前任务内保持一致。禁止把脚本改写成手工写入流程，也禁止切换到来源不明的解释器。

直接命令示例：

```bash
# macOS / Linux
python3 -B path/to/script.py
```

```powershell
# Windows；安装器提供 py 启动器时优先
py -3 -B path\to\script.py

# Windows；没有 py 且 python 已验证为 3.10+
python -B path\to\script.py
```

## Skills CLI 与遥测

多个 Agent 的安装位置及更新收尾按 `../../xb-update/references/shared-installation.md` 执行。Skills CLI 完成获取或安装后仍核对实际源与入口，登记后的更新使用同一记录；第三方安装器创建的实体副本先保留并报告。此检查只覆盖用户选定的入口。

xbskill 运行期不包含账号、遥测或回传。Skills CLI 是独立的上游安装器，其默认行为由上游版本决定。公开安装与更新命令必须显式设置 `DISABLE_TELEMETRY=1`；用户主动选择其他设置时，以用户决定为准。

```bash
# macOS / Linux
DISABLE_TELEMETRY=1 npx -y skills add dennydkt/xbskill -g --all
```

```powershell
# Windows PowerShell
$env:DISABLE_TELEMETRY = "1"
npx -y skills add dennydkt/xbskill -g --all
```

安装前运行 `node --version`。版本低于 22.20.0 或找不到 Node.js 时，先说明安装方式不能继续以及可选的手动安装路径；诊断代码 `E_RUNTIME_NODE_VERSION` 或 `E_RUNTIME_NODE_MISSING` 留在日志，用户要求排查细节时再展示。

## 路径与文本格式

- 运行命令使用绝对路径；含空格、中文或 Unicode 组合字符时必须使用参数数组或正确引号。
- 禁止把 Windows 盘符、反斜杠或 PowerShell 语法写入 macOS/Linux 命令。
- 发布套件的文本文件统一使用 UTF-8 与 LF；发现 CRLF、孤立 CR 或 NUL 时停止发布。
- 路径比较通过 `pathlib.Path` 解析，目录边界检查保留 symlink/junction/reparse point 防护。

## 验证边界

`macos-latest` CI 可以证明命令、解释器、文件系统、安装器和脚本回归在 GitHub macOS runner 上通过。Codex、Claude Code 等桌面宿主的发现与交互仍需真实宿主实测；CI 结果不得替代该结论。
