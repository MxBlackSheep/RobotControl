"""Disposable HTTP/browser fixture. Starts no production app, SQL or robot services."""
import asyncio
import base64
import gzip
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from fastapi import FastAPI, Query, Request, WebSocket, HTTPException
from fastapi.responses import FileResponse
from backend.api import logfiles
from backend.api.response_formatter import ResponseFormatter, ResponseMetadata
from backend.services.auth import get_current_user, request_token
from backend.services.h264_encoder import find_ffmpeg, read_flv_packets
from backend.services.streaming_session import FLAG_KEYFRAME, FRAME_HEADER, FRAME_VERSION

temporary = tempfile.TemporaryDirectory(prefix='viewer-e2e-')
fixture = Path(temporary.name)
logs = fixture / 'data' / 'logs'
history = logs / 'history'
history.mkdir(parents=True)
content = 'START-MARKER\r\n' + ('Robot observation αβγ 中文 😀\r\n' * 45000) + ('L' * (1024*1024+7)) + '\r\nEND-MARKER\r\n'
files = []
for name, encoding in [('unicode.log', 'utf-8'), ('utf16.log', 'utf-16')]:
    raw = content.encode(encoding)
    (history / name).write_bytes(raw)
    (history / (name+'.gz')).write_bytes(gzip.compress(raw))
    for path in [f'history/{name}', f'history/{name}.gz']:
        files.append(dict(path=path, entry=None, sha256=hashlib.sha256(content.encode()).hexdigest()))
with zipfile.ZipFile(history / 'logs.zip', 'w', zipfile.ZIP_DEFLATED) as archive:
    archive.writestr('nested/unicode.log', content)
files.append(dict(path='history/logs.zip', entry='nested/unicode.log', sha256=hashlib.sha256(content.encode()).hexdigest()))
ansi = 'ASCII prefix\r\n' * 90000 + 'café\r\n'
(history / 'legacy.log.gz').write_bytes(gzip.compress(ansi.encode('cp1252')))
files.append(dict(path='history/legacy.log.gz',entry=None,sha256=hashlib.sha256(ansi.encode()).hexdigest()))
(history / 'corrupt.gz').write_bytes(b'not gzip')
# The owner's Python log folder holds about 2,000 small rotated files; listings page through them.
rotated = logs / 'rotated'
rotated.mkdir()
for index in range(2000):
    path = rotated / f'robotcontrol_{index:04d}.log'
    path.write_bytes(b'x' * (537 + index * 37 % 4000))
    stamp = time.time() - 86400 * 30 + index * 60
    os.utime(path, (stamp, stamp))
(logs / 'robotcontrol_backend.log').write_text('ACTIVE-START\nCurrent log\nACTIVE-END\n', encoding='utf-8')
evidence = ROOT / 'test-output' / 'viewer-verification'
evidence.mkdir(parents=True, exist_ok=True)
(evidence / 'fixture-manifest.json').write_text(json.dumps(dict(files=files, temporary_root=str(fixture)), indent=2))
camera = dict(width=640, height=480, send_frames=True, disconnect=False, generation='g1')


@asynccontextmanager
async def lifespan(app):
    yield
    if getattr(app.state, 'log_readers', None):
        app.state.log_readers.close()
    if getattr(app.state, "database_tools", None):
        app.state.database_tools.close()
    temporary.cleanup()


app = FastAPI(lifespan=lifespan)
app.state.log_root = logs
app.state.log_reader_cache = fixture / 'cache'
logfiles.LOGFILE_SOURCES['python_log']['path'] = str(logs)
logfiles.LOGFILE_SOURCES['hamilton_logfiles']['path'] = str(logs)


def user(request: Request):
    # The specs sign in with an rc_access cookie naming the user; programs may send Bearer.
    token = request_token(request)
    if token not in {'viewer-admin', 'other-admin', 'viewer-user', 'e2e-admin'}:
        raise HTTPException(401)
    return dict(user_id=token, username=token, role='user' if token == 'viewer-user' else 'admin', session=dict(is_local=False))


app.dependency_overrides[get_current_user] = user
app.include_router(logfiles.router)


@app.middleware('http')
async def fixture_peer(request: Request, call_next):
    # Exercise the real connection classifier with a simulated remote TCP peer.
    if request.headers.get('x-e2e-peer'):
        request.scope['client'] = (request.headers['x-e2e-peer'], 12345)
    return await call_next(request)


@app.get('/api/auth/me')
def me(request: Request):
    return dict(success=True, data=user(request))


# A browser without a sign-in: the real server answers refresh 401 and logout 200.
@app.post('/api/auth/refresh')
def refresh():
    raise HTTPException(401, 'Invalid or expired refresh token')


