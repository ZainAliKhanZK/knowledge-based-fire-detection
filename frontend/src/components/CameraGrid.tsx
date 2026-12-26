"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { useLanguage } from "../context/LanguageContext";
import { API_URL } from "../config";

type Point = [number, number];
type SourceMode = "phone" | "webcam" | "custom";
type PhonePresetId = "ip_webcam" | "droidcam" | "rtsp" | "custom";
type StreamProtocol = "http" | "https" | "rtsp" | "rtsps";

interface PhonePreset {
  id: PhonePresetId;
  label: string;
  protocol: StreamProtocol;
  port: string;
  path: string;
}

const PHONE_PRESETS: PhonePreset[] = [
  { id: "ip_webcam", label: "IP Webcam (Android)", protocol: "http", port: "8080", path: "/video" },
  { id: "droidcam", label: "DroidCam", protocol: "http", port: "4747", path: "/video" },
  { id: "rtsp", label: "RTSP Camera", protocol: "rtsp", port: "8554", path: "/live" },
  { id: "custom", label: "Custom", protocol: "http", port: "8080", path: "/video" },
];

interface Camera {
  id: number;
  name: string;
  source: string;
  is_active: boolean;
  status: "connected" | "disconnected" | "connecting";
  last_error?: string | null;
  roi?: Point[];
  krr?: {
    level: string;
    zone: string;
    core_rule: string | null;
    reason: string;
    rules_fired: string[];
    facts?: Record<string, string>;
  } | null;
  metrics?: {
    frames_processed: number;
    inference_ms: number | null;
    last_frame_at: string | null;
    processing_fps: number;
  };
}

interface BuildUrlResult {
  url: string;
  preview: string;
  error: string;
}

function buildPhoneUrl(options: {
  protocol: StreamProtocol;
  ip: string;
  port: string;
  path: string;
  username: string;
  password: string;
}): BuildUrlResult {
  const rawHost = options.ip.trim();
  if (!rawHost) return { url: "", preview: "", error: "" };
  if (rawHost.includes("://")) {
    try {
      const parsed = new URL(rawHost);
      if (!["http:", "https:", "rtsp:", "rtsps:"].includes(parsed.protocol)) {
        return { url: "", preview: "", error: "Use http://, https://, rtsp://, or rtsps://." };
      }
      const previewUrl = new URL(parsed.toString());
      if (previewUrl.password) previewUrl.password = "***";
      return { url: parsed.toString(), preview: previewUrl.toString(), error: "" };
    } catch {
      return { url: "", preview: "", error: "Enter a valid phone IP address or stream URL." };
    }
  }
  if (/\s/.test(rawHost)) {
    return { url: "", preview: "", error: "IP address cannot contain spaces." };
  }
  const host = rawHost.includes(":") && !rawHost.startsWith("[") ? `[${rawHost}]` : rawHost;
  const port = options.port.trim();
  if (port) {
    const portNum = Number(port);
    if (!Number.isInteger(portNum) || portNum < 1 || portNum > 65535) {
      return { url: "", preview: "", error: "Port must be between 1 and 65535." };
    }
  }
  const trimmedPath = options.path.trim();
  const normalizedPath = trimmedPath ? (trimmedPath.startsWith("/") ? trimmedPath : `/${trimmedPath}`) : "";
  const hostPart = port ? `${host}:${port}` : host;

  const username = options.username.trim();
  const password = options.password;
  let auth = "";
  let previewAuth = "";
  if (username || password) {
    const encodedUser = encodeURIComponent(username);
    auth = password ? `${encodedUser}:${encodeURIComponent(password)}@` : `${encodedUser}@`;
    previewAuth = password ? `${encodedUser}:***@` : `${encodedUser}@`;
  }

  return {
    url: `${options.protocol}://${auth}${hostPart}${normalizedPath}`,
    preview: `${options.protocol}://${previewAuth}${hostPart}${normalizedPath}`,
    error: "",
  };
}

async function responseError(response: Response) {
  const body = await response.json().catch(() => null);
  const detail = body?.detail ?? body?.message;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((entry: { msg?: string }) => entry.msg || "Invalid value").join("; ");
  return `Request failed (${response.status}).`;
}

