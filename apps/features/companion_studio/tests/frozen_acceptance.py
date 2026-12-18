"""Exercise a trusted local Studio package. Never runs as part of unittest discovery.

Run with the build venv using frozen_acceptance.py --package <.ndpkg> --sha256 <digest>.
Only use locally built packages. A digest checks identity, not trust.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

from PIL import Image

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT), str(ROOT / 'apps/framework/worker')]
from apps.features.companion_studio.tests.test_studio import make_character_png, make_chroma_sprite_sheet


class FrozenStudio:
    def __init__(self, exe: Path, root: Path, manifest: dict):
        self.exe = exe
        self.manifest = manifest
        self.data = root / 'host/modules/companion-studio/data'
        self.env = {k: v for k, v in os.environ.items() if k.upper() in {
            'PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'NUMBER_OF_PROCESSORS', 'PROCESSOR_ARCHITECTURE',
        }}
        paths = {
            'OPENDESK_MODULE_DATA_DIR': self.data, 'OPENDESK_DATA_DIR': root / 'host',
            'OPENDESK_AI_CONFIG_DIR': root / 'host/config/ai', 'USERPROFILE': root / 'profile',
            'APPDATA': root / 'profile/roaming', 'LOCALAPPDATA': root / 'profile/local',
            'TEMP': root / 'tmp', 'TMP': root / 'tmp',
        }
        for key, directory in paths.items():
            directory.mkdir(exist_ok=True, parents=True)
            self.env[key] = str(directory)

    def __enter__(self):
        self.proc = subprocess.Popen(
            [str(self.exe)], cwd=self.exe.parent, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW)
        self.replies = queue.Queue()
        self.sent = 0

        def read():
            for line in self.proc.stdout:
                self.replies.put(line)
            self.replies.put(None)

        self.reader = threading.Thread(target=read, daemon=True)
        self.reader.start()
        return self

    def __exit__(self, kind, error, tb):
        try:
            if self.proc.poll() is None:
                self.proc.stdin.close()
                try:
                    self.proc.wait(10)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(5)
                if kind is None:
                    raise AssertionError('Worker did not stop explicitly')
        finally:
            self.reader.join(timeout=5)
            self.proc.stdout.close()
            self.proc.stdin.close()

    def call(self, method, **params):
        self.sent += 1
        frame = json.dumps(dict(protocolVersion=1, id=str(self.sent), method=method, params=params)).encode()
        assert len(frame) <= 65536
        self.proc.stdin.write(frame + b'\n')
        self.proc.stdin.flush()
        reply = self.replies.get(timeout=15)
        assert reply and len(reply.rstrip(b'\r\n')) <= 2 * 1024 * 1024, method
        parsed = json.loads(reply)
        assert parsed['protocolVersion'] == 1 and parsed['id'] == str(self.sent), method
        assert 'result' in parsed, (method, parsed.get('error'))
        return parsed['result']

    def check_identity(self):
        identity = self.call('module.identity')
        assert identity == {k: self.manifest[k] for k in ('id', 'version', 'hostApi')}
        capabilities = self.call('runtime.hello')['capabilities']
        assert set(self.manifest['methods']) <= set(capabilities)
        print('Started', self.proc.pid, identity)

    def upload(self, kind, content):
        uid = self.call('studio.upload.begin', kind=kind, fileName=kind + '.png', totalBytes=len(content))['uploadId']
        for i in range(0, len(content), 1024):
            self.call('studio.upload.chunk', uploadId=uid, dataBase64=base64.b64encode(content[i:i+1024]).decode())
        assert self.call('studio.upload.finish', uploadId=uid)['bytes'] == len(content)
        return uid

    def render(self, pid, action, large=False):
        cols, rows, side, cell = (6, 4, 768, 256) if large else (3, 2, 512, 128)
        upload = self.upload('sprite', make_chroma_sprite_sheet(cols, rows, cell))
        start = self.call('studio.job.start', projectId=pid, actionId=action, engine='local_sprite',
                          uploadId=upload, cols=cols, rows=rows, canvasSize=side, matteMode='green',
                          loopMode='cycle', useAiPlan=False)
        assert start['status'] == 'running'
        return start['jobId']

    def wait(self, job, status, progress=0):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            item = self.call('studio.job.poll', jobId=job)
            assert item['jobId'] == job
            if item['status'] == status and item['progress'] >= progress:
                return item
            assert item['status'] == 'running', (status, item['status'], item['error'])
            time.sleep(.01)
        raise TimeoutError((job, status))

    def stop(self):
        assert self.call('runtime.shutdown')['status'] == 'stopping'
        assert self.proc.wait(10) == 0
        assert not list((self.data / 'uploads').glob('worker-*'))
        print('Normal exit', self.proc.pid)

    def snapshot(self):
        # The final response can beat the job thread's upload-release finally block.
        limit = time.monotonic() + 3
        while any((self.data / 'uploads').rglob('up_*')) and time.monotonic() < limit:
            time.sleep(.01)
        assert not any((self.data / 'uploads').rglob('up_*'))
        return {p.relative_to(self.data): hashlib.sha256(p.read_bytes()).digest()
                for p in self.data.rglob('*') if p.is_file() and p.suffix != '.lock' and p.name != '.lease'}


def exercise(worker: FrozenStudio):
    with worker as w:
        w.check_identity()
        assert not w.call('studio.bootstrap')['projects']
        character = w.upload('character', make_character_png())
        pid = w.call('studio.project.create', label='Acceptance', uploadId=character)['id']
        ids = dict(projectId=pid, actionId='idle')
        job = w.render(pid, 'idle')
        w.wait(job, 'running')
        w.call('runtime.ping')
        completed = w.wait(job, 'completed')
        revision = completed['result']['previewRevision']
        with Image.open(w.data / 'projects' / pid / 'actions/idle/idle.png') as image:
            assert image.n_frames == 6 and image.size == (512, 512)
            for i in range(image.n_frames):
                image.seek(i)
                image.load()
        print('Rendered and decoded 6 frames')

        before = w.snapshot()
        job = w.render(pid, 'idle', large=True)
        w.wait(job, 'running', 75)
        ack = w.call('studio.job.cancel', jobId=job)
        assert ack['status'] in ('running', 'cancelled')
        assert w.wait(job, 'cancelled')['result'] is None
        assert w.call('studio.action.preview', **ids)['previewRevision'] == revision
        assert w.snapshot() == before
        print('Cancelled revision, previous action preserved')

        a = w.render(pid, 'wave', large=True)
        b = w.render(pid, 'thinking', large=True)
        w.wait(a, 'running')
        w.wait(b, 'running')
        w.call('studio.job.cancel', jobId=b)
        w.wait(b, 'cancelled')
        w.wait(a, 'completed')
        assert set(w.call('studio.bootstrap')['projects'][0]['actions']) == {'idle', 'wave'}
        print('Concurrent tasks completed and cancelled independently')

        job = w.render(pid, 'idle', large=True)
        w.wait(job, 'running', 75)
        w.call('studio.upload.begin', kind='sprite', fileName='partial.png', totalBytes=256)
        w.stop()
        published = w.snapshot()
        assert all(published[k] == v for k, v in before.items() if k.name != 'projects.json')

    with worker as w:
        w.check_identity()
        assert w.call('studio.action.preview', **ids)['previewRevision'] == revision
        assert w.snapshot() == published
        job = w.render(pid, 'idle', large=True)
        w.wait(job, 'running', 75)
        # Only this freshly created fixture process, never a lookup by PID or name.
        w.proc.terminate()
        assert w.proc.wait(10) != 0
        print('Forced exit during render', w.proc.pid)

    with worker as w:
        w.check_identity()
        projects = w.call('studio.bootstrap')['projects']
        assert len(projects) == 1 and projects[0]['id'] == pid
        assert set(projects[0]['actions']) == {'idle', 'wave'}
        assert w.call('studio.action.preview', **ids)['previewRevision'] == revision
        assert w.snapshot() == published, 'Interrupted render left files or changed the previous edition'
        job = w.call('studio.job.start', engine='rematte', canvasSize=384, **ids)
        assert w.wait(job['jobId'], 'completed')['result']['meta']['canvasSize'] == 384
        assert w.call('studio.action.preview', **ids)['previewRevision'] != revision
        w.stop()
    print('Restart, cleanup and rematte verified')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', required=True, type=Path)
    parser.add_argument('--sha256', required=True)
    args = parser.parse_args()
    if not __debug__ or sys.platform != 'win32':
        parser.error('Run on Windows with Python assertions enabled')
    with args.package.open('rb') as source, tempfile.TemporaryDirectory() as temp:
        if hashlib.file_digest(source, 'sha256').hexdigest() != args.sha256.lower():
            parser.error('Wrong package digest')
        source.seek(0)
        root = Path(temp)
        with zipfile.ZipFile(source) as archive:
            manifest = json.loads(archive.read('manifest.json'))
            if manifest['id'] != 'companion-studio' or manifest['worker'] != 'worker/module-worker.exe':
                parser.error('Expected a Companion Studio package')
            archive.extractall(root / 'package')
        exercise(FrozenStudio(root / 'package' / manifest['worker'], root, manifest))


if __name__ == '__main__':
    main()
