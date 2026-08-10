---
title: LabAgent POC
project: LogHound
date: 2026-08-10
---

# LabAgent POC

LabAgent 是面向 LogHound 材料的单用户、单项目本地证据问答原型。它将 Git 代码与提交历史预处理为可追溯的 Markdown 证据，通过 RAGFlow 检索，并由 Dify Chatflow 生成带证据编号的回答。回答必须以检索到的原文为依据；证据不足或冲突时应明确说明，不能补造事实。

## 目标与范围

目标是在本机提供一条可核验的路径：准备 LogHound 原始材料与 Git 证据，导入 RAGFlow，经过 Gateway 接入 Dify，并在回答中保留可定位的证据。

这是本地 POC，硬性范围为一个本地用户和一个 LogHound 示例项目。不会修改 Dify 或 RAGFlow 源码，也不实现认证、多项目、eLabFTW、MLflow、定时同步或生产部署。

## 当前已实现能力

- `scripts/export_code.py` 从 Git `HEAD` 导出带文件路径和行号范围的代码证据；`scripts/export_commits.py` 导出完整提交 SHA、作者、日期、主题、变更文件与原始提交信息。
- `scripts/build_manifest.py` 与 `scripts/verify_evidence.py` 构建并校验证据清单及 SHA-256。
- `gateway/app.py` 提供 Dify 兼容的 `POST /retrieval`，校验 Bearer 凭据、查询 RAGFlow，并保留 Markdown front matter 中的证据元数据；`GET /healthz` 用于进程健康检查。
- `workflows/dify/loghound-evidence-qa.yml` 提供“开始 → 知识检索 → 代码执行 → LLM → 直接回复”的 Chatflow，要求关键结论以 `[E1]` 等证据编号标注。

## 架构概览

```text
LogHound Git / PDF / PPT
        │
        ├─ 代码与提交证据脚本 ──> data\generated\ ──> RAGFlow 数据集
        │                                                │
本地用户 ──> Dify Chatflow ──> Dify SSRF Proxy ──> Gateway :8001
                                                       │
                                                       └─> RAGFlow /api/v1/retrieval
```

Dify 外部知识 API 会向 Gateway 基址自动追加检索路径；Gateway 再把请求转换为 RAGFlow 的 `/api/v1/retrieval` 请求。原始证据正文不被 Gateway 改写，front matter 中的路径、行号或提交信息会进入返回记录的 metadata。

## 目录

```text
LabAgent/
├── configs/project.yaml                 # POC 配置与版本参数
├── data/
│   ├── raw/                             # 原始 LogHound PDF/PPT（不进 Git）
│   └── generated/
│       ├── code/                        # 代码证据 Markdown（不进 Git）
│       ├── commits/                     # 提交证据 Markdown（不进 Git）
│       └── manifest.csv                 # 本地证据清单
├── docs/                                # 架构、演示与排障细节
├── gateway/app.py                       # Dify–RAGFlow 适配 Gateway
├── scripts/                             # 证据导出、清单与验证脚本
├── tests/                               # pytest 测试
└── workflows/dify/loghound-evidence-qa.yml
```

`.env`、`data/raw/`、`data/generated/code/` 和 `data/generated/commits/` 均为本地数据，已配置为不进入 Git；不得提交真实密钥。

## 环境要求与安装

需要 Windows 10/11、Windows PowerShell、Docker Desktop（WSL 2 后端）、Git 和 Python 3.11+。Dify 使用 **1.15.0**，RAGFlow 使用 **0.26.4**；二者作为独立本地服务部署和配置。

在 PowerShell 中安装两个 Python 依赖集合：

```powershell
Set-Location D:\labagent-poc\workspace\LabAgent
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r .\requirements.txt
python -m pip install -r .\gateway\requirements.txt
```

如果 PowerShell 阻止激活脚本，请在当前用户范围内按组织安全策略配置执行策略，或在已获批准的 Python 环境中执行等价的 `python -m pip` 与 `python -m pytest` 命令。

## 本地配置

复制模板后只在本机编辑 `.env`；不要在终端、文档或版本控制中写入或打印真实密钥。

```powershell
Copy-Item -LiteralPath .\.env.example -Destination .\.env
notepad .\.env
```

必须填写或核对以下变量：

| 变量 | 用途 |
| --- | --- |
| `DIFY_BASE_URL` | Dify API 基址，供本地评估/冒烟脚本使用，例如 `http://localhost/v1`。 |
| `DIFY_API_KEY` | Dify API 密钥；Gateway 不使用它。 |
| `RAGFLOW_BASE_URL` | Gateway 访问 RAGFlow 的绝对 HTTP/HTTPS 基址。 |
| `RAGFLOW_API_KEY` | Gateway 调用 RAGFlow 的 Bearer 密钥；不要填入 Dify。 |
| `RAGFLOW_DATASET_IDS` | 至少一个 RAGFlow 数据集 ID；多个 ID 用英文逗号分隔。 |
| `ADAPTER_API_KEY` | Dify 与 Gateway 的共享 Bearer 密钥；不要转发给 RAGFlow。 |

启动 Gateway 前，在该 PowerShell 会话加载 `.env`，不回显值：

