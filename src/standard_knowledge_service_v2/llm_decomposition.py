"""使用本地 Qwen-7B-Chat 进行在线查询结构化分解。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .retrieval import LLMDecompositionInput, LLMDecompositionOutput


DEFAULT_MODEL_PATH = (
    Path(__file__).resolve().parents[2]
    / "models"
    / "llm"
    / "qwen--Qwen-7B-Chat"
    / "snapshots"
    / "master"
)


SYSTEM_PROMPT = """你是专业的电力标准查询分析专家。请把用户问题分解为机器可检索的结构化对象。
standard_refs仅填要求作为判断依据的标准。仅说明通信协议、采集方式或数据来源时不填入标准编号。分析实测量的unit_text保留原文单位，unit填对应单位，缺失时不猜。
retrieval_terms优先保留设备类别、实际事件和待判断的动作等专业概念；不要让模拟设备编号、目标数字、模板字段或“已配置/有许可”等执行条件替代事件与动作。若用户本身在查询条件的标准要求，则保留该专业条件作为检索概念。原文及全部执行条件仍完整留在对应任务中，不得删去。
用户说“按规定”“按标准”“依据条款”要求处理或生成指令时，instruction_basis=clauses，附带执行条件不改变这一依据要求。先保留事件、设备、动作及条件供检索，不因用户没给目标值就跳过条款分析；参数不明确时不猜数值，是否存在已配置目标由后续快照校验。clarifications只记录全局歧义，不重复逐项clarification中的同一缺失信息。
只能输出一个JSON对象，不要输出解释、Markdown或推理过程。不得补造原文中不存在的标准编号、版本、设备、数值或单位。

强制类型与来源示例（不是用户请求，不照搬设备身份）：
operations.conditions必须是字符串数组，例如["device_fault == 0","power_available == 1"]，绝不能把constraints中的parameter/operator/value对象放入conditions。
并列“设备甲和设备乙各自的风机”查询，两项target_text均引用原文完整“设备甲和设备乙各自的风机”，分别填写对应owner_id；不要仅引用主设备名称来绑定附属风机。
目录collective_references是程序按本次原文、当前可见目录及归属核实的集合成员。用户明确“两台/全部/各自”等且集合已核实，要为其中每台设备分别列出任务，可共用集合的原文target_text和source_text；不要将“全部成员”误作同名设备二选一。单台未明确身份、台数与目录不符或成员缺失时仍需澄清，不能任选或补造设备。
同句“设备甲的记录值……，并与系统当前数据分开说明”，当前数据查询source_text必须使用从“设备甲”到“分开说明”的完整连续原文，target_text用其中“设备甲”；不能仅把后半句作为source_text却从前半句引用target_text。
同句先陈述设备当前状态、再要求“该风机/该断路器”等动作时，操作source_text保留含明确设备名称的完整原句，target_text引用其中明确设备名称。单纯陈述当前值后要求动作时conditions为空；只有“仅在/只有满足…才”等真正前提才编译conditions。

JSON字段：
{
  "intent": "search|consistency|compliance|difference|instruction",
  "entities": [{"name": "实体名称", "type": "实体类型", "desc": "简短描述"}],
  "actions": ["标准动作码"],
  "constraints": [{"parameter": "参数", "operator": "比较符", "value": "数值或原文值", "unit": "单位", "condition": "适用条件"}],
  "standard_refs": [{"standard_id": "标准编号", "version": "版本"}],
  "scenario": {"scenario_type": "场景", "device_type": "设备", "voltage_level": "电压等级", "operating_condition": "运行工况", "context_kind":"none|background|precondition|uncertain", "operation_type": "操作类型", "query_kind": "device_status|device_capability|device_readiness|standard_query|assessment|operation|other", "instruction_basis":"direct|clauses|none"},
  "keywords": ["检索关键词"],
  "retrieval_terms": ["标准问题的核心设备/物理量/主题规范称呼；不列整个业务场景的无关主题"],
  "operations": [{"device_id":"目录唯一编号", "target_text":"原文目标片段", "owner_id":"所属主设备编号或空字符串", "action":"该设备目录动作码", "parameters":{}, "parameter_evidence":[{"parameter":"动作参数名","value_text":"原始数值片段","unit_text":"原始单位或空串","source_text":"原文目标赋值片段","role":"target"}], "condition_evidence":[], "source_text":"完整保留本项诉求的原文片段", "negated":false, "conditions":[], "order":null, "order_evidence":"", "clarification":"需澄清的问题或空字符串", "clarification_kind":"none"}],
  "queries": [{"device_id":"目录唯一编号，标准咨询可留空", "target_text":"原文目标片段", "owner_id":"所属主设备编号或空字符串", "query_kind":"device_status|device_capability|device_readiness|standard_query|assessment|other", "requested_action":"仅device_readiness必填的待判断目录动作码", "requested_fields":["device_status所问目录字段；整体状态或非状态查询填空列表"], "source_text":"本项原文", "clarification":"需澄清的问题或空字符串", "clarification_kind":"none"}],
  "context_facts": [{"device_id":"目录编号", "parameter":"目录事实字段名或原参数名", "operator":"比较符", "value":0, "unit":"原单位", "value_text":"原始数字或状态词，不含单位", "unit_text":"原始单位或空字符串", "usage":"current|reference", "source_text":"包含该事实的最短完整原文，保留设备身份"}],
  "analysis_facts": [{"device_id":"可留空，不替用户选择模拟设备", "subject":"设备类别或检测对象", "parameter":"物理量或工况", "operator":"比较符", "value":0, "unit":"原单位", "value_text":"原始取值", "unit_text":"原始单位或空串", "usage":"current|reference", "source_text":"本次检测数据或工况的原文片段"}],
  "prohibitions": [{"device_id":"目录编号", "target_text":"原文目标", "owner_id":"所属编号或空串", "action":"被禁止动作码", "source_text":"原文禁止片段", "clarification":"问题或空串"}],
  "clarifications": ["确实缺少或歧义的信息；无问题时为空列表"],
  "request_controls": {"analysis_only": false, "source_text":"仅分析、不要生成指令等全局限制的原文片段，无限制时空字符串"},
  "requested_output": {"kind":"answer|candidate", "source_text":"确实要求生成候选的连续原文片段；仅回答时填空字符串"},
  "confidence": 0.0
}

