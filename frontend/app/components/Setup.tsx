"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { api, put } from "../lib/api";
import { ago } from "../lib/format";
import type {
  Configuration,
  GitHubRepository,
  Integrations,
  Policy,
} from "../lib/types";
import { Badge, Card, Icon } from "./ui";
import { ConnectionSettingsCard } from "./ConnectionSettingsCard";
import { KillSwitchCard } from "./KillSwitch";

type Props = {
  configuration: Configuration | null;
  integrations: Integrations;
  policy: Policy | null;
  busy: boolean;
  run: (message: string, operation: () => Promise<unknown>) => Promise<void>;
};

const NAMES: Record<string, string> = {
  kubernetes: "Kubernetes",
  prometheus: "Prometheus",
  loki: "Loki",
  github: "GitHub",
  model: "Model provider",
  argocd: "Argo CD",
  evaluator: "Hidden-test evaluator",
};
const pathList = (text: string) =>
  text
    .split(/[\n,]/)
    .map((path) => path.trim())
    .filter(Boolean);

export function Setup({
  configuration,
  integrations,
  policy,
  busy,
  run,
}: Props) {
  const [codeUrl, setCodeUrl] = useState("");
  const [gitopsUrl, setGitopsUrl] = useState("");
  const [githubRepos, setGithubRepos] = useState<GitHubRepository[]>([]);
  const [repoListError, setRepoListError] = useState("");
  const [repoListLoading, setRepoListLoading] = useState(false);
  const [codeFiles, setCodeFiles] = useState("");
  const [codePaths, setCodePaths] = useState("");
  const [infraFiles, setInfraFiles] = useState("");
  const [infraPaths, setInfraPaths] = useState("");
  const [enabled, setEnabled] = useState(false);
  const [autoAnalyze, setAutoAnalyze] = useState(false);
  const reposLoaded = useRef(false);
  const configurationRepo = useRef("");
  const monitorDirty = useRef(false);

  useEffect(() => {
    if (!configuration) return;
    if (!reposLoaded.current) {
      setCodeUrl(
        configuration.code_repository
          ? `https://github.com/${configuration.code_repository}`
          : "",
      );
      setGitopsUrl(
        configuration.gitops_repository &&
          configuration.gitops_repository !== configuration.code_repository
          ? `https://github.com/${configuration.gitops_repository}`
          : "",
      );
      reposLoaded.current = true;
    }
    if (
      configuration.code_repository &&
      configurationRepo.current !== configuration.code_repository
    ) {
      configurationRepo.current = configuration.code_repository;
      setCodeFiles(
        configuration.repository_context.code_context_files.join("\n"),
      );
      setCodePaths(
        configuration.repository_context.code_allowed_paths.join("\n"),
      );
      setInfraFiles(
        configuration.repository_context.infra_context_files.join("\n"),
      );
      setInfraPaths(
        configuration.repository_context.infra_allowed_paths.join("\n"),
      );
    }
    if (!monitorDirty.current) {
      setEnabled(configuration.monitoring.enabled);
      setAutoAnalyze(configuration.monitoring.auto_analyze);
    }
  }, [configuration]);

  useEffect(() => {
    if (!configuration?.github_connected) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- clears the repository list when GitHub is disconnected; the list itself is loaded below.
      setGithubRepos([]);
      setRepoListError("");
      return;
    }
    let current = true;
    setRepoListLoading(true);
    api<GitHubRepository[]>("/api/v1/github/repositories")
      .then((items) => {
        if (current) {
          setGithubRepos(items);
          setRepoListError("");
        }
      })
      .catch((error) => {
        if (current)
          setRepoListError(
            error instanceof Error
              ? error.message
              : "Could not load GitHub repositories",
          );
      })
      .finally(() => {
        if (current) setRepoListLoading(false);
      });
    return () => {
      current = false;
    };
  }, [configuration?.github_connected]);

  const saveRepositories = (event: FormEvent) => {
    event.preventDefault();
    void run(
      configuration?.github_connected
        ? "Repository access verified and selected."
        : "Repository saved. Access will be verified after GitHub is connected.",
      () =>
        put("/api/v1/configuration/repositories", {
          code_repository_url: codeUrl,
          gitops_repository_url: gitopsUrl,
          code_context_files: pathList(codeFiles),
          code_allowed_paths: pathList(codePaths),
          infra_context_files: pathList(infraFiles),
          infra_allowed_paths: pathList(infraPaths),
        }),
    );
  };
  const connectGitHub = () => {
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination -- an API route that redirects to GitHub, not a Next.js page.
    window.location.assign("/api/v1/github/connect");
  };
  const disconnectGitHub = () =>
    void run("GitHub disconnected from this dashboard.", () =>
      api("/api/v1/github/connection", { method: "DELETE" }),
    );
  const refreshRepositories = () => {
    setRepoListLoading(true);
    void api<GitHubRepository[]>("/api/v1/github/repositories")
      .then((items) => {
        setGithubRepos(items);
        setRepoListError("");
      })
      .catch((error) =>
        setRepoListError(
          error instanceof Error
            ? error.message
            : "Could not load GitHub repositories",
        ),
      )
      .finally(() => setRepoListLoading(false));
  };
  const loadRepositoryProfile = (url: string) => {
    setCodeUrl(url);
    const repository = url.replace(/^https:\/\/github\.com\//, "");
    if (!repository) return;
    void api<Configuration["repository_context"]>(
      `/api/v1/configuration/repository-context?code_repository=${encodeURIComponent(repository)}`,
    )
      .then((profile) => {
        setCodeFiles(profile.code_context_files.join("\n"));
        setCodePaths(profile.code_allowed_paths.join("\n"));
        setInfraFiles(profile.infra_context_files.join("\n"));
        setInfraPaths(profile.infra_allowed_paths.join("\n"));
      })
      .catch((error) =>
        setRepoListError(
          error instanceof Error
            ? error.message
            : "Could not load repository settings",
        ),
      );
  };
  const saveMonitoring = (event: FormEvent) => {
    event.preventDefault();
    void run(
      enabled
        ? autoAnalyze
          ? "Automatic detection and analysis are on."
          : "Automatic detection is on; analysis stays manual."
        : "Automatic monitoring stopped.",
      async () => {
        await put("/api/v1/configuration/monitoring", {
          enabled,
          auto_analyze: enabled && autoAnalyze,
        });
        monitorDirty.current = false;
      },
    );
  };

  const argo = integrations.argocd;
  const steps: Array<{ done: boolean; title: string; help: string }> = [
    {
      done: Boolean(integrations.prometheus?.reachable),
      title: "Telemetry reachable",
      help: "Enter API-reachable Prometheus and Loki service URLs in the Connections card.",
    },
    {
      done: Boolean(configuration?.model_configured),
      title: "Model provider key",
      help: "Save a model ID and API key in the Connections card.",
    },
    {
      done: Boolean(configuration?.github_connected),
      title: "GitHub connected",
      help: "Install the GitHub App on your account and grant access only to repositories you choose.",
    },
    {
      done: Boolean(configuration?.code_repository),
      title: "Repositories connected",
      help: "Paste your Online Boutique fork below. One repository can serve code and GitOps.",
    },
    {
      done: Boolean(argo?.configured && argo.reachable),
      title: "Argo CD application",
      help: "Configure read-only Argo CD access in the Connections card, or grant the API pod read-only Kubernetes access.",
    },
  ];
  const ready = steps.filter((s) => s.done).length;

  return (
    <div className="setup">
      <Card
        eyebrow="Go-live checklist"
        title={
          ready === steps.length
            ? "Everything is connected"
            : `${ready} of ${steps.length} prerequisites are ready`
        }
        className="span-2"
        action={
          <Badge tone={ready === steps.length ? "ok" : "warn"}>
            {ready === steps.length ? "Ready" : "Setup needed"}
          </Badge>
        }
      >
        <ol className="checklist">
          {steps.map((step) => (
            <li key={step.title} className={step.done ? "done" : ""}>
              <span>
                <Icon name={step.done ? "check" : "clock"} size={14} />
              </span>
              <div>
                <b>{step.title}</b>
                <small>{step.done ? "Ready" : step.help}</small>
              </div>
            </li>
          ))}
        </ol>
      </Card>

      <ConnectionSettingsCard configuration={configuration} run={run} />

      <Card
        eyebrow="Repository onboarding"
        title="Connect GitHub and choose repos"
      >
        <p className="muted">
          Install the GitHub App on your account, then grant it access to
          selected repositories. The dashboard never asks for your SSH private
          key. Repository access uses short-lived GitHub App tokens.
        </p>
        {!configuration?.github_app_connected &&
          configuration?.github_app_configured && (
            <button
              type="button"
              className="btn primary"
              onClick={connectGitHub}
            >
              Connect GitHub
              <Icon name="arrow" size={16} />
            </button>
          )}
        {!configuration?.github_connected &&
          !configuration?.github_app_configured && (
            <p className="fine">
              Configure GITHUB_APP_ID, GITHUB_APP_SLUG,
              GITHUB_APP_PRIVATE_KEY_PATH, and the installation callback URL on
              this instance first. Remote deployments also need GitHub OAuth
              client credentials and an allowed-user list.
            </p>
          )}
        {configuration?.github_connected && (
          <>
            <div className="row">
              <Badge tone="ok">
                {configuration.github_app_connected
                  ? `GitHub App · ${configuration.github_installation_owner || "connected"}`
                  : "Legacy GitHub token"}
              </Badge>
              {configuration.github_app_connected && (
                <button
                  type="button"
                  className="btn ghost small"
                  onClick={connectGitHub}
                >
                  Manage GitHub access
                </button>
              )}
              <button
                type="button"
                className="btn ghost small"
                onClick={refreshRepositories}
                disabled={repoListLoading}
              >
                {repoListLoading ? "Loading…" : "Refresh repos"}
              </button>
              {configuration.github_app_connected && (
                <button
                  type="button"
                  className="btn quiet small"
                  onClick={disconnectGitHub}
                  disabled={busy}
                >
                  Disconnect App
                </button>
              )}
            </div>
            {repoListError && <p className="fine tone-bad">{repoListError}</p>}
            <form className="form" onSubmit={saveRepositories}>
              {githubRepos.length > 0 ? (
                <>
                  <label>
                    Application code repository
                    <select
                      required
                      value={codeUrl}
                      onChange={(e) => loadRepositoryProfile(e.target.value)}
                    >
                      <option value="">Choose a repository…</option>
                      {githubRepos.map((repo) => (
                        <option
                          key={repo.id}
                          value={`https://github.com/${repo.full_name}`}
                        >
                          {repo.full_name}
                          {repo.private ? " · private" : ""}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    GitOps repository{" "}
                    <em>optional — defaults to the code repository</em>
                    <select
                      value={gitopsUrl}
                      onChange={(e) => setGitopsUrl(e.target.value)}
                    >
                      <option value="">Same as code repository</option>
                      {githubRepos.map((repo) => (
                        <option
                          key={repo.id}
                          value={`https://github.com/${repo.full_name}`}
                        >
                          {repo.full_name}
                          {repo.private ? " · private" : ""}
                        </option>
                      ))}
                    </select>
                  </label>
                </>
              ) : (
                <p className="fine">
                  No repositories are available to this installation yet. Use
                  Manage GitHub access to select repositories, then refresh this
                  list.
                </p>
              )}
              <label>
                Source files to give the repair agent{" "}
                <em>
                  one repository path per line; use $service for the runtime
                  service name
                </em>
                <textarea
                  value={codeFiles}
                  onChange={(e) => setCodeFiles(e.target.value)}
                  rows={3}
                  placeholder="src/$service/main.py"
                />
              </label>
              <label>
                Code paths the repair agent may change{" "}
                <em>directory prefixes; keep this narrow</em>
                <textarea
                  value={codePaths}
                  onChange={(e) => setCodePaths(e.target.value)}
                  rows={2}
                  placeholder="src/$service/"
                />
              </label>
              <label>
                Infrastructure manifests to provide{" "}
                <em>optional; needed only for infrastructure proposals</em>
                <textarea
                  value={infraFiles}
                  onChange={(e) => setInfraFiles(e.target.value)}
                  rows={2}
                  placeholder="deploy/$service.yaml"
                />
              </label>
              <label>
                Infrastructure paths the repair agent may change
                <textarea
                  value={infraPaths}
                  onChange={(e) => setInfraPaths(e.target.value)}
                  rows={2}
                  placeholder="deploy/"
                />
              </label>
              <button className="btn primary" disabled={busy || !codeUrl}>
                Use selected repositories
                <Icon name="arrow" size={16} />
              </button>
            </form>
          </>
        )}
        {!configuration?.github_connected &&
          configuration?.github_token_configured && (
            <form className="form" onSubmit={saveRepositories}>
              <label>
                Application code repository
                <input
                  required
                  value={codeUrl}
                  onChange={(e) => setCodeUrl(e.target.value)}
                  placeholder="https://github.com/you/your-service"
                />
              </label>
              <label>
                GitOps repository{" "}
                <em>optional — defaults to the code repository</em>
                <input
                  value={gitopsUrl}
                  onChange={(e) => setGitopsUrl(e.target.value)}
                  placeholder="https://github.com/you/your-gitops"
                />
              </label>
              <label>
                Source files for the repair agent
                <textarea
                  value={codeFiles}
                  onChange={(e) => setCodeFiles(e.target.value)}
                  rows={3}
                  placeholder="src/$service/main.py"
                />
              </label>
              <label>
                Code paths the repair agent may change
                <textarea
                  value={codePaths}
                  onChange={(e) => setCodePaths(e.target.value)}
                  rows={2}
                  placeholder="src/$service/"
                />
              </label>
              <label>
                Infrastructure manifests
                <textarea
                  value={infraFiles}
                  onChange={(e) => setInfraFiles(e.target.value)}
                  rows={2}
                  placeholder="deploy/$service.yaml"
                />
              </label>
              <label>
                Infrastructure paths the repair agent may change
                <textarea
                  value={infraPaths}
                  onChange={(e) => setInfraPaths(e.target.value)}
                  rows={2}
                  placeholder="deploy/"
                />
              </label>
              <button className="btn primary" disabled={busy}>
                Save repository
                <Icon name="arrow" size={16} />
              </button>
            </form>
          )}
        <p className="fine">
          Base branch <code>{configuration?.base_branch || "main"}</code> ·
          GitOps branch{" "}
          <code>{configuration?.gitops_base_branch || "main"}</code> · manifests
          from <code>{policy?.infra_context_files?.join(", ") || "—"}</code>
        </p>
      </Card>

      <Card
        eyebrow="Automatic detection"
        title="Monitor the connected runtime"
        action={
          <Badge
            tone={configuration?.monitoring.enabled ? "ok" : "idle"}
            pulse={Boolean(configuration?.monitoring.enabled)}
          >
            {configuration?.monitoring.enabled ? "Monitoring" : "Stopped"}
          </Badge>
        }
      >
        <p className="muted">
          Polls Prometheus every {configuration?.monitoring.poll_seconds ?? 30}s
          in <code>{configuration?.namespace || "online-boutique"}</code> for
          unavailable replicas, CrashLoopBackOff and repeated restarts.{" "}
          {configuration?.monitoring.consecutive_polls ?? 2} consecutive
          unhealthy polls open one deduplicated incident.
        </p>
        <form className="form" onSubmit={saveMonitoring}>
          <label className="switch">
            <input
              type="checkbox"
              checked={enabled}
              onChange={(e) => {
                monitorDirty.current = true;
                setEnabled(e.target.checked);
              }}
            />
            <i />
            <span>
              <b>Automatic detection</b>
              <small>
                Opens incidents from sustained runtime health signals.
              </small>
            </span>
          </label>
          <label
            className={`switch ${!enabled || !configuration?.model_configured ? "disabled" : ""}`}
          >
            <input
              type="checkbox"
              checked={enabled && autoAnalyze}
              disabled={!enabled || !configuration?.model_configured}
              onChange={(e) => {
                monitorDirty.current = true;
                setAutoAnalyze(e.target.checked);
              }}
            />
            <i />
            <span>
              <b>Automatic analysis</b>
              <small>
                {configuration?.model_configured
                  ? "Runs diagnosis and proposal for each detected incident. It always stops at human review."
                  : "Configure a model ID and API key in the Connections card first."}
              </small>
            </span>
          </label>
          <button className="btn primary" disabled={busy}>
            Apply monitoring settings
          </button>
        </form>
        {configuration?.monitoring.enabled && (
          <p className="fine">
            Last poll{" "}
            {configuration.monitoring.last_poll.at
              ? ago(configuration.monitoring.last_poll.at)
              : "pending"}
            {configuration.monitoring.last_poll.ok === false
              ? ` · failed: ${configuration.monitoring.last_poll.error}`
              : ` · watching ${configuration.monitoring.last_poll.watched} deployments`}
          </p>
        )}
      </Card>

      <Card eyebrow="Integrations" title="Connection status">
        <ul className="integrations">
          {Object.entries(integrations).map(([name, item]) => {
            const tone =
              item.configured && item.reachable !== false
                ? "ok"
                : item.configured
                  ? "bad"
                  : "idle";
            return (
              <li key={name}>
                <span className={`integration-icon tone-${tone}`}>
                  {(NAMES[name] || name).slice(0, 1)}
                </span>
                <div>
                  <b>{NAMES[name] || name}</b>
                  <small>
                    {item.reason ||
                      item.detail ||
                      item.mode ||
                      (item.configured ? "Configured" : "Not configured")}
                    {name === "argocd" && item.sync_status
                      ? ` · ${item.sync_status} / ${item.health_status}`
                      : ""}
                  </small>
                </div>
                <Badge tone={tone}>
                  {tone === "ok"
                    ? "Connected"
                    : tone === "bad"
                      ? "Unreachable"
                      : "Not set up"}
                </Badge>
              </li>
            );
          })}
        </ul>
      </Card>

      <KillSwitchCard />

      <Card eyebrow="Safety policy" title="What the agents can and cannot do">
        <ul className="rules">
          <li className="allow">
            <Icon name="eye" size={16} />
            <div>
              <b>Read telemetry</b>
              <small>
                Kubernetes, Prometheus and Loki are read-only evidence sources.
              </small>
            </div>
          </li>
          <li className="allow">
            <Icon name="layers" size={16} />
            <div>
              <b>Propose an infrastructure change</b>
              <small>
                {policy?.infra_change_scope || "Deployment spec.replicas only"}{" "}
                under <code>{policy?.infra_allowed_paths?.join(", ")}</code>
              </small>
            </div>
          </li>
          <li className="allow">
            <Icon name="cpu" size={16} />
            <div>
              <b>Propose a code change</b>
              <small>
                Only inside{" "}
                <code>{policy?.code_allowed_paths?.join(", ")}</code> · at most{" "}
                {policy?.max_patch_files} files
              </small>
            </div>
          </li>
          <li className="allow">
            <Icon name="git" size={16} />
            <div>
              <b>Open a pull request</b>
              <small>
                After human approval. Evidence older than{" "}
                {Math.round((policy?.evidence_max_age_seconds ?? 1800) / 60)}{" "}
                minutes must be regenerated first.
              </small>
            </div>
          </li>
          <li className="deny">
            <Icon name="lock" size={16} />
            <div>
              <b>Never merge, never write to the cluster</b>
              <small>
                {policy?.invariant ||
                  "GitHub review and Argo CD control deployment."}
              </small>
            </div>
          </li>
          <li className="deny">
            <Icon name="lock" size={16} />
            <div>
              <b>Never touch protected resources</b>
              <small>
                CI workflows, secrets, RBAC, network policy, Argo CD and
                evaluator files are always denied.
              </small>
            </div>
          </li>
        </ul>
        <p className="fine">
          Ruleset {policy?.rule_version || "—"} · auto-apply{" "}
          {policy?.auto_apply_enabled ? "ENABLED" : "disabled"} · fails closed
          when any dependency is unavailable
        </p>
      </Card>
    </div>
  );
}
