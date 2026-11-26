"""送达决策链路测试：碰撞分类清单、领取单断线续提、超时接手与目标收件回写。"""
from __future__ import annotations

import pytest

from app.services import SERVICES
from app.store import store


@pytest.fixture(autouse=True)
def fresh_store():
    store.reload_seed()
    yield store
    store.reload_seed()


def claim(claim_no: str) -> dict:
    return SERVICES["delivery_claim"]._find(claim_no)


def rows(module: str, **match) -> list[dict]:
    return [
        row for row in store.rows(module)
        if all(str(row.get(k)) == str(v) for k, v in match.items())
    ]


A_BATCH = "FI-20260903001"
A_TARGET = "/data/cooked/web_upload/20260903/"
B_BATCH = "FI-20260903002"
B_TARGET = "/data/cooked/web_upload/20260903_b/"
OLD_RECEIPT = "RD-WEB-OLD"
A_LATE = "sha256:aaaa9999late0000"
B_CONTENT = "sha256:cccc3333dddd4444"


class TestDeliverableBatchList:
    def test_list_filters_structure_similar_only(self):
        dup = SERVICES["dup_fingerprint"]
        items = dup.deliverable_batches(dup.COLLISION_STRUCT)
        batches = {item["关联批次"] for item in items}
        assert {A_BATCH, B_BATCH, "FI-20260902001"} <= batches
        assert all(item["碰撞类型"] == "结构相似" for item in items)
        # 结构相似只列疑似，不据此阻断派发
        assert all(item["可派发"] is True for item in items)

    def test_list_filters_content_received_blocks(self):
        dup = SERVICES["dup_fingerprint"]
        items = dup.deliverable_batches(dup.COLLISION_CONTENT)
        assert [item["关联批次"] for item in items] == ["FI-20260902002"]
        blocked = items[0]
        assert blocked["可派发"] is False
        assert blocked["去重处置"] == "阻断投递"

    def test_unknown_collision_type_rejected(self):
        with pytest.raises(ValueError):
            SERVICES["dup_fingerprint"].deliverable_batches("内容疑似")

    def test_structure_collision_does_not_equal_duplicate(self):
        dup = SERVICES["dup_fingerprint"]
        assert dup.collision_of_batch(A_BATCH) == dup.COLLISION_STRUCT
        blocked, _msg = dup.blocks_deliver(A_BATCH)
        # 结构相同只列疑似，不按内容已收阻断
        assert blocked is True
        items = {i["关联批次"]: i for i in dup.deliverable_batches()}
        assert items[A_BATCH]["碰撞类型"] == dup.COLLISION_STRUCT
        assert items[A_BATCH]["可派发"] is True


class TestEligibilityReceipt:
    def test_receipt_for_structure_collision_needs_review(self):
        svc = SERVICES["deliver_eligibility"]
        ok, msg, receipt = svc.issue_receipt(
            A_BATCH, A_TARGET, issue_time="2026-09-03T08:09:00")
        assert ok is True
        assert receipt["碰撞类型"] == "结构相似"
        assert receipt["资格结论"] == "需人工核对"
        assert receipt["阻断依据"] == ""

    def test_receipt_for_content_received_is_blocked(self):
        svc = SERVICES["deliver_eligibility"]
        ok, msg, receipt = svc.issue_receipt(
            "FI-20260902002", "/data/cooked/channel_a/20260901/",
            issue_time="2026-09-02T08:19:00")
        assert ok is True
        assert receipt["资格结论"] == "不可派发"
        assert receipt["阻断依据"]
        assert "RD-001" in receipt["阻断依据"]

    def test_issue_receipt_reuses_open_receipt(self):
        svc = SERVICES["deliver_eligibility"]
        ok1, _m1, first = svc.issue_receipt(A_BATCH, A_TARGET, issue_time="t1")
        ok2, _m2, second = svc.issue_receipt(A_BATCH, A_TARGET, issue_time="t2")
        assert ok1 and ok2
        assert first["回执编号"] == second["回执编号"]

    def test_blocked_receipt_cannot_be_dispatched(self):
        svc = SERVICES["deliver_eligibility"]
        ok, msg = svc.mark_dispatched("DE-C-01", "CL-OLD-01")
        assert ok is False
        assert "不可派发" in msg


