"""HTTP boundary for workspace-local onboarding preferences."""

import json
import re
from secrets import compare_digest, token_urlsafe


PATH = "/api/v1/settings"
CSRF_HEADER = "X-Project-OS-CSRF"
MAX_BODY = 4096


class SettingsError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def loopback_origin(headers, port):
    """Accept only the literal loopback authorities at the listener's port."""
    values = headers.get_all("Host", [])
    if len(values) != 1:
        raise SettingsError(403, "Invalid dashboard host")
    host = values[0].lower()
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
    if port == 80:
        allowed.update(("127.0.0.1", "localhost"))
    if host not in allowed:
        raise SettingsError(403, "Invalid dashboard host")
    return f"http://{host}"


def _check_origin(headers, origin, *, required):
    supplied = headers.get_all("Origin", [])
    if (required or supplied) and supplied != [origin]:
        raise SettingsError(403, "Dashboard origin required")
    allowed_sites = ([], ["same-origin"]) if required else ([], ["same-origin"], ["none"])
    if headers.get_all("Sec-Fetch-Site", []) not in allowed_sites:
        raise SettingsError(403, "Dashboard origin required")


def _unique_object(pairs):
    value = {}
    for name, item in pairs:
        if name in value:
            raise ValueError("Duplicate property")
        value[name] = item
    return value


def _read_preferences(headers, stream):
    content_types = headers.get_all("Content-Type", [])
    if len(content_types) != 1 or headers.get_content_type() != "application/json":
        raise SettingsError(415, "Expected application/json")
    if headers.get_all("Transfer-Encoding") or headers.get_all("Content-Encoding"):
        raise SettingsError(400, "Unsupported request encoding")
    lengths = headers.get_all("Content-Length", [])
    if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
        raise SettingsError(400, "Invalid request body length")
    size = int(lengths[0])
    if size > MAX_BODY:
        raise SettingsError(413, "Settings request is too large")
    if size == 0:
        raise SettingsError(400, "Settings request is empty")
    try:
        raw = stream.read(size)
        if len(raw) != size:
            raise ValueError("Incomplete request body")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except (OSError, ValueError, RecursionError):
        raise SettingsError(400, "Malformed settings JSON") from None

    if (
        not isinstance(data, dict)
        or "plans" not in data
        or data.keys() - {"plans", "preferred_worker"}
        or not isinstance(data["plans"], list)
        or any(not isinstance(plan, str) for plan in data["plans"])
        or (data.get("preferred_worker") is not None and not isinstance(data["preferred_worker"], str))
    ):
        raise SettingsError(400, "Invalid settings fields")
    return data


class SettingsAPI:
    def __init__(self, root, *, writable=False):
        self.root = root
        self.token = token_urlsafe(32) if writable is True else None

    def _response(self, settings):
        public_fields = ("schema_version", "plans", "preferred_worker", "routes")
        return {**{field: settings[field] for field in public_fields},
                "writable": self.token is not None, "csrf_token": self.token}

    def read(self, headers, origin):
        from . import plan_settings

        _check_origin(headers, origin, required=False)
        try:
            return self._response(plan_settings.public(self.root))
        except (KeyError, ValueError, OSError):
            raise SettingsError(500, "Unable to load coding plan settings") from None

    def write(self, headers, stream, origin):
        from . import plan_settings

        if self.token is None:
            raise SettingsError(403, "Dashboard settings are read-only")
        _check_origin(headers, origin, required=True)
        tokens = headers.get_all(CSRF_HEADER, [])
        if len(tokens) != 1 or not tokens[0].isascii() or not compare_digest(tokens[0], self.token):
            raise SettingsError(403, "Invalid dashboard settings token")
        data = _read_preferences(headers, stream)
        try:
            saved = plan_settings.save(
                self.root, plans=data["plans"], preferred_worker=data.get("preferred_worker"),
            )
            return self._response(saved)
        except ValueError:
            raise SettingsError(400, "Invalid coding plan preferences") from None
        except (KeyError, OSError):
            raise SettingsError(500, "Unable to save coding plan settings") from None
