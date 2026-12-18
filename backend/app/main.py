from __future__ import annotations

import asyncio
import hmac
import logging
import os
import re
import secrets
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response

from .config import settings
from .connection_settings import (
    connection_settings_snapshot,
    connection_value,
    save_connections,
)
from .dashboard_auth import (
    DashboardAuthError,
    discard_user_access_token,
    exchange_code_for_login,
    issue_session,
    new_oauth_state,
    oauth_authorize_url,
    session_login,
    user_access_token,
)
from .database import (
    TERMINAL_STATUSES,
    add_event,
    consume_github_install_state,
    count_open_incidents,
    create_github_install_state,
    create_incident,
    current_owner,
    find_open_incident,
    get_app_setting,
    get_incident,
    init_db,
    list_events,
    list_incidents,
    recover_interrupted_analyses,
    reset_current_owner,
    save_incident,
    set_app_settings,
    set_current_owner,
)
from .integrations.argocd import application_status
from .integrations.github import GitHubClient, GitHubError
from .integrations.github_app import GitHubAppError, github_app_auth
from .integrations.github_app import installation_id as github_installation_id
from .integrations.github_app import is_configured as github_app_configured
from .integrations.slo import slo_window
from .integrations.telemetry import (
    integration_status,
    prometheus_fleet,
    prometheus_health,
    prometheus_health_window,
)
from .schemas import (
    AlertmanagerPayload,
    ConnectionSettingsUpdate,
    EscalateRequest,
    GitHubDashboardSetup,
    GitHubOAuthCredentialUpdate,
    IncidentCreate,
    KillSwitchUpdate,
    MonitorConfigUpdate,
    RepositoryConfigUpdate,
    ReviewRequest,
    SessionModelUpdate,
)
from .services import budget, monitor, workflow
from .services.incident_ops import (
    ANALYZABLE_STATUSES,
    start_analysis,
    stop_all_analyses,
    wait_for_background_analyses,
)
from .services.monitor import monitor_loop
from .services.policy import (
    MAX_REPLICAS,
    MIN_REPLICAS,
    RULE_VERSION,
    RULES,
    validate_revert,
)
from .services.runtime_config import (
    SERVICE_NAME,
    active_repository_context,
    auto_monitor_config,
    clean_repository_paths,
    code_base_branch,
    for_service,
    gitops_base_branch,
    normalize_github_repository,
    repository_config,
    repository_context_profile,
    save_repository_context_profile,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    recovered = recover_interrupted_analyses()
    if recovered:
        logger.warning("Marked %s interrupted analysis run(s) as failed after restart", recovered)
    monitor_task = asyncio.create_task(monitor_loop())
    try:
        yield
    finally:
        monitor_task.cancel()
        try:
            await monitor_task
        except asyncio.CancelledError:
            pass
        await wait_for_background_analyses()


logger = logging.getLogger(__name__)
app = FastAPI(title="Incident-to-PR API", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=sorted({settings.frontend_origin, "http://localhost:3000", "http://127.0.0.1:3000"}), allow_credentials=False,
                   allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"], allow_headers=["Content-Type", "X-Alertmanager-Token"])


def _connection(name: str, fallback: str = "", *, instance: bool = True) -> str:
    return connection_value(name, fallback, instance=instance)


def _dashboard_auth_required() -> bool:
    if settings.simulation:
        return False
    configured = bool(_connection("github_app_client_id", settings.github_app_client_id)
                      or _connection("github_app_client_secret", settings.github_app_client_secret)
                      or settings.dashboard_allowed_github_users)
    public_host = (urlsplit(_connection("app_public_url", settings.app_public_url)).hostname or "").lower()
    remotely_reachable = public_host not in {"localhost", "127.0.0.1", "::1"}
    return configured or remotely_reachable or settings.app_env.lower() in {"production", "staging"}


def _oauth_configured() -> bool:
    return bool(_connection("github_app_client_id", settings.github_app_client_id)
                and _connection("github_app_client_secret", settings.github_app_client_secret))


def _is_loopback_public_url() -> bool:
    host = (urlsplit(_connection("app_public_url", settings.app_public_url)).hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "::1"}


def _auth_transport_ready() -> bool:
    return _is_loopback_public_url() or urlsplit(_connection("app_public_url", settings.app_public_url)).scheme == "https"


def _origin(value: str) -> str:
    parsed = urlsplit(value)
    return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")


def _request_host(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-host", "").split(",", 1)[0].strip()
    parsed = urlsplit(f"//{forwarded}") if forwarded else urlsplit(request.url.netloc)
    return (parsed.hostname or "").lower()


@app.get("/api/v1/setup/status")
async def setup_status(request: Request) -> dict[str, Any]:
    ready = _oauth_configured() and github_app_configured()
    request_host = _request_host(request)
    remote_request = request_host not in {"localhost", "127.0.0.1", "::1"}
    local_token = bool(settings.github_token) and not _dashboard_auth_required()
    return {"setup_required": not settings.simulation and not ready and not local_token,
            "github_app_configured": github_app_configured(),
            "remote_setup_token_required": remote_request or not _is_loopback_public_url()}


@app.put("/api/v1/setup/github")
async def setup_github_app(payload: GitHubDashboardSetup, request: Request) -> dict[str, Any]:
    if _oauth_configured() and github_app_configured():
        raise HTTPException(409, "GitHub sign-in is already configured; first-run setup is locked")
    try:
        if int(request.headers.get("content-length", "0")) > 25000:
            raise HTTPException(413, "GitHub setup payload exceeds the 25 KB limit")
    except ValueError:
        raise HTTPException(400, "Invalid Content-Length header")
    expected = os.getenv("DASHBOARD_SETUP_TOKEN", "")
    parsed = urlsplit(payload.public_url)
    public_host = (parsed.hostname or "").lower()
    request_host = _request_host(request)
    remote_setup = (public_host not in {"localhost", "127.0.0.1", "::1"}
                    or request_host not in {"localhost", "127.0.0.1", "::1"})
    if remote_setup and (not expected or not hmac.compare_digest(payload.setup_token, expected)):
        raise HTTPException(403, "Remote first-run setup requires the operator bootstrap token")
    origin = request.headers.get("origin")
    if not origin or _origin(origin) != _origin(payload.public_url):
        raise HTTPException(403, "Open the dashboard from the same origin entered as its public URL")
    if (parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.path not in {"", "/"}
            or parsed.query or parsed.fragment or parsed.username or parsed.password):
        raise HTTPException(422, "Public URL must be an origin such as https://incident.example.com")
    if (parsed.hostname or "").lower() not in {"localhost", "127.0.0.1", "::1"} and parsed.scheme != "https":
        raise HTTPException(422, "Remote dashboards must use HTTPS")
    try:
        key = serialization.load_pem_private_key(payload.private_key_pem.encode("utf-8"), password=None)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "The uploaded PEM is not a valid unencrypted private key") from exc
    if not isinstance(key, RSAPrivateKey):
        raise HTTPException(422, "GitHub App private key must be an RSA private key")
    save_connections({"github_app_id": payload.app_id, "github_app_slug": payload.app_slug,
                      "github_app_client_id": payload.client_id,
                      "github_app_client_secret": payload.client_secret,
                      "github_app_private_key": payload.private_key_pem,
                      "app_public_url": payload.public_url.rstrip("/")}, instance=True)
    from .integrations.github_app import clear_private_key_cache
    clear_private_key_cache()
    return {"github_app_configured": github_app_configured(), "oauth_ready": _oauth_configured()}


@app.put("/api/v1/setup/github/credentials")
async def update_github_oauth_credentials(payload: GitHubOAuthCredentialUpdate,
                                         request: Request) -> dict[str, bool]:
    if not github_app_configured():
        raise HTTPException(409, "Complete first-run GitHub App setup before updating OAuth credentials")
    public_url = _connection("app_public_url", settings.app_public_url)
    origin = request.headers.get("origin", "")
    if not origin or _origin(origin) != _origin(public_url):
        raise HTTPException(403, "Open the dashboard from its configured public origin")
    public_host = (urlsplit(public_url).hostname or "").lower()
    request_host = _request_host(request)
    remote_setup = (public_host not in {"localhost", "127.0.0.1", "::1"}
                    or request_host not in {"localhost", "127.0.0.1", "::1"})
    expected = os.getenv("DASHBOARD_SETUP_TOKEN", "")
    if remote_setup and (not expected or not hmac.compare_digest(payload.setup_token, expected)):
        raise HTTPException(403, "Remote OAuth credential updates require the operator bootstrap token")
    save_connections({"github_app_client_id": payload.client_id,
                      "github_app_client_secret": payload.client_secret}, instance=True)
    return {"saved": True, "sign_in_again": True}


@app.middleware("http")
async def protect_dashboard_api(request: Request, call_next):
    path = request.url.path
    public_paths = {"/api/v1/health", "/api/v1/auth/session", "/api/v1/auth/github/start",
                    "/api/v1/auth/github/callback", "/api/v1/webhooks/alertmanager"}
    if path in {"/api/v1/setup/status", "/api/v1/setup/github"}:
        return await call_next(request)
    if not path.startswith("/api/v1/") or path in public_paths or request.method == "OPTIONS":
        return await call_next(request)
    if _dashboard_auth_required():
        if not _oauth_configured():
            return JSONResponse({"detail": "Dashboard access is locked: configure GitHub App OAuth client credentials"}, status_code=503)
        login = session_login(request.cookies.get("incident_to_pr_session"))
        if not login:
            return JSONResponse({"detail": "Sign in with an allowed GitHub account to use this dashboard"}, status_code=401)
        request.state.github_user = login
        owner_token = set_current_owner(login)
    else:
        request.state.github_user = None
        owner_token = set_current_owner(None)
    try:
        if _dashboard_auth_required():
            origin = request.headers.get("origin")
            trusted_origins = {_origin(settings.frontend_origin), _origin(_connection("app_public_url", settings.app_public_url)),
                               "http://localhost:3000", "http://127.0.0.1:3000"}
            if request.method in {"POST", "PUT", "PATCH", "DELETE"} and origin and _origin(origin) not in trusted_origins:
                return JSONResponse({"detail": "Request origin is not allowed"}, status_code=403)
        return await call_next(request)
    finally:
        reset_current_owner(owner_token)


def _get_or_404(incident_id: str) -> dict[str, Any]:
    incident = get_incident(incident_id)
    if not incident:
        raise HTTPException(404, "Incident not found")
    return incident


@app.get("/api/v1/health")
async def health() -> dict[str, Any]:
    return {"ok": True, "service": "incident-to-pr-api", "environment": settings.app_env,
            "simulation": settings.simulation}


@app.get("/api/v1/auth/session")
async def auth_session(request: Request) -> dict[str, Any]:
    login = session_login(request.cookies.get("incident_to_pr_session"))
    required = _dashboard_auth_required()
    return {"required": required, "authenticated": not required or bool(login), "login": login,
            "oauth_ready": _oauth_configured() and github_app_configured() and _auth_transport_ready()}


@app.get("/api/v1/configuration/connections")
async def get_connection_configuration() -> dict[str, Any]:
    model, _, _ = workflow.active_model()
    snapshot = connection_settings_snapshot()
    snapshot["model"] = model
    snapshot["llm_api_key_configured"] = bool(workflow.active_model()[1])
    return snapshot


@app.put("/api/v1/configuration/connections")
async def update_connection_configuration(payload: ConnectionSettingsUpdate) -> dict[str, Any]:
    values = {"llm_model": payload.model.strip(), "llm_api_base": payload.api_base.strip(),
              "prometheus_url": payload.prometheus_url.strip().rstrip("/"),
              "loki_url": payload.loki_url.strip().rstrip("/"),
              "argocd_url": payload.argocd_url.strip().rstrip("/"),
              "argocd_application": payload.argocd_application.strip()}
    for name in ("prometheus_url", "loki_url", "argocd_url", "llm_api_base"):
        value = values[name]
        if value and (urlsplit(value).scheme not in {"http", "https"} or not urlsplit(value).netloc):
            raise HTTPException(422, f"{name.removeprefix('llm_')} must be an http:// or https:// URL")
    existing_key = connection_value("llm_api_key", settings.llm_api_key)
    if payload.api_key.strip():
        values["llm_api_key"] = payload.api_key.strip()
    elif not existing_key and values["llm_model"]:
        raise HTTPException(422, "Enter an API key before saving a model")
    if payload.argocd_token.strip():
        values["argocd_token"] = payload.argocd_token.strip()
    if payload.alertmanager_webhook_token.strip():
        values["alertmanager_webhook_token"] = payload.alertmanager_webhook_token.strip()
    model = values["llm_model"]
    api_key = payload.api_key.strip() or existing_key
    model_changed = (model != connection_value("llm_model", settings.llm_model)
                     or values["llm_api_base"] != connection_value("llm_api_base", settings.llm_api_base)
                     or bool(payload.api_key.strip()))
    if model_changed and model and api_key:
        try:
            await workflow.check_model(model, api_key, values["llm_api_base"])
        except Exception as exc:
            raise HTTPException(422, f"The provider rejected the test request ({type(exc).__name__}). Check the model id, API base and key.") from exc
    save_connections(values)
    model, api_key, api_base = workflow.active_model()
    return {"saved": True, "model": model or None, "llm_api_key_configured": bool(api_key),
            "llm_api_base": api_base}


@app.get("/api/v1/auth/github/start")
async def github_login_start() -> RedirectResponse:
    if not (_oauth_configured() and github_app_configured()):
        raise HTTPException(503, "Complete first-run GitHub App setup before signing in")
    if not _auth_transport_ready():
        raise HTTPException(503, "Remote dashboard sign-in requires HTTPS; correct the public origin in first-run setup")
    state, verifier, challenge = new_oauth_state()
    create_github_install_state(state, (datetime.now(UTC) + timedelta(minutes=10)).isoformat())
    response = RedirectResponse(oauth_authorize_url(state, challenge), status_code=302)
    secure = _connection("app_public_url", settings.app_public_url).startswith("https://")
    response.set_cookie("github_login_state", state, max_age=600, httponly=True, secure=secure,
                        samesite="lax", path="/api/v1/auth/github")
    response.set_cookie("github_login_verifier", verifier, max_age=600, httponly=True, secure=secure,
                        samesite="lax", path="/api/v1/auth/github")
    return response


@app.get("/api/v1/auth/github/callback")
async def github_login_callback(request: Request, code: str = "", state: str = "", error: str = "") -> RedirectResponse:
    if not state or request.cookies.get("github_login_state") != state:
        raise HTTPException(403, "GitHub sign-in state did not match this browser session")
    if not consume_github_install_state(state):
        raise HTTPException(403, "GitHub sign-in request expired or was already used")
    if error or not code:
        raise HTTPException(400, "GitHub sign-in was not completed")
    verifier = request.cookies.get("github_login_verifier", "")
    try:
        login = await exchange_code_for_login(code, verifier)
    except DashboardAuthError as exc:
        raise HTTPException(403, str(exc)) from exc
    public_url = _connection("app_public_url", settings.app_public_url)
    response = RedirectResponse(f"{public_url}/?github_login=connected", status_code=303)
    secure = public_url.startswith("https://")
    response.set_cookie("incident_to_pr_session", issue_session(login), max_age=8 * 60 * 60,
                        httponly=True, secure=secure, samesite="lax", path="/")
    response.delete_cookie("github_login_state", path="/api/v1/auth/github")
    response.delete_cookie("github_login_verifier", path="/api/v1/auth/github")
    return response


@app.post("/api/v1/auth/logout", status_code=204)
async def logout(request: Request) -> Response:
    login = session_login(request.cookies.get("incident_to_pr_session"))
    if login:
        discard_user_access_token(login)
    response = Response(status_code=204)
    response.delete_cookie("incident_to_pr_session", path="/")
    return response


@app.get("/api/v1/integrations")
async def integrations() -> dict[str, Any]:
    repos = repository_config()
    status, argo = await asyncio.gather(integration_status(), application_status(repos["gitops_repository"] or None))
    repositories = " · ".join(dict.fromkeys(r for r in (repos["code_repository"], repos["gitops_repository"]) if r))
    github_connected = GitHubClient.connected()
    ready = bool(github_connected and repos["code_repository"] and repos["gitops_repository"])
    status["github"].update({"configured": ready, "reachable": ready, "detail": repositories or None,
                             "reason": None if ready else ("GitHub is not connected" if not github_connected
                                                           else "no repository connected")})
    status["argocd"].update({"configured": argo.get("configured", False),
                             "reachable": bool(argo.get("configured") and not argo.get("reason")),
                             "synced": argo.get("synced", False), "healthy": argo.get("healthy", False),
                             "sync_status": argo.get("sync_status"), "health_status": argo.get("health_status"),
                             "reason": argo.get("reason")})
    model, api_key, _ = workflow.active_model()
    status["model"].update({"configured": bool(model and api_key), "reachable": bool(model and api_key),
                            "detail": model or None,
                            "reason": None if model and api_key else "Configure a model provider in Connections & policy"})
    return status


@app.get("/api/v1/configuration")
async def get_configuration() -> dict[str, Any]:
    repos = repository_config()
    monitoring = auto_monitor_config()
    active_model, active_key, _ = workflow.active_model()
    return {"code_repository": repos["code_repository"], "gitops_repository": repos["gitops_repository"],
            "github_token_configured": bool(settings.github_token and current_owner() is None),
            "github_app_configured": github_app_configured(),
            "github_app_connected": bool(github_app_configured() and github_installation_id()),
            "github_connected": GitHubClient.connected(),
            "github_installation_owner": get_app_setting("github_installation_owner", ""),
            "model_configured": bool(active_model and active_key),
            "model": active_model or None,
            "model_source": "session" if workflow.session_model else "configuration",
            "monitoring": {**monitoring, "poll_seconds": monitor.POLL_SECONDS,
                           "consecutive_polls": monitor.CONSECUTIVE_UNHEALTHY_POLLS,
                           "last_poll": monitor.last_poll_for_current_owner()},
            "namespace": settings.k8s_namespace, "base_branch": code_base_branch(),
            "gitops_base_branch": gitops_base_branch(),
            "repository_context": repository_context_profile(repos["code_repository"]),
            "simulation": settings.simulation, "environment": settings.app_env,
            "verification_window_minutes": settings.verification_window_minutes,
            "evidence_max_age_seconds": settings.evidence_max_age_seconds}


@app.put("/api/v1/configuration/model")
async def set_session_model(payload: SessionModelUpdate) -> dict[str, Any]:
    """Simulation lab only: use a real model for this process's lifetime. The key is kept in memory only."""
    if not settings.simulation:
        raise HTTPException(403, "Outside the simulation lab the model is saved under Connections & policy, not as a session model")
    model, api_key = payload.model.strip(), payload.api_key.strip()
    try:
        await workflow.check_model(model, api_key)
    except Exception as exc:
        raise HTTPException(422, f"The provider rejected the test request ({type(exc).__name__}). Check the model id and the key.") from exc
    workflow.session_model.update({"model": model, "api_key": api_key})
    return {"model": model, "model_source": "session"}


@app.delete("/api/v1/configuration/model")
async def clear_session_model() -> dict[str, Any]:
    workflow.session_model.clear()
    return {"model": workflow.active_model()[0] or None, "model_source": "configuration"}


@app.get("/api/v1/fleet")
async def fleet() -> dict[str, Any]:
    return await prometheus_fleet()


@app.put("/api/v1/configuration/repositories")
async def configure_repositories(payload: RepositoryConfigUpdate) -> dict[str, Any]:
    try:
        code_repo = normalize_github_repository(payload.code_repository_url)
        gitops_repo = normalize_github_repository(payload.gitops_repository_url) if payload.gitops_repository_url.strip() else code_repo
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if _dashboard_auth_required() and not GitHubClient.connected():
        raise HTTPException(409, "Connect the GitHub App before selecting repositories for this dashboard account")
    existing_context = repository_context_profile(code_repo)
    try:
        profile: dict[str, Any] = {
            "code_context_files": clean_repository_paths(payload.code_context_files, tuple(existing_context["code_context_files"]), "code_context_files"),
            "code_allowed_paths": clean_repository_paths(payload.code_allowed_paths, tuple(existing_context["code_allowed_paths"]), "code_allowed_paths"),
            "infra_context_files": clean_repository_paths(payload.infra_context_files, tuple(existing_context["infra_context_files"]), "infra_context_files"),
            "infra_allowed_paths": clean_repository_paths(payload.infra_allowed_paths, tuple(existing_context["infra_allowed_paths"]), "infra_allowed_paths"),
        }
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    if GitHubClient.connected():
        try:
            github = GitHubClient()
            code_metadata = await github.get_repository(code_repo)
            gitops_metadata = code_metadata
            if gitops_repo != code_repo:
                gitops_metadata = await github.get_repository(gitops_repo)
        except GitHubError as exc:
            raise HTTPException(422, f"GitHub could not access the selected repository: {exc}") from exc
    else:
        code_metadata = {"default_branch": settings.github_base_branch}
        gitops_metadata = code_metadata
    set_app_settings({"code_repository": code_repo, "gitops_repository": gitops_repo,
                      "code_base_branch": code_metadata.get("default_branch") or settings.github_base_branch,
                      "gitops_base_branch": gitops_metadata.get("default_branch") or settings.github_base_branch})
    if (profile != {key: existing_context[key] for key in profile}
            or existing_context.get("repository_context_customized")):
        profile["code_context_files_customized"] = profile["code_context_files"] != list(settings.code_context_files)
        profile["use_service_context_map"] = (
            not profile["code_context_files_customized"]
            and (code_repo.lower() == "sim-lab/online-boutique" or code_repo.lower().endswith("/microservices-demo")))
        save_repository_context_profile(code_repo, profile)
    return {"code_repository": code_repo, "gitops_repository": gitops_repo,
            "verified": GitHubClient.connected(),
            "github_token_configured": bool(settings.github_token and current_owner() is None),
            "github_connected": GitHubClient.connected()}


@app.get("/api/v1/configuration/repository-context")
async def get_repository_context(code_repository: str) -> dict[str, Any]:
    try:
        repository = normalize_github_repository(code_repository)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if _dashboard_auth_required() and not GitHubClient.connected():
        raise HTTPException(409, "Connect the GitHub App before loading repository context")
    if GitHubClient.connected():
        try:
            await GitHubClient().get_repository(repository)
        except GitHubError as exc:
            raise HTTPException(422, f"GitHub could not access the selected repository: {exc}") from exc
    return repository_context_profile(repository)


@app.get("/api/v1/github/connect")
async def connect_github() -> RedirectResponse:
    if not github_app_configured():
        raise HTTPException(503, "GitHub App is not configured on this self-hosted instance")
    owner = current_owner()
    if owner:
        try:
            configured_app_id = _connection("github_app_id", settings.github_app_id)
            personal_matches = [item for item in await github_app_auth.app_installations()
                                if str(item.get("app_id", "")) == configured_app_id
                                and (item.get("account") or {}).get("type") == "User"
                                and str((item.get("account") or {}).get("login", "")).lower() == owner.lower()]
            matches = personal_matches
            if not matches:
                user_token = user_access_token(owner)
                matches = [item for item in await github_app_auth.user_installations(user_token)
                           if str(item.get("app_id", "")) == configured_app_id]
        except DashboardAuthError as exc:
            raise HTTPException(401, str(exc)) from exc
        except GitHubAppError as exc:
            raise HTTPException(502, str(exc)) from exc
        if len(matches) == 1:
            install_id = str(matches[0].get("id", ""))
            if not install_id.isdigit():
                raise HTTPException(502, "GitHub returned an invalid installation identifier")
            try:
                installation = await github_app_auth.verify_installation(install_id)
            except GitHubAppError as exc:
                raise HTTPException(502, str(exc)) from exc
            if installation["id"] != install_id:
                raise HTTPException(403, "GitHub installation could not be verified")
            set_app_settings({"github_installation_id": install_id,
                              "github_installation_owner": installation["account"]})
            github_app_auth._tokens.clear()
            return RedirectResponse(f"{_connection('app_public_url', settings.app_public_url)}/?github=connected",
                                    status_code=303)
        if len(matches) > 1:
            raise HTTPException(409, "This GitHub App is installed in multiple accounts you can access; select the intended installation in GitHub first")
    state = secrets.token_urlsafe(32)
    create_github_install_state(state, (datetime.now(UTC) + timedelta(minutes=10)).isoformat())
    slug = _connection("github_app_slug", settings.github_app_slug)
    response = RedirectResponse(f"https://github.com/apps/{slug}/installations/new?state={state}",
                                status_code=302)
    response.set_cookie("github_install_state", state, max_age=600, httponly=True, secure=_connection("app_public_url", settings.app_public_url).startswith("https://"),
                        samesite="lax", path="/api/v1/github")
    return response


@app.get("/api/v1/github/callback")
async def github_install_callback(request: Request, state: str = "", installation_id: str = "",
                                  setup_action: str = "") -> RedirectResponse:
    if not state or request.cookies.get("github_install_state") != state:
        raise HTTPException(403, "GitHub connection state did not match this browser session")
    if not consume_github_install_state(state):
        raise HTTPException(403, "GitHub connection request expired or was already used")
    if setup_action not in {"install", "update"} or not installation_id.isdigit():
        raise HTTPException(400, "GitHub did not complete the app installation")
    try:
        installation = await github_app_auth.verify_installation(installation_id)
    except GitHubAppError as exc:
        raise HTTPException(502, str(exc)) from exc
    if installation["id"] != installation_id:
        raise HTTPException(403, "GitHub installation could not be verified")
    owner = current_owner()
    if owner:
        try:
            accessible = await github_app_auth.user_can_access_installation(
                installation_id, user_access_token(owner))
        except DashboardAuthError as exc:
            raise HTTPException(401, str(exc)) from exc
        except GitHubAppError as exc:
            raise HTTPException(502, str(exc)) from exc
        if not accessible:
            raise HTTPException(403, "The signed-in GitHub account cannot access this App installation")
    set_app_settings({"github_installation_id": installation_id,
                      "github_installation_owner": installation["account"]})
    github_app_auth._tokens.clear()
    response = RedirectResponse(f"{_connection('app_public_url', settings.app_public_url)}/?github=connected", status_code=303)
    response.delete_cookie("github_install_state", path="/api/v1/github")
    return response


@app.get("/api/v1/github/repositories")
async def github_repositories() -> list[dict[str, Any]]:
    if not GitHubClient.connected():
        raise HTTPException(409, "Connect GitHub before choosing a repository")
    try:
        return await GitHubClient().repositories()
    except GitHubError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.delete("/api/v1/github/connection")
async def disconnect_github() -> dict[str, bool]:
    # Stop account-scoped automation before removing its repository authorization. Keep past
    # incidents and repository-specific context for audit/history, but require a fresh selection
    # after the GitHub App is reconnected.
    set_app_settings({"github_installation_id": "", "github_installation_owner": "",
                      "code_repository": "", "gitops_repository": "",
                      "code_base_branch": settings.github_base_branch,
                      "gitops_base_branch": settings.github_base_branch,
                      "auto_monitor_enabled": "false", "auto_analyze_enabled": "false"})
    github_app_auth._tokens.clear()
    return {"connected": False}


@app.put("/api/v1/configuration/monitoring")
async def configure_monitoring(payload: MonitorConfigUpdate) -> dict[str, Any]:
    if payload.enabled and not connection_value("prometheus_url", settings.prometheus_url):
        raise HTTPException(409, "Configure Prometheus before enabling automatic monitoring")
    if payload.enabled and _dashboard_auth_required() and not (
            github_installation_id() and repository_config()["code_repository"]):
        raise HTTPException(409, "Connect your GitHub App and select a code repository before enabling account monitoring")
    if payload.enabled and payload.auto_analyze and not all(workflow.active_model()[:2]):
        raise HTTPException(409, "Configure the model provider before enabling automatic analysis")
    set_app_settings({"auto_monitor_enabled": str(payload.enabled).lower(),
                      "auto_analyze_enabled": str(payload.auto_analyze).lower()})
    return auto_monitor_config()


@app.get("/api/v1/operations")
async def operations() -> dict[str, Any]:
    """Model usage against the caps, and the state of the kill switch."""
    return budget.summary()


@app.put("/api/v1/operations/kill-switch")
async def kill_switch(payload: KillSwitchUpdate, request: Request) -> dict[str, Any]:
    """Stop (or allow again) all analysis and pull-request creation. Running analyses are cancelled."""
    budget.set_kill_switch(payload.on)
    stopped = stop_all_analyses() if payload.on else 0
    actor = getattr(request.state, "github_user", None) or payload.reviewer
    logger.warning("Kill switch turned %s by %s; %d running analyses stopped", "on" if payload.on else "off", actor, stopped)
    return {**budget.summary(), "stopped_analyses": stopped}


@app.get("/api/v1/policy")
async def policy_summary() -> dict[str, Any]:
    repos = repository_config()
    context = repository_context_profile(repos["code_repository"])
    return {"require_human_approval": settings.require_human_approval,
            "auto_apply_enabled": settings.auto_apply_enabled,
            "code_allowed_paths": context["code_allowed_paths"],
            "infra_allowed_paths": context["infra_allowed_paths"],
            "max_patch_files": settings.max_patch_files,
            "max_patch_bytes": settings.max_patch_bytes,
            "infra_context_files": context["infra_context_files"],
            "code_context_files": context["code_context_files"],
            "infra_change_scope": f"Typed actions on one Deployment: replicas {MIN_REPLICAS}-{MAX_REPLICAS}, memory and CPU limits, "
                                  "allowlisted environment variables and image tags restored from Git history",
            "actions": RULES["actions"],
            "evidence_max_age_seconds": settings.evidence_max_age_seconds,
            "rule_version": RULE_VERSION,
            "invariant": "The application never writes to Kubernetes and never merges pull requests."}


@app.get("/api/v1/incidents")
async def incidents(limit: int = 50) -> list[dict[str, Any]]:
    return list_incidents(max(1, min(limit, 100)))


@app.post("/api/v1/incidents", status_code=201)
async def create_incident_route(payload: IncidentCreate) -> dict[str, Any]:
    if count_open_incidents() >= settings.max_open_incidents:
        raise HTTPException(429, "Open incident limit reached; resolve or escalate existing incidents")
    incident = create_incident(payload.service, payload.summary, payload.source, payload.labels,
                               repository_context=active_repository_context(payload.service))
    return incident


@app.get("/api/v1/incidents/{incident_id}")
async def incident_detail(incident_id: str) -> dict[str, Any]:
    incident = _get_or_404(incident_id)
    incident["events"] = list_events(incident_id)
    return incident


@app.post("/api/v1/incidents/{incident_id}/analyze", status_code=202)
async def analyze(incident_id: str) -> dict[str, Any]:
    incident = _get_or_404(incident_id)
    if incident["status"] not in ANALYZABLE_STATUSES:
        raise HTTPException(409, f"Cannot analyze incident in status {incident['status']}")
    if not all(workflow.active_model()[:2]):
        raise HTTPException(409, "Model provider is not configured: open Connections & policy and save a model and API key")
    if budget.kill_switch_on():
        raise HTTPException(409, "The kill switch is on: analysis is stopped until an operator turns it off")
    return start_analysis(incident)


@app.post("/api/v1/incidents/{incident_id}/escalate")
async def escalate(incident_id: str, payload: EscalateRequest, request: Request) -> dict[str, Any]:
    """Human hand-off: stop automation for this incident and close it as escalated."""
    incident = _get_or_404(incident_id)
    if incident["status"] in TERMINAL_STATUSES - {"policy_denied", "failed"} or incident["status"] == "analyzing":
        raise HTTPException(409, f"Cannot escalate incident in status {incident['status']}")
    incident["status"] = "escalated"
    actor = getattr(request.state, "github_user", None) or payload.reviewer
    incident["escalation"] = {"by": actor, "comment": payload.comment, "at": _now()}
    add_event(incident_id, actor, "incident.escalated_by_human", {"comment": payload.comment})
    return save_incident(incident)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _evidence_age_seconds(incident: dict[str, Any]) -> float | None:
    try:
        # Evidence collection follows immediately after analysis starts. Using the start time is
        # conservative: long model calls cannot make old runtime observations look newer.
        collected = datetime.fromisoformat(str(incident.get("analysis_started_at")))
    except (TypeError, ValueError):
        return None
    return (datetime.now(UTC) - collected).total_seconds()


def _incident_gitops_repository(incident: dict[str, Any]) -> str:
    context = incident.get("repository_context") or {}
    return str(context.get("gitops_repository") or "")


async def _incident_argocd_status(incident: dict[str, Any]) -> dict[str, Any]:
    expected_repository = _incident_gitops_repository(incident)
    if not expected_repository:
        return {"configured": False, "synced": False, "healthy": False,
                "reason": "This incident has no selected GitOps repository to verify against"}
    merged_at = (incident.get("pull_request") or {}).get("merged_at")
    return await application_status(expected_repository, merged_at=merged_at)


@app.post("/api/v1/incidents/{incident_id}/review")
async def review(incident_id: str, payload: ReviewRequest, request: Request) -> dict[str, Any]:
    incident = _get_or_404(incident_id)
    if incident["status"] != "awaiting_review" or not incident.get("policy", {}).get("allowed"):
        raise HTTPException(409, "Incident is not waiting for an eligible PR review")
    age = _evidence_age_seconds(incident)
    if payload.decision == "approve_pr" and (age is None or age > settings.evidence_max_age_seconds):
        add_event(incident_id, "policy-gate", "review.blocked_stale_evidence", {"evidence_age_seconds": age})
        raise HTTPException(409, "Evidence is stale; re-run the analysis so the diagnosis and proposal reflect the current state")
    actor = getattr(request.state, "github_user", None) or payload.reviewer
    incident["review"] = {"decision": payload.decision, "reviewer": actor,
                           "comment": payload.comment, "at": datetime.now(UTC).isoformat()}
    if payload.decision == "reject":
        incident["status"] = "rejected"
        add_event(incident_id, actor, "proposal.rejected", {"comment": payload.comment})
    else:
        incident["status"] = "ready_for_pr"
        add_event(incident_id, actor, "proposal.approved_for_pr", {"comment": payload.comment})
    return save_incident(incident)


@app.post("/api/v1/incidents/{incident_id}/open-pr")
async def open_pr(incident_id: str) -> dict[str, Any]:
    incident = _get_or_404(incident_id)
    if incident["status"] != "ready_for_pr":
        raise HTTPException(409, "Incident must pass policy and human review before creating a PR")
    if budget.kill_switch_on():
        raise HTTPException(409, "The kill switch is on: pull-request creation is stopped until an operator turns it off")
    if not incident.get("policy", {}).get("allowed"):
        raise HTTPException(403, "Policy denied this proposal")
    if (incident.get("review") or {}).get("decision") != "approve_pr":
        raise HTTPException(403, "Human approval is required")
    age = _evidence_age_seconds(incident)
    if age is None or age > settings.evidence_max_age_seconds:
        incident["status"] = "awaiting_review"
        incident["review"] = None
        add_event(incident_id, "policy-gate", "pull_request.blocked_stale_evidence", {
            "evidence_age_seconds": age, "limit_seconds": settings.evidence_max_age_seconds})
        save_incident(incident)
        raise HTTPException(409, "Evidence is stale; re-run the analysis and approve the refreshed proposal before creating a PR")
    proposal = incident.get("proposal") or {}
    repo = proposal.get("repository")
    if not repo:
        raise HTTPException(503, "Target repository is not configured")
    base_branch = proposal.get("base_branch")
    if not isinstance(base_branch, str) or not base_branch.strip():
        raise HTTPException(409, "The approved proposal has no pinned target branch; re-run analysis after connecting a repository")
    try:
        gh = GitHubClient()
        pr = await gh.create_pull_request(repo, base_branch,
            f"Incident {incident_id[:8]}: {incident['decision']['action']} for {incident['service']}",
            _pr_body(incident), proposal.get("patches", []), incident_id, incident.get("created_at"),
            branch_suffix="-revert" if incident.get("failed_fix") else "")
        incident["pull_request"] = pr
        if pr.get("merged"):
            incident["verification_started_at"] = pr.get("merged_at") or datetime.now(UTC).isoformat()
            incident["status"] = "merged_waiting_verification"
        else:
            incident["status"] = "pr_open" if pr.get("state") == "open" else "rejected"
        add_event(incident_id, "github-integration", "pull_request.created", pr)
        return save_incident(incident)
    except GitHubError as exc:
        add_event(incident_id, "github-integration", "pull_request.failed", {"reason": str(exc)[:500]})
        raise HTTPException(502, str(exc)) from exc


def _pr_body(incident: dict[str, Any]) -> str:
    diagnosis = incident.get("diagnosis") or {}
    decision = incident.get("decision") or {}
    proposal = incident.get("proposal") or {}
    evidence = ", ".join(diagnosis.get("evidence_ids", [])) or "No evidence IDs"
    return (f"## Incident-to-PR proposal\n\n"
            f"- Incident: `{incident['id']}`\n- Service: `{incident['service']}`\n"
            f"- Decision: `{decision.get('action')}`\n- Evidence: {evidence}\n\n"
            f"### Diagnosis\n{diagnosis.get('root_cause', 'Not provided')}\n\n"
            f"### Proposal\n{proposal.get('summary', 'Review the diff and CI checks.')}\n\n"
            f"### Rollback plan\n{proposal.get('rollback_plan', 'Revert this pull request.')}\n\n"
            "This bot opens a pull request only. CI, required reviews, branch protection, and the GitOps controller govern deployment.")


def _assess_ci_gate(checks: dict[str, Any], statuses: dict[str, Any]) -> dict[str, Any]:
    reasons = []
    if not checks.get("available"):
        reasons.append("GitHub check runs could not be read")
    elif checks.get("total", 0) > len(checks.get("runs") or []):
        reasons.append("GitHub returned only part of the check-run list")
    else:
        runs = checks.get("runs") or []
        if any(run.get("status") != "completed" for run in runs):
            reasons.append("one or more check runs are still pending")
        if any(run.get("status") == "completed" and run.get("conclusion") != "success"
               for run in runs):
            reasons.append("one or more check runs failed, were skipped, or did not produce a success conclusion")
    if not statuses.get("available"):
        reasons.append("GitHub commit statuses could not be read")
    elif statuses.get("total", 0) > 0 and statuses.get("state") != "success":
        reasons.append(f"external commit statuses are {statuses.get('state', 'not successful')}")
    if checks.get("available") and statuses.get("available") and not (checks.get("total", 0) or statuses.get("total", 0)):
        reasons.append("the repository reported no CI results for this revision")
    return {"passed": not reasons, "reason": "; ".join(reasons) if reasons else "All reported CI results passed",
            "checked_at": datetime.now(UTC).isoformat()}


async def _refresh_ci_state(gh: GitHubClient, pull_request: dict[str, Any]) -> dict[str, Any]:
    repository, head_sha = pull_request["repository"], pull_request["head_sha"]
    try:
        checks = await gh.get_check_runs(repository, head_sha)
    except GitHubError as exc:
        checks = {"available": False, "reason": str(exc), "head_sha": head_sha}
    try:
        statuses = await gh.get_commit_status(repository, head_sha)
    except GitHubError as exc:
        statuses = {"available": False, "reason": str(exc), "head_sha": head_sha}
    timestamp = datetime.now(UTC).isoformat()
    checks["checked_at"] = timestamp
    statuses["checked_at"] = timestamp
    pull_request["checks"] = checks
    pull_request["commit_statuses"] = statuses
    gate = _assess_ci_gate(checks, statuses)
    gate["head_sha"] = head_sha
    pull_request["ci_gate"] = gate
    return gate


@app.post("/api/v1/incidents/{incident_id}/refresh")
async def refresh_status(incident_id: str) -> dict[str, Any]:
    incident = _get_or_404(incident_id)
    pr = incident.get("pull_request")
    if not pr:
        raise HTTPException(409, "No pull request is associated with this incident")
    try:
        gh = GitHubClient()
        pr_state = await gh.get_pull_request(pr["repository"], int(pr["number"]))
        incident["pull_request"].update(pr_state)
        ci_gate = await _refresh_ci_state(gh, incident["pull_request"])
        check_snapshot = incident["pull_request"].get("checks") or {}
        status_snapshot = incident["pull_request"].get("commit_statuses") or {}
        add_event(incident_id, "github-integration", "pull_request.ci_status_refreshed", {
            "head_sha": pr_state.get("head_sha"), "check_runs_available": bool(check_snapshot.get("available")),
            "check_run_count": len(check_snapshot.get("runs") or []),
            "commit_statuses_available": bool(status_snapshot.get("available")),
            "commit_status_state": status_snapshot.get("state"),
            "commit_status_count": len(status_snapshot.get("statuses") or []), "ci_gate_passed": ci_gate["passed"],
            "ci_gate_reason": ci_gate["reason"]})
        if incident["status"] == "verified":
            return save_incident(incident)
        if incident.get("failed_fix") and pr_state["merged"]:
            _escalate_with_briefing(incident, ["A merged fix failed verification and was reverted; automation stops here."])
            add_event(incident_id, "verifier", "incident.escalated_after_revert", {"revert_pull_request": pr_state["number"]})
            return save_incident(incident)
        if pr_state["merged"]:
            if not incident.get("verification_started_at"):
                incident["verification_started_at"] = pr_state.get("merged_at") or datetime.now(UTC).isoformat()
            if not ci_gate["passed"]:
                incident["status"] = "merged_waiting_verification"
                add_event(incident_id, "verifier", "verification.blocked_by_ci", ci_gate)
                return save_incident(incident)
            argo = await _incident_argocd_status(incident)
            health = await prometheus_health(incident["service"])
            incident["verification"] = {"argocd": argo, "prometheus": health,
                                         "checked_at": datetime.now(UTC).isoformat()}
            if argo.get("configured") and argo.get("synced") and argo.get("healthy") and health.get("configured") and health.get("healthy"):
                incident["status"] = "deployed_verifying"
                add_event(incident_id, "verifier", "deployment.healthy_initial", incident["verification"])
            else:
                incident["status"] = "merged_waiting_verification"
                add_event(incident_id, "verifier", "verification.pending", incident["verification"])
        elif pr_state.get("state") == "closed":
            incident["status"] = "rejected"
            add_event(incident_id, "verifier", "pull_request.closed_unmerged", pr_state)
        else:
            incident["status"] = "pr_open"
        return save_incident(incident)
    except GitHubError as exc:
        raise HTTPException(502, str(exc)) from exc


async def _propose_revert_of_failed_fix(incident: dict[str, Any]) -> None:
    """The merged fix did not restore the service: propose one revert of it, for human review."""
    failed, proposal = incident["pull_request"], incident.get("proposal") or {}
    repository, base_branch = failed["repository"], str(proposal.get("base_branch") or "")
    context = incident.get("repository_context") or {}
    allowed = for_service((*context.get("infra_allowed_paths", []), *context.get("code_allowed_paths", [])), incident["service"])
    try:
        built = await workflow.revert_proposal(repository, base_branch, failed["head_sha"])
        policy = validate_revert(built["patches"], built["revert"], allowed)
    except GitHubError as exc:
        built, policy = {"patches": []}, {"allowed": False, "requires_approval": True, "checks": [], "rule_version": RULE_VERSION,
                                          "reasons": [f"The merged fix could not be read: {str(exc)[:300]}"]}
    incident.update({
        "failed_fix": {"pull_request": failed, "proposal": proposal, "decision": incident.get("decision")},
        "decision": {"action": "ROLLBACK", "revert_commit": failed["head_sha"], "revert_of_failed_fix": True,
                     "rationale": "The merged fix did not pass verification within twice the verification window."},
        "proposal": {"patches": built["patches"], "actions": [{"type": "revert_commit", "sha": failed["head_sha"]}],
                     "summary": f"Revert the fix from pull request #{failed['number']}, which did not restore the service.",
                     "rollback_plan": "Revert this pull request to restore the fix.",
                     "repository": repository, "base_branch": base_branch},
        "policy": policy, "pull_request": None, "review": None, "analysis_started_at": _now(),
        "status": "awaiting_review" if policy["allowed"] else "escalated"})
    add_event(incident["id"], "verifier", "proposal.revert_of_failed_fix", {
        "reverts": failed["head_sha"], "allowed": policy["allowed"], "reasons": policy["reasons"]})
    if not policy["allowed"]:
        _escalate_with_briefing(incident, policy["reasons"])


def _escalate_with_briefing(incident: dict[str, Any], reasons: list[str]) -> None:
    incident["status"] = "escalated"
    incident["briefing"] = workflow.briefing(incident, incident.get("diagnosis") or {}, incident.get("decision") or {}, reasons)


@app.post("/api/v1/incidents/{incident_id}/verify")
async def verify_incident(incident_id: str) -> dict[str, Any]:
    incident = _get_or_404(incident_id)
    pr = incident.get("pull_request") or {}
    if not pr.get("merged"):
        raise HTTPException(409, "Pull request must be merged through GitHub before verification")
    if incident["status"] == "verified":
        return incident  # A verified record is immutable.
    if incident.get("failed_fix"):
        raise HTTPException(409, "This incident's fix was reverted; it is escalated, not verified")
    try:
        gh = GitHubClient()
        pr_state = await gh.get_pull_request(pr["repository"], int(pr["number"]))
        incident["pull_request"].update(pr_state)
        if not pr_state.get("merged"):
            raise HTTPException(409, "Pull request is no longer merged")
        ci_gate = await _refresh_ci_state(gh, incident["pull_request"])
    except GitHubError as exc:
        raise HTTPException(502, str(exc)) from exc
    add_event(incident_id, "verifier", "verification.ci_gate_checked", ci_gate)
    if not ci_gate["passed"]:
        incident["status"] = "merged_waiting_verification"
        incident["verification"] = {"ci_gate": ci_gate, "checked_at": ci_gate["checked_at"]}
        add_event(incident_id, "verifier", "verification.blocked_by_ci", ci_gate)
        save_incident(incident)
        raise HTTPException(409, f"CI gate blocked recovery verification: {ci_gate['reason']}")
    if not incident.get("verification_started_at"):
        incident["verification_started_at"] = pr.get("merged_at") or datetime.now(UTC).isoformat()
    try:
        merged_at = datetime.fromisoformat(incident["verification_started_at"])
    except (TypeError, ValueError):
        merged_at = datetime.now(UTC)
    argo = await _incident_argocd_status(incident)
    health = await prometheus_health(incident["service"])
    since = merged_at.astimezone(UTC)
    windows = {}
    long_minutes = settings.verification_window_minutes
    short_minutes = min(5, long_minutes)
    for minutes in dict.fromkeys((short_minutes, long_minutes)):
        windows[str(minutes)] = await prometheus_health_window(incident["service"], minutes, since)
    slo = await slo_window(incident["service"], long_minutes)
    checks = {"argocd": argo, "prometheus": health, "prometheus_windows": windows, "slo": slo,
              "checked_at": datetime.now(UTC).isoformat(), "started_at": since.isoformat()}
    incident["verification"] = checks
    if (argo.get("configured") and argo.get("synced") and argo.get("healthy") and
            all(window.get("configured") and window.get("stable") for window in windows.values())
            and (not slo.get("measured") or slo.get("holds"))):
        incident["status"] = "verified"
        add_event(incident_id, "verifier", "incident.verified", checks)
    elif (datetime.now(UTC) - since).total_seconds() >= 2 * long_minutes * 60 and not health.get("healthy"):
        # Twice the window has passed and the service is still unhealthy now: the fix did not work.
        # A service that is healthy now but had a blip keeps waiting for a clean window instead.
        add_event(incident_id, "verifier", "incident.verification_failed", checks)
        await _propose_revert_of_failed_fix(incident)
    else:
        # Record the first failed check of each waiting period, not every poll of the button.
        if incident["status"] != "merged_waiting_verification" or not incident.get("verification_logged"):
            add_event(incident_id, "verifier", "incident.not_verified", checks)
            incident["verification_logged"] = True
        incident["status"] = "merged_waiting_verification"
    return save_incident(incident)


@app.post("/api/v1/webhooks/alertmanager", status_code=202)
async def alertmanager_webhook(payload: AlertmanagerPayload, x_alertmanager_token: str = Header(default="")) -> dict[str, Any]:
    accepted: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for alert in payload.alerts[:50]:
        labels = _bounded_alert_attributes(alert.get("labels"))
        annotations = _bounded_alert_attributes(alert.get("annotations"))
        owner = None
        if _dashboard_auth_required():
            owner = str(labels.get("dashboard_owner") or "").strip().lower()
            if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?", owner):
                skipped.append({"reason": "remote alerts must identify a valid GitHub login in dashboard_owner"})
                continue
            if not owner or (settings.dashboard_allowed_github_users and owner not in settings.dashboard_allowed_github_users):
                skipped.append({"reason": "remote alerts must identify an allowed dashboard_owner"})
                continue
            owner_token = set_current_owner(owner)
        else:
            owner_token = set_current_owner(None)
        expected_token = connection_value("alertmanager_webhook_token", settings.alertmanager_webhook_token)
        if not expected_token or not hmac.compare_digest(x_alertmanager_token.encode("utf-8"),
                                                         expected_token.encode("utf-8")):
            reset_current_owner(owner_token)
            raise HTTPException(401, "Invalid webhook token")
        if _dashboard_auth_required() and (not github_installation_id() or not repository_config()["code_repository"]):
            reset_current_owner(owner_token)
            skipped.append({"dashboard_owner": owner, "reason": "account must connect GitHub and select a repository first"})
            continue
        try:
            accepted_incident, skipped_alert = _process_alertmanager_alert(alert, payload.status, labels, annotations)
            if accepted_incident:
                accepted.append(accepted_incident)
            if skipped_alert:
                skipped.append(skipped_alert)
        finally:
            reset_current_owner(owner_token)
    return {"accepted": accepted, "skipped": skipped}


def _bounded_alert_attributes(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    cleaned: dict[str, Any] = {}
    for key, item in list(value.items())[:64]:
        if not isinstance(key, str) or not key or len(key) > 100:
            continue
        if item is None:
            continue
        if not isinstance(item, (str, int, float, bool)):
            continue
        rendered = str(item)
        cleaned[key] = rendered[:500] if isinstance(item, str) else item
    return cleaned


def _process_alertmanager_alert(alert: dict[str, Any], payload_status: str,
                                labels: dict[str, Any], annotations: dict[str, Any]
                                ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    service = str(labels.get("deployment") or labels.get("service") or labels.get("app") or labels.get("job") or "unknown-service")[:200]
    if not SERVICE_NAME.fullmatch(service):
        return None, {"service": service, "reason": "service label is not a valid Kubernetes DNS name"}
    existing = find_open_incident(service, "alertmanager")
    alert_status = alert.get("status")
    if not isinstance(alert_status, str):
        alert_status = payload_status
    if alert_status.strip().lower() == "resolved":
        if existing:
            add_event(existing["id"], "alertmanager", "alert.resolved", {"alertname": labels.get("alertname")})
        return None, {"service": service, "reason": "resolved"}
    if existing:  # Alertmanager re-sends firing alerts; never open a duplicate for the same service.
        add_event(existing["id"], "alertmanager", "alert.repeated", {"alertname": labels.get("alertname")})
        return None, {"service": service, "reason": "duplicate", "id": existing["id"]}
    if count_open_incidents() >= settings.max_open_incidents:
        return None, {"service": service, "reason": "open incident limit reached"}
    summary = annotations.get("summary") or annotations.get("description") or labels.get("alertname") or "Alertmanager alert"
    incident = create_incident(service, str(summary)[:2000], "alertmanager", labels,
                               repository_context=active_repository_context(service))
    return {"id": incident["id"], "service": service,
            **({"dashboard_owner": current_owner()} if current_owner() else {})}, None


@app.exception_handler(Exception)
async def unhandled_exception(_: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled API error", exc_info=exc)
    return JSONResponse(status_code=500, content={"detail": f"Request failed safely ({type(exc).__name__})"})
