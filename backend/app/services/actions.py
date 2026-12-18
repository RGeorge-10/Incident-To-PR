"""Typed infrastructure actions.

The model names an action and a value; this module finds the one field that action owns and edits
only that scalar in the manifest text, so the rest of the file stays byte for byte the same. The
policy gate later re-derives the changed fields from the documents and compares them with `plan`.
Everything fails closed: an unknown action, a missing field or an ambiguous target raises
`ActionError`.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import yaml

FieldPath = tuple[str, ...]
ACTION_TYPES = ("set_replicas", "set_memory_limit", "set_cpu_limit", "set_env", "set_image_tag")
RESERVED_TYPES = ("set_netpol_rule", "revert_commit")
CONTAINERS: FieldPath = ("spec", "template", "spec", "containers")
MEMORY_UNITS = {"": 1, "k": 1000, "M": 1000**2, "G": 1000**3, "Ki": 1024, "Mi": 1024**2, "Gi": 1024**3}
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
IMAGE_TAG = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")


class ActionError(ValueError):
    """The action cannot be understood or applied; nothing is changed."""


@dataclass(frozen=True)
class Action:
    """One declared change to one manifest."""

    type: str
    path: str
    value: int | str
    container: str = ""
    name: str = ""


def parse_action(raw: Any) -> Action:
    """Validate the model's description of an action. Unknown types and extra keys are refused."""
    if not isinstance(raw, dict) or raw.get("type") not in ACTION_TYPES:
        raise ActionError("Unknown or missing action type")
    allowed = {"type", "path", "value", "container"} | ({"name"} if raw["type"] == "set_env" else set())
    if set(raw) - allowed:
        raise ActionError(f"Unexpected action fields: {', '.join(sorted(set(raw) - allowed))}")
    path, value = raw.get("path"), raw.get("value")
    container, name = raw.get("container", ""), raw.get("name", "")
    if not isinstance(path, str) or not path or not isinstance(container, str) or not isinstance(name, str):
        raise ActionError("Action path, container and name must be text")
    if raw["type"] == "set_replicas":
        if type(value) is not int:
            raise ActionError("set_replicas needs a whole number")
    elif not isinstance(value, str) or not value or "\n" in value or len(value) > 512:
        raise ActionError(f"{raw['type']} needs a single-line text value")
    if raw["type"] == "set_env" and not ENV_NAME.fullmatch(name):
        raise ActionError("set_env needs the name of one environment variable")
    return Action(raw["type"], path, value, container, name)


def memory_bytes(quantity: Any) -> int:
    """A Kubernetes memory quantity in bytes."""
    match = re.fullmatch(r"(\d+)(Ki|Mi|Gi|k|M|G|)", str(quantity))
    if not match:
        raise ActionError(f"Unsupported memory quantity: {quantity!r}")
    return int(match.group(1)) * MEMORY_UNITS[match.group(2)]


def cpu_millis(quantity: Any) -> int:
    """A Kubernetes CPU quantity in millicores."""
    text = str(quantity)
    if re.fullmatch(r"\d+m", text):
        return int(text[:-1])
    if re.fullmatch(r"\d+(\.\d{1,3})?", text):
        return round(float(text) * 1000)
    raise ActionError(f"Unsupported CPU quantity: {quantity!r}")


def lookup(document: Any, path: FieldPath) -> Any:
    """The value at a field path, or `ActionError` when the path does not exist."""
    value = document
    for key in path:
        if isinstance(value, list) and key.isdigit() and int(key) < len(value):
            value = value[int(key)]
        elif isinstance(value, dict) and key in value:
            value = value[key]
        else:
            raise ActionError(f"The manifest has no field {'.'.join(path)}")
    return value


def _container(document: dict[str, Any], action: Action) -> FieldPath:
    """Field path of the container the action targets: the named one, or the only one."""
    containers = lookup(document, CONTAINERS)
    if not isinstance(containers, list):
        raise ActionError("The manifest has no container list")
    matches = [index for index, item in enumerate(containers)
               if isinstance(item, dict) and (item.get("name") == action.container or (not action.container and len(containers) == 1))]
    if len(matches) != 1:
        raise ActionError("The action must name exactly one existing container")
    return (*CONTAINERS, str(matches[0]))


def _image_with_tag(image: Any, tag: str) -> str:
    """The same image repository with another tag. Digest-pinned images are not retagged."""
    if not isinstance(image, str) or "@" in image or ":" not in image.rsplit("/", 1)[-1]:
        raise ActionError("The container image has no tag to change")
    if not IMAGE_TAG.fullmatch(tag):
        raise ActionError("The image tag is not a valid tag")
    return f"{image.rsplit(':', 1)[0]}:{tag}"


def plan(action: Action, document: Any) -> dict[FieldPath, Any]:
    """The exact fields the action changes in this document, with their new values."""
    if not isinstance(document, dict) or document.get("kind") != "Deployment":
        raise ActionError("Typed actions apply to a single Deployment manifest")
    if action.type == "set_replicas":
        lookup(document, ("spec", "replicas"))
        return {("spec", "replicas"): action.value}
    container = _container(document, action)
    if action.type == "set_image_tag":
        return {(*container, "image"): _image_with_tag(lookup(document, (*container, "image")), str(action.value))}
    if action.type == "set_env":
        variables = lookup(document, (*container, "env"))
        found = [index for index, item in enumerate(variables if isinstance(variables, list) else [])
                 if isinstance(item, dict) and item.get("name") == action.name and isinstance(item.get("value"), str)]
        if len(found) != 1:
            raise ActionError(f"The container has no single literal environment variable named {action.name}")
        return {(*container, "env", str(found[0]), "value"): action.value}
    resource = "memory" if action.type == "set_memory_limit" else "cpu"
    measure = memory_bytes if resource == "memory" else cpu_millis
    limit, request = (*container, "resources", "limits", resource), (*container, "resources", "requests", resource)
    lookup(document, limit)
    changes: dict[FieldPath, Any] = {limit: action.value}
    try:
        current_request = lookup(document, request)
    except ActionError:
        return changes
    if measure(current_request) > measure(action.value):
        changes[request] = action.value
    return changes


def _scalar_span(node: yaml.Node, path: FieldPath) -> tuple[int, int, str | None]:
    """Start and end offsets, and quoting style, of the scalar at a field path in the parsed text."""
    for key in path:
        if isinstance(node, yaml.SequenceNode):
            node = node.value[int(key)]
        else:
            node = next(value for name, value in node.value if name.value == key)
    if not isinstance(node, yaml.ScalarNode):
        raise ActionError(f"{'.'.join(path)} is not a single value")
    return node.start_mark.index, node.end_mark.index, node.style


def apply_action(content: str, action: Action) -> str:
    """The manifest text with only the action's fields rewritten."""
    try:
        documents = list(yaml.safe_load_all(content))
        root = yaml.compose(content)
    except yaml.YAMLError as exc:
        raise ActionError("The manifest is not one valid YAML document") from exc
    if len(documents) != 1 or root is None:
        raise ActionError("The manifest is not one valid YAML document")
    edits = []
    for path, value in plan(action, documents[0]).items():
        start, end, style = _scalar_span(root, path)
        quoted = style in ('"', "'") or action.type == "set_env"
        edits.append((start, end, json.dumps(str(value)) if quoted else str(value)))
    for start, end, text in sorted(edits, reverse=True):
        content = content[:start] + text + content[end:]
    return content