@app.post('/api/auth/logout')
def logout():
    return dict(success=True, data={})


@app.get('/__e2e/health')
def health(): return dict(ready=True)


@app.post('/__e2e/shutdown')
def shutdown():
    camera['disconnect'] = True
    app.state.server.should_exit = True
    return dict(stopping=True)


@app.get('/__e2e/manifest')
def manifest(): return dict(files=files)


@app.post('/__e2e/readers')
async def reader_control(request: Request):
    body = await request.json()
    manager = logfiles._reader_manager(request)
    if body.get('reset'):
        for reader in list(manager.readers.values()): manager.release(reader.id, reader.owner)
        manager.max_reader_bytes = 1024**3
        manager.max_total_bytes = 2*1024**3
        manager.idle_seconds = 900
    if 'max_reader_bytes' in body: manager.max_reader_bytes=body['max_reader_bytes']
    if 'max_total_bytes' in body: manager.max_total_bytes=body['max_total_bytes']
    if body.get('expire'):
        manager.readers[body['expire']].touched = 0
    if body.get('append'): (logs/'robotcontrol_backend.log').open('a').write('APPENDED\n')
    return dict(readers=len(manager.readers), cache_bytes=manager.total_bytes)


@app.post('/__e2e/camera')
async def set_camera(request: Request):
    camera.update(await request.json())
    return camera


@app.get('/api/pyhsl/status')
def pyhsl_status():
    return dict(state='not_running', reason='PyHSL discovery is unavailable', checked_at=None, run=None,
                last_run=None, deck_clear=dict(clear=None, run_id=None))


# Camera controls follow backend/services/camera_runtime.py: Stop recording stops capture, a
# selection is refused while recording is requested, Connect and Reconnect start capture. The
# fixture finishes each operation at once; /__e2e/camera sets device, capture and recording.
cameras = [dict(id=0, name='Fixture camera', device_identity='fixture-camera'),
           dict(id=1, name='Second camera', device_identity='second-camera')]


@app.get('/api/camera/control-status')
def camera_status():
    capture, recording = camera.get('capture', 'connected'), camera.get('recording', True)
    return dict(data=dict(cameras=cameras, health=dict(device_identity=camera.get('device', 'fixture-camera'),
        generation=camera['generation'], capture_state=capture, no_picture_reason=camera.get('no_picture_reason'),
        recording_state=('recording' if capture == 'connected' else 'error') if recording else 'stopped',
        recording_requested=recording, last_frame_age_seconds=0, error=None, operation=camera.get('operation'))))


def camera_operation(request: Request, action: str, **change):
    if user(request)['role'] != 'admin':
        raise HTTPException(403)
    revision = camera.get('revision', 0) + 1
    camera.update(change, revision=revision,
                  operation=dict(id=f'op-{revision}', revision=revision, action=action, state='succeeded', error=None))
    return dict(success=True, data=dict(operation=camera['operation']))


@app.post('/api/camera/devices/refresh', status_code=202)
def refresh_cameras(request: Request): return camera_operation(request, 'refresh')


@app.patch('/api/camera/selection', status_code=202)
async def select_camera(request: Request):
    if camera.get('recording', True):
        raise HTTPException(409, 'Stop recording before changing the selected camera')
    identity = (await request.json())['device_identity']
    return camera_operation(request, 'select', device=identity, capture='disconnected')


@app.post('/api/camera/connect', status_code=202)
def connect_camera(request: Request):
    return camera_operation(request, 'connect', capture='connected', generation=f"g-connect-{camera.get('revision', 0) + 1}")


@app.post('/api/camera/reconnect', status_code=202)
def reconnect_camera(request: Request): return camera_operation(request, 'reconnect', capture='connected')


@app.post('/api/camera/recording/stop', status_code=202)
def stop_recording(request: Request): return camera_operation(request, 'stop', recording=False, capture='disconnected')


# One run archive: a real file served by FileResponse (Range and 206 as in backend/api/camera.py)
# and a listed clip whose file is gone (404). `cut_after` drops the next download after that
# many bytes; `ranges` records each download's Range header.
recordings = fixture / 'recordings' / 'Fixture run'
recordings.mkdir(parents=True)
(recordings / 'fixture-clip.mp4').write_bytes(bytes(range(256)) * 1200)


@app.get('/api/camera/recordings')
def list_recordings(request: Request):
    user(request)
    videos = [dict(filename='fixture-clip.mp4', timestamp='2026-09-30T13:00:00', size_bytes=256 * 1200),
              dict(filename='missing-clip.mp4', timestamp='2026-09-30T12:59:00', size_bytes=4096)]
    return dict(success=True, data=dict(experiment_folders=[dict(folder_name='Fixture run', video_count=len(videos),
        total_size_bytes=sum(video['size_bytes'] for video in videos), creation_time='2026-09-30T13:00:00', videos=videos)]))