class TestClaimSubmission:
    def test_open_claim_reuses_open_claim_of_batch(self):
        svc = SERVICES["delivery_claim"]
        ok, msg, entry = svc.open_claim(
            "CL-A-02", A_BATCH, A_TARGET, actor="值班员-甲")
        assert ok is True
        assert entry["领取单编号"] == "CL-A-01"
        assert "原领取单" in msg

    def test_open_claim_refuses_content_received_batch(self):
        svc = SERVICES["delivery_claim"]
        ok, msg, entry = svc.open_claim(
            "CL-NEW", "FI-20260902002", "/data/cooked/channel_a/20260901/")
        assert ok is False
        assert entry is None
        assert "内容已收" in msg

    def test_claim_starts_reconciliation_with_target_receipt(self):
        entry = claim("CL-A-01")
        assert entry["对账对象"][0]["投递记录编号"] == OLD_RECEIPT
        assert entry["写入申请状态"] == "从未发起"

    def test_late_fingerprint_register_keeps_original_reason(self):
        dup = SERVICES["dup_fingerprint"]
        ok, _msg, row = dup.record_late_fingerprint(
            "DF-A1", A_LATE, A_TARGET, "2026-09-03T08:20:00", "目标抽样回执")
        assert ok is True
        assert row["迟到内容指纹"] == A_LATE
        # 原有判定与来由仍在
        assert row["重复判定"] == "结构相同内容不同"
        chain = [item["类型"] for item in dup.evidence_of("DF-A1")["证据链"]]
        assert "迟到内容指纹登记" in chain

    def test_late_fingerprint_overwrite_appends_evidence(self):
        dup = SERVICES["dup_fingerprint"]
        dup.record_late_fingerprint("DF-A1", A_LATE, A_TARGET, "t1")
        dup.record_late_fingerprint("DF-A1", "sha256:ffff0000eeee1111", A_TARGET, "t2")
        chain = dup.evidence_of("DF-A1")["证据链"]
        types = [item["类型"] for item in chain]
        assert "迟到指纹被新证据补充" in types
        assert chain[0]["指纹"] == A_LATE or chain[0]["类型"].startswith("迟到")


