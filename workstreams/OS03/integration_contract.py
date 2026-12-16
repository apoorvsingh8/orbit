"""Bounded, standard-library contracts for third-party local integrations."""

from hashlib import sha256
import json
from pathlib import PurePosixPath
import re
import unicodedata

from project_os.model import identifier, require

KINDS = {"mcp", "plugin", "skill"}
PROVIDERS = {"codex", "claude", "ollama", "lmstudio", "manual"}
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
MAX_SOURCE = 64 * 1024


def fields(value, required, optional=()):
    require(isinstance(value, dict) and set(required) <= value.keys()
            and value.keys() <= set(required) | set(optional), "Invalid integration fields")


def hash_value(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def clean_text(value, limit):
    require(isinstance(value, str) and 0 < len(value.encode("utf-8")) <= limit
            and not any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in value),
            "Invalid integration display text")
    return value


def identifiers(values, *, choices=None, cap=16):
    require(isinstance(values, list) and len(values) <= cap, "Invalid integration selector list")
    for item in values:
        identifier(item)
        require(choices is None or item in choices, "Unsupported integration selector")
    require(len(set(values)) == len(values), "Repeated integration selector")
    return sorted(values)


def schema(value, depth=0):
    require(isinstance(value, dict) and depth <= 5, "Invalid or deeply nested integration schema")
    kind = value.get("type")
    if kind == "object":
        fields(value, ("type", "properties", "required", "additionalProperties"))
        properties = value["properties"]
        require(isinstance(properties, dict) and 1 <= len(properties) <= 16
                and value["additionalProperties"] is False, "Use closed integration objects")
        required = identifiers(value["required"])
        require(set(required) <= properties.keys(), "Unknown required integration property")
        for key, child in properties.items():
            identifier(key)
            schema(child, depth + 1)
    elif kind == "array":
        fields(value, ("type", "items", "maxItems"), ("minItems",))
        low, high = value.get("minItems", 0), value["maxItems"]
        require(type(low) is int and type(high) is int and 0 <= low <= high <= 64,
                "Specify a bounded integration array")
        schema(value["items"], depth + 1)
    elif kind == "string":
        fields(value, ("type", "maxLength"), ("minLength", "enum"))
        low, high = value.get("minLength", 0), value["maxLength"]
        require(type(low) is int and type(high) is int and 0 <= low <= high <= 2048,
                "Specify bounded integration text")
        if "enum" in value:
            choices = value["enum"]
            require(isinstance(choices, list) and 1 <= len(choices) <= 32, "Invalid integration enum")
            for choice in choices:
                clean_text(choice, 2048)
                require(low <= len(choice) <= high, "Integration enum falls outside its schema")
            require(len(set(choices)) == len(choices), "Repeated integration enum")
    elif kind == "integer":
        fields(value, ("type",), ("minimum", "maximum"))
        low, high = value.get("minimum", -10**12), value.get("maximum", 10**12)
        require(type(low) is int and type(high) is int and -10**12 <= low <= high <= 10**12,
                "Invalid integration integer bounds")
    elif kind == "boolean":
        fields(value, ("type",))
    else:
        raise ValueError("Unsupported integration schema type")
    return value


def verify(value, rule):
    """Validate one result or argument using a checked closed schema."""
    kind = rule["type"]
    if kind == "object":
        properties = rule["properties"]
        require(isinstance(value, dict) and set(rule["required"]) <= value.keys()
                and value.keys() <= properties.keys(), "Integration object differs from its schema")
        for key, item in value.items():
            verify(item, properties[key])
    elif kind == "array":
        require(isinstance(value, list) and rule.get("minItems", 0) <= len(value) <= rule["maxItems"],
                "Integration array differs from its schema")
        for item in value:
            verify(item, rule["items"])
    elif kind == "string":
        require(isinstance(value, str) and rule.get("minLength", 0) <= len(value) <= rule["maxLength"]
                and ("enum" not in rule or value in rule["enum"]), "Integration text differs from its schema")
    elif kind == "integer":
        require(type(value) is int and rule.get("minimum", -10**12) <= value <= rule.get("maximum", 10**12),
                "Integration number differs from its schema")
    else:
        require(type(value) is bool, "Integration boolean differs from its schema")


def public_result(value, rule):
    kind = rule["type"]
    if kind == "object":
        return {key: public_result(item, rule["properties"][key]) for key, item in value.items()}
    if kind == "array":
        return [public_result(item, rule["items"]) for item in value]
    if kind == "string" and "enum" not in rule:
        return {"sha256": hash_value(value), "characters": len(value)}
    return value


def manifest(value):
    fields(value, ("id", "kind", "path", "sha256", "capabilities", "providers"), ("source", "tool"))
    identity, kind, target = value["id"], value["kind"], value["path"]
    identifier(identity)
    require(isinstance(kind, str) and kind in KINDS, "Unsupported integration kind")
    require(isinstance(target, str) and target.isascii() and len(target) <= 255
            and bool(re.fullmatch(r"[A-Za-z0-9_. /-]+", target)),
            "Integration path must be workspace-relative")
    path = PurePosixPath(target)
    require(path.as_posix() == target and path.parts[:2] == ("integrations", identity)
            and len(path.parts) >= 3 and ".." not in path.parts
            and not any(part.startswith(".") for part in path.parts)
            and path.suffix == (".md" if kind == "skill" else ".py"),
            "Stage the source under integrations/<id>/ with its supported extension")
    require(isinstance(value["sha256"], str) and DIGEST.fullmatch(value["sha256"]),
            "Specify the lowercase SHA-256 of the reviewed source bytes")
    if "source" in value:
        clean_text(value["source"], 120)
        require(bool(re.fullmatch(r"[A-Za-z0-9._ /-]+", value["source"])),
                "Use a source label, not a URL or credential")
    if kind == "skill":
        require("tool" not in value, "A Markdown skill cannot be executed")
    else:
        tool = value.get("tool")
        fields(tool, ("name", "input_schema", "output_schema"))
        require(isinstance(tool["name"], str) and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tool["name"])),
                "Invalid individual integration tool name")
        for key in ("input_schema", "output_schema"):
            root = schema(tool[key])
            require(root["type"] == "object", "Tool schemas must have an object root")
    return {**value, "capabilities": identifiers(value["capabilities"]),
            "providers": identifiers(value["providers"], choices=PROVIDERS)}