function CameraPreview({ camera, points, onPoint }: { camera: Camera; points: Point[]; onPoint?: (point: Point) => void }) {
  const imageRef = useRef<HTMLImageElement>(null);
  const [imageSize, setImageSize] = useState({ width: 0, height: 0 });

  useEffect(() => {
    // Multipart streams can expose their first frame before emitting a load event.
    const updateSize = () => {
      const image = imageRef.current;
      if (!image?.naturalWidth || !image.naturalHeight) return;
      setImageSize((previous) => previous.width === image.naturalWidth && previous.height === image.naturalHeight ? previous : { width: image.naturalWidth, height: image.naturalHeight });
    };
    const timer = window.setInterval(updateSize, 500);
    return () => window.clearInterval(timer);
  }, []);

  const addPoint = (event: React.MouseEvent<HTMLDivElement>) => {
    const image = imageRef.current;
    if (!onPoint || !image?.naturalWidth || !image.naturalHeight) return;
    const bounds = image.getBoundingClientRect();
    const scale = Math.min(bounds.width / image.naturalWidth, bounds.height / image.naturalHeight);
    const width = image.naturalWidth * scale;
    const height = image.naturalHeight * scale;
    const x = event.clientX - bounds.left - (bounds.width - width) / 2;
    const y = event.clientY - bounds.top - (bounds.height - height) / 2;
    if (x < 0 || y < 0 || x > width || y > height || width === 0 || height === 0) return;
    onPoint([Number((x / width).toFixed(6)), Number((y / height).toFixed(6))]);
  };

  return (
    <div className={`relative w-full h-full bg-black ${onPoint ? "cursor-crosshair" : ""}`} onClick={onPoint ? addPoint : undefined}>
      {/* Native images are required for multipart camera streams. */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img ref={imageRef} src={`${API_URL}/video_feed/${camera.id}`} alt={`${camera.name} live preview`} className="w-full h-full object-contain" onLoad={(event) => setImageSize({ width: event.currentTarget.naturalWidth, height: event.currentTarget.naturalHeight })} />
      {imageSize.width > 0 && points.length > 0 && (
        <svg aria-hidden="true" className="absolute inset-0 w-full h-full pointer-events-none" viewBox={`0 0 ${imageSize.width} ${imageSize.height}`} preserveAspectRatio="xMidYMid meet">
          {points.length >= 3 ? <polygon points={points.map(([x, y]) => `${x * imageSize.width},${y * imageSize.height}`).join(" ")} fill="rgba(245,158,11,0.16)" stroke="#fbbf24" strokeWidth="2" vectorEffect="non-scaling-stroke" /> : <polyline points={points.map(([x, y]) => `${x * imageSize.width},${y * imageSize.height}`).join(" ")} fill="none" stroke="#fbbf24" strokeWidth="2" vectorEffect="non-scaling-stroke" />}
          {points.map(([x, y], index) => <circle key={index} cx={x * imageSize.width} cy={y * imageSize.height} r={Math.max(imageSize.width, imageSize.height) * 0.006} fill="#fbbf24" />)}
        </svg>
      )}
    </div>
  );
}

function RoiEditor({ camera, onClose, onSaved }: { camera: Camera; onClose: () => void; onSaved: (points: Point[]) => void }) {
  const [points, setPoints] = useState<Point[]>(() => (camera.roi || []).map(([x, y]) => [x, y]));
  const [coordinateX, setCoordinateX] = useState("");
  const [coordinateY, setCoordinateY] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  const addPoint = (point: Point) => {
    if (points.length >= 32) {
      setError("A detection region can contain at most 32 corners.");
      return;
    }
    setError("");
    setPoints((previous) => [...previous, point]);
  };

  const addCoordinate = () => {
    const x = Number(coordinateX);
    const y = Number(coordinateY);
    if (!coordinateX.trim() || !coordinateY.trim() || !Number.isFinite(x) || !Number.isFinite(y) || x < 0 || y < 0 || x > 1 || y > 1) {
      setError("Enter an X and Y coordinate between 0 and 1.");
      return;
    }
    addPoint([x, y]);
  };

  const save = async () => {
    if (points.length > 0 && (points.length < 3 || points.length > 32)) {
      setError("Choose 3–32 corners, or clear the region to detect in the whole frame.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const response = await fetch(`${API_URL}/cameras/${camera.id}/roi`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ points }),
      });
      if (!response.ok) throw new Error(await responseError(response));
      onSaved(points);
    } catch (error) {
      setError(error instanceof Error ? error.message : "Cannot save the detection region. Check the connection.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm p-4 flex items-center justify-center">
      <div role="dialog" aria-modal="true" aria-labelledby="roi-title" className="bg-[#0a0a0a] border border-white/10 rounded-2xl w-full max-w-3xl max-h-[90vh] overflow-y-auto">
        <div className="flex justify-between items-center p-5 border-b border-white/10"><h2 id="roi-title" className="font-bold text-white">Stove Zone (Expected Flame) · {camera.name}</h2><button type="button" onClick={onClose} aria-label="Close stove zone editor" className="text-gray-400 hover:text-white p-2" disabled={saving}>✕</button></div>
        <div className="p-5 space-y-4">
          <p className="text-sm text-gray-400">Draw the polygon around the stove. Fire inside this zone is classified as <strong className="text-emerald-300">expected_flame</strong> (Rule 1: Normal when a person is near and not growing). Fire anywhere outside is <strong className="text-orange-300">unexpected_flame</strong> (Rule 2: Danger, or Rule 3: Critical with smoke). Leave empty to treat all fire as outside the stove.</p>
          {error && <p role="alert" className="text-sm bg-red-500/10 text-red-300 rounded p-3">{error}</p>}
          <div className="h-[240px] sm:h-[360px] rounded-xl border border-white/10 overflow-hidden">
            {camera.is_active && camera.status !== "disconnected" ? <CameraPreview camera={camera} points={points} onPoint={saving ? undefined : addPoint} /> : <div className="h-full flex items-center justify-center p-6 text-sm text-gray-500">Preview unavailable. You can enter normalized coordinates below or activate the camera.</div>}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-gray-300 mr-auto">{points.length ? `${points.length} / 32 corners` : "Full frame"}</span>
            <button type="button" onClick={() => { setPoints((previous) => previous.slice(0, -1)); setError(""); }} disabled={!points.length || saving} className="px-3 py-2 text-xs bg-gray-800 rounded text-white disabled:opacity-40">Undo corner</button>
            <button type="button" onClick={() => { setPoints([]); setError(""); }} disabled={saving} className="px-3 py-2 text-xs bg-gray-800 rounded text-white disabled:opacity-40">Clear region</button>
          </div>
          <details className="rounded border border-white/10 p-3 text-sm text-gray-300">
            <summary className="cursor-pointer">Enter coordinates / view corners</summary>
            <p className="text-xs text-gray-500 mt-3">0,0 is the top-left; 1,1 is the bottom-right. This also works without a preview.</p>
            <div className="flex flex-wrap gap-2 items-end mt-3">
              <label className="text-xs space-y-1">X (0–1)<input aria-label="Corner X coordinate" type="number" min="0" max="1" step="0.01" value={coordinateX} onChange={(event) => setCoordinateX(event.target.value)} className="block bg-black border border-white/10 rounded p-2 w-24 text-white" disabled={saving} /></label>
              <label className="text-xs space-y-1">Y (0–1)<input aria-label="Corner Y coordinate" type="number" min="0" max="1" step="0.01" value={coordinateY} onChange={(event) => setCoordinateY(event.target.value)} className="block bg-black border border-white/10 rounded p-2 w-24 text-white" disabled={saving} /></label>
              <button type="button" onClick={addCoordinate} disabled={saving || points.length >= 32} className="text-xs bg-gray-800 text-white px-3 py-2 rounded disabled:opacity-40">Add corner</button>
            </div>
            {points.length > 0 && <ol className="text-xs text-gray-400 mt-3 grid grid-cols-2 sm:grid-cols-3 gap-1">{points.map(([x, y], index) => <li key={index}>{index + 1}: {x.toFixed(3)}, {y.toFixed(3)}</li>)}</ol>}
          </details>
        </div>
        <div className="p-5 border-t border-white/10 flex justify-end gap-3"><button type="button" onClick={onClose} disabled={saving} className="text-sm px-4 py-2 text-gray-300">Cancel</button><button type="button" onClick={save} disabled={saving} className="text-sm px-4 py-2 bg-amber-500 hover:bg-amber-400 text-black font-medium rounded disabled:opacity-50">{saving ? "Saving…" : "Save region"}</button></div>
      </div>
    </div>
  );
}

const CameraGrid = () => {
  const { t } = useLanguage();
  const [cameras, setCameras] = useState<Camera[]>([]);
  const [isAdding, setIsAdding] = useState(false);
  const [sourceMode, setSourceMode] = useState<SourceMode>("phone");
  const [newCamSource, setNewCamSource] = useState("");
  const [newCamName, setNewCamName] = useState("");
  const [phonePreset, setPhonePreset] = useState<PhonePresetId>("ip_webcam");
  const [phoneProtocol, setPhoneProtocol] = useState<StreamProtocol>("http");
  const [phoneIp, setPhoneIp] = useState("");
  const [phonePort, setPhonePort] = useState("8080");
  const [phonePath, setPhonePath] = useState("/video");
  const [phoneUsername, setPhoneUsername] = useState("");
  const [phonePassword, setPhonePassword] = useState("");
  const [webcamIndex, setWebcamIndex] = useState("0");
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [pollError, setPollError] = useState("");
  const [editingCamera, setEditingCamera] = useState<Camera | null>(null);

  const fetchCameras = useCallback(async (signal?: AbortSignal) => {
    try {
      const response = await fetch(`${API_URL}/cameras`, { signal });
      if (!response.ok) throw new Error(await responseError(response));
      const data = await response.json();
      if (signal?.aborted) return;
      setCameras(data.cameras);
      setPollError("");
      setLoading(false);
    } catch (error) {
      if (signal?.aborted) return;
      setPollError(`Cannot load cameras: ${error instanceof Error ? error.message : "Connection failed."}`);
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void fetchCameras(controller.signal);
    const interval = window.setInterval(() => void fetchCameras(controller.signal), 3000);
    return () => { controller.abort(); window.clearInterval(interval); };
  }, [fetchCameras]);

  const mutateCamera = async (url: string, options: RequestInit, onSuccess?: () => void) => {
    setBusy(true);
    setError("");
    try {
      const response = await fetch(url, options);
      if (!response.ok) throw new Error(await responseError(response));
      onSuccess?.();
      await fetchCameras();
    } catch (error) {
      setError(error instanceof Error ? error.message : "Camera update failed. Check the connection.");
    } finally {
      setBusy(false);
    }
  };

  const phoneUrl = buildPhoneUrl({
    protocol: phoneProtocol,
    ip: phoneIp,
    port: phonePort,
    path: phonePath,
    username: phoneUsername,
    password: phonePassword,
  });

  const resolvedSource = sourceMode === "phone"
    ? phoneUrl.url
    : sourceMode === "webcam"
      ? webcamIndex.trim()
      : newCamSource.trim();

  const resetAddForm = () => {
    setNewCamSource("");
    setNewCamName("");
    setPhonePreset("ip_webcam");
    setPhoneProtocol("http");
    setPhoneIp("");
    setPhonePort("8080");
    setPhonePath("/video");
    setPhoneUsername("");
    setPhonePassword("");
    setWebcamIndex("0");
    setTestResult(null);
    setError("");
  };

  const handlePresetChange = (presetId: PhonePresetId) => {
    setPhonePreset(presetId);
    setTestResult(null);
    const preset = PHONE_PRESETS.find((item) => item.id === presetId);
    if (preset && preset.id !== "custom") {
      setPhoneProtocol(preset.protocol);
      setPhonePort(preset.port);
      setPhonePath(preset.path);
    }
  };

  const handlePhoneIpChange = (value: string) => {
    setTestResult(null);
    setError("");
    const trimmed = value.trim();
    if (trimmed.includes("://")) {
      try {
        const parsed = new URL(trimmed);
        const protocol = parsed.protocol.replace(":", "").toLowerCase();
        if (protocol === "http" || protocol === "https" || protocol === "rtsp" || protocol === "rtsps") {
          setPhoneProtocol(protocol);
          setPhoneIp(parsed.hostname);
          setPhonePort(parsed.port);
          setPhonePath(parsed.pathname + parsed.search || "/video");
          if (parsed.username) setPhoneUsername(decodeURIComponent(parsed.username));
          if (parsed.password) setPhonePassword(decodeURIComponent(parsed.password));
          setPhonePreset("custom");
          return;
        }
      } catch {
        // Keep raw input so validation feedback guides the user.
      }
    }
    const hostPortMatch = /^([a-zA-Z0-9.-]+):(\d{1,5})$/.exec(trimmed);
    if (hostPortMatch) {
      setPhoneIp(hostPortMatch[1]);
      setPhonePort(hostPortMatch[2]);
      return;
    }
    setPhoneIp(value);
  };

  const handleTestConnection = async () => {
    if (sourceMode === "phone" && phoneUrl.error) {
      setTestResult({ ok: false, message: phoneUrl.error });
      return;
    }
    if (!resolvedSource) {
      setTestResult({ ok: false, message: sourceMode === "phone" ? "Enter your phone's IP address first." : "Enter a camera source first." });
      return;
    }
    setTesting(true);
    setTestResult(null);
    setError("");
    try {
      const response = await fetch(`${API_URL}/cameras/test`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source: resolvedSource }),
      });
      if (!response.ok) throw new Error(await responseError(response));
      const data = await response.json();
      setTestResult({
        ok: true,
        message: `Connected! Receiving ${data.width}×${data.height} video.`,
      });
    } catch (err) {
      setTestResult({
        ok: false,
        message: err instanceof Error ? err.message : "Could not reach camera source.",
      });
    } finally {
      setTesting(false);
    }
  };

  const handleAddCamera = async () => {
    if (sourceMode === "phone" && phoneUrl.error) {
      setError(phoneUrl.error);
      return;
    }
    if (!resolvedSource) {
      setError(sourceMode === "phone" ? "Enter your phone's IP address." : "Enter a camera source.");
      return;
    }
    if (sourceMode === "webcam" && !/^\d+$/.test(resolvedSource)) {
      setError("Webcam index must be a non-negative number (e.g. 0 or 1).");
      return;
    }
    const defaultName = sourceMode === "phone" ? `Phone Camera ${cameras.length + 1}` : `Camera ${cameras.length + 1}`;
    await mutateCamera(`${API_URL}/cameras`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source: resolvedSource, name: newCamName.trim() || defaultName }),
    }, () => { setIsAdding(false); resetAddForm(); });
  };

  const handleDeleteCamera = async (id: number) => {
    if (!confirm(t.camera.confirmDelete)) return;
    await mutateCamera(`${API_URL}/cameras/${id}`, { method: "DELETE" });
  };

  if (loading) return <div role="status" className="min-h-[300px] flex items-center justify-center text-gray-400 text-sm">Connecting to detection server…</div>;

  return (
    <div className="h-full flex flex-col">
      <div className="flex flex-wrap gap-3 justify-between items-center mb-4 px-2">
        <h2 className="text-white font-bold">{t.camera.activeCameras} ({cameras.filter((camera) => camera.is_active).length}/{cameras.length})</h2>
        <button type="button" onClick={() => { setIsAdding(true); setError(""); }} className="px-3 py-1.5 bg-blue-600 hover:bg-blue-500 rounded text-xs text-white">+ {t.camera.addCamera}</button>
      </div>
      {(error || pollError) && <p role="alert" className="text-xs bg-red-500/10 text-red-300 p-3 rounded mb-3">{error || pollError}</p>}
      {isAdding && <div className="mb-4 p-4 bg-gray-900 border border-white/10 rounded-xl space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm text-white font-medium">{t.camera.addCamera}</h3>
          <div className="flex flex-wrap gap-1 bg-black/40 p-1 rounded-lg border border-white/10" role="tablist" aria-label="Camera source type">
            {(
              [
                { id: "phone", label: t.camera.sourceTypePhone },
                { id: "webcam", label: t.camera.sourceTypeWebcam },
                { id: "custom", label: t.camera.sourceTypeCustom },
              ] as { id: SourceMode; label: string }[]
            ).map((tab) => (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={sourceMode === tab.id}
                onClick={() => { setSourceMode(tab.id); setTestResult(null); setError(""); }}
                disabled={busy || testing}
                className={`px-2.5 py-1 rounded-md text-xs transition-colors ${sourceMode === tab.id ? "bg-blue-600 text-white" : "text-gray-400 hover:text-white"}`}
              >
                {tab.label}
              </button>
            ))}
          </div>
        </div>

        <input
          type="text"
          aria-label={t.camera.cameraName}
          placeholder={sourceMode === "phone" ? `${t.camera.cameraName} (e.g. Phone Camera)` : t.camera.cameraName}
          className="w-full bg-black/20 border border-white/10 rounded px-3 py-2 text-white text-xs outline-none focus:border-blue-500"
          value={newCamName}
          onChange={(event) => setNewCamName(event.target.value)}
          disabled={busy || testing}
        />

        {sourceMode === "phone" && (
          <div className="space-y-3">
            <div className="flex flex-wrap gap-1.5" aria-label={t.camera.phonePreset}>
              {PHONE_PRESETS.map((preset) => (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => handlePresetChange(preset.id)}
                  disabled={busy || testing}
                  className={`px-2.5 py-1 rounded border text-[11px] transition-colors ${phonePreset === preset.id ? "border-blue-500 bg-blue-500/20 text-blue-200" : "border-white/10 bg-black/20 text-gray-400 hover:text-white"}`}
                >
                  {preset.label}
                </button>
              ))}
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-12 gap-2">
              {phonePreset === "custom" && (
                <select
                  aria-label="Stream protocol"
                  value={phoneProtocol}
                  onChange={(event) => { setPhoneProtocol(event.target.value as StreamProtocol); setTestResult(null); }}
                  disabled={busy || testing}
                  className="sm:col-span-2 bg-black/40 border border-white/10 rounded px-2 py-2 text-white text-xs outline-none focus:border-blue-500"
                >
                  <option value="http">http://</option>
                  <option value="https">https://</option>
                  <option value="rtsp">rtsp://</option>
                  <option value="rtsps">rtsps://</option>
                </select>
              )}
              <input
                type="text"
                aria-label={t.camera.phoneIp}
                placeholder="192.168.1.42 (or paste full URL)"
                className={`${phonePreset === "custom" ? "sm:col-span-5" : "sm:col-span-6"} bg-black/20 border border-white/10 rounded px-3 py-2 text-white text-xs outline-none focus:border-blue-500 font-mono`}
                value={phoneIp}
                onChange={(event) => handlePhoneIpChange(event.target.value)}
                disabled={busy || testing}
              />
              <input
                type="text"
                inputMode="numeric"
                aria-label={t.camera.port}
                placeholder="Port"
                className="sm:col-span-2 bg-black/20 border border-white/10 rounded px-3 py-2 text-white text-xs outline-none focus:border-blue-500 font-mono"
                value={phonePort}
                onChange={(event) => { setPhonePort(event.target.value.replace(/[^\d]/g, "")); setTestResult(null); }}
                disabled={busy || testing}
              />
              <input
                type="text"
                aria-label={t.camera.streamPath}
                placeholder="/video"
                className={`${phonePreset === "custom" ? "sm:col-span-3" : "sm:col-span-4"} bg-black/20 border border-white/10 rounded px-3 py-2 text-white text-xs outline-none focus:border-blue-500 font-mono`}
                value={phonePath}
                onChange={(event) => { setPhonePath(event.target.value); setTestResult(null); }}
                disabled={busy || testing}
              />
            </div>

            <details className="rounded border border-white/10 bg-black/20 px-3 py-2 text-xs text-gray-300">
              <summary className="cursor-pointer select-none text-gray-400 hover:text-white">Authentication (optional)</summary>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 mt-2">
                <input
                  type="text"
                  aria-label={t.camera.username}
                  placeholder={t.camera.username}
                  className="bg-black/30 border border-white/10 rounded px-3 py-1.5 text-white text-xs outline-none focus:border-blue-500"
                  value={phoneUsername}
                  onChange={(event) => { setPhoneUsername(event.target.value); setTestResult(null); }}
                  disabled={busy || testing}
                />
                <input
                  type="password"
                  aria-label={t.camera.password}
                  placeholder={t.camera.password}
                  className="bg-black/30 border border-white/10 rounded px-3 py-1.5 text-white text-xs outline-none focus:border-blue-500"
                  value={phonePassword}
                  onChange={(event) => { setPhonePassword(event.target.value); setTestResult(null); }}
                  disabled={busy || testing}
                />
              </div>
            </details>

            {(phoneUrl.preview || phoneUrl.error) && (
              <div className={`text-[11px] font-mono rounded px-3 py-2 break-all ${phoneUrl.error ? "bg-red-500/10 text-red-300" : "bg-black/40 border border-white/5 text-gray-300"}`}>
                {phoneUrl.error ? phoneUrl.error : <><span className="text-gray-500 font-sans mr-1.5">{t.camera.streamPreview}:</span>{phoneUrl.preview}</>}
              </div>
            )}

            <p className="text-[11px] text-gray-400 leading-relaxed">{t.camera.phoneTip}</p>
          </div>
        )}

        {sourceMode === "webcam" && (
          <input
            type="text"
            inputMode="numeric"
            aria-label="Webcam index"
            placeholder="0 (built-in webcam), 1 (USB camera)"
            className="w-full bg-black/20 border border-white/10 rounded px-3 py-2 text-white text-xs outline-none focus:border-blue-500 font-mono"
            value={webcamIndex}
            onChange={(event) => { setWebcamIndex(event.target.value); setTestResult(null); }}
            disabled={busy || testing}
          />
        )}

        {sourceMode === "custom" && (
          <input
            type="text"
            aria-label={t.camera.cameraSource}
            placeholder={t.camera.cameraSource}
            className="w-full bg-black/20 border border-white/10 rounded px-3 py-2 text-white text-xs outline-none focus:border-blue-500 font-mono"
            value={newCamSource}
            onChange={(event) => { setNewCamSource(event.target.value); setTestResult(null); }}
            disabled={busy || testing}
          />
        )}

        {testResult && (
          <p role="status" className={`text-xs rounded px-3 py-2 ${testResult.ok ? "bg-green-500/15 text-green-300" : "bg-red-500/10 text-red-300"}`}>
            {testResult.message}
          </p>
        )}

        <div className="flex flex-wrap justify-between items-center gap-2 pt-1">
          <button
            type="button"
            onClick={() => void handleTestConnection()}
            disabled={busy || testing || !resolvedSource || (sourceMode === "phone" && Boolean(phoneUrl.error))}
            className="px-3 py-1.5 bg-white/10 hover:bg-white/15 text-white rounded text-xs disabled:opacity-40"
          >
            {testing ? t.camera.testing : t.camera.testConnection}
          </button>
          <div className="flex gap-2">
            <button type="button" onClick={() => { setIsAdding(false); resetAddForm(); }} disabled={busy || testing} className="px-3 py-1.5 text-gray-400 hover:text-white text-xs">{t.camera.cancel}</button>
            <button type="button" onClick={() => void handleAddCamera()} disabled={busy || testing} className="px-3 py-1.5 bg-green-600 hover:bg-green-500 text-white rounded text-xs disabled:opacity-50">{busy ? t.camera.adding : t.settings.save}</button>
          </div>
        </div>
      </div>}
      {cameras.length === 0 && !pollError && <p className="text-sm text-gray-500 py-10 text-center">No cameras configured. Add a camera to start monitoring.</p>}
      <div className={`grid gap-4 flex-1 overflow-y-auto min-h-0 ${cameras.length <= 1 ? "grid-cols-1" : "grid-cols-1 md:grid-cols-2"}`}>
        {cameras.map((camera) => <div key={camera.id} className="rounded-xl overflow-hidden bg-black border border-gray-800 flex flex-col">
          <div className="flex flex-wrap justify-between items-center gap-2 px-3 py-2 border-b border-white/5">
            <span className="text-xs text-white font-medium flex items-center gap-2"><span className={`w-1.5 h-1.5 rounded-full ${!camera.is_active ? "bg-gray-500" : camera.status === "connected" ? "bg-green-500" : camera.status === "connecting" ? "bg-yellow-500" : "bg-red-500"}`} />{camera.name}<span className="text-gray-500">{!camera.is_active ? "Inactive" : camera.status}</span></span>
            <div className="flex gap-1">
              <button type="button" onClick={() => setEditingCamera(camera)} className="px-2 py-1 bg-amber-500/15 hover:bg-amber-500/25 text-amber-300 rounded text-xs">Stove Zone{camera.roi?.length ? " •" : ""}</button>
              <button type="button" onClick={() => void mutateCamera(`${API_URL}/cameras/${camera.id}/toggle?active=${!camera.is_active}`, { method: "POST" })} disabled={busy} aria-label={`${camera.is_active ? "Deactivate" : "Activate"} ${camera.name}`} className="px-2 py-1 bg-gray-800 rounded text-xs text-gray-300 disabled:opacity-50">{camera.is_active ? "Pause" : "Start"}</button>
              {camera.id !== 1 && <button type="button" onClick={() => handleDeleteCamera(camera.id)} disabled={busy} aria-label={`Delete ${camera.name}`} className="px-2 py-1 bg-red-500/15 text-red-300 rounded text-xs disabled:opacity-50">Delete</button>}
            </div>
          </div>
          <div className="h-[200px] md:h-[250px]">
            {!camera.is_active ? <div className="h-full flex items-center justify-center text-gray-500 text-xs">Camera is inactive</div> : camera.status === "disconnected" ? <div className="h-full flex flex-col gap-2 items-center justify-center bg-red-950/20 text-red-400 text-xs px-4 text-center"><span>Connection lost</span>{camera.last_error && <span className="text-[11px] text-red-300/80">{camera.last_error}</span>}<span className="text-gray-500">Reconnecting…</span></div> : <CameraPreview camera={camera} points={camera.roi || []} />}
          </div>
          <div className="px-3 py-2 text-[10px] text-gray-400 border-t border-white/5 flex flex-wrap gap-x-3 gap-y-1 font-mono" title={camera.metrics?.last_frame_at ? `Last frame: ${camera.metrics.last_frame_at}` : "No frame processed yet"}>
            {camera.metrics ? <><span>{Number.isFinite(camera.metrics.processing_fps) ? camera.metrics.processing_fps.toFixed(1) : "—"} FPS</span><span>{camera.metrics.inference_ms !== null && Number.isFinite(camera.metrics.inference_ms) ? `${camera.metrics.inference_ms.toFixed(1)} ms` : "Inference pending"}</span><span>{camera.metrics.frames_processed} frames</span><span>{camera.roi?.length ? "Stove zone set" : "No stove zone"}</span>{camera.krr && <span className={`uppercase font-semibold ${camera.krr.level === "critical" ? "text-red-400" : camera.krr.level === "danger" ? "text-orange-400" : camera.krr.level === "warning" ? "text-amber-300" : camera.krr.level === "normal" ? "text-emerald-400" : "text-gray-500"}`}>KRR: {camera.krr.level}{camera.krr.core_rule ? ` (${camera.krr.core_rule})` : ""}</span>}<span className="text-gray-500 truncate max-w-[200px]" title={camera.source}>{camera.source}</span></> : <span>Metrics unavailable</span>}
          </div>
        </div>)}
      </div>
      {editingCamera && <RoiEditor key={editingCamera.id} camera={editingCamera} onClose={() => setEditingCamera(null)} onSaved={(points) => { setCameras((previous) => previous.map((camera) => camera.id === editingCamera.id ? { ...camera, roi: points } : camera)); setEditingCamera(null); void fetchCameras(); }} />}
    </div>
  );
};

export default CameraGrid;