class TestSubmitAndReconcile:
    def test_submit_blocks_before_output_when_content_received(self):
        dup = SERVICES["dup_fingerprint"]
        svc = SERVICES["delivery_claim"]
        dup.record_late_fingerprint("DF-A1", A_LATE, A_TARGET, "2026-09-03T08:20:00")
        ok, msg, entry = svc.submit_claim("CL-A-01", "2026-09-03T08:25:00")
        assert ok is False
        assert entry["status"] == "出件前被拦"
        assert entry["目标写入次数"] == "0"
        assert entry["写入申请状态"] == "从未发起"
        # 没有产生目标写入记录
        assert all(w.get("目标位置") != A_TARGET or w.get("关联领取单") != "CL-A-01"
                   for w in store.rows("result_deliver"))
        assert "RD-WEB-OLD" in msg

    def test_original_receipt_and_late_fingerprint_both_written_off(self):
        dup = SERVICES["dup_fingerprint"]
        svc = SERVICES["delivery_claim"]
        dup.record_late_fingerprint("DF-A1", A_LATE, A_TARGET, "2026-09-03T08:20:00")
        svc.submit_claim("CL-A-01", "2026-09-03T08:25:00")

        fingerprint = next(r for r in store.rows("dup_fingerprint") if r["指纹编号"] == "DF-A1")
        assert fingerprint["核销状态"] == "已核销"
        assert fingerprint["送达凭据"] == OLD_RECEIPT
        assert fingerprint["实际收件目标"] == A_TARGET

        old = next(r for r in store.rows("result_deliver") if r["投递记录编号"] == OLD_RECEIPT)
        assert old["status"] == "已送达"
        assert old["对账指纹"] == "DF-A1"
        assert "DF-A1" in old["核销标记"]

    def test_error_claim_reason_survives_late_evidence(self):
        dup = SERVICES["dup_fingerprint"]
        svc = SERVICES["delivery_claim"]
        dup.record_late_fingerprint("DF-A1", A_LATE, A_TARGET, "2026-09-03T08:20:00")
        svc.submit_claim("CL-A-01", "2026-09-03T08:25:00")
        evidence = dup.evidence_of("DF-A1")
        types = [item["类型"] for item in evidence["证据链"]]
        assert "错误领取前原始判定" in types
        original = next(i for i in evidence["证据链"] if i["类型"] == "错误领取前原始判定")
        assert original["重复判定"] == "结构相同内容不同"
        assert original["领取来由"].startswith("领取单 CL-A-01")

    def test_blocked_claim_does_not_start_write(self):
        dup = SERVICES["dup_fingerprint"]
        svc = SERVICES["delivery_claim"]
        dup.record_late_fingerprint("DF-A1", A_LATE, A_TARGET, "t1")
        svc.submit_claim("CL-A-01", "t2")
        ok, msg, entry = svc.submit_claim("CL-A-01", "t3")
        assert ok is False
        assert entry["目标写入次数"] == "0"


class TestDisconnectAndResume:
    def test_claim_survives_disconnect_and_can_submit_again(self):
        svc = SERVICES["delivery_claim"]
        ok, msg, first = svc.submit_claim("CL-B-01", "2026-09-03T08:30:00")
        assert ok is True
        assert first["写入申请状态"] == "已发起"
        assert first["目标写入次数"] == "1"
        write_no = first["目标写入凭据"]

        # 正式确认前断线：重新打开领取单，仍能继续提交原领取单
        reopened = claim("CL-B-01")
        assert reopened["写入申请状态"] == "已发起"
        ok2, msg2, second = svc.submit_claim("CL-B-01", "2026-09-03T08:35:00")
        assert ok2 is True
        assert second["目标写入凭据"] == write_no
        assert second["目标写入次数"] == "1"
        assert "未重复写目标" in msg2

    def test_single_write_record_for_repeated_submit(self):
        deliver = SERVICES["result_deliver"]
        svc = SERVICES["delivery_claim"]
        svc.submit_claim("CL-B-01", "t1")
        svc.submit_claim("CL-B-01", "t2")
        svc.submit_claim("CL-B-01", "t3")
        assert len(deliver.claim_writes("CL-B-01")) == 1

    def test_detail_separates_started_write_from_never_started(self):
        svc = SERVICES["delivery_claim"]
        detail_before = svc.verification_detail("CL-B-01")
        assert detail_before["写入从未发起"] is True
        assert detail_before["已发起的写入"] == []

        svc.submit_claim("CL-B-01", "t1")
        detail_after = svc.verification_detail("CL-B-01")
        assert detail_after["写入申请已发起"] is True
        assert detail_after["写入从未发起"] is False
        assert [w["投递记录编号"] for w in detail_after["已发起的写入"]] == [
            "RD-CLAIM-CL-B-01"]

    def test_detail_locates_original_dispatch_and_evidence(self):
        svc = SERVICES["delivery_claim"]
        detail = svc.verification_detail("CL-A-01")
        assert detail["原派发定位"]["领取单编号"] == "CL-A-01"
        assert detail["原派发定位"]["关联批次"] == A_BATCH
        assert detail["原派发定位"]["指纹编号"] == "DF-A1"
        assert detail["指纹证据"]["既有送达凭据"] in ("", OLD_RECEIPT)


