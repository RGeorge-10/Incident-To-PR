from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
ServiceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=63,
                                                pattern=r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")]


class IncidentCreate(BaseModel):
    service: ServiceName
    summary: ShortText
    source: Literal["manual", "alertmanager"] = "manual"
    labels: dict[str, Any] = Field(default_factory=dict)

    @field_validator("labels")
    @classmethod
    def bound_labels(cls, labels: dict[str, Any]) -> dict[str, Any]:
        if len(labels) > 32:
            raise ValueError("At most 32 incident labels are allowed")
        cleaned: dict[str, Any] = {}
        for key, value in labels.items():
            if not key or len(key) > 100:
                raise ValueError("Incident label names must be 1-100 characters")
            if value is None:
                continue
            if not isinstance(value, (str, int, float, bool)):
                # pydantic reports ValueError as a 422; a TypeError would surface as a 500.
                raise ValueError("Incident label values must be scalar text or numbers")  # noqa: TRY004
            rendered = str(value)
            if len(rendered) > 500:
                raise ValueError("Incident label values cannot exceed 500 characters")
            cleaned[key] = value
        return cleaned


class ReviewRequest(BaseModel):
    decision: Literal["approve_pr", "reject"]
    reviewer: ShortText
    comment: str = Field(default="", max_length=2000)


class EscalateRequest(BaseModel):
    reviewer: ShortText
    comment: str = Field(default="", max_length=2000)


class AlertmanagerPayload(BaseModel):
    receiver: str | None = Field(default=None, max_length=200)
    status: str = Field(default="firing", max_length=32)
    alerts: list[dict[str, Any]] = Field(default_factory=list, max_length=50)


class RepositoryConfigUpdate(BaseModel):
    code_repository_url: str = Field(min_length=1, max_length=500)
    gitops_repository_url: str = Field(default="", max_length=500)
    code_context_files: list[str] | None = Field(default=None, max_length=32)
    code_allowed_paths: list[str] | None = Field(default=None, max_length=32)
    infra_context_files: list[str] | None = Field(default=None, max_length=32)
    infra_allowed_paths: list[str] | None = Field(default=None, max_length=32)


class MonitorConfigUpdate(BaseModel):
    enabled: bool
    auto_analyze: bool = False


class SessionModelUpdate(BaseModel):
    model: str = Field(min_length=3, max_length=120, pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.:/-]+$")
    api_key: str = Field(min_length=8, max_length=400)


class GitHubDashboardSetup(BaseModel):
    app_id: str = Field(min_length=1, max_length=40, pattern=r"^[0-9]+$")
    app_slug: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9-]+$")
    client_id: str = Field(min_length=1, max_length=100)
    client_secret: str = Field(min_length=8, max_length=400)
    private_key_pem: str = Field(min_length=100, max_length=20000)
    public_url: str = Field(min_length=8, max_length=500)
    setup_token: str = Field(default="", max_length=500)


class GitHubOAuthCredentialUpdate(BaseModel):
    client_id: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9]+$")
    client_secret: str = Field(min_length=8, max_length=400)
    setup_token: str = Field(default="", max_length=500)


class ConnectionSettingsUpdate(BaseModel):
    model: str = Field(default="", max_length=120)
    api_key: str = Field(default="", max_length=400)
    api_base: str = Field(default="", max_length=500)
    prometheus_url: str = Field(default="", max_length=500)
    loki_url: str = Field(default="", max_length=500)
    argocd_url: str = Field(default="", max_length=500)
    argocd_application: str = Field(default="online-boutique", max_length=200)
    argocd_token: str = Field(default="", max_length=4000)
    alertmanager_webhook_token: str = Field(default="", max_length=4000)


class KillSwitchUpdate(BaseModel):
    on: bool
    reviewer: ShortText = "operator"