from starlette.responses import Response


class CutResponse(Response):
    """Sends the first `limit` body bytes of `response`, then drops the connection like a failing link."""
    def __init__(self, response: Response, limit: int):
        super().__init__()
        self.response, self.limit = response, limit

    async def __call__(self, scope, receive, send):
        sent = 0
        async def cut(message):
            nonlocal sent
            if message['type'] == 'http.response.body':
                body = message.get('body', b'')
                if sent + len(body) >= self.limit:
                    await send(dict(message, body=body[:self.limit - sent], more_body=True))
                    # A browser drops bytes it has not read yet when the connection fails, so let it read them.
                    await asyncio.sleep(.5)
                    raise ConnectionResetError('fixture cut the download')
                sent += len(body)
            await send(message)
        await self.response(scope, receive, cut)


@app.get('/api/camera/recording/{name}')
def download_recording(name: str, request: Request):
    user(request)
    camera.setdefault('ranges', []).append(request.headers.get('range'))
    path = recordings / name
    if not path.is_file():
        raise HTTPException(404, f"Recording '{name}' not found")
    response = FileResponse(path, filename=name, media_type='video/mp4')
    limit = camera.pop('cut_after', None)
    return CutResponse(response, limit) if limit else response


@app.get('/api/camera/streaming/status')
def streaming_status(): return dict(data=dict(status=dict(active_session_count=0, max_sessions=4)))


@app.post('/api/camera/streaming/session')
def create_session():
    camera['disconnect']=False
    camera['sessions']=camera.get('sessions',0)+1
    return dict(data=dict(session_id='fixture-session',websocket_state='connecting',is_active=True))


@app.delete('/api/camera/streaming/session/{ident}')
def delete_session(ident: str): return dict(success=True)


clips = {}


def fixture_clip(width, height):
    """Two one-second GOPs (30 frames) of H.264 from the bundled ffmpeg, in the server's FLV→Annex-B
    form: red, lime, yellow and magenta 40 px corner squares on blue, so a check can read pixels."""
    if (width, height) not in clips:
        corners = [(0, 0, 'red'), (width - 40, 0, 'lime'), (0, height - 40, 'yellow'), (width - 40, height - 40, 'magenta')]
        boxes = ','.join(f'drawbox=x={x}:y={y}:w=40:h=40:color={color}:t=fill' for x, y, color in corners)
        output = subprocess.run([str(find_ffmpeg()), '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
            '-i', f'color=c=0x244d6b:s={width}x{height}:r=15:d=2', '-vf', boxes, '-c:v', 'libopenh264',
            '-profile:v', 'constrained_baseline', '-b:v', '400k', '-g', '15', '-bf', '0', '-pix_fmt', 'yuv420p',
            '-f', 'flv', 'pipe:1'], capture_output=True, check=True).stdout
        clips[(width, height)] = list(read_flv_packets(io.BytesIO(output)))
    return clips[(width, height)]


@app.websocket('/api/camera/streaming/video/{ident}')
async def video(ws: WebSocket, ident: str):
    # Same wire format as backend/services/streaming_session.py: binary header + one H.264 access
    # unit; JSON control messages from the browser ({type: ack|pause|resume|keepalive}). Like the
    # server, a viewer starts, resumes and changes frame size at a keyframe.
    await ws.accept()
    controls = camera.setdefault('controls', [])
    paused = False
    async def read_controls():
        nonlocal paused
        while True:
            message = await ws.receive_json()
            controls.append(message.get('type'))
            if message.get('type') in ('pause', 'resume'):
                paused = message['type'] == 'pause'
    reader = asyncio.create_task(read_controls())
    sequence, position, size = 0, 0, None
    # A frame is captured every `interval` seconds and stamped then; `burst` > 1 holds frames and
    # sends them together, as a tunnel that delivers unevenly does.
    held, due = [], time.monotonic()
    try:
        while not reader.done():
            if camera['disconnect']:
                await ws.close()
                return
            if camera['send_frames'] and not paused:
                clip = fixture_clip(camera['width'], camera['height'])
                if size != (camera['width'], camera['height']):
                    size, position = (camera['width'], camera['height']), 0
                keyframe, data = clip[position % len(clip)]
                position += 1
                sequence += 1
                held.append(FRAME_HEADER.pack(FRAME_VERSION, sequence, time.time(), size[0], size[1],
                                              FLAG_KEYFRAME if keyframe else 0) + data)
                if len(held) >= camera.get('burst', 1):
                    for frame in held:
                        await ws.send_bytes(frame)
                    held.clear()
            else:
                position = 0  # Resume at the clip's first frame, a keyframe.
                held.clear()
            due = max(due + camera.get('interval', .2), time.monotonic())
            await asyncio.sleep(due - time.monotonic())
    except Exception:
        pass
    finally:
        reader.cancel()