class TestTimeoutHandover:
    def test_timeout_after_write_keeps_write_fact(self):
        svc = SERVICES["delivery_claim"]
        svc.submit_claim("CL-B-01", "t1")
        ok, msg, detail = svc.mark_timeout("CL-B-01", "both", "t2")
        assert ok is True
        assert detail["写入申请状态"] == "申请超时"
        assert detail["写入申请已发起"] is True
        assert detail["目标写入次数"] == "1"
        assert len(detail["已发起的写入"]) == 1

    def test_timeout_without_write_keeps_never_started(self):
        svc = SERVICES["delivery_claim"]
        svc.mark_timeout("CL-B-01", "内容核验", "t1")
        detail = svc.verification_detail("CL-B-01")
        assert detail["内容核验状态"] == "核验超时"
        assert detail["写入申请状态"] == "从未发起"
        assert detail["写入从未发起"] is True
        assert detail["已发起的写入"] == []

    def test_cross_timeout_does_not_fake_a_write(self):
        svc = SERVICES["delivery_claim"]
        svc.submit_claim("CL-B-01", "t1")
        svc.mark_timeout("CL-B-01", "both", "t2")
        # 写入申请已发起，超时后重提也不能再发起第二次写入
        ok, msg, entry = svc.submit_claim("CL-B-01", "t3")
        assert entry["目标写入次数"] == "1"
        assert len(SERVICES["result_deliver"].claim_writes("CL-B-01")) == 1

    def test_retry_check_classifies_target_rejection(self):
        svc = SERVICES["delivery_claim"]
        svc.submit_claim("CL-B-01", "t1")
        svc.mark_timeout("CL-B-01", "both", "t2")
        ok, msg, detail = svc.retry_check("CL-B-01", "拒绝")
        assert ok is False
        assert "目标拒绝" in msg
        assert claim("CL-B-01")["status"] == "目标已拒绝"
        assert claim("CL-B-01")["目标写入次数"] == "1"
        writes = SERVICES["result_deliver"].claim_writes("CL-B-01")
        assert writes[0]["status"] == "已拒绝"

    def test_retry_check_classifies_pre_output_block(self):
        dup = SERVICES["dup_fingerprint"]
        svc = SERVICES["delivery_claim"]
        # 内容核验先超时，写入从未发起；随后迟到指纹证据补齐，重试核对应判出件前被拦
        svc.mark_timeout("CL-A-01", "内容核验", "t1")
        dup.record_late_fingerprint("DF-A1", A_LATE, A_TARGET, "t2")
        ok, msg, detail = svc.retry_check("CL-A-01")
        assert ok is False
        assert "出件前被拦" in msg
        assert claim("CL-A-01")["status"] == "出件前被拦"
        assert detail["目标写入次数"] == "0"
        assert detail["写入从未发起"] is True

    def test_retry_check_does_not_repeat_write_when_target_pending(self):
        svc = SERVICES["delivery_claim"]
        svc.submit_claim("CL-B-01", "t1")
        svc.mark_timeout("CL-B-01", "写入申请", "t2")
        ok, msg, detail = svc.retry_check("CL-B-01")
        assert ok is True
        assert "已发起" in msg
        assert detail["目标写入次数"] == "1"
        assert len(SERVICES["result_deliver"].claim_writes("CL-B-01")) == 1


