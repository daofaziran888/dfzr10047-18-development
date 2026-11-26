"""送达决策接口：可送达批次清单、领取单提交/续提、接手详情与结果投递消费。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.schemas import ActionResult
from app.services import SERVICES

router = APIRouter(prefix="/api/delivery", tags=["送达决策"])


class OpenClaimPayload(BaseModel):
    claim_no: str
    intake_batch: str
    target_path: str
    receipt_no: str = ""
    actor: str = ""


class SubmitPayload(BaseModel):
    actor: str = ""
    remark: str | None = None


class TimeoutPayload(BaseModel):
    stage: str = "both"


class TargetResponsePayload(BaseModel):
    decision: str
    detail: str = ""


class LateFingerprintPayload(BaseModel):
    content_fingerprint: str
    target_path: str = ""
    evidence_ref: str = ""


class IssueReceiptPayload(BaseModel):
    intake_batch: str
    target_path: str
    claim_no: str = ""
    fingerprint_no: str = ""


def _dup():
    return SERVICES["dup_fingerprint"]


def _receipt():
    return SERVICES["deliver_eligibility"]


def _claim():
    return SERVICES["delivery_claim"]


@router.get("/eligible-batches")
def eligible_batches(collision_type: str | None = Query(default=None)) -> dict[str, Any]:
    """可送达批次清单：collision_type 取 结构相似 / 内容已收 / 无碰撞。"""
    try:
        items = _dup().deliverable_batches(collision_type)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return {"items": items, "total": len(items), "collision_type": collision_type or ""}


@router.get("/evidence/{fingerprint_no}")
def fingerprint_evidence(fingerprint_no: str) -> dict[str, Any]:
    evidence = _dup().evidence_of(fingerprint_no)
    if evidence is None:
        raise HTTPException(status_code=404, detail=f"指纹记录 {fingerprint_no} 不存在")
    return evidence


@router.post("/fingerprints/{fingerprint_no}/late", response_model=ActionResult)
def register_late_fingerprint(fingerprint_no: str,
                              payload: LateFingerprintPayload) -> ActionResult:
    ok, message, row = _dup().record_late_fingerprint(
        fingerprint_no, payload.content_fingerprint, payload.target_path,
        observed_at=datetime.now().isoformat(timespec="seconds"),
        evidence_ref=payload.evidence_ref)
    return ActionResult(ok=ok, message=message, entry=row)


@router.post("/receipts", response_model=ActionResult)
def issue_receipt(payload: IssueReceiptPayload) -> ActionResult:
    ok, message, entry = _receipt().issue_receipt(
        payload.intake_batch, payload.target_path,
        claim_no=payload.claim_no, issue_time="", fingerprint_no=payload.fingerprint_no)
    return ActionResult(ok=ok, message=message, entry=entry)


@router.post("/claims", response_model=ActionResult)
def open_claim(payload: OpenClaimPayload) -> ActionResult:
    ok, message, entry = _claim().open_claim(
        payload.claim_no, payload.intake_batch, payload.target_path,
        receipt_no=payload.receipt_no, actor=payload.actor)
    return ActionResult(ok=ok, message=message, entry=entry)


@router.get("/claims/{claim_no}/detail")
def claim_detail(claim_no: str) -> dict[str, Any]:
    detail = _claim().verification_detail(claim_no)
    if not detail:
        raise HTTPException(status_code=404, detail=f"领取单 {claim_no} 不存在")
    return detail


@router.post("/claims/{claim_no}/submit", response_model=ActionResult)
def submit_claim(claim_no: str, payload: SubmitPayload) -> ActionResult:
    ok, message, entry = _claim().submit_claim(claim_no, actor=payload.actor)
    return ActionResult(ok=ok, message=message, entry=entry)


@router.post("/claims/{claim_no}/retry-check", response_model=ActionResult)
def retry_check(claim_no: str) -> ActionResult:
    ok, message, _detail = _claim().retry_check(claim_no)
    return ActionResult(ok=ok, message=message, entry=_claim()._find(claim_no))


@router.post("/claims/{claim_no}/timeout", response_model=ActionResult)
def mark_timeout(claim_no: str, payload: TimeoutPayload) -> ActionResult:
    ok, message, _detail = _claim().mark_timeout(claim_no, stage=payload.stage)
    return ActionResult(ok=ok, message=message, entry=_claim()._find(claim_no))


@router.post("/claims/{claim_no}/target-response", response_model=ActionResult)
def target_response(claim_no: str, payload: TargetResponsePayload) -> ActionResult:
    ok, message, entry = _claim().apply_target_response(
        claim_no, payload.decision, detail=payload.detail)
    return ActionResult(ok=ok, message=message, entry=entry)


@router.get("/decisions")
def deliver_decisions(target_path: str = Query(default="")) -> dict[str, Any]:
    """结果投递消费可送达清单与已有内容回执，返回实际交付与阻断指纹依据。"""
    return SERVICES["result_deliver"].consume_delivery_decisions(target_path or "")
