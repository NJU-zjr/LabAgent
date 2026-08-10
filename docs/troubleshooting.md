---
title: LabAgent POC 故障排查手册
project: LogHound
date: 2026-08-10
---

# LabAgent POC 故障排查手册

本手册对应当前本地 POC：Gateway 由 `gateway/app.py` 提供，监听
`0.0.0.0:8001`，健康检查为 `GET /healthz`，Dify 调用入口为
`POST /retrieval`，Gateway 上游固定为 RAGFlow 的
`POST /api/v1/retrieval`。Dify 与 RAGFlow 均为项目外独立服务；不修改其源码。

## 先决路径和安全约束

以下路径和端口来自当前环境，命令均适用于 Windows PowerShell：

```powershell
$LabAgentRoot = 'D:\labagent-poc\workspace\LabAgent'
$DifyDockerRoot = 'D:\labagent-poc\services\dify\docker'
$RagflowDockerRoot = 'D:\labagent-poc\services\ragflow\docker'
Set-Location $LabAgentRoot
```

- Gateway 从 PowerShell 进程运行时，`RAGFLOW_BASE_URL` 应指向本机 RAGFlow，例如 `http://localhost:9380`。
- Dify 容器访问 Windows 主机上的 Gateway 时，外部知识 Endpoint 只填写 `http://host.docker.internal:8001` 这个**基址**；Dify 会自动追加 `/retrieval`。
- 不要提交 `.env`，不要在终端、日志、截图或文档中打印真实密钥。下文读取密钥的命令只将其保存在当前 PowerShell 变量中，执行后应删除变量。
- 不要强制提交 `data/raw`、`data/generated/code` 或 `data/generated/commits`；它们分别是本地原始材料或生成证据目录，已由 `.gitignore` 排除。
- **禁止执行 `docker compose down -v`。** 它会删除 Docker 卷并可能破坏 Dify 或 RAGFlow 数据。需要重建单个服务时使用 `docker compose up -d --force-recreate <服务名>`，不要使用带 `-v` 的 down 命令。

如需手工调用受保护的 Gateway 接口，可在当前 PowerShell 中读取本地密钥，且不输出其值：

```powershell
Set-Location $LabAgentRoot
$keyLine = Select-String -LiteralPath .\.env -Pattern '^ADAPTER_API_KEY=' -ErrorAction Stop
$adapterKey = $keyLine.Line.Substring('ADAPTER_API_KEY='.Length).Trim()
$adapterHeaders = @{ Authorization = "Bearer $adapterKey" }
# 使用完毕后执行：Remove-Variable keyLine, adapterKey, adapterHeaders
```

## Docker 与容器

### Docker 命令找不到

**现象**

PowerShell 提示“`docker` 不是 cmdlet、函数、脚本文件或可运行程序”。

**可能原因**

Docker Desktop 未安装、未完成安装后的终端重启，或 Docker CLI 未进入当前用户的 `PATH`。

**诊断命令**

```powershell
Get-Command docker -ErrorAction SilentlyContinue
Get-Command 'Docker Desktop' -ErrorAction SilentlyContinue
```

**修复方法**

安装或修复 Docker Desktop，并在设置中启用 WSL 2 backend；关闭并重新打开 PowerShell 后再继续。不要以别名或手工复制的旧版 `docker.exe` 替代 Docker Desktop 的 CLI。

**修复后验证**

```powershell
docker version
docker compose version
```

两条命令都应返回版本信息；若仍失败，先不要运行任何 Compose 命令。

### Docker Desktop 或容器没有启动

**现象**

`docker info` 无法连接 daemon，或 Dify/RAGFlow 页面、API 均不可用。

**可能原因**

Docker Desktop 未启动、WSL 2 后端尚未就绪，或相关 Compose 项目未启动。

**诊断命令**

```powershell
docker info
Set-Location $DifyDockerRoot
docker compose ps
Set-Location $RagflowDockerRoot
docker compose ps
```

**修复方法**

先启动 Docker Desktop 并等待其状态为 Running，然后分别启动两个已有 Compose 项目：

