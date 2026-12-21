import sys
from pathlib import Path
import json
import pytest
from standard_knowledge_service_v2.application.measurement_input import engineering_reading
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from specialist_scores import pair,score
from verify_specialist_live import SOURCES,read,ask

def test_isolation_and_equivalent_inputs():
    for c in read(SOURCES[1])['cases']:
        from decimal import Decimal
        a,b=[engineering_reading(k,c[k]) for k in ('IEC61850','Modbus')]
        assert Decimal(a[0])==Decimal(b[0])==Decimal(c['expected']['value'])
        assert a[1]==b[1]==c['expected']['unit']
        assert ask(c,'Modbus')==ask({k:v for k,v in c.items() if k not in ('expected','IEC61850')},'Modbus')

def test_bad_divisor_and_bad_quality():
    with pytest.raises(ValueError):
        engineering_reading('Modbus',{'raw_integer':3,'divisor':0,'engineering_unit':'V'})
    with pytest.raises(ValueError):
        engineering_reading('IEC61850',{'quality':'invalid'})

def test_real_record_grading():
    root=Path(__file__).resolve().parents[2]/'审阅记录/两项专项/preflight'
    if not (root/'manifest.json').exists():
        pytest.skip('local API records only')
    for c in read(root/'manifest.json')['cases']:
        if c['id']=='H004':
            a,b=[score(c,read(root/(c['id']+k+'.json'))) for k in ('IEC61850','Modbus')]
            assert not a[1] and not b[1] and pair(a[0],b[0])=='一致'
            assert pair(None,b[0])=='无完整结果'
        if c['id']=='V007':
            assert 'operator' in score(c,read(root/'V007.json'))[1]


def test_all_frozen_scalar_boundaries_without_model_decision():
    """Local arithmetic check with known extraction, not a live model score."""
    from standard_knowledge_service_v2.application.measurement_check import assess
    for path in SOURCES:
        for case in read(path)['cases']:
            for side in ([''] if 'input' in case else ['IEC61850','Modbus']):
                expected = case['expected']
                quantity = case.get('quantity',expected.get('quantity'))
                value = case.get('input',{}).get('observed',expected.get('value'))
                unit = case.get('input',expected)['unit']
                fields = [quantity,value or '缺测',(unit or '缺单位') if value else '缺测',
                          '=',expected['threshold'],expected['unit'],'不符合']
                checked = assess('|'.join(fields), [case['source']], ask(case,side))
                assert checked['operator'] == expected['operator'],case['id']
                assert checked['decision'] == expected['decision'],case['id']


def test_ambiguous_bounds_and_strict_equality():
    from standard_knowledge_service_v2.application.measurement_check import assess
    question = '年泄漏率为1%，符合吗？'
    summary = '年泄漏率|1|%|=|1|%|符合'
    check = assess(summary,[dict(source_text='年泄漏率应小于1%')],question)
    assert (check['operator'],check['relation'],check['decision']) == ('<','=','不符合')
    with pytest.raises(ValueError):
        assess(summary,[dict(source_text='年泄漏率小于1%，年泄漏率不大于1%')],question)
    with pytest.raises(ValueError):
        assess(summary,[dict(source_text='年泄漏率应小于1%')],question.replace('1%','2%'))
