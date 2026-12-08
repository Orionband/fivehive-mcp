"""Bounded, source-ordered article construction; never rebuild prior author edits."""
import copy
import json
import re

from .scaffold import scaffold
from .practice import structure_practice

DEFAULT_SECTION_NODES = 60
DEFAULT_SECTION_CHARACTERS = 24000


def _text(node):
    return ''.join(run.get('content', '') for run in node.get('runs', []))


def _heading(node):
    return node.get('style', {}).get('namedStyleType', '').startswith(('TITLE', 'HEADING_'))


def _cost(node):
    return len(json.dumps(review_node(node), ensure_ascii=False))


def review_node(node):
    """Full meaningful source, without duplicated Docs transport/layout metadata.

    The original snapshot stays on disk. Table cell content repeats the same
    text already in paragraphs with hundreds of layout fields per cell.
    """
    result = copy.deepcopy(node)
    meaningful = {'bold', 'italic', 'underline', 'strikethrough', 'baselineOffset', 'link', 'foregroundColor', 'backgroundColor'}
    def clean_runs(runs):
        for run in runs:
            if 'style' in run:
                run['style'] = {k: v for k, v in run['style'].items() if k in meaningful}
    clean_runs(result.get('runs', []))
    for row in result.get('rows', []):
        for cell in row:
            cell.pop('content', None)
            for runs in cell.get('paragraphs', []):
                clean_runs(runs)
    return result


def section_end(nodes, start, max_nodes, max_characters):
    """Soft limits: a table, list, or figure/caption remains an atomic group."""
    end, cost = start, 0
    while end < len(nodes):
        group_end = end + 1
        # A heading belongs with the following content, including consecutive headings.
        while group_end < len(nodes) and _heading(nodes[group_end - 1]):
            group_end += 1
        while group_end < len(nodes):
            previous, following = nodes[group_end - 1], nodes[group_end]
            same_list = previous.get('bullet') and following.get('bullet') and previous.get('tabId') == following.get('tabId') and previous['bullet'].get('listId') == following['bullet'].get('listId')
            caption = re.match(r'^\s*Figure\s+\d+[.:]', _text(following), re.I)
            if not (same_list or caption):
                break
            group_end += 1
        group_cost = sum(_cost(n) for n in nodes[end:group_end])
        # Keep the next heading with its following content, but batch multiple
        # compact subsections until a real size boundary. Stopping at every
        # heading made long articles require dozens of unnecessary round trips.
        if end > start and (group_end - start > max_nodes or cost + group_cost > max_characters):
            break
        cost += group_cost
        end = group_end
        if end - start >= max_nodes or cost >= max_characters:
            break
    return end


def append_section(snapshot, content, manifest, table_format='native', max_nodes=DEFAULT_SECTION_NODES, max_characters=DEFAULT_SECTION_CHARACTERS):
    if table_format not in {'native', 'katex'}:
        raise ValueError('table_format must be native or katex')
    if not isinstance(max_nodes, int) or isinstance(max_nodes, bool) or not 1 <= max_nodes <= 60:
        raise ValueError('max_nodes must be between 1 and 60')
    if not isinstance(max_characters, int) or isinstance(max_characters, bool) or not 500 <= max_characters <= 24000:
        raise ValueError('max_characters must be between 500 and 24000')
    changed_manifest = copy.deepcopy(manifest)
    progress = changed_manifest.get('draftProgress')
    if progress is None:
        if content.get('blocks'):
            raise ValueError('Section scaffolding starts with an empty article; existing drafts require targeted edits.')
        start = 0
    else:
        if progress.get('snapshotHash') != snapshot.get('snapshotHash', snapshot['snapshotId']):
            raise ValueError('Source changed; reconcile it before continuing section construction.')
        if progress['tableFormat'] != table_format:
            raise ValueError('Keep the initial table_format while appending sections.')
        start = progress['nextNodeIndex']
    nodes = snapshot.get('normalized', [])
    end = section_end(nodes, start, max_nodes, max_characters)
    if start >= len(nodes) and progress is not None:
        return content, changed_manifest, []
    selected = nodes[start:end]
    selected_ids = {n['nodeId'] for n in selected}
    partial = {**snapshot, 'normalized': selected, 'assets': [a for a in snapshot.get('assets', []) if a.get('nodeId') in selected_ids]}
    section, mappings, bindings, diagnostics = scaffold(partial, content, changed_manifest['metadata'] if start == 0 else None, table_format, convert_practice=False)
    offset = len(content.get('blocks', []))

    def rebase(entry):
        result = dict(entry)
        if 'targetPointer' in result:
            result['targetPointer'] = re.sub(r'^/blocks/(\d+)', lambda m: '/blocks/' + str(int(m[1]) + offset), result['targetPointer'])
        return result

    changed = {**content, 'blocks': content.get('blocks', []) + section['blocks']}
    changed_manifest['sourceMap'] = manifest.get('sourceMap', []) + [rebase(m) for m in mappings]
    changed_manifest['assetBindings'] = manifest.get('assetBindings', []) + [rebase(b) for b in bindings]
    diagnostics = [rebase(d) for d in diagnostics]
    complete = end == len(nodes)
    # Interpret terminal practice only when its entire source has arrived.
    if complete:
        changed, changed_manifest['sourceMap'], findings = structure_practice(changed, changed_manifest['sourceMap'])
        diagnostics += findings
    changed_manifest['draftProgress'] = {
        'strategy': 'sections', 'snapshotHash': snapshot.get('snapshotHash', snapshot['snapshotId']),
        'tableFormat': table_format, 'nextNodeIndex': end, 'totalNodes': len(nodes),
        'scaffoldComplete': complete, 'lastSectionNodeIds': [n['nodeId'] for n in selected],
        'sectionsBuilt': (progress or {}).get('sectionsBuilt', 0) + bool(selected),
        'sectionExceedsBudget': len(selected) > max_nodes or sum(_cost(n) for n in selected) > max_characters,
    }
    return changed, changed_manifest, diagnostics