from backend.api.database_tools import router as database_tools_router
from backend.utils.data_paths import SHOULAB_RC_PACKAGES
from backend.services.database_tools import DatabaseTools, get_database_tools
from backend.e2e.database_fixture import DatabaseFixture, configure_fixture_report_sources
database_fixture = DatabaseFixture(fixture)
app.state.database_tools = DatabaseTools(fixture / 'database-tools', SHOULAB_RC_PACKAGES, guard=database_fixture.guard)
configure_fixture_report_sources(app.state.database_tools, database_fixture)
app.dependency_overrides[get_database_tools] = lambda: app.state.database_tools
app.include_router(database_tools_router)


# Same envelope as backend/api/scheduling.py; an idle scheduler with no recovery.
@app.get('/api/scheduling/status/queue')
def queue_status():
    return dict(success=True, data=dict(
        is_running=True,
        queue=dict(queue_size=0, queued_jobs=0, running_jobs=0, max_parallel_jobs=1, capacity_available=True,
                   running_job_details=[], queued_job_details=[], execution_windows=[], hamilton_available=True),
        hamilton=dict(is_running=False),
        manual_recovery=dict(active=False, safety_revision=1, storage_healthy=True, pending_recoveries=[])))


# Same shapes as backend/api/settings.py (no envelope), so Admin settings renders; no lab settings stored.
@app.get('/api/settings/pyhsl')
def pyhsl_location():
    return dict(install_folder='C:\\PyHSL', current_file='C:\\PyHSL\\current.json', data_folder='C:\\PyHSL\\data', error=None)


@app.get('/api/settings/lab')
def lab_settings(): return []


# Same plain object as backend/api/system.py: versions and installed packages for any signed-in user,
# the data folder only for an admin.
@app.get('/api/system/about')
def about(request: Request):
    data = dict(robotcontrol_version='5.0.0', robotcontrol_build='development', pyhsl_release='2026.11.1',
                packages=[dict(id='lab-reports', name='Lab reports', version='1.2.0')])
    if user(request)['role'] == 'admin':
        data['data_folder'] = 'C:\\RobotControl\\data'
    return data


# Same envelope and record fields as backend/api/experiments.py: one finished VENUS run, capped by limit.
@app.get('/api/experiments/recent')
def recent_experiments(limit: int = Query(10, ge=1)):
    runs = [dict(run_guid='5d2c0f3e-0000-4000-8000-000000000001', name='Daily tip wash', runner='venus', started_by='venus',
                 start_time='2026-09-30T08:00:00', duration_minutes=58, status='completed', pyhsl_run_id=None)]
    metadata = ResponseMetadata()
    metadata.add_metadata('operation', 'get_recent_experiments')
    return ResponseFormatter.success(data=runs[:limit], metadata=metadata, message='Recent experiments retrieved successfully')


# Same plain object as backend/api/sqlite_health.py for administrators: healthy storage, nothing to repair.
@app.get('/api/admin/sqlite/{database}/preview')
def sqlite_preview(database: Literal['scheduling', 'authentication'], request: Request):
    if user(request)['role'] != 'admin':
        raise HTTPException(403, 'Administrator access required')
    return dict(healthy=True, structural_error=False, issues=[], token=f'fixture-{database}', message='Checks passed')


# Same envelope as backend/api/access_accounts.py for administrators: no Cloudflare sign-ins awaiting review.
@app.get('/api/admin/access-pending-identities')
def pending_identities(request: Request):
    if user(request)['role'] != 'admin':
        raise HTTPException(403, 'Administrator access required')
    return ResponseFormatter.success(data=[])


@app.get('/api/{path:path}')
def extra_api(path: str):
    return dict(success=True,data=dict(active=False,maintenance_mode=False,experiment_folders=[]))


@app.get('/{path:path}')
def frontend(path: str):
    root=(ROOT/'frontend/dist').resolve()
    target=(root/path).resolve()
    if not target.is_relative_to(root): raise HTTPException(404)
    return FileResponse(target if target.is_file() else root/'index.html')


if __name__ == '__main__':
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=int(os.environ.get('E2E_PORT', 8016)), log_level='warning', proxy_headers=False, timeout_graceful_shutdown=3))
    app.state.server = server
    server.run()
