"""一次一作业的计算进程；第三方输出重定向到stderr。"""
import contextlib
import json
import os
import sys
import threading

from axiraylab.contracts import ComputeRequest, canonical
from axiraylab.transport import encode, read_message


def main():
    try:
        raw = read_message(sys.stdin.buffer)
        if raw.get('operation') == 'fringe.solve':
            from axiraylab.backend_contracts import FringeCompute
            request = FringeCompute.model_validate_json(canonical(raw))
        elif raw.get('operation') in ('state.estimate', 'compensate.solve', 'process.fit_bond', 'process.solve_tif'):
            from axiraylab.measurement_contracts import StateEstimateCompute
            from axiraylab.process_contracts import BondFitCompute, CompensateCompute, TifCompute
            schema = {'state.estimate': StateEstimateCompute, 'compensate.solve': CompensateCompute,
                      'process.fit_bond': BondFitCompute, 'process.solve_tif': TifCompute}[raw['operation']]
            request = schema.model_validate_json(canonical(raw))
        elif raw.get('operation') == 'design.optimize':
            from axiraylab.design_contracts import DesignCompute
            request = DesignCompute.model_validate_json(canonical(raw))
        elif raw.get('operation') in ('system.trace', 'system.evaluate'):
            from axiraylab.optical_contracts import SystemCompute
            request = SystemCompute.model_validate_json(canonical(raw))
        else:
            request = ComputeRequest.model_validate_json(canonical(raw))
        cancelled = threading.Event()
        finished = threading.Event()
        def listen():
            try:
                # Windows CRT的阻塞read会持有fd锁，第三方初始化查询stdin时可能死锁。
                # 先查询管道可读字节，仅在已有完整消息时读取。
                import ctypes
                import msvcrt
                from ctypes import wintypes
                peek = ctypes.WinDLL('kernel32', use_last_error=True).PeekNamedPipe
                peek.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                 ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
                handle = msvcrt.get_osfhandle(sys.stdin.fileno())
                while not finished.wait(.05):
                    available = wintypes.DWORD()
                    if not peek(handle, None, 0, None, ctypes.byref(available), None):
                        return
                    if available.value:
                        message = os.read(sys.stdin.fileno(), min(available.value, 1024))
                        if message and json.loads(message).get('cancel'):
                            cancelled.set()
                            return
            except (ValueError, OSError):
                pass
        threading.Thread(target=listen, daemon=True).start()
        with contextlib.redirect_stdout(sys.stderr):
            if request.operation == 'fringe.solve':
                from .fringe import execute as execute_fringe
                result = execute_fringe(request, cancelled)
            elif request.operation == 'state.estimate':
                from .measurement import estimate
                result = estimate(request, cancelled).model_dump(mode='json')
            elif request.operation == 'compensate.solve':
                from .compensate import compensate
                result = compensate(request, cancelled).model_dump(mode='json')
            elif request.operation == 'process.fit_bond':
                from .process import fit_bond
                result = fit_bond(request.request).model_dump(mode='json')
            elif request.operation == 'process.solve_tif':
                from .process import solve_tif
                result = solve_tif(request.request).model_dump(mode='json')
            elif request.operation == 'design.optimize':
                from axiraylab.design_contracts import DesignResult

                from .design import optimize
                result = DesignResult.model_validate_json(canonical(optimize(request, cancelled))).model_dump(mode='json')
            elif request.operation in ('system.trace', 'system.evaluate'):
                from .system import execute_system
                result = execute_system(request)
            else:
                from .core import execute
                result = execute(request).model_dump(mode='json')
        finished.set()
        if cancelled.is_set():
            raise ValueError('E_CANCELLED')
        response = {'ok': True, 'result': result}
    except Exception as exc:
        response = {'ok': False, 'error': str(exc)}
    sys.stdout.buffer.write(encode(response))
    sys.stdout.buffer.flush()


if __name__ == '__main__':
    main()
