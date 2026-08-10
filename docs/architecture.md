---
title: LabAgent POC 架构与证据链说明
project: LogHound
date: 2026-08-10
---

# LabAgent POC 架构与证据链说明

## 文档依据与当前状态

本文档仅描述当前仓库中已经存在的 Gateway、Dify 工作流导出、配置模板和证据脚本，并区分已实现代码与需在外部服务中完成的部署配置。Dify 与 RAGFlow 是独立部署的本地服务；本仓库不下载、修改或内嵌它们的源码。

当前 Dify 工作流导出为 `workflows/dify/loghound-evidence-qa.yml`：它包含“用户输入 → 知识检索 → 代码执行 → LLM → 直接回复”的 Chatflow。知识检索配置为多路检索、`top_k: 8`、未启用 rerank；代码节点最多格式化 8 条记录；LLM 温度为 `0.1`。实际可用的外部知识库连接、Dify SSRF 代理规则及 RAGFlow 数据集内容均为服务运行时配置，未保存在本仓库。

## 目标与硬性范围

LabAgent 是面向 LogHound 材料的单项目、本地证据问答原型。目标是让回答以检索到的原始证据为基础，并以证据编号标注关键结论。

- 仅支持一个本地用户和一个示例项目 `LogHound`。
- 目标运行环境为 Windows 10/11 x64、Windows PowerShell、Docker Desktop（WSL 2 后端）和 Python 3.11+。
- 不实现认证、多项目、eLabFTW、MLflow、定时同步或生产部署。
- 不修改 Dify 或 RAGFlow 源码；集成通过 Gateway、环境变量和 Dify 管理界面配置完成。
- 不在文档、脚本或版本库中写入真实密钥、Token 或密码。

`configs/project.yaml` 记录的原型参数包括 Gateway 监听 `0.0.0.0:8001`、检索路径 `/retrieval`、默认 `top_k: 8`、参考阈值 `0.20`，以及未启用 rerank。该文件是项目配置模板；Dify DSL 中的 `score_threshold` 当前为 `null`，因此部署时必须确认 Dify 实际发送给 Gateway 的阈值是数值，不能把模板中的 `0.20` 视为已自动生效。

## 组件职责

```mermaid
flowchart LR
    U["本地用户"] --> D["Dify Chatflow\n用户输入 / 知识检索 / LLM"]
    D --> P["Dify SSRF Proxy\n仅允许 host.docker.internal"]
    P --> G["Gateway\nFastAPI :8001"]
    G --> R["RAGFlow\n/api/v1/retrieval"]
    R --> G
    G --> K["Dify records"]
    K --> F["Dify 代码节点\n证据格式化"]
    F --> L["LLM\n带 [E1] 引用的回答"]
    L --> U

    S["原始 PDF / PPT / Git 仓库"] --> E["证据 Markdown / RAGFlow 数据集"]
    E --> R
```

- **Dify**：承载 `advanced-chat` 工作流，传递用户问题，调用外部知识检索，运行证据格式化代码，并向 LLM 提供证据上下文。系统提示词要求只基于检索证据回答、以 `[E1]` 等编号标注关键结论；证据不足或冲突时须明确说明。
- **Gateway**：`gateway/app.py` 中的 FastAPI 适配器。它验证 Dify 发送的访问凭据，将 Dify 兼容的请求转换为 RAGFlow 检索请求，并把上游 chunks 规范化为 Dify 所需的 `records`。
- **RAGFlow**：外部本地检索服务。Gateway 使用其检索 API 从由 `RAGFLOW_DATASET_IDS` 指定的数据集取得 chunks；向量化、切分、索引及数据集导入不由本仓库代码实现。
- **证据脚本**：`scripts/export_code.py`、`scripts/export_commits.py`、`scripts/build_manifest.py` 与 `scripts/verify_evidence.py` 负责从 Git 导出、校验和登记证据。它们不负责从 PDF 或 PPT 自动抽取内容，也不负责把文件上传到 RAGFlow。

## 端到端数据流

运行时的预期路径如下，其中“外部知识检索”是 Dify 的知识检索节点，外部数据源连接本身需在 Dify 中配置：

