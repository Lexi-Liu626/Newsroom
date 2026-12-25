# AI Newsroom 智能新闻编辑部 — 数据模型与工作流状态设计文档

| 项目 | 内容 |
| --- | --- |
| 文档编号 | NR-STATE-001 |
| 文档版本 | V0.2 |
| 数据库 | MySQL |
| 状态管理 | LangGraph State |
| 数据校验 | Pydantic |
| 日期 | 2026-11-13 |
| 状态 | 已实现（第 1 周） |
| 关联文档 | [数据库设计](database-design.md)、[工作流设计](../04-workflow/workflow-design.md)、[Agent 设计](../03-agent-design/agent-specification.md) |

---

## 1. 设计目标

数据设计主要解决三个问题：

1. 如何统一保存新闻采编任务的完整信息；
2. 如何让不同 Agent 在执行过程中共享必要的数据；
3. 如何持久化任务、稿件、资料来源和核查报告，以支持任务查询、历史追踪和工作流恢复。

系统采用 MySQL 作为主要业务数据库，使用 LangGraph State 作为工作流执行过程中的共享状态，并通过 Pydantic 定义数据结构和校验规则。

---

## 2. 核心数据实体

| 实体 | 说明 | 主要持久化表 |
| --- | --- | --- |
| NewsTask | 新闻采编任务 | `news_tasks` |
| EditorialPlan | 主编生成的采编计划 | `editorial_plans` |
| ResearchSource | 记者搜集的新闻资料来源 | `research_sources` |
| Article | 新闻稿件 | `articles` |
| ArticleVersion | 新闻稿件版本 | `article_versions` |
| FactCheckReport | 事实核查报告 | `fact_check_reports` |
| SpecialCheckReport | 专项检查报告 | `special_check_reports` |
| DeliveryPackage | 交付材料包（预发布准备结果） | `delivery_packages` |
| ReviewRecord | 主编 / 人工审核记录 | `review_records` |
| AgentExecutionLog | Agent 执行日志 | `agent_execution_logs` |

> Publication（对外发布记录）已按分工文档移除：系统只准备交付材料并进入「待复核」，由用户自行导出与提交。下方 ER 图保留旧发布实体仅作历史参考，实际以本表为准。

主要关系：

```mermaid
erDiagram
    NEWS_TASK ||--|| EDITORIAL_PLAN : has
    NEWS_TASK ||--o{ RESEARCH_SOURCE : collects
    NEWS_TASK ||--o{ ARTICLE : generates
    ARTICLE ||--o{ ARTICLE_VERSION : contains
    ARTICLE ||--o{ FACT_CHECK_REPORT : checks
    ARTICLE ||--o{ REVIEW_RECORD : reviews
    NEWS_TASK ||--o{ AGENT_EXECUTION_LOG : records
    ARTICLE ||--o| PUBLICATION : publishes

    NEWS_TASK {
        string task_id PK
        string topic
        string description
        string status
        datetime created_at
    }
    EDITORIAL_PLAN {
        string plan_id PK
        string task_id FK
        json plan_content
    }
    RESEARCH_SOURCE {
        string source_id PK
        string task_id FK
        string title
        string url
        string publisher
    }
    ARTICLE {
        string article_id PK
        string task_id FK
        string title
        string status
    }
    ARTICLE_VERSION {
        string version_id PK
        string article_id FK
        int version_number
        text content
    }
    FACT_CHECK_REPORT {
        string report_id PK
        string article_id FK
        int article_version
        string result
        json report_content
    }
    REVIEW_RECORD {
        string review_id PK
        string article_id FK
        string decision
        text comments
    }
    AGENT_EXECUTION_LOG {
        string log_id PK
        string task_id FK
        string agent_name
        string status
    }
    PUBLICATION {
        string publication_id PK
        string article_id FK
        string status
        datetime published_at
    }
```

---

## 3. LangGraph 共享状态设计

### 3.1 设计原则

- 五个 Agent **不直接相互调用**，而是通过读取和更新统一状态实现信息交互；
- 每个 Agent 只更新自身任务对应的业务结果；
- 主编 Agent 负责生成审核决策和下一步业务要求；
- LangGraph 负责节点之间的状态流转；
- 系统服务层负责任务状态持久化；
- 重要状态变化需要记录日志。

例如：记者 Agent 完成工作后，只更新 `research_sources`、`research_summary` 和 `draft_article` 等字段，不直接修改 `chief_decision`。

### 3.2 NewsTaskState 字段