```powershell
Set-Location $DifyDockerRoot
docker compose up -d
Set-Location $RagflowDockerRoot
docker compose up -d
```

不要修改 Dify 或 RAGFlow 源码，也不要执行 `docker compose down -v`。

**修复后验证**

```powershell
Set-Location $DifyDockerRoot
docker compose ps
Set-Location $RagflowDockerRoot
docker compose ps
```

关键服务应为 `running` 或 `healthy`；若不是，使用 `docker compose logs --tail 200 <服务名>` 查看该服务日志。

## Gateway 连通性

### Gateway 8001 端口未监听

**现象**

`Test-NetConnection localhost -Port 8001` 的 `TcpTestSucceeded` 为 `False`，或 Dify 无法连接 Gateway。

**可能原因**

Uvicorn 未启动、启动目录不是 LabAgent 根目录、当前进程缺少四个必需环境变量，或 8001 已被其他进程占用。

**诊断命令**

```powershell
Get-NetTCPConnection -LocalPort 8001 -State Listen -ErrorAction SilentlyContinue
Get-Process -Id (Get-NetTCPConnection -LocalPort 8001 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty OwningProcess) -ErrorAction SilentlyContinue
$required = 'RAGFLOW_BASE_URL', 'RAGFLOW_API_KEY', 'RAGFLOW_DATASET_IDS', 'ADAPTER_API_KEY'
$required | Where-Object { [string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($_, 'Process')) }
```

**修复方法**

在 Gateway 使用的同一 PowerShell 窗口中设置必需环境变量（值只来自本地未提交的 `.env`），再启动服务。不要把密钥直接写在命令行中。

```powershell
Set-Location $LabAgentRoot
Get-Content -LiteralPath .\.env -Encoding utf8 | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
        [Environment]::SetEnvironmentVariable($matches[1], $matches[2].Trim(), 'Process')
    }
}
py -3.11 -m uvicorn gateway.app:app --host 0.0.0.0 --port 8001
```

如果端口被无关进程占用，先核实 `OwningProcess` 的身份，再由该进程的拥有者停止它；不要盲目结束进程。

**修复后验证**

在另一个 PowerShell 窗口运行：

```powershell
Test-NetConnection -ComputerName localhost -Port 8001
```

预期 `TcpTestSucceeded : True`。

### `/healthz` 无法访问

**现象**

访问 `http://localhost:8001/healthz` 失败、超时或返回非 200。

**可能原因**

Gateway 未监听、访问路径或端口错误，或 Uvicorn 启动后因配置错误退出。`/healthz` 不检测 RAGFlow，因此它成功不代表上游已可用。

**诊断命令**

```powershell
Invoke-WebRequest -UseBasicParsing -Uri http://localhost:8001/healthz
Get-NetTCPConnection -LocalPort 8001 -State Listen -ErrorAction SilentlyContinue
```

**修复方法**

按上一节在 LabAgent 根目录以 `--host 0.0.0.0 --port 8001` 启动 Uvicorn，并修复其启动窗口中报告的缺失环境变量或导入错误。不要把 `/healthz` 误写成 `/retrieval`。

**修复后验证**

```powershell
Invoke-RestMethod -Method Get -Uri http://localhost:8001/healthz
```

预期返回 `status` 为 `ok`。

### 401：`ADAPTER_API_KEY` 错误

**现象**

对 `POST /retrieval` 的响应为 401，错误为 `Missing bearer token.` 或 `Invalid bearer token.`。

**可能原因**

Dify 外部知识 API Key 未设置、未以 Bearer 方式发送，或其值与 Gateway 当前 PowerShell 进程的 `ADAPTER_API_KEY` 不一致。

**诊断命令**

先只检查变量是否存在和长度，不输出值：

```powershell
if ([string]::IsNullOrWhiteSpace($env:ADAPTER_API_KEY)) { throw 'ADAPTER_API_KEY 未设置。' }
"ADAPTER_API_KEY length: $($env:ADAPTER_API_KEY.Length)"
```