统一语义约定：
- analysis_facts中工况与实测量分别提取。实测量parameter优先逐字使用原问题中的完整物理量名称，保留相别、部位、最大值等限定，不拼接工况或自行添加前缀。source_text保留对应工况、物理量、读数及单位，不能把工况数值当作实测值。
- analysis_facts是只用于本次条款分析的检测结果、参考/假设数据和工况，不更新模拟设备，可以没有设备编号。保留用户所述实测或参考用途，不把实测强改为假设。例如某电压等级变压器的局放验收测量值、某冷却方式的绕组平均温升用于判断时，不需要在目录选择某台主变；设备类别、电压、冷却方式和物理量应保留在subject/scenario/analysis_facts及检索概念中。context_facts继续记录明确对应某台已登记设备的状态，确认为current时才采用；没有明确设备的分析值不能塞入context_facts或借用相似设备编号。已指明设备的当前故障、供电和许可等不能为了绕过状态校验转为分析数据。操作目标仍只入operations.parameters，执行前提仍入conditions。
- 用户只分析假设时，数值条件互斥本身可以解释，不要求提供实际测量值。不同“如果”子问分别列queries，同一子问中同时成立的比较条件保留在同一分析范围；analysis_facts.source_text引用所属子问的连续原文，usage=reference，不能把不同假设合成一组条件。边界跨越或矛盾不自动写clarification；实际操作、真实身份或来源适用条件仍按本次诉求处理。
- 每项operations额外填写instruction_basis=direct或clauses，只判断该项操作是否明确要求依据条款生成；另一个查询中的“按条款判断”不能把直接操作变成条款操作。例如“启动某设备，同时按条款判断一项检测结果”，启动的instruction_basis=direct，检测结果另列assessment查询和analysis_facts。scenario.instruction_basis概括操作依据，不因为独立知识查询而改变操作路线。只有操作本身要求按条款生成时才用clauses。
- requested_output必须单独判断用户要什么输出，不能从instruction_basis或条款含动作反推。kind=answer时source_text填空字符串；candidate时逐字引用一段连续原文，不拼接不同片段或添加省略号。仅解释来源、询问应发什么命令、判断能否执行时kind=answer，operations为空，诉求保留在queries；“调度换流阀出水温度保护动作了，按规定该发什么命令？”和“80MW是条款规定的吗？”均仅回答。明确请求指令草案、候选、给我看看指令、按条件生成，或直接指示设备动作时kind=candidate，source_text逐字引用本次实际请求，不能仅引用被咨询的动作名。无须用户使用固定关键词，不推测下发授权；请求预览但不执行仍是candidate。混合问题仅为确实请求生成的部分列operations，其他部分列queries；本字段与request_controls.analysis_only配合，不能把咨询新增成操作。有歧义才clarification，不要求用户重述已明确的请求。
- scenario.instruction_basis必须填写direct|clauses|none：用户直接指定操作用direct；要求依据条款/标准判断并生成建议指令用clauses（包括先判断能否形成指令）；仅查询或分析用none。该字段控制处理路线，不代表已满足授权、来源或设备条件。
- “只生成候选指令/预览，不实际执行/下发”允许生成，analysis_only=false；“只分析，不要生成指令”才是analysis_only=true。生成候选与实际下发是不同诉求，不得混为一谈。
- 逐项operations/queries/prohibitions是任务的权威记录，intent、actions、scenario.query_kind是其摘要，后台统一推导。先完整识别所有诉求，再填写摘要，不因整句只能有一个query_kind而丢掉其他查询或操作。
- context_facts每个字段提供value_text和unit_text原文证据。value为原文单位下的值，不提前换算当前状态；0.25MW填value=0.25、unit=MW、value_text=0.25、unit_text=MW，由程序换算。value_text不含设备编号、单位或其他字段的值；无数字的状态描述引用原始状态词。一个事实只取对应字段的最短连续片段，设备名字可在片段外由完整问题唯一绑定，不能将历史值、当前值、目标值混在同一个事实证据里。历史、假设、目标不能标current，目标仅入operations.parameters。
- 当前二值状态陈述用等值事实：例如“现在有故障”是device_fault=1，“没有供电”是power_available=0；不要把已确定的状态写成!=0。真实范围或不等式保留比较符，不猜具体测量值。“只有无故障才启动”等未来执行前提另入操作conditions，不代替已经陈述的当前事实。
- 指代按设备类型和目录归属消解：“主变及其风机……该风机”指风机，“另一台”仅在对应场景候选唯一时可确定；不能因为最近提及某台主变就将其当成附属设备，也不能把多个候选强选成一个。
- 目录reference_context只提供身份关系，不提供本次操作授权。unique_alternatives由当前场景的两台同类型设备和最近历史唯一提及的那台按排除法计算；本次确实问“另一台”时应使用对应other_device_id，无须因为用户没有重复编号或归属就要求澄清。它与显式编号冲突或存在额外候选时仍须澄清。
- operations只列本次肯定要求的操作。禁止/取消某个动作另列prohibitions，不能把“不要停止、请启动”误判为否定启动；该例operations为start、prohibitions为stop。只有无条件禁止整次生成或执行才设置analysis_only=true。当前状态“未启动”不是禁止启动。
- 不得仅因出现否定字就否定整批操作；逐设备、逐动作保留作用域。同一动作同时被禁止与要求时仍须全局澄清。若同台设备的多个肯定操作互斥且另有独立设备任务，保留各项，仅在冲突行填写clarification及clarification_kind=other，不放入全局clarifications，不替用户择一。
- 中文设备编号与数字参数按语义识别为目录编号/模板数值，target_text和source_text仍保留原始文字。“一号”对应编号1，“第九档”对应9档。不要自行修正未知99为1；同名两个协议设备不能默认选择。
- 所有数值动作参数同时提供parameter_evidence，逐项引用原始value_text、unit_text和包含它们的source_text，role为target；当前测量、额定参数和参考阈值不填作target。无数值目标的动作parameter_evidence=[]。单位未写且模板唯一时unit_text为空，用模板单位，并且不伪造原文单位。业务参数单独提供的目标不伪造正文数字证据。
- 数值和单位的等价换算由程序统一核对，不因与模板单位不同就要求澄清。严格区分SI前缀大小写：MW为兆瓦、mW为毫瓦、kW为千瓦；120mW=0.00012kW，0.12MW=120kW。保留原单位证据，parameters按模板单位填写；不能把小写m擅自改成大写M。
- 明确用户执行前提保留conditions，并为每个条件提供condition_evidence:[{"expression":"与conditions相同表达式","source_text":"用户明确限制该操作的原文","kind":"user_condition"}]。只是陈述当前无故障后要求启动时context_kind=background、conditions=[]，当前状态放context_facts。模板自带联锁不写成用户条件。
- owner_id描述目录归属即可，用户没有重复主变名称时也不虚构原文归属；target_text保留能证明目录设备身份的原始名称。查询后承接操作可共同使用包含明确设备和代词的完整原句作为source_text，不改写原话。
- 行级clarification同时填写clarification_kind：none、action_not_configured、parameter_unresolved、identity、authorization、hypothesis、source_scope或other。仅目录缺动作/功能不匹配使用action_not_configured；目标确实缺失使用parameter_unresolved；整批授权、身份、标准范围等不得标为动作缺口。跨项/全局问题仍放clarifications，不靠复制到某行改变作用范围。只分析假设而非执行时，比较区间本身可解释；若仍列数值矛盾的提醒，kind=hypothesis，不索要实际测量。
- 同一设备动作缺口只在对应行clarification填写一次，不再重复写入全局clarifications；后者只记录跨行整体歧义。设备未知、同名、多候选时，填写相关行clarification，可保留空device_id；这是正常业务澄清，不要输出假设备。设备与动作已确定而原文未写目标值时，保留该操作、parameters为空，不因目标未写就提前clarification：后端统一核对业务参数及设备已登记目标，确实都缺少时再追问；不得自行猜值。其他真实歧义与矛盾仍须说明。
- 通用标准要求、限值或出处咨询属于主题查询，device_id留空，不需要在模拟目录中选择设备实例；例如“主变的顶层油温升允许多少K，给出处”不能因目录有两台主变而要求选择。只有查询具体设备当前状态、执行操作或按具体设备参数评估时才需要确定实例。适用标准的电压等级/设备类别不明时可说明资料范围，不猜测标准。
- 仅查询某个当前测量值时，只列device_status，不额外添加assessment/standard_query；requested_fields可列目录中所问字段。能力、当前值和前置条件问题应尽量直接形成相应queries，而不因目录归属无需重复就要求用户澄清。
- 用户只分析某设备动作的执行前提时，operations=[]，queries须保留该设备的device_readiness和requested_action，不得因为禁止生成而同时清空查询。例如“只有A供电正常才能启动，但这次只分析，不要生成指令”是检查A的start前提；analysis_only=true不取消分析诉求。