| 字段 | 类型 | 说明 | 写入方 |
| --- | --- | --- | --- |
| `task_id` | str | 新闻任务编号 | 创建任务 |
| `topic` | str | 新闻选题 | 创建任务 |
| `description` | str | 选题背景描述 | 创建任务 |
| `requirements` | dict | 用户需求（风格、篇幅、重点方向） | 创建任务 |
| `editorial_plan` | dict | 主编采编计划 | 主编 |
| `research_sources` | list | 新闻资料来源 | 记者 |
| `research_summary` | str | 资料搜集总结 | 记者 |
| `unverified_claims` | list | 记者标记的待核实断言 | 记者 |
| `draft_article` | dict | 记者初稿 | 记者 |
| `edited_article` | dict | 编辑后的稿件 | 编辑 |
| `editing_report` | dict | 编辑说明 | 编辑 |
| `article_id` | str | 稿件编号 | 工作流 / 编辑 |
| `article_version` | int | 当前稿件版本号 | 工作流 / 编辑 |
| `article_revision` | ArticleRevision \| None | 修改者类型、修改说明、版本创建时间；旧快照可为空 | 记者 / 编辑 / 人工编辑服务 |
| `fact_check_report` | dict | 事实核查报告（绑定稿件版本） | 事实核查 |
| `special_check_report` | dict | 专项检查报告（绑定任务与稿件版本） | 专项检查 |
| `chief_decision` | str | 主编审核决策 | 主编 |
| `review_comments` | str | 审核意见 | 主编 / 人工 |
| `revision_request` | dict | 修改或补充资料要求 | 主编 / 人工 |
| `current_stage` | str | 当前执行阶段（节点内阶段） | 工作流 |
| `task_status` | str | 当前任务状态（六个业务状态） | 工作流 |
| `paused` | bool | 任务是否暂停 | 执行服务 |
| `revision_round` | int | 稿件修改轮次 | 工作流 |
| `interface_retry_counts` | dict | 外部接口失败重试计数（按接口） | 服务层 |
| `human_decision` | str \| None | 人工审核决定 | 人工接口 |
| `execution_logs` | list | 执行记录 | 各节点 |
| `delivery_package` | dict | 交付材料包（`PENDING_REVIEW` / `DELIVERED` 必需） | 预发布准备 |
| `error` | dict \| None | 错误信息 | 工作流 |
| `created_at` | datetime | 任务创建时间 | 创建任务 |
| `updated_at` | datetime | 最近更新时间 | 服务层 |

### 3.3 TypedDict 定义（V0.1 基线，已被 V0.3 取代）

> 以下为第 1 周基线，保留用于对照。当前实现以 3.2 字段表与 `backend/app/graph/state.py` 为准。

```python
from typing import TypedDict, Optional


class NewsTaskState(TypedDict, total=False):
    # 基础任务信息
    task_id: str
    topic: str
    description: str
    requirements: dict

    # 主编规划结果
    editorial_plan: dict

    # 记者工作结果
    research_sources: list
    research_summary: str
    draft_article: dict

    # 编辑结果
    edited_article: dict

    # 核查与专项检查
    fact_check_report: dict
    special_check_report: dict

    # 主编审核结果
    chief_decision: str
    review_comments: str

    # 退回修改信息
    revision_request: dict

    # 工作流管理
    current_stage: str
    task_status: str
    paused: bool
    revision_round: int
    interface_retry_counts: dict

    # 人工与交付
    human_decision: Optional[str]
    delivery_package: dict

    # 执行记录
    execution_logs: list

    # 异常信息
    error: Optional[dict]
```

> 实际项目中，应对 `editorial_plan`、`draft_article`、`edited_article`、`fact_check_report` 等字段建立独立的 Pydantic `BaseModel`，避免使用过多未经约束的字典。

> **V0.2 / V0.3 实现说明**：`backend/app/graph/state.py` 中的 `NewsTaskState` 采用 Pydantic `BaseModel`，以便 FastAPI 序列化、节点输入校验和后续 LangGraph 集成；字段集合以 3.2 表为准，嵌套字段均使用独立 Pydantic 模型。

### 3.4 Pydantic 模型（建议）