然后按本页“先决路径和安全约束”读取 `$adapterHeaders`，执行完整检索请求（请求结构见 422 小节）。

**修复方法**

在 Dify 外部知识连接中填写与 Gateway `ADAPTER_API_KEY` 完全相同的本地共享值，并重启 Gateway 以读取更新后的进程环境变量。Dify 不应保存或使用 `RAGFLOW_API_KEY`。

**修复后验证**

完整 `POST /retrieval` 请求返回 200 和 JSON `records` 字段；使用后执行：

```powershell
Remove-Variable keyLine, adapterKey, adapterHeaders -ErrorAction SilentlyContinue
```

### `RAGFLOW_API_KEY` 和 `ADAPTER_API_KEY` 混用

**现象**

Dify 调用 Gateway 返回 401，或 Gateway 调用 RAGFlow 后返回 502 且详情为 `RAGFlow retrieval returned HTTP 401.`。

**可能原因**

两个密钥的方向不同却被复制到错误位置：前者是 Gateway 到 RAGFlow 的上游凭据，后者是 Dify 到 Gateway 的共享凭据。

**诊断命令**

仅验证配置项是否各自存在，不比较或显示真实值：

```powershell
$names = 'RAGFLOW_API_KEY', 'ADAPTER_API_KEY'
$names | ForEach-Object {
    if ([string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($_, 'Process'))) {
        throw "$_ 未设置。"
    }
    "$_ 已设置。"
}
```

**修复方法**

保持以下固定映射：Dify 外部知识连接使用 `ADAPTER_API_KEY`；Gateway 仅在调用 `RAGFLOW_BASE_URL/api/v1/retrieval` 时使用 `RAGFLOW_API_KEY`。更新本地 `.env` 后重新启动 Gateway；不要将任一真实值贴入日志或提交 `.env`。

**修复后验证**

从 Dify 发起检索时，Gateway 不再返回 401；Gateway 日志也不再报告 RAGFlow HTTP 401。

### 404：Endpoint 错误或错误添加 `/retrieval`

**现象**

Dify 保存连接或检索时返回 404，常见请求路径为 `/retrieval/retrieval`。

**可能原因**

Dify 会自动在外部知识 Endpoint 基址后追加 `/retrieval`，但配置中已经填入了完整路径；或者把 RAGFlow 的 `/api/v1/retrieval` 误填成 Dify 的 Endpoint。

**诊断命令**

```powershell
Invoke-WebRequest -UseBasicParsing -Uri http://localhost:8001/healthz
```

同时在 Dify 的外部知识连接界面检查 Endpoint 文本；不应包含尾部 `/retrieval`。

**修复方法**

将 Dify Endpoint 改为精确的 `http://host.docker.internal:8001`。不要填 `http://host.docker.internal:8001/retrieval`，也不要填 `http://localhost:9380/api/v1/retrieval`。

**修复后验证**

保存后查看 Gateway 请求日志，应接收到 `POST /retrieval`；不应出现双重 `/retrieval/retrieval`。

### 422：Dify 连通性检查没有提交完整检索请求

**现象**

Gateway 返回 422，提示缺少 `knowledge_id`、`query` 或 `retrieval_setting`，或 `top_k` 不是 1 到 20 的整数。

**可能原因**

Dify 连通性检查/手工请求只访问了 URL，未提交 Gateway 要求的完整 Dify 检索请求；或者 `score_threshold` 仍为 `null`。当前 Gateway 要求该字段为数值。

**诊断命令**

```powershell
$body = @{
    knowledge_id = 'dify-smoke-check'
    query = 'LogHound 证据连通性检查'
    retrieval_setting = @{ top_k = 1; score_threshold = 0.20 }
} | ConvertTo-Json -Depth 4
Invoke-RestMethod -Method Post -Uri http://localhost:8001/retrieval -Headers $adapterHeaders -ContentType 'application/json' -Body $body
```

先按本页开头建立 `$adapterHeaders`；不要将密钥写入 `$body`。

**修复方法**

