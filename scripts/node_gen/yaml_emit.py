# -*- coding: utf-8 -*-
"""Minimal deterministic YAML emitter using Python standard library only."""

import re

# Plain unquoted YAML scalar allowlist: safe ASCII tokens that cannot be
# misinterpreted as booleans, null, numbers, timestamps, or YAML syntax.
_SAFE_PLAIN_RE = re.compile(r"^[A-Za-z0-9_./][A-Za-z0-9_./@-]*$")
_YAML_RESERVED = {
    "true", "false", "yes", "no", "on", "off", "null", "y", "n", "~",
    ".inf", "-.inf", "+.inf", ".nan",
}
_NUMERIC_LIKE_RE = re.compile(
    r"^[+-]?(?:"
    r"0x[0-9a-fA-F_]+|"
    r"0o[0-7_]+|"
    r"0b[01_]+|"
    r"[0-9][0-9_]*(?:\.[0-9_]*)?(?:[eE][+-]?[0-9]+)?|"
    r"\.[0-9][0-9_]*(?:[eE][+-]?[0-9]+)?"
    r")$"
)


def yaml_scalar(value, force_quote=False):
    """Format a Python scalar into a safe YAML 1.2 scalar string."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, int):
        return str(value)

    text = str(value)
    if (
        not force_quote
        and text
        and _SAFE_PLAIN_RE.fullmatch(text)
        and text.lower() not in _YAML_RESERVED
        and not _NUMERIC_LIKE_RE.fullmatch(text)
    ):
        return text
    return "'" + text.replace("'", "''") + "'"


def emit_yaml_mapping(mapping, indent=0, force_quote_keys=()):
    """Emit a nested dict/list structure as clean block-style YAML lines."""
    lines = []
    pad = " " * indent
    quoted_keys = set(force_quote_keys)

    for key, val in mapping.items():
        if isinstance(val, dict):
            lines.append(f"{pad}{key}:")
            lines.extend(emit_yaml_mapping(val, indent=indent + 2, force_quote_keys=quoted_keys))
        elif isinstance(val, list):
            lines.append(f"{pad}{key}:")
            for item in val:
                if isinstance(item, dict):
                    lines.extend(emit_yaml_list_item_mapping(item, indent=indent + 2, force_quote_keys=quoted_keys))
                else:
                    lines.append(f"{pad}  - {yaml_scalar(item, force_quote=key in quoted_keys)}")
        else:
            lines.append(f"{pad}{key}: {yaml_scalar(val, force_quote=key in quoted_keys)}")
    return lines


def emit_yaml_list_item_mapping(mapping, indent=2, force_quote_keys=()):
    """Emit a dict as a YAML sequence item (`- k1: v1` followed by aligned keys)."""
    items = list(mapping.items())
    if not items:
        return [f"{' ' * indent}- {{}}"]

    pad = " " * indent
    sub_pad = " " * (indent + 2)
    quoted_keys = set(force_quote_keys)
    lines = []

    first_key, first_val = items[0]
    if isinstance(first_val, (dict, list)):
        lines.append(f"{pad}- {first_key}:")
        if isinstance(first_val, dict):
            lines.extend(emit_yaml_mapping(first_val, indent=indent + 4, force_quote_keys=quoted_keys))
        else:
            for elem in first_val:
                lines.append(f"{sub_pad}  - {yaml_scalar(elem, force_quote=first_key in quoted_keys)}")
    else:
        lines.append(f"{pad}- {first_key}: {yaml_scalar(first_val, force_quote=first_key in quoted_keys)}")

    for key, val in items[1:]:
        if isinstance(val, dict):
            lines.append(f"{sub_pad}{key}:")
            lines.extend(emit_yaml_mapping(val, indent=indent + 4, force_quote_keys=quoted_keys))
        elif isinstance(val, list):
            lines.append(f"{sub_pad}{key}:")
            for elem in val:
                if isinstance(elem, dict):
                    lines.extend(emit_yaml_list_item_mapping(elem, indent=indent + 4, force_quote_keys=quoted_keys))
                else:
                    lines.append(f"{sub_pad}  - {yaml_scalar(elem, force_quote=key in quoted_keys)}")
        else:
            lines.append(f"{sub_pad}{key}: {yaml_scalar(val, force_quote=key in quoted_keys)}")
    return lines
