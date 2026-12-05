"""HTTP checks for package lifecycle, destructive actions and downloadable reports.

Failure cases:
- Upload, update and removal reject path traversal, binaries, duplicate identifiers,
  missing libraries and incompatible contracts. A rejected update keeps the active
  version. A failed activation write keeps the active version producing reports and
  leaves no staged files. Inspecting an update never activates it, and a changed installation
  between review and activation is rejected.
- Neither inspection nor installation imports package Python in the server. A package
  whose module fails on import installs; running its report ends as an error with a
  short message and the import failure under Details, the server keeps answering and
  the report slot is freed, and the next good update produces reports again.
- Export uses the installed version, excludes generated/cache/config files and keeps
  authored assets. Anonymous, remote and non-admin callers cannot manage packages.
  A loopback peer relaying another client (X-Forwarded-For with any non-loopback
  entry, Cloudflare, Forwarded or X-Real-IP headers) is remote, even when the
  client-supplied first X-Forwarded-For entry claims 127.0.0.1.
- Preview is bound to the user, package version and inputs. Wrong confirmation,
  repeated execution, missing experiments and SQL failures cannot cause writes. Busy
  or unknown robot state, unresolved recovery and unavailable safety storage refuse a
  new preview and block executing an earlier one; a scheduler launch and a database
  change cannot overlap.
- Scheduling settings are local-admin-only and reviewed without writes. Save rechecks
  revision, robot idle, safety store, recovery and active/queued work under launch
  protection; cancelling restores the original file.
- Report output matches the pinned original script, including plate 985's extra
  culture 98500000 with a NULL WellID, missing wells and missing ancestral labels.
  Downloads are private; workers reject excess work and expired files are removed.
- Creating an author project leaves the original script untouched and never executes
  it; an unfinished adapter fails clearly.
- JSON helpers survive build/install/export; prerelease minimums compare as versions,
  incompatible updates write nothing, and incompatible installed packages remain visible
  after restart but refuse reservations and worker entry without blocking other packages.
- Undeclared packages install as Needs review and refuse new work across report,
  operation, lookup, registration, scheduling and worker entries; declared copies
  restore use while sibling packages remain blocked. Historic receipts still replay.
- Version 3 experiment-only archives need no Python; malformed definitions, code
  fields, invalid defaults/bounds/choices/layout rules and the reserved binding ID
  fail without changing the installed package. Legacy version 1/2 tools retain
  their executable contracts, and active experiment reservations block replacement.
"""
from contextlib import closing
import argparse
import hashlib
import io
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import time
from pathlib import Path
from unittest.mock import patch

import openpyxl
import pandas as pd
from fastapi import FastAPI, Request, HTTPException
from fastapi.testclient import TestClient
from backend.api.database_tools import router
from backend.api.database import router as legacy_router
from backend.services.auth import get_current_user
from backend.utils.data_paths import SHOULAB_RC_PACKAGES
from backend.services.database_tools import DatabaseTools, get_database_tools
from backend.e2e.database_fixture import DatabaseFixture, package_zip, configure_fixture_report_sources

ROOT = Path(__file__).resolve().parents[2]
BASE = '/api/database/tools'