在 Dify 连接测试和知识检索节点中确保提交非空问题、知识库标识、数值 `score_threshold` 以及 1–20 的整数 `top_k`。当前工作流的目标配置是 `top_k: 8`；Dify DSL 中的 `score_threshold: null` 不能代替实际请求中的数值。

**修复后验证**

上述请求应返回 200 和 `records` 数组（可以为空），不再返回 422。

### 502：Gateway 无法访问 RAGFlow

**现象**

Gateway 返回 502，详情为 `Unable to reach RAGFlow.`、`RAGFlow retrieval returned HTTP <状态码>.`、无效 JSON 或业务错误码。

**可能原因**

`RAGFLOW_BASE_URL` 不是绝对 HTTP/HTTPS URL、RAGFlow 容器未启动、端口 9380 未映射、上游 API Key 或数据集 ID 错误，或 Gateway 运行在与 URL 不匹配的网络位置。

**诊断命令**

```powershell
Test-NetConnection -ComputerName localhost -Port 9380
Set-Location $RagflowDockerRoot
docker compose ps
docker compose logs --tail 200 ragflow-cpu
```

Gateway 在 Windows 主机 PowerShell 中运行时，检查其进程变量是否为预期主机 URL（只显示 URL，不显示密钥）：

```powershell
$env:RAGFLOW_BASE_URL
```

**修复方法**

启动 RAGFlow Compose 项目，并将 Gateway 的本地 `RAGFLOW_BASE_URL` 设为实际映射端口的 `http://localhost:9380`。确保 `RAGFLOW_DATASET_IDS` 至少含一个逗号分隔的数据集 ID，且 `RAGFLOW_API_KEY` 是 RAGFlow 的 API Key；随后重启 Gateway。不要修改 RAGFlow 源码或把 RAGFlow API Key 放进 Dify。

**修复后验证**

重新提交完整 Gateway 检索请求。预期不再是 502；若上游超时，当前实现会返回 504 `RAGFlow retrieval timed out.`，应继续检查 RAGFlow 负载和日志。

## Dify 与 SSRF Proxy

### Dify 保存外部知识 API 失败

**现象**

Dify 管理界面无法保存外部知识 API，或保存时的连通性检查失败。

**可能原因**

Endpoint 不是 Gateway 基址、Gateway 对主机不可达、SSRF Proxy 拒绝请求，或 Dify 使用了错误的共享 API Key。

**诊断命令**

先在 Windows 主机确认 Gateway：

```powershell
Invoke-RestMethod -Method Get -Uri http://localhost:8001/healthz
Set-Location $DifyDockerRoot
docker compose logs --tail 200 ssrf_proxy api worker
```

**修复方法**

在 Dify 外部知识连接中使用 `http://host.docker.internal:8001`，配置 `ADAPTER_API_KEY` 对应的共享凭据，并按下一节精确放行 `host.docker.internal`。不要使用容器内的 `localhost`，不要修改 Dify 源码。

**修复后验证**

重新保存连接，再在工作流知识检索节点进行一次真实问题检索；Gateway 应收到 `POST /retrieval`，且 Dify 不应显示连接错误。

### SSRF Proxy 返回 403 `TCP_DENIED`

**现象**

Dify 日志或界面出现 `403`、`TCP_DENIED`、`Access Denied`，但 Windows 主机可访问 Gateway 的 `/healthz`。

**可能原因**

Dify 的 `ssrf_proxy` 默认拒绝访问 Windows 主机或目标域名不在允许列表中；这不是 Gateway 路由错误。

**诊断命令**

```powershell
Set-Location $DifyDockerRoot
docker compose logs --tail 200 ssrf_proxy
Select-String -LiteralPath .\.env -Pattern '^SSRF_PROXY_ALLOW_PRIVATE_DOMAINS='
```

**修复方法**

按下一节将白名单精确限定为 `host.docker.internal` 并仅重建 `ssrf_proxy`。不要通过 `SSRF_PROXY_ALLOW_PRIVATE_IPS` 放行全部私有网段，也不要使用通配域名或任意内网 IP 作为绕过方案。

**修复后验证**

