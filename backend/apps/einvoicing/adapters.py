"""Submission adapters: a sandbox mock and a documented live stub.

The live adapter is deliberately unimplemented: the tax authority requires a
registered client id/secret and a signing certificate issued to the taxpayer,
and neither exists in this environment. It raises instead of pretending.
"""
import os
import uuid
from dataclasses import dataclass, field


@dataclass
class SubmissionResult:
    accepted: bool
    submission_uuid: str = ""
    eta_uuid: str = ""
    long_id: str = ""
    error: str = ""
    details: dict = field(default_factory=dict)


class BaseAdapter:
    name = "base"

    def submit(self, payload: dict) -> SubmissionResult:  # pragma: no cover - interface
        raise NotImplementedError


class SandboxAdapter(BaseAdapter):
    """Accepts everything, generates 26-character ids like the real service."""
    name = "sandbox"

    def __init__(self, reject_reason: str = ""):
        self.reject_reason = reject_reason

    def submit(self, payload: dict) -> SubmissionResult:
        if self.reject_reason:
            return SubmissionResult(accepted=False, error=self.reject_reason,
                                    details={"validationSteps": [{"name": "structure",
                                                                  "status": "Invalid"}]})
        return SubmissionResult(
            accepted=True,
            submission_uuid=uuid.uuid4().hex[:26].upper(),
            eta_uuid=uuid.uuid4().hex[:26].upper(),
            long_id=(uuid.uuid4().hex + uuid.uuid4().hex)[:42].upper(),
        )


class LiveAdapter(BaseAdapter):
    """Real ETA endpoint: POST /api/v1.0/documentsubmissions/ over HTTPS."""
    name = "live"

    def __init__(self):
        self.client_id = os.environ.get("NAWAH_ETA_CLIENT_ID", "")
        self.client_secret = os.environ.get("NAWAH_ETA_CLIENT_SECRET", "")
        self.signing_certificate = os.environ.get("NAWAH_ETA_CERT_PATH", "")

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret and self.signing_certificate)

    def submit(self, payload: dict) -> SubmissionResult:
        if not self.configured:
            return SubmissionResult(
                accepted=False,
                error="بيانات اعتماد مصلحة الضرائب غير مضبوطة (client id/secret وشهادة التوقيع).",
            )
        raise NotImplementedError(
            "الإرسال الحقيقي يحتاج توقيع المستند بالشهادة وضبط عنوان الخدمة؛ لم يُنفّذ بعد."
        )


def adapter_for(profile) -> BaseAdapter:
    if profile.environment == "production":
        return LiveAdapter()
    return SandboxAdapter()
