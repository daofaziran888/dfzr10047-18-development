"""送达资格回执领域服务：按碰撞类型区分结构相似与内容已收，产出可派发资格回执数据集。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

STRUCT_SIMILAR = "结构相似"
CONTENT_RECEIVED = "内容已收"
NO_COLLISION = "无碰撞"

ELIGIBLE = "可派发"
NEEDS_REVIEW = "需人工核对"
BLOCKED = "不可派发"


class DeliverEligibilityService(BaseModuleService):
    MODULE = "deliver_eligibility"
    ENTITY = "送达资格回执"
    OPERATION_TERM = "出具"
    LIST_FIELDS = ["回执编号", "关联批次", "指纹编号", "目标位置", "碰撞类型",
                   "资格结论", "阻断依据", "领取单编号", "出具时间"]
    REQUIRED_FIELDS = ["回执编号", "关联批次", "指纹编号"]
    STATUS_ORDER = ["待派发", "已派发", "已核销", "已阻断", "已交付"]
    ACTION_RULES = {
        "派发": "已派发", "核销": "已核销",
        "登记阻断": "已阻断", "确认交付": "已交付",
    }
    NEGATIVE_ACTIONS = ["登记阻断"]

    # 回执一旦核销或阻断，后补证据只能追加说明，不能改写原有资格来由
    TERMINAL = ("已核销", "已阻断", "已交付")

    def _find(self, receipt_no: str) -> dict[str, Any] | None:
        for row in store.rows(self.MODULE):
            if row.get("回执编号") == receipt_no:
                return row
        return None

    @staticmethod
    def _append_note(row: dict[str, Any], note: dict[str, Any]) -> None:
        row.setdefault("回执说明", []).append(dict(note))

    @classmethod
    def qualification_for(cls, collision_type: str) -> str:
        """碰撞类型 → 资格结论：结构相似只列疑似，内容已收才阻断。"""
        if collision_type == CONTENT_RECEIVED:
            return BLOCKED
        if collision_type == STRUCT_SIMILAR:
            return NEEDS_REVIEW
        return ELIGIBLE

    def _blocked_basis(self, intake_batch: str, target_path: str) -> str:
        """内容已收时定位目标原有收件，作为阻断依据。"""
        from app.services import SERVICES
        dup = SERVICES["dup_fingerprint"]
        for row in dup.rows_of_batch(intake_batch):
            content = str(row.get("迟到内容指纹") or row.get("内容指纹") or "")
            existing = dup._delivered_content_at(target_path, content)
            if existing is not None:
                return (
                    f"内容指纹 {content} 已由 {existing.get('投递记录编号')} "
                    f"送达 {target_path}"
                )
        return f"批次 {intake_batch} 内容指纹已被目标 {target_path} 收过"

    def issue_receipt(self, intake_batch: str, target_path: str,
                      claim_no: str = "", issue_time: str = "",
                      fingerprint_no: str = "") -> tuple[bool, str, dict[str, Any] | None]:
        """为批次出具送达资格回执；同一批次已有未终结回执时复用。"""
        from app.services import SERVICES
        dup = SERVICES["dup_fingerprint"]
        rows = dup.rows_of_batch(intake_batch)
        if not rows:
            return False, f"批次 {intake_batch} 没有指纹记录，不能出具资格回执", None
        if fingerprint_no:
            rows = [r for r in rows if str(r.get("指纹编号")) == fingerprint_no] or rows
        primary = rows[0]
        collision = dup.collision_of_batch(intake_batch)
        qualification = self.qualification_for(collision)

        existing = next(
            (r for r in store.rows(self.MODULE)
             if str(r.get("关联批次")) == intake_batch
             and r.get("status") not in self.TERMINAL),
            None)
        if existing is not None and existing.get("status") != "已阻断":
            if claim_no:
                existing["领取单编号"] = claim_no
            return True, f"批次 {intake_batch} 复用资格回执 {existing.get('回执编号')}", dict(existing)

        records = store.rows(self.MODULE)
        receipt_no = f"DE-{batch_serial(intake_batch)}-{len(records) + 1:02d}"
        basis = self._blocked_basis(intake_batch, target_path) if collision == CONTENT_RECEIVED else ""
        receipt = {
            "id": max((int(r.get("id", 0)) for r in records), default=0) + 1,
            "status": "已阻断" if collision == CONTENT_RECEIVED else "待派发",
            "pending": collision != CONTENT_RECEIVED,
            "abnormal": collision == CONTENT_RECEIVED,
            "回执编号": receipt_no,
            "关联批次": intake_batch,
            "指纹编号": primary.get("指纹编号", ""),
            "目标位置": target_path,
            "碰撞类型": collision,
            "资格结论": qualification,
            "阻断依据": basis,
            "内容指纹": primary.get("迟到内容指纹") or primary.get("内容指纹", ""),
            "领取单编号": claim_no,
            "出具时间": issue_time,
        }
        records.append(receipt)
        return True, (
            f"批次 {intake_batch} 已出具资格回执 {receipt_no}："
            f"{collision} / {qualification}"
            + (f"，阻断依据：{basis}" if basis else "")
        ), dict(receipt)

    def mark_dispatched(self, receipt_no: str, claim_no: str) -> tuple[bool, str]:
        """把待派发回执登记为已派发，并挂上领取单。"""
        receipt = self._find(receipt_no)
        if receipt is None:
            return False, f"资格回执 {receipt_no} 不存在"
        if receipt.get("status") == "已阻断" or receipt.get("资格结论") == BLOCKED:
            return False, f"回执 {receipt_no} 资格结论为不可派发，不能派发"
        receipt["status"] = "已派发"
        receipt["pending"] = True
        receipt["领取单编号"] = claim_no
        return True, f"回执 {receipt_no} 已派发给领取单 {claim_no}"

    def mark_blocked(self, receipt_no: str, basis: str = "") -> tuple[bool, str]:
        """登记阻断：保留原资格结论与阻断依据，供结果投递核对。"""
        receipt = self._find(receipt_no)
        if receipt is None:
            return False, f"资格回执 {receipt_no} 不存在"
        if receipt.get("status") == "已交付":
            return False, f"回执 {receipt_no} 已交付，不能回退为阻断"
        if basis and not receipt.get("阻断依据"):
            receipt["阻断依据"] = basis
        self._append_note(receipt, {"类型": "登记阻断", "依据": basis})
        receipt["status"] = "已阻断"
        receipt["碰撞类型"] = CONTENT_RECEIVED
        receipt["资格结论"] = BLOCKED
        receipt["pending"] = False
        receipt["abnormal"] = True
        return True, f"回执 {receipt_no} 已登记阻断：{receipt.get('阻断依据')}"

    def mark_delivered(self, receipt_no: str) -> tuple[bool, str]:
        """确认交付：回执终结为已交付，交付凭据保留可查。"""
        receipt = self._find(receipt_no)
        if receipt is None:
            return False, f"资格回执 {receipt_no} 不存在"
        receipt["status"] = "已交付"
        receipt["pending"] = False
        receipt["abnormal"] = False
        return True, f"回执 {receipt_no} 已确认交付"

    def mark_written_off(self, receipt_no: str, reason: str = "") -> tuple[bool, str]:
        """核销回执：与目标原有收件对账后核销，说明只追加不覆盖。"""
        receipt = self._find(receipt_no)
        if receipt is None:
            return False, f"资格回执 {receipt_no} 不存在"
        self._append_note(receipt, {"类型": "核销", "原因": reason})
        receipt["status"] = "已核销"
        receipt["pending"] = False
        receipt["abnormal"] = True
        receipt["核销时间"] = reason
        return True, f"回执 {receipt_no} 已核销：{reason}"

    def receipts_for_consumption(self) -> list[dict[str, Any]]:
        """列出结果投递页要消费的回执：待派发、已派发与已阻断都可见。"""
        return [
            dict(row) for row in store.rows(self.MODULE)
            if row.get("status") in ("待派发", "已派发", "已阻断")
        ]

    def receipt_of_claim(self, claim_no: str) -> dict[str, Any] | None:
        return next(
            (r for r in store.rows(self.MODULE)
             if str(r.get("领取单编号")) == claim_no),
            None,
        )


def batch_serial(intake_batch: str) -> str:
    """从批次编号里取尾段，避免回执编号过长。"""
    digits = "".join(ch for ch in str(intake_batch) if ch.isdigit())
    return digits[-6:] or str(intake_batch)[-6:]