1. 用户向 Dify Chatflow 提出问题。
2. Dify 的知识检索节点向外部知识检索 Endpoint 发起请求。
3. Dify 会在所配置的 **Endpoint 基址后自动追加 `/retrieval`**。因此 Endpoint 应填写 Gateway 基址（例如 `http://host.docker.internal:8001`），不要填写已经包含 `/retrieval` 的完整路径，否则会形成错误的重复路径。
4. Gateway 的 `POST /retrieval` 验证 Dify 的 Bearer 凭据，读取 `query` 与 `retrieval_setting`，并将问题、配置的数据集 ID、`top_k` 和相似度阈值转发给 RAGFlow。
5. Gateway 以 `POST /api/v1/retrieval` 调用 `RAGFLOW_BASE_URL` 指向的上游 RAGFlow 服务，接收其 `data.chunks`（亦兼容旧式 `records`）结果。
6. Gateway 将每个 chunk 规范化为 Dify `records`：保留 `content`，生成 `score` 和 `title`，并从原始 Markdown 的 YAML front matter 提取可用证据元数据到 `metadata`。
7. Dify 代码节点把最多 8 条 `records` 格式化为带 `[E1]`、来源、分数、元数据和原文的 `evidence_context`。
8. LLM 仅依据该上下文回答；每项关键结论应携带证据编号，随后由“直接回复”节点返回给用户。

Gateway 对连接超时返回 `504`，网络或非成功上游响应返回 `502`，无效上游 JSON 或业务失败 payload 也返回 `502`；这避免把上游异常误写成项目事实。

## Gateway 接口与上游映射

### `GET /healthz`

该接口不要求 Authorization header，成功时返回：

```json
{"status":"ok"}
```

它仅表示 FastAPI 进程可响应，当前实现不会在此接口探测 RAGFlow 连通性或数据集可用性。

### `POST /retrieval`

此接口要求 `Authorization: Bearer <ADAPTER_API_KEY>`。请求体的必填字段为：

- `knowledge_id`：非空 Dify 知识库标识；当前 Gateway 仅验证其存在，实际检索数据集由 `RAGFLOW_DATASET_IDS` 决定。
- `query`：非空问题文本。
- `retrieval_setting.top_k`：严格整数，范围为 1 至 20。
- `retrieval_setting.score_threshold`：数值相似度阈值。

Gateway 随后向 RAGFlow 的固定路径 `POST /api/v1/retrieval` 发送：`question`、环境变量中的 `dataset_ids`、`page: 1`、`page_size`、`similarity_threshold` 与 `top_k`。返回给 Dify 的格式为：

```json
{
  "records": [
    {"content":"原始检索内容", "score": 0.0, "title":"文档标题", "metadata": {}}
  ]
}
```

Gateway 从 front matter 复制 `evidence_id`、`source_type`、`repo_name`、代码位置、提交信息等证据字段，但不改写 `content` 原文。它还保留 RAGFlow 的数据集、文档、位置、页码、关键词和相似度等可用上游元数据。

## 证据类型与格式

所有由仓库脚本生成的 Markdown 证据都以 YAML front matter 开头，并采用 UTF-8。LLM 摘要只能补充原文，不取代原始证据。

| 证据类型 | 用途 | 当前仓库实现情况 |
| --- | --- | --- |
| PDF | 用于判断项目缘起、方法、实验设置和实验结果。页码可作为引用定位。 | Dify 提示词规定其解释职责；仓库未实现 PDF 抽取、转 Markdown 或上传。 |
| PPT / 计划材料 | 仅用于计划或汇报依据，不能证明工作已经完成。 | Dify 提示词规定其解释职责；仓库未实现 PPT 抽取或上传。 |
| 代码 | 用于判断实际实现、文件位置和代码行为。 | `export_code.py` 从 Git `HEAD` 导出允许的 UTF-8 文本文件，并按行切分为 Markdown。 |
| commit | 用于判断修改时间、修改内容和开发时间线。 | `export_commits.py` 从 Git 历史导出提交元数据、原始提交信息、变更文件和 diff stat。 |

代码证据的 YAML front matter 包含 `file_path`、`line_start`、`line_end`、`language` 和完整 `source_commit`；行号为从 1 开始且包含端点的范围。`build_manifest.py` 还据此生成可定位到 Git blob 行区间的 `source_uri`，`verify_evidence.py` 校验这些字段及完整 40 或 64 位 Git 哈希。

