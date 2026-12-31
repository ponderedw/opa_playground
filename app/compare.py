"""Compares the answers of two versions. Same rules as the Compare page in index.html; keep them in step."""
import json
from collections import Counter


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def answer(case: dict | None):
    if case is None:
        return None
    return canonical(case["result"]) if case["defined"] else "undefined"


def value_at(value, path: str):
    """What is at a path such as input.user.id, or None."""
    for key in path.removeprefix("input.").split("."):
        value = value.get(key) if isinstance(value, dict) else None
    return value


def name_of(case: dict, id_paths: list) -> str | None:
    """The name given with the input, or else the values at the paths that identify a case."""
    if case.get("name"):
        return str(case["name"])
    values = [value_at(case["input"], path) for path in id_paths]
    if not values or values[0] is None:
        return None
    return " · ".join(v if isinstance(v, str) else canonical(v) for v in values if v is not None)


def pair_up(a: list, b: list, id_paths: list) -> list:
    """(name, a, b): matched by name, then by the id paths; by position when that is not possible."""
    keyed = [{name_of(c, id_paths): c for c in side} for side in (a, b)]
    unique = all(len(k) == len(side) and None not in k for k, side in zip(keyed, (a, b)))
    if (len(a) > 1 or len(b) > 1) and unique and keyed[0].keys() & keyed[1].keys():
        return [(name, keyed[0].get(name), keyed[1].get(name)) for name in {**keyed[0], **keyed[1]}]
    pairs = []
    for i in range(max(len(a), len(b))):
        x, y = (side[i] if i < len(side) else None for side in (a, b))
        names = [name_of(c, id_paths) if c else None for c in (x, y)]
        name = f"A: {names[0]}, B: {names[1]}" if all(names) and names[0] != names[1] else names[0] or names[1] or f"Input {i + 1}"
        pairs.append((name, x, y))
    return pairs


def flatten(value, path: str, out: dict) -> dict:
    """{"user": {"role": "x"}} → {"input.user.role": "x"}. Lists count as one value."""
    if isinstance(value, dict) and value:
        for key, item in value.items():
            flatten(item, f"{path}.{key}", out)
    else:
        out[path] = value
    return out


def fields(case: dict) -> dict:
    result = flatten(case["result"], "result", {}) if case["defined"] else {"result": "undefined"}
    return {**flatten(case["input"], "input", {}), **result}


def compare(a: list, b: list, id_paths: list, group_by: str | None, only_different: bool, limit: int) -> dict:
    pairs = pair_up(a, b, id_paths)
    changed, groups, listed, different = Counter(), {}, [], 0
    for name, x, y in pairs:
        differs = answer(x) != answer(y)
        different += differs
        fx, fy = (fields(c) if c else {} for c in (x, y))
        if differs and x and y:
            changed.update(f for f in {**fx, **fy} if f.split(".")[0] == "result"
                           and (f in fx, canonical(fx.get(f))) != (f in fy, canonical(fy.get(f))))
        if group_by:
            values = {"a": fx.get(group_by), "b": fy.get(group_by)}
            group = groups.setdefault(canonical([values, x is None, y is None]), {**values, "inputs": 0, "same": 0, "different": 0})
            group["inputs"] += 1
            group["different" if differs else "same"] += 1
        if (differs or not only_different) and len(listed) < limit:
            listed.append({"name": name, "different": differs, "input_differs": not (x and y) or canonical(x["input"]) != canonical(y["input"]),
                           **{side: c and {k: c[k] for k in ("input", "defined", "result")} for side, c in (("a", x), ("b", y))}})
    out = {"inputs": len(pairs), "same": len(pairs) - different, "different": different,
           "only_in_a": sum(y is None for _, _, y in pairs), "only_in_b": sum(x is None for _, x, _ in pairs),
           "changed_fields": dict(changed.most_common())}
    if group_by:
        out["groups"] = sorted(groups.values(), key=lambda g: (-g["different"], -g["inputs"]))
    return {**out, "results": listed}
