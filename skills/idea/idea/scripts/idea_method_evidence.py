"""Immutable method document evidence: frozen stage documents with hashes and hand-off text.

Pure bytes in/bytes out, mirroring idea_handoff_evidence. Publication, path
checks and workspace reads belong in Store/Service. A record freezes every
required document of every stage byte for byte, with one bundle hash.
"""
import copy
import hashlib
import json
import os
import re

from idea_domain import MAX_INPUT, METHOD_STAGES, IdeaError, check_id, integer, require, text

MAX_METHOD_EVIDENCE_BYTES = 8 * MAX_INPUT
METHOD_RECORD_VERSION = 1
RECORD_KEYS = frozenset(('version', 'idea_id', 'revision', 'stages', 'documents',
                         'actor', 'recorded_at', 'bundle_sha256'))
STAGE_KEYS = frozenset(('scope', 'position', 'title', 'method', 'skill', 'subdir'))
DOCUMENT_KEYS = frozenset(('stage', 'scope', 'position', 'method', 'path', 'sha256', 'text'))
_HEADING = re.compile(r'^ {0,3}(#{1,6})[ \t]+(.*)$')
_STORY = re.compile(r'Story[ \t]+([0-9]+)[ \t]*:[ \t]*(\S.*)')
_BINDINGS = {
    'bmad': ('stories.md',
             'The stories in {path} are the checkpoints of this scope, one story per checkpoint.',
             'The stories in {path} are the checkpoints of item {n} only, one story per checkpoint.'),
    'appetite-led': ('budget.md',
                     'The cap and cut list in {path} bound this scope.',
                     'The cap and cut list in {path} bound item {n} only.'),
    'experiment-led': ('experiment.md',
                       'The stop rule in {path} ends this scope.',
                       'The stop rule in {path} ends item {n} only.'),
}
_ITEM_SCOPE_NOTE = ("An item's documents bind that item's own checkpoints only; "
                    "they never gate or reorder the rest of the idea.")


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode('utf-8')


def _fence_open(stripped):
    if len(stripped) >= 3 and stripped[0] in ('`', '~'):
        char, run = stripped[0], 0
        for mark in stripped:
            if mark != char:
                break
            run += 1
        if run >= 3:
            return char, run, stripped[run:]
    return None


def _mask(value):
    """True per line when the line sits inside a fenced code block; fence lines count as inside."""
    mask, char, length = [], None, 0
    for line in value.split('\n'):
        parsed = _fence_open(line.strip())
        if char is None:
            if parsed is not None:
                char, length = parsed[0], parsed[1]
            mask.append(parsed is not None)
        else:
            mask.append(True)
            if parsed is not None and parsed[0] == char and parsed[1] >= length and not parsed[2].strip():
                char, length = None, 0
    return mask


def _headings(value):
    """(line index, level, title) for each ATX heading outside fenced code."""
    lines, mask, found = value.split('\n'), _mask(value), []
    for index, line in enumerate(lines):
        if not mask[index]:
            match = _HEADING.match(line)
            if match is not None:
                found.append((index, len(match.group(1)), match.group(2).strip()))
    return found


def _section_end(heads, position, level, count):
    for other in heads:
        if other[0] > position and other[1] <= level:
            return other[0]
    return count


def _acceptance(line):
    stripped = line.strip()
    return stripped.startswith('Acceptance:') and bool(stripped[len('Acceptance:'):].strip())


def _check_sections(index, name, value, required):
    lines, mask, heads = value.split('\n'), _mask(value), _headings(value)
    gaps = []
    for section in required:
        at = [head for head in heads if head[2].casefold() == section.casefold()]
        if not at:
            gaps.append(dict(stage=index, doc=name, reason='section_missing', section=section))
            continue
        end = _section_end(heads, at[0][0], at[0][1], len(lines))
        body = [lines[pos] for pos in range(at[0][0]+1, end) if not mask[pos]]
        if not any(line.strip() for line in body):
            gaps.append(dict(stage=index, doc=name, reason='section_empty', section=section))
    return gaps


def _check_stories(index, name, value):
    lines, mask, heads = value.split('\n'), _mask(value), _headings(value)
    stories = [head for head in heads if _STORY.match(head[2]) is not None]
    if not stories:
        return [dict(stage=index, doc=name, reason='no_story')]
    gaps = []
    for position, level, title in stories:
        end = _section_end(heads, position, level, len(lines))
        if not any(_acceptance(lines[pos]) for pos in range(position+1, end) if not mask[pos]):
            gaps.append(dict(stage=index, doc=name, reason='story_without_acceptance', section=title))
    return gaps


