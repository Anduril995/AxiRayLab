"""限长UTF-8 NDJSON和子进程所有权；stdout专供协议。"""
from __future__ import annotations

import asyncio
import ctypes
import json
import os
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

from axiraylab.contracts import canonical

MAX_MESSAGE = 1024*1024


def encode(value):
    data = canonical(value)+b'\n'
    if len(data) > MAX_MESSAGE:
        raise ValueError('E_MESSAGE_SIZE')
    return data


def read_message(stream):
    line = stream.readline(MAX_MESSAGE+1)
    if not line:
        return None
    if len(line) > MAX_MESSAGE or not line.endswith(b'\n'):
        raise ValueError('E_MESSAGE_SIZE_OR_TRUNCATED')
    return json.loads(line.decode('utf-8'), parse_constant=lambda x: (_ for _ in ()).throw(ValueError('E_NONFINITE')))


class AsyncPipeReader:
    """Windows匿名管道先探测再读，避免后台CRT阻塞读取影响进程创建。"""
    def __init__(self, stream):
        self.stream = stream
        self.buffer = bytearray()
        if os.name == 'nt':
            import msvcrt
            self.handle = msvcrt.get_osfhandle(stream.fileno())
            self.peek = ctypes.WinDLL('kernel32', use_last_error=True).PeekNamedPipe
            self.peek.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                 ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]

    async def read(self):
        if os.name != 'nt':
            return await asyncio.to_thread(read_message, self.stream)
        while True:
            if b'\n' in self.buffer:
                line, _, rest = self.buffer.partition(b'\n')
                self.buffer = bytearray(rest)
                if len(line)+1 > MAX_MESSAGE:
                    raise ValueError('E_MESSAGE_SIZE')
                return json.loads(line.decode('utf-8'), parse_constant=lambda x: (_ for _ in ()).throw(ValueError('E_NONFINITE')))
            if len(self.buffer) >= MAX_MESSAGE:
                raise ValueError('E_MESSAGE_SIZE')
            available = wintypes.DWORD()
            if not self.peek(self.handle, None, 0, None, ctypes.byref(available), None):
                if self.buffer:
                    raise ValueError('E_MESSAGE_TRUNCATED')
                return None
            if available.value:
                self.buffer.extend(os.read(self.stream.fileno(), min(available.value, 65536)))
            else:
                await asyncio.sleep(.01)


def command(role):
    if getattr(sys, 'frozen', False):
        names = {'service': 'AxiRayService.exe', 'compute': 'AxiRayCompute.exe'}
        return [str(Path(sys.executable).parent / names[role]), role]
    return [sys.executable, '-m', 'axiraylab', role]


def child_env():
    env = os.environ.copy()
    env.update(PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', OMP_NUM_THREADS='2',
               OPENBLAS_NUM_THREADS='2', MKL_NUM_THREADS='2', NUMBA_DISABLE_JIT='1')
    return env


class OwnedProcesses:
    """Windows Job Object在父服务异常终止时回收本应用子树。"""
    def __init__(self):
        self.handle = None
        if os.name != 'nt':
            return
        class Basic(ctypes.Structure):
            _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64),
                        ('LimitFlags', wintypes.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t),
                        ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
                        ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD), ('SchedulingClass', wintypes.DWORD)]
        class IO(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in ('r','w','o','rb','wb','ob')]
        class Extended(ctypes.Structure):
            _fields_ = [('BasicLimitInformation', Basic), ('IoInfo', IO), ('ProcessMemoryLimit', ctypes.c_size_t),
                        ('JobMemoryLimit', ctypes.c_size_t), ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel = k
        self.handle = k.CreateJobObjectW(None, None)
        limits = Extended()
        limits.BasicLimitInformation.LimitFlags = 0x2000
        if not self.handle or not k.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            self.close()
            raise OSError('Cannot establish Windows Job Object')

    def assign(self, pid):
        if self.handle:
            process = self.kernel.OpenProcess(0x0100 | 0x0001, False, pid)
            try:
                if not process or not self.kernel.AssignProcessToJobObject(self.handle, process):
                    raise OSError('Cannot assign child to Windows Job Object')
            finally:
                if process:
                    self.kernel.CloseHandle(process)

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


def popen(role):
    return subprocess.Popen(command(role), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=child_env(), shell=False,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
