# 补齐选款与多账号发布 Implementation Plan

**Goal:** PR 在审批后一次补齐各份合作的商品/SKU并生成独立推广；多账号在同一入口登记发文，明确显示缺项并按既有规则结款。

**Architecture:** 保留一谈款一合作一推广，复用批量谈款及现有商品成员/SKU和账号发布表。保存准备资料允许未齐，确认生成必须完整；未审批新增份数走现有谈款审批。平台标签去重不合并账号，部分发布根据现有 fulfillment 派生展示，发布写入同事务。

**Tech Stack:** FastAPI / SQLAlchemy / PostgreSQL，React / Ant Design / TanStack Query，pytest / Vitest。

## Authorization and scope

用户已批准按《补齐选款与多账号发布_四项问题方案_20261203.md》执行并上线；包含 PR 创建、合并和杭州生产部署，不重复申请。本批基线 main 1bd0aad / schema080。原用户工作区脏文件保留，旧 Zeabur 不操作。最多根代理和一个子代理同时工作。

## Task 1 — Root: 选款和颜色尺码

Files: backend/app/modules/negotiation/{schemas,service,flow_matrix}.py; frontend/src/features/negotiation/types.ts; components/{DeliverySelectionFields,BulkDeliveryPicker,NegotiationReceiverModal,BulkActionModal,BulkCreateModal}.tsx.

- 保存收货资料可以同时保存已审批商品的 SKU；未选款单按本次选择创建成员明细，已选款单只允许补本商品颜色尺码，不偷偷换商品、费用或账号。
- 最终确认核对全部成员 SKU，按实际所选 SKU 复制到推广和发货；保留待选款/缺码的明确错误。
- 补选和已选两类均展示颜色尺码，移除 PR 千牛 ID 选择；唯一销售归集自动带入，多链接明确使用商品配置，不按列表顺序选择。
- 批量确认入口包含各份选择/SKU和共用收货信息；通过已有批量接口逐份准确报告成功/失败，重复提交不重复建推广。
- 新建/追加多份合作沿用现有 BulkCreateModal、每份金额、批量审批；已批部分不重审。
- 商品绑定链接弹窗配置默认销售归集，沿用 ops.platform_link 写权限。081 在 goods_main 新增可空默认链接引用，不回填或修改历史谈款、推广和报表归属。

## Task 2 — Agent: 多账号发文和结款提示

Files: promotion service_parts/base,publish,review; schemas; fulfillment; frontend PromotionListPage, PublishModal, AccountPostsEditor, stage helpers, flow errors.

- 平台标签只展示唯一平台，可展示账号数，同平台多账号依旧分别保存。
- 统一发布弹窗先取详情，按 account_id 填链接和日期，正确保留已填内容；允许保存部分发布，主/附完整发布同事务，不把部分成功报成整单成功。
- 列表和操作前显示完成数、具体待补账号以及补齐入口；部分发布不误标整单待审核。保留现有截图要求、财务门禁和独立寄回运费逻辑。

## Task 3 — Root integration

重点验证未选/已选补码、两个独立商品与套装成本、已批费用和份数不扩张、防重复确认；单平台/双平台/同平台多账号、部分保存→全部补齐→主管审核、存量缺小红书单；租户和 PR 归属。

按改动运行相关后端测试、前端测试与类型/build/lint，完成一次增量交叉评审。创建 PR 后跟随最新提交五项 CI；真实 PostgreSQL/迁移并发测试使用已有 CI。必要失败修复后只重跑受影响本地检查，最终候选重新完整 CI。

## Task 4 — Release

复用上一批实际发布流程：匹配 CI 候选与合并代码、生产只读核对、构建制品、新备份、短暂维护、必要迁移、新应用与后台任务、GET 验收、恢复入口、公网 HTTPS 验证、更新1105看板。无业务测试数据写入，生产单不伪造发布链接。