def check_documents(stages, read):
    """Gaps per stage and document; an empty list means the bundle is complete.

    read(stage_index, relative_name) returns the file bytes or None when missing.
    """
    require(type(stages) is list, 'Method stages must be a list')
    require(callable(read), 'Method reader must be callable')
    gaps = []
    for index, stage in enumerate(stages):
        require(type(stage) is dict and type(stage.get('method')) is str
                and stage.get('method') in METHOD_STAGES, 'Unknown method stage')
        for name, required in METHOD_STAGES[stage['method']]['docs']:
            raw = read(index, name)
            require(raw is None or type(raw) is bytes, 'Method reader must return bytes or None')
            if raw is None:
                gaps.append(dict(stage=index, doc=name, reason='missing'))
            elif not raw.strip():
                gaps.append(dict(stage=index, doc=name, reason='empty'))
            else:
                try:
                    value = raw.decode('utf-8')
                except UnicodeError:
                    gaps.append(dict(stage=index, doc=name, reason='not_utf8'))
                    continue
                if required == ('story-sections',):
                    gaps.extend(_check_stories(index, name, value))
                elif required:
                    gaps.extend(_check_sections(index, name, value, required))
    return gaps


def _checked_stages(stages):
    require(type(stages) is list, 'Method stages must be a list')
    checked = []
    for stage in stages:
        require(type(stage) is dict and set(stage) == set(STAGE_KEYS), 'Unexpected method stage fields')
        require(stage['scope'] in ('idea', 'item'), 'Unknown method scope')
        require(type(stage['method']) is str and stage['method'] in METHOD_STAGES, 'Unknown method stage')
        require(stage['skill'] == METHOD_STAGES[stage['method']]['skill'], 'Method stage skill differs')
        if stage['scope'] == 'idea':
            require(stage['position'] is None and stage['title'] is None and stage['subdir'] == '',
                    'Overall method stage shape')
        else:
            require(type(stage['position']) is int and stage['position'] >= 1
                    and stage['subdir'] == 'item-'+str(stage['position']), 'Item method stage shape')
            require(stage['title'] is None or type(stage['title']) is str, 'Item method stage title')
        checked.append(copy.deepcopy(stage))
    return checked


def _bundle(entries):
    return hashlib.sha256(json.dumps([entry['sha256'] for entry in entries],
                                     separators=(',', ':')).encode('utf-8')).hexdigest()


def build_record(idea_id, revision, stages, documents, actor, timestamp):
    """Freeze stage documents byte for byte; documents is [{stage_index, relative, raw}]."""
    check_id(idea_id)
    integer(revision, 'method revision', 1)
    text(actor, 'method actor', 200)
    text(timestamp, 'method timestamp', 200)
    checked = _checked_stages(stages)
    require(type(documents) is list, 'Method documents must be a list')
    entries, seen = [], set()
    for entry in documents:
        require(type(entry) is dict and set(entry) == {'stage_index', 'relative', 'raw'},
                'Unexpected method document entry fields')
        index = entry['stage_index']
        require(type(index) is int and 0 <= index < len(checked), 'Method document stage is out of range')
        relative = entry['relative']
        names = [name for name, _ in METHOD_STAGES[checked[index]['method']]['docs']]
        require(type(relative) is str and relative in names, 'Unknown method document name')
        require((index, relative) not in seen, 'Duplicate method document')
        seen.add((index, relative))
        raw = entry['raw']
        require(type(raw) is bytes, 'Method document must be bytes')
        try:
            value = raw.decode('utf-8')
        except UnicodeError as exc:
            raise IdeaError('method_docs_incomplete', 'Method document is not valid UTF-8',
                            stage=index, doc=relative, reason='not_utf8') from exc
        subdir = checked[index]['subdir']
        entries.append(dict(stage=index, scope=checked[index]['scope'], position=checked[index]['position'],
                            method=checked[index]['method'], path=(subdir+'/' if subdir else '')+relative,
                            sha256=hashlib.sha256(raw).hexdigest(), text=value))
    total = sum(len(entry['raw']) for entry in documents)
    require(total <= MAX_METHOD_EVIDENCE_BYTES, 'Method bundle exceeds byte limit', 'method_capacity')
    return validate_record(dict(version=METHOD_RECORD_VERSION, idea_id=idea_id, revision=revision,
                                stages=checked, documents=entries, actor=actor, recorded_at=timestamp,
                                bundle_sha256=_bundle(entries)))


