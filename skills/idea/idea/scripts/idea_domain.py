"""Validated local idea records. No I/O or model-generated decisions."""
import copy
from datetime import datetime, timezone
import hashlib
import json
import math
import re
import uuid

MAX_INPUT = 1024 * 1024
MAX_STATE = 64 * MAX_INPUT
MAX_NUMBER = 10**12
SHAPE_KEYS = {'outcome','scope','scope_reason','alternatives','method','method_reason','assumptions','next_slice','learning'}
# The one human label per method id (stored ids never change).
# adaptive-slices is retired: a saved idea still reads and shows it, it can no longer be chosen.
METHOD_LABELS = {'bounded-plan': 'Full Plan Up Front', 'bmad': 'BMAD (Roles and Stories)',
                 'appetite-led': 'Fixed Budget, Build what Fits', 'experiment-led': 'Experiment First',
                 'adaptive-slices': 'Vertical Slicing (Agile)'}
SELECTABLE_METHODS = ('bounded-plan', 'bmad', 'appetite-led', 'experiment-led')
RETIRED_METHODS = ('adaptive-slices',)
# The one source for each selectable method's contract: its label and its two owner-approved lines.
# references/methods.md and the planning prompt's Method section must read exactly these words.
METHOD_CONTRACTS = {
    'bounded-plan': {'label': METHOD_LABELS['bounded-plan'],
                     'fixed_now': 'Clear scope and acceptance criteria',
                     'earns_next': 'Verification of the bounded change'},
    'bmad': {'label': METHOD_LABELS['bmad'],
             'fixed_now': 'A written brief, requirements and architecture before any building',
             'earns_next': 'Each story is built and checked against those documents'},
    'appetite-led': {'label': METHOD_LABELS['appetite-led'],
                     'fixed_now': "Operator's investment cap and outcome boundaries",
                     'earns_next': 'Completed bet or explicit stop/reshape'},
    'experiment-led': {'label': METHOD_LABELS['experiment-led'],
                       'fixed_now': 'A question, evidence criterion and bounded experiment',
                       'earns_next': 'Evidence supports proceeding, changing or stopping'},
}
METHOD_STAGES = {
    'bmad': {'skill': 'idea-bmad', 'docs': (
        ('brief.md', ()), ('prd.md', ()), ('architecture.md', ()), ('stories.md', ('story-sections',)))},
    'appetite-led': {'skill': 'idea-fixed-budget', 'docs': (('budget.md', ('Cap', 'Cut list', 'Stop rule')),)},
    'experiment-led': {'skill': 'idea-experiment', 'docs': (('experiment.md', ('Hypothesis', 'Measure', 'Stop rule')),)},
}
METHOD_DOCS_DIR = ('docs', 'ideas')
ASSESS_KEYS = {'method','version','inputs','basis','assumptions','confidence','provenance'}


def method_stage_plan(method_fields, exploration_fields):
    """Ordered method stages: the overall method first, then each sketched item with its own method.

    Each stage is {'scope', 'position', 'title', 'method', 'skill', 'subdir'}; scope is 'idea'
    with no position for the overall method and 'item' with the 1-based sketch position otherwise.
    None, 'bounded-plan', retired methods and unknown ids give no stage.
    """
    stages = []
    overall = method_fields.get('selection') if type(method_fields) is dict else None
    if type(overall) is str and overall in METHOD_STAGES:
        stages.append(dict(scope='idea', position=None, title=None, method=overall,
                           skill=METHOD_STAGES[overall]['skill'], subdir=''))
    sketch = exploration_fields.get('sketch') if type(exploration_fields) is dict else None
    for position, item in enumerate(sketch or [], 1):
        inner = item.get('method') if type(item) is dict else None
        if type(inner) is str and inner in METHOD_STAGES:
            title = item.get('title')
            stages.append(dict(scope='item', position=position, title=title if type(title) is str else None,
                               method=inner, skill=METHOD_STAGES[inner]['skill'], subdir='item-'+str(position)))
    return stages


class IdeaError(Exception):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code, self.details = code, details


def require(condition, message, code='invalid_input'):
    if not condition:
        raise IdeaError(code, message)


def now():
    return datetime.now(timezone.utc).isoformat()


def identity(prefix):
    return prefix + '_' + uuid.uuid4().hex


def check_id(value, prefix='idea'):
    require(isinstance(value,str) and re.fullmatch(prefix+r'_[0-9a-f]{32}',value), 'Invalid '+prefix+' ID')


def text(value, name, limit=65536):
    require(isinstance(value,str) and bool(value.strip()) and len(value)<=limit, name+' must be nonempty text within '+str(limit)+' characters')
    require(not any(0xD800 <= ord(c) <= 0xDFFF for c in value), name+' contains invalid Unicode')
    return value


def integer(value, name, low=0, high=MAX_NUMBER):
    require(type(value) is int and low<=value<=high, name+' must be an integer from '+str(low)+' to '+str(high))
    return value


def number(value, name, low=0, high=MAX_NUMBER):
    require(type(value) in (int,float) and low<=value<=high and math.isfinite(value), name+' must be a finite number from '+str(low)+' to '+str(high))
    return value


def strings(values,name):
    require(isinstance(values,list) and len(values)<=1000,name+' must be a list of at most 1000 strings')
    for value in values:
        text(value,name)


def exact(value, keys, name):
    require(isinstance(value,dict) and set(value)==keys,name+' must have exactly these keys: '+', '.join(sorted(keys)))