再次保存 Dify 外部知识连接或运行检索。`ssrf_proxy` 新日志中不应再出现针对 `host.docker.internal:8001` 的 `TCP_DENIED`。

### `SSRF_PROXY_ALLOW_PRIVATE_DOMAINS=host.docker.internal` 的配置和重建

**现象**

需要让 Dify 容器访问宿主机 Gateway，但必须保持最小 SSRF 放行范围。

**可能原因**

Dify 的 `ssrf_proxy` 服务读取 `D:\labagent-poc\services\dify\docker\.env` 中的 `SSRF_PROXY_ALLOW_PRIVATE_DOMAINS`；只编辑文件不足以更新已运行容器。

**诊断命令**

```powershell
Set-Location $DifyDockerRoot
Select-String -LiteralPath .\.env -Pattern '^SSRF_PROXY_ALLOW_PRIVATE_DOMAINS=host\.docker\.internal$'
docker compose ps ssrf_proxy
```

**修复方法**

在 `D:\labagent-poc\services\dify\docker\.env` 中保留或设置唯一值：

```text
SSRF_PROXY_ALLOW_PRIVATE_DOMAINS=host.docker.internal
```

然后只重建 Proxy：

```powershell
Set-Location $DifyDockerRoot
docker compose up -d --force-recreate ssrf_proxy
```

白名单只能精确放行 `host.docker.internal`，不建议放行全部私有网段；不要设置 `SSRF_PROXY_ALLOW_PRIVATE_IPS` 来扩大权限。不要执行 `docker compose down -v`。

**修复后验证**

```powershell
Set-Location $DifyDockerRoot
docker compose ps ssrf_proxy
docker compose logs --tail 100 ssrf_proxy
```

服务应在运行，且后续外部知识请求不再被拒绝。

## RAGFlow 数据与召回

### RAGFlow 数据集尚未解析完成

**现象**

数据集已上传但检索结果为空、数量不稳定，或 RAGFlow 界面显示解析/索引仍在进行。

**可能原因**

文档切分、解析、嵌入或索引任务尚未完成；Gateway 不负责导入、解析或等待数据集就绪。

**诊断命令**

```powershell
Set-Location $RagflowDockerRoot
docker compose ps
docker compose logs --tail 200 ragflow-cpu
```

同时在 RAGFlow UI 查看目标数据集及其文档的解析、切分和索引状态。

**修复方法**

等待任务完成；若任务失败，只在 RAGFlow UI/日志中修正导入文件、解析器或模型配置后重试该文档。保持原始 Markdown 和 YAML front matter，不要让摘要替代原始证据，也不要修改 RAGFlow 源码。

**修复后验证**

RAGFlow UI 中相关文档应处于已完成/可检索状态；用能命中文档原文的具体短语查询 Gateway，`records` 应非空。

### Dify 召回结果为零

**现象**

Gateway 返回 200，但 JSON 为 `{"records":[]}`，Dify 的代码节点显示“未检索到任何证据”。

**可能原因**

数据集 ID 错误、数据集为空或未完成解析、查询与证据无关，或阈值过高。200 空数组不是 Gateway 网络故障。

**诊断命令**

使用完整请求直接检查 Gateway，并使用 RAGFlow 中确定存在的原文短语替换 `query`：

```powershell
$body = @{
    knowledge_id = 'dify-smoke-check'
    query = '替换为已导入证据中的独特原文短语'
    retrieval_setting = @{ top_k = 8; score_threshold = 0.20 }
} | ConvertTo-Json -Depth 4
Invoke-RestMethod -Method Post -Uri http://localhost:8001/retrieval -Headers $adapterHeaders -ContentType 'application/json' -Body $body
```

**修复方法**

在 RAGFlow UI 确认 `RAGFLOW_DATASET_IDS` 中的每个 ID 存在、包含目标证据且已解析完成。随后以与问题直接相关的词汇测试，并按下一节逐步调整阈值；不要用 LLM 补写不存在的证据。

**修复后验证**

直接请求和 Dify 知识检索节点均返回至少一条相关 `records`，再确认 Dify 代码节点的 `evidence_count` 大于 0。

### threshold 太高

