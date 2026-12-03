# 未选款与独立合作 Implementation Plan

> 执行方式：当前会话两路协作，按本计划实施并交叉复核。

**Goal:** 支持博主未选款时审核，独立合作逐份定价，谈款内自助选择真实多平台账号。

**Architecture:** 沿用一条谈款对应一条推广、一条推广对应一份结款。一次合作可选一个单品或预先绑定的套装；同一博主的多个独立合作复用批量谈款，每行独立审批、发文、结款。未选款单先完成审批，补真实商品后确认收货生成推广，规格仍在推仓前补齐。

**Tech Stack:** FastAPI / SQLAlchemy / PostgreSQL / React / Ant Design。

## 已确认业务规则

- 用户2026-12-03确认：每个独立合作分别定价，审批时确认份数和各自费用。
- 一行即一份独立合作；不把总价复制到各行，不自动按款式数拆钱。套装是一份合作。
- 未选款是单据选款状态，不能建立虚拟商品。审批数量通过批量明细行数表达。
- 双平台是同一合作的多账号发布约定；所有约定账号发布完成后才结该份合作的款。
- 两个独立款分别生成推广，发布链接、费用、结款互相独立。既有单不自动拆分或改款。
- 本批开发/验证与草稿PR继续；合并和生产升级按原用户规则另行确认，本次不沿用PR79生产批准。

## Task 1：未选款审批与后补商品

Files: `backend/app/modules/negotiation/{models,schemas,repository,service,api,flow_doc,flow_matrix}.py`；新迁移`078_negotiation_pending_selection.py`。

新增selection_pending标记，默认false；只有显式选择“博主未选款”才允许无style提交，服务费及发布约定仍必需。调整提交完整性约束，不将promotion.style_id放宽。新增补选款端点，仅待补发货信息阶段，本人/代录主管可补；不修改审批费用、账号或审阅记录。补商品后按原confirm_receiver创建推广。

Test: 新增`backend/tests/integration/test_negotiation_pending_selection.py`，验证两级审批、补款后生成推广、规格推仓卡点、越权/改金额/重复补款拒绝、套装多成员及迁移往返边界。必要既有谈款回归及矩阵测试。

## Task 2：谈款及批量录入

Files: `frontend/src/features/negotiation/{types,api,negotiationForm,bulkHelpers,negotiationList}.ts`及Form/Receiver/BulkCreate组件。

显式“博主未选款”选择；待选款可在审批通过后的发货信息界面补商品。批量界面提供按份添加未选款合作，每行直填独立费用，展示份数及各自费用（受原字段权限约束）。选择套装时按既有成员关系作为一行。已知独立款各一行。

Test: 前端选择状态/请求体、批量独立金额、后补商品确认链路；TypeScript与build。

## Task 3：真实账号就地关联

Files: blogger/account_*后端及AccountSelection/AccountGroupModal和新增快捷账号组件。

新增只追加账号的窄接口。PR仅可关联本人已认领账号，目标组其他成员也须归本人；不开放组重命名、删除成员或全局报价权限。平台+账号ID+昵称创建真实档案，主页可选；复用新建认领规则。关联成功选入当前合作，禁选明确原因。

Test: 本人成功、他人/跨租户/混合组拒绝、重复调用及前端自动选入；不创建假昵称账号。

## Task 4：必要验证与交叉复核

两个开发范围互相审阅，优先直接覆盖审批资金与租户/PR归属。使用本机隔离数据库，迁移078后跑相关真实库回归，再运行已有完整CI。禁止为通过测试放宽业务权限。

## Task 5：交付

逐项提交、推送草稿PR，跟完精确候选CI，更新1105看板。准备包含078的升级/回退说明，成功验证后再申请这批合并与生产升级。
