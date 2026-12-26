"use client";

import React, { useEffect, useState } from "react";
import { API_URL } from "../config";

interface AlertRule {
  id: string;
  label: string;
  category: "core" | "supporting" | "exception";
  level: string;
  formal: string;
  plain_english: string;
  all: string[];
  none: string[];
  why: string;
}

interface SimpleRule {
  id: string;
  formal: string;
  description: string;
}

interface KnowledgeBase {
  name: string;
  version: string;
  description: string;
  parameters: Record<string, number>;
  zone_ontology: SimpleRule[];
  evidence_rules: SimpleRule[];
  classification_rules: SimpleRule[];
  flag_rules: SimpleRule[];
  alert_rules: AlertRule[];
  action_rules: (SimpleRule & { level: string; actions: string[] })[];
}

interface KrrDecision {
  level: string;
  zone: string;
  core_rule: string | null;
  rules_fired: string[];
  event_types: string[];
  flags: string[];
  reason: string;
  actions: string[];
  facts: Record<string, string>;
}

interface LiveCameraKrr {
  id: number;
  name: string;
  status: string;
  has_stove_zone: boolean;
  facts: Record<string, string>;
  decision: KrrDecision | null;
}

interface SimState {
  fire_stove: boolean;
  fire_other: boolean;
  smoke: boolean;
  person_near: boolean;
  growing: boolean;
  flickering: boolean;
  no_person_long: boolean;
}

const DEFAULT_SIM: SimState = {
  fire_stove: true,
  fire_other: false,
  smoke: false,
  person_near: true,
  growing: false,
  flickering: true,
  no_person_long: false,
};

const LEVEL_STYLES: Record<string, string> = {
  critical: "bg-red-600/20 border-red-500/50 text-red-300",
  danger: "bg-orange-500/20 border-orange-500/40 text-orange-300",
  warning: "bg-amber-500/20 border-amber-500/40 text-amber-300",
  normal: "bg-emerald-500/20 border-emerald-500/40 text-emerald-300",
  none: "bg-white/5 border-white/10 text-gray-300",
};

const FACT_BADGE: Record<string, string> = {
  supported: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  negated: "bg-gray-700/40 text-gray-300 border-white/10",
  unknown: "bg-amber-500/15 text-amber-300 border-amber-500/30",
};

const SCENARIOS: { label: string; state: SimState }[] = [
  {
    label: "Rule 1: Normal",
    state: { fire_stove: true, fire_other: false, smoke: false, person_near: true, growing: false, flickering: true, no_person_long: false },
  },
  {
    label: "Rule 2: Danger",
    state: { fire_stove: false, fire_other: true, smoke: false, person_near: false, growing: false, flickering: true, no_person_long: false },
  },
  {
    label: "Rule 3: Critical",
    state: { fire_stove: false, fire_other: true, smoke: true, person_near: false, growing: false, flickering: true, no_person_long: false },
  },
  {
    label: "Unattended Stove",
    state: { fire_stove: true, fire_other: false, smoke: false, person_near: false, growing: false, flickering: true, no_person_long: true },
  },
  {
    label: "Growing Stove Fire",
    state: { fire_stove: true, fire_other: false, smoke: false, person_near: true, growing: true, flickering: true, no_person_long: false },
  },
  {
    label: "Static Red Lamp",
    state: { fire_stove: false, fire_other: true, smoke: false, person_near: false, growing: false, flickering: false, no_person_long: false },
  },
];

const SIM_TOGGLES: { key: keyof SimState; label: string; help: string }[] = [
  { key: "fire_stove", label: "Fire on Stove Zone", help: "Fire box center inside drawn stove zone (expected_flame)" },
  { key: "fire_other", label: "Fire Outside Stove Zone", help: "Fire box center outside stove zone (unexpected_flame)" },
  { key: "smoke", label: "Smoke Seen by Camera", help: "Camera detects smoke in >= 3 of last 5 sampled frames" },
  { key: "person_near", label: "Person Near Stove", help: "YOLOv8n COCO person box overlaps or is near stove zone" },
  { key: "no_person_long", label: "No Person > Timeout", help: "No person seen near stove for 3+ minutes" },
  { key: "growing", label: "Fire Growing", help: "Fire box area grew > 1.3x over recent frames" },
  { key: "flickering", label: "Fire Flickering", help: "Box area/shape varies between frames (rejects static lamps)" },
];

