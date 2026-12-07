from __future__ import annotations

from ..instruction_engine.models import CandidateInstruction, SemanticTuple
from .validation_models import ValidationStatus


class ClauseInstructionValidator:
    def validate(self, semantic: SemanticTuple, instruction: CandidateInstruction) -> tuple[ValidationStatus, list[str]]:
        if not instruction.payload and instruction.precondition_status != "pass":
            return ValidationStatus(instruction.precondition_status), [instruction.explanation or "动作前置条件未通过，未生成控制载荷"]
        issues: list[str] = []
        requested = str(instruction.payload.get("requested_action", ""))
        if instruction.missing_fields:
            return ValidationStatus.UNCERTAIN, [f"缺少指令配置: {', '.join(instruction.missing_fields)}"]
        if requested != semantic.action:
            issues.append("协议候选动作与条款规则动作不一致")
        if not instruction.evidence:
            issues.append("候选指令缺少条款证据")
        # Only explicit target assignments, never protection thresholds or ranges.
        from ..application.action_parameters import PARAMETER_ALIASES
        targets=[row for row in semantic.constraints if row.get('parameter') in PARAMETER_ALIASES
                 and row.get('operator') in ('=','==') and not row.get('condition')
                 and row.get('role') not in ('precondition','compliance')]
        for row in targets:
            issues.extend(self._value_issues(row.get('value'),row.get('unit',''),instruction))
        return (ValidationStatus.FAIL if issues else ValidationStatus.PASS), issues

    @staticmethod
    def _value_issues(expected, unit, instruction, unit_definitions=None):
        from ..application.action_parameters import _convert
        payload=instruction.payload
        try:
            actual=payload['engineering_value']
            if type(expected) is bool:
                if type(actual) not in (bool,int) or actual!=expected:
                    return ['候选目标值与已复核操作不一致']
            elif _convert(actual,payload.get('unit',''),unit,unit_definitions)!=_convert(expected,unit,unit,unit_definitions):
                return ['候选目标值或单位与已复核操作不一致']
            if instruction.protocol=='IEC61850' and payload.get('ctlVal')!=actual:
                return ['IEC61850控制值与工程目标不一致']
        except (ValueError,TypeError,KeyError):
            return ['候选缺少有效工程目标或目标单位不兼容']
        return []

    def validate_operation(self, device_id, action, parameters, template, instruction):
        """Reference comes from the server's resolved operation and catalog."""
        issues=[]
        if instruction.target!=device_id: issues.append('候选设备与已复核操作不一致')
        if instruction.payload.get('requested_action')!=action: issues.append('候选动作与已复核操作不一致')
        parameter=template.get('parameter')
        if parameter and parameter not in parameters:
            issues.append('已复核操作缺少目标参数')
        else:
            expected=parameters[parameter] if parameter else template.get('value')
            issues.extend(self._value_issues(expected,template.get('unit',''),instruction,template.get('unit_definitions')))
        return (ValidationStatus.FAIL if issues else ValidationStatus.PASS),issues