```python
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field


class EditorialPlan(BaseModel):
    topic_analysis: str
    reporting_angles: list[str] = Field(min_length=1)
    research_tasks: list[str] = Field(min_length=1)
    article_outline: list[str] = Field(min_length=1)
    verification_points: list[str] = Field(min_length=1)


class ResearchSource(BaseModel):
    source_id: str
    title: str
    url: str
    publisher: str | None = None
    published_at: datetime | None = None
    summary: str | None = None


class DraftArticle(BaseModel):
    title: str
    content: str


class EditedArticle(BaseModel):
    title: str
    content: str


class VerificationClaim(BaseModel):
    claim: str
    result: Literal["VERIFIED", "CONTRADICTED", "UNVERIFIED", "PARTIALLY_VERIFIED"]
    evidence: list[dict] = []
    reason: str


class VerificationReport(BaseModel):
    overall_result: Literal["PASSED", "PARTIAL", "FAILED"]
    claims: list[VerificationClaim]
    issues: list[str] = []
    recommendation: Literal["APPROVE", "REQUEST_EDIT", "REQUEST_RESEARCH", "HUMAN_REVIEW"] | None = None


class RevisionRequest(BaseModel):
    target: Literal["reporter", "editor"]
    reason: str
    requirements: list[str]
    related_claims: list[str] = []


class SpecialCheckIssue(BaseModel):
    category: str
    severity: Literal["INFO", "WARNING", "BLOCKING"]
    description: str
    suggestion: str | None = None


class SpecialCheckFinding(BaseModel):
    result: Literal["PASSED", "WARNING", "BLOCKED"]
    summary: str
    issues: list[SpecialCheckIssue] = []


class SpecialCheckReport(SpecialCheckFinding):
    report_id: str
    task_id: str
    article_id: str
    article_version: int
    checked_at: datetime


class DeliveryPackage(BaseModel):
    package_id: str
    task_id: str
    article_id: str
    article_version: int
    fact_check_report_id: str
    special_check_report_id: str
    source_ids: list[str] = []
    prepared_at: datetime
    note: str | None = None
```

### 3.5 工程实现与不变量（V0.3）

实现位置：

| 内容 | 模块 |
| --- | --- |
| 共享状态 `NewsTaskState` | `backend/app/graph/state.py` |
| 枚举（任务状态、阶段、决策、核查结果、专项检查结果等） | `backend/app/schemas/enums.py` |
| 领域模型（采编计划、来源、稿件、核查报告、专项检查、交付材料包） | `backend/app/schemas/domain.py` |
| 严格模型基类（`extra="forbid"`） | `backend/app/schemas/base.py` |
| 任务存储（内存 / SQLAlchemy） | `backend/app/services/task_store.py`、`backend/app/db/task_store.py` |
| 任务与执行事件表模型 | `backend/app/models/task.py`、`backend/app/models/execution_event.py` |

模型层强制以下不变量：

1. **核查绑定版本**：存在 `fact_check_report` 时，必须同时提供 `article_id` 和 `article_version`，且报告内的稿件 ID、版本号必须与状态一致；稿件修改后旧核查报告不能继续沿用。
2. **专项检查绑定任务与版本**：`special_check_report` 的 `task_id`、`article_id`、`article_version` 必须与状态一致。
3. **交付材料必须绑定当前报告**：`PENDING_REVIEW` 或 `DELIVERED` 状态必须存在 `delivery_package`；材料包的任务、稿件、版本、事实核查报告编号、专项检查报告编号必须与状态中的当前值一致。
4. **失败输出必须带错误**：Agent 输出状态为 `FAILED` 时必须包含 `error`；状态为 `COMPLETED` 时不得携带 `error`。
5. **未知字段拒绝**：所有状态与契约模型 `extra="forbid"`，防止模型输出或请求中出现未约定字段。

> B 模块接入后，数据库有 `tasks`、`execution_events`、`article_versions` 三张表。稿件历史独立追加保存；当前来源、核查报告、专项检查报告与交付材料包仍存在 `state_json` 快照中。稿件规则与接入点见 [稿件管理说明](../06-api/article-management.md)。

---

## 4. 状态枚举设计

### 4.1 任务状态

```python
class TaskStatus:
    CREATED = "CREATED"
    RUNNING = "RUNNING"
    HUMAN_REVIEW = "HUMAN_REVIEW"
    PENDING_REVIEW = "PENDING_REVIEW"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"
    TERMINATED = "TERMINATED"


class WorkflowStage:
    CREATED = "created"
    CHIEF_PLANNING = "chief_planning"
    RESEARCH = "research"
    EDITING = "editing"
    FACT_CHECK = "fact_check"
    SPECIAL_CHECK = "special_check"
    CHIEF_REVIEW = "chief_review"
    REVISION_REQUIRED = "revision_required"
    HUMAN_REVIEW = "human_review"
    PREPARE_DELIVERY = "prepare_delivery"
    PENDING_REVIEW = "pending_review"
    DELIVERED = "delivered"
    ERROR = "error"
    TERMINATED = "terminated"
```

