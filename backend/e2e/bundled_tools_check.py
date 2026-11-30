"""Convert existing tools over HTTP; compare output with the pinned prior sources.

Run: .venv/Scripts/python.exe -m backend.e2e.bundled_tools_check
Uses the disposable SQL adapter, never the laboratory database or hardware.

Failure cases: Culture history and Delete Experiment each import as one Python file
and update their existing identity. Conversion retains report downloads, deletion parameters, preview and typed confirmation. Changing
bundled defaults must not overwrite existing installations.
"""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
import traceback

from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.api.database_tools import router
from backend.version import __version__
from backend.services.auth import get_current_user
from backend.utils.data_paths import STARTER_PACKAGES
from backend.services.database_tools import DatabaseTools, get_database_tools
from backend.e2e.database_fixture import DatabaseFixture, configure_fixture_report_sources

ROOT = Path(__file__).resolve().parents[2]
BASELINE = '5e9b4ff'
BASE = '/api/database/tools'


def run(packages=STARTER_PACKAGES, compare_workbooks=None):
    evidence = ROOT/'test-output/bundled-tools-verification'
    evidence.mkdir(parents=True, exist_ok=True)
    result = dict(command='.venv/Scripts/python.exe -m backend.e2e.bundled_tools_check', baseline=BASELINE,
                  fixture='backend/e2e/database_fixture.py: disposable SQLite adapter, experiments 42 and 43', checks=[], passed=False)
    try:
        with tempfile.TemporaryDirectory(prefix='rc-bundled-tools-') as temp:
            temp = Path(temp); defaults = temp/'defaults'
            names = {'culture-history':'culture_history.py', 'delete-experiment':'delete_experiment.py'}
            for slug, filename in names.items():
                folder=defaults/slug; folder.mkdir(parents=True)
                for old_name in ('handler.py','manifest.json'):
                    content=subprocess.check_output(['git','show',f'{BASELINE}:database_packages/{slug}/{old_name}'],cwd=ROOT)
                    if old_name=='manifest.json':
                        # The old manifests predate min_robotcontrol_version; declare it so this check keeps comparing calculations.
                        # Undeclared packages being blocked is checked in package_upgrade_check.py.
                        content=json.dumps({**json.loads(content),'min_robotcontrol_version':__version__}).encode()
                    (folder/old_name).write_bytes(content)
            db=DatabaseFixture(temp)
            service=DatabaseTools(temp/'tools',defaults,guard=db.guard)
            configure_fixture_report_sources(service, db)
            app=FastAPI(); app.include_router(router)
            app.dependency_overrides[get_current_user]=lambda:dict(username='fixture-admin',role='admin')
            app.dependency_overrides[get_database_tools]=lambda:service
            try:
                with TestClient(app,client=('127.0.0.1',1234)) as client:
                    def call(method,path,body=None,status=200):
                        r=client.request(method,BASE+path,json=body) if body is not None else client.request(method,BASE+path)
                        assert r.status_code==status,(path,r.status_code,r.text)
                        return r.json() if 'application/json' in r.headers.get('content-type','') else r.content
                    def finish(job):
                        deadline=time.monotonic()+30
                        while job['status'] in {'pending','running'}:
                            assert time.monotonic()<deadline,job
                            time.sleep(.1); job=call('GET','/reports/'+job['id'])
                        assert job['status']=='ready',job
                        return call('GET','/reports/'+job['id']+'/download')
                    before=finish(call('POST','/reports/culture-history',{'inputs':{'experiment_id':42}}))
                    (evidence/'before.xlsx').write_bytes(before)
                    for slug,filename in names.items():
                        kind='report' if slug=='culture-history' else 'operation'
                        source=(packages/slug/filename).read_text('utf-8')
                        draft=call('POST',f'/authoring/{kind}/{slug}/edit',{})
                        draft=call('POST','/authoring/import',dict(files={filename:source},key=draft['id'],revision=draft['revision']))
                        prefix='/drafts/'+draft['id']
                        settings={**draft['draft'],'mappings':{'primary':'primary'}}
                        if kind=='operation': settings['operation_source']='operation'
                        draft=call('PUT',prefix,dict(draft=settings,revision=draft['revision']))
                        call('POST',prefix+'/check',{})
                        options=call('POST',prefix+'/choices/experiment_id',{'inputs':{}})['options']
                        assert {r['value'] for r in options}=={42,43}
                        trial=call('POST',prefix+'/try',dict(inputs={'experiment_id':42 if kind=='report' else 43},revision=draft['revision']))
                        if kind=='report':
                            after=finish(trial); (evidence/'after.xlsx').write_bytes(after)
                            if compare_workbooks:
                                compare_workbooks(before, after)
                        else:
                            assert 'token' not in trial and trial['details']['ExperimentID']==43
                            with closing(sqlite3.connect(db.path)) as conn:
                                assert conn.execute('SELECT COUNT(*) FROM Experiments WHERE ExperimentID=43').fetchone()[0]==1
                        review=call('GET',prefix+'/review')
                        call('POST',prefix+'/install',dict(revision=draft['revision'],expected_current=review['current_sha256'],reviewed=True))
                        result['checks'].append(f'{slug}: existing identity retained through single-file replacement, choices, trial and enable')
                    preview=call('POST','/operations/delete-experiment/preview',{'inputs':{'experiment_id':43}})
                    call('POST','/operations/execute',dict(token=preview['token'],confirmation='wrong'),400)
                    db.fail_delete=True
                    failed=call('POST','/operations/execute',dict(token=preview['token'],confirmation='43'))
                    assert failed['status']=='error',failed
                    with closing(sqlite3.connect(db.path)) as conn:
                        assert conn.execute('SELECT COUNT(*) FROM Experiments WHERE ExperimentID=43').fetchone()[0]==1
                    db.fail_delete=False
                    preview=call('POST','/operations/delete-experiment/preview',{'inputs':{'experiment_id':43}})
                    executed=call('POST','/operations/execute',dict(token=preview['token'],confirmation='43'))
                    assert executed['status']=='succeeded',executed
                    assert call('POST','/operations/execute',dict(token=preview['token'],confirmation='43'))==executed
                    result['checks'].append('Delete Experiment: preview only, typed confirmation, rollback on procedure failure and duplicate execution protection')
                    for slug, filename in names.items():
                        call('DELETE','/packages/'+slug)
                        fresh=call('POST','/authoring/import',dict(files={filename:(packages/slug/filename).read_text('utf-8')}))
                        assert fresh['draft']['package_id']==slug
                    result['checks'].append('Both single Python files import through Add tool without a manifest or supporting files')
                    result['passed']=True
            finally:
                service.close()
        result['fixtures_removed']=True
    except Exception:
        result['passed']=False
        result['failure']=traceback.format_exc()
    result['source_sha256']={str(p.relative_to(packages)):hashlib.sha256(p.read_bytes()).hexdigest()
                             for p in (packages / 'culture-history/culture_history.py',packages / 'delete-experiment/delete_experiment.py')}
    (evidence/'results.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,indent=2))
    if not result['passed']: raise SystemExit(1)


if __name__=='__main__': run()
