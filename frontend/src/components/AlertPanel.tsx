"use client";

import React, { useEffect, useRef, useState } from "react";
import { useLanguage } from "../context/LanguageContext";
import { API_URL } from "../config";

// Define types
export interface Alert {
  id?: number;
  timestamp: string;
  type: string;
  confidence: number;
  snapshot?: string;
  camera_id?: number | null;
  camera_name?: string | null;
  alert_level?: string | null;
  zone?: string | null;
  rules_fired?: string[];
  reason?: string | null;
  user_reply?: string | null;
}

interface AlertPanelProps {
  alerts: Alert[];
  error: boolean;
  liveAlert?: Alert | null;
  onReply?: (eventId: number, reply: "confirm" | "false_alarm") => void;
}

const ALERT_STYLES: Record<string, { card: string; dot: string; badge: string }> = {
  critical: {
    card: "bg-red-600/15 border-red-500/40",
    dot: "bg-red-500 animate-ping",
    badge: "bg-red-500/20 text-red-300 border-red-500/40",
  },
  danger: {
    card: "bg-orange-500/12 border-orange-500/30",
    dot: "bg-orange-500 animate-pulse",
    badge: "bg-orange-500/20 text-orange-300 border-orange-500/40",
  },
  warning: {
    card: "bg-amber-500/10 border-amber-500/25",
    dot: "bg-amber-400",
    badge: "bg-amber-500/20 text-amber-300 border-amber-500/30",
  },
  normal: {
    card: "bg-emerald-500/10 border-emerald-500/25",
    dot: "bg-emerald-400",
    badge: "bg-emerald-500/20 text-emerald-300 border-emerald-500/30",
  },
};

const ZONE_LABELS: Record<string, string> = {
  stove_zone: "Stove Zone (expected)",
  unexpected_zone: "Outside Stove Zone",
};