**现象**

宽泛问题没有召回，而相同数据集在较低阈值时有结果。

**可能原因**

请求中的 `retrieval_setting.score_threshold` 过滤掉了相似度不足的 chunks。项目配置的参考值是 `0.20`，而导出的 Dify DSL 当前为 `null`，实际值必须以运行时请求为准。

**诊断命令**

对同一查询先使用 `0.20`，再在可接受的最小范围内降低一次并比较 `records` 数量；每次只改一个参数。

```powershell
$body = @{
    knowledge_id = 'dify-smoke-check'
    query = '替换为同一个测试问题'
    retrieval_setting = @{ top_k = 8; score_threshold = 0.20 }
} | ConvertTo-Json -Depth 4
Invoke-RestMethod -Method Post -Uri http://localhost:8001/retrieval -Headers $adapterHeaders -ContentType 'application/json' -Body $body
```

**修复方法**

在 Dify 知识检索节点设置明确的数值阈值，从 `0.20` 开始小幅下调并审阅新增结果的相关性。不要把阈值永久设为极低值来换取数量，否则无关证据会诱导错误回答。

**修复后验证**

对代表性问题有稳定召回，且抽样检查每条新增证据仍与问题相关、可追溯。

### metadata 缺少 `file_path` 或 `commit_sha`

**现象**

Dify 代码节点的 `source` 只能显示文档标题或页码，无法显示代码路径行号或 Git commit SHA。

**可能原因**

RAGFlow 中导入的 Markdown 没有合规 YAML front matter，或证据类型不具备该字段。Gateway 只从原始 `content` 的 front matter 复制已知证据字段，不会猜测或补造元数据。

**诊断命令**

```powershell
Set-Location $LabAgentRoot
Get-Content -LiteralPath .\data\generated\code\<代码证据文件>.md -TotalCount 20
Get-Content -LiteralPath .\data\generated\commits\<提交证据文件>.md -TotalCount 20
```

代码证据应含 `file_path`、`line_start`、`line_end`；提交证据应含完整 `commit_sha`、`author`、`commit_date`、`subject`。不要将真实或不必要的材料强制加入 Git。

**修复方法**

使用现有证据导出脚本重新生成合规的 Markdown，先运行校验，再重新导入 RAGFlow：

```powershell
Set-Location $LabAgentRoot
py -3.11 .\scripts\verify_evidence.py --help
```

按脚本帮助和项目实际输入执行，不手工伪造路径、行号或 SHA。已知限制：当前提交证据的 `changed_files` 保留在正文而未进入 front matter，不能把它误认为 Gateway metadata 已具备。

**修复后验证**

对重新导入的文档检索后，Gateway 返回的每条 `records[].metadata` 应包含相应的 `file_path`/行号或 `commit_sha`，且正文原文未被替换。

## Dify 工作流与答案质量

### Dify 代码节点格式化失败

**现象**

工作流在“代码执行”节点报 Python 运行错误、输出变量不存在，或 LLM 收到空的 `evidence_context`。

**可能原因**

代码节点输入变量没有绑定到“知识检索 → result”、输入类型不是 `array[object]`，输出名/类型与后续 LLM 引用不一致，或修改代码后不再提供 `main(records)`。

**诊断命令**

在 Dify 工作流编辑器核对当前导出定义：代码节点输入变量为 `records`，选择器为知识检索节点的 `result`；输出为字符串 `evidence_context` 和数字 `evidence_count`。本地可定位定义：

```powershell
Set-Location $LabAgentRoot
Select-String -LiteralPath .\workflows\dify\loghound-evidence-qa.yml -Pattern 'variable: records|evidence_context|evidence_count|def main'
```

**修复方法**

恢复当前工作流的变量契约：代码节点接收 `records` 数组，安全处理空数组，返回 `evidence_context` 与 `evidence_count`；LLM 提示词引用这两个输出。格式化时保留 `content` 原文和 metadata，不要修改 Dify 源码或让代码节点编造引用。

**修复后验证**

