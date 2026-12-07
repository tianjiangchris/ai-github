"""显式状态复用映射：剧情状态保留，资产图解析回退到已有状态。"""


def state_index(assets):
    return {s["sid"]: (a, s) for a in assets for s in a.get("states", [])}


def is_reused(state):
    return bool(state.get("reuse_of"))


def resolve_sid(sid, states):
    seen = set()
    while sid in states:
        if sid in seen:
            raise ValueError(f"复用映射形成循环：{sid}")
        seen.add(sid)
        state = states[sid][1]
        target = state.get("reuse_of")
        if not target:
            return sid
        if target not in states:
            return None
        if states[target][0]["id"] != states[sid][0]["id"]:
            return None
        sid = target
    return None


def image_states(assets):
    return [s for a in assets for s in a.get("states", []) if not is_reused(s)]


def resolve_node(sid, assets, nodes):
    target = resolve_sid(sid, state_index(assets))
    return nodes.get(target) if target else None


def validate_reuse(assets):
    states = state_index(assets)
    errors = []
    for sid, (asset, state) in states.items():
        target = state.get("reuse_of")
        if not target:
            continue
        if sid.endswith("-1"):
            errors.append(f"{sid} 首状态不能复用其他资产图")
            continue
        if target == sid or target not in states:
            errors.append(f"{sid} reuse_of 目标无效：{target}")
            continue
        if states[target][0] is not asset:
            errors.append(f"{sid} reuse_of 必须指向同一资产的状态：{target}")
            continue
        try:
            resolved = resolve_sid(sid, states)
        except ValueError as exc:
            errors.append(f"{sid} {exc}")
            continue
        if resolved is None:
            errors.append(f"{sid} reuse_of 无法解析到有效资产状态：{target}")
    return errors
