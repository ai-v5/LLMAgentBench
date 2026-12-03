import json
import sys
from pathlib import Path

import pytest

from llmagentbench import adapters, runner
from llmagentbench.contracts import ContractError, load_pack
from llmagentbench.report import export_overall, export_public, markdown, summarize


def make_pack(root, name, mode='workspace_tools'):
    root.mkdir()
    case = {'id': name, 'category': 'coding', 'prompt': 'Update result.txt.',
            'inputs': {'policy.txt': 'do not modify', 'result.txt': 'before'},
            'allowed_write_paths': ['result.txt'],
            'checks': [{'id': 'value', 'type': 'json_equal', 'path': ['value'], 'expected': 1}]}
    (root / 'case.json').write_text(json.dumps(case), encoding='utf-8')
    manifest = {'schema_version': 1, 'id': name, 'version': '20261115',
                'visibility': 'public', 'synthetic': True, 'purpose': 'smoke',
                'evaluation_scope': 'engineering', 'cases': ['case.json']}
    if mode is not None:
        manifest['invocation_mode'] = mode
    (root / 'pack.json').write_text(json.dumps(manifest), encoding='utf-8')
    return load_pack(root / 'pack.json')


def config():
    return {'schema_version': 1, 'repeats': 1, 'max_repair_rounds': 0,
            'timeout_seconds': 10, 'check_timeout_seconds': 10,
            'candidates': [{'id': 'fixture', 'adapter': 'fixture', 'responses': {}}]}


def test_runner_preserves_input_and_output_newline_bytes(tmp_path, monkeypatch):
    pack = make_pack(tmp_path / 'pack', 'case')
    content = 'first\r\nsecond\nthird\rlast'
    pack['cases'][0]['definition']['inputs']['policy.txt'] = content
    def fake_invoke(candidate, payload, workspace, control, timeout, *, invocation_mode):
        assert (workspace / 'policy.txt').read_bytes() == content.encode('utf-8')
        return {'status': 'ok', 'response': {'answer': {'value': 1}, 'files': [
                    {'path': 'result.txt', 'content': content}]},
                'evidence_level': 'FIXTURE_SMOKE', 'elapsed_seconds': 0}
    monkeypatch.setattr(runner, 'invoke', fake_invoke)
    record = runner.run(pack, config(), tmp_path / 'run')
    assert record['attempts'][0]['outcome'] == 'pass'
    snapshot = next((tmp_path / 'run' / 'attempts').glob('*/round-0/workspace_snapshot'))
    assert (snapshot / 'result.txt').read_bytes() == content.encode('utf-8')


@pytest.mark.parametrize('break_protected', [False, True])
def test_workspace_tools_grades_direct_edits_and_protects_inputs(tmp_path, monkeypatch, break_protected):
    pack = make_pack(tmp_path / 'pack', 'case')
    def fake_invoke(candidate, payload, workspace, control, timeout, *, invocation_mode):
        assert invocation_mode == 'workspace_tools'
        assert 'inputs' not in payload and sorted(payload['input_paths']) == ['policy.txt', 'result.txt']
        (workspace / 'result.txt').write_text('after', encoding='utf-8')
        (workspace / 'scratch.py').write_text('temporary work', encoding='utf-8')
        if break_protected:
            (workspace / 'policy.txt').write_text('changed', encoding='utf-8')
        return {'status': 'ok', 'response': {'answer': {'value': 1}, 'files': []},
                'evidence_level': 'FIXTURE_SMOKE', 'elapsed_seconds': 0}
    monkeypatch.setattr(runner, 'invoke', fake_invoke)
    record = runner.run(pack, config(), tmp_path / 'run')
    assert record['invocation_mode'] == 'workspace_tools'
    assert summarize(record)['invocation_mode'] == 'workspace_tools'
    assert record['attempts'][0]['outcome'] == ('fail' if break_protected else 'pass')


def test_workspace_tools_rejects_tool_disabled_lookup_audit_before_creating_run(tmp_path):
    cfg = config()
    cfg['candidates'] = [{'id': 'dsh', 'adapter': 'dsh', 'model': 'm', 'provider': 'p',
                          'local_lookup_audit': 'dsh_json_v1'}]
    with pytest.raises(ContractError, match='audit'):
        runner.run(make_pack(tmp_path / 'pack', 'case'), cfg, tmp_path / 'run')
    assert not (tmp_path / 'run').exists()