```powershell
foreach ($line in Get-Content -LiteralPath .\.env -Encoding UTF8) {
    if ($line -match '^\s*(#|$)') { continue }
    $pair = $line -split '=', 2
    if ($pair.Count -ne 2 -or [string]::IsNullOrWhiteSpace($pair[0])) {
        throw '无法解析 .env 中的配置行。'
    }
    [Environment]::SetEnvironmentVariable($pair[0].Trim(), $pair[1].Trim(), 'Process')
}
```

## 准备和校验证据

先在 RAGFlow UI 中创建数据集。将 `data\raw\` 中的 LogHound PDF/PPT，以及下列生成的代码和提交证据 Markdown 上传到该数据集，等待解析和索引完成。`manifest.csv` 只用于本地审计，不上传为问答证据。

以下命令只使用脚本实际支持的参数；将 `$LogHoundRepo` 替换为本地 LogHound Git 仓库路径：

```powershell
Set-Location D:\labagent-poc\workspace\LabAgent
$LogHoundRepo = 'D:\path\to\LogHound'
if (-not (Test-Path -LiteralPath (Join-Path $LogHoundRepo '.git'))) {
    throw "不是 Git 仓库: $LogHoundRepo"
}

python .\scripts\export_code.py `
  --repo $LogHoundRepo `
  --output .\data\generated\code `
  --chunk-lines 180 `
  --overlap 20

python .\scripts\export_commits.py `
  --repo $LogHoundRepo `
  --output .\data\generated\commits `
  --max-count 200

python .\scripts\build_manifest.py `
  --input .\data\generated `
  --output .\data\generated\manifest.csv

python .\scripts\verify_evidence.py `
  --input .\data\generated `
  --manifest .\data\generated\manifest.csv
```

导出后，代码证据必须含 `file_path`、`line_start`、`line_end`；提交证据保留完整 `commit_sha`、作者、日期、主题和变更文件。更新文件或证据后，重新构建并验证 manifest，再更新 RAGFlow 文档并等待索引完成。

## 启动 Gateway

先启动并配置 Dify 与 RAGFlow，再在已激活虚拟环境、已加载 `.env` 的 PowerShell 窗口中运行：

```powershell
python -m uvicorn gateway.app:app --host 0.0.0.0 --port 8001
```

在另一个 PowerShell 窗口检查：

```powershell
Invoke-RestMethod -Method Get -Uri http://127.0.0.1:8001/healthz
```

预期返回 `status: ok`。该检查仅表示 Gateway 进程可响应，不验证 RAGFlow 连通性或数据集状态。

## 配置 Dify 外部知识 API 与 Chatflow

1. 在 Dify Docker 部署目录的 `.env` 中，将 SSRF 白名单精确放行 `host.docker.internal`，例如 `SSRF_PROXY_ALLOW_PRIVATE_DOMAINS=host.docker.internal`；不要放宽为任意私网、主机名或通配符。保存后只重建代理：`docker compose up -d --force-recreate ssrf_proxy`。
2. 在 Dify 的 Knowledge（知识库）页面新增 External Knowledge API，Endpoint 填 **`http://host.docker.internal:8001`**，API Key 填本地 `.env` 中的 `ADAPTER_API_KEY`，类型选 `Bearer`。**不要手动添加 `/retrieval`**，Dify 会自动追加该路径。
3. 新建或连接外部知识库，选择该 API，设置非空外部知识库标识（可用 `loghound-local`）。实际 RAGFlow 数据集由 `RAGFLOW_DATASET_IDS` 决定。
4. 新建 Chatflow 后选择“从 DSL 导入”，导入 [workflows/dify/loghound-evidence-qa.yml](workflows/dify/loghound-evidence-qa.yml)。在知识检索节点选择刚创建的外部知识库，并替换导出文件内的旧知识库 ID；将 Score threshold 明确设为 `0.20`，保留 Top K `8`、关闭 Rerank 和 LLM Temperature `0.10`。

## 测试

在已激活的虚拟环境中运行：

```powershell
python -m pytest .\tests
```

## 安全停止与恢复

- 停止 Gateway：在其 PowerShell 窗口按 `Ctrl+C`。
- 临时停止 Dify 或 RAGFlow：进入各自 Compose 目录执行 `docker compose stop`；恢复使用 `docker compose start`，并用 `docker compose ps` 检查。
- 重启 Gateway：重新激活虚拟环境、加载 `.env`，再次执行启动命令并检查 `/healthz`。
- 修改 SSRF 白名单时，只重建 `ssrf_proxy`；**严禁执行 `docker compose down -v`**，它可能不可恢复地删除 Dify 或 RAGFlow 的本地数据卷。

## 已知限制

- RAGFlow 数据摄取、PDF/PPT 转 Markdown、Dify 外部知识连接和数据集导入均需在本地服务中手动完成；本仓库不提供自动同步。
- Gateway 只从原始 Markdown front matter 提取已知元数据，不猜测或补造证据。
- 当前 Dify DSL 导出的 Score threshold 为 `null`，而 Gateway 要求数值阈值；导入后必须在 Dify UI 设为 `0.20` 并做端到端冒烟检查。
- 提交证据的 `changed_files` 保留在正文，尚未写入 YAML front matter，因此 Gateway metadata 不保证包含该字段。

更多细节请参阅：[架构与证据链](docs/architecture.md)、[本地演示](docs/demo.md) 和 [故障排查](docs/troubleshooting.md)。
