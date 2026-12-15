"""Read-only authorization and resource decisions for a Project OS executor."""

import hashlib
import json
import re
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath


ACTION_RULES = {
    "observe": ("observer", "worker", "operator"),
    "workspace_write": ("worker", "operator"),
    "assign": ("operator",),
    "execute": ("worker", "operator"),
    "local_release": ("operator",),
    "network_read": ("worker", "operator"),
    "external_write": ("operator",),
    "destructive_write": ("operator",),
}
APPROVAL_ACTIONS = frozenset({"network_read", "external_write", "destructive_write"})
WRITE_ACTIONS = frozenset({"workspace_write", "destructive_write"})
REQUIRED_TARGET = frozenset({"network_read", "external_write"})
MODEL_CLASSES = ("standard", "advanced")


def _identifier(value):
    if not isinstance(value, str) or not value or value.strip() != value:
        raise ValueError("expected a nonblank string ID")
    return value


def _names(values):
    if not isinstance(values, (list, tuple, set, frozenset)):
        raise ValueError("expected a collection of IDs")
    return frozenset(_identifier(value) for value in values)


def _path(value, *, root_allowed=False):
    _identifier(value)
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or path.as_posix() != value
        or ".." in path.parts
        or "\\" in value
        or any(ord(char) < 32 for char in value)
        or (value == "." and not root_allowed)
    ):
        raise ValueError("expected a canonical workspace-relative POSIX path")
    return value


def _utc(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z",
        value,
    ):
        raise ValueError("expected a UTC ISO 8601 timestamp with Z")
    return datetime.fromisoformat(value[:-1] + "+00:00")


@dataclass(frozen=True)
class Resources:
    cost_microusd: int
    tokens: int
    wall_seconds: int
    slots: int

    def __post_init__(self):
        if any(type(value) is not int or value < 0 for value in asdict(self).values()):
            raise ValueError("resources must be nonnegative integers")


@dataclass(frozen=True)
class CredentialRef:
    provider: str
    ref: str

    def __post_init__(self):
        if self.provider not in {"env", "keychain", "vault"}:
            raise ValueError("unknown credential reference provider")
        if not isinstance(self.ref, str) or not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_.-]{0,127}", self.ref
        ):
            raise ValueError("expected an opaque credential alias")


@dataclass(frozen=True)
class Model:
    id: str
    adapter_id: str
    model_class: str
    capabilities: frozenset[str]
    estimate: Resources
    credential: CredentialRef | None = None
    requires_approval: bool = False

    def __post_init__(self):
        _identifier(self.id)
        _identifier(self.adapter_id)
        object.__setattr__(self, "capabilities", _names(self.capabilities))
        if (
            self.model_class not in MODEL_CLASSES
            or type(self.requires_approval) is not bool
            or not isinstance(self.estimate, Resources)
            or self.estimate.slots < 1
            or (self.credential is not None and not isinstance(self.credential, CredentialRef))
        ):
            raise ValueError("invalid model profile")


@dataclass(frozen=True)
class Principal:
    project_id: str
    actor_id: str
    role: str
    write_scopes: tuple[str, ...] = ()

    def __post_init__(self):
        _identifier(self.project_id)
        _identifier(self.actor_id)
        _identifier(self.role)
        scopes = sorted(_names(self.write_scopes))
        object.__setattr__(self, "write_scopes", tuple(_path(s, root_allowed=True) for s in scopes))


