"""Typed infrastructure actions: parsing, planning and the text edit."""
from __future__ import annotations

import pytest
import yaml
from app.services.actions import (
    Action,
    ActionError,
    apply_action,
    cpu_millis,
    lookup,
    memory_bytes,
    parse_action,
    plan,
)

PATH = "deploy/online-boutique/frontend.yaml"
MANIFEST = """# Generated file; this comment must survive an edit.
apiVersion: apps/v1
kind: Deployment
metadata:
  name: frontend
spec:
  replicas: 1
  template:
    spec:
      containers:
        - name: server
          image: registry.example/shop/frontend:v0.10.7
          env:
            - name: PORT
              value: "8080"
            - name: CART_SERVICE_ADDR
              value: "cartservice:7070"
            - name: FROM_SECRET
              valueFrom:
                secretKeyRef: {name: s, key: k}
          resources:
            requests:
              cpu: 100m
              memory: 64Mi
            limits:
              cpu: 200m
              memory: 128Mi
"""
CONTAINER = ("spec", "template", "spec", "containers", "0")


def action(kind: str, value, **extra) -> Action:
    return parse_action({"type": kind, "path": PATH, "value": value, **extra})


def edited(kind: str, value, **extra) -> dict:
    return yaml.safe_load(apply_action(MANIFEST, action(kind, value, **extra)))


def test_set_replicas_changes_one_line_and_keeps_the_rest_of_the_text():
    result = apply_action(MANIFEST, action("set_replicas", 3))
    assert result == MANIFEST.replace("replicas: 1", "replicas: 3")


def test_set_memory_limit_leaves_a_smaller_request_alone():
    resources = lookup(edited("set_memory_limit", "256Mi"), (*CONTAINER, "resources"))
    assert resources == {"requests": {"cpu": "100m", "memory": "64Mi"}, "limits": {"cpu": "200m", "memory": "256Mi"}}


def test_a_limit_below_the_request_lowers_the_request_with_it():
    assert plan(action("set_memory_limit", "32Mi"), yaml.safe_load(MANIFEST)) == {
        (*CONTAINER, "resources", "limits", "memory"): "32Mi", (*CONTAINER, "resources", "requests", "memory"): "32Mi"}
    resources = lookup(edited("set_cpu_limit", "50m"), (*CONTAINER, "resources"))
    assert resources["limits"]["cpu"] == "50m" and resources["requests"]["cpu"] == "50m"


def test_a_limit_without_a_request_changes_only_the_limit():
    document = yaml.safe_load(MANIFEST)
    del document["spec"]["template"]["spec"]["containers"][0]["resources"]["requests"]
    assert list(plan(action("set_cpu_limit", "400m"), document)) == [(*CONTAINER, "resources", "limits", "cpu")]


def test_set_env_rewrites_one_quoted_value():
    result = apply_action(MANIFEST, action("set_env", "cartservice:7071", name="CART_SERVICE_ADDR"))
    assert result == MANIFEST.replace('"cartservice:7070"', '"cartservice:7071"')


def test_an_env_value_cannot_inject_yaml_structure():
    hostile = 'x" , command: ["sh"]  # '
    document = edited("set_env", hostile, name="PORT")
    container = lookup(document, CONTAINER)
    assert container["env"][0] == {"name": "PORT", "value": hostile} and "command" not in container


def test_set_image_tag_keeps_the_repository():
    assert lookup(edited("set_image_tag", "v0.10.6"), (*CONTAINER, "image")) == "registry.example/shop/frontend:v0.10.6"


@pytest.mark.parametrize("image", ["registry.example/shop/frontend", "repo/frontend@sha256:abc", "localhost:5000/frontend", 7])
def test_an_image_without_a_tag_is_not_retagged(image):
    document = yaml.safe_load(MANIFEST)
    document["spec"]["template"]["spec"]["containers"][0]["image"] = image
    with pytest.raises(ActionError):
        plan(action("set_image_tag", "v1"), document)


def test_an_invalid_image_tag_is_refused():
    with pytest.raises(ActionError):
        plan(action("set_image_tag", "v1:evil/image"), yaml.safe_load(MANIFEST))


