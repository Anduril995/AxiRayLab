"""GUI/CLI共享Service客户端；后台持续排空输出，避免管道死锁。"""
import queue
import threading
import time

from axiraylab.contracts import Request, new_id
from axiraylab.transport import OwnedProcesses, encode, popen, read_message


class Client:
    def __init__(self):
        self.owned = OwnedProcesses()
        self.process = popen('service')
        try:
            self.owned.assign(self.process.pid)
        except Exception:
            self.process.kill()
            raise
        self.pending = {}
        self.events = {}
        self.lock = threading.Lock()
        self.write_lock = threading.Lock()
        self.condition = threading.Condition()
        self.logs = []
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._logs, daemon=True).start()

    def _read(self):
        try:
            while (data := read_message(self.process.stdout)) is not None:
                if data.get('message_type') == 'EVENT':
                    with self.condition:
                        self.events[data['job_id']] = data
                        self.condition.notify_all()
                else:
                    with self.lock:
                        waiter = self.pending.get(data.get('request_id'))
                    if waiter:
                        waiter.put(data)
        except Exception as exc:
            self.logs.append(str(exc))
        finally:
            with self.lock:
                for waiter in self.pending.values():
                    waiter.put({'status': 'ERROR', 'error': 'E_SERVICE_EXIT'})
            with self.condition:
                self.condition.notify_all()

    def _logs(self):
        for line in iter(self.process.stderr.readline, b''):
            self.logs.append(line.decode('utf-8', errors='replace').rstrip())
            self.logs[:] = self.logs[-200:]

    def call(self, method, params=None, revision=None, request_id=None, timeout=30):
        request = Request(request_id=request_id or new_id('REQ'), method=method,
                          expected_revision=revision, params=params or {})
        waiter = queue.Queue()
        with self.lock:
            self.pending[request.request_id] = waiter
        try:
            with self.write_lock:
                self.process.stdin.write(encode(request))
                self.process.stdin.flush()
            result = waiter.get(timeout=timeout)
            if result['status'] == 'ERROR':
                raise RuntimeError(result['error'])
            return result.get('result', result)
        finally:
            with self.lock:
                self.pending.pop(request.request_id, None)

    def wait_job(self, job_id, timeout=120):
        end = time.monotonic()+timeout
        with self.condition:
            while time.monotonic() < end:
                event = self.events.get(job_id)
                if event and event['event_type'] != 'JOB_HEARTBEAT':
                    return event['payload']
                if self.process.poll() is not None:
                    raise RuntimeError('E_SERVICE_EXIT')
                self.condition.wait(min(1, max(0, end-time.monotonic())))
        raise TimeoutError('E_CLIENT_TIMEOUT')

    def run(self, method, params=None, revision=None):
        accepted = self.call(method, params, revision)
        job = self.wait_job(accepted['job_id'])
        if job['state'] != 'SUCCEEDED':
            raise RuntimeError(job.get('error') or job['state'])
        return self.call('artifact.get', {'ref': job['result']})

    def close(self):
        if self.process.poll() is None:
            try:
                self.call('service.shutdown', timeout=5)
                self.process.wait(timeout=8)
            except Exception:
                self.process.kill()
                self.process.wait(timeout=5)
        self.owned.close()
        for pipe in (self.process.stdin, self.process.stdout, self.process.stderr):
            pipe.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
