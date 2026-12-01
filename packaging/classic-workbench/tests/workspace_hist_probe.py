"""Run the real HIST page and plan handlers on an owned fixture connection."""
import json
import os
from pathlib import Path
import traceback


def probe(config):
    import grt
    import sdp_workspace_grt as workspace
    editor, = [item for item in grt.root.wb.sqlEditors if item.isConnected]
    workspace.openObject(editor, 'history', 'fixture_hist', '')
    view = next(item for item in workspace._views if item.editor == editor)
    history = view.pages[8]
    session = history.backend.history_session()
    assert session[0] == config['uuid']
    assert int(editor.connection.parameterValues['port']) == config['port']
    assert history.snapshot['branch'] == 'main', history.status.get_string_value()
    head, parent = history.nodes[:2]
    assert head['parents'] == [parent['id']]
    assert history.graph.data == history.nodes
    history.inspect()
    assert ('fixture_hist.items', config['row_id'], 'n', '10', '20') in history.change_rows
    history.diff()
    assert any(row[2:] == ('n', '10', '20') for row in history.change_rows)

    # Replace only the modal answer. All metadata and writes run through the
    # real native Workbench main connection to the disposable test server.
    dialog = workspace.HistoryPlanDialog
    accepted = dialog.accepted
    confirmations = []
    def confirm(form):
        assert form.apply.is_enabled()
        confirmations.append(True)
        return True
    try:
        dialog.accepted = confirm
        history.preview('REVERT')
        assert history.backend.main.run_sql('SELECT n FROM fixture_hist.items').fetch_one()[0] == 10
        history.fields['revision'].set_value(head['id'])
        history.preview('RESTORE', config['row_id'])
        assert history.backend.main.run_sql('SELECT n FROM fixture_hist.items').fetch_one()[0] == 20
    finally:
        dialog.accepted = accepted
    assert len(confirmations) == 2 and history.backend.history_session() == session
    history.refresh()
    assert [node['raw']['kind'] for node in history.nodes[:2]] == ['restore', 'revert']
    return dict(ok=True, revisions=len(history.nodes), actual_main_session=True,
                graph_parent=True, typed_diff=True, revert=True, restore=True)


config = json.loads(Path(os.environ['SDP_WORKSPACE_LIVE_CONFIG']).read_text(encoding='utf-8'))
try:
    value = probe(config)
except Exception:
    value = dict(ok=False, error=traceback.format_exc())
output = Path(config['result'])
temporary = output.with_suffix('.tmp')
temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
temporary.replace(output)
