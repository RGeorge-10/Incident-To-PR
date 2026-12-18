"use client";

import { useEffect, useState } from "react";
import { api, put } from "../lib/api";
import { Card } from "./ui";

type Operations = {
  kill_switch: boolean;
  tokens_today: number;
  requests_today: number;
  cost_usd_today: number | null;
  max_tokens_per_day: number;
  max_tokens_per_incident: number;
};

/** Token use against the caps, and the control that stops all analysis and PR creation. */
export function KillSwitchCard() {
  const [operations, setOperations] = useState<Operations | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<Operations>("/api/v1/operations")
      .then(setOperations)
      .catch(() => setError("Could not load usage and the kill switch state."));
  }, []);

  const toggle = async () => {
    if (!operations) return;
    setBusy(true);
    setError("");
    try {
      setOperations(
        await put<Operations>("/api/v1/operations/kill-switch", {
          on: !operations.kill_switch,
        }),
      );
    } catch {
      setError("The kill switch could not be changed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card eyebrow="Operations" title="Usage and kill switch">
      {error && <p className="fine">{error}</p>}
      {!operations && !error && <p className="muted">Loading…</p>}
      {operations && (
        <>
          <p className="muted">
            Model tokens today: {operations.tokens_today.toLocaleString()} of{" "}
            {operations.max_tokens_per_day.toLocaleString()} (
            {operations.requests_today} requests). Cap per incident:{" "}
            {operations.max_tokens_per_incident.toLocaleString()}.
            {operations.cost_usd_today != null &&
              ` Cost recorded today: $${operations.cost_usd_today.toFixed(4)}.`}
          </p>
          <p>
            <b>
              {operations.kill_switch
                ? "The kill switch is ON. No analysis runs and no pull request is created."
                : "The kill switch is off."}
            </b>
          </p>
          <button className="btn ghost" disabled={busy} onClick={toggle}>
            {operations.kill_switch
              ? "Allow analysis and pull requests again"
              : "Stop all analysis and pull requests"}
          </button>
        </>
      )}
    </Card>
  );
}
