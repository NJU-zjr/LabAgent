---
title: "LabAgent POC 本地演示指南"
project: "LogHound"
date: "2026-08-10"
---

# LabAgent POC 本地演示指南

本指南用于在 Windows PowerShell 上演示单用户、单项目的 LogHound 证据问答原型。Dify 与 RAGFlow 是独立的本地服务；本仓库只提供证据预处理脚本、RAGFlow 检索适配网关和 Dify Chatflow DSL。回答只能依据检索到的原始材料和证据，不能把计划材料当作已完成事实。

> 安全边界：这是本地 POC，不包含认证、多项目、eLabFTW、MLflow、定时同步或生产部署。不要把这些未实现能力向演示对象描述为已完成。

## 1. 开始前的条件

- Windows 10/11 x64，Docker Desktop 使用 WSL 2 后端并已启动。
- Python 3.11 以上和 Git 已加入 `PATH`。
- 已分别部署 Dify 1.15.0 与 RAGFlow 0.26.4；本指南不修改它们的源代码。
- 有一个本地 LogHound Git 仓库，其提交历史和源代码将被导出为证据。
- Dify 中已配置可用的聊天模型。随仓库提供的 DSL 引用 OpenAI-compatible provider 和 `qwen-plus-latest`；若本机模型配置不同，请在 Dify UI 中改为已配置的聊天模型，但保持 Temperature 为 0.10。

在 PowerShell 中先设置本仓库路径，并检查 Docker。以下 `D:\services\...` 只是示例位置，须替换为实际的 Dify、RAGFlow Docker Compose 目录；不要在 LabAgent 根目录运行 `docker compose`。

```powershell
Set-Location D:\labagent-poc\workspace\LabAgent
$ProjectRoot = (Get-Location).Path
$DifyDockerDir = 'D:\services\dify\docker'       # 改为实际目录
$RAGFlowDockerDir = 'D:\services\ragflow\docker' # 改为实际目录
$LogHoundRepo = 'D:\path\to\LogHound'            # 改为实际 Git 仓库根目录

docker version
docker compose version
docker info
```

若最后一条报错，先启动 Docker Desktop，并在 Settings 中确认已启用 WSL 2 backend。下面的服务确认命令应显示运行中的容器；端口检查只确认本机可连接，并不替代 Dify/RAGFlow 的登录或 API 凭据。

```powershell
Set-Location $DifyDockerDir
docker compose up -d
docker compose ps
Test-NetConnection -ComputerName localhost -Port 80

Set-Location $RAGFlowDockerDir
docker compose up -d
docker compose ps
Test-NetConnection -ComputerName localhost -Port 9380

Set-Location $ProjectRoot
```

在浏览器打开本机 Dify（常见默认地址为 `http://localhost`）完成其首次初始化。RAGFlow 的本机 API 基础地址应与 `http://localhost:9380` 一致。若部署改过端口，以各自 Compose 文件的端口映射和实际地址为准。

## 2. Python 环境与本地配置

在 LabAgent 根目录创建并激活虚拟环境，然后同时安装仓库脚本和网关所需依赖。

```powershell
Set-Location $ProjectRoot
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r .\requirements.txt
python -m pip install -r .\gateway\requirements.txt
python -m pytest .\tests
```

若 PowerShell 阻止激活脚本，请在当前 PowerShell 进程中执行 `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` 后重试；这不会修改系统级执行策略。

复制模板并在本机编辑 `.env`。绝不展示、打印或提交其中的真实密钥。

```powershell
Copy-Item -LiteralPath .\.env.example -Destination .\.env
notepad .\.env
```

必须填写或核对的变量名称如下。`LABAGENT_PROJECT_NAME` 保持为 `LogHound`；所有 `*_API_KEY` 的值仅填写本地真实值，不要复制到文档、终端记录或 Git。

