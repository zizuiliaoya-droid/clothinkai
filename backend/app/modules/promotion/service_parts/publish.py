"""PromotionService：发布 / 取消 / 品牌评论截图（从 service.py 搬出）。"""

from __future__ import annotations

from uuid import UUID, uuid4

from app.core import events as event_bus
from app.core.attachment import check_image_payload
from app.core.exceptions import ValidationError
from app.core.metrics import (
    promotion_state_transitions_total,
)
from app.modules.auth.models import User
from app.modules.flow.line_events import LineEventRepository, LineEventType
from app.modules.flow.matrix import Level, cell_level, require
from app.modules.promotion.enums import (
    PublishStatus,
    RetroStatus,
    SettlementStatus,
    ShipStatus,
)
from app.modules.promotion.events import (
    PromotionPublished,
)
from app.modules.promotion.exceptions import (
    BrandCommentScreenshotRequiredError,
    CancelReasonRequiredError,
    FieldPermissionDenied,
    PromotionNotFoundError,
    StateTransitionConflictError,
)
from app.modules.promotion.schemas import (
    PromotionCancelRequest,
    PromotionPublishRequest,
    PromotionResponse,
)
from app.modules.promotion.service_parts.base import (
    PromotionServiceBase,
    _assert_not_future_publish_date,
    _utcnow,
    log,
)
from app.modules.promotion.state_machines import (
    PublishStatusMachine,
)
from app.modules.urge.enums import UrgeCloseReason

# 取消连带撤回仓库队列时 ship.withdrawn 的 note（流程线 6.3「撤回原因」）
CANCEL_WITHDRAW_NOTE = "推广已取消，已从仓库队列撤回"