def shape(value):
    exact(value,SHAPE_KEYS,'shape')
    for key in ('outcome','scope_reason','method_reason','next_slice'):
        if value[key] is not None:
            text(value[key],key)
    require(value['scope'] in (None,'small-change','capability','project','epic'),'Invalid scope')
    require(value['method'] is None or value['method'] in SELECTABLE_METHODS + RETIRED_METHODS,'Invalid method')
    require(isinstance(value['alternatives'],list) and len(value['alternatives'])<=1000,'alternatives must be a list')
    for alternative in value['alternatives']:
        exact(alternative,{'route','reason'},'alternative')
        text(alternative['route'],'route')
        text(alternative['reason'],'reason')
    strings(value['assumptions'],'assumptions')
    strings(value['learning'],'learning')
    return copy.deepcopy(value)


def assessment(value):
    exact(value,ASSESS_KEYS,'assessment')
    text(value['version'],'version',100)
    require(value['method'] in ('wsjf','rice','kano'),'Invalid assessment method')
    for key in ('basis','provenance'):
        item=value[key]
        if isinstance(item,dict):
            require(bool(item) and len(item)<=100,key+' must be nonempty')
            for k,v in item.items():
                text(k,key+' key',100)
                text(v,key+' value')
        else:
            text(item,key)
    strings(value['assumptions'],'assumptions')
    require(value['confidence'] in ('low','medium','high'),'confidence must be low, medium or high')
    inputs=value['inputs']
    method=value['method']
    if method=='kano':
        exact(inputs,{'category','hypothesis'},'Kano inputs')
        require(inputs['category'] in ('must-be','performance','delighter','indifferent','reverse','questionable'),'Invalid Kano category')
        require(type(inputs['hypothesis']) is bool,'Kano hypothesis must be a boolean')
        score=None
    else:
        keys={'value','time_criticality','enablement','effort'} if method=='wsjf' else {'reach','impact','confidence','effort'}
        exact(inputs,keys,method+' inputs')
        for key,value_in in inputs.items():
            if value_in is not None:
                number(value_in,key,high=1 if key=='confidence' else MAX_NUMBER)
                require(key!='effort' or value_in>0,'effort must be greater than zero')
        score=None
        if all(v is not None for v in inputs.values()):
            score=((inputs['value']+inputs['time_criticality']+inputs['enablement'])/inputs['effort'] if method=='wsjf' else inputs['reach']*inputs['impact']*inputs['confidence']/inputs['effort'])
            require(math.isfinite(score),'Assessment arithmetic overflow')
    return dict(copy.deepcopy(value),score=score)


def ready(idea, complete_shape=False):
    require(idea['ratings'] is not None and bool(idea['assessments']),'Operator ratings and a brain assessment are required','not_ready')
    if complete_shape:
        shaped=idea['shape']
        require(shaped is not None and all(shaped[k] for k in ('outcome','scope','scope_reason','alternatives','method','method_reason','next_slice')),'Complete shaping before planning','not_ready')


def snapshot(idea, actor, action):
    return dict(revision=idea['revision'],shape=copy.deepcopy(idea['shape']),ratings=copy.deepcopy(idea['ratings']),assessments=copy.deepcopy(idea['assessments']),actor=actor,action=action,timestamp=now())


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(value):
    return (json.dumps(value,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)+'\n').encode('utf-8')


def decode(raw):
    def pairs(items):
        result={}
        for key,value in items:
            require(key not in result,'Duplicate JSON key: '+key)
            result[key]=value
        return result
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=pairs, parse_constant=lambda x: (_ for _ in ()).throw(IdeaError('invalid_input','Nonfinite JSON number: '+x)))
    except (ValueError,UnicodeError,RecursionError) as exc:
        raise IdeaError('invalid_input','Invalid UTF-8 JSON: '+str(exc)) from exc


def receipt(value,idea_id,plan_id):
    require(isinstance(value,dict),'Execution receipt must be an object')
    require({'idea_id','plan_id','attempt_id','status','evidence'}<=set(value),'Receipt requires idea_id, plan_id, attempt_id, status, evidence')
    require(value['idea_id']==idea_id and value['plan_id']==plan_id,'Receipt idea/plan IDs do not match','link_mismatch')
    require(isinstance(value['attempt_id'],str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}',value['attempt_id']),'Invalid attempt_id')
    require(value['status'] in ('succeeded','failed','blocked'),'Invalid execution status')
    strings(value['evidence'],'evidence')
    require(bool(value['evidence']),'Execution evidence must not be empty')
    return value


# Lifecycle beyond the stored idea record: a moved idea lives in a workspace, a delivered one is finished.
LIFECYCLES = ('active', 'moved', 'delivered')
# The delivered pointer's own reference limit (one line of text).
DELIVER_REF_MAX = 500


def delivery_ref(value):
    """A delivery reference is one line of visible text; refuse anything else before it is written."""
    require(type(value) is str and 1 <= len(value) <= DELIVER_REF_MAX and bool(value.strip()),
            'Delivery reference must be 1 to '+str(DELIVER_REF_MAX)+' characters')
    require(not any(0xD800 <= ord(c) <= 0xDFFF for c in value), 'Delivery reference contains invalid Unicode')
    require(not any(ord(c) < 32 or 127 <= ord(c) < 160 or c in '  ' for c in value),
            'Delivery reference must be one line without control characters')
    return value


def row_status(status, lifecycle):
    """The status a backlog row shows: moved or delivered override the stored status.

    The stored value (including the mid-wizard 'in-progress') stays unchanged on the wire.
    """
    require(lifecycle in LIFECYCLES, 'Unknown lifecycle')
    return status if lifecycle == 'active' else lifecycle


def lifecycle_view(info):
    """The fields every output adds beside an idea: lifecycle, home, delivered_ref."""
    delivery = info['delivery']
    return dict(lifecycle=info['lifecycle'], home=info['home'], delivered_ref=None if delivery is None else delivery['ref'])