| 变量名 | 用途 |
| --- | --- |
| `LABAGENT_PROJECT_NAME` | 示例项目名。 |
| `DIFY_BASE_URL` | Dify API 基础地址，供后续评估/冒烟脚本使用。 |
| `DIFY_API_KEY` | 本地 Dify API Key。 |
| `RAGFLOW_BASE_URL` | RAGFlow API 基础地址，例如本机 `http://localhost:9380`。 |
| `RAGFLOW_API_KEY` | RAGFlow API Key。 |
| `RAGFLOW_DATASET_IDS` | 一个或多个 RAGFlow 数据集 ID，以英文逗号分隔。 |
| `ADAPTER_API_KEY` | Dify 外部知识 API 与本地网关共享的强随机密钥。 |

## 3. 生成并校验证据

先确认目标是一个 Git 仓库，且输出目录位于本项目中。代码导出会按当前 `HEAD` 生成带 `file_path`、`line_start`、`line_end` 和源提交 SHA 的 Markdown；提交导出会保留完整 SHA、作者、日期、主题和变更文件。首次从零演示时，`data\generated\code` 与 `data\generated\commits` 应为空（除 `.gitkeep` 外）。不要混合不同快照的旧证据；需要保留旧快照时，请先复制到另一个带日期的目录再重新生成。

```powershell
Set-Location $ProjectRoot
if (-not (Test-Path -LiteralPath $LogHoundRepo -PathType Container)) {
    throw "找不到 LogHound 仓库: $LogHoundRepo"
}
git -C $LogHoundRepo rev-parse --show-toplevel

python .\scripts\export_code.py `
  --repo $LogHoundRepo `
  --output .\data\generated\code

python .\scripts\export_commits.py `
  --repo $LogHoundRepo `
  --output .\data\generated\commits
```

构建确定性的证据清单并验证 YAML 元数据、完整哈希和文件 SHA-256。两条命令均应以退出码 0 结束。

```powershell
python .\scripts\build_manifest.py `
  --input .\data\generated `
  --output .\data\generated\manifest.csv

python .\scripts\verify_evidence.py `
  --input .\data\generated `
  --manifest .\data\generated\manifest.csv
```

在 RAGFlow UI 中创建一个用于本演示的数据集，并上传下列材料，等待解析和索引完成：

- `data\raw\Loghound-JCC-0729v2.pdf` 与 `data\raw\林哲远-科研进展日志0626-0702.pptx`；
- `data\generated\code\` 下的代码证据 Markdown；
- `data\generated\commits\` 下的提交证据 Markdown。

`manifest.csv` 仅用于本地审计和验证，不作为问答证据上传。记录该 RAGFlow 数据集 ID，并将其填入 `.env` 的 `RAGFLOW_DATASET_IDS`；多个数据集时使用英文逗号分隔。文件增删或重新导出后，重新执行本节的清单构建和验证，再在 RAGFlow 中更新相应文档并等待索引完成。本 POC 不提供自动同步。

## 4. 启动并检查 Gateway

网关会从当前 PowerShell 进程的环境变量读取 RAGFlow 与共享密钥。以下代码只解析 `.env`，不会回显变量值；在一个独立 PowerShell 窗口中执行并保持窗口运行。

```powershell
Set-Location D:\labagent-poc\workspace\LabAgent
.\.venv\Scripts\Activate.ps1

foreach ($line in Get-Content -LiteralPath .\.env -Encoding UTF8) {
    if ($line -match '^\s*(#|$)') { continue }
    $pair = $line -split '=', 2
    if ($pair.Count -ne 2 -or [string]::IsNullOrWhiteSpace($pair[0])) {
        throw "无法解析 .env 中的配置行。"
    }
    [Environment]::SetEnvironmentVariable($pair[0].Trim(), $pair[1].Trim(), 'Process')
}

python -m uvicorn gateway.app:app --host 0.0.0.0 --port 8001
```

另开一个 PowerShell 窗口，确认健康检查返回 `status : ok`（或等价 JSON）。

```powershell
Invoke-RestMethod -Method Get -Uri http://127.0.0.1:8001/healthz
```

如需在接入 Dify 前诊断检索，可在已加载 `.env` 的同一 PowerShell 会话中直接调用网关的实际检索路由。此处的 `/retrieval` 是网关路由；它不是下一节 Dify UI 中要填写的 Endpoint 后缀。

```powershell
$headers = @{ Authorization = "Bearer $env:ADAPTER_API_KEY" }
$body = @{
    knowledge_id = 'loghound-local'
    query = '请返回 LogHound 项目的代码或提交证据。'
    retrieval_setting = @{ top_k = 8; score_threshold = 0.20 }
} | ConvertTo-Json -Depth 4

