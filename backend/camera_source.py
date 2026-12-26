from urllib.parse import urlsplit, urlunsplit
import re
import cv2

NETWORK_SCHEMES = {"http", "https", "rtsp", "rtsps"}
DEFAULT_TIMEOUT_MS = 5000


def is_network_stream(source: str) -> bool:
    if not isinstance(source, str):
        return False
    return source.strip().lower().startswith(tuple(f"{scheme}://" for scheme in NETWORK_SCHEMES))


def validate_camera_source(raw_source: str, *, allow_file_paths: bool = True) -> str:
    """Validate and normalize a webcam index, IP/RTSP stream URL, or optional file path."""
    if not isinstance(raw_source, str):
        raise ValueError("Camera source must be text.")
    source = raw_source.strip()
    if not source:
        raise ValueError("Camera source cannot be empty.")
    if any(ch in source for ch in ("\r", "\n", "\x00")):
        raise ValueError("Camera source contains invalid control characters.")

    if source.isdigit():
        return str(int(source))

    if "://" in source:
        parsed = urlsplit(source)
        scheme = parsed.scheme.lower()
        if scheme not in NETWORK_SCHEMES:
            raise ValueError("Supported stream protocols are http, https, rtsp, and rtsps.")
        if not parsed.hostname:
            raise ValueError("Stream URL must include a valid IP address or hostname.")
        if any(ch.isspace() for ch in source):
            raise ValueError("Stream URL cannot contain spaces.")
        try:
            port = parsed.port
        except ValueError as error:
            raise ValueError("Stream URL port must be a number between 1 and 65535.") from error
        if port is not None and not (1 <= port <= 65535):
            raise ValueError("Stream URL port must be between 1 and 65535.")
        return source

    if not allow_file_paths:
        raise ValueError("Enter a webcam index (0, 1) or a stream URL (http://, https://, rtsp://).")
    return source


def mask_source_credentials(source: str) -> str:
    """Redact any embedded password in a camera URL before logging or returning to clients."""
    if not isinstance(source, str) or "://" not in source:
        return str(source)
    parsed = urlsplit(source)
    if parsed.password is None:
        return source
    netloc = parsed.netloc
    if "@" in netloc:
        userinfo, hostpart = netloc.rsplit("@", 1)
        username = userinfo.split(":", 1)[0]
        netloc = f"{username}:***@{hostpart}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


def build_capture_target(source: str):
    try:
        return int(source)
    except (TypeError, ValueError):
        return source


def open_capture(source: str, timeout_ms: int = DEFAULT_TIMEOUT_MS):
    """Open a VideoCapture with bounded timeouts for network/IP camera streams."""
    target = build_capture_target(source)
    if isinstance(target, str) and is_network_stream(target):
        open_timeout = getattr(cv2, "CAP_PROP_OPEN_TIMEOUT_MSEC", None)
        read_timeout = getattr(cv2, "CAP_PROP_READ_TIMEOUT_MSEC", None)
        backend = getattr(cv2, "CAP_FFMPEG", cv2.CAP_ANY)
        params = []
        if open_timeout is not None:
            params.extend([open_timeout, int(timeout_ms)])
        if read_timeout is not None:
            params.extend([read_timeout, int(timeout_ms)])
        try:
            cap = cv2.VideoCapture(target, backend, params) if params else cv2.VideoCapture(target, backend)
        except TypeError:
            cap = cv2.VideoCapture(target)
    else:
        cap = cv2.VideoCapture(target)

    if cap is not None and cap.isOpened():
        buffer_prop = getattr(cv2, "CAP_PROP_BUFFERSIZE", None)
        if buffer_prop is not None and isinstance(target, str) and is_network_stream(target):
            cap.set(buffer_prop, 1)
    return cap


def probe_camera_source(raw_source: str, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> dict:
    """Validate and open a camera source briefly to verify it returns video frames."""
    source = validate_camera_source(raw_source, allow_file_paths=True)
    cap = open_capture(source, timeout_ms=timeout_ms)
    try:
        if cap is None or not cap.isOpened():
            if is_network_stream(source):
                raise RuntimeError(
                    "Could not open stream. Check the phone IP, port, stream path, and confirm both devices share the same Wi-Fi network."
                )
            raise RuntimeError("Could not open camera source. Check the device index or path.")
        ok, frame = cap.read()
        if not ok or frame is None or getattr(frame, "size", 0) == 0:
            raise RuntimeError(
                "Connected to source, but no video frame was received. Verify the stream path (e.g. /video) and that the camera app is streaming."
            )
        height, width = frame.shape[:2]
        return {
            "status": "ok",
            "reachable": True,
            "width": int(width),
            "height": int(height),
            "source": mask_source_credentials(source),
        }
    finally:
        if cap is not None:
            cap.release()


def normalize_phone_ip_input(ip: str) -> str:
    """Clean a user-entered IP/host string (strips accidental whitespace)."""
    return re.sub(r"\s+", "", ip or "")
