"""结果投递领域服务：将通过契约的输出结果送达目标位置并记录投递回执，产出投递记录数据集。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class ResultDeliverService(BaseModuleService):
    MODULE = "result_deliver"
    ENTITY = "投递记录"
    OPERATION_TERM = "导出"
    LIST_FIELDS = ["投递记录编号", "关联契约", "目标位置", "投递行数", "投递格式", "重试次数", "投递结论", "投递时间"]
    REQUIRED_FIELDS = ["投递记录编号", "关联契约", "目标位置"]
    STATUS_ORDER = ["待投递", "投递中", "已送达", "部分送达"]
    ACTION_RULES = {"启动投递": "投递中", "确认送达": "已送达", "登记部分送达": "部分送达"}
    NEGATIVE_ACTIONS = ["登记部分送达"]

    MAX_RETRIES = 3

    def _find(self, deliver_no: str) -> dict[str, Any] | None:
        for row in store.rows(self.MODULE):
            if row.get("投递记录编号") == deliver_no:
                return row
        return None

    def precheck_before_deliver(self, contract_no: str, intake_batch: str) -> tuple[bool, str]:
        """投递前置校验：契约必须已通过，且指纹未判定重复。"""
        contract = next(
            (r for r in store.rows("output_contract") if r.get("契约编号") == contract_no),
            None)
        if contract is None:
            return False, f"契约 {contract_no} 不存在，不得创建投递记录"
        if contract.get("status") != "已通过":
            return False, (
                f"契约 {contract_no} 状态为 {contract.get('status')}，"
                f"未通过契约的批次不得投递"
            )

        for fp in store.rows("dup_fingerprint"):
            if fp.get("关联批次") != intake_batch:
                continue
            disposition = fp.get("去重处置")
            late = str(fp.get("迟到内容指纹") or "")
            if disposition == "阻断投递" or fp.get("核销状态") == "已核销":
                if late:
                    basis = str(fp.get("核销依据") or fp.get("命中重复批次") or "")
                    return False, (
                        f"批次 {intake_batch} 迟到内容指纹 {late} 已被目标收过"
                        f"（原有收件依据 {basis}），内容已收不重复送达"
                    )
                return False, (
                    f"批次 {intake_batch} 命中内容重复指纹"
                    f"（重复批次 {fp.get('命中重复批次')}），不再触发投递"
                )
            # 结构相同只列疑似：已有领取单时按派发结论收口，未领办才停在这里等人工。
            if disposition == "待人工确认":
                claim = next(
                    (c for c in store.rows("delivery_claim")
                     if str(c.get("关联批次")) == intake_batch),
                    None)
                if claim is None:
                    return False, (
                        f"批次 {intake_batch} 结构指纹碰撞待人工确认，暂不投递"
                    )
                if claim.get("status") == "出件前被拦" or claim.get("写入申请状态") == "从未发起":
                    return False, (
                        f"批次 {intake_batch} 结构指纹碰撞待人工确认，"
                        f"领取单 {claim.get('领取单编号')} 尚未派发，不触发投递"
                    )
        return True, f"批次 {intake_batch} 允许投递"

    def create_deliver_record(self, deliver_no: str, contract_no: str,
                             target_path: str, row_count: int,
                             output_format: str) -> tuple[bool, str, dict[str, Any] | None]:
        """创建投递记录：同一目标位置已有已送达记录时拒绝覆盖。"""
        rows = store.rows(self.MODULE)
        if any(r.get("投递记录编号") == deliver_no for r in rows):
            return False, f"投递记录 {deliver_no} 已存在，不得重复创建", None

        delivered_same_target = [
            r for r in rows
            if r.get("目标位置") == target_path and r.get("status") == "已送达"
        ]
        if delivered_same_target:
            return False, (
                f"目标位置 {target_path} 已有已送达记录 "
                f"{[r.get('投递记录编号') for r in delivered_same_target]}，"
                f"已确认投递不得被覆盖"
            ), None

        entry_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        entry = {
            "id": entry_id, "status": "待投递", "pending": True, "abnormal": False,
            "投递记录编号": deliver_no, "关联契约": contract_no,
            "目标位置": target_path, "投递行数": str(row_count),
            "投递格式": output_format, "重试次数": "0",
            "投递结论": "", "投递时间": "",
        }
        rows.append(entry)
        return True, f"投递记录 {deliver_no} 已创建（{row_count} 行 → {target_path}）", dict(entry)

    def confirm_delivered(self, deliver_no: str, deliver_time: str) -> tuple[bool, str]:
        """确认送达：已送达记录不可再次改写，保证投递回执不可覆盖。"""
        record = self._find(deliver_no)
        if record is None:
            return False, f"投递记录 {deliver_no} 不存在"
        if record.get("status") == "已送达":
            return False, (
                f"投递记录 {deliver_no} 已确认送达，投递结论不得被覆盖"
            )
        record["status"] = "已送达"
        record["pending"] = False
        record["abnormal"] = False
        record["投递结论"] = f"成功送达 {record.get('投递行数')} 行"
        record["投递时间"] = deliver_time
        return True, f"投递记录 {deliver_no} 已确认送达"

    def partial_deliver(self, deliver_no: str, delivered_rows: int,
                        deliver_time: str) -> tuple[bool, str]:
        """登记部分送达：只补投缺失部分，已送达记录不得回退为部分送达。"""
        record = self._find(deliver_no)
        if record is None:
            return False, f"投递记录 {deliver_no} 不存在"
        if record.get("status") == "已送达":
            return False, (
                f"投递记录 {deliver_no} 已确认送达，不能回退为部分送达"
            )

        total_text = str(record.get("投递行数") or "0")
        total = int(total_text) if total_text.isdigit() else 0
        if delivered_rows >= total:
            return self.confirm_delivered(deliver_no, deliver_time)
        if delivered_rows <= 0:
            return False, f"投递记录 {deliver_no} 送达行数为 0，应登记投递失败而非部分送达"

        missing = total - delivered_rows
        record["status"] = "部分送达"
        record["pending"] = True
        record["abnormal"] = True
        record["已送达行数"] = str(delivered_rows)
        record["缺失行数"] = str(missing)
        record["投递结论"] = f"部分送达 {delivered_rows}/{total} 行，缺失 {missing} 行待补投"
        record["投递时间"] = deliver_time
        return True, f"投递记录 {deliver_no} 部分送达，缺失 {missing} 行"

    def retry_missing(self, deliver_no: str, still_missing: int,
                      retry_time: str) -> tuple[bool, str]:
        """重试补投缺失部分：超过重试上限后停止重试并保留缺口结论。"""
        record = self._find(deliver_no)
        if record is None:
            return False, f"投递记录 {deliver_no} 不存在"
        if record.get("status") == "已送达":
            return False, f"投递记录 {deliver_no} 已送达，无需重试"

        retries_text = str(record.get("重试次数") or "0")
        retries = int(retries_text) if retries_text.isdigit() else 0
        if retries >= self.MAX_RETRIES:
            record["投递结论"] = (
                f"重试 {retries} 次仍缺失 {still_missing} 行，已达重试上限 "
                f"{self.MAX_RETRIES}，停止重试"
            )
            record["pending"] = True
            record["abnormal"] = True
            return False, record["投递结论"]

        record["重试次数"] = str(retries + 1)
        if still_missing <= 0:
            total = str(record.get("投递行数") or "0")
            record["status"] = "已送达"
            record["pending"] = False
            record["abnormal"] = False
            record["已送达行数"] = total
            record["缺失行数"] = "0"
            record["投递结论"] = f"第 {retries + 1} 次重试补投成功，全部 {total} 行已送达"
            record["投递时间"] = retry_time
            return True, record["投递结论"]

        record["缺失行数"] = str(still_missing)
        record["投递结论"] = f"第 {retries + 1} 次重试后仍缺失 {still_missing} 行"
        record["投递时间"] = retry_time
        return True, record["投递结论"]

    def delivered_rows_by_target(self) -> dict[str, int]:
        """按目标位置汇总已送达行数，供下游可见性核对。"""
        totals: dict[str, int] = {}
        for row in store.rows(self.MODULE):
            if row.get("status") != "已送达":
                continue
            path = str(row.get("目标位置") or "")
            text = str(row.get("投递行数") or "0")
            totals[path] = totals.get(path, 0) + (int(text) if text.isdigit() else 0)
        return totals

    # ------------------------------------------------------------------
    # 领取单派发：写入申请幂等、目标答复与可送达清单消费
    # ------------------------------------------------------------------
    def claim_writes(self, claim_no: str) -> list[dict[str, Any]]:
        """领取单已发起的写入记录，供接手时分清已发起与从未发起。"""
        return [
            row for row in store.rows(self.MODULE)
            if str(row.get("关联领取单")) == claim_no
        ]

    def open_claim_write(self, claim_no: str, intake_batch: str, target_path: str,
                         row_count: int, output_format: str,
                         content_fingerprint: str = "",
                         write_time: str = "") -> tuple[str, dict[str, Any]]:
        """为领取单发起一次目标写入申请。

        幂等：同一领取单重复提交复用原写入；同一批次同一内容已在目标发起过写入时，
        不再生成第二条写入记录，保证“相同内容重复提交只记一次目标写入”。
        """
        rows = store.rows(self.MODULE)
        existing = self.claim_writes(claim_no)
        if existing:
            return str(existing[0].get("投递记录编号")), dict(existing[0])

        same_content = next(
            (row for row in rows
             if str(row.get("关联批次")) == intake_batch
             and content_fingerprint
             and str(row.get("内容指纹") or "") == content_fingerprint
             and str(row.get("目标位置")) == target_path),
            None)
        if same_content is not None:
            return str(same_content.get("投递记录编号")), dict(same_content)

        deliver_no = f"RD-CLAIM-{claim_no}"
        entry = {
            "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
            "status": "投递中", "pending": True, "abnormal": False,
            "投递记录编号": deliver_no,
            "关联契约": "",
            "目标位置": target_path,
            "投递行数": str(row_count),
            "投递格式": output_format,
            "重试次数": "0",
            "投递结论": "写入申请已发起，等待目标最终确认",
            "投递时间": "",
            "关联领取单": claim_no,
            "关联批次": intake_batch,
            "内容指纹": content_fingerprint,
            "写入申请时间": write_time,
            "目标答复": "",
        }
        rows.append(entry)
        return deliver_no, dict(entry)

    def confirm_claim_write(self, claim_no: str, confirm_time: str) -> tuple[str, dict[str, Any] | None]:
        """目标接受写入：把该领取单的写入记录确认为已送达。"""
        writes = self.claim_writes(claim_no)
        if not writes:
            return "", None
        record = writes[0]
        if record.get("status") != "已送达":
            record["status"] = "已送达"
            record["pending"] = False
            record["abnormal"] = False
            record["目标答复"] = "接受"
            record["投递结论"] = f"目标确认收件 {record.get('投递行数')} 行"
            record["投递时间"] = confirm_time
        return str(record.get("投递记录编号")), dict(record)

    def reject_claim_write(self, claim_no: str, reject_time: str,
                           detail: str = "") -> tuple[str, dict[str, Any] | None]:
        """目标拒绝已发起的申请：保留这一次写入事实，不伪造成功。"""
        writes = self.claim_writes(claim_no)
        if not writes:
            return "", None
        record = writes[0]
        record["status"] = "已拒绝"
        record["pending"] = False
        record["abnormal"] = True
        record["目标答复"] = "拒绝"
        record["投递结论"] = (
            f"目标拒绝已发起的申请：{detail or '目标未写入任何行'}"
        )
        record["投递时间"] = reject_time
        return str(record.get("投递记录编号")), dict(record)

    def consume_delivery_decisions(self, target_path: str = "") -> dict[str, Any]:
        """结果投递消费可送达批次清单与已有内容回执。

        记录实际交付的独立批次，并留下列出但被阻断的指纹依据；结构相似不阻断，
        只有内容已收才进阻断清单。
        """
        from app.services import SERVICES
        dup = SERVICES["dup_fingerprint"]
        eligibility = SERVICES["deliver_eligibility"]
        eligible_batches: list[dict[str, Any]] = []
        blocked: list[dict[str, Any]] = []
        for item in dup.deliverable_batches():
            if target_path and str(item.get("实际收件目标") or "") not in ("", target_path):
                continue
            batch = str(item.get("关联批次") or "")
            if item.get("碰撞类型") == dup.COLLISION_CONTENT:
                blocked.append({
                    "关联批次": batch,
                    "指纹编号": item.get("指纹编号"),
                    "指纹依据": item.get("迟到内容指纹")
                    or item.get("内容指纹") or "",
                    "阻断依据": item.get("资格说明"),
                })
                continue
            delivered = [
                row for row in store.rows(self.MODULE)
                if str(row.get("关联批次")) == batch and row.get("status") == "已送达"
            ]
            eligible_batches.append({
                "关联批次": batch,
                "碰撞类型": item.get("碰撞类型"),
                "实际交付": delivered[0].get("投递记录编号") if delivered else "",
                "已交付": bool(delivered),
                "资格回执": [
                    r.get("回执编号") for r in store.rows("deliver_eligibility")
                    if str(r.get("关联批次")) == batch
                ],
            })
        return {
            "可送达批次": eligible_batches,
            "被阻断指纹": blocked,
            "内容回执": eligibility.receipts_for_consumption(),
            "独立交付批次数": sum(1 for item in eligible_batches if item["已交付"]),
        }