Invoke-RestMethod -Method Post `
  -Uri http://127.0.0.1:8001/retrieval `
  -Headers $headers `
  -ContentType 'application/json' `
  -Body $body
```

## 5. 配置 Dify 外部知识库

### 5.1 配置 SSRF 白名单

Dify 在 Docker 中访问宿主机网关时，使用 `host.docker.internal`，而不是容器内的 `localhost`。在 Dify Docker 部署目录的 `.env` 中配置或合并以下白名单：若变量已有其他域名，保留它们并以英文逗号追加 `host.docker.internal`，不要无意覆盖现有白名单。

```text
SSRF_PROXY_ALLOW_PRIVATE_DOMAINS=host.docker.internal
```

保存后在 **Dify Docker 部署目录** 重建 SSRF 代理容器以加载配置；此操作不会删除卷。

```powershell
Set-Location $DifyDockerDir
docker compose up -d --force-recreate ssrf_proxy
docker compose ps ssrf_proxy
docker compose logs --tail 100 ssrf_proxy
Set-Location $ProjectRoot
```

若 Dify 部署不使用 `host.docker.internal` 而是固定的私有 IP，应将该精确地址添加到 `SSRF_PROXY_ALLOW_PRIVATE_IPS`，不要放宽整个私网网段。出现连接测试 `403` 时，首先查看 `ssrf_proxy` 日志并核对这一白名单。

### 5.2 登记外部知识 API 与知识库

在 Dify 的 Knowledge（知识库）页面，按“外部知识库 API / External Knowledge API”（不同小版本的菜单文字可略有差异）添加 API，填写：

| 字段 | 演示值/操作 |
| --- | --- |
| Name | `LogHound RAGFlow Gateway` |
| Endpoint | `http://host.docker.internal:8001` |
| API Key | 与 `.env` 的 `ADAPTER_API_KEY` 相同的本地值 |
| API Key 类型 | `Bearer`，使 Dify 发送 `Authorization: Bearer <API Key>` |

**Endpoint 只填基础地址，绝不手动添加 `/retrieval`。** Dify 外部知识 API 按其协议在请求时使用检索路径；网关实际实现的接收路由为 `POST /retrieval`。

保存并执行连接测试。接着在 Knowledge 页面新建/连接一个外部知识库，选择刚创建的 `LogHound RAGFlow Gateway`，将外部知识库标识填写为 `loghound-local`（网关接受非空标识；本 POC 仍由 `RAGFLOW_DATASET_IDS` 限定实际检索数据集），保存。不要把 RAGFlow API Key 填入 Dify；Dify 仅持有 `ADAPTER_API_KEY`。

## 6. 导入并调整 Dify Chatflow

可新建 Chatflow 后选择从 DSL 导入，文件为 `workflows\dify\loghound-evidence-qa.yml`；也可以打开已导入的 **LogHound Evidence QA** Chatflow 继续配置。导入后确认节点链路为：开始 → 知识检索 → 代码执行 → LLM → 直接回复。

在“知识检索”节点选择刚刚创建的外部知识库。导入文件带有某次导出时的知识库 ID，必须替换为当前 Dify 中新建的知识库，不能沿用该 ID。然后在节点和 LLM 节点中逐项确认：

| 位置 | 参数 | 值 |
| --- | --- | --- |
| 知识检索 | Top K | `8` |
| 知识检索 | Score threshold | `0.20` |
| 知识检索 | Rerank | 关闭 |
| LLM | Temperature | `0.10` |

当前 DSL 已包含 Top K=8、Rerank 关闭和 Temperature=0.10；其导出值中的 Score threshold 为空，因此导入后必须手动设为 `0.20`。保留“代码执行”节点输出 `evidence_context` 和 `evidence_count`，以及 LLM 系统提示中的证据约束；它们负责将检索记录整理成 `[E1]`、`[E2]` 等可引用证据块。保存并发布/运行该 Chatflow。