在 Preview 中对一个有召回的查询执行工作流；代码节点应成功，`evidence_count` 与实际 records 数量一致，LLM 上下文中存在 `[E1]`。

### LLM 有证据但回答错误

**现象**

`evidence_context` 已含相关原文，但最终答案添加了证据没有的事实、把计划当完成事实，或忽略相互冲突的证据。

**可能原因**

LLM 提示词被改弱、上下文截断、低相关证据混入，或模型没有严格按当前工作流的证据规则回答。

**诊断命令**

在 Dify 运行详情中逐节点比较：知识检索 `result`、代码节点 `evidence_context`、LLM 输入和最终答案。特别检查关键结论是否能在同一 `[E#]` 的 `content` 原文中找到。

**修复方法**

恢复或强化 LLM 系统提示词的约束：仅依据提供证据、每个关键结论标 `[E#]`、证据不足时明确说明、冲突时说明冲突、PPT/计划不作为已完成证明。优先修正召回质量、阈值和上下文，而不是让 LLM 依据常识补全项目事实。

**修复后验证**

用一组已知答案、证据不足和证据冲突问题回归测试。每项关键结论都能回溯到上下文原文，且无依据时输出“当前检索证据不足以确定”。

### 引用 `[E#]` 与证据不匹配

**现象**

答案中的 `[E1]`、`[E2]` 存在，但编号指向的证据不支持前面的结论，或引用了上下文不存在的编号。

**可能原因**

代码节点改变了 records 排序或截断方式，LLM 在生成时错配编号，或答案引用了未提供的编号。

**诊断命令**

在 Dify 运行详情中复制同一次代码节点的 `evidence_context`，逐项确认：`[E1]` 对应第一条 records，`[E2]` 对应第二条；再核对答案的每个关键结论。当前代码节点最多格式化前 8 条记录。

**修复方法**

保持从 `records` 到 `[E1]`…`[E8]` 的稳定顺序，不在 LLM 前重排、删改或脱离原文地重编号；保留提示词中的“只能引用下面提供的证据编号”。发现错误答案时，应修正工作流配置/提示词或重新回答，不要伪造 metadata。

**修复后验证**

抽查每个 `[E#]` 都存在于该次 `evidence_context`，并且其原文、路径/行号、页码或 commit 信息支持对应结论。

## Git 与工作区

### Git 显示 `nothing to commit`

**现象**

`git status` 显示工作树干净，或 `git commit` 提示 `nothing to commit`。

**可能原因**

文件未改动、变更位于 `.gitignore` 排除的 `.env`、`data/raw` 或生成证据目录，或已由其他操作暂存/提交。对本次文档维护而言，这通常不是故障：本任务明确不提交 Git。

**诊断命令**

```powershell
Set-Location $LabAgentRoot
git status --short
git check-ignore -v .\.env .\data\raw\example.txt .\data\generated\code\example.md
```

**修复方法**

先确认预期修改是否确实保存到受版本控制的路径；不要为消除该提示而强制提交 `.env`、`data/raw` 或生成证据目录。本任务只修改 `docs\troubleshooting.md`，不创建提交。

**修复后验证**

`git status --short` 应准确反映预期文档变更；不应出现真实密钥或本地材料被准备提交。

### CRLF 警告

**现象**

Git 报告 `LF will be replaced by CRLF` 或 `CRLF will be replaced by LF`。

**可能原因**

Windows 工作区与仓库的行尾策略不同。该警告通常不表示 Markdown 内容或证据损坏。

**诊断命令**

```powershell
Set-Location $LabAgentRoot
git config --show-origin --get core.autocrlf
git check-attr --all -- docs/troubleshooting.md
git diff --check -- docs/troubleshooting.md
```

**修复方法**

遵循仓库已有 `.gitattributes` 和团队 Git 设置；仅在确认团队规范后调整本机 `core.autocrlf`。不要为了消除警告而批量重写无关文件，更不要修改 `.env` 或生成证据目录的内容。

**修复后验证**

`git diff --check -- docs/troubleshooting.md` 不输出空白错误，且 `git diff -- docs/troubleshooting.md` 仅包含预期的文档变更。
