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

## Windows 本地测试目录权限修复（2026-12-19）

用户终端出现 `196 passed, 21 errors`，错误均为默认 `pytest-of-gaogao` 临时目录访问被拒绝（`WinError 5`）。普通终端与自动运行环境可能继承相同的 USERNAME，但实际 Windows 登录账户不同；pytest 在 Python 3.13 下创建的私有临时目录会导致两个账户互相无法访问。

测试配置改为依据实际系统登录账户，在 `backend/.pytest_runtime/user-登录名/` 下分别保存临时数据库与缓存。共用父目录继承工作区权限，各账户只管理自己的测试文件；显式指定的 `--basetemp` 仍有效。未修改系统临时目录权限，也未修改业务逻辑。

在 backend 目录使用原命令 `.\.venv\Scripts\python.exe -m pytest -q` 重新验证：**217 passed in 8.12s**，无错误、无警告。普通用户终端仍应使用同一命令复验。

## 后端根地址入口修复（2026-12-19）

新增 `/` 到 `/docs` 的 307 跳转，使直接访问 `http://127.0.0.1:8000/` 即可进入接口页面。新增接口测试验证跳转及最终 Swagger 页面；全量结果为 **218 passed in 8.37s**。启动本地服务后另行验证实际 HTTP 路径：`/` 返回 307，跳转到 `/docs` 后返回 200，页面包含 Swagger UI。

README 同步为 PowerShell 与项目虚拟环境的启动命令，说明外层工作区与 Newsroom 仓库目录的区别；创建 `.env` 前先检查文件是否存在，保留已有配置，并明确模拟测试无需 API 密钥。