def test_workspace_tools_dsh_preserves_tool_events_without_payloads(tmp_path, monkeypatch):
    monkeypatch.setenv('BENCH_DSH_LAUNCHER', json.dumps([sys.executable]))
    def fake_execute(argv, **kwargs):
        overlay = json.loads(Path(argv[argv.index('--patch') + 1]).read_text(encoding='utf-8'))
        sandbox = next(row['config'] for row in overlay if row['id'] == 'sandbox-policy')
        assert sandbox['mode'] == 'workspace-write'
        assert not any(row.get('id') in {'tool-web', 'tool-fs', 'tool-pwsh', 'tool-bash'}
                       and row.get('disabled') for row in overlay)
        assert 'modify files directly' in kwargs['stdin'].lower()
        events = [{'type': 'session', 'sessionId': 'synthetic'},
                  {'type': 'tool_call', 'input': 'synthetic-private-marker'},
                  {'type': 'tool_result', 'status': 'error', 'output': 'synthetic-private-marker'},
                  {'type': 'status', 'phase': 'turn_end', 'reason': {'kind': 'completed'}},
                  {'type': 'final', 'text': 'Finished.'}]
        return {'exit_code': 0, 'timed_out': False,
                'stdout': '\n'.join(json.dumps(e) for e in events), 'stderr': ''}
    monkeypatch.setattr(adapters, 'execute', fake_execute)
    call = adapters.invoke({'adapter': 'dsh', 'provider': 'p', 'model': 'm'},
                           {'case_id': 'x', 'round': 0, 'task': 'x', 'input_paths': []},
                           tmp_path, tmp_path / 'control', 10, invocation_mode='workspace_tools')
    assert call['status'] == 'ok' and call['tool_call_count'] == 1 and call['tool_error_count'] == 1
    assert call['response'] == {'answer': 'Finished.', 'files': []}
    assert 'synthetic-private-marker' not in json.dumps(call)


@pytest.mark.parametrize('delivered,tool_errors,expected', [(False, 1, 'fail'), (False, 0, 'fail'), (True, 2, 'pass')])
def test_final_artifact_determines_grade_after_tool_errors(tmp_path, monkeypatch, delivered, tool_errors, expected):
    pack = make_pack(tmp_path / 'pack', 'case')
    case = pack['cases'][0]['definition']
    case['checks'] = [{'id': 'file', 'type': 'python', 'script': 'verify.py'}]
    root = pack['path'].parent
    (root / 'case.json').write_text(json.dumps(case), encoding='utf-8')
    (root / 'verify.py').write_text(
        "import sys\nfrom pathlib import Path\nassert (Path(sys.argv[1]) / 'result.txt').read_bytes() == b'after'\n",
        encoding='utf-8')
    def fake_invoke(candidate, payload, workspace, control, timeout, *, invocation_mode):
        if delivered:
            (workspace / 'result.txt').write_bytes(b'after')
        return {'status': 'ok', 'response': {'answer': 'done', 'files': []},
                'evidence_level': 'FIXTURE_SMOKE', 'elapsed_seconds': 0, 'tool_error_count': tool_errors}
    monkeypatch.setattr(runner, 'invoke', fake_invoke)
    runner.run(load_pack(pack['path']), config(), tmp_path / 'run')
    record = runner.load_run(tmp_path / 'run')
    attempt = record['attempts'][0]
    assert attempt['outcome'] == expected
    assert attempt['rounds'][0]['call']['tool_error_count'] == tool_errors
    assert attempt['rounds'][0]['checks'][-1]['status'] == expected


@pytest.mark.parametrize('kind,expected_count', [('max-tokens', 1), ('error', 0)])
def test_dsh_unfinished_turn_reports_budget_only_when_explicit(tmp_path, monkeypatch, kind, expected_count):
    monkeypatch.setenv('BENCH_DSH_LAUNCHER', json.dumps([sys.executable]))
    events = [{'type': 'session', 'sessionId': 'synthetic'},
              {'type': 'status', 'phase': 'turn_end', 'reason': {'kind': kind}},
              {'type': 'final', 'text': 'incomplete'}]
    monkeypatch.setattr(adapters, 'execute', lambda *args, **kwargs: {
        'exit_code': 1, 'timed_out': False, 'stdout': '\n'.join(map(json.dumps, events)), 'stderr': ''})
    cfg = config()
    cfg['candidates'] = [{'id': 'candidate', 'adapter': 'dsh', 'provider': 'p', 'model': 'm'}]
    record = runner.run(make_pack(tmp_path / 'pack', 'case'), cfg, tmp_path / 'run')
    row = summarize(record)['candidates'][0]
    assert row['outcomes']['error'] == row['assigned'] == 1 and row['first_pass_rate'] == 0
    assert row.get('token_budget_exhausted', 0) == expected_count
    assert ('token 预算耗尽' in markdown(summarize(record))) == bool(expected_count)


