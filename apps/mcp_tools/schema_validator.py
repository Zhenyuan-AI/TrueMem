#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Strict JSON-Schema Argument Validator for MCP Tools (apps/mcp_tools/schema_validator.py).

Enforces declared parameter types, required keys, enum values, and unknown-key rejection
before any tool handler runs, preventing silent type coercion (e.g. int -> str) or
side-effect writes from malformed calls.
"""

from __future__ import annotations

from typing import Any

_NON_EMPTY_REQUIRED_STR: dict[str, set[str]] = {
    "archive_search_verbatim": {"query"},
    "archive_report_issue": {"title", "detail"},
    "archive_write_memory": {"content"},
    "archive_write_document": {"title", "content"},
    "archive_create_ticket": {"to", "title"},
    "workspace_write": {"path"},
}

_SCHEMA_CACHE: dict[int, dict[str, dict[str, Any]]] = {}


def _type_ok(val: Any, expected: str) -> bool:
    if expected == "string":
        return isinstance(val, str)
    if expected == "integer":
        return isinstance(val, int) and not isinstance(val, bool)
    if expected == "number":
        return isinstance(val, (int, float)) and not isinstance(val, bool)
    if expected == "boolean":
        return isinstance(val, bool)
    if expected == "array":
        return isinstance(val, list)
    if expected == "object":
        return isinstance(val, dict)
    return True


def _get_tool_schema(tool_name: str, tools: list[dict[str, Any]]) -> dict[str, Any] | None:
    key = id(tools)
    idx = _SCHEMA_CACHE.get(key)
    if idx is None or len(idx) != len(tools):
        idx = {str(t.get("name") or ""): (t.get("inputSchema") or {}) for t in tools if isinstance(t, dict)}
        _SCHEMA_CACHE[key] = idx
    return idx.get(tool_name)


def validate_tool_args(tool_name: str, args: Any, tools: list[dict[str, Any]]) -> str | None:
    """Validate `args` against `tool_name`'s declared JSON Schema. Returns error string or None."""
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return f"invalid arguments for {tool_name}: expected object, got {type(args).__name__}"

    schema = _get_tool_schema(tool_name, tools)
    if not isinstance(schema, dict):
        return None

    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    required = schema.get("required") if isinstance(schema.get("required"), list) else []

    if props and schema.get("additionalProperties") is not True:
        unknown = sorted(k for k in args.keys() if k not in props)
        if unknown:
            return f"unknown parameter(s) for {tool_name}: {', '.join(unknown)}"

    non_empty_set = _NON_EMPTY_REQUIRED_STR.get(tool_name, set())
    for req_k in required:
        if req_k not in args or args[req_k] is None:
            return f"missing required parameter '{req_k}' for {tool_name}"
        if req_k in non_empty_set and isinstance(args[req_k], str) and not args[req_k].strip():
            return f"parameter '{req_k}' for {tool_name} must not be empty"

    for k, v in args.items():
        if v is None:
            continue
        spec = props.get(k)
        if not isinstance(spec, dict):
            continue
        expected = spec.get("type")
        if isinstance(expected, str) and not _type_ok(v, expected):
            return f"invalid type for '{k}' in {tool_name}: expected {expected}, got {type(v).__name__}"
        if expected == "array" and isinstance(spec.get("items"), dict):
            item_t = spec["items"].get("type")
            if isinstance(item_t, str):
                for idx_i, elem in enumerate(v):
                    if not _type_ok(elem, item_t):
                        return f"invalid item type for '{k}[{idx_i}]' in {tool_name}: expected {item_t}, got {type(elem).__name__}"
        enum_vals = spec.get("enum")
        if isinstance(enum_vals, list) and enum_vals and v not in enum_vals:
            return f"invalid value for '{k}' in {tool_name}: {v!r} not in {enum_vals}"
        if k in non_empty_set and isinstance(v, str) and not v.strip():
            return f"parameter '{k}' for {tool_name} must not be empty"

    return None