@dataclass(frozen=True)
class Request:
    id: str
    project_id: str
    actor_id: str
    action: str
    task_id: str | None = None
    write_paths: tuple[str, ...] = ()
    capabilities: frozenset[str] = frozenset()
    target_id: str | None = None
    operation_digest: str | None = None
    minimum_model_class: str | None = None
    model_capabilities: frozenset[str] = frozenset()

    def __post_init__(self):
        for value in (self.id, self.project_id, self.actor_id, self.action):
            _identifier(value)
        for value in (self.task_id, self.target_id, self.minimum_model_class):
            if value is not None:
                _identifier(value)
        paths = sorted(_names(self.write_paths))
        object.__setattr__(self, "write_paths", tuple(_path(path) for path in paths))
        object.__setattr__(self, "capabilities", _names(self.capabilities))
        object.__setattr__(self, "model_capabilities", _names(self.model_capabilities))
        if self.model_capabilities and self.minimum_model_class is None:
            raise ValueError("model capabilities require a routed model")
        if self.operation_digest is not None and (
            not isinstance(self.operation_digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", self.operation_digest)
        ):
            raise ValueError("expected the SHA-256 digest of the operation envelope")
        if self.minimum_model_class is not None and (
            self.action != "execute" or self.minimum_model_class not in MODEL_CLASSES
        ):
            raise ValueError("invalid minimum model class")


@dataclass(frozen=True)
class Runtime:
    capabilities: frozenset[str]
    available_model_ids: frozenset[str]
    ready_credentials: frozenset[CredentialRef]

    def __post_init__(self):
        for key in ("capabilities", "available_model_ids"):
            object.__setattr__(self, key, _names(getattr(self, key)))
        references = frozenset(self.ready_credentials)
        if any(not isinstance(ref, CredentialRef) for ref in references):
            raise ValueError("expected credential references")
        object.__setattr__(self, "ready_credentials", references)


@dataclass(frozen=True)
class Grant:
    """An authenticated grant supplied by the caller's approval store."""

    fingerprint: str
    approver_id: str
    issued_at: str
    expires_at: str

    def __post_init__(self):
        _identifier(self.approver_id)
        if not isinstance(self.fingerprint, str) or not re.fullmatch(
            r"[0-9a-f]{64}", self.fingerprint
        ):
            raise ValueError("invalid approval fingerprint")
        lifetime = _utc(self.expires_at) - _utc(self.issued_at)
        if not timedelta(0) < lifetime <= timedelta(hours=1):
            raise ValueError("approval lifetime must be positive and at most one hour")


@dataclass(frozen=True)
class Decision:
    status: str
    reason: str
    model_id: str | None = None
    estimate: Resources | None = None
    fingerprint: str | None = None

    def as_record(self):
        return asdict(self)


def resource_shortfalls(limits: Resources, committed: Resources, estimate: Resources):
    """Return every exceeded dimension, including pre-existing overages."""
    return tuple(
        field.name
        for field in fields(Resources)
        if getattr(committed, field.name) + getattr(estimate, field.name)
        > getattr(limits, field.name)
    )


def _fingerprint(request, model, estimate):
    payload = asdict(request)
    payload["capabilities"] = sorted(request.capabilities)
    payload["model_capabilities"] = sorted(request.model_capabilities)
    payload["estimate"] = asdict(estimate)
    payload["model_id"] = model.id if model else None
    payload["adapter_id"] = model.adapter_id if model else None
    payload["credential_ref"] = asdict(model.credential) if model and model.credential else None
    envelope = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(envelope).hexdigest()


def _route(request, runtime, models, limits, committed):
    required_class = MODEL_CLASSES.index(request.minimum_model_class or MODEL_CLASSES[0])
    viable = [
        model for model in models
        if model.id in runtime.available_model_ids
        and MODEL_CLASSES.index(model.model_class) >= required_class
        and request.model_capabilities <= model.capabilities
        and (model.credential is None or model.credential in runtime.ready_credentials)
    ]
    if not viable:
        return None, "no_ready_model"
    affordable = [
        model for model in viable if not resource_shortfalls(limits, committed, model.estimate)
    ]
    if not affordable:
        return None, "resource_limit_exceeded"
    return min(affordable, key=lambda model: (
        model.requires_approval,
        model.estimate.cost_microusd,
        MODEL_CLASSES.index(model.model_class),
        model.estimate.tokens,
        model.estimate.wall_seconds,
        model.estimate.slots,
        model.id,
    )), None


def preflight(
    request: Request,
    principal: Principal,
    runtime: Runtime,
    *,
    limits: Resources,
    committed: Resources,
    now: str,
    estimate: Resources | None = None,
    models: tuple[Model, ...] = (),
    grant: Grant | None = None,
    authorized_approvers: frozenset[str] = frozenset(),
) -> Decision:
    """Evaluate one concrete action using fresh, trusted caller state."""
    current = _utc(now)
    if (request.project_id, request.actor_id) != (principal.project_id, principal.actor_id):
        return Decision("denied", "principal_mismatch")
    if principal.role not in ACTION_RULES.get(request.action, ()):
        return Decision("denied", "action_not_permitted")
    if request.action in WRITE_ACTIONS and not request.write_paths:
        return Decision("denied", "write_paths_required")
    if request.write_paths and request.action not in WRITE_ACTIONS | {"execute"}:
        return Decision("denied", "action_cannot_write_paths")
    for value in request.write_paths:
        path = PurePosixPath(value)
        if {".git", ".project-os"}.intersection(path.parts):
            return Decision("denied", "protected_write_path")
        if not any(path.is_relative_to(scope) for scope in principal.write_scopes):
            return Decision("denied", "write_scope_exceeded")
    if request.action in REQUIRED_TARGET and request.target_id is None:
        return Decision("blocked", "target_required")

    if request.capabilities - runtime.capabilities:
        return Decision("blocked", "capability_unavailable")

    model = None
    if request.minimum_model_class is not None:
        if estimate is not None:
            return Decision("blocked", "conflicting_estimate")
        if len({item.id for item in models}) != len(models):
            return Decision("blocked", "duplicate_model_id")
        model, reason = _route(request, runtime, models, limits, committed)
        if model is None:
            return Decision("blocked", reason)
        estimate = model.estimate

    if estimate is None:
        return Decision("blocked", "resource_estimate_required")
    if request.action == "execute" and estimate.slots < 1:
        return Decision("blocked", "execution_slot_required")
    if resource_shortfalls(limits, committed, estimate):
        return Decision("blocked", "resource_limit_exceeded")

    model_id = model.id if model else None
    if request.action not in APPROVAL_ACTIONS and not (model and model.requires_approval):
        return Decision("allowed", "policy_satisfied", model_id, estimate)
    if request.operation_digest is None:
        return Decision("blocked", "operation_digest_required", model_id, estimate)

    fingerprint = _fingerprint(request, model, estimate)
    if (
        grant is not None
        and grant.fingerprint == fingerprint
        and grant.approver_id in authorized_approvers
        and grant.approver_id != request.actor_id
        and _utc(grant.issued_at) <= current < _utc(grant.expires_at)
    ):
        return Decision("allowed", "approval_verified", model_id, estimate, fingerprint)
    return Decision("approval_required", "scoped_approval_required", model_id, estimate, fingerprint)


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate configuration key")
    return obj


def load_model_catalog(path: str | Path) -> tuple[Model, ...]:
    """Read a strict JSON-subset YAML catalog containing reference names only."""
    try:
        with Path(path).open(encoding="utf-8") as stream:
            data = json.load(stream, object_pairs_hook=_object)
        if (
            set(data) != {"schema_version", "models"}
            or type(data["schema_version"]) is not int
            or data["schema_version"] != 1
            or not isinstance(data["models"], list)
        ):
            raise ValueError
        models = []
        for record in data["models"]:
            values = record.copy()
            values["estimate"] = Resources(**values["estimate"])
            if values.get("credential") is not None:
                values["credential"] = CredentialRef(**values["credential"])
            models.append(Model(**values))
        if len({model.id for model in models}) != len(models):
            raise ValueError
    except (ValueError, TypeError, AttributeError, KeyError):
        raise ValueError("invalid model catalog") from None
    return tuple(models)