def test_overall_export_rejects_mixed_invocation_modes(tmp_path, monkeypatch):
    def fake_invoke(candidate, payload, workspace, control, timeout, **kwargs):
        return {'status': 'ok', 'response': {'answer': {'value': 1}, 'files': []},
                'evidence_level': 'FIXTURE_SMOKE', 'elapsed_seconds': 0}
    monkeypatch.setattr(runner, 'invoke', fake_invoke)
    runner.run(make_pack(tmp_path / 'a-pack', 'a', None), config(), tmp_path / 'a-run')
    runner.run(make_pack(tmp_path / 'b-pack', 'b'), config(), tmp_path / 'b-run')
    with pytest.raises(ContractError, match='mode'):
        export_overall([tmp_path / 'a-run', tmp_path / 'b-run'],
                       tmp_path / 'out', {'fixture': 'Fixture'})


def test_invalid_invocation_mode_is_rejected(tmp_path):
    with pytest.raises(ContractError, match='mode'):
        make_pack(tmp_path / 'pack', 'case', 'anything')


def test_workspace_tools_rejects_formal_purpose_without_isolation(tmp_path):
    pack = make_pack(tmp_path / 'pack', 'case')
    manifest = pack['manifest']
    manifest['purpose'] = 'benchmark'
    (tmp_path / 'pack' / 'pack.json').write_text(json.dumps(manifest), encoding='utf-8')
    with pytest.raises(ContractError, match='candidate or smoke'):
        load_pack(tmp_path / 'pack' / 'pack.json')


def test_legacy_tool_run_without_snapshot_cannot_be_publicly_exported(tmp_path):
    record = {'state': 'completed', 'visibility': 'public', 'synthetic': True,
              'invocation_mode': 'workspace_tools'}
    with pytest.raises(ContractError, match='snapshot'):
        export_public(record, tmp_path / 'out')


def test_workspace_tools_codex_uses_workspace_and_plain_final(tmp_path, monkeypatch):
    monkeypatch.setattr(adapters.shutil, 'which', lambda _: sys.executable)
    def fake_execute(argv, **kwargs):
        assert '--search' in argv and '--output-schema' not in argv
        assert argv[argv.index('--sandbox') + 1] == 'workspace-write'
        assert 'modify files directly' in kwargs['stdin'].lower()
        Path(argv[argv.index('--output-last-message') + 1]).write_text('Finished.', encoding='utf-8')
        return {'exit_code': 0, 'timed_out': False, 'stdout': '', 'stderr': ''}
    monkeypatch.setattr(adapters, 'execute', fake_execute)
    call = adapters.invoke({'adapter': 'codex', 'model': 'm'},
                           {'case_id': 'x', 'round': 0, 'task': 'x', 'input_paths': []},
                           tmp_path, tmp_path / 'control', 10, invocation_mode='workspace_tools')
    assert call['status'] == 'ok' and call['response'] == {'answer': 'Finished.', 'files': []}


@pytest.mark.parametrize('status,exit_code,expected', [
    ('failed', 1, 0), ('failed', 126, 1), ('failed', 127, 1), ('failed', 137, 1),
    ('failed', 9009, 1), ('failed', -1, 1), ('failed', None, 1), ('declined', None, 1),
])
def test_codex_nonzero_command_exit_is_not_a_tool_infrastructure_error(tmp_path, monkeypatch, status, exit_code, expected):
    monkeypatch.setattr(adapters.shutil, 'which', lambda _: sys.executable)

    def fake_execute(argv, **kwargs):
        Path(argv[argv.index('--output-last-message') + 1]).write_text('Finished.', encoding='utf-8')
        event = {'type': 'item.completed', 'item': {'type': 'command_execution', 'status': status,
                                                    'exit_code': exit_code}}
        return {'exit_code': 0, 'timed_out': False, 'stdout': json.dumps(event), 'stderr': ''}

    monkeypatch.setattr(adapters, 'execute', fake_execute)
    call = adapters.invoke({'adapter': 'codex', 'model': 'm'},
                           {'case_id': 'x', 'round': 0, 'task': 'x', 'input_paths': []},
                           tmp_path, tmp_path / 'control', 10, invocation_mode='workspace_tools')
    assert call['status'] == 'ok' and call['tool_error_count'] == expected


def test_failed_test_command_does_not_hide_a_failed_grade(tmp_path, monkeypatch):
    monkeypatch.setattr(adapters.shutil, 'which', lambda _: sys.executable)

    def fake_execute(argv, **kwargs):
        Path(argv[argv.index('--output-last-message') + 1]).write_text('Wrong answer.', encoding='utf-8')
        event = {'type': 'item.completed', 'item': {'type': 'command_execution',
                                                    'status': 'failed', 'exit_code': 1}}
        return {'exit_code': 0, 'timed_out': False, 'stdout': json.dumps(event), 'stderr': ''}

    monkeypatch.setattr(adapters, 'execute', fake_execute)
    cfg = config()
    cfg['candidates'] = [{'id': 'codex', 'adapter': 'codex', 'model': 'm'}]
    record = runner.run(make_pack(tmp_path / 'pack', 'case'), cfg, tmp_path / 'run')
    assert record['attempts'][0]['outcome'] == 'fail'