const AlertPanel = ({ alerts, error, liveAlert, onReply }: AlertPanelProps) => {
  const { t } = useLanguage();
  const [isSoundEnabled, setIsSoundEnabled] = useState(false);
  const [selectedSnapshot, setSelectedSnapshot] = useState<string | null>(null);
  const audioContext = useRef<AudioContext | null>(null);
  const heardAlertIds = useRef(new Set<string>());

  useEffect(() => () => { void audioContext.current?.close(); }, []);

  // Sync sound settings with backend on mount
  useEffect(() => {
    const fetchSoundSetting = async () => {
      try {
        const res = await fetch(`${API_URL}/settings`);
        if (res.ok) {
          const json = await res.json();
          if (json.settings && json.settings.alarm_sound_enabled !== undefined) {
            setIsSoundEnabled(json.settings.alarm_sound_enabled === "true");
          }
        }
      } catch (error) {
        console.warn("Could not fetch sound setting, default to false", error);
      }
    };
    fetchSoundSetting();
    window.addEventListener("settings-updated", fetchSoundSetting);
    return () => window.removeEventListener("settings-updated", fetchSoundSetting);
  }, []);

  // Audio effect for alarms
  useEffect(() => {
    if (!liveAlert) return;
    const latest = liveAlert;
    const key = String(latest.id ?? `${latest.timestamp}:${latest.type}:${latest.camera_id ?? "unknown"}`);
    if (heardAlertIds.current.has(key)) return;
    heardAlertIds.current.add(key);
    // Bound memory during long monitoring sessions.
    if (heardAlertIds.current.size > 1000) {
      const oldest = heardAlertIds.current.values().next().value;
      if (oldest !== undefined) heardAlertIds.current.delete(oldest);
    }
    // Only sound siren for Danger and Critical (report FR8 / Table 5.3).
    const level = (latest.alert_level || (latest.type === "fire" ? "danger" : "warning")).toLowerCase();
    if (!isSoundEnabled || !["danger", "critical"].includes(level)) return;
    const play = async () => {
      const context = audioContext.current ?? new AudioContext();
      audioContext.current = context;
      await context.resume();
      for (let index = 0; index < 3; index++) {
        const start = context.currentTime + index * 0.4;
        const oscillator = context.createOscillator();
        const gain = context.createGain();
        oscillator.type = "sine";
        oscillator.frequency.value = 880;
        gain.gain.setValueAtTime(0, start);
        gain.gain.linearRampToValueAtTime(0.18, start + 0.02);
        gain.gain.linearRampToValueAtTime(0, start + 0.25);
        oscillator.connect(gain);
        gain.connect(context.destination);
        oscillator.start(start);
        oscillator.stop(start + 0.3);
        oscillator.onended = () => { oscillator.disconnect(); gain.disconnect(); };
      }
    };
    void play().catch(error => console.warn("Enable sound with the alarm button to allow browser playback", error));
  }, [liveAlert, isSoundEnabled]);

  const handleToggleSound = async () => {
    const nextVal = !isSoundEnabled;
    if (nextVal) {
      audioContext.current ??= new AudioContext();
      void audioContext.current.resume().catch(error => console.warn("Sound unavailable", error));
    }
    setIsSoundEnabled(nextVal);
    try {
      const response = await fetch(`${API_URL}/settings`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key: "alarm_sound_enabled", value: nextVal ? "true" : "false" })
      });
      if (!response.ok) throw new Error("Sound setting was not saved");
    } catch (e) {
      setIsSoundEnabled(!nextVal);
      console.error("Failed to save sound settings on backend", e);
    }
  };

  const handleReply = async (event: React.MouseEvent, alertId: number, reply: "confirm" | "false_alarm") => {
    event.stopPropagation();
    try {
      const response = await fetch(`${API_URL}/events/${alertId}/reply`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reply }),
      });
      if (response.ok) onReply?.(alertId, reply);
    } catch (err) {
      console.error("Failed to save event reply", err);
    }
  };

  if (error) {
    return (
      <div className="flex flex-col h-full bg-gray-900/50 backdrop-blur-xl border border-white/5 rounded-2xl overflow-hidden p-4 items-center justify-center text-center">
        <div className="w-2 h-2 bg-yellow-500 rounded-full animate-pulse mb-2" />
        <h3 className="text-sm font-bold text-white">{t.common.loading}</h3>
        <p className="text-xs text-gray-500 mt-1">{t.common.waitingBackend}</p>
      </div>
    );
  }

  return (
    <div className="flex flex-col h-full w-full">
      {selectedSnapshot && (
        <div 
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-sm p-4"
          onClick={() => setSelectedSnapshot(null)}
        >
          <div className="relative max-w-4xl w-full bg-gray-900 rounded-2xl overflow-hidden border border-white/10">
            <button 
              className="absolute top-4 right-4 p-2 bg-black/50 text-white rounded-full hover:bg-white/20 transition-colors"
              onClick={() => setSelectedSnapshot(null)}
            >
              <svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>
            </button>
            <img src={`${API_URL}${selectedSnapshot}`} alt="Event Snapshot" className="w-full h-auto" />
            <div className="p-4 bg-black/50 absolute bottom-0 w-full backdrop-blur-md">
              <p className="text-white text-sm font-medium">{t.common.snapshotView}</p>
            </div>
          </div>
        </div>
      )}

      <div className="p-4 border-b border-white/5 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <h3 className="text-lg font-bold text-white tracking-wide">
            {t.alerts.title}
          </h3>
          <span className="text-xs font-mono text-gray-500">
            {alerts.length} {t.alerts.event}
          </span>
        </div>
        <button
          onClick={handleToggleSound}
          className={`p-2 rounded-lg transition-colors ${
            isSoundEnabled 
              ? "bg-white/10 text-white hover:bg-white/20" 
              : "text-gray-500 hover:text-white hover:bg-white/5"
          }`}
          title={isSoundEnabled ? t.common.mute : t.common.unmute}
        >
          {isSoundEnabled ? (
            <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" />
              <path d="M15.54 8.46a5 5 0 0 1 0 7.07" />
              <path d="M19.07 4.93a10 10 0 0 1 0 14.14" />
            </svg>
          ) : (
            <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" />
              <line x1="23" y1="9" x2="17" y2="15" />
              <line x1="17" y1="9" x2="23" y2="15" />
            </svg>
          )}
        </button>
      </div>

      <div className="flex-1 overflow-y-auto p-4 space-y-3 custom-scrollbar min-h-0">
        {alerts.length === 0 ? (
          <div className="text-center text-gray-500 py-10 text-sm">
            {t.common.noDetections}
            <br />
            {t.common.systemNormal}
          </div>
        ) : (
          alerts.map((alert, idx) => {
            const level = (alert.alert_level || (alert.type === "fire" ? "danger" : "warning")).toLowerCase();
            const style = ALERT_STYLES[level] || ALERT_STYLES.warning;
            return (
            <div
              key={alert.id ?? idx}
              className={`group flex items-start gap-3 p-3 rounded-xl border ${style.card} transition-all hover:bg-white/5 animate-in slide-in-from-right-2 cursor-pointer`}
              onClick={() => alert.snapshot && setSelectedSnapshot(alert.snapshot)}
            >
              <div className={`w-2 h-2 mt-2 shrink-0 rounded-full ${style.dot}`} />
              <div className="flex-1 min-w-0">
                <div className="flex flex-wrap justify-between items-start gap-1">
                  <div className="flex items-center gap-2">
                    <span className={`text-[10px] font-bold uppercase px-1.5 py-0.5 rounded border ${style.badge}`}>
                      {level}
                    </span>
                    <h4 className="text-xs font-semibold text-white">
                      {alert.zone ? ZONE_LABELS[alert.zone] || alert.zone : (alert.type === "fire" ? t.alerts.fireDetected : t.alerts.smokeDetected)}
                    </h4>
                  </div>
                  <span className="text-[10px] text-gray-500 font-mono">
                    {alert.timestamp}
                  </span>
                </div>
                {alert.reason && (
                  <p className="text-xs text-white/85 mt-1.5 leading-snug">{alert.reason}</p>
                )}
                {alert.rules_fired && alert.rules_fired.length > 0 && (
                  <div className="flex flex-wrap gap-1 mt-1.5">
                    {alert.rules_fired.map((ruleId) => (
                      <span key={ruleId} className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-black/40 text-gray-300">
                        {ruleId}
                      </span>
                    ))}
                  </div>
                )}
                <div className="flex flex-wrap items-center justify-between gap-2 mt-2">
                  <p className="text-[11px] text-white/60">
                    {t.alerts.confidence}: {(alert.confidence * 100).toFixed(1)}%
                    {alert.camera_name ? ` · ${alert.camera_name}` : ""}
                  </p>
                  {alert.id != null && (
                    <div className="flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
                      {alert.user_reply ? (
                        <span className={`text-[10px] px-1.5 py-0.5 rounded ${alert.user_reply === "confirm" ? "bg-emerald-500/20 text-emerald-300" : "bg-gray-600/40 text-gray-300"}`}>
                          {alert.user_reply === "confirm" ? "Confirmed" : "False alarm"}
                        </span>
                      ) : (
                        <>
                          <button type="button" onClick={(e) => void handleReply(e, alert.id!, "confirm")} className="text-[10px] px-2 py-0.5 rounded bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-300">
                            Confirm
                          </button>
                          <button type="button" onClick={(e) => void handleReply(e, alert.id!, "false_alarm")} className="text-[10px] px-2 py-0.5 rounded bg-white/10 hover:bg-white/20 text-gray-300">
                            False alarm
                          </button>
                        </>
                      )}
                    </div>
                  )}
                </div>
              </div>
            </div>
            );
          })
        )}
      </div>
    </div>
  );
};

export default AlertPanel;
