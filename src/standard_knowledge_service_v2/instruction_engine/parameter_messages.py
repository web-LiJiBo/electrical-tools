"""Explain existing parameter decisions without changing their validation."""
import math


def _number(value):
    return format(value, 'g') if type(value) is float and math.isfinite(value) else str(value)


def parameter_error(template, value):
    if value is None:
        kind = 'missing'
    elif type(value) not in (int, float):
        kind = 'type'
    elif isinstance(value, float) and not math.isfinite(value):
        kind = 'finite'
    elif ((template.get('minimum') is not None and value < template['minimum'])
          or (template.get('maximum') is not None and value > template['maximum'])):
        kind = 'range'
    elif template.get('parameter_type') == 'integer' and type(value) is not int:
        kind = 'integer'
    else:
        return ''
    return parameter_problem_text(template, kind, values={'actual':value})


def parameter_problem_text(template, kind, *, values):
    unit = template.get('unit') or ''
    label = template.get('parameter_label') or template.get('display_name') or template.get('parameter') or '动作目标'
    actual = values.get('actual')
    if kind == 'conflict':
        return f'{label}：正文{_number(values["question"])}{unit}，业务参数{_number(values["business"])}{unit}，两者冲突，请明确目标值。'
    if kind == 'missing':
        return f'{label}缺少目标值，请补充' + (f'（单位：{unit}）' if unit else '。')
    if kind == 'type':
        return f'{label}需要填写数字，当前值的类型不符合要求。'
    if kind == 'finite':
        return f'{label}需要有限数值，不能使用NaN或无穷大。'
    if kind == 'integer':
        return f'{label}填写{_number(actual)}{unit}，该动作要求整数，请修改目标。'
    low, high = template.get('minimum'), template.get('maximum')
    allowed = (f'{_number(low)}～{_number(high)}{unit}' if low is not None and high is not None else
               f'不低于{_number(low)}{unit}' if low is not None else f'不高于{_number(high)}{unit}')
    return f'{label}填写{_number(actual)}{unit}，允许范围{allowed}，请修改目标。'