def validate_record(record):
    require(type(record) is dict and set(record) == set(RECORD_KEYS), 'Unexpected method record fields')
    require(record['version'] == METHOD_RECORD_VERSION, 'Unsupported method record version')
    check_id(record['idea_id'])
    integer(record['revision'], 'method revision', 1)
    text(record['actor'], 'method actor', 200)
    text(record['recorded_at'], 'method timestamp', 200)
    stages = _checked_stages(record['stages'])
    require(type(record['documents']) is list, 'Method documents must be a list')
    seen, entries = set(), []
    for entry in record['documents']:
        require(type(entry) is dict and set(entry) == set(DOCUMENT_KEYS), 'Unexpected method document fields')
        require(type(entry['stage']) is int and 0 <= entry['stage'] < len(stages),
                'Method document stage is out of range')
        stage = stages[entry['stage']]
        require(entry['scope'] == stage['scope'] and entry['position'] == stage['position']
                and entry['method'] == stage['method'], 'Method document differs from its stage', 'corrupt_store')
        names = [name for name, _ in METHOD_STAGES[stage['method']]['docs']]
        require(entry['path'] in [((stage['subdir']+'/') if stage['subdir'] else '')+name for name in names],
                'Unknown method document path', 'corrupt_store')
        require(type(entry['text']) is str, 'Method document text must be a string')
        require(entry['sha256'] == hashlib.sha256(entry['text'].encode('utf-8')).hexdigest(),
                'Method document hash differs', 'corrupt_store')
        require((entry['stage'], entry['path']) not in seen, 'Duplicate method document')
        seen.add((entry['stage'], entry['path']))
        entries.append(copy.deepcopy(entry))
    require(record['bundle_sha256'] == _bundle(entries), 'Method bundle hash differs', 'corrupt_store')
    return copy.deepcopy(record)


def _escape(character):
    point = ord(character)
    return 0x7f <= point <= 0x9f or point in (0x2028, 0x2029, 0xfffe, 0xffff)


def _literal(value, indent=None):
    literal = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=indent,
                         separators=(',', ':') if indent is None else None, allow_nan=False)
    return ''.join('\\u'+format(ord(c), '04x') if _escape(c) else c for c in literal)


def _body(record):
    literal = ''.join('    '+line+'\n' for line in _literal(record, 2).split('\n'))
    return '# Immutable method record\n\nDo not edit this evidence.\n\n## Recorded method documents\n\n'+literal


def encode_record(record):
    from idea_markdown import encode_document
    checked = validate_record(record)
    if any(_escape(c) for c in _canonical(checked).decode('utf-8')):
        raw = ('---\n'+_literal(checked)+'\n---\n'+_body(checked)).encode('utf-8')
    else:
        raw = encode_document(checked, _body(checked))
    require(len(raw) <= MAX_METHOD_EVIDENCE_BYTES, 'Method record exceeds byte limit', 'method_capacity')
    return raw


def decode_record(raw):
    from idea_markdown import parse_document
    require(type(raw) is bytes and len(raw) <= MAX_METHOD_EVIDENCE_BYTES,
            'Invalid method record bytes', 'corrupt_store')
    try:
        document = parse_document(raw)
    except IdeaError as exc:
        raise IdeaError('corrupt_store', 'Method record bytes are not a readable document') from exc
    checked = validate_record(document.metadata)
    require(not document.has_comments and document.body == _body(checked)
            and raw == encode_record(checked), 'Method bytes/body are not canonical', 'corrupt_store')
    return checked


def record_link(raw):
    """Detached reference: both ids are the frozen bytes' own hash, as handoff links do."""
    decode_record(raw)
    sha = hashlib.sha256(raw).hexdigest()
    return dict(record_id=sha, sha256=sha)


def _scope_text(stage):
    if stage['scope'] == 'idea':
        return 'the whole idea'
    title = stage['title']
    shown = ' '.join(title.split()) if type(title) is str and title.strip() else str(stage['position'])
    return 'item '+str(stage['position'])+': '+shown


def handoff_text(record, trace, packet_path, docs_root):
    """The /glitch-plan and $glitch-plan inputs naming every frozen document and its binding rule."""
    checked = validate_record(record)
    require(type(trace) is str and bool(trace.strip()), 'Method trace must be nonempty text')
    require(type(packet_path) is str and bool(packet_path.strip()), 'Method packet path must be nonempty text')
    require(type(docs_root) is str and bool(docs_root.strip()), 'Method documents folder must be nonempty text')
    require(os.path.isabs(docs_root), 'Method documents folder must be absolute')
    lines, bindings = [], []
    has_item = False
    for number, stage in enumerate(checked['stages'], 1):
        folder = os.path.join(docs_root, stage['subdir']) if stage['subdir'] else docs_root
        lines.append('Stage '+str(number)+' ('+_scope_text(stage)+'): '
                     + ', '.join(os.path.join(folder, name) for name, _ in METHOD_STAGES[stage['method']]['docs']))
        doc, idea_sentence, item_sentence = _BINDINGS[stage['method']]
        doc_path = os.path.join(folder, doc)
        if stage['scope'] == 'idea':
            bindings.append(idea_sentence.format(path=doc_path))
        else:
            has_item = True
            bindings.append(item_sentence.format(path=doc_path, n=stage['position']))
    if has_item:
        bindings.append(_ITEM_SCOPE_NOTE)
    body = ('\n\n'+trace+'\n\nPlanning source: '+packet_path+'\n\nMethod documents:\n'
            + '\n'.join(lines)+'\n\n'+'\n'.join(bindings)+'\n')
    return dict(claude='/glitch-plan'+body, codex='$glitch-plan'+body)