@pytest.mark.parametrize("raw", [
    None, "set_replicas", {}, {"type": "delete_namespace", "path": PATH, "value": 1},
    {"type": "set_netpol_rule", "path": PATH, "value": "allow"}, {"type": "revert_commit", "path": PATH, "value": "abc"},
    {"type": "set_replicas", "path": PATH, "value": 3, "extra": True},
    {"type": "set_replicas", "path": PATH, "value": 3, "name": "PORT"},
    {"type": "set_replicas", "path": PATH, "value": "3"}, {"type": "set_replicas", "path": PATH, "value": True},
    {"type": "set_replicas", "path": PATH, "value": 2.0}, {"type": "set_replicas", "path": "", "value": 3},
    {"type": "set_replicas", "path": 7, "value": 3}, {"type": "set_replicas", "path": PATH, "value": 3, "container": 1},
    {"type": "set_memory_limit", "path": PATH, "value": 256}, {"type": "set_memory_limit", "path": PATH, "value": ""},
    {"type": "set_cpu_limit", "path": PATH, "value": "1\n2"}, {"type": "set_image_tag", "path": PATH, "value": "x" * 513},
    {"type": "set_env", "path": PATH, "value": "x"}, {"type": "set_env", "path": PATH, "value": "x", "name": "A B"},
    {"type": "set_env", "path": PATH, "value": "x", "name": 5},
])
def test_malformed_actions_are_refused(raw):
    with pytest.raises(ActionError):
        parse_action(raw)


@pytest.mark.parametrize("kind,value,extra", [
    ("set_env", "x", {"name": "MISSING"}), ("set_env", "x", {"name": "FROM_SECRET"}),
    ("set_replicas", 2, {"container": "server"}), ("set_cpu_limit", "1", {"container": "sidecar"}),
])
def test_actions_on_missing_targets_are_refused(kind, value, extra):
    document = yaml.safe_load(MANIFEST)
    if kind == "set_replicas":
        del document["spec"]["replicas"]
    with pytest.raises(ActionError):
        plan(action(kind, value, **extra), document)


def test_a_container_must_be_named_when_there_are_several():
    document = yaml.safe_load(MANIFEST)
    containers = document["spec"]["template"]["spec"]["containers"]
    containers.append({"name": "sidecar", "image": "repo/sidecar:v1"})
    with pytest.raises(ActionError):
        plan(action("set_image_tag", "v2"), document)
    assert plan(action("set_image_tag", "v2", container="sidecar"), document) == {
        ("spec", "template", "spec", "containers", "1", "image"): "repo/sidecar:v2"}


@pytest.mark.parametrize("document", [None, [], {"kind": "StatefulSet"}, {"kind": "Deployment", "spec": {"replicas": 1}},
                                      {"kind": "Deployment", "spec": {"template": {"spec": {"containers": "none"}}}},
                                      {"kind": "Deployment", "spec": {"template": {"spec": {"containers": [{"name": "server"}]}}}},
                                      {"kind": "Deployment", "spec": {"template": {"spec": {"containers": [{"name": "server", "env": "x"}]}}}}])
def test_only_a_deployment_with_the_target_field_can_be_planned(document):
    for kind, value, extra in (("set_env", "x", {"name": "PORT"}), ("set_memory_limit", "1Mi", {})):
        with pytest.raises(ActionError):
            plan(action(kind, value, **extra), document)


@pytest.mark.parametrize("content", ["a: [", "kind: Deployment\n---\nkind: Deployment\n", ""])
def test_text_that_is_not_one_document_is_refused(content):
    with pytest.raises(ActionError):
        apply_action(content, action("set_replicas", 2))


def test_a_field_that_is_not_a_single_value_is_refused():
    with pytest.raises(ActionError):
        apply_action(MANIFEST.replace("replicas: 1", "replicas: [1]"), action("set_replicas", 2))


def test_single_quoted_values_stay_quoted():
    content = MANIFEST.replace("memory: 128Mi", "memory: '128Mi'")
    assert "memory: \"256Mi\"" in apply_action(content, action("set_memory_limit", "256Mi"))


def test_quantities():
    assert [memory_bytes(q) for q in ("128Mi", "1Gi", "512Ki", "1000", "1k", "1M", "1G")] == [
        134217728, 1073741824, 524288, 1000, 1000, 1000000, 1000000000]
    assert [cpu_millis(q) for q in ("200m", "1", "0.5", 2, "1.25")] == [200, 1000, 500, 2000, 1250]
    for bad in ("128MB", "-1Mi", "lots", ""):
        with pytest.raises(ActionError):
            memory_bytes(bad)
    for bad in ("200mm", "-1", "one", "1.2345"):
        with pytest.raises(ActionError):
            cpu_millis(bad)


def test_lookup_reports_a_missing_path():
    with pytest.raises(ActionError):
        lookup({"spec": {"items": [1]}}, ("spec", "items", "4"))