## 7. 演示问答与验收

每次运行前确认网关仍在运行，RAGFlow 数据集索引完成。用以下问题依次演示四类需求；实际结论必须以本次检索结果为准，不要预设答案。

| 类别 | 建议问题 |
| --- | --- |
| 项目进展 | `LogHound 当前已经完成了哪些工作？请区分已实现、已实验和计划项。` |
| 实验结果 | `材料中报告了哪些实验设置和结果？请给出支持证据。` |
| 风险和阻塞 | `项目目前有哪些风险、问题或阻塞？哪些证据支持这一判断？` |
| 历史经验、相似问题和可复用资源 | `历史提交或材料中有哪些相似问题、解决经验与可复用代码资源？` |

再输入一个资料中不存在的问题，例如：`LogHound 在 2027 年的生产部署 SLA 是多少？` 系统应明确回答：**“当前检索证据不足以确定。”** 不能猜测、补全或虚构 SLA。

合格回答的最低标准如下：

- 每个关键结论包含至少一个检索证据编号，如 `[E1]` 或 `[E1][E2]`。
- 代码相关结论的证据必须给出文件路径和行号范围，例如 `repo:src/example.py:L10-L24`；没有这些证据时应说明不足。
- 提交相关结论必须给出完整 commit SHA（40 或 64 位）和日期，不能只写短 SHA 或模糊时间。
- 证据冲突时明确指出冲突；证据不足时使用“当前检索证据不足以确定。”

## 8. 在 Dify 运行追踪中核对链路

在 Chatflow 的运行历史/运行追踪中打开本次执行详情，按节点顺序检查：

1. **知识检索**：查看 `result`。应有最多 8 条记录，记录包含内容、分数、标题和元数据；代码证据的元数据应可见 `file_path`、`line_start`、`line_end`，提交证据应有完整 `commit_sha` 和 `commit_date`。
2. **代码执行**：查看输出变量 `evidence_context` 与 `evidence_count`。`evidence_context` 应把记录编排为 `[E1]` 等区块，并保留可用的路径、行号、SHA、日期和原始内容。
3. **LLM**：查看输入提示中注入的 `evidence_context`，再查看输出 `text`，确认每个关键结论只引用出现过的 `[E#]`，且没有杜撰页码、路径、行号或 SHA。
4. **直接回复**：确认最终回复与 LLM 的 `text` 一致，并满足上一节的引用要求。

若知识检索为空，先确认 RAGFlow 索引、`.env` 中的 `RAGFLOW_DATASET_IDS`、网关日志和外部知识 API 的 Bearer Key；不要通过调高模型温度来掩盖检索问题。

## 9. 安全停止、重启与恢复

- 停止网关：在其运行窗口按 `Ctrl+C`。它不会删除 RAGFlow 或 Dify 数据。
- 临时停止 Dify 或 RAGFlow：分别进入各自 Docker Compose 目录后运行 `docker compose stop`；恢复时运行 `docker compose start`，再以 `docker compose ps` 确认。
- 网关重启：重新打开 PowerShell，重新激活 `.venv`、加载 `.env`（按第 4 节脚本），再运行 `python -m uvicorn gateway.app:app --host 0.0.0.0 --port 8001`；随后执行 `/healthz` 检查。
- 若修改了 Dify SSRF 白名单，使用第 5.1 节的 `docker compose up -d --force-recreate ssrf_proxy`，之后在 Dify 中重新运行连接测试。
- 若证据或 RAGFlow 数据集发生变化，重新导出、构建并验证 manifest，更新 RAGFlow 文档并等待索引完成；本 POC 没有计划任务或自动恢复/同步。

**严禁执行 `docker compose down -v`。** `-v` 会删除 Docker 卷，可能不可恢复地清除 Dify、RAGFlow 的本地数据。演示、停止和恢复均使用本节的 `stop`、`start` 或针对性 `up -d --force-recreate` 命令。
