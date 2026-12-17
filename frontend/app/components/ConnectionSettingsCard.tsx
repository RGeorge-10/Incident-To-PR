"use client";

import { FormEvent, useEffect, useState } from "react";
import { api, put } from "../lib/api";
import type { Configuration } from "../lib/types";
import { Card } from "./ui";

type SettingsData = {
  model?: string;
  llm_api_base?: string;
  llm_api_key_configured?: boolean;
  prometheus_url?: string;
  loki_url?: string;
  argocd_url?: string;
  argocd_application?: string;
  argocd_token_configured?: boolean;
  alertmanager_webhook_token_configured?: boolean;
};

export function ConnectionSettingsCard({
  configuration,
  run,
}: {
  configuration: Configuration | null;
  run: (message: string, operation: () => Promise<unknown>) => Promise<void>;
}) {
  const [value, setValue] = useState<SettingsData>({});
  const [apiKey, setApiKey] = useState("");
  const [argoToken, setArgoToken] = useState("");
  const [alertmanagerToken, setAlertmanagerToken] = useState("");
  const [githubClientId, setGithubClientId] = useState("");
  const [githubClientSecret, setGithubClientSecret] = useState("");
  const [setupToken, setSetupToken] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const load = async () => {
    setLoading(true);
    try {
      setValue(await api<SettingsData>("/api/v1/configuration/connections"));
      setError("");
    } catch (e) {
      setError(
        e instanceof Error ? e.message : "Could not load connection settings",
      );
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- first load of a polled API; setState runs after the request resolves. Replaced by the event stream in M9.
    void load();
  }, []);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError("");
    await run("Connection settings saved.", async () => {
      await put("/api/v1/configuration/connections", {
        model: value.model || "",
        api_key: apiKey,
        api_base: value.llm_api_base || "",
        prometheus_url: value.prometheus_url || "",
        loki_url: value.loki_url || "",
        argocd_url: value.argocd_url || "",
        argocd_application: value.argocd_application || "online-boutique",
        argocd_token: argoToken,
        alertmanager_webhook_token: alertmanagerToken,
      });
      setApiKey("");
      setArgoToken("");
      setAlertmanagerToken("");
      await load();
    });
  };

  const updateGithubCredentials = async (event: FormEvent) => {
    event.preventDefault();
    setError("");
    await run(
      "GitHub OAuth credentials saved. Sign out and sign in again before reconnecting GitHub.",
      async () => {
        await put("/api/v1/setup/github/credentials", {
          client_id: githubClientId.trim(),
          client_secret: githubClientSecret,
          setup_token: setupToken,
        });
        setGithubClientId("");
        setGithubClientSecret("");
        setSetupToken("");
      },
    );
  };

  return (
    <Card
      eyebrow="Connections"
      title="Provider and runtime access"
      className="span-2"
    >
      <p className="muted">
        These values are saved for your signed-in account. URLs must be
        reachable from the API container or pod. Secrets are encrypted in the
        persistent database; leave a secret field blank to keep its saved value.
      </p>
      {loading ? (
        <p className="fine">Loading saved connection settings…</p>
      ) : (
        <form className="form connection-form" onSubmit={submit}>
          <div className="connection-section">
            <h3>Model provider</h3>
            <p className="fine">
              Used for incident analysis and repair proposals. The API validates
              it with a short request before saving.
            </p>
            <label>
              LiteLLM model ID
              <input
                value={value.model || ""}
                onChange={(e) => setValue({ ...value, model: e.target.value })}
                placeholder="openai/gpt-4.1-mini"
              />
            </label>
            <label>
              API base URL <span className="muted">(optional)</span>
              <input
                type="url"
                value={value.llm_api_base || ""}
                onChange={(e) =>
                  setValue({ ...value, llm_api_base: e.target.value })
                }
                placeholder="Provider default"
              />
            </label>
            <label>
              API key
              <input
                type="password"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                autoComplete="new-password"
                placeholder={
                  value.llm_api_key_configured
                    ? "Saved securely · leave blank to keep"
                    : "Paste provider API key"
                }
              />
            </label>
          </div>
          <div className="connection-section">
            <h3>Telemetry</h3>
            <p className="fine">
              Read-only Prometheus and Loki endpoints used as evidence.
            </p>
            <label>
              Prometheus URL
              <input
                type="url"
                value={value.prometheus_url || ""}
                onChange={(e) =>
                  setValue({ ...value, prometheus_url: e.target.value })
                }
                placeholder="http://prometheus:9090"
              />
            </label>
            <label>
              Loki URL
              <input
                type="url"
                value={value.loki_url || ""}
                onChange={(e) =>
                  setValue({ ...value, loki_url: e.target.value })
                }
                placeholder="http://loki:3100"
              />
            </label>
          </div>
          <div className="connection-section">
            <h3>Argo CD</h3>
            <p className="fine">
              Status is read only. Use a token that cannot sync, modify or
              delete applications.
            </p>
            <label>
              Argo CD URL
              <input
                type="url"
                value={value.argocd_url || ""}
                onChange={(e) =>
                  setValue({ ...value, argocd_url: e.target.value })
                }
                placeholder="https://argocd.example.com"
              />
            </label>
            <label>
              Application name
              <input
                value={value.argocd_application || "online-boutique"}
                onChange={(e) =>
                  setValue({ ...value, argocd_application: e.target.value })
                }
              />
            </label>
            <label>
              Read-only token
              <input
                type="password"
                value={argoToken}
                onChange={(e) => setArgoToken(e.target.value)}
                autoComplete="new-password"
                placeholder={
                  value.argocd_token_configured
                    ? "Saved securely · leave blank to keep"
                    : "Optional if Kubernetes RBAC can read the Application"
                }
              />
            </label>
          </div>
          <div className="connection-section">
            <h3>Alertmanager intake</h3>
            <p className="fine">
              Use the token in the <code>X-Alertmanager-Token</code> header.
              Remote alerts must include this account&apos;s GitHub login as the{" "}
              <code>dashboard_owner</code> label.
            </p>
            <label>
              Webhook token
              <input
                type="password"
                value={alertmanagerToken}
                onChange={(e) => setAlertmanagerToken(e.target.value)}
                autoComplete="new-password"
                placeholder={
                  value.alertmanager_webhook_token_configured
                    ? "Saved securely · leave blank to keep"
                    : "Optional shared secret for alert intake"
                }
              />
            </label>
          </div>
          <div className="connection-section">
            <h3>GitHub App sign-in</h3>
            <p className="fine">
              Use the Client ID and client secret from this same GitHub App’s{" "}
              <b>Credentials</b> page. Updating these values does not change
              repository access. Sign out and sign in again after saving.
            </p>
            <label>
              OAuth Client ID
              <input
                value={githubClientId}
                onChange={(e) => setGithubClientId(e.target.value)}
                autoComplete="off"
                placeholder="Client ID from GitHub App credentials"
              />
            </label>
            <label>
              OAuth client secret
              <input
                type="password"
                value={githubClientSecret}
                onChange={(e) => setGithubClientSecret(e.target.value)}
                autoComplete="new-password"
                placeholder="Generate or copy the secret for this GitHub App"
              />
            </label>
            <label>
              Operator bootstrap token{" "}
              <span className="muted">(remote dashboards only)</span>
              <input
                type="password"
                value={setupToken}
                onChange={(e) => setSetupToken(e.target.value)}
                autoComplete="off"
              />
            </label>
            <button
              type="button"
              className="btn secondary"
              disabled={!githubClientId.trim() || !githubClientSecret}
              onClick={updateGithubCredentials}
            >
              Update GitHub OAuth credentials
            </button>
          </div>
          {error && (
            <p className="callout warn" role="alert">
              {error}
            </p>
          )}
          <button className="btn primary" disabled={loading || !configuration}>
            Save and check connections
          </button>
        </form>
      )}
    </Card>
  );
}