> 任务状态只描述业务归属；具体执行到哪个节点由 `current_stage` 表达，不再把「检索中 / 写作中 / 核查中」等中间态塞进 `TaskStatus`。

### 4.2 主编决策状态

```python
class ChiefDecision:
    APPROVE = "APPROVE"
    REQUEST_EDIT = "REQUEST_EDIT"
    REQUEST_RESEARCH = "REQUEST_RESEARCH"
    HUMAN_REVIEW = "HUMAN_REVIEW"
```

### 4.3 Agent 执行状态

```python
class AgentStatus:
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
```

### 4.4 事实核查状态

| 枚举 | 所属 | 取值 |
| --- | --- | --- |
| Claim 结果 | 单条断言 | `VERIFIED` / `CONTRADICTED` / `UNVERIFIED` / `PARTIALLY_VERIFIED` |
| 总体结果 | 报告级 | `PASSED` / `PARTIAL` / `FAILED` |
| 建议 | 报告级 | `APPROVE` / `REQUEST_EDIT` / `REQUEST_RESEARCH` / `HUMAN_REVIEW` |

### 4.5 专项检查与交付状态

| 枚举 | 所属 | 取值 |
| --- | --- | --- |
| 专项检查结论 | 报告级 | `PASSED` / `WARNING` / `BLOCKED` |
| 问题级别 | 单条问题 | `INFO` / `WARNING` / `BLOCKING` |
| 人工决定 | 人工审核 | `APPROVE` / `REQUEST_EDIT` / `REQUEST_RESEARCH` / `TERMINATE` |
| 交付材料包 | 状态字段 | `delivery_package`（`PENDING_REVIEW` / `DELIVERED` 必需） |

---

## 5. 状态更新与转移规则

1. 每个 Agent 只负责更新自身任务对应的业务结果。
2. 主编负责生成审核决策和下一步业务要求。
3. LangGraph 负责节点之间的状态流转。
4. 系统服务层负责任务状态持久化。
5. 重要状态变化必须记录日志（`agent_execution_logs`）。
6. 状态流转由代码控制，不信任模型自行返回的状态值。
7. 修改稿件后，`fact_check_report` 与 `special_check_report` 必须重新生成并关联新的 `article_version`。

### 状态与数据库同步

| 工作流位置 | `tasks.status` | `current_stage` 示例 |
| --- | --- | --- |
| 任务创建 | `CREATED` | `created` |
| `chief_planning` | `RUNNING` | `research` |
| `reporter` | `RUNNING` | `editing` |
| `editor` | `RUNNING` | `fact_check` |
| `fact_checker` | `RUNNING` | `special_check` |
| `special_check` | `RUNNING` | `chief_review` |
| `chief_review` 退回 | `RUNNING` | `revision_required` |
| `chief_review` 转人工 | `HUMAN_REVIEW` | `human_review` |
| `chief_review` 通过 | `RUNNING` | `prepare_delivery` |
| `prepare_delivery` | `PENDING_REVIEW` | `pending_review` |
| 用户确认交付 | `DELIVERED` | `delivered` |
| 用户 / 人工终止 | `TERMINATED` | `terminated` |
| 异常 | `FAILED` | `error` |

---

## 6. 数据持久化与工作流恢复

LangGraph State 主要用于工作流运行过程中的状态共享，而 MySQL 负责业务数据的长期保存。

对于需要暂停、恢复和人工介入的工作流，使用 LangGraph Checkpointer 保存执行状态及检查点。

系统需要区分以下数据：

| 数据 | 存储位置 | 说明 |
| --- | --- | --- |
| 业务数据 | MySQL | 新闻任务、采编计划、稿件、资料来源、核查报告、审核记录、发布记录 |
| 工作流状态 | LangGraph Checkpointer | 当前执行节点、共享状态、检查点；`thread_id = task_id` |
| 执行日志 | MySQL `agent_execution_logs` | Agent 执行记录、错误信息和调用结果 |

通过上述方式，系统能够在任务执行失败或用户中断操作后，根据已保存的状态继续执行，而不必重新完成全部采编流程。

---

## 7. 数据设计约束

1. 每个新闻任务具有唯一的 `task_id`。
2. 每篇新闻稿件具有唯一的 `article_id`。
3. 每次稿件修改都必须生成新的版本记录。
4. 新闻资料必须保留来源链接。
5. 每份核查报告必须关联对应的稿件版本（`article_version`）。
6. 主编审核记录必须保留审核意见和决策结果。
7. 发布记录必须能够追溯到具体稿件及用户确认操作。
8. 数据库中的任务状态与 LangGraph 工作流状态应保持一致。
