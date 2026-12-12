"""Author-only source choice under the producer's explicit identity assumption.

Raw captures retain strict graphs/source. No code is parsed, truncated or executed.
Missing/ambiguous definition certificates or identity-pruning refusals keep both views.
"""
from __future__ import annotations
import copy
import hashlib
import json
from typing import Any
from .csharp_source_view import _records, _certificate, _definition, _at_path, _model_source_record, _specialized_record

POLICY = (
    "For coverage=approximate_identity_ast_method or approximate_identity_ast_regions only, certificate-matched producer C# assumes captured type/aiStyle stays stable across opaque calls. "
    "Explicit identity mutation/address escape or unproved receiver binding blocks selection. "
    "Regional entry guards must be reached; enclosing flow is unknown. Strict alternatives remain in raw capture. "
    "Unchanged whole_method keeps original gates, even after hooks, with no identity-stability assumption. "
    "Neither view proves execution or full runtime behavior. Unmatched methods, lifecycle, calls/hooks and extraction failures keep their limits."
)

def _unique_methods(records: list) -> dict[tuple, tuple[int, dict]]:
    """An explicit definition cannot supply a missing token to another capture.

    Count even refused rows before checking permission. Two conflicting rows for
    one definition are ambiguous, not an invitation to choose the nicer one.
    """
    methods = {}
    for index, record in enumerate(records):
        cert = _certificate(record)
        if cert is None:
            continue
        key = cert
        if "metadataToken" in record:
            methods[cert] = None  # The shorter, legacy identity is ambiguous.
            key = _definition(record)
            if key is None:
                continue
        methods[key] = None if key in methods else (index, record)
    return {key: pair for key, pair in methods.items() if pair is not None}


def _pruning_allowed(record: dict) -> bool:
    # Old tokenless captures did not include these receipts. An explicit
    # refusal or malformed receipt must not be interpreted as their absence.
    current = "metadataToken" in record
    if current or "identityPruning" in record:
        receipt = record.get("identityPruning")
        if (not isinstance(receipt, dict) or set(receipt) != {"allowed", "refusal"}
                or receipt["allowed"] is not True or receipt["refusal"] is not None):
            return False
    if current or "receiverBinding" in record:
        if record.get("receiverBinding") != "captured_actor_source_binding":
            return False
    code = record.get("code")
    return (isinstance(code, str) and bool(code.strip())
            and (not current and "codeSha256" not in record
                 or hashlib.sha256(code.encode()).hexdigest() == record.get("codeSha256")))


def _same_actor(reference: dict, identity: Any) -> bool:
    predicates = reference.get("identityPredicates")
    return (isinstance(identity, dict) and isinstance(predicates, dict)
            and set(identity) == {"type", "aiStyle"}
            and all(type(identity.get(key)) is int and type(predicates.get("Projectile." + key)) is int
                    for key in ("type", "aiStyle"))
            and predicates == {"Projectile.type": identity["type"], "Projectile.aiStyle": identity["aiStyle"]})


def _projected_id(reference: dict, record: dict) -> str | None:
    """All producer-owned paths must point at the same emitted body."""
    identifier = None
    for path in record.get("graphPaths", []):
        if not isinstance(path, list) or not path:
            return None
        found = _at_path(reference, path)
        if found is None or not isinstance(found[2], dict):
            return None
        target = found[2].get("nativeCSharpSourceRef")
        if not isinstance(target, str) or identifier is not None and target != identifier:
            return None
        identifier = target
    return identifier


def _bound_candidates(reference: dict, mechanics: Any, profile: dict, *, verified: dict | None = None) -> list:
    records = _records(reference) if verified is None else verified
    if (not records or not isinstance(mechanics, dict)
            or type(profile.get('type')) is not int or type(profile.get('aiStyle')) is not int
            or not _same_actor(reference, mechanics.get('identity'))
            or mechanics.get('source') != 'native_mechanics_source' or type(mechanics.get('version')) is not int
            or mechanics['version'] != 1 or mechanics.get('identity') != {'type':profile.get('type'),'aiStyle':profile.get('aiStyle')}
            or not isinstance(mechanics.get('records'), list)):
        return []
    methods = _unique_methods(mechanics['records'])
    bound = []
    for strict in records.values():
        definition = _definition(strict)
        coverage = {'whole_method':'approximate_identity_ast_method',
                    'conditional_ast_regions':'approximate_identity_ast_regions'}.get(strict.get('coverage'))
        if coverage is None or definition not in methods:
            continue
        index, readable = methods[definition]
        if (readable.get('coverage') != coverage
                or not _pruning_allowed(readable)
                or readable.get('assemblySha256') != strict.get('assemblySha256')
                or readable.get('graphPaths') != strict.get('graphPaths')
                or not isinstance(readable.get('unresolved'),list)
                or any(not isinstance(v,str)for v in readable['unresolved'])):
            continue
        if strict['coverage'] == 'conditional_ast_regions' and (
                not strict.get('entryGuards') or readable.get('entryGuards') != strict['entryGuards']):
            continue
        if any((found := _at_path(reference,path)) is None or _definition(found[2]) != definition
               for path in strict['graphPaths']):
            continue
        bound.append((strict,index,readable))
    return bound