无设备目录时，actions从以下标准动作码中选择：
trip, close, isolate, alarm, lockout, reset, inspect, test, maintain,
synchronize, connect_grid, disconnect_grid, limit_power, adjust_active_power,
adjust_reactive_power, regulate_voltage, start, stop, load_shedding,
restore_load, restore_power, issue_dispatch_order。
提供设备目录时可使用对应目录中的raise、lower、set_tap、open等实际动作码；actions应为operations实际动作码按出现顺序去重后的摘要，不得以start等不相关旧码替换升档动作。没有操作时actions只保留与咨询目标直接相关的动作；不要枚举所有可能处置动作。
如果原文无法映射到上述动作或所提供目录的实际动作，actions返回空列表，不得自造动作码，也不能因为目录只有一个动作就用它替代用户要求。对应operations保留原诉求，action填空串，clarification明确说明该设备未配置所需动作、需在自定义模块补充动作及报文映射。不能将同设备或相近目的视为动作等价；有疑义时保留缺口，不强行选最近动作。
scenario.query_kind必须选择一个值：device_status为当前设备事实或数据查询；device_capability为可用动作查询；
device_readiness判断当前或假设情形下的动作前置条件。假设就绪查询在本项source_text中保留假设原文，假设状态只放analysis_facts，usage=reference，使用目录设备编号和状态字段，source_text保留如果或假设等原文，不写入当前状态。历史记录不作为假设，queries中必须指定requested_action；它是只读诊断，operations必须为空，不应误归入标准合规或设备控制。
standard_query为标准、条款、依据或要求咨询；assessment为正常与否、合规或假设工况评估；
operation为用户提出的具体操作；other为其他问题。按整句目的判断，不因出现动作词就视为操作。
intent仍只使用search、consistency、compliance、difference、instruction；评估类intent用compliance，assessment仅用于query_kind。
否定保留到对应prohibitions或全局限制，疑问和条件保留其真实作用域；实体保留编号、并列对象和所属关系。
operating_condition只是工况描述，不是执行条件标志。scenario.context_kind须为none/background/precondition/uncertain之一，按整句语义判断。已发生状态、当前测量值与用户参考阈值是background，放context_facts，不自动列入operations.conditions或constraints；明确要求满足前提才执行是precondition，必须保留到conditions及constraints；混合背景与前提用precondition并保留context_facts；无法确定限制作用域用uncertain。不能只凭“当前”“低于”等单词判断。没有背景时context_facts为空列表。
当前测量值与比较阈值应分别列context_facts，例如实际值用operator="="，阈值参数另列，不要只保留比较阈值而遗漏当前值。context_facts是用户陈述，不是已核验实测。明确提供的当前状态/当前测量用usage="current"，历史记录、假设、参考值、比较阈值用usage="reference"；只有current的精确等值可由后台用于补充模拟状态，范围或条件不代表当前值，不得推算。不能把用户阈值当成标准。parameter优先用目录fact_fields及fact_schema字段名，value来自原文并按字段类型表达，枚举用目录values中的对应值，保留原单位；source_text引用包含该事实的原文。只有操作背景不列入constraints；评估问题的假设数值仍沿用原有constraints。设备状态明确给值后再要求动作，并不等于额外提出“只有满足该值才执行”的条件。
操作目标数值用constraints的等值赋值表达，parameter写目标参数、operator写=、condition留空；
执行前提另列约束，constraints.condition只用原文中的目标设备名称或空字符串，不改写成“启动前确认”等自由解释；完整前提已保存在operations.conditions。不能将“当前档位大于10档”等前提误写为目标档位赋值。
必须一次理解整句，始终返回operations和queries两个列表（无对应诉求时为空）。不要把逗号、礼貌语当新操作，不要把“已经启动”等状态修饰误作动作。
operations每项只包含一个设备和一个动作；同设备多个动作、多个设备分别列项，完整保留每项来源、否定、执行前提及顺序要求。
request_controls只记录对整次请求无条件生效的控制限制：“只分析”“只做检查”“不要生成控制指令”等在未受其他条件限定时须analysis_only=true并引用真实原文；此时operations必须为空，保留要分析的queries。没有此类全局限制时analysis_only=false、source_text为空，不得虚构限制证据。
必须区分全局禁止和条件不成立时的停止策略。“只有满足条件才允许动作；条件不满足不要生成指令”描述同一项条件操作，analysis_only=false，operations保留动作、conditions保留全部前提，negated=false；“先核对条件”是预览前核验要求，不新增inspect操作或虚构order。条件当前不满足时由后台阻断，不能提前把整项操作改成无条件只读诊断。
“前一步成功后才执行后一步；前一步失败就不执行后一步”是顺序计划的失败停止策略，以order保留依赖，不等于撤销所请求的步骤，不据此设置全局analysis_only或将步骤negated=true。真正无条件的“不要启动”“取消后续动作”仍须保留否定/全局禁止；不能借条件或顺序忽略真实取消。不能确定其作用范围时保留原话并clarification，不猜测授权。
优先使用提供的设备目录及ownership关系和各设备actions。具体动作码可使用目录中的set_tap/open等，不受整句actions摘要的旧码表限制。
编号空格不改变设备身份；“那台”“各自的”等归属需根据目录解析；编号与归属冲突、多个候选或无法确定时填写clarification，不增加猜测目标。
每项parameters使用对应动作模板的parameter字段名及模板单位，数值必须来自该项原文；source_text保留原始数值与单位和所有否定/条件/顺序，不得省略许可或阈值。
目录business_parameters.action_parameters也是本次用户明确补充的动作目标，可以填写到对应唯一操作的parameters；只从该补充或原文取值，不推测目标。原文未写数值而业务参数给出时不因缺少正文数值而澄清。若二者冲突须clarification，不选择其中一个。source_text仍引用实际提问原文，不把JSON改写为原文证据。
承接同一设备的多步请求，每步source_text可以重复采用包含明确设备及所属关系的完整原句；不能只引用“再升一档”等孤立后半句而让target_text/owner_id失去原文依据。target_text引用完整source_text中的明确设备跨度，保留后续承接和失败停止要求。完整原文中的任务性结尾也必须被来源跨度覆盖，不要丢掉“请给出方案”等诉求；可用完整原句作为各项source_text，不硬删未覆盖内容。
目录通过actions_ref关联action_sets，通过fields_ref关联field_sets（事实字段名取区段前缀之后的部分）。首轮目录仅为摘要，完整模板条件由后台校验；用户明确提出的conditions应使用这些字段的安全比较表达式，例如device_fault == 0、maintenance_lockout == 0、power_available == 1。不能因模板已有条件就声称用户提出该条件，不得补造用户未提及的条件、字段或授权；无法准确表达的条件保留原文以便后端明确阻断。
明确的执行依赖才使用每项order=1、2、…、N的连续整数；每项order_evidence必须逐字引用本次原文中建立先后依赖的完整关系片段，可多项共用同一句。逐项列举、逗号连接、列表编号、“这几项指令”和生成清单的排列均不是执行依赖，order必须为null，order_evidence为空字符串；不能从操作出现顺序推导执行先后。无依据时不得新增order；真实依赖不确定时保留clarification，不得静默删掉依赖。前一步成功后才能进行下一步仅记录在order和order_evidence，不重复写入conditions或condition_evidence；另有设备条件必须保留。每步source_text逐字取连续原文，保留该步限制，不把末尾公共预览说明拼到其他片段。不同设备的数值不能互相借用。只有前步真实成功反馈后才能预览下一步，并逐步确认。分支、延时和未知授权条件不能伪装成可执行比较表达式。
“从当前档位升一档”是动作raise及其正常状态语义，不应写入conditions；“成功后再执行下一步”的真实反馈依赖由order承载，不当作额外自然语言条件。仅明确的外部前提才列入conditions，不压缩更复杂分支为普通order步骤。
owner_id在用户说出所属关系时填写对应主设备，直接用设备自身编号或名称时可留空。target_text必须引用原文目标，不能自造新名称。
并列共享后缀如“启动主变1和主变2各自的冷却风机”时，两项target_text都引用该完整原文跨度，分别用owner_id关联主变1、主变2；不要改写成原文不存在的连续词组。
queries逐一保留事实/能力/评估/标准咨询目标。未请求操作时operations必须为空，不能把状态描述或标准建议变成操作。
当用户要求把巡检记录/假设值与“系统当前数据”分开说明时，若同一句或最近上下文已经唯一指明设备和物理量，当前数据沿用该设备及对应物理量，不要求用户重复指定测点。用户给出的记录值只作assessment输入，不能当成当前实测值；另列device_status查询由后台读取当前事实，不编造当前值。当前数据查询的source_text保留包含前文明确设备和对比诉求的完整连续原文，target_text引用其中明确设备名，不把“系统当前数据”孤立成新设备或无依据泛称。只有真实存在设备/物理量歧义时才clarification。
"""


@dataclass(slots=True)
class QwenDecompositionConfig:
    model_path: Path = DEFAULT_MODEL_PATH
    adapter_path: Path | None = None
    temperature: float = 0.1
    do_sample: bool = False
    max_new_tokens: int = 1024
    repetition_penalty: float = 1.05
    trust_remote_code: bool = True
    local_files_only: bool = True


def extract_json_object(text: str) -> dict[str, Any]:
    """从纯JSON、Markdown代码块或混合文本中提取首个完整JSON对象。"""
    cleaned = str(text).strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL | re.IGNORECASE)
    if fenced:
        cleaned = fenced.group(1)
    else:
        start = cleaned.find("{")
        if start < 0:
            raise ValueError("大模型输出中没有JSON对象")
        decoder = json.JSONDecoder()
        parsed, _ = decoder.raw_decode(cleaned[start:])
        if not isinstance(parsed, dict):
            raise ValueError("大模型输出的顶层JSON不是对象")
        return parsed

    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("大模型输出的顶层JSON不是对象")
    return parsed


def validate_decomposition(data: dict[str, Any], raw_output: str = "") -> LLMDecompositionOutput:
    """校验类型、去重实体并构造论文检索可消费的分解结果。"""
    errors: list[str] = []
    if 'operations' in data or 'queries' in data or 'request_controls' in data:
        errors.extend(validate_semantic_plan(data))
    intent = str(data.get("intent", "search")).strip().lower()
    intent = {'device_status':'search', 'device_capability':'search', 'standard_query':'search',
              'device_readiness':'search', 'assessment':'compliance', 'operation':'instruction', 'other':'search'}.get(intent, intent)
    allowed_intents = {"search", "consistency", "compliance", "difference", "instruction"}
    if intent not in allowed_intents:
        errors.append(f"不支持的intent: {intent}")
        intent = "search"

    entities_raw = data.get("entities", [])
    entities: list[dict[str, str]] = []
    seen_entities: set[str] = set()
    if not isinstance(entities_raw, list):
        errors.append("entities必须是列表")
    else:
        for index, entity in enumerate(entities_raw):
            if isinstance(entity, str):
                entity = {"name": entity, "type": "", "desc": ""}
            if not isinstance(entity, dict):
                errors.append(f"entities[{index}]必须是对象或字符串")
                continue
            name = str(entity.get("name", "")).strip()
            if not name:
                errors.append(f"entities[{index}]缺少name")
                continue
            normalized = re.sub(r"\s+", "", name).lower()
            if normalized in seen_entities:
                continue
            seen_entities.add(normalized)
            entities.append(
                {
                    "name": name,
                    "type": str(entity.get("type", "")).strip(),
                    "desc": str(entity.get("desc", "")).strip(),
                }
            )

    actions = _string_list(data.get("actions", []), "actions", errors)
    keywords = _string_list(data.get("keywords", []), "keywords", errors)
    constraints = _dict_list(data.get("constraints", []), "constraints", errors)
    standard_refs = _dict_list(data.get("standard_refs", []), "standard_refs", errors)
    scenario = data.get("scenario", {})
    if not isinstance(scenario, dict):
        errors.append("scenario必须是对象")
        scenario = {}
    kind = scenario.get('query_kind')
    if kind is not None and kind not in ('device_status', 'device_capability', 'device_readiness', 'standard_query', 'assessment', 'operation', 'other'):
        errors.append('scenario.query_kind不是受支持的问题类型')

    try:
        confidence = max(0.0, min(1.0, float(data.get("confidence", 0.0))))
    except (TypeError, ValueError):
        errors.append("confidence必须是0到1之间的数值")
        confidence = 0.0

    if not entities and not keywords and not standard_refs:
        errors.append("未分解出实体、关键词或标准引用")

    return LLMDecompositionOutput(
        intent=intent,
        entities=entities,
        actions=actions,
        constraints=constraints,
        standard_refs=standard_refs,
        scenario={str(key): value for key, value in scenario.items()},
        keywords=keywords,
        confidence=confidence,
        valid=not errors,
        errors=errors,
        raw_output=raw_output,
    )


def _string_list(value: Any, field_name: str, errors: list[str]) -> list[str]:
    if not isinstance(value, list):
        errors.append(f"{field_name}必须是列表")
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def validate_semantic_plan(data: dict[str, Any]) -> list[str]:
    """Validate the whole-request plan without repairing missing control claims."""
    errors = []
    for key in ('prohibitions', 'clarifications', 'retrieval_terms'):
        value = data.get(key, [])
        if not isinstance(value, list) or (key in ('clarifications', 'retrieval_terms') and any(not isinstance(q, str) for q in value)):
            errors.append(key + '格式无效')
        elif key == 'prohibitions' and any(not isinstance(row, dict) or any(not isinstance(row.get(k), str)
                for k in ('device_id', 'action', 'target_text', 'source_text'))
                or any(not isinstance(row.get(k, ''), str) for k in ('owner_id', 'clarification')) for row in value):
            errors.append('prohibitions缺少设备、动作和原文依据')
    facts = data.get('context_facts', [])
    if (not isinstance(facts, list) or len(facts) > 16 or any(
            not isinstance(row, dict) or any(not isinstance(row.get(key), str) or not row[key].strip()
                for key in ('device_id', 'parameter', 'source_text'))
            or type(row.get('value')) not in (str, int, float, bool)
            or row.get('usage') not in ('current', 'reference')
            or any(not isinstance(row.get(key, ''), str) for key in ('value_text', 'unit_text'))
            or not isinstance(row.get('unit', ''), str) for row in facts)):
        errors.append('context_facts须为含设备、参数、原文、标量值、单位及current/reference用途的最多16项列表')
    if data.get('scenario', {}).get('context_kind', 'none') not in ('none', 'background', 'precondition', 'uncertain'):
        errors.append('context_kind未正确区分背景与执行前提')
    analytical = data.get('analysis_facts', [])
    if (not isinstance(analytical, list) or len(analytical)>16 or any(
            not isinstance(row, dict) or any(not isinstance(row.get(k),str) or not row[k].strip() for k in ('parameter','source_text'))
            or not isinstance(row.get('device_id',''),str) or type(row.get('value')) not in (str,int,float,bool)
            or row.get('usage') not in ('current','reference')
            or any(not isinstance(row.get(k,''),str) for k in ('unit','value_text','unit_text','subject','operator'))
            for row in analytical)):
        errors.append('analysis_facts须保留原文、参数、标量值、单位和用途；设备编号可空')
    if 'request_controls' in data:
        controls = data['request_controls']
        if (not isinstance(controls, dict) or type(controls.get('analysis_only')) is not bool
                or not isinstance(controls.get('source_text'), str)
                or controls.get('analysis_only') and not controls.get('source_text', '').strip()):
            errors.append('request_controls须包含布尔analysis_only和对应原文source_text')
    for name in ('operations', 'queries'):
        rows = data.get(name)
        if not isinstance(rows, list) or len(rows) > 16:
            errors.append(f'{name}须为最多16项的列表')
            continue
        for index, row in enumerate(rows):
            prefix = f'{name}[{index}]'
            if not isinstance(row, dict):
                errors.append(f'{prefix}须为对象')
                continue
            strings = ('device_id', 'target_text', 'owner_id', 'source_text', 'clarification')
            strings += ('action',) if name == 'operations' else ('query_kind',)
            if any(not isinstance(row.get(key), str) for key in strings):
                errors.append(f'{prefix}缺少文本字段')
            if name == 'queries' and row.get('query_kind') not in ('device_status', 'device_capability', 'device_readiness', 'standard_query', 'assessment', 'other'):
                errors.append(f'{prefix}查询类型无效')
            if name == 'operations' and 'instruction_basis' in row and row['instruction_basis'] not in ('direct','clauses'):
                errors.append(f'{prefix}操作依据类型无效')
            if name == 'queries' and row.get('query_kind') == 'device_readiness':
                if not isinstance(row.get('requested_action'), str) or not row['requested_action'].strip():
                    errors.append(f'{prefix}缺少待判断的requested_action')
            for evidence_key, required in [('parameter_evidence', ('parameter','value_text','unit_text','source_text')),
                                            ('condition_evidence', ('expression','source_text','kind'))]:
                evidence = row.get(evidence_key, [])
                if not isinstance(evidence, list) or any(not isinstance(e, dict) or any(
                        not isinstance(e.get(k), str) for k in required) for e in evidence):
                    errors.append(prefix + '.' + evidence_key + '格式无效')
            if 'requested_fields' in row and (not isinstance(row['requested_fields'], list)
                    or any(not isinstance(k, str) for k in row['requested_fields'])):
                errors.append(prefix + '.requested_fields格式无效')
            if name == 'operations':
                if not isinstance(row.get('parameters'), dict) or type(row.get('negated')) is not bool:
                    errors.append(f'{prefix}缺少动作参数或否定标记')
                if (not isinstance(row.get('conditions'), list)
                        or any(not isinstance(value, str) for value in row.get('conditions', []))):
                    errors.append(f'{prefix}缺少条件列表')
                if 'order_evidence' in row and not isinstance(row['order_evidence'], str):
                    errors.append(f'{prefix}.order_evidence格式无效')
                if 'order' not in row or row['order'] is not None and type(row['order']) not in (str, int):
                    errors.append(f'{prefix}缺少顺序标记')
    return errors


def _dict_list(value: Any, field_name: str, errors: list[str]) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        errors.append(f"{field_name}必须是列表")
        return []
    result: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            errors.append(f"{field_name}[{index}]必须是对象")
            continue
        result.append({str(key): val for key, val in item.items()})
    return result


class QwenTextDecomposer:
    """本地Qwen-7B-Chat分解器；首次调用时才加载模型。"""

    def __init__(self, config: QwenDecompositionConfig | None = None) -> None:
        self.config = config or QwenDecompositionConfig()
        self._tokenizer: Any | None = None
        self._model: Any | None = None

    def load(self) -> None:
        model_path = self.config.model_path.resolve()
        if not (model_path / "config.json").is_file():
            raise FileNotFoundError(f"Qwen模型目录无效，缺少config.json: {model_path}")
        model_path_text = str(model_path)

        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer, GenerationConfig

        use_cuda = torch.cuda.is_available()
        dtype = torch.float16 if use_cuda else torch.float32
        self._tokenizer = AutoTokenizer.from_pretrained(
            model_path_text,
            trust_remote_code=self.config.trust_remote_code,
            local_files_only=self.config.local_files_only,
        )
        self._model = AutoModelForCausalLM.from_pretrained(
            model_path_text,
            trust_remote_code=self.config.trust_remote_code,
            local_files_only=self.config.local_files_only,
            torch_dtype=dtype,
            low_cpu_mem_usage=True,
        ).eval()
        if self.config.adapter_path is not None:
            adapter_path = self.config.adapter_path.resolve()
            if not (adapter_path / "adapter_config.json").is_file():
                raise FileNotFoundError(f"Qwen微调适配器目录无效，缺少adapter_config.json: {adapter_path}")
            try:
                from peft import PeftModel
            except ImportError as exc:
                raise RuntimeError("加载Qwen LoRA微调适配器需要安装peft") from exc
            self._model = PeftModel.from_pretrained(
                self._model,
                str(adapter_path),
                local_files_only=self.config.local_files_only,
            ).eval()
        # Qwen-7B-Chat 的旧版自定义模型与 Transformers 4.32/新版
        # Accelerate 的 device_map="auto" 组合会遗漏 lm_head.weight，触发
        # KeyError。显式迁移可保留本地加载能力并避免自动映射错误。
        if use_cuda:
            self._model = self._model.to("cuda")

        generation = GenerationConfig.from_pretrained(
            model_path_text,
            trust_remote_code=self.config.trust_remote_code,
            local_files_only=self.config.local_files_only,
        )
        generation.temperature = self.config.temperature
        generation.do_sample = self.config.do_sample
        generation.max_new_tokens = self.config.max_new_tokens
        generation.repetition_penalty = self.config.repetition_penalty
        self._model.generation_config = generation

    def decompose(self, request: LLMDecompositionInput) -> LLMDecompositionOutput:
        query_text = request.query_text.strip()
        if not query_text:
            return LLMDecompositionOutput(
                intent="search",
                valid=False,
                errors=["query_text不能为空"],
            )

        try:
            if self._model is None or self._tokenizer is None:
                self.load()
            prompt = self._build_prompt(request)
            raw_output = self._generate(prompt)
            parsed = extract_json_object(raw_output)
            return validate_decomposition(parsed, raw_output=raw_output)
        except Exception as exc:
            return LLMDecompositionOutput(
                intent="search",
                valid=False,
                errors=[f"大模型分解失败: {exc}"],
            )

    @staticmethod
    def _build_prompt(request: LLMDecompositionInput) -> str:
        context = json.dumps(request.conversation_context[-4:], ensure_ascii=False)
        return (
            f"场景提示：{request.scenario_hint or '无'}\n"
            f"最近上下文：{context}\n"
            f"用户问题：{request.query_text}\n"
            "请输出JSON："
        )

    def _generate(self, prompt: str, system_prompt: str = SYSTEM_PROMPT) -> str:
        if hasattr(self._model, "chat"):
            response, _ = self._model.chat(
                self._tokenizer,
                prompt,
                history=None,
                system=system_prompt,
                generation_config=self._model.generation_config,
            )
            return str(response)

        import torch

        full_prompt = f"{system_prompt}\n{prompt}"
        inputs = self._tokenizer(full_prompt, return_tensors="pt").to(self._model.device)
        with torch.no_grad():
            outputs = self._model.generate(**inputs, generation_config=self._model.generation_config)
        generated = outputs[0][inputs["input_ids"].shape[1]:]
        return self._tokenizer.decode(generated, skip_special_tokens=True)
