# B 模块测试记录

日期：2026-12-19。分支：`feature/b-article-version-export`。接入前提交：`e276d90`。

## 环境与基线

- Windows / PowerShell，Python 3.13.12；虚拟环境位于 `backend/.venv`。
- 从 `backend/requirements-dev.txt` 安装依赖；完整环境快照见 `backend/requirements-lock.txt`。
- 主要版本：FastAPI 0.168.3、LangGraph 1.3.5、SQLAlchemy 2.1.10、Pydantic 2.14.4、pytest 9.2.0。
- 修改业务代码前运行原有全部测试：**177 passed in 4.42s**。
- 不使用真实 LLM / 搜索服务，数据库测试使用临时 SQLite 文件，未改本地业务数据库。

## B 模块验证

从 backend 目录执行：

```powershell
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
.\.venv\Scripts\python.exe -m pip check
```

最终全量回归 **217 passed in 8.58s**，较基线新增 40 项测试实例；依赖检查输出 `No broken requirements found.`。

| 范围 | 验证内容 |
| --- | --- |
| 自动版本 | 初稿 v1、编辑稿 v2；退回编辑新增一版；记者重写与再次编辑分别归档 v3/v4；报告及交付包绑定最终版 |
| 人工编辑 | 202、服务端分配下一版本、保存修改说明和原始空白、旧报告失效、仅重新跑核查与审核、不重跑写作 |
| 历史保护 | 同版本篡改和版本倒退被拒绝；旧正文、创建时间和元信息不变；重复状态保存不产生重复版本 |
| 数据库一致性 | 唯一约束拒绝重复记录；新版本与任务更新 flush 后模拟失败，两者一起回滚，重新核查不启动且锁释放 |
| 并发 | 两个相同 base_version 的编辑只能成功一个；过期编辑、交付确认、终止、导出遵守任务锁 |
| HTTP 参数与隔离 | 空白字段、非整数/非法基准版本、额外版本字段、超长标题、非法格式、任务/版本不存在、不同任务版本隔离 |
| 导出 | TXT/Markdown 内容逐字节等于已保存审核版本；中文、换行、尾随空格保留；待复核与已交付均可下载；下载不推进状态 |
| 导出拒绝 | 未审核、报告编号或版本不符、稿件 ID 不符、无批准、核查失败、专项阻断、正文篡改、历史缺失、执行锁占用 |
| 重启与兼容 | SQLite 应用重启后历史和导出文件相同；旧快照只归档当前可用版本，操作者记为 unknown |

新增测试：`backend/tests/test_article_history.py`、`backend/tests/test_api_articles.py`。

原 `test_workflow.py` 仅更新记者退回分支的版本期望：原先 v3 只计编辑稿，现在重写稿为 v3、再次编辑为 v4，相关报告继续绑定最终稿。

## 验证边界

- 没有执行真实模型质量评测、真实 Tavily 检索或 MySQL 集成测试。
- 没有实现正式 Vue 前端、DOCX/PDF 格式或持久化工作流 Checkpointer。
- 临时 `/demo` 使用独立内存运行器；本次版本和导出功能接入正式 `/tasks` 接口。
- 不执行对外发布。
