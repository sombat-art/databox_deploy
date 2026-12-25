"""Parse /PROJECT/DEVICE/LABELACK JSON payloads and export readable device signals."""
import json
import os
import re
from pathlib import Path

VAR_KEY_RE = re.compile(r"^(?:var)?(\d+)$", re.IGNORECASE)
NAME_UNIT_RE = re.compile(r"^([^\[\]]+?)\s*\[([^\[\]]*)\]$")
MAX_NAME_UNIT_LEN = 40


def parse_name_and_unit(raw_val: str) -> tuple[str, str | None]:
    """Parse 'name1[unit1]' -> ('name1', 'unit1') or 'name1' -> ('name1', None).

    Raises ValueError if text contains replacement/control characters, brackets
    are incomplete/malformed, name is empty, or len(name) + len(unit) > 40.
    """
    text = raw_val.strip()
    if not text:
        raise ValueError("empty signal name")

    if "\ufffd" in text:
        raise ValueError(f"corrupted encoding in {raw_val!r}")

    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError(f"control character in {raw_val!r}")

    has_open = "[" in text
    has_close = "]" in text

    if has_open or has_close:
        if text.count("[") != 1 or text.count("]") != 1:
            raise ValueError(f"incomplete or invalid bracket pair in {raw_val!r}")
        match = NAME_UNIT_RE.match(text)
        if not match:
            raise ValueError(f"malformed bracket pair in {raw_val!r}")
        name = match.group(1).strip()
        unit_text = match.group(2).strip()
        unit = unit_text if unit_text else None
    else:
        name = text
        unit = None

    if not name:
        raise ValueError(f"missing signal name in {raw_val!r}")

    total_len = len(name) + len(unit or "")
    if total_len > MAX_NAME_UNIT_LEN:
        raise ValueError(
            f"name+unit length {total_len} exceeds {MAX_NAME_UNIT_LEN} in {raw_val!r}"
        )

    return name, unit


def parse_label_ack(
    text: str,
) -> tuple[dict[int, tuple[str, str | None]], set[int], list[str]]:
    """Parse {"4": "Torque", "5": "Motor Speed", ...} or {"var1": "Odo[km]"}.

    Returns (parsed_vars, seen_idxs, warnings).
    seen_idxs includes every valid 0..255 key present in the JSON object so
    corrupted entries do not overwrite good labels or get marked inactive.
    Raises ValueError if payload is not a JSON object or no valid entries remain.
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError("LABELACK payload must be a JSON object")

    parsed: dict[int, tuple[str, str | None]] = {}
    seen_idxs: set[int] = set()
    warnings: list[str] = []

    for raw_key, raw_val in data.items():
        key_str = str(raw_key).strip()
        match = VAR_KEY_RE.match(key_str)
        if not match:
            warnings.append(f"dropped key {raw_key!r}: not <idx> or var<idx>")
            continue

        idx = int(match.group(1))
        if not (0 <= idx <= 255):
            warnings.append(f"dropped {key_str}: idx {idx} out of 0..255")
            continue

        seen_idxs.add(idx)

        if not isinstance(raw_val, str):
            warnings.append(f"dropped {key_str}: value is not a string")
            continue

        try:
            name, unit = parse_name_and_unit(raw_val)
        except ValueError as exc:
            warnings.append(f"dropped {key_str}: {exc}")
            continue

        parsed[idx] = (name, unit)

    if not parsed:
        raise ValueError("no valid <0..255> / var<0..255> entries found")

    return parsed, seen_idxs, warnings


def resolve_display(
    idx, fw_name, fw_unit, sg_name, sg_unit,
    custom_name, custom_unit, name_source, unit_source,
):
    """Resolve effective display name and unit using independent name_source and unit_source."""
    fallback_name = f"var{idx}"
    if name_source == "custom":
        eff_name = custom_name or fallback_name
    elif name_source == "signals":
        eff_name = sg_name or fallback_name
    elif name_source == "firmware":
        eff_name = fw_name or fallback_name
    else:
        eff_name = fw_name or sg_name or fallback_name

    if unit_source == "custom":
        eff_unit = custom_unit
    elif unit_source == "signals":
        eff_unit = sg_unit
    elif unit_source == "firmware":
        eff_unit = fw_unit
    else:
        eff_unit = fw_unit if fw_unit is not None else sg_unit

    return eff_name, eff_unit


def export_device_signals_json(rows, export_path: str) -> None:
    """Atomically rewrite a readable JSON snapshot of per-device signals and active choices."""
    output: dict[str, dict[str, dict]] = {}
    for (
        project, grp, device, idx,
        fw_name, fw_unit, sg_name, sg_unit,
        custom_name, custom_unit, name_source, unit_source,
        active, updated_at,
    ) in rows:
        device_key = f"{project}/{device}" if grp == "-" else f"{project}/{grp}/{device}"
        eff_name, eff_unit = resolve_display(
            idx, fw_name, fw_unit, sg_name, sg_unit,
            custom_name, custom_unit, name_source, unit_source,
        )
        output.setdefault(device_key, {})[f"var{idx}"] = {
            "idx": idx,
            "name": eff_name,
            "unit": eff_unit,
            "name_source": name_source or ("firmware" if fw_name is not None else "signals"),
            "unit_source": unit_source or ("firmware" if fw_unit is not None else "signals"),
            "firmware_name": fw_name,
            "firmware_unit": fw_unit,
            "signals_name": sg_name,
            "signals_unit": sg_unit,
            "custom_name": custom_name,
            "custom_unit": custom_unit,
            "active": bool(active),
            "updated_at": updated_at.isoformat() if updated_at else None,
        }

    target = Path(export_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f".{target.name}.tmp")
    tmp_path.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp_path, target)