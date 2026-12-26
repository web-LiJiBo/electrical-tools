"""Bounded ranking hints, not a compliance decision or unit conversion."""
import re
import unicodedata


_DIMENSIONS = {
    "length": "μm mm cm m km 微米 毫米 厘米 米 千米",
    "area": "mm2 cm2 m2 平方毫米 平方厘米 平方米",
    "speed": "km/h m/s 千米/小时 米/秒",
    "time": "μs ms s min h 微秒 毫秒 秒 分钟 小时",
    "years": "年", "cycles": "次", "ratio": "%", "noise": "dB",
    "charge": "pC nC", "temperature": "°C", "rise": "K",
    "current": "μA mA A kA", "voltage": "μV mV V kV",
    "power": "mW W kW MW", "resistance": "mΩ Ω kΩ MΩ",
}
_UNITS = {u: dim for dim, units in _DIMENSIONS.items() for u in units.split()}
_VALUE = re.compile(r"(?P<number>\d+(?:\.\d+)?)\s*(?P<unit>" +
                    "|".join(sorted(map(re.escape, _UNITS), key=len, reverse=True)) +
                    r")(?![a-zA-Z0-9/]|版)")
_CONDITIONS = (
    r"检修后|修后", r"出厂|装配前", r"现场验收|现场.{0,10}验收|交接试验",
    r"额定工况|额定条件|额定运行", r"规定工况|规定的?工作条件",
    r"维护|保养", r"满载|满负荷", r"空载", r"户外|室外", r"室内|户内",
    r"安装地区|安装地点", r"运行中|运行时", r"短路时|短路后", r"新安装|新装",
)
_TOPICS = (
    r"截面|线径", r"厚度|板厚|多厚", r"振幅|振动", r"局部放电|局放",
    r"寿命|能用几年", r"海拔", r"风速", r"坡度", r"年漏气率|年泄漏率",
    r"温升", r"绝缘电阻", r"直流电阻", r"接地电流", r"噪声|噪音",
)


def _matches(text, patterns):
    return {p for p in patterns if re.search(p, text)}


def _units(text):
    return {m["unit"] for m in _VALUE.finditer(unicodedata.normalize("NFKC", text))
            if not (m["unit"] == "年" and re.fullmatch(r"(19|20)\d\d", m["number"]))}


def scope_scores(query, pool):
    """Use positive evidence only. A missing condition is not a contradiction."""
    units = _units(query)
    dimensions = {_UNITS[u] for u in units}
    conditions = _matches(query, _CONDITIONS)
    topics = _matches(query, _TOPICS)
    if not (conditions or topics or units):
        return [0.] * len(pool)
    scores = []
    for hit in pool:
        rule = hit.rule
        text = ' '.join(filter(None, (rule.content, getattr(rule, 'condition', ''))))
        actual = _units(text)
        compatible = dimensions & {_UNITS[u] for u in actual}
        unit_score = len(compatible) / len(dimensions) if dimensions else 0.
        condition_score = len(_matches(text, conditions)) / len(conditions) if conditions else 0.
        topic_score = len(_matches(text, topics)) / len(topics) if topics else 0.
        scores.append(.4 * unit_score + .35 * condition_score + .25 * topic_score)
    return scores
