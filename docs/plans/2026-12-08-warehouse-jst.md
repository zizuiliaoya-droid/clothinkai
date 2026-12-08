# Warehouse and Jushuitan Exchange Implementation Plan

**Goal:** 套装每件衣服独立选码，推广批量推仓，仓库用聚水潭原生表格批量建单并导回物流。

**Architecture:** 复用现有租户/权限/发货状态与成本快照；扩展套装部件表达以覆盖同款号不同SKU。聚水潭使用稳定订单号和实际发货明细往返，异常按单返回。金额/付款信息由导出设置明确选择，不猜测真实收款。

**Tech Stack:** FastAPI、SQLAlchemy、Alembic、PostgreSQL18、React/AntD、openpyxl/xlrd及真XLS输出。

## 1. 基线与范围

基线 f11f191，schema083。用户已授权完成后合并并上线。详细简报与只读证据在主仓 .agents/tasks/20261208-warehouse-review/；两条独立工作树并行，root集成，最多两代理，无孙代理。

## 2. 套装部件

检查 product 成员、negotiation/promotion明细及DeliverySelectionFields/GoodsItemsFields。实现可配置部件及SKU范围，保持单件与旧多款套装兼容。同步选码、成本、仓库显示，旧历史快照保留。增加针对同款上下装和旧路径的定向测试；如必要新增084迁移并验证往返。

## 3. 聚水潭文件往返

扩展promotion/shipping_api.py与shipment_export.py，独立服务保存必要的导出映射/租户设置；真实sku_code，固定订单号，一单多SKU。按用户模板输出39列真XLS。实现XLS/XLSX回传解析、逐单核对/幂等、快递公司补选、实际发货确认。多运单/缺成员不静默成功。若需数据库记录使用085接084。

## 4. 批量推送与前端

在推广待推仓列表增加选择与批量动作，复用单笔状态机和permission；返回逐单成功/失败。仓库增加导出参数面板和回传结果入口，金额方式及付款状态要求操作员明确，不默认伪造已收款。显示尚未齐备SKU等原因。

## 5. 验证、评审与上线

每路完成必要回归并独立交叉审阅；root集成后跑对应检查及最终GitHub CI。只在失败/改动时重测相关范围。确认schema、回退边界与依赖wheel；新备份后杭州维护升级，校验运行版本、公开端点及限定只读业务结果。记录客户聚水潭真实试导入是否完成，未做不声称完成。同步1105看板及客户使用说明。
