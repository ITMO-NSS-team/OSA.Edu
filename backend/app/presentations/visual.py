from __future__ import annotations

from collections import Counter
import hashlib
import json

from pydantic import ValidationError

from .evidence import image_context, validate_evidence
from .models import VisualObservation, VisualReviewBatch
from .numeric import audit_numeric_table


def partial_visual_batch(value):
    """Keep strictly parsed rows from a structured envelope with local schema errors."""
    if not isinstance(value, dict) or not isinstance(value.get('observations'), list):
        return None
    rows = list(value['observations'])
    flat = {key: item for key, item in value.items() if key != 'observations'}
    if {'slideNumber', 'relation', 'explanation'} <= flat.keys() <= VisualObservation.model_fields.keys():
        rows.append(flat)
    received, valid = Counter(), []
    for row in rows:
        number = row.get('slideNumber') if isinstance(row, dict) else None
        if type(number) is not int:
            continue
        received[number] += 1
        try:
            valid.append(VisualObservation.model_validate(row))
        except ValidationError:
            continue
    batch = VisualReviewBatch.model_construct(observations=valid)
    batch._received = dict(received)
    return batch


def source_images(snapshot, numbers):
    contexts = {s['number']: image_context(s) for s in snapshot['slides'] if s['number'] in numbers}
    return {number: (contexts.get(number) or {}).get('imageId') for number in numbers}


def analysis_version(model, rule, system, instruction):
    contract = json.dumps([model, rule, system, instruction, 1], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(contract.encode()).hexdigest()


def observation(item, snapshot):
    number = item.slideNumber
    # A note carrying evidence for another slide has an ambiguous binding.
    if any(ref.slideNumber != number for table in item.numericTables for ref in table.evidence):
        return None, [], 'cross_slide_table_evidence'
    evidence, errors = validate_evidence(item.evidence, snapshot, {number}, from_model=True)
    if errors or (item.relation in {'supports', 'contradicts'} and not evidence):
        return None, [], 'invalid_evidence'
    value = item.model_dump()
    value['evidence'], value['numericTables'] = evidence, []
    audits = []
    for table in item.numericTables:
        table_evidence, table_errors = validate_evidence(table.evidence, snapshot, {number}, from_model=True)
        audit = audit_numeric_table(table)
        if audit and table_evidence and not table_errors:
            audit['evidence'] = table_evidence
            audits.append(audit)
            value['numericTables'].append({**table.model_dump(), 'evidence': table_evidence})
    return value, audits, None


def collect_batch(scan, snapshot, image_ids, numbers, failed_request):
    by_slide = {item.slideNumber: item for item in scan.observations} if scan else {}
    received = (
        scan._received if scan is not None and scan._received is not None
        else Counter(item.slideNumber for item in scan.observations) if scan is not None else {}
    )
    outcomes, notes, audits = [], {}, []
    for number in numbers:
        count = received.get(number, 0)
        row = {'slideNumber': number, 'imageId': image_ids[number], 'received': count}
        if count == 0:
            row.update(outcome='missing', reason=failed_request or 'missing_observation')
        elif not image_ids[number]:
            row.update(outcome='invalid', reason='missing_image_identity')
        elif count != 1:
            row.update(outcome='invalid', reason='duplicate_observation')
        elif number not in by_slide:
            row.update(outcome='invalid', reason='schema_validation')
        else:
            note, numeric_audits, error = observation(by_slide[number], snapshot)
            if note:
                notes[number] = note
                audits.extend(numeric_audits)
                row.update(outcome=note['relation'])
            else:
                row.update(outcome='invalid', reason=error)
        outcomes.append(row)
    return notes, audits, outcomes, sorted(set(received) - set(numbers))


def reuse_analysis(prior, identity, image_ids):
    if not prior or not prior.get('imageCoverageComplete') or not all(image_ids.values()):
        return None
    audit = prior.get('visualAnalysis') or {}
    if not audit.get('complete') or any(audit.get(key) != value for key, value in identity.items()):
        return None
    rows = [*audit['reused'], *(row for batch in audit['batches'] for row in batch['slides'])]
    accepted = {row['slideNumber']: row for row in rows if row['outcome'] not in {'missing', 'invalid'}}
    notes = prior.get('imageNotes', [])
    if set(image_ids) != {note['slideNumber'] for note in notes}:
        return None
    if {number: row['imageId'] for number, row in accepted.items()} != image_ids:
        return None
    for note in notes:
        number = note['slideNumber']
        refs = [*note['evidence'], *(ref for table in note['numericTables'] for ref in table['evidence'])]
        if note['relation'] != accepted[number]['outcome'] or any(
                ref['slideNumber'] != number
                or ref['source'] == 'image' and ref.get('imageId') != image_ids[number] for ref in refs):
            return None
    return [accepted[number] for number in image_ids]
