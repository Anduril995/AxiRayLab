"""开发诊断：实际进程日志和作业状态，供故障定位。"""
import time
from pathlib import Path

from axiraylab.client import Client
from axiraylab.contracts import new_id

with Client() as c:
    print(c.call('project.create', {'path':str(Path('.runtime')/new_id('debug'))}), flush=True)
    job=c.call('optics.trace',revision=0)
    print(job,flush=True)
    for i in range(5):
        time.sleep(2)
        print(c.call('job.get',{'job_id':job['job_id']}),flush=True)
        print(c.logs[-10:],flush=True)
        print(c.events,flush=True)
