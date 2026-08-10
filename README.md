# LabAgent POC

LabAgent 是一个面向 LogHound 示例材料的单项目、本地运行原型。计划通过 Dify 与 RAGFlow 组织有证据支撑的问答流程。本仓库当前仅包含项目骨架，不包含业务代码，也不下载或修改 Dify/RAGFlow。

## 范围

- 单个本地用户、单个示例项目。
- 运行环境为 Windows PowerShell、Docker Desktop（WSL 2 后端）和 Python 3.11+。
- Dify 与 RAGFlow 作为外部本地服务独立部署。
- 不包含认证、多项目、eLabFTW、MLflow、定时同步或生产部署。

## 目录

```text
LabAgent/
├── configs/                 # 本地原型配置模板
├── data/
│   ├── raw/                 # 原始 LogHound 材料（不提交）
│   └── generated/
│       ├── code/            # 代码证据 Markdown（不提交）
│       └── commits/         # 提交证据 Markdown（不提交）
├── docs/                    # 设计与使用文档
├── gateway/                 # 后续网关模块
├── scripts/                 # 后续幂等辅助脚本
├── tests/                   # pytest 测试
└── workflows/
    └── dify/                # Dify 工作流导出文件
```

## 安装

在 Windows PowerShell 中运行：

```powershell
Set-Location D:\labagent-poc\workspace\LabAgent
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r .\requirements.txt
```

## 配置

复制环境变量模板并仅在本地填写密钥：

```powershell
Copy-Item .\.env.example .\.env
notepad .\.env
```

不要提交 `.env` 或真实 API 密钥。

## 运行

当前初始化阶段没有可运行的业务服务。可用以下 PowerShell 命令验证项目骨架：

```powershell
$required = @(
    'configs',
    'data\raw',
    'data\generated\code',
    'data\generated\commits',
    'scripts',
    'gateway',
    'tests',
    'workflows\dify',
    'docs'
)
$missing = $required | Where-Object { -not (Test-Path -LiteralPath $_ -PathType Container) }
if ($missing) { throw "缺少目录: $($missing -join ', ')" }
Write-Host 'LabAgent 目录结构检查通过。'
```

后续接入 Dify/RAGFlow 时，应先在 Docker Desktop 中独立启动这些服务，再通过 `.env` 配置本地连接信息。

## 测试

在已激活虚拟环境的 Windows PowerShell 中运行：

```powershell
python -m pytest .\tests
```

当前仓库尚未实现业务模块；测试将在模块实现时逐步补充。

## 证据约束

- 所有生成的 Markdown 文件必须以 YAML front matter 开头。
- 代码证据必须包含 `file_path`、`line_start` 和 `line_end`。
- 提交证据必须包含完整的 `commit_sha`、作者、日期、主题和变更文件。
- 保留原始文本；LLM 摘要只能作为补充。