def test_workspace_tools_identity_freezes_ca_file_without_recording_path(tmp_path, monkeypatch):
    ca_file = tmp_path / 'synthetic-ca.pem'
    ca_file.write_text('synthetic-ca-a', encoding='utf-8')
    monkeypatch.setenv('NODE_EXTRA_CA_CERTS', str(ca_file))
    candidate = {'adapter': 'fixture', 'responses': {}, 'pass_env': ['NODE_EXTRA_CA_CERTS']}
    first = adapters.adapter_identity(candidate, invocation_mode='workspace_tools')
    ca_file.write_text('synthetic-ca-b', encoding='utf-8')
    second = adapters.adapter_identity(candidate, invocation_mode='workspace_tools')
    assert first['network_ca_sha256'] != second['network_ca_sha256']
    assert str(ca_file) not in json.dumps(first)


def test_workspace_tools_dsh_identity_freezes_launcher_patch_bytes(tmp_path, monkeypatch):
    patch = tmp_path / 'catalog.json'
    patch.write_text('{"version": 1}', encoding='utf-8')
    monkeypatch.setenv('BENCH_DSH_LAUNCHER', json.dumps([sys.executable, '--patch', str(patch)]))
    monkeypatch.setenv('DSH_HOME', str(tmp_path / 'dsh-home'))
    candidate = {'adapter': 'dsh', 'provider': 'synthetic', 'model': 'synthetic'}
    first = adapters.adapter_identity(candidate, invocation_mode='workspace_tools')
    patch.write_text('{"version": 2}', encoding='utf-8')
    second = adapters.adapter_identity(candidate, invocation_mode='workspace_tools')
    assert first['launcher_patch_sha256'] != second['launcher_patch_sha256']
    assert str(patch) not in json.dumps(first)


def test_workspace_tools_freezes_and_verifies_each_round_workspace(tmp_path, monkeypatch):
    def fake_invoke(candidate, payload, workspace, control, timeout, *, invocation_mode):
        number = payload['round']
        (workspace / 'result.txt').write_text(f'round-{number}', encoding='utf-8')
        return {'status': 'ok', 'response': {'answer': {'value': number}, 'files': []},
                'evidence_level': 'FIXTURE_SMOKE', 'elapsed_seconds': 0}
    monkeypatch.setattr(runner, 'invoke', fake_invoke)
    cfg = config()
    cfg['max_repair_rounds'] = 1
    record = runner.run(make_pack(tmp_path / 'pack', 'case'), cfg, tmp_path / 'run')
    assert record['workspace_snapshot_version'] == 1
    attempt = record['attempts'][0]
    assert [item['outcome'] for item in attempt['rounds']] == ['fail', 'pass']
    attempt_root = tmp_path / 'run' / 'attempts' / attempt['id']
    for number in (0, 1):
        snap = attempt_root / f'round-{number}' / 'workspace_snapshot' / 'result.txt'
        assert snap.read_text(encoding='utf-8') == f'round-{number}'
    assert runner.load_run(tmp_path / 'run')['receipt_sha256'] == record['receipt_sha256']
    (attempt_root / 'round-0' / 'workspace_snapshot' / 'result.txt').write_text('tampered', encoding='utf-8')
    with pytest.raises(ContractError, match='snapshot'):
        runner.load_run(tmp_path / 'run')


def test_workspace_tools_grader_mutation_is_unscored(tmp_path, monkeypatch):
    def fake_invoke(candidate, payload, workspace, control, timeout, *, invocation_mode):
        (workspace / 'result.txt').write_text('candidate result', encoding='utf-8')
        return {'status': 'ok', 'response': {'answer': {'value': 1}, 'files': []},
                'evidence_level': 'FIXTURE_SMOKE', 'elapsed_seconds': 0}
    def mutating_grader(case, case_root, response, workspace, control, cfg, **kwargs):
        (workspace / 'result.txt').write_text('grader changed this', encoding='utf-8')
        return ([{'id': 'value', 'type': 'json_equal', 'status': 'pass'}], [])
    monkeypatch.setattr(runner, 'invoke', fake_invoke)
    monkeypatch.setattr(runner, 'grade', mutating_grader)
    record = runner.run(make_pack(tmp_path / 'pack', 'case'), config(), tmp_path / 'run')
    assert record['attempts'][0]['outcome'] == 'unscored'
    assert record['attempts'][0]['rounds'][0]['checks'][0]['reason'] == 'grader_changed_workspace'