class PromotionPublishMixin(PromotionServiceBase):
    """发布 / 取消 / 品牌评论截图。"""

    # ============================================================
    # 状态推进（6 个）
    # ============================================================

    async def publish(
        self,
        promotion_id: UUID,
        payload: PromotionPublishRequest,
        user: User,
    ) -> PromotionResponse:
        """EP05-S07: 发布（= PRD 说的「提交发布审核」）。"""
        promotion = await self._writable_promotion(promotion_id, user)
        if promotion is None:
            raise PromotionNotFoundError(f"推广 {promotion_id} 不存在")

        if payload.account_posts is not None:
            from app.modules.promotion.fulfillment import (
                account_posts,
                fulfillment_summary,
                post_complete,
                update_account_posts,
            )
            from app.modules.promotion.urge_calculator import get_today

            if promotion.account_snapshot is None:
                raise ValidationError("旧单请使用原主账号发布入口")
            actor = await self._flow_actor(user)
            doc = await self._promotion_doc(promotion)
            first_publish = promotion.publish_status == PublishStatus.UNPUBLISHED.value
            if first_publish:
                require(actor, doc, "publish", gates=False)
            elif cell_level(actor, doc, "field", "platform_posts") is not Level.EDIT:
                raise FieldPermissionDenied(fields=["platform_posts"], entity="promotion")
            primary = next(
                (row for row in payload.account_posts if row.account_id == promotion.blogger_id),
                None,
            )
            primary_complete = primary is not None and post_complete(primary, get_today())
            if first_publish and primary_complete and promotion.brand_comment_attachment_id is None:
                raise BrandCommentScreenshotRequiredError("登记主账号发布前必须上传品牌词评论截图")
            await update_account_posts(
                self._session, promotion, payload.account_posts, allow_primary_unpublished=True
            )
            summary = fulfillment_summary(
                promotion.account_snapshot, await account_posts(self._session, promotion)
            )
            await LineEventRepository(self._session).append(
                tenant_id=promotion.tenant_id,
                line_id=promotion.line_id,
                event_type=LineEventType.PROMOTION_UPDATED,
                actor_id=user.id,
                promotion_id=promotion_id,
                note=f"登记账号发布：已完成 {summary.completed}/{summary.total}"
                if summary
                else "登记账号发布",
                payload={"changed_fields": ["platform_posts"]},
            )
            await self._audit.log(
                action="promotion.register_publication",
                resource="promotion",
                resource_id=promotion_id,
                user_id=user.id,
            )
            if not first_publish or not primary_complete:
                await self._session.commit()
                return await self._to_response(promotion, user)
            assert primary is not None
            payload = PromotionPublishRequest(
                publish_url=primary.publish_url, actual_publish_date=primary.actual_publish_date
            )

        assert payload.publish_url is not None and payload.actual_publish_date is not None

        # 业务前置校验（友好错误）。
        # 顺序要紧：状态机先判。已发布的单再点一次发布，该说「状态不对」而不是
        # 「缺截图」—— 后者会让人去补一张根本不需要的图。
        PublishStatusMachine.assert_can_transition(
            from_state=promotion.publish_status,
            to_state=PublishStatus.PUBLISHED.value,
            action="publish",
        )
        require(
            await self._flow_actor(user),
            await self._promotion_doc(promotion),
            "publish",
            gates=False,
        )
        _assert_not_future_publish_date(payload.actual_publish_date)

        # PRD 改动 5：品牌词评论截图在提交发布审核时必传。
        # 后端拦，不只靠前端 —— 和寄拍寄回单号同一个处理方式。
        if promotion.brand_comment_attachment_id is None:
            raise BrandCommentScreenshotRequiredError(
                "提交发布审核前必须上传品牌词评论截图",
                details={"promotion_id": str(promotion_id)},
            )

        # 乐观并发 UPDATE（FB7）
        updated = await self._repo.update_state(
            promotion_id=promotion_id,
            tenant_id=user.tenant_id,
            from_state_field="publish_status",
            from_state_value=PublishStatus.UNPUBLISHED.value,
            to_state_value=PublishStatus.PUBLISHED.value,
            extra_fields={
                "publish_url": payload.publish_url,
                "actual_publish_date": payload.actual_publish_date,
                "retro_status": RetroStatus.PENDING_RETRO.value,
            },
        )
        if updated is None:
            raise StateTransitionConflictError(
                "推广状态已变更或已删除，请刷新后重试",
                details={"promotion_id": str(promotion_id)},
            )

        promotion_state_transitions_total.labels(
            from_state=PublishStatus.UNPUBLISHED.value,
            to_state=PublishStatus.PUBLISHED.value,
            status_field="publish",
        ).inc()

        # 同事务推进 settlement_status: 未核查 → 待核查（FB7 跨状态机校验）
        from app.modules.promotion.fulfillment import sync_primary_post

        await sync_primary_post(self._session, updated)
        settlement_advanced = await self._repo.update_state(
            promotion_id=promotion_id,
            tenant_id=user.tenant_id,
            from_state_field="settlement_status",
            from_state_value=SettlementStatus.NOT_REVIEWED.value,
            to_state_value=SettlementStatus.PENDING_REVIEW.value,
        )
        if settlement_advanced is not None:
            promotion_state_transitions_total.labels(
                from_state=SettlementStatus.NOT_REVIEWED.value,
                to_state=SettlementStatus.PENDING_REVIEW.value,
                status_field="settlement",
            ).inc()

        # 时间线（流程线 6.3）：同事务写 promotion.published，附件 = 品牌词评论截图。
        # 写在审计之前：后面任何一步失败，事件跟着回滚（6.4）
        await LineEventRepository(self._session).append(
            tenant_id=promotion.tenant_id,
            line_id=promotion.line_id,
            event_type=LineEventType.PROMOTION_PUBLISHED,
            actor_id=user.id,
            promotion_id=promotion_id,
            from_state=PublishStatus.UNPUBLISHED.value,
            to_state=PublishStatus.PUBLISHED.value,
            attachment_id=promotion.brand_comment_attachment_id,
            payload={
                "publish_url": payload.publish_url,
                "actual_publish_date": payload.actual_publish_date.isoformat(),
            },
        )

        # 审计
        await self._audit.log(
            action="promotion.publish",
            resource="promotion",
            resource_id=promotion_id,
            after={
                "publish_status": PublishStatus.PUBLISHED.value,
                "publish_url": payload.publish_url,
            },
            user_id=user.id,
        )

        # 通知类事件（无 listener 不抛错）
        published_event = PromotionPublished(
            event_id=uuid4(),
            timestamp=_utcnow(),
            tenant_id=user.tenant_id,
            promotion_id=promotion_id,
            promotion_internal_code=updated.internal_code,
            blogger_id=updated.blogger_id,
            publish_url=payload.publish_url,
            publish_date=payload.actual_publish_date,
            pr_id=user.id,
        )
        try:
            await event_bus.dispatch(published_event, session=self._session)
        except Exception as exc:
            # 通知类事件失败不阻塞主流程；记一条降级 audit
            log.exception("promotion_published_event_dispatch_failed")
            await self._log_event_dispatch_failure(published_event, exc, user, blocking=False)

        # PRD 改动 2：博主确认发布 → 催发任务自动关闭。同事务，不另起一次提交。
        await self._close_urge_task(promotion, user, UrgeCloseReason.PUBLISHED)

        await self._session.commit()
        return await self._to_response(updated, user)

    async def cancel(
        self,
        promotion_id: UUID,
        payload: PromotionCancelRequest,
        user: User,
    ) -> PromotionResponse:
        """EP05-S08: 取消（仅 publish_status='未发布' 允许）."""
        if not payload.cancel_reason:
            raise CancelReasonRequiredError("cancel_reason 必填")

        promotion = await self._writable_promotion(promotion_id, user)
        if promotion is None:
            raise PromotionNotFoundError(f"推广 {promotion_id} 不存在")

        PublishStatusMachine.assert_can_transition(
            from_state=promotion.publish_status,
            to_state=PublishStatus.CANCELLED.value,
            action="cancel",
        )
        require(await self._flow_actor(user), await self._promotion_doc(promotion), "cancel")

        updated = await self._repo.update_state(
            promotion_id=promotion_id,
            tenant_id=user.tenant_id,
            from_state_field="publish_status",
            from_state_value=PublishStatus.UNPUBLISHED.value,
            to_state_value=PublishStatus.CANCELLED.value,
            extra_fields={"cancel_reason": payload.cancel_reason},
        )
        if updated is None:
            raise StateTransitionConflictError(
                "推广状态已变更，请刷新后重试",
                details={"promotion_id": str(promotion_id)},
            )

        promotion_state_transitions_total.labels(
            from_state=PublishStatus.UNPUBLISHED.value,
            to_state=PublishStatus.CANCELLED.value,
            status_field="publish",
        ).inc()

        # 流程线 S7：已推送仓库（待打单）的单同事务退回待发货、离开仓库队列；
        # 没推送的 0 行不报错，已发货的不动（衣服要回来走召回）
        withdrawn = await self._repo.update_state(
            promotion_id=promotion_id,
            tenant_id=user.tenant_id,
            from_state_field="ship_status",
            from_state_value=ShipStatus.PRINTING.value,
            to_state_value=ShipStatus.PENDING.value,
        )
        if withdrawn is not None:
            updated = withdrawn

        # 时间线（流程线 6.3）：promotion.cancelled；待打单被撤回的再记一条 ship.withdrawn（发货组）
        events = LineEventRepository(self._session)
        await events.append(
            tenant_id=promotion.tenant_id,
            line_id=promotion.line_id,
            event_type=LineEventType.PROMOTION_CANCELLED,
            actor_id=user.id,
            promotion_id=promotion_id,
            from_state=PublishStatus.UNPUBLISHED.value,
            to_state=PublishStatus.CANCELLED.value,
            note=payload.cancel_reason,
        )
        if withdrawn is not None:
            await events.append(
                tenant_id=promotion.tenant_id,
                line_id=promotion.line_id,
                event_type=LineEventType.SHIP_WITHDRAWN,
                actor_id=user.id,
                promotion_id=promotion_id,
                from_state=ShipStatus.PRINTING.value,
                to_state=ShipStatus.PENDING.value,
                note=CANCEL_WITHDRAW_NOTE,
                payload={"by_cancel": True},
            )

        cancel_after: dict[str, str] = {"publish_status": PublishStatus.CANCELLED.value}
        if withdrawn is not None:
            cancel_after["ship_status"] = ShipStatus.PENDING.value
        await self._audit.log(
            action="promotion.cancel",
            resource="promotion",
            resource_id=promotion_id,
            after=cancel_after,
            user_id=user.id,
        )

        # 单据取消了就别再催了
        await self._close_urge_task(promotion, user, UrgeCloseReason.CANCELLED)

        await self._session.commit()
        return await self._to_response(updated, user)

    async def upload_brand_comment(
        self,
        promotion_id: UUID,
        *,
        filename: str | None,
        mime_type: str | None,
        data: bytes,
        user: User,
    ) -> PromotionResponse:
        """上传品牌词评论截图（PRD 改动 5，提交发布审核的前提）。

        按发布信息矩阵判权：发布前可补，推广驳回待重提时可换图；
        其余阶段保留原只读和完结锁。没有截图不能提交发布审核。

        后端代传 + 失败补偿删除 R2 对象，骨架与收款码、7 天数据截图一致。
        """
        from fastapi.concurrency import run_in_threadpool

        promotion = await self._writable_promotion(promotion_id, user)
        if (
            cell_level(
                await self._flow_actor(user),
                await self._promotion_doc(promotion),
                "field",
                "publish_info",
            )
            is not Level.EDIT
        ):
            raise FieldPermissionDenied(fields=["brand_comment_attachment_id"], entity="promotion")
        if promotion is None:
            raise PromotionNotFoundError(f"推广 {promotion_id} 不存在")

        problem = check_image_payload(
            data=data,
            mime_type=mime_type,
            filename=filename,
            max_bytes=10 * 1024 * 1024,
            label="品牌词评论截图",
        )
        if problem is not None:
            raise BrandCommentScreenshotRequiredError(problem)

        attachment_id: UUID | None = None
        attachment_key: str | None = None
        try:
            attachment, _ = await self._attachment_service.create_upload_record(
                session=self._session,
                tenant_id=user.tenant_id,
                created_by=user.id,
                bucket="private",
                purpose="brand_comment_screenshot",
                filename=filename,
                mime_type=str(mime_type),
                size_bytes=len(data),
            )
            attachment_id = attachment.id
            attachment_key = attachment.r2_key
            await run_in_threadpool(
                self._attachment_service.upload_bytes,
                data,
                bucket="private",
                key=attachment_key,
                content_type=str(mime_type),
            )
            await self._attachment_service.mark_uploaded(
                session=self._session,
                attachment_id=attachment_id,
                tenant_id=user.tenant_id,
            )
            old_id = promotion.brand_comment_attachment_id
            promotion.brand_comment_attachment_id = attachment_id
            # 时间线（流程线 6.3）：每次上传一条带附件的事件，重传后旧图仍挂在时间线上
            await LineEventRepository(self._session).append(
                tenant_id=promotion.tenant_id,
                line_id=promotion.line_id,
                event_type=LineEventType.PROMOTION_BRAND_COMMENT_UPLOADED,
                actor_id=user.id,
                promotion_id=promotion.id,
                attachment_id=attachment_id,
            )
            await self._audit.log(
                action="promotion.brand_comment.bind",
                resource="promotion",
                resource_id=promotion.id,
                before={"attachment_changed": old_id is not None},
                after={"attachment_changed": True},
                user_id=user.id,
            )
            await self._session.commit()
        except Exception:
            await self._session.rollback()
            if attachment_key is not None:
                try:
                    await run_in_threadpool(
                        self._attachment_service.delete, "private", attachment_key
                    )
                except Exception:
                    log.warning(
                        "promotion_brand_comment_compensation_delete_failed",
                        extra={"attachment_id": str(attachment_id)},
                    )
            raise

        return await self._to_response(promotion, user)