export default function KrrModal({ isOpen, onClose }: { isOpen: boolean; onClose: () => void }) {
  const [tab, setTab] = useState<"rules" | "simulator" | "live">("rules");
  const [kb, setKb] = useState<KnowledgeBase | null>(null);
  const [prolog, setProlog] = useState("");
  const [error, setError] = useState("");
  const [sim, setSim] = useState<SimState>(DEFAULT_SIM);
  const [simResult, setSimResult] = useState<KrrDecision | null>(null);
  const [liveCameras, setLiveCameras] = useState<LiveCameraKrr[]>([]);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!isOpen) return;
    const controller = new AbortController();
    fetch(`${API_URL}/krr/rules`, { signal: controller.signal })
      .then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((data) => {
        setKb(data.knowledge_base);
        setProlog(data.prolog || "");
        setError("");
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(`Failed to load knowledge base: ${err instanceof Error ? err.message : "connection error"}`);
      });
    return () => controller.abort();
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen || tab !== "simulator") return;
    const controller = new AbortController();
    fetch(`${API_URL}/krr/simulate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(sim),
      signal: controller.signal,
    })
      .then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((data) => setSimResult(data))
      .catch(() => {
        // Keep previous preview on abort or transient failure.
      });
    return () => controller.abort();
  }, [isOpen, tab, sim]);

  useEffect(() => {
    if (!isOpen || tab !== "live") return;
    const controller = new AbortController();
    const loadLive = () => {
      fetch(`${API_URL}/krr/status`, { signal: controller.signal })
        .then((res) => (res.ok ? res.json() : null))
        .then((data) => {
          if (data?.cameras) setLiveCameras(data.cameras);
        })
        .catch(() => {});
    };
    loadLive();
    const timer = window.setInterval(loadLive, 2000);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [isOpen, tab]);

  if (!isOpen) return null;

  const coreRules = kb?.alert_rules.filter((rule) => rule.category === "core") ?? [];
  const otherRules = kb?.alert_rules.filter((rule) => rule.category !== "core") ?? [];

  const copyProlog = async () => {
    try {
      await navigator.clipboard.writeText(prolog);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Ignore clipboard failures.
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-sm p-4">
      <div role="dialog" aria-modal="true" aria-labelledby="krr-title" className="bg-[#0a0a0a] border border-white/10 rounded-2xl w-full max-w-5xl max-h-[90vh] flex flex-col shadow-2xl overflow-hidden">
        <div className="p-5 border-b border-white/10 flex items-center justify-between gap-4">
          <div>
            <h2 id="krr-title" className="text-xl font-bold text-white">Knowledge Base &amp; KRR Reasoning Engine</h2>
            <p className="text-xs text-gray-400 mt-0.5">Camera-only rule-based inference (loaded from <span className="font-mono text-amber-300">knowledge_base.json</span>)</p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close KRR modal" className="text-gray-400 hover:text-white p-2">✕</button>
        </div>

        <div className="flex border-b border-white/10">
          {(
            [
              { id: "rules", label: "Rules & Ontology" },
              { id: "simulator", label: "Interactive Rule Simulator" },
              { id: "live", label: "Live Facts & Prolog KB" },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
              className={`flex-1 py-3 px-3 text-xs sm:text-sm font-medium transition-colors ${tab === item.id ? "bg-white/5 text-white border-b-2 border-amber-500" : "text-gray-400 hover:text-white"}`}
            >
              {item.label}
            </button>
          ))}
        </div>

        <div className="flex-1 overflow-y-auto p-5 space-y-5">
          {error && <p role="alert" className="text-sm bg-red-500/10 text-red-300 rounded-lg p-3">{error}</p>}

          {tab === "rules" && (
            <div className="space-y-6">
              <div>
                <h3 className="text-sm font-semibold text-white mb-3">Core Detection Rules</h3>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  {coreRules.map((rule) => (
                    <div key={rule.id} className={`rounded-xl border p-4 space-y-2 ${LEVEL_STYLES[rule.level] || LEVEL_STYLES.none}`}>
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-bold text-sm">{rule.label}</span>
                        <span className="font-mono text-[10px] px-2 py-0.5 rounded bg-black/40">{rule.id}</span>
                      </div>
                      <p className="text-xs text-white/90 leading-relaxed">&ldquo;{rule.plain_english}&rdquo;</p>
                      <p className="font-mono text-[11px] bg-black/40 rounded p-2 text-white/80 break-words">{rule.formal}</p>
                    </div>
                  ))}
                </div>
              </div>

              {otherRules.length > 0 && (
                <div>
                  <h3 className="text-sm font-semibold text-white mb-2">Default Reasoning Exceptions</h3>
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                    {otherRules.map((rule) => (
                      <div key={rule.id} className="rounded-xl border border-white/10 bg-white/[0.03] p-3 space-y-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-semibold text-white">{rule.label}</span>
                          <span className={`text-[10px] uppercase px-1.5 py-0.5 rounded border ${LEVEL_STYLES[rule.level] || LEVEL_STYLES.none}`}>{rule.level}</span>
                        </div>
                        <p className="text-[11px] text-gray-300">{rule.plain_english}</p>
                        <p className="font-mono text-[10px] text-gray-400 break-words">{rule.formal}</p>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {kb && (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="rounded-xl border border-white/10 bg-white/[0.02] p-4 space-y-2">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-gray-400">Zone Ontology &amp; Voting</h3>
                    {[...kb.zone_ontology, ...kb.evidence_rules].map((item) => (
                      <div key={item.id} className="border-t border-white/5 pt-2 first:border-t-0 first:pt-0">
                        <div className="flex items-center gap-2 text-xs text-white font-medium">
                          <span className="font-mono text-amber-300">{item.id}</span>
                          <span>{item.description}</span>
                        </div>
                        <p className="font-mono text-[10px] text-gray-400 mt-1">{item.formal}</p>
                      </div>
                    ))}
                  </div>

                  <div className="rounded-xl border border-white/10 bg-white/[0.02] p-4 space-y-2">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-gray-400">Action Policy (Camera-Only)</h3>
                    {kb.action_rules.map((item) => (
                      <div key={item.id} className="border-t border-white/5 pt-2 first:border-t-0 first:pt-0 flex flex-col gap-0.5">
                        <div className="flex items-center justify-between gap-2 text-xs">
                          <span className="font-mono text-amber-300">{item.id} · {item.level.toUpperCase()}</span>
                          <span className="text-[10px] text-gray-400 font-mono">{item.actions.join(", ")}</span>
                        </div>
                        <p className="text-[11px] text-gray-300">{item.description}</p>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {tab === "simulator" && (
            <div className="space-y-5">
              <div className="flex flex-wrap gap-2">
                {SCENARIOS.map((preset) => (
                  <button
                    key={preset.label}
                    type="button"
                    onClick={() => setSim(preset.state)}
                    className="px-3 py-1.5 rounded-lg border border-white/10 bg-white/5 hover:bg-white/10 text-xs text-white"
                  >
                    {preset.label}
                  </button>
                ))}
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
                <div className="rounded-xl border border-white/10 bg-white/[0.02] p-4 space-y-2.5">
                  <h3 className="text-sm font-semibold text-white mb-1">Camera Evidence Toggles</h3>
                  {SIM_TOGGLES.map((item) => (
                    <label key={item.key} className="flex items-start gap-3 p-2 rounded-lg hover:bg-white/5 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={sim[item.key]}
                        onChange={(event) => {
                          const checked = event.target.checked;
                          setSim((prev) => ({
                            ...prev,
                            [item.key]: checked,
                            ...(item.key === "person_near" && checked ? { no_person_long: false } : {}),
                            ...(item.key === "no_person_long" && checked ? { person_near: false } : {}),
                          }));
                        }}
                        className="mt-0.5 accent-amber-500"
                      />
                      <div>
                        <span className="text-xs font-medium text-white block">{item.label}</span>
                        <span className="text-[11px] text-gray-400">{item.help}</span>
                      </div>
                    </label>
                  ))}
                </div>

                <div className="space-y-4">
                  {simResult && (
                    <div className={`rounded-xl border p-5 space-y-3 ${LEVEL_STYLES[simResult.level] || LEVEL_STYLES.none}`}>
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs uppercase tracking-widest opacity-80">Inference Result</span>
                        <span className="font-mono text-xs px-2 py-0.5 rounded bg-black/40">{simResult.zone}</span>
                      </div>
                      <div className="text-3xl font-black tracking-tight uppercase">{simResult.level === "none" ? "No Alert" : simResult.level}</div>
                      {simResult.core_rule && <div className="text-sm font-semibold">{simResult.core_rule}</div>}
                      <p className="text-xs text-white/90 leading-relaxed">{simResult.reason}</p>
                      <div className="pt-2 border-t border-white/10 space-y-2 text-[11px]">
                        <div>
                          <span className="opacity-75 mr-2">Rules Fired:</span>
                          <span className="inline-flex flex-wrap gap-1">
                            {simResult.rules_fired.length ? simResult.rules_fired.map((id) => <span key={id} className="font-mono px-1.5 py-0.5 rounded bg-black/40">{id}</span>) : "none"}
                          </span>
                        </div>
                        <div>
                          <span className="opacity-75 mr-2">Actions:</span>
                          <span className="font-mono">{simResult.actions.length ? simResult.actions.join(", ") : "none"}</span>
                        </div>
                        {simResult.flags.length > 0 && (
                          <div>
                            <span className="opacity-75 mr-2">Flags:</span>
                            <span className="font-mono">{simResult.flags.join(", ")}</span>
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                  <p className="text-xs text-gray-400 leading-relaxed">
                    Non-monotonic reasoning demo: click <strong className="text-white">Unattended Stove</strong> to trigger Warning, then check <strong className="text-white">Person Near Stove</strong> to watch the Warning withdraw back to <strong className="text-emerald-300">Rule 1: Normal</strong>.
                  </p>
                </div>
              </div>
            </div>
          )}

          {tab === "live" && (
            <div className="space-y-5">
              <div>
                <h3 className="text-sm font-semibold text-white mb-2">Live Camera Evidence States (3-Valued Logic)</h3>
                {liveCameras.length === 0 ? (
                  <p className="text-xs text-gray-500">No cameras available.</p>
                ) : (
                  <div className="space-y-3">
                    {liveCameras.map((cam) => (
                      <div key={cam.id} className="rounded-xl border border-white/10 bg-white/[0.02] p-4 space-y-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <span className="text-sm font-semibold text-white">{cam.name}</span>
                            <span className="text-[11px] text-gray-400">({cam.has_stove_zone ? "Stove zone configured" : "No stove zone drawn — fire defaults to unexpected zone"})</span>
                          </div>
                          {cam.decision && (
                            <span className={`text-xs font-semibold uppercase px-2 py-0.5 rounded border ${LEVEL_STYLES[cam.decision.level] || LEVEL_STYLES.none}`}>
                              {cam.decision.level}{cam.decision.core_rule ? ` · ${cam.decision.core_rule}` : ""}
                            </span>
                          )}
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          {Object.entries(cam.facts || {}).length === 0 ? (
                            <span className="text-xs text-gray-500">Waiting for sampled frames…</span>
                          ) : (
                            Object.entries(cam.facts).map(([fact, state]) => (
                              <span key={fact} className={`text-[10px] font-mono px-2 py-0.5 rounded border ${FACT_BADGE[state] || FACT_BADGE.unknown}`}>
                                {fact}: {state}
                              </span>
                            ))
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div>
                <div className="flex items-center justify-between mb-2">
                  <h3 className="text-sm font-semibold text-white">SWI-Prolog Knowledge Base (<span className="font-mono text-amber-300">knowledge_base.pl</span>)</h3>
                  <button type="button" onClick={() => void copyProlog()} className="px-3 py-1 rounded bg-white/10 hover:bg-white/15 text-xs text-white">
                    {copied ? "Copied!" : "Copy Prolog"}
                  </button>
                </div>
                <pre className="text-[11px] font-mono bg-black border border-white/10 rounded-xl p-4 overflow-x-auto text-gray-300 max-h-72">{prolog || "Prolog file not found."}</pre>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
