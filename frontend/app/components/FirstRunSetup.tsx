"use client";

import { FormEvent, useState } from "react";
import { put } from "../lib/api";

type Props = { onComplete: () => void };

export function FirstRunSetup({ onComplete }: Props) {
  const [appId, setAppId] = useState("");
  const [slug, setSlug] = useState("");
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [privateKey, setPrivateKey] = useState("");
  // Mounted only after a client-side fetch, so window is always available here.
  const [publicUrl, setPublicUrl] = useState(() => window.location.origin);
  const [setupToken, setSetupToken] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      await put("/api/v1/setup/github", {
        app_id: appId,
        app_slug: slug,
        client_id: clientId,
        client_secret: clientSecret,
        private_key_pem: privateKey,
        public_url: publicUrl,
        setup_token: setupToken,
      });
      setClientSecret("");
      setPrivateKey("");
      setSetupToken("");
      onComplete();
    } catch (e) {
      setError(
        e instanceof Error ? e.message : "Could not save GitHub App settings",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="auth-wall">
      <section className="auth-card card setup-first-run">
        <span className="brand-mark">IP</span>
        <p className="eyebrow">Incident-to-PR · first run</p>
        <h1>Connect the dashboard to GitHub</h1>
        <p className="muted">
          Create a GitHub App with Metadata read, Contents read/write, Pull
          requests read/write, Checks read, and Commit statuses read. Set its
          OAuth callback URL to{" "}
          <code>
            {publicUrl || "&lt;dashboard-origin&gt;"}
            /api/v1/auth/github/callback
          </code>{" "}
          and its setup URL to{" "}
          <code>
            {publicUrl || "&lt;dashboard-origin&gt;"}/api/v1/github/callback
          </code>
          . Enter its credentials below. Secrets are encrypted in the app
          database and never sent back to the browser.
        </p>
        <form className="form" onSubmit={submit}>
          <label>
            Dashboard public origin
            <input
              required
              type="url"
              value={publicUrl}
              onChange={(e) => setPublicUrl(e.target.value)}
              placeholder="https://incident.example.com"
            />
          </label>
          <label>
            GitHub App ID
            <input
              required
              value={appId}
              onChange={(e) => setAppId(e.target.value)}
              autoComplete="off"
            />
          </label>
          <label>
            GitHub App slug
            <input
              required
              value={slug}
              onChange={(e) => setSlug(e.target.value)}
              autoComplete="off"
            />
          </label>
          <label>
            OAuth client ID
            <input
              required
              value={clientId}
              onChange={(e) => setClientId(e.target.value)}
              autoComplete="off"
            />
          </label>
          <label>
            OAuth client secret
            <input
              required
              type="password"
              value={clientSecret}
              onChange={(e) => setClientSecret(e.target.value)}
              autoComplete="new-password"
            />
          </label>
          <label>
            App private key (.pem)
            <input
              required
              type="file"
              accept=".pem,text/plain"
              onChange={async (e) => {
                const file = e.target.files?.[0];
                if (file) setPrivateKey(await file.text());
              }}
            />
            <small>
              {privateKey
                ? "PEM loaded in this page; it is uploaded only when you save."
                : "Select the private key downloaded from GitHub."}
            </small>
          </label>
          <label>
            Operator bootstrap token{" "}
            <span className="muted">(remote deployments only)</span>
            <input
              type="password"
              value={setupToken}
              onChange={(e) => setSetupToken(e.target.value)}
              autoComplete="off"
            />
          </label>
          {error && (
            <p className="callout warn" role="alert">
              {error}
            </p>
          )}
          <button className="btn primary" disabled={busy || !privateKey}>
            {busy ? "Saving securely…" : "Save GitHub connection"}
          </button>
        </form>
      </section>
    </main>
  );
}
