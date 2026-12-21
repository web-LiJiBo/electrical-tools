"""Read-only engineering input for a single measurement; never sets device state."""
from decimal import Decimal, InvalidOperation, localcontext


SUMMARY_FORMAT = """
单项测量核对使用结构化摘要，仍须返回完整建议JSON，保留逐字条款引用。仅summary字段严格采用以下七列，以半角竖线分隔，不加标题、空格或说明：
物理量原名|实测数值|实测单位|比较符|限值数值|限值单位|结论
第一列须完整复制measurement_name（若提供），禁止省略设备类型、位置、工况等限定语。第四列表示条款要求满足的关系，绝不是实测值和限值的大小关系；即使实测恰好等于限值、缺测或不符合，也必须按原文要求写比较符，不能因此写等号。单位列不添加括注。物理量原名逐字沿用提问中“按给定条款，”之后、读数前的完整名称，保留原有工况修饰；未测时保留“尚未测量”之前的原名。不要改用标准里的简称。数值与单位分列，比较符仅用<、<=、>、>=、=，注意严格边界。结论仅用符合、不符合、信息不足。
缺少测量值或单位仍须列出有原文支持的限值、比较符及单位。缺测时实测数值和实测单位两列均填缺测；有数值但缺少单位时保留数字，实测单位填缺单位，不推定单位。若条款可回答该项要求但输入不完整，answer_supported表示能说明该项要求，结论应为信息不足。若原文没有依据，不得补造限值。
解释、缺项、来源及适用性限制在suggestions中说明，summary只写七列。不提出任何操作。"""


def engineering_reading(protocol, reading):
    """Decode already extracted values; no wire parsing, guessing or unit conversion."""
    if protocol == 'IEC61850':
        if reading.get('quality') != 'good':
            raise ValueError('测量质量不可用')
        raw, divisor, unit = reading['value'], 1, reading['unit']
    elif protocol == 'Modbus':
        raw, divisor, unit = reading['raw_integer'], reading['divisor'], reading['engineering_unit']
        if type(raw) is not int or type(divisor) is not int or divisor <= 0:
            raise ValueError('原始整数或除数无效')
    else:
        raise ValueError('不支持的测量来源')
    try:
        value = Decimal(str(raw))
    except InvalidOperation:
        raise ValueError('无效工程值') from None
    if not value.is_finite() or abs(value.adjusted()) > 100 or not isinstance(unit,str) or not unit.strip():
        raise ValueError('读数或单位不可用')
    with localcontext() as ctx:
        ctx.prec = max(34, len(value.as_tuple().digits))
        return format(value / divisor, 'f'), unit