def select_author_mechanics(reference: dict, projected: dict, verified: dict, candidates: list) -> dict:
    """Bind the producer's verified records to one concrete Author projection.

    Use the same records for readable-method aliases and strict supplements.
    Equal source text alone cannot bind a method or choose a specialization.
    """
    source = projected.get('nativeCSharpSource', {})
    emitted = source.get('records', []) if isinstance(source, dict) else []
    by_id = {}
    for row in emitted:
        if isinstance(row, dict) and isinstance(row.get("id"), str):
            identifier = row["id"]
            by_id[identifier] = (None if identifier in by_id else
                                 {k: v for k, v in row.items() if k != "id"})
    readable = {strict["id"]: index for strict, index, _ in candidates}
    aliases, paths, certificates, supplements = {}, [], [], []
    for key, strict in verified.items():
        identifier = _projected_id(projected, strict)
        body = by_id.get(identifier)
        specialized = _specialized_record(reference, strict) if "identitySpecialized" in strict else None
        selected = (specialized if specialized is not None and body == _model_source_record(specialized)
                    else strict)
        if (key in readable and body is not None and body == _model_source_record(selected)
                and identifier not in aliases):
            aliases[identifier] = readable[key]
            paths.extend(copy.deepcopy(strict["graphPaths"]))
            certificates.append(_definition(strict))
            continue
        # The canonical view can prefer a graph to its larger conditional C#
        # region. Keep that verified supplement, including original IL offsets.
        # Only the proved specialization's duplicate receipt may be omitted.
        supplement = copy.deepcopy(selected)
        if specialized is not None:
            supplement.pop("identitySpecialized", None)
        supplements.append(supplement)
    return {"aliases": aliases, "paths": paths, "certificates": certificates, "supplements": supplements}


def selected_diagnostics(rows: Any, paths: list, *, owned: bool = False) -> Any:
    """Keep every refusal/scope; move only the matched redundant program body."""
    if not isinstance(rows,list):return rows
    result = rows if owned else copy.deepcopy(rows)
    for row in result:
        if isinstance(row,dict) and row.get('path') in paths and 'selectedProgram'in row:
            program=row.pop('selectedProgram')
            row['selectedSource']='producer_readable_source_under_identity_assumption'
            if isinstance(program,dict):
                row['sourceCoverage']={k:copy.deepcopy(program[k])for k in ('coverage','unresolved','identitySelection')if k in program}
    return result


def strict_source_diagnostics(rows: Any, reference: dict, attack: dict,
                              removed_definitions: list) -> Any:
    """A complete unchanged method can replace its derived diagnostic graph.

    This is independent of approximate identity pruning. Bind the original graph
    and the actually emitted whole method exactly; never use a regional source,
    a same-named method, or a source superseded by the approximate policy.
    """
    from .attack_tables import unpack_attack_tables
    if not isinstance(rows, list) or not rows:
        return rows
    return strict_source_diagnostics_from_view(
        rows, reference, unpack_attack_tables(attack), _records(reference) or {}, removed_definitions)


def strict_source_diagnostics_from_view(rows: Any, reference: dict, projected: dict, records: dict,
                                        removed_definitions: list, *, owned: bool = False) -> Any:
    """Reuse the already verified source index and detached view for this profile."""
    from .csharp_source_view import _known_graph
    if not isinstance(rows, list) or not rows:
        return rows
    envelope = projected.get('nativeCSharpSource', {})
    emitted = envelope.get('records', []) if isinstance(envelope, dict) else []
    result = rows if owned else copy.deepcopy(rows)
    for i, row in enumerate(result):
        if not isinstance(row, dict) or not isinstance(row.get('path'), list):
            continue
        program = row.get('selectedProgram')
        if (not isinstance(program, dict) or set(program) - {
                'method', 'observations', 'dependencies', 'predicates', 'symbols',
                'coverage', 'unresolved', 'identitySelection'}):
            continue
        original, selected = _at_path(reference, row['path']), _at_path(projected, row['path'])
        if not original or not selected or not _known_graph(original[2]) or not isinstance(selected[2], dict):
            continue
        definition = _definition(original[2])
        if definition is None or definition in removed_definitions:
            continue
        stricts = [r for r in records.values() if r.get('coverage') == 'whole_method'
                   and _definition(r) == definition and row['path'] in r['graphPaths']]
        if len(stricts) != 1:
            continue
        matches = [r for r in emitted if isinstance(r, dict)
                   and r.get('id') == selected[2].get('nativeCSharpSourceRef')
                   and isinstance(r.get('id'), str)
                   and {k: v for k, v in r.items() if k != 'id'} == _model_source_record(stricts[0])]
        if len(matches) != 1:
            continue
        qualifiers = []
        def retain_qualifiers(value: Any, path: tuple = ()) -> None:
            if isinstance(value, dict):
                for key, child in value.items():
                    if key in {'unresolved', 'coverage', 'scope', 'identitySelection',
                               'identitySelectionUnavailable', 'graphCapture'}:
                        qualifiers.append({'path': list((*path, key)), 'value': copy.deepcopy(child)})
                    else:
                        retain_qualifiers(child, (*path, key))
            elif isinstance(value, list):
                for index, child in enumerate(value):
                    retain_qualifiers(child, (*path, index))
        retain_qualifiers(program)
        replacement = {k: v for k, v in row.items() if k != 'selectedProgram'}
        replacement.update(selectedSource='unchanged_verified_whole_method',
                           nativeCSharpSourceRef=matches[0]['id'])
        if qualifiers:
            replacement['selectedProgramQualifiers'] = qualifiers
        size = lambda value: len(json.dumps(value, ensure_ascii=False, separators=(',', ':')))
        if size(replacement) < size(row):
            result[i] = replacement
    return result
