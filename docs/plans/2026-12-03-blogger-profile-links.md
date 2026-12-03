# 博主主页与合作资料 Implementation Plan

**Goal:** 按已批准四项方案补齐具体账号主页、抖音后台链接、推广资料入口和复盘发文链接，并通过必要验证后发布杭州。
**Architecture:** 沿用 Blogger 每平台账号、AccountSnapshot 原约定和现有资料卡；新增可空后台链接字段，在现有复盘记录保存确认时链接 JSON。列表保留账号身份，展开后读取实时主页，历史复盘显示快照或明确的当前链接回退。
**Tech Stack:** FastAPI / SQLAlchemy / Alembic / PostgreSQL，React / TypeScript / Ant Design / Vitest。

## 授权与范围
用户已明确“可以按照这个方案开发，完成后可以上线”；包含本批合并、备份、数据库新增可空列和杭州部署。旧 Zeabur 不操作。保留原账号、业务数据和选择/发货/成本/结款规则。
独立 worktree `.worktrees/1203-blogger-profile`，base `ada27d9`。root 负责后端/集成/发布，另一代理负责 frontend；最多两路，最终一次独立增量评审。计划已获用户方案批准，直接执行。

## 1. 后台链接与账号主页
Files: backend/app/modules/blogger/{models,schemas,service,domain,account_schemas,account_service}.py；backend/app/modules/importer/{adapters/blogger,conflict_appliers,templates}.py；backend/alembic/versions/080_blogger_profile_links.py。
- `douyin_creator_url: str | None` 可空，沿用 URL 校验；非抖音不得写入非空值，平台变更时清理不适用值，旧数据不强制补填。
- create/update/get、审计、手工导入与模板同步。旧模板无新列仍可导入。
- AccountOption 增加 homepage_url/douyin_creator_url；不修改报价/AccountSnapshot 格式。
- 测试 URL 合法/非法/空值、平台限制、补录、旧导入兼容、租户边界与迁移往返。

## 2. 复盘当时链接
Files: backend/app/modules/promotion/{schemas,models,repository,retrospective_links}.py；service_parts/retro.py。
- 新确认复盘在原记录的 publish_links_snapshot 保存当时主、附发布链接，按具体账号保留；不新增版本表。
- 现有 line_event 载荷上限 8KB，多账号完整链接可能超过，因此本实现直接使用现有复盘记录的可空 JSONB 列，与后台主页同次迁移，避免新增长度门槛影响保存。
- NULL 旧记录读原推广当前链接并标记 current；无地址标 missing。新记录空数组保持无链接，不冒充后来补录的链接为当时记录。
- 输出 publish_links 与 publish_links_source，保持现有租户共享资料范围及推广详情本人范围。
- 测试两个平台/同平台不同账号、确认后修改链接、旧记录回退、无链接、不同租户。

## 3. 前端入口与展示
Files: frontend/src/pages/{BloggerListPage,PromotionListPage}.tsx；features/blogger/{types,accounts,AddCooperationAccount}；features/negotiation/components/{AccountSelection,NegotiationSummary}；components/BloggerHoverCard；features/promotion/components/PromotionDetailPanel；相关 tests。
- 公开/后台链接分开录入，抖音后台字段可选；新建/编辑/快捷建档/导入列名一致。
- 合作按 snapshot.accounts 展示；无快照只展示原 blogger。补录主页读取当前档案，不使旧单跟随同人关联变化。
- 展开资料卡才加载各账号主页，复用 queryKey；表单用 AccountOption 字段。
- 博主为推广关键常驻列，只纠正该列的旧 hidden 设置；显式资料按钮可点击。
- 谈款卡片隐藏点赞与单赞成本，其他页面和指标口径不改；复盘按账号显示发文链接和旧记录标识。
- Vitest 覆盖上述交互与旧列偏好；tsc/build。

## 4. 集成、CI和一次评审
运行受影响后端实库/导入/URL测试、前端相关用例、Ruff/mypy与类型构建；修复真实失败后合并为一个产品 PR。
在推送前检查新增模型字段的精确响应/全列工厂测试，避免只改生产代码漏更契约。独立评审不重复全量审查。
最终以最新提交的五项 GitHub CI 为准；不复用其他提交的通过记录，不重复已通过的定点测试。

## 5. 发布与看板
发布前核对 ada27d9/schema079 基线，生成可审阅升级说明与绑定实际提交的制品。复用既有官方 Workbench CLI、备份、维护和分步发布流程；本批仅079→080新列，无历史业务数据修正。
新备份、迁移、API/Web/worker/beat、九项调度、GET验收、恢复访问、HTTPS实际资源验收。回写发布证据和看板，确认 remote released/100%。不新增客户业务测试记录。

## 交付条件
四项功能及兼容性验证通过；最新CI和独评完成；杭州实际运行新版本；看板准确显示已上线；用户原工作区修改保留。

