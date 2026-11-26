"""送达领取单领域服务：按领取单派发可送达批次，支持断线续提与目标答复核对，产出领取单数据集。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

PENDING = "待提交"
SUBMITTED = "已提交"
VERIFYING = "内容核验中"
WRITING = "写入申请中"
CONFIRMED = "已确认送达"
BLOCKED_PRE_OUTPUT = "出件前被拦"
TARGET_REJECTED = "目标已拒绝"
TIMEOUT = "提交超时"

WRITE_NOT_STARTED = "从未发起"
WRITE_STARTED = "已发起"
WRITE_ACCEPTED = "已确认"
WRITE_REJECTED = "已拒绝"
WRITE_TIMEOUT = "申请超时"

VERIFY_PENDING = "待核验"
VERIFY_PASSED = "核验通过"
VERIFY_HIT = "命中已收"
VERIFY_TIMEOUT = "核验超时"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class DeliveryClaimService(BaseModuleService):
    MODULE = "delivery_claim"
    ENTITY = "领取单"
    OPERATION_TERM = "派发"
    LIST_FIELDS = ["领取单编号", "关联批次", "目标位置", "资格回执", "内容核验状态",
                   "写入申请状态", "目标写入次数", "目标写入凭据", "派发结论", "最后提交时间"]
    REQUIRED_FIELDS = ["领取单编号", "关联批次", "目标位置"]
    STATUS_ORDER = [PENDING, SUBMITTED, VERIFYING, WRITING, CONFIRMED,
                    BLOCKED_PRE_OUTPUT, TARGET_REJECTED, TIMEOUT]
    ACTION_RULES = {
        "提交派发": WRITING,
        "确认送达": CONFIRMED,
        "登记目标拒绝": TARGET_REJECTED,
        "登记出件前拦截": BLOCKED_PRE_OUTPUT,
        "标记提交超时": TIMEOUT,
    }
    NEGATIVE_ACTIONS = [BLOCKED_PRE_OUTPUT, TARGET_REJECTED]

    def _find(self, claim_no: str) -> dict[str, Any] | None:
        for row in store.rows(self.MODULE):
            if row.get("领取单编号") == claim_no:
                return row
        return None

    def _find_open_of_batch(self, intake_batch: str) -> dict[str, Any] | None:
        return next(
            (row for row in store.rows(self.MODULE)
             if str(row.get("关联批次")) == intake_batch
             and row.get("status") not in (CONFIRMED, BLOCKED_PRE_OUTPUT)),
            None,
        )

    @staticmethod
    def _append_trace(row: dict[str, Any], entry: dict[str, Any]) -> None:
        """领取单自己的轨迹只追加不覆盖，断线重连后仍能看清每一步。"""
        row.setdefault("处理轨迹", []).append(dict(entry))

    # ------------------------------------------------------------------
    # 领办：开出领取单并开始让目标的原有收件与迟到指纹对账
    # ------------------------------------------------------------------
    def open_claim(self, claim_no: str, intake_batch: str, target_path: str,
                   receipt_no: str = "", claim_time: str = "",
                   actor: str = "") -> tuple[bool, str, dict[str, Any] | None]:
        """开出领取单：同一批次已有未终结领取单时复用，避免重复领办。"""
        claim_time = claim_time or _now()
        existing = self._find(claim_no)
        if existing is not None:
            return True, (
                f"领取单 {claim_no} 已存在，原领取单可继续提交"
            ), dict(existing)

        open_claim = self._find_open_of_batch(intake_batch)
        if open_claim is not None:
            return True, (
                f"批次 {intake_batch} 已由领取单 {open_claim.get('领取单编号')} 领办，"
                f"可继续提交原领取单"
            ), dict(open_claim)

        from app.services import SERVICES
        dup = SERVICES["dup_fingerprint"]
        if dup.collision_of_batch(intake_batch) == dup.COLLISION_CONTENT:
            return False, (
                f"批次 {intake_batch} 内容已收，资格回执不可派发，不能领办"
            ), None

        fingerprints = dup.rows_of_batch(intake_batch)
        if not fingerprints:
            return False, f"批次 {intake_batch} 没有指纹记录，不能领办", None

        # 领办即开始对账：把目标原有已确认收件列为对账对象，迟到指纹在原处保留。
        target_receipts = [
            {
                "投递记录编号": r.get("投递记录编号"),
                "内容指纹": r.get("内容指纹", ""),
                "投递时间": r.get("投递时间", ""),
            }
            for r in store.rows("result_deliver")
            if str(r.get("目标位置")) == target_path and r.get("status") == "已送达"
        ]

        rows = store.rows(self.MODULE)
        entry = {
            "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
            "status": PENDING,
            "pending": True,
            "abnormal": False,
            "领取单编号": claim_no,
            "关联批次": intake_batch,
            "目标位置": target_path,
            "资格回执": receipt_no,
            "内容核验状态": VERIFY_PENDING,
            "写入申请状态": WRITE_NOT_STARTED,
            "目标写入次数": "0",
            "目标写入凭据": "",
            "派发结论": "已领办，尚未提交派发",
            "最后提交时间": "",
            "领取时间": claim_time,
            "领取人": actor,
            "对账对象": target_receipts,
            "派发行数": "0",
            "投递格式": "parquet",
            "指纹依据": [
                {
                    "指纹编号": r.get("指纹编号"),
                    "内容指纹": r.get("内容指纹"),
                    "迟到内容指纹": r.get("迟到内容指纹", ""),
                    "重复判定": r.get("重复判定"),
                    "去重处置": r.get("去重处置"),
                }
                for r in fingerprints
            ],
            "处理轨迹": [],
        }
        rows.append(entry)
        self._append_trace(entry, {
            "动作": "领办",
            "批次": intake_batch,
            "目标位置": target_path,
            "对账对象": [r.get("投递记录编号") for r in target_receipts],
            "说明": "已开始将目标原有收件确认与迟到内容指纹对账",
            "时间": claim_time,
            "操作者": actor,
        })
        for row in fingerprints:
            dup._append_evidence(row, {
                "类型": "领办派发",
                "领取单": claim_no,
                "目标位置": target_path,
                "时间": claim_time,
                "操作者": actor,
            })

        if receipt_no:
            receipt_svc = SERVICES["deliver_eligibility"]
            receipt_svc.mark_dispatched(receipt_no, claim_no)

        return True, (
            f"领取单 {claim_no} 已领办批次 {intake_batch}（目标 {target_path}），"
            f"原领取单可继续提交"
        ), dict(entry)

    # ------------------------------------------------------------------
    # 提交派发：内容核验 → 写入申请，可安全重提
    # ------------------------------------------------------------------
    def submit_claim(self, claim_no: str, submit_time: str = "",
                     actor: str = "") -> tuple[bool, str, dict[str, Any] | None]:
        """提交领取单：先做内容核验，命中目标已收则出件前被拦，否则只发起一次写入申请。

        连接在正式确认前中断时，原领取单可继续提交；重复提交不会再次写目标。
        """
        submit_time = submit_time or _now()
        claim = self._find(claim_no)
        if claim is None:
            return False, f"领取单 {claim_no} 不存在", None
        if claim.get("status") == CONFIRMED:
            return False, (
                f"领取单 {claim_no} 已确认送达，重复提交不再写目标"
            ), dict(claim)
        if claim.get("status") == BLOCKED_PRE_OUTPUT:
            return False, (
                f"领取单 {claim_no} 已在出件前被拦（{claim.get('派发结论')}），不会发起写入"
            ), dict(claim)
        if claim.get("status") == TARGET_REJECTED:
            return False, (
                f"领取单 {claim_no} 的目标已拒绝已发起的申请，需先核对目标答复"
            ), dict(claim)

        intake_batch = str(claim.get("关联批次") or "")
        target_path = str(claim.get("目标位置") or "")
        from app.services import SERVICES
        dup = SERVICES["dup_fingerprint"]

        # 1) 内容核验：与目标原有收件对账，命中且写入尚未发起即出件前被拦，不产生目标写入。
        hit, hit_msg, fp_row, existing = dup.reconcile_batch_content(
            intake_batch, target_path, submit_time, source=f"领取单 {claim_no}")
        write_before = claim.get("写入申请状态")
        already_started = write_before in (
            WRITE_STARTED, WRITE_ACCEPTED, WRITE_REJECTED, WRITE_TIMEOUT)
        if hit and not already_started:
            claim["内容核验状态"] = VERIFY_HIT
            claim["status"] = BLOCKED_PRE_OUTPUT
            claim["pending"] = False
            claim["abnormal"] = True
            claim["派发结论"] = f"出件前被拦：{hit_msg}"
            claim["最后提交时间"] = submit_time
            claim["核验依据"] = existing.get("投递记录编号") if existing else ""
            self._append_trace(claim, {
                "动作": "提交派发",
                "结果": "出件前被拦",
                "说明": hit_msg,
                "目标写入次数": claim.get("目标写入次数", "0"),
                "时间": submit_time,
                "操作者": actor,
            })
            receipt_no = str(claim.get("资格回执") or "")
            if receipt_no:
                SERVICES["deliver_eligibility"].mark_blocked(
                    receipt_no, f"出件前被拦：{hit_msg}")
            return False, f"领取单 {claim_no} 出件前被拦：{hit_msg}", dict(claim)

        claim["内容核验状态"] = VERIFY_HIT if hit else VERIFY_PASSED
        claim["最后提交时间"] = submit_time

        # 2) 写入申请：只有从未发起时才真正发起，重复提交保持一次写入。
        #    超时只代表答复未知，申请仍算“已发起”，不能借重提再写一次目标。
        if claim.get("写入申请状态") in (WRITE_STARTED, WRITE_TIMEOUT):
            claim["status"] = WRITING
            claim["pending"] = True
            claim["abnormal"] = False
            claim["派发结论"] = "写入申请此前已发起，本次重提未再次写目标"
            self._append_trace(claim, {
                "动作": "重复提交",
                "结果": "写入申请已发起，未再次写目标",
                "目标写入次数": claim.get("目标写入次数", "0"),
                "时间": submit_time,
                "操作者": actor,
            })
            return True, (
                f"领取单 {claim_no} 的写入申请已于 {claim.get('写入申请时间', '')} 发起，"
                f"未重复写目标，可继续等待或核对目标答复"
            ), dict(claim)

        if claim.get("写入申请状态") == WRITE_ACCEPTED:
            return False, f"领取单 {claim_no} 的写入已确认，不再重复提交", dict(claim)

        deliver_svc = SERVICES["result_deliver"]
        rows_text = str(claim.get("派发行数") or claim.get("投递行数") or "0")
        row_count = int(rows_text) if rows_text.isdigit() else 0
        write_no, write = deliver_svc.open_claim_write(
            claim_no=claim_no, intake_batch=intake_batch, target_path=target_path,
            row_count=row_count, output_format=str(claim.get("投递格式") or "parquet"),
            content_fingerprint=str(fp_row.get("迟到内容指纹") or fp_row.get("内容指纹") or "")
            if fp_row else "",
            write_time=submit_time)

        claim["status"] = WRITING
        claim["pending"] = True
        claim["abnormal"] = False
        claim["写入申请状态"] = WRITE_STARTED
        claim["目标写入次数"] = str(int(claim.get("目标写入次数") or 0) + 1)
        claim["目标写入凭据"] = write_no
        claim["写入申请时间"] = submit_time
        claim["派发结论"] = "写入申请已发起，等待目标最终确认"
        self._append_trace(claim, {
            "动作": "提交派发",
            "结果": "写入申请已发起",
            "目标写入凭据": write_no,
            "目标写入次数": claim["目标写入次数"],
            "时间": submit_time,
            "操作者": actor,
        })
        for row in dup.rows_of_batch(intake_batch):
            dup._append_evidence(row, {
                "类型": "发起目标写入",
                "领取单": claim_no,
                "投递记录": write_no,
                "目标位置": target_path,
                "时间": submit_time,
            })
        return True, (
            f"领取单 {claim_no} 已提交：写入申请 {write_no} 已发起（第 1 次写目标），"
            f"正式确认前断线可继续提交本领取单"
        ), dict(claim)

    # ------------------------------------------------------------------
    # 超时与接手核对：分开已发起的写入和从未发起
    # ------------------------------------------------------------------
    def mark_timeout(self, claim_no: str, stage: str = "both",
                     timeout_time: str = "") -> tuple[bool, str, dict[str, Any]]:
        """登记内容核验/写入申请互相超时，不改动已发起的写入事实。"""
        timeout_time = timeout_time or _now()
        claim = self._find(claim_no)
        if claim is None:
            return False, f"领取单 {claim_no} 不存在", {}
        if claim.get("status") == CONFIRMED:
            return False, f"领取单 {claim_no} 已确认送达，不再登记超时", self.verification_detail(claim_no)

        if stage in ("内容核验", "both"):
            claim["内容核验状态"] = VERIFY_TIMEOUT
        if stage in ("写入申请", "both"):
            if claim.get("写入申请状态") == WRITE_STARTED:
                claim["写入申请状态"] = WRITE_TIMEOUT
            # 从未发起时保持“从未发起”，不得伪造成已发起
        claim["status"] = TIMEOUT
        claim["pending"] = True
        claim["abnormal"] = True
        claim["派发结论"] = (
            f"{stage}超时：写入申请状态 {claim.get('写入申请状态')}，"
            f"目标写入次数 {claim.get('目标写入次数', '0')}"
        )
        self._append_trace(claim, {
            "动作": "登记提交超时",
            "阶段": stage,
            "写入申请状态": claim.get("写入申请状态"),
            "目标写入次数": claim.get("目标写入次数", "0"),
            "时间": timeout_time,
        })
        return True, claim["派发结论"], self.verification_detail(claim_no)

    def verification_detail(self, claim_no: str) -> dict[str, Any]:
        """接手详情：把已发起的写入与从未发起分开，并能定位原派发与证据。"""
        claim = self._find(claim_no)
        if claim is None:
            return {}
        from app.services import SERVICES
        dup = SERVICES["dup_fingerprint"]
        deliver_svc = SERVICES["result_deliver"]
        fingerprint_no = ""
        for ref in claim.get("指纹依据") or []:
            fingerprint_no = str(ref.get("指纹编号") or "")
            if fingerprint_no:
                break

        writes = deliver_svc.claim_writes(claim_no)
        started = [
            {
                "投递记录编号": w.get("投递记录编号"),
                "状态": w.get("status"),
                "目标位置": w.get("目标位置"),
                "投递行数": w.get("投递行数"),
                "写入申请时间": w.get("写入申请时间", ""),
                "目标答复": w.get("目标答复", ""),
                "投递结论": w.get("投递结论", ""),
            }
            for w in writes
        ]
        write_started = claim.get("写入申请状态") in (
            WRITE_STARTED, WRITE_ACCEPTED, WRITE_REJECTED, WRITE_TIMEOUT)
        receipt_no = str(claim.get("资格回执") or "")
        receipt = SERVICES["deliver_eligibility"]._find(receipt_no) if receipt_no else None
        evidence = dup.evidence_of(fingerprint_no) if fingerprint_no else None

        return {
            "原派发定位": {
                "领取单编号": claim_no,
                "关联批次": claim.get("关联批次"),
                "目标位置": claim.get("目标位置"),
                "资格回执": receipt_no,
                "指纹编号": fingerprint_no,
                "领取时间": claim.get("领取时间", ""),
                "领取人": claim.get("领取人", ""),
            },
            "内容核验": {
                "状态": claim.get("内容核验状态"),
                "对账对象": claim.get("对账对象", []),
                "核验依据": claim.get("核验依据", ""),
            },
            "内容核验状态": claim.get("内容核验状态"),
            "已发起的写入": started,
            "写入申请状态": claim.get("写入申请状态"),
            "写入申请已发起": write_started,
            "写入从未发起": not write_started,
            "目标写入次数": claim.get("目标写入次数", "0"),
            "目标答复": claim.get("目标答复", ""),
            "派发结论": claim.get("派发结论", ""),
            "阻断依据": receipt.get("阻断依据", "") if receipt else "",
            "指纹证据": evidence,
            "处理轨迹": list(claim.get("处理轨迹") or []),
            "当前状态": claim.get("status"),
        }

    def retry_check(self, claim_no: str, target_response: str | None = None,
                    at_time: str = "") -> tuple[bool, str, dict[str, Any]]:
        """断线重试后核对：区分出件前被拦与目标拒绝已发起的申请。"""
        at_time = at_time or _now()
        claim = self._find(claim_no)
        if claim is None:
            return False, f"领取单 {claim_no} 不存在", {}

        from app.services import SERVICES
        dup = SERVICES["dup_fingerprint"]
        intake_batch = str(claim.get("关联批次") or "")
        target_path = str(claim.get("目标位置") or "")

        # 迟到证据可能在下一次领办时才补齐，因此每次重试都重新对账。
        hit, hit_msg, fp_row, existing = dup.reconcile_batch_content(
            intake_batch, target_path, at_time, source=f"领取单 {claim_no} 重试核对")
        write_state = claim.get("写入申请状态")
        write_never_started = write_state not in (
            WRITE_STARTED, WRITE_ACCEPTED, WRITE_REJECTED, WRITE_TIMEOUT)
        if hit and write_never_started:
            claim["内容核验状态"] = VERIFY_HIT
            claim["status"] = BLOCKED_PRE_OUTPUT
            claim["pending"] = False
            claim["abnormal"] = True
            claim["派发结论"] = f"出件前被拦：{hit_msg}"
            claim["核验依据"] = existing.get("投递记录编号") if existing else ""
            self._append_trace(claim, {
                "动作": "重试核对", "结果": "出件前被拦", "说明": hit_msg, "时间": at_time})
            receipt_no = str(claim.get("资格回执") or "")
            if receipt_no:
                SERVICES["deliver_eligibility"].mark_blocked(receipt_no, hit_msg)
            return False, f"重试核对结论：出件前被拦，{hit_msg}", self.verification_detail(claim_no)

        if hit:
            # 写入已经发起：不能再说成出件前被拦，只能等目标答复后再按证据收口。
            claim["内容核验状态"] = VERIFY_HIT
            self._append_trace(claim, {
                "动作": "重试核对",
                "结果": "写入已发起后发现内容已收",
                "说明": hit_msg,
                "时间": at_time,
            })

        if target_response == "接受":
            ok, msg, _entry = self.apply_target_response(claim_no, "接受", at_time)
            return ok, f"重试核对结论：目标接受已发起的写入，{msg}", self.verification_detail(claim_no)
        if target_response == "拒绝":
            ok, msg, _entry = self.apply_target_response(claim_no, "拒绝", at_time)
            return ok, f"重试核对结论：目标拒绝已发起的申请，{msg}", self.verification_detail(claim_no)

        if hit:
            return False, (
                f"重试核对结论：写入申请已发起（{claim.get('目标写入凭据')}），"
                f"重新对账发现目标已有相同内容的收件，目标仍可能拒绝或重复写入，"
                f"未再次写目标，需按目标答复收口"
            ), self.verification_detail(claim_no)
        if write_state in (WRITE_STARTED, WRITE_TIMEOUT):
            return True, (
                f"重试核对结论：写入申请已发起（{claim.get('目标写入凭据')}），"
                f"目标尚未给出答复，未重复写目标"
            ), self.verification_detail(claim_no)
        return True, "重试核对结论：写入从未发起，可按证据继续提交", self.verification_detail(claim_no)

    # ------------------------------------------------------------------
    # 目标答复
    # ------------------------------------------------------------------
    def apply_target_response(self, claim_no: str, decision: str,
                              response_time: str = "",
                              detail: str = "") -> tuple[bool, str, dict[str, Any] | None]:
        """目标答复：接受则确认送达并回写指纹收件目标，拒绝则保留一次写入事实。"""
        response_time = response_time or _now()
        claim = self._find(claim_no)
        if claim is None:
            return False, f"领取单 {claim_no} 不存在", None
        if claim.get("status") == CONFIRMED:
            return False, f"领取单 {claim_no} 已确认送达，不重复写目标", dict(claim)
        if claim.get("写入申请状态") == WRITE_NOT_STARTED:
            return False, (
                f"领取单 {claim_no} 的写入从未发起，目标无申请可答复"
            ), dict(claim)

        from app.services import SERVICES
        deliver_svc = SERVICES["result_deliver"]
        dup = SERVICES["dup_fingerprint"]
        intake_batch = str(claim.get("关联批次") or "")
        target_path = str(claim.get("目标位置") or "")

        claim["目标答复"] = decision
        claim["最后提交时间"] = response_time
        if decision == "接受":
            write_no, _record = deliver_svc.confirm_claim_write(claim_no, response_time)
            claim["写入申请状态"] = WRITE_ACCEPTED
            claim["status"] = CONFIRMED
            claim["pending"] = False
            claim["abnormal"] = False
            claim["派发结论"] = f"目标已确认收件 {write_no}"
            claim["目标写入凭据"] = write_no
            self._append_trace(claim, {
                "动作": "目标答复", "结果": "接受", "投递记录": write_no,
                "时间": response_time, "说明": detail})
            dup.write_back_target(intake_batch, target_path, write_no, response_time)
            receipt_no = str(claim.get("资格回执") or "")
            if receipt_no:
                SERVICES["deliver_eligibility"].mark_delivered(receipt_no)
            return True, f"领取单 {claim_no} 目标已确认收件 {write_no}，批次 {intake_batch} 送达完成", dict(claim)

        if decision == "拒绝":
            deliver_svc.reject_claim_write(claim_no, response_time, detail)
            claim["写入申请状态"] = WRITE_REJECTED
            claim["status"] = TARGET_REJECTED
            claim["pending"] = False
            claim["abnormal"] = True
            claim["派发结论"] = (
                f"目标拒绝已发起的申请：{detail or '目标未写入任何行'}；"
                f"目标写入次数仍为 {claim.get('目标写入次数', '1')}"
            )
            self._append_trace(claim, {
                "动作": "目标答复", "结果": "拒绝", "说明": detail, "时间": response_time})
            return False, claim["派发结论"], dict(claim)

        return False, f"目标答复「{decision}」不在允许范围 ['接受', '拒绝']", dict(claim)

    # ------------------------------------------------------------------
    def claims_of_batch(self, intake_batch: str) -> list[dict[str, Any]]:
        return [
            dict(row) for row in store.rows(self.MODULE)
            if str(row.get("关联批次")) == intake_batch
        ]

    # 页面动作走领域方法，避免通用动作只改状态而漏掉写入与核销。
    def run_action(self, entry_id: int, action: str,
                   remark: str | None = None) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        claim_no = str(entry.get("领取单编号") or "")
        if action == "提交派发":
            _ok, message, updated = self.submit_claim(claim_no)
            return updated, message
        if action == "确认送达":
            _ok, message, updated = self.apply_target_response(claim_no, "接受")
            return updated, message
        if action == "登记目标拒绝":
            _ok, message, updated = self.apply_target_response(
                claim_no, "拒绝", detail=remark or "")
            return updated, message
        if action == "登记出件前拦截":
            _ok, message, detail = self._block_if_content_received(claim_no, "登记出件前拦截")
            return (self._find(claim_no) or entry), message
        if action == "标记提交超时":
            _ok, message, _detail = self.mark_timeout(claim_no)
            return self._find(claim_no) or entry, message
        return super().run_action(entry_id, action)

    def _block_if_content_received(self, claim_no: str, at: str) -> tuple[bool, str, dict[str, Any]]:
        claim = self._find(claim_no)
        if claim is None:
            return False, f"领取单 {claim_no} 不存在", {}
        from app.services import SERVICES
        hit, msg, _row, _existing = SERVICES["dup_fingerprint"].reconcile_batch_content(
            str(claim.get("关联批次") or ""), str(claim.get("目标位置") or ""),
            at, source=f"领取单 {claim_no} 出件前核对")
        if not hit:
            return False, f"领取单 {claim_no} 未命中内容已收，不能登记出件前拦截", self.verification_detail(claim_no)
        claim["内容核验状态"] = VERIFY_HIT
        claim["status"] = BLOCKED_PRE_OUTPUT
        claim["pending"] = False
        claim["abnormal"] = True
        claim["派发结论"] = f"出件前被拦：{msg}"
        return True, claim["派发结论"], self.verification_detail(claim_no)