commit 证据当前在 YAML front matter 中包含完整 `commit_sha`、`author`、`commit_date` 和 `subject`，并在正文的 `## Changed files` 原文代码块中保留 `changed_files`。这可保存原始变更文件清单，但当前导出器**尚未把 `changed_files` 写入 YAML front matter**，而验证器也未将其列为必填字段；若下游必须在 `metadata` 中读取 `changed_files`，这是待修复的一致性风险，不能视为已满足。

`verify_evidence.py` 还会检查 front matter、必填字段、行号范围、重复 `evidence_id` 与 `manifest.csv` 的 SHA-256；`build_manifest.py` 写入的清单包含 `evidence_id`、`source_type`、相对路径、`sha256`、`source_uri` 与创建时间。

## 密钥与网络边界

环境变量模板只提供占位符，实际值只应写入本地未提交的 `.env`。

- `ADAPTER_API_KEY` 是 **Dify → Gateway** 的共享凭据。Gateway 在 `/retrieval` 上使用 Bearer token 和常量时间比较验证它；它不应被转发给 RAGFlow。
- `RAGFLOW_API_KEY` 是 **Gateway → RAGFlow** 的上游凭据。Gateway 的 HTTP 客户端只在调用 RAGFlow `/api/v1/retrieval` 时将其作为 Bearer token 使用；Dify 不需要持有该密钥。
- `RAGFLOW_BASE_URL` 是 Gateway 访问 RAGFlow 的绝对 HTTP/HTTPS 地址；`RAGFLOW_DATASET_IDS` 为逗号分隔的至少一个数据集 ID。

Dify 运行于 Docker Desktop 的容器网络时，`localhost` 指向容器自身，不能用于访问 Windows 主机上的 Gateway。`host.docker.internal` 是 Docker Desktop 提供的主机名：Dify 容器经它访问主机上监听 `0.0.0.0:8001` 的 Gateway。因此外部知识 Endpoint 应使用 `http://host.docker.internal:8001` 作为基址。

Dify 的 SSRF Proxy 位于该出站请求路径上。为保持最小网络权限，SSRF 放行规则应**只允许 `host.docker.internal`**（以及该集成实际所需的固定端口/协议），不应扩大为任意内网 IP、任意主机名或通配域名。该规则是 Dify 部署配置，不在本仓库版本控制中；部署前应在实际 Dify SSRF Proxy 配置中核验其已生效。

## Windows PowerShell 本地运行示例

以下命令不包含任何真实密钥，并使用 Windows PowerShell 路径和语法：

```powershell
Set-Location D:\labagent-poc\workspace\LabAgent
Copy-Item .\.env.example .\.env
# 仅在本地编辑 .env 中的占位符，不要提交该文件。
py -3.11 -m uvicorn gateway.app:app --host 0.0.0.0 --port 8001
```

另开一个 PowerShell 窗口后，可检查 Gateway 存活状态：

```powershell
Invoke-RestMethod -Method Get -Uri http://localhost:8001/healthz
```

启动前需先在 Docker Desktop（WSL 2 后端）中独立启动并配置 Dify 和 RAGFlow，导入 Dify DSL，并确认 RAGFlow 数据集中已存在合规的证据 Markdown。上述命令没有替代 Dify 外部知识库配置、SSRF 放行配置或 RAGFlow 数据集导入。

## 已知限制与交付风险

- 这是单用户、单项目的本地 POC，不具备认证、租户隔离、多项目路由、计划任务、生产可用性或部署运维能力。
- RAGFlow 数据摄取、PDF/PPT 转换和 Dify 外部知识库连接均不由仓库自动化；它们的正确性需在本地服务中验证。
- README 的“当前仅项目骨架/没有业务服务”表述已滞后于实际存在的 Gateway、证据脚本和 Dify DSL；本文以当前代码为准，但未修改 README（本次交付范围仅限本文件）。
- Dify DSL 的 `score_threshold: null` 与 Gateway 对数值阈值的请求模型存在集成风险，导入和调用时应进行端到端 smoke test。
- commit `changed_files` 未进入 YAML front matter，可能无法由 Gateway 提取进 Dify `metadata`；当前仅能从原始正文中检索和引用。
