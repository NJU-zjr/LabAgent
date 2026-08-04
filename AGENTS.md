# LabAgent POC coding rules

## Goal
Build a single-project local prototype using Dify + RAGFlow for the supplied LogHound materials.

## Hard scope
- One local user and one example project only.
- Target environment is Windows PowerShell + Docker Desktop (WSL 2 backend).
- Do not modify Dify or RAGFlow source code.
- Do not implement authentication, multi-project support, eLabFTW, MLflow, scheduled sync, or production deployment.
- Generated answers must be grounded in evidence.

## Python rules
- Python 3.11+.
- Use pathlib, type hints, argparse, logging and explicit UTF-8 encoding.
- Do not hard-code POSIX-only paths; commands and README examples must work in Windows PowerShell.
- Scripts must be idempotent and fail with clear messages.
- Use pytest for unit tests.
- Never print or commit secrets.

## Evidence rules
- Every generated Markdown file starts with YAML front matter.
- Code evidence must include file_path, line_start and line_end.
- Commit evidence must include full commit_sha, author, date, subject and changed files.
- Preserve original text; LLM summaries are optional and never replace original evidence.

## Work method
Before editing, state a short plan. Implement one module at a time, run tests, then summarize changed files and remaining risks.