"""Short user-facing explanations; original validation details stay in previews."""
from .simulation_query import FIELD_NAMES
from ..instruction_engine.simulation import measurement_reason


FACT_NAMES = {
    **FIELD_NAMES,
    'outlet_temperature_protection_operated': '出水温度保护动作',
    'runback_permission': '功率回降许可',
    'runback_target_configured': '回降目标配置',
    'runback_applied': '功率回降已执行',
    'dc_blocked': '直流闭锁',
}


def blocked_preview_summary(preview, profile):
    candidate = preview.get('candidate') or {}
    checks = [row for row in candidate.get('precondition_trace', []) if row.get('status') != 'pass']
    reasons = []
    for check in checks:
        evidence = check.get('evidence', {})
        field = evidence.get('field', '')
        spec = profile.get('runtime_fact_fields', {}).get(field, profile.get('state_fields', {}).get(field, {}))
        registered = spec.get('display_name')
        label = registered if registered and registered != field else FACT_NAMES.get(field)
        if (field == 'power_available' and evidence.get('actual') == 0
                and evidence.get('operator') == '==' and evidence.get('expected') == 1):
            reasons.append('当前无供电，无法执行该操作')
        elif label:
            reasons.append(measurement_reason(label, spec, evidence) or label + ('信息缺失' if evidence.get('actual') is None else '不满足要求'))
    for check in preview.get('condition_checks', []):
        if check.get('status') not in ('pass', 'satisfied'):
            if (check.get('field') == 'device_fault' and check.get('operator') == '=='
                    and check.get('value') == 0 and check.get('actual') == 1
                    and profile.get('runtime_fact_fields', {}).get('device_fault', {}).get('allowed_values') == [0, 1]):
                reasons.append('当前设备有故障，不满足你要求的无故障条件')
            else:
                reasons.append('用户要求的执行条件尚未满足或无法核验')
    if reasons:
        return '未生成指令：' + '；'.join(dict.fromkeys(reasons)) + '。'
    # Retain useful prose, but leave internal expressions to the detail tabs.
    text = preview.get('explanation') or '运行条件未通过，请查看操作建议中的核验详情。'
    import re
    for action, template in sorted(profile.get('actions', {}).items(), key=lambda item:len(item[0]), reverse=True):
        label = template.get('display_name')
        if label and label != action:
            text = re.sub(r'(?<![A-Za-z0-9_])' + re.escape(action) + r'(?![A-Za-z0-9_])', lambda _:label, text)
    if re.search(r'[A-Za-z]+_[A-Za-z_]+|runtime_facts\.', text):
        if preview.get('reason_code') == 'action_not_configured':
            return '未生成指令：该设备未配置所需动作，不能使用其他动作替代；请补充动作及报文映射。'
        return '未生成指令：有运行条件未满足或信息缺失，请查看操作建议中的核验详情。'
    return text
