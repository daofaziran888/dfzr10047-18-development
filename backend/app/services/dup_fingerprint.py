"""重复指纹领域服务：为每个批次计算内容与结构哈希并裁定重复判定，产出指纹记录数据集。"""
from __future__ import annotations

import hashlib
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class DupFingerprintService(BaseModuleService):
    MODULE = "dup_fingerprint"
    ENTITY = "指纹记录"
    OPERATION_TERM = "去重"
    LIST_FIELDS = ["指纹编号", "关联批次", "内容指纹", "结构指纹", "命中重复批次", "重复判定", "去重处置", "判定时间", "送达凭据", "实际收件目标"]
    REQUIRED_FIELDS = ["指纹编号", "关联批次", "内容指纹"]
    STATUS_ORDER = ["已计算", "疑似重复", "确认重复", "判定唯一"]
    ACTION_RULES = {"计算指纹": "疑似重复", "确认重复": "确认重复", "判定唯一": "判定唯一"}
    NEGATIVE_ACTIONS = ["确认重复"]

    # 可送达批次清单上的碰撞分类：结构相同只列疑似，内容确实相同才按已收阻断。
    COLLISION_STRUCT = "结构相似"
    COLLISION_CONTENT = "内容已收"
    COLLISION_NONE = "无碰撞"

    def _find(self, fingerprint_no: str) -> dict[str, Any] | None:
        for row in store.rows(self.MODULE):
            if row.get("指纹编号") == fingerprint_no:
                return row
        return None

    @classmethod
    def collision_type(cls, row: dict[str, Any]) -> str:
        """把指纹记录归成三类碰撞类型，供清单筛选与送达决策。

        - 内容已收：内容指纹确实与已送达/已核销批次相同，重复送达必须阻断；
        - 结构相似：只有结构指纹碰撞、内容不同，清单只当疑似列出，不据此阻断；
        - 无碰撞：没有命中任何重复批次。
        """
        verdict = str(row.get("重复判定") or "")
        disposition = str(row.get("去重处置") or "")
        if (verdict == "内容重复"
                or disposition == "阻断投递"
                or row.get("核销状态") == "已核销"):
            return cls.COLLISION_CONTENT
        if verdict == "结构相同内容不同" or disposition == "待人工确认":
            return cls.COLLISION_STRUCT
        return cls.COLLISION_NONE

    @staticmethod
    def content_fingerprint(raw_lines: list[str]) -> str:
        """内容指纹：全部行文本的 SHA256 前 16 位。"""
        joined = "\n".join(raw_lines)
        return "sha256:" + hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def structure_fingerprint(column_names: list[str]) -> str:
        """结构指纹：排序后列名清单的 MD5 前 16 位。"""
        joined = "|".join(sorted(column_names))
        return "md5:" + hashlib.md5(joined.encode("utf-8")).hexdigest()[:16]

    def compute_and_judge(self, fingerprint_no: str, intake_batch: str,
                          raw_lines: list[str], column_names: list[str],
                          judge_time: str) -> tuple[str, dict[str, Any]]:
        """计算双指纹并按索引裁定重复：内容重复/结构相同内容不同/唯一。"""
        content = self.content_fingerprint(raw_lines)
        schema = self.structure_fingerprint(column_names)
        rows = store.rows(self.MODULE)

        content_hit = next(
            (r for r in rows
             if r.get("内容指纹") == content and r.get("关联批次") != intake_batch),
            None)
        schema_hit = next(
            (r for r in rows
             if r.get("结构指纹") == schema and r.get("关联批次") != intake_batch),
            None)

        if content_hit is not None:
            verdict, disposition, status = "内容重复", "阻断投递", "确认重复"
            duplicate_of = content_hit.get("关联批次", "")
        elif schema_hit is not None:
            verdict, disposition, status = "结构相同内容不同", "待人工确认", "疑似重复"
            duplicate_of = schema_hit.get("关联批次", "")
        else:
            verdict, disposition, status = "唯一", "放行", "判定唯一"
            duplicate_of = ""

        target = next((r for r in rows if r.get("指纹编号") == fingerprint_no), None)
        if target is None:
            entry_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
            target = {"id": entry_id, "指纹编号": fingerprint_no}
            rows.append(target)
        target.update({
            "关联批次": intake_batch,
            "内容指纹": content,
            "结构指纹": schema,
            "命中重复批次": duplicate_of,
            "重复判定": verdict,
            "去重处置": disposition,
            "判定时间": judge_time,
            "status": status,
            "pending": status == "疑似重复",
            "abnormal": verdict == "内容重复",
        })
        return verdict, dict(target)

    def blocks_deliver(self, intake_batch: str) -> tuple[bool, str]:
        """命中重复的批次不再触发结果投递。"""
        for row in store.rows(self.MODULE):
            if row.get("关联批次") != intake_batch:
                continue
            disposition = row.get("去重处置")
            if disposition == "阻断投递":
                return True, (
                    f"批次 {intake_batch} 内容指纹命中重复批次 "
                    f"{row.get('命中重复批次')}，结果投递已阻断"
                )
            if disposition == "待人工确认":
                return True, (
                    f"批次 {intake_batch} 结构指纹与 {row.get('命中重复批次')} 碰撞待确认，"
                    f"暂不触发投递"
                )
        return False, f"批次 {intake_batch} 指纹判定唯一，允许投递"

    def confirm_duplicate(self, fingerprint_no: str, confirm_time: str) -> tuple[bool, str]:
        """把疑似重复人工确认为重复，处置升级为阻断投递。"""
        for row in store.rows(self.MODULE):
            if row.get("指纹编号") != fingerprint_no:
                continue
            if row.get("status") == "确认重复":
                return False, f"指纹记录 {fingerprint_no} 已是确认重复状态"
            row["重复判定"] = "内容重复"
            row["去重处置"] = "阻断投递"
            row["status"] = "确认重复"
            row["pending"] = False
            row["abnormal"] = True
            row["确认时间"] = confirm_time
            return True, (
                f"指纹记录 {fingerprint_no} 已确认重复，"
                f"批次 {row.get('关联批次')} 的投递被阻断"
            )
        return False, f"指纹记录 {fingerprint_no} 不存在"

    def judge_unique(self, fingerprint_no: str) -> tuple[bool, str]:
        """把疑似重复人工判定为唯一，解除投递阻断。"""
        for row in store.rows(self.MODULE):
            if row.get("指纹编号") != fingerprint_no:
                continue
            if row.get("status") == "确认重复":
                return False, f"指纹记录 {fingerprint_no} 已确认重复，不能改判唯一"
            row["重复判定"] = "唯一"
            row["去重处置"] = "放行"
            row["status"] = "判定唯一"
            row["pending"] = False
            row["abnormal"] = False
            return True, f"指纹记录 {fingerprint_no} 已判定唯一，投递解除阻断"
        return False, f"指纹记录 {fingerprint_no} 不存在"

    def duplicate_groups(self) -> list[dict[str, Any]]:
        """按内容指纹分组输出重复批次簇，供去重报表消费。"""
        groups: dict[str, list[str]] = {}
        for row in store.rows(self.MODULE):
            key = str(row.get("内容指纹") or "")
            if key:
                groups.setdefault(key, []).append(str(row.get("关联批次")))
        return [
            {"content_fingerprint": fp, "batches": sorted(batches), "size": len(batches)}
            for fp, batches in groups.items() if len(batches) > 1
        ]

    # ------------------------------------------------------------------
    # 送达决策入口：碰撞分类、可送达批次清单、迟到指纹对账与收件目标回写
    # ------------------------------------------------------------------
    def rows_of_batch(self, intake_batch: str) -> list[dict[str, Any]]:
        """取某个投递批次的全部指纹记录。"""
        return [
            row for row in store.rows(self.MODULE)
            if str(row.get("关联批次")) == intake_batch
        ]

    def collision_of_batch(self, intake_batch: str) -> str:
        """汇总批次碰撞类型：只要有一条内容已收就按内容已收阻断。"""
        types = {self.collision_type(row) for row in self.rows_of_batch(intake_batch)}
        if self.COLLISION_CONTENT in types:
            return self.COLLISION_CONTENT
        if self.COLLISION_STRUCT in types:
            return self.COLLISION_STRUCT
        return self.COLLISION_NONE

    def _latest_claim_of_batch(self, intake_batch: str) -> dict[str, Any] | None:
        claims = [
            row for row in store.rows("delivery_claim")
            if str(row.get("关联批次")) == intake_batch
        ]
        if not claims:
            return None
        return max(claims, key=lambda row: str(row.get("最后提交时间") or row.get("领取时间") or ""))

    def deliverable_batches(self, collision_type: str | None = None) -> list[dict[str, Any]]:
        """可送达批次清单：按碰撞类型筛选结构相似/内容已收/无碰撞。

        结构相同只列疑似（可派发待核对），内容确实已收才标记不可派发。
        """
        wanted = (collision_type or "").strip()
        allowed = {self.COLLISION_STRUCT, self.COLLISION_CONTENT, self.COLLISION_NONE}
        if wanted and wanted not in allowed:
            raise ValueError(f"碰撞类型「{wanted}」不在允许范围 {sorted(allowed)}")

        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in store.rows(self.MODULE):
            batch = str(row.get("关联批次") or "")
            if not batch or batch in seen:
                continue
            seen.add(batch)
            kind = self.collision_of_batch(batch)
            if wanted and kind != wanted:
                continue
            claim = self._latest_claim_of_batch(batch)
            receipt = next(
                (r for r in store.rows("deliver_eligibility")
                 if str(r.get("指纹编号")) == str(row.get("指纹编号"))
                 and r.get("status") != "已核销"),
                None)
            items.append({
                "指纹编号": row.get("指纹编号"),
                "关联批次": batch,
                "碰撞类型": kind,
                "重复判定": row.get("重复判定"),
                "去重处置": row.get("去重处置"),
                "命中重复批次": row.get("命中重复批次"),
                "内容指纹": row.get("内容指纹"),
                "迟到内容指纹": row.get("迟到内容指纹", ""),
                "结构指纹": row.get("结构指纹"),
                "核销状态": row.get("核销状态", ""),
                "送达凭据": row.get("送达凭据", ""),
                "实际收件目标": row.get("实际收件目标", ""),
                "回执编号": receipt.get("回执编号") if receipt else "",
                "回执状态": receipt.get("status") if receipt else "",
                "领取单编号": claim.get("领取单编号") if claim else "",
                "写入申请状态": claim.get("写入申请状态") if claim else "",
                "目标写入次数": claim.get("目标写入次数") if claim else "0",
                "可派发": kind != self.COLLISION_CONTENT,
                "资格说明": (
                    "内容已收，阻断重复送达"
                    if kind == self.COLLISION_CONTENT
                    else "结构相似仅列疑似，需人工核对后派发"
                    if kind == self.COLLISION_STRUCT
                    else "无碰撞，可直接派发"
                ),
            })
        return items

    def _intake_batch_of_delivery(self, record: dict[str, Any]) -> str:
        """沿 投递记录→契约→解析批次→投递批次 的引用链定位收件所属批次。

        老记录可能只写了契约编号，没有直接写关联批次或内容指纹。
        """
        direct = str(record.get("关联批次") or "")
        if direct:
            return direct
        contract_no = str(record.get("关联契约") or "")
        if not contract_no:
            return ""
        contract = next(
            (c for c in store.rows("output_contract")
             if str(c.get("契约编号")) == contract_no),
            None)
        if contract is None:
            return ""
        parse_no = str(contract.get("关联批次") or "")
        batch = next(
            (b for b in store.rows("parse_batch")
             if str(b.get("批次记录编号")) == parse_no),
            None)
        return str(batch.get("关联投递批次") or "") if batch else ""

    def _content_fp_of_delivery(self, record: dict[str, Any]) -> str:
        """收件记录的内容指纹：直接写了就用，否则沿批次查指纹记录。"""
        direct = str(record.get("内容指纹") or "")
        if direct:
            return direct
        batch = self._intake_batch_of_delivery(record)
        for row in self.rows_of_batch(batch):
            late = str(row.get("迟到内容指纹") or "")
            if late:
                return late
            content = str(row.get("内容指纹") or "")
            if content:
                return content
        return ""

    def _delivered_content_at(self, target_path: str,
                              content_fp: str) -> dict[str, Any] | None:
        """目标位置是否已有同样内容的已确认收件（含迟到指纹）。"""
        if not content_fp:
            return None
        for record in store.rows("result_deliver"):
            if record.get("status") != "已送达":
                continue
            if str(record.get("目标位置")) != target_path:
                continue
            existing_fp = self._content_fp_of_delivery(record)
            if existing_fp == content_fp:
                return record
        return None

    def _append_evidence(self, row: dict[str, Any], entry: dict[str, Any]) -> None:
        row.setdefault("证据链", []).append(dict(entry))

    def record_late_fingerprint(self, fingerprint_no: str, content_fingerprint: str,
                                target_path: str, observed_at: str,
                                evidence_ref: str = "") -> tuple[bool, str, dict[str, Any] | None]:
        """登记迟到内容指纹：只追加证据，不改写原有判定与领取来由。"""
        row = self._find(fingerprint_no)
        if row is None:
            return False, f"指纹记录 {fingerprint_no} 不存在", None
        if not content_fingerprint:
            return False, "迟到内容指纹为空，不能登记", None

        previous = str(row.get("迟到内容指纹") or "")
        if previous and previous != content_fingerprint:
            self._append_evidence(row, {
                "类型": "迟到指纹被新证据补充",
                "前值": previous,
                "后值": content_fingerprint,
                "时间": observed_at,
                "参考": evidence_ref,
            })
        row["迟到内容指纹"] = content_fingerprint
        row["迟到指纹时间"] = observed_at
        if evidence_ref:
            row["迟到指纹来源"] = evidence_ref
        self._append_evidence(row, {
            "类型": "迟到内容指纹登记",
            "指纹": content_fingerprint,
            "目标位置": target_path,
            "时间": observed_at,
            "参考": evidence_ref,
        })
        return True, f"指纹记录 {fingerprint_no} 已登记迟到内容指纹 {content_fingerprint}", dict(row)

    def reconcile_batch_content(self, intake_batch: str, target_path: str,
                                reconciled_at: str,
                                source: str = "领办送达决策") -> tuple[bool, str, dict[str, Any] | None, dict[str, Any] | None]:
        """把批次的迟到内容指纹与目标原有收件确认对账核销。

        返回 (是否命中内容已收, 说明, 指纹行, 目标原有收件行)。
        命中时两侧都打核销标记，原始数据与领取来由都保留可查。
        """
        for row in self.rows_of_batch(intake_batch):
            content_fp = str(row.get("迟到内容指纹") or row.get("内容指纹") or "")
            existing = self._delivered_content_at(target_path, content_fp)
            if existing is None:
                continue

            fingerprint_no = str(row.get("指纹编号") or "")
            original_verdict = str(row.get("重复判定") or "")
            original_disposition = str(row.get("去重处置") or "")
            self._append_evidence(row, {
                "类型": "错误领取前原始判定",
                "重复判定": original_verdict,
                "去重处置": original_disposition,
                "领取来由": source,
            })
            self._append_evidence(row, {
                "类型": "与目标原有收件对账核销",
                "目标位置": target_path,
                "原有收件": existing.get("投递记录编号"),
                "内容指纹": content_fp,
                "时间": reconciled_at,
            })
            row["重复判定"] = "内容重复"
            row["去重处置"] = "阻断投递"
            row["status"] = "确认重复"
            row["pending"] = False
            row["abnormal"] = True
            row["确认时间"] = reconciled_at
            row["核销状态"] = "已核销"
            row["核销依据"] = existing.get("投递记录编号")
            row["核销时间"] = reconciled_at
            row["实际收件目标"] = target_path
            row["送达凭据"] = existing.get("投递记录编号")

            original_receipt = existing.get("对账记录")
            existing["核销标记"] = (
                f"已与批次 {intake_batch} 的迟到内容指纹 {fingerprint_no} 对账核销"
            )
            existing["对账指纹"] = fingerprint_no
            existing["对账时间"] = reconciled_at
            record = dict(original_receipt) if isinstance(original_receipt, dict) else {}
            record[fingerprint_no] = {
                "批次": intake_batch,
                "内容指纹": content_fp,
                "时间": reconciled_at,
                "来源": source,
            }
            existing["对账记录"] = record

            return True, (
                f"批次 {intake_batch} 的迟到内容指纹 {content_fp} 已确认被目标 "
                f"{target_path} 原有收件 {existing.get('投递记录编号')} 收过，"
                f"阻断重复送达并双向核销"
            ), dict(row), dict(existing)
        return False, f"批次 {intake_batch} 未与目标 {target_path} 的原有收件命中相同内容", None, None

    def write_back_target(self, intake_batch: str, target_path: str,
                          deliver_no: str, confirmed_at: str) -> list[dict[str, Any]]:
        """目标确认后把实际收件目标回写到各指纹，供下一次领办查询。"""
        updated: list[dict[str, Any]] = []
        for row in self.rows_of_batch(intake_batch):
            previous_target = str(row.get("实际收件目标") or "")
            previous_receipt = str(row.get("送达凭据") or "")
            if previous_target and previous_target != target_path:
                self._append_evidence(row, {
                    "类型": "收件目标回写",
                    "前值": previous_target,
                    "后值": target_path,
                    "原送达凭据": previous_receipt,
                    "新送达凭据": deliver_no,
                    "时间": confirmed_at,
                })
            row["实际收件目标"] = target_path
            row["送达凭据"] = deliver_no
            row["收件确认时间"] = confirmed_at
            updated.append(dict(row))
        return updated

    def evidence_of(self, fingerprint_no: str) -> dict[str, Any] | None:
        """按指纹编号汇总证据：指纹记录、证据链、回执、领取单与目标收件记录。"""
        row = self._find(fingerprint_no)
        if row is None:
            return None
        batch = str(row.get("关联批次") or "")
        deliver_records = [
            record for record in store.rows("result_deliver")
            if str(record.get("关联批次") or "") == batch
            or str(record.get("关联领取单") or "") in {
                str(c.get("领取单编号")) for c in store.rows("delivery_claim")
                if str(c.get("关联批次")) == batch
            }
        ]
        return {
            "指纹记录": dict(row),
            "证据链": list(row.get("证据链") or []),
            "回执": [
                r for r in store.rows("deliver_eligibility")
                if str(r.get("指纹编号")) == fingerprint_no
            ],
            "领取单": [
                c for c in store.rows("delivery_claim")
                if str(c.get("关联批次")) == batch
            ],
            "目标收件": deliver_records,
            "迟到内容指纹": row.get("迟到内容指纹", ""),
            "既有送达凭据": row.get("送达凭据", ""),
            "核销状态": row.get("核销状态", ""),
        }