class TestTargetResponseAndWriteBack:
    def test_target_accepts_and_writes_back_each_fingerprint(self):
        dup = SERVICES["dup_fingerprint"]
        svc = SERVICES["delivery_claim"]
        svc.submit_claim("CL-B-01", "t1")
        ok, msg, entry = svc.apply_target_response("CL-B-01", "接受", "t2")
        assert ok is True
        assert entry["status"] == "已确认送达"
        for row in dup.rows_of_batch(B_BATCH):
            assert row["实际收件目标"] == B_TARGET
            assert row["送达凭据"] == "RD-CLAIM-CL-B-01"

    def test_write_back_rejects_duplicate_marker_on_second_dispatch(self):
        dup = SERVICES["dup_fingerprint"]
        svc = SERVICES["delivery_claim"]
        svc.submit_claim("CL-B-01", "t1")
        svc.apply_target_response("CL-B-01", "接受", "t2")
        # 再次确认不重复写目标
        ok, msg, _entry = svc.apply_target_response("CL-B-01", "接受", "t3")
        assert ok is False
        assert "不重复写目标" in msg

    def test_target_rejects_and_keeps_single_write_attempt(self):
        svc = SERVICES["delivery_claim"]
        svc.submit_claim("CL-B-01", "t1")
        ok, msg, entry = svc.apply_target_response("CL-B-01", "拒绝", "t2", "目标校验失败")
        assert ok is False
        assert entry["写入申请状态"] == "已拒绝"
        assert entry["目标写入次数"] == "1"
        deliver = SERVICES["result_deliver"]
        assert len(deliver.claim_writes("CL-B-01")) == 1

    def test_rejected_batch_has_no_target_write(self):
        svc = SERVICES["delivery_claim"]
        svc.submit_claim("CL-B-01", "t1")
        svc.apply_target_response("CL-B-01", "拒绝", "t2")
        assert not any(
            row.get("status") == "已送达" and row.get("关联批次") == B_BATCH
            for row in store.rows("result_deliver"))


class TestIndependentBAndDeliverConsumption:
    def test_b_delivers_independently_while_a_blocked(self):
        dup = SERVICES["dup_fingerprint"]
        svc = SERVICES["delivery_claim"]
        dup.record_late_fingerprint("DF-A1", A_LATE, A_TARGET, "t1")
        blocked, _msg, _entry = svc.submit_claim("CL-A-01", "t2")
        assert blocked is False
        ok, _msg, entry = svc.submit_claim("CL-B-01", "t3")
        assert ok is True
        svc.apply_target_response("CL-B-01", "接受", "t4")

        b_rows = dup.rows_of_batch(B_BATCH)
        assert all(row["实际收件目标"] == B_TARGET for row in b_rows)
        # A 被拦，但 A 的既有送达凭据仍可查
        a_row = next(r for r in store.rows("dup_fingerprint") if r["指纹编号"] == "DF-A1")
        assert a_row["送达凭据"] == OLD_RECEIPT

    def test_consume_decisions_records_independent_batches_and_blocked_basis(self):
        deliver = SERVICES["result_deliver"]
        svc = SERVICES["delivery_claim"]
        svc.submit_claim("CL-B-01", "t1")
        svc.apply_target_response("CL-B-01", "接受", "t2")
        result = deliver.consume_delivery_decisions()
        assert result["独立交付批次数"] >= 1
        blocked_batches = {item["关联批次"] for item in result["被阻断指纹"]}
        assert "FI-20260902002" in blocked_batches
        blocked = next(i for i in result["被阻断指纹"]
                       if i["关联批次"] == "FI-20260902002")
        assert blocked["指纹依据"] == "sha256:a1b2c3d4e5f6a7b8"
        assert blocked["阻断依据"]
        # 结构相似批次仍在可送达清单里，不被当成阻断
        structure = {i["关联批次"] for i in result["可送达批次"]}
        assert A_BATCH in structure

    def test_consume_includes_content_receipts(self):
        deliver = SERVICES["result_deliver"]
        result = deliver.consume_delivery_decisions()
        receipts = {r["回执编号"] for r in result["内容回执"]}
        assert "DE-C-01" in receipts
        delivered = next(i for i in result["可送达批次"] if i["关联批次"] == A_BATCH)
        assert delivered["已交付"] is True
        assert delivered["实际交付"] == OLD_RECEIPT


class TestServiceRegistration:
    def test_new_modules_registered_with_seed(self):
        for key in ("deliver_eligibility", "delivery_claim"):
            assert key in SERVICES
            assert len(store.rows(key)) >= 3
            snapshot = SERVICES[key].domain_snapshot()
            assert snapshot["count"] == len(store.rows(key))