def minimum_version_checks(folder, service):
    from build_scripts.database_package import build
    from backend.services.database_packages import Manifest, PackageCatalogue, PackageError, inspect_archive
    from backend.services.report_authoring import ReportAuthoring
    from backend.services import report_worker
    from backend import version
    import zipfile

    folder.mkdir()
    source = folder / 'source'
    source.mkdir()
    manifest = dict(min_robotcontrol_version='1.0.0b1', contract_version=2, id='version-check', name='Version check', version='1.0.0',
                    tools=[dict(id='version-check', name='Version check', kind='report', entrypoint='handler:run')])
    (source/'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    (source/'handler.py').write_text('def run(context, inputs):\n    return "report.xlsx"\n', encoding='utf-8')
    helper = b'{"label": "retained"}\n'
    (source/'helper.json').write_bytes(helper)
    output = folder/'package.zip'
    build(SimpleNamespace(folder=source, version=None, output=output, force=False))
    defaults = folder/'defaults'
    defaults.mkdir()
    catalogue = PackageCatalogue(folder/'installed', defaults)
    catalogue.install(output.read_bytes())
    entry = catalogue.index['version-check']
    assert (catalogue.root/entry['directory']/'helper.json').read_bytes() == helper
    exported, _ = catalogue.export('version-check')
    with zipfile.ZipFile(io.BytesIO(exported)) as archive:
        assert archive.read('helper.json') == helper and archive.namelist().count('manifest.json') == 1

    with patch.object(version, '__version__', '1.0.0b2'):
        compatible = package_zip(source, {'min_robotcontrol_version': '1.0.0b1'})
        catalogue.install(compatible)
        before = catalogue.index_path.read_bytes()
        before_files = {p.relative_to(catalogue.root): p.read_bytes() for p in catalogue.root.rglob('*') if p.is_file()}
        newer = package_zip(source, {'min_robotcontrol_version': '1.0.0'})
        inspected = catalogue.inspect(newer)
        reason = 'Requires RobotControl 1.0.0 or later. This computer has 1.0.0b2.'
        assert inspected['package']['reason'] == reason
        assert inspected['package']['state'] == 'needs_newer'
        try:
            catalogue.install(newer)
            raise AssertionError('Incompatible update installed')
        except PackageError as exc:
            assert exc.status == 409 and str(exc) == reason
        assert catalogue.index_path.read_bytes() == before
        assert {p.relative_to(catalogue.root): p.read_bytes() for p in catalogue.root.rglob('*') if p.is_file()} == before_files
        for invalid in ('1.0', '1.0.0.0', '>=1.0.0', '1!1.0.0', '1.0.0+lab', 'V1.0.0', 'v1.0.0', ''):
            try:
                Manifest.model_validate({**manifest, 'min_robotcontrol_version': invalid})
                raise AssertionError(f'Invalid minimum accepted: {invalid}')
            except ValueError:
                pass
        for valid in ('1.0.0b1', '1.0.0rc1', '1.0.0.post1', '1.0.0.dev1'):
            Manifest.model_validate({**manifest, 'min_robotcontrol_version': valid})

    # Install on a newer release, then restart on an older one; no index fabrication.
    with patch.object(version, '__version__', '1.0.0'):
        catalogue.install(newer)
    neighbour = {**manifest, 'id': 'neighbour', 'tools': [{**manifest['tools'][0], 'id': 'neighbour'}]}
    catalogue.install(package_zip(source, neighbour))
    with patch.object(version, '__version__', '1.0.0b2'):
        restarted = PackageCatalogue(catalogue.root, defaults)
        assert len(restarted.packages()) == 2
        assert next(p for p in restarted.packages() if p['id'] == 'version-check')['state'] == 'needs_newer'
        exported, _ = restarted.export('version-check')
        assert inspect_archive(exported)[0].min_robotcontrol_version == '1.0.0'
        (source/'manifest.json').write_text(json.dumps({**manifest, 'min_robotcontrol_version': '1.0.0'}), encoding='utf-8')
        build(SimpleNamespace(folder=source, version=None, output=output, force=True))
        try:
            with restarted.reserve('version-check', 'report'):
                raise AssertionError('Incompatible package reserved')
        except PackageError as exc:
            assert exc.status == 409 and str(exc) == reason
        with restarted.reserve('neighbour', 'report'):
            pass
        for worker, args in ((report_worker.run_report, ({}, {}, str(folder))),
                             (report_worker.run_preparation, ({}, {}, {}, {}))):
            messages = []
            channel = SimpleNamespace(send=messages.append, close=lambda: None)
            with patch.object(report_worker, '_runtime', side_effect=AssertionError('Connections must not open')):
                worker(channel, str(catalogue.root), restarted.index['version-check'], {}, *args)
            assert messages[0]['error'] == reason

    # Replace Python lowers or clears a draft's minimum; mixed package keeps the installed package's minimum.
    authoring = ReportAuthoring(folder, SimpleNamespace(catalogue=catalogue, sources=service.sources))
    def python_source(name, minimum):
        definition = dict(name=name, kind='report')
        if minimum is not None:
            definition['min_robotcontrol_version'] = minimum
        return f'TOOL = {definition!r}\ndef run(context, inputs):\n    return "report.xlsx"\n'

    record = authoring.import_files({'handler.py': python_source('Draft minimum', '1.0.0')}, 'admin')
    for minimum in ('1.0.0b1', None):
        record = authoring.import_files({'handler.py': python_source('Draft minimum', minimum)}, 'admin',
                                       record['id'], record['revision'], mode='python')
        draft = authoring.draft(record['id'], 'admin')
        assert draft.min_robotcontrol_version == minimum
        with patch.object(version, '__version__', '1.0.0b2'):
            assert inspect_archive(authoring.archive(draft))[0].min_robotcontrol_version == '1.0.0b2'
        with patch.object(version, '__version__', '1.0.0b1'):
            authoring.trial(record['id'], 'admin')

    # Editing one tool must not lower the requirement of the other tool in its package.
    mixed = {**manifest, 'min_robotcontrol_version': '1.0.0b1',
             'tools': [manifest['tools'][0], {**manifest['tools'][0], 'id': 'second-report'}]}
    with patch.object(version, '__version__', '1.0.0b2'):
        catalogue.install(package_zip(source, mixed))
        record = authoring.edit_installed('version-check', 'admin')
        draft = authoring.draft(record['id'], 'admin')
        assert draft.min_robotcontrol_version == '1.0.0b1'
        for declared, expected in (('1.0.0a1', '1.0.0b2'), (None, '1.0.0b2'), ('1.0.0', '1.0.0')):
            record = authoring.import_files({'handler.py': python_source('Version check', declared)}, 'admin',
                                           record['id'], record['revision'], mode='python')
            draft = authoring.draft(record['id'], 'admin')
            assert draft.min_robotcontrol_version == declared
            content = authoring.archive(draft, record['id'], 'admin')
            combined, _ = inspect_archive(content)
            assert combined.min_robotcontrol_version == expected and len(combined.tools) == 2


def undeclared_package_checks(client, service):
    """An undeclared package installs, is listed Needs review and refuses report,
    operation preview and execute, lookup, registration, schedule pin, arming and
    worker entry, while a declared sibling still runs. Registration is also checked
    through HTTP in experiment_registration_check; both roles are checked for arming.
    """
    from backend.services.database_packages import PackageError
    from backend.services import report_worker
    from backend.api.scheduling import _requested_preparation
    packages = ('culture-history', 'delete-experiment', 'evoyeast-experiment', 'champions-experiment')
    originals = {key: service.catalogue.export(key)[0] for key in packages}
    preview = service.preview('delete-experiment', {'experiment_id': 43}, 'admin')
    try:
        for key in packages:
            response = client.post(BASE + '/packages', files={'file': (
                'undeclared.zip', package_zip(SHOULAB_RC_PACKAGES / key,
                                             {'min_robotcontrol_version': None}), 'application/zip')})
            assert response.status_code == 200, response.text
        listed = {p['id']: p for p in client.get(BASE + '/packages').json()}
        reason = listed['culture-history']['reason']
        assert 'Import a copy that declares min_robotcontrol_version' in reason
        assert all(listed[key]['state'] == 'needs_review' for key in packages)
        calls = [
            lambda: service.start_report('culture-history', {'experiment_id': 42}, 'admin'),
            lambda: service.preview('delete-experiment', {'experiment_id': 43}, 'admin'),
            lambda: service.choices('culture-history', 'experiment_id', {}, '', 1),
            lambda: service.pin_preparation('evoyeast-experiment', {'experiment_id': 42}, 'admin'),
            lambda: service.experiment_schedule_draft(42, '', 'admin'),
        ]
        for call in calls:
            try:
                call()
                raise AssertionError('Undeclared package started work')
            except PackageError as exc:
                assert exc.status == 409 and str(exc) == reason
        definition = listed['champions-experiment']
        registration = dict(type_id='champions-experiment', package_version=definition['version'],
                            sha256=definition['sha256'], user_defined_id='undeclared', note='',
                            schedule=0, parameters={}, layout=None)
        try:
            service.register_experiment('undeclared', registration, 'admin', None)
            raise AssertionError('Undeclared experiment registered')
        except PackageError as exc:
            assert exc.status == 409 and str(exc) == reason
        result = service.execute(preview['token'], '43', 'admin', None)
        assert result['status'] == 'error' and result['message'] == reason
        pinned = dict(tool_id='evoyeast-experiment', inputs={'experiment_id': 42})
        assert service.preparation_review(pinned) == ('needs_review', reason)
        with patch('backend.services.database_tools.get_database_tools', return_value=service):
            for role in ('admin', 'user'):
                for change in ({}, {'preparation': pinned}):
                    try:
                        _requested_preparation(change, {'role': role}, pinned)
                        raise AssertionError('Undeclared preparation armed')
                    except HTTPException as exc:
                        assert exc.status_code == 409 and exc.detail == reason
                    assert _requested_preparation(change, {'role': role}, pinned, is_active=False) == pinned
        for worker, key, args in (
            (report_worker.run_report, 'culture-history', ({}, {}, str(service.temp))),
            (report_worker.run_preparation, 'evoyeast-experiment', ({}, {}, {}, {})),
        ):
            messages = []
            channel = SimpleNamespace(send=messages.append, close=lambda: None)
            with patch.object(report_worker, '_runtime', side_effect=AssertionError('Runtime must not open')):
                worker(channel, str(service.catalogue.root), service.catalogue.index[key], {}, *args)
            assert messages[0]['error'] == reason
        from backend.services.database_tools import PreparationFailed
        try:
            service.prepare_for_run(pinned, {})
            raise AssertionError('Undeclared preparation executed')
        except PreparationFailed as exc:
            assert reason in str(exc)
        # Reimporting a declared copy restores this report while its siblings stay blocked.
        service.catalogue.install(originals['culture-history'])
        job = service.start_report('culture-history', {'experiment_id': 42}, 'admin')
        deadline = time.monotonic() + 30
        while job['status'] in {'pending', 'running'} and time.monotonic() < deadline:
            time.sleep(.1)
            job = service.report(job['id'], 'admin')
        assert job['status'] == 'ready', job
        assert next(p for p in service.catalogue.packages() if p['id'] == 'delete-experiment')['state'] == 'needs_review'
    finally:
        for content in originals.values():
            service.catalogue.install(content)


def experiment_package_checks(client, service, folder):
    """Exercise declarative definitions through the same archive and HTTP catalogue boundary."""
    folder.mkdir()
    parameter = dict(name='DurationHours', label='Duration', type='number', default=24,
                     min=1, max=48, allowed=[1, 24, 48], group='main', fixed=True)
    tool = dict(id='incubation-study', name='Incubation study', kind='experiment', parameters=[parameter])
    manifest = dict(min_robotcontrol_version='1.0.0b1', contract_version=3, id='incubation-study', name='Incubation study',
                    version='1.0.0', libraries=[], tools=[tool])

    def archive(value, extras=None):
        (folder/'manifest.json').write_text(json.dumps(value), encoding='utf-8')
        return package_zip(folder, extras=extras)

    def upload(value, extras=None):
        return client.post(BASE+'/packages', files={'file': ('experiment.zip', archive(value, extras))})

    installed = upload(manifest)
    assert installed.status_code == 200, installed.text
    listed = client.get(BASE+'/experiments/types')
    assert listed.status_code == 200, listed.text
    definition = next(t for t in listed.json() if t['id'] == tool['id'])
    assert definition['package_version'] == '1.0.0' and len(definition['sha256']) == 64
    assert definition['parameters'] == [parameter] and 'entrypoint' not in definition
    exported = client.get(BASE+'/packages/incubation-study/export')
    assert exported.status_code == 200, exported.text
    assert service.catalogue.resolve(tool['id'], 'experiment')[2].validate_values({'DurationHours': 24}) == {'DurationHours': 24}

    invalid = []
    for version in (1, 2, 4):
        invalid.append({**manifest, 'contract_version': version})
    invalid.append({**manifest, 'id': 'experiments'})
    invalid.append({**manifest, 'tools': [tool, tool]})
    for key, value in [('entrypoint', 'handler:run'), ('preview', None), ('inputs', []),
                       ('sources', []), ('confirmation_field', None), ('sql', ''), ('validate', '')]:
        invalid.append({**manifest, 'tools': [{**tool, key: value}]})
    for changes in ({'name': ''}, {'name': '1Invalid'}, {'label': ' '}, {'type': 'boolean'},
                    {'default': None}, {'default': True}, {'default': '24'}, {'default': float('inf')},
                    {'default': 0}, {'min': 49}, {'max': 0}, {'allowed': []},
                    {'allowed': [24, 24.0]}, {'allowed': [True, 24]}, {'allowed': [0, 24]},
                    {'fixed': 'yes'}, {'group': 'other'}, {'unexpected': 1},
                    {'type': 'integer', 'default': 24.5}, {'type': 'integer', 'min': 1.5},
                    {'type': 'text', 'default': 'text'}, {'type': 'choice', 'default': 'A', 'allowed': ['A']}):
        invalid.append({**manifest, 'tools': [{**tool, 'parameters': [{**parameter, **changes}]}]})
    invalid.append({**manifest, 'tools': [{**tool, 'parameters': [parameter, {**parameter, 'name': 'durationhours'}]}]})
    layout = dict(kind='plate96', assignments=[dict(value='Cells', label='Culture', symbol='C')],
                  default=[['A1', 'Cells']], required=['Cells'],
                  rules=[dict(kind='whole_count', parameter='DurationHours', assignment='Cells')])
    for changes in ({'kind': 'plate384'}, {'default': [['A13', 'Cells']]}, {'default': []},
                    {'default': [['A1', 'Cells'], ['A1', 'Cells']]}, {'required': ['missing']},
                    {'rules': [dict(kind='unknown', parameter='DurationHours', assignment='Cells')]},
                    {'rules': [dict(kind='whole_count', parameter='missing', assignment='Cells')]},
                    {'rules': [dict(kind='whole_count', parameter='DurationHours', assignment='missing')]},
                    {'rules': [dict(kind='whole_count', parameter='DurationHours', assignment='Cells')] * 9}):
        invalid.append({**manifest, 'tools': [{**tool, 'layout': {**layout, **changes}}]})
    invalid.append({**manifest, 'tools': [{**tool, 'layout': None}]})
    for value in invalid:
        response = upload(value)
        assert response.status_code == 400, (value, response.status_code, response.text)
        assert service.catalogue.index['incubation-study']['sha256'] == definition['sha256']
    assert upload(manifest, {'handler.py': 'raise RuntimeError("must not execute")'}).status_code == 400
    assert upload({**manifest, 'libraries': ['pyodbc']}).status_code == 400
    with service.catalogue.reserve(tool['id'], 'experiment'):
        assert client.delete(BASE+'/packages/incubation-study').status_code == 409
        assert upload({**manifest, 'version': '1.0.1'}).status_code == 409
    assert upload({**manifest, 'version': '1.0.1', 'tools': [{**tool, 'layout': layout}]}).status_code == 200
    assert client.delete(BASE+'/packages/incubation-study').status_code == 200
    # Version 1 reports normalize their primary source exactly as before. Version 2
    # report/operation execution is exercised by the rest of this check.
    legacy = dict(min_robotcontrol_version='1.0.0b1', contract_version=1, id='legacy-report', name='Legacy report', version='1.0.0',
                  tools=[dict(id='legacy-report', name='Legacy report', kind='report', entrypoint='handler:run')])
    assert upload(legacy, {'handler.py': 'def run(context, inputs):\n    return {}\n'}).status_code == 200
    resolved = service.catalogue.resolve('legacy-report', 'report')[2]
    assert resolved.entrypoint == 'handler:run' and resolved.sources == ['primary']
    assert client.delete(BASE+'/packages/legacy-report').status_code == 200
    assert upload(legacy).status_code == 400
    assert upload({**legacy, 'contract_version': 2}).status_code == 400


def damaged_stage_check(folder, consumer):
    from build_scripts import shoulab_rc_packages
    from backend.services import database_tools
    from backend.utils import data_paths

    stage = folder / 'shoulab-rc-packages'
    shutil.copytree(SHOULAB_RC_PACKAGES, stage)
    shutil.copyfile(SHOULAB_RC_PACKAGES.with_suffix('.sha256.json'), stage.with_suffix('.sha256.json'))
    if consumer == 'build':
        for package in stage.iterdir():
            if package.is_dir():
                shutil.rmtree(package)
        with patch.object(shoulab_rc_packages, 'SHOULAB_RC_PACKAGES', stage):
            try:
                shoulab_rc_packages.staged_packages()
            except ValueError as error:
                assert 'Missing folders' in str(error), error
            else:
                raise AssertionError('Build accepted a marker-only stage')
    else:
        changed = stage / 'culture-history' / 'culture_history.py'
        changed.write_bytes(changed.read_bytes() + b'\n# changed\n')
        with (patch.object(database_tools, '_instance', None),
              patch.object(database_tools, 'get_path_manager', return_value=SimpleNamespace(data_path=folder)),
              patch.object(database_tools, 'SHOULAB_RC_PACKAGES', stage),
              patch.object(data_paths, 'SHOULAB_RC_PACKAGES', stage)):
            try:
                database_tools.get_database_tools()
            except ValueError as error:
                assert changed.name in str(error) and 'build_scripts/shoulab_rc_packages.py' in str(error), error
            else:
                database_tools.close_database_tools()
                raise AssertionError('Fresh source catalogue accepted a changed ShouLab-RC-Packages package')
            assert not (folder / 'database-tools/packages/installed.json').exists()


def run(evidence=ROOT/'test-output/database-verification'):
    evidence.mkdir(parents=True, exist_ok=True)
    checks = []
    with tempfile.TemporaryDirectory(prefix='rc-database-') as temp:
        for consumer in ('build', 'source'):
            damaged_stage_check(Path(temp) / consumer, consumer)
        database = DatabaseFixture(temp)
        service = DatabaseTools(Path(temp)/'tools', SHOULAB_RC_PACKAGES, guard=database.guard)
        configure_fixture_report_sources(service, database)
        from backend.services.scheduling.scheduler_engine import SchedulerEngine
        engine = SchedulerEngine.__new__(SchedulerEngine)
        engine._schedules_lock, engine._jobs_lock = threading.RLock(), threading.RLock()
        engine._database_restore_active = False
        engine.pyhsl_runner = SimpleNamespace(unfinished=lambda: [])
        engine._owned_execution_ids = set()
        safety = SimpleNamespace(storage_healthy=True, active=False, resume_required=False)
        engine._refresh_manual_recovery_state = lambda **kw: safety
        engine._simulation_block_reason = lambda _: None
        engine.process_monitor = SimpleNamespace(get_hamilton_processes=lambda: ['fixture'] if database.busy else [])
        engine.run_log_monitor = SimpleNamespace(snapshots=lambda: [])
        engine.db_manager = SimpleNamespace(get_hxrun_maintenance_state=lambda: SimpleNamespace(enabled=False),
            sqlite_db=SimpleNamespace(_connection_lock=threading.RLock()),
            get_schedule_by_id=lambda _: SimpleNamespace(is_active=True, archived=False, recovery_required=False),
            store_job_execution=lambda _: True)
        from contextlib import contextmanager
        @contextmanager
        def guard():
            with patch('backend.services.scheduling.pyhsl_runner.require_no_active_run'):
                with engine.database_change_guard():
                    yield
        service.guard = guard
        app = FastAPI()
        app.include_router(router)
        app.include_router(legacy_router)
        def user(request: Request):
            token = request.headers.get('authorization', '')
            if not token: raise HTTPException(401)
            return dict(username=token, role='user' if token == 'user' else 'admin')
        app.dependency_overrides[get_current_user] = user
        app.dependency_overrides[get_database_tools] = lambda: service
        try:
            with TestClient(app, client=('127.0.0.1', 1234)) as client:
                client.headers['authorization'] = 'admin'
                packages = client.get(BASE+'/packages').json()
                assert all(p['state'] == 'ready' for p in packages), packages
                assert {p['id'] for p in packages} == {'culture-history', 'delete-experiment', 'evoyeast-experiment', 'plate-data-export', 'champions-experiment'}
                assert client.post('/api/database/query', params={'query': 'DELETE FROM Experiments'}).status_code in (404, 405)
                client.headers['authorization'] = 'user'
                assert client.get(BASE+'/packages').status_code == 403
                assert client.post(BASE+'/operations/delete-experiment/preview', json={'inputs': {'experiment_id': 43}}).status_code == 403
                client.headers['authorization'] = 'admin'
                with TestClient(app, client=('10.1.2.3', 1234), headers={'authorization':'admin','x-forwarded-for':'127.0.0.1'}) as remote:
                    assert remote.get(BASE+'/packages').status_code == 403
                # A tunnel on this computer (cloudflared) connects from loopback and appends the real
                # client after whatever X-Forwarded-For the client sent.
                for relayed in ({'x-forwarded-for': '127.0.0.1, 203.0.113.9'}, {'x-forwarded-for': '203.0.113.9'},
                                {'cf-connecting-ip': '203.0.113.9'}, {'cf-ray': '8c1f-LHR'},
                                {'x-forwarded-for': '127.0.0.1', 'cf-connecting-ip': '127.0.0.1'},
                                {'forwarded': 'for=203.0.113.9;proto=https'}, {'x-real-ip': '203.0.113.9'}):
                    assert client.get(BASE+'/packages', headers=relayed).status_code == 403, relayed
                assert client.get(BASE+'/packages', headers={'x-forwarded-for': '127.0.0.1, ::1'}).status_code == 200
                assert client.get(BASE+'/packages').status_code == 200
                checks.append('Local administrator checks, forwarded-header denial (remote and tunnelled loopback) and retired SQL route: passed')
                experiment_package_checks(client, service, Path(temp)/'experiment-package')
                minimum_version_checks(Path(temp)/'minimum-version', service)
                undeclared_package_checks(client, service)
                checks.append('Undeclared packages install as Needs review and refuse new work; declared sibling remains usable')
                checks.append("Replace Python lowers or clears a draft's minimum; mixed package keeps the installed package's minimum: passed")
                checks.extend(['JSON helper survives build, install and export: passed',
                               'Compatible prerelease minimum is accepted; newer minimum refuses without replacing the installed package: passed',
                               'An installed package whose minimum is newer is listed blocked and cannot be reserved; others still load: passed'])
                checks.append('Version 3 manifest-only experiment catalogue, strict definitions, reserved ID and reservation protection: passed')
                # Exercise the author's actual CLI, then upload its output through HTTP.
                project = Path(temp)/'author-report'
                original = SHOULAB_RC_PACKAGES / 'culture-history/culture_history.py'
                def helper(*args):
                    return subprocess.run([sys.executable, str(ROOT/'build_scripts/database_package.py'), *map(str,args)],
                        cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
                created = helper('create', project, '--script', original, '--name', 'Culture history', '--id', 'culture-history',
                    '--kind', 'report', '--libraries', 'pandas,openpyxl,pyodbc')
                assert created.returncode == 0, created.stderr
                assert (project/'reference'/original.name).read_bytes() == original.read_bytes()
                assert helper('build', project).returncode != 0  # Unfinished adapter cannot masquerade as a package.
                (project/'handler.py').write_bytes(original.read_bytes())
                built = helper('build', project, '--version', '9.0.0')
                assert built.returncode == 0, built.stderr
                authored = (Path(temp)/'culture-history-9.0.0.zip').read_bytes()
                reviewed = client.post(BASE+'/packages/inspect', files={'file': ('report.zip', authored)}).json()
                assert reviewed['current_version'] == json.loads((SHOULAB_RC_PACKAGES / 'culture-history/manifest.json').read_text())['version'] and reviewed['package']['version'] == '9.0.0'
                fields = dict(expected_current=reviewed['current_sha256'], expected_package='culture-history')
                assert client.post(BASE+'/packages', files={'file': ('report.zip', authored)}, data={**fields,'expected_package':'wrong-package'}).status_code == 409
                assert client.post(BASE+'/packages', files={'file': ('report.zip', authored)}, data=fields).status_code == 200
                assert client.post(BASE+'/packages', files={'file': ('report.zip', authored)}, data=fields).status_code == 409
                def report_result():
                    result=client.post(BASE+'/reports/culture-history',json={'inputs':{'experiment_id':42}}).json()
                    deadline=time.monotonic()+20
                    while result['status'] in {'pending','running'}:
                        assert time.monotonic()<deadline
                        time.sleep(.05); result=client.get(BASE+'/reports/'+result['id']).json()
                    return result
                # Neither inspection nor installation imports package Python in the server
                # (10bf346): imports happen only in the report process, so an import failure
                # is reported by that run and a following good update works again.
                poisoned = package_zip(SHOULAB_RC_PACKAGES / 'culture-history', {'version':'9.0.1'},
                    extras={'probe.py': 'raise RuntimeError("inspection executed code")'})
                assert client.post(BASE+'/packages/inspect', files={'file': ('probe.zip', poisoned)}).status_code == 200
                broken = package_zip(SHOULAB_RC_PACKAGES / 'culture-history', {'version':'9.0.1','tools':[
                    {**reviewed['package']['tools'][0], 'entrypoint':'broken:run'}]},
                    extras={'broken.py':'raise RuntimeError("import failure")\ndef run(context, inputs):\n    pass\n'})
                broken_review = client.post(BASE+'/packages/inspect', files={'file': ('broken.zip', broken)})
                assert broken_review.status_code == 200
                broken_fields = dict(expected_current=broken_review.json()['current_sha256'], expected_package='culture-history')
                # A failed activation write (installed.json) keeps the working version and leaves no staged files.
                staged = set(service.catalogue.root.iterdir())
                with patch.object(service.catalogue, '_save', side_effect=OSError('disk full')):
                    assert client.post(BASE+'/packages', files={'file': ('broken.zip', broken)}, data=broken_fields).status_code == 400
                assert set(service.catalogue.root.iterdir()) == staged
                kept = report_result()
                assert kept['status']=='ready' and kept['package_version']=='9.0.0', kept
                installed =client.post(BASE+'/packages', files={'file': ('broken.zip', broken)}, data=broken_fields)
                assert installed.status_code == 200, installed.text
                assert not [name for name in sys.modules if name.endswith('.broken')]
                assert client.get(BASE+'/catalogue',params={'kind':'report'}).json()[0]['package_version']=='9.0.1'
                failed = report_result()
                assert failed['status']=='error' and failed['error'].startswith('Report generation failed') \
                    and failed['error_details']=='import failure', failed
                assert client.get(BASE+'/packages').status_code == 200
                assert helper('build', project, '--version', '9.0.2').returncode == 0
                good = (Path(temp)/'culture-history-9.0.2.zip').read_bytes()
                good_review = client.post(BASE+'/packages/inspect', files={'file': ('report.zip', good)}).json()
                assert good_review['current_version'] == '9.0.1'
                assert client.post(BASE+'/packages', files={'file': ('report.zip', good)},
                    data=dict(expected_current=good_review['current_sha256'], expected_package='culture-history')).status_code == 200
                restored = report_result()
                assert restored['status']=='ready' and restored['package_version']=='9.0.2', restored
                checks.append('Author CLI, non-executing inspection, reviewed update; stale/wrong updates rejected; failed activation keeps 9.0.0; '
                              'import failure stays in the report process and a good update restores reports: passed')
                folder = SHOULAB_RC_PACKAGES / 'delete-experiment'
                def upload(content): return client.post(BASE+'/packages', files={'file': ('package.zip', content, 'application/zip')})
                for content in [package_zip(folder, extras={'../escape.py':'bad'}), package_zip(folder, extras={'binary.exe':'bad'}),
                                package_zip(folder, {'libraries':['not-bundled']}), package_zip(folder, {'contract_version':99}),
                                package_zip(folder, {'id':'collision'})]:
                    assert upload(content).status_code in (400,409)
                assert client.get(BASE+'/catalogue', params={'kind':'operation'}).json()[0]['package_version'] == json.loads((folder/'manifest.json').read_text())['version']
                assert upload(package_zip(folder, {'version':'1.1.0'})).status_code == 200
                assert client.get(BASE+'/catalogue', params={'kind':'operation'}).json()[0]['package_version'] == '1.1.0'
                with service.catalogue.reserve('delete-experiment','operation'):
                    assert client.delete(BASE+'/packages/delete-experiment').status_code == 409
                    assert upload(package_zip(folder)).status_code == 409
                checks.append('Atomic update, incompatible/unsafe packages, collisions and running-package protection: passed')
                def preview(status=200):
                    response = client.post(BASE+'/operations/delete-experiment/preview', json={'inputs': {'experiment_id':43}})
                    assert response.status_code == status, response.text
                    return response.json().get('token')
                def execute(token, confirmation='43'):
                    return client.post(BASE+'/operations/execute', json={'token':token, 'confirmation':confirmation})
                # Preview and execute both take the database change guard: a fault refuses a
                # new preview, and a token reviewed before the fault still cannot execute.
                token = preview()
                assert execute(token,'42').status_code == 400
                database.busy=True
                preview(409)
                assert execute(token).json()['status']=='error'
                database.busy=False
                token=preview(); safety.active=True
                preview(409)
                assert execute(token).json()['status']=='error'
                safety.active=False; token=preview(); safety.storage_healthy=False
                preview(503)
                assert execute(token).json()['status']=='error'
                safety.storage_healthy=True; database.fail_delete=True
                assert execute(preview()).json()['status']=='error'
                with closing(sqlite3.connect(database.path)) as conn, conn: assert conn.execute('SELECT COUNT(*) FROM Experiments WHERE ExperimentID=43').fetchone()[0]==1
                database.fail_delete=False
                token=preview()
                entered, release, launched = threading.Event(), threading.Event(), threading.Event()
                from backend.e2e.database_fixture import Cursor
                original_execute=Cursor.execute
                def hold_delete(cursor, sql, params=()):
                    if sql.startswith('EXEC dbo.DeleteExperiment'):
                        entered.set()
                        assert release.wait(5)
                    return original_execute(cursor,sql,params)
                results=[]
                def launch():
                    execution = SimpleNamespace(schedule_id='fixture', status='pending', start_time=None,
                                                schedule_snapshot={'schedule_id': 'fixture'})
                    with engine.launch_guard(None, execution):
                        launched.set()
                with patch.object(Cursor,'execute',hold_delete):
                    delete_thread=threading.Thread(target=lambda: results.append(execute(token)))
                    delete_thread.start()
                    try:
                        assert entered.wait(3)
                        launch_thread=threading.Thread(target=launch); launch_thread.start()
                        assert not launched.wait(.15)
                    finally:
                        release.set(); delete_thread.join(5); launch_thread.join(5)
                assert launched.is_set() and results[0].json()['status']=='succeeded'
                checks.append('Real scheduler guard blocks recovery/storage faults and serializes launch with delete: passed')
                assert execute(token).json()['status']=='succeeded'
                original = service.catalogue.export('delete-experiment')[0]
                service.catalogue.install(package_zip(SHOULAB_RC_PACKAGES / 'delete-experiment', {'min_robotcontrol_version': None}))
                assert execute(token).json() == results[0].json()
                service.catalogue.install(original)
                checks.append('A receipt for an operation made earlier still replays while its package is Needs review')
                assert database.deletes==1
                checks.append('Typed confirmation, idle block, rollback and duplicate submission: passed')
                response=client.post(BASE+'/reports/culture-history', json={'inputs':{'experiment_id':42}})
                assert response.status_code==200, response.text
                job=response.json()
                deadline=time.monotonic()+30
                while job['status'] in {'pending','running'} and time.monotonic()<deadline:
                    time.sleep(.1); job=client.get(BASE+'/reports/'+job['id']).json()
                assert job['status']=='ready', job
                content=client.get(BASE+'/reports/'+job['id']+'/download').content
                (evidence/'culture-history.xlsx').write_bytes(content)
                workbook=openpyxl.load_workbook(io.BytesIO(content)); sheet=workbook.active
                assert sheet.title=='CultureHistory' and sheet.freeze_panes=='D2'
                assert sheet.max_row==6 and sheet.max_column==15, (sheet.max_row,sheet.max_column)
                client.headers['authorization']='other'
                assert client.get(BASE+'/reports/'+job['id']).status_code==404
                assert client.get(BASE+'/reports/'+job['id']+'/download').status_code==404
                client.headers['authorization']='admin'
                service.jobs[job['id']]['expires']=0; service.cleanup()
                assert client.get(BASE+'/reports/'+job['id']).status_code==404
                checks.append('Excel generation, private download and expiry: passed')
                # Converted_OD and converted_od describe one SQL column, not two.
                with closing(sqlite3.connect(database.path)) as connection, connection:
                    connection.execute('ALTER TABLE CulturesHistory ADD COLUMN Converted_OD REAL')
                    connection.execute('UPDATE CulturesHistory SET Converted_OD=0.75')
                job2=client.post(BASE+'/reports/culture-history', json={'inputs':{'experiment_id':42}}).json()
                deadline=time.monotonic()+20
                while job2['status'] in {'pending','running'} and time.monotonic()<deadline:
                    time.sleep(.05); job2=client.get(BASE+'/reports/'+job2['id']).json()
                assert job2['status']=='ready',job2
                sheet2=openpyxl.load_workbook(io.BytesIO(client.get(BASE+'/reports/'+job2['id']+'/download').content)).active
                assert sheet2.cell(2,4).value==0.75
                with closing(sqlite3.connect(database.path)) as connection, connection:
                    connection.execute('ALTER TABLE CulturesHistory DROP COLUMN Converted_OD')
                checks.append('Converted_OD casing aliases select one column and retain its value: passed')
                with closing(sqlite3.connect(database.path)) as connection, connection:
                    connection.execute('UPDATE Cultures SET WellID=NULL WHERE CultureID IN (1,3)')
                missing=report_result()
                assert missing['status']=='ready',missing
                missing_content=client.get(BASE+'/reports/'+missing['id']+'/download').content
                (evidence/'culture-history.xlsx').write_bytes(missing_content)
                compare_upstream(database,evidence,legacy_strings=True)
                missing_sheet=openpyxl.load_workbook(io.BytesIO(missing_content)).active
                id_columns=[cell.column for cell in missing_sheet[1] if str(cell.value).endswith(' ID')]
                assert {missing_sheet.cell(2,column).value for column in id_columns} == {3,4}
                with closing(sqlite3.connect(database.path)) as connection, connection:
                    connection.execute("UPDATE Cultures SET WellID='A1' WHERE CultureID IN (1,3)")
                    connection.execute('UPDATE Cultures SET PlateID=985 WHERE PlateID=20')
                    connection.execute('UPDATE Descendants SET DescPlateID=985 WHERE DescPlateID=20')
                    for old,new in [(3,98500001),(4,98500002)]:
                        connection.execute('UPDATE Cultures SET CultureID=? WHERE CultureID=?',(new,old))
                        connection.execute('UPDATE CulturesHistory SET CultureID=? WHERE CultureID=?',(new,old))
                        connection.execute('UPDATE Propagation SET ChldCultureID=? WHERE ChldCultureID=?',(new,old))
                    connection.execute('INSERT INTO Cultures VALUES (98500000,985,NULL)')
                extra=report_result()
                assert extra['status']=='ready',extra
                extra_content=client.get(BASE+'/reports/'+extra['id']+'/download').content
                (evidence/'culture-history.xlsx').write_bytes(extra_content)
                compare_upstream(database,evidence,legacy_strings=True)
                extra_sheet=openpyxl.load_workbook(io.BytesIO(extra_content)).active
                assert {extra_sheet.cell(2,column).value for column in id_columns} == {98500001,98500002}
                (evidence/'plate-985-culture-history.xlsx').write_bytes(extra_content)
                with closing(sqlite3.connect(database.path)) as connection, connection:
                    connection.execute('DELETE FROM Cultures WHERE CultureID=98500000')
                    connection.execute('UPDATE Cultures SET PlateID=20 WHERE PlateID=985')
                    connection.execute('UPDATE Descendants SET DescPlateID=20 WHERE DescPlateID=985')
                    for old,new in [(3,98500001),(4,98500002)]:
                        connection.execute('UPDATE Cultures SET CultureID=? WHERE CultureID=?',(old,new))
                        connection.execute('UPDATE CulturesHistory SET CultureID=? WHERE CultureID=?',(old,new))
                        connection.execute('UPDATE Propagation SET ChldCultureID=? WHERE ChldCultureID=?',(old,new))
                (evidence/'culture-history.xlsx').write_bytes(content)
                checks.append('Legacy Data.py workbook parity with selected/ancestral NULL wells and extra culture 98500000 on plate 985: passed')
                # Hold both report jobs while they own their slot and package reservation, checking
                # HTTP admission and package removal. The report itself runs in a spawned process,
                # which a patch here cannot reach, so the hold is on the server side of the job.
                release_reports=threading.Event()
                original_report=service._report
                def held_report(*args):
                    assert release_reports.wait(5)
                    return original_report(*args)
                with patch.object(service,'_report',side_effect=held_report):
                    first=client.post(BASE+'/reports/culture-history',json={'inputs':{'experiment_id':42}}).json()
                    second=client.post(BASE+'/reports/culture-history',json={'inputs':{'experiment_id':42}}).json()
                    try:
                        assert client.post(BASE+'/reports/culture-history',json={'inputs':{'experiment_id':42}}).status_code==429
                        assert client.delete(BASE+'/packages/culture-history').status_code==409
                    finally: release_reports.set()
                    deadline=time.monotonic()+20
                    for running in [first,second]:
                        while client.get(BASE+'/reports/'+running['id']).json()['status'] in {'pending','running'}:
                            assert time.monotonic()<deadline
                            time.sleep(.05)
                checks.append('Two-worker report limit and in-flight removal protection: passed')

                assert client.delete(BASE+'/packages/delete-experiment').status_code==200
            service.close()
            service=DatabaseTools(Path(temp)/'tools', SHOULAB_RC_PACKAGES, guard=database.guard)
            configure_fixture_report_sources(service, database)
            assert not service.catalogue.tools('operation')
            checks.append('Removal persists across restart: passed')
            checks.append(compare_upstream(database, evidence))
        finally:
            service.close()
    (evidence/'http-results.json').write_text(json.dumps(checks, indent=2))
    (evidence/'fixture-manifest.json').write_text(json.dumps({'fixture':'backend/e2e/database_fixture.py',
        'fixture_sha256':hashlib.sha256((ROOT/'backend/e2e/database_fixture.py').read_bytes()).hexdigest(),
        'upstream':(SHOULAB_RC_PACKAGES / 'culture-history/UPSTREAM.txt').read_text()},indent=2))
    print('\n'.join(checks))


def compare_upstream(database, evidence, legacy_strings=False):
    # Execute the unmodified upstream main/calculation functions with only I/O replaced.
    # The committed copy of the Data.py revision named in culture-history/UPSTREAM.txt; do not edit it.
    source=(ROOT/'backend/e2e/culture_history_upstream.py').read_text(encoding='utf-8-sig')
    namespace={}
    exec('import os\nimport re\nimport sys\nfrom datetime import datetime\nfrom typing import *\nimport pandas as pd\nimport pyodbc\n'+source[source.index('def fetch_df('):source.index('if __name__')], namespace)
    namespace.update(log=lambda *args:None, safe_print=lambda *args:None, connect=lambda:database.get_connection(),
                     OUT_DIR=str(evidence), TS='reference', SCRIPT_NAME='reference')
    with pd.option_context('future.infer_string', not legacy_strings), patch('sys.argv',['Data.py','42']):
        assert namespace['main']()==0
    expected=openpyxl.load_workbook(evidence/'Experiment_42_CultureHistory_reference.xlsx').active
    actual=openpyxl.load_workbook(evidence/'culture-history.xlsx').active
    def cells(sheet): return [[(cell.value,cell.number_format,cell.fill.fgColor.rgb,cell.alignment.horizontal) for cell in row] for row in sheet]
    assert cells(actual)==cells(expected)
    assert str(actual.merged_cells)==str(expected.merged_cells)
    return 'Workbook values, order, formatting and propagation merges match pinned upstream: passed'


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--evidence',type=Path,default=ROOT/'test-output/database-verification')
    run(parser.parse_args().evidence.resolve())
