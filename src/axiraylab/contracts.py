"""生产契约单一来源；全部物理量用SI，嵌套对象保持不可变。"""
from __future__ import annotations

import hashlib
import json
import math
import uuid
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, TypeAdapter, model_validator

ID = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")]
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Vec3 = tuple[FiniteFloat, FiniteFloat, FiniteFloat]
Vec2 = tuple[FiniteFloat, FiniteFloat]
Origin = Literal['MEASURED', 'SIMULATED', 'PREDICTED_PROCESS', 'REFERENCE_EXAMPLE']
Assessment = Literal['PASS', 'FAIL', 'UNMEASURED', 'INCONCLUSIVE', 'OUT_OF_DOMAIN']
JobState = Literal['QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED', 'TIMED_OUT', 'INTERRUPTED']
TaskState = Literal['CREATED', 'PLAN_REVIEW', 'READY', 'RUNNING', 'NEEDS_MEASUREMENT',
                    'PROPOSAL_REVIEW', 'PAUSED_USER', 'PAUSED_BUDGET', 'FAILED', 'CANCELLED', 'COMPLETED']


def new_id(prefix: str) -> str:
    return f'{prefix}-{uuid.uuid4().hex}'


def canonical(value) -> bytes:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode='json')
    def convert(item):
        if isinstance(item, BaseModel):
            return item.model_dump(mode='json')
        raise TypeError(f'Unsupported canonical type: {type(item).__name__}')
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False,
                      default=convert).encode('utf-8')


def content_hash(value) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True, validate_default=True)
    schema_version: Literal['1.0'] = '1.0'


class Diagnostic(Contract):
    code: ID
    message: str
    severity: Literal['INFO', 'WARNING', 'BLOCKING']


class Quantity(Contract):
    quantity_type: Literal['LENGTH', 'ANGLE', 'TIME', 'TEMPERATURE', 'PRESSURE']
    unit: Literal['m', 'rad', 's', 'K', 'Pa']
    value: FiniteFloat

    @model_validator(mode='after')
    def unit_matches(self):
        units = dict(LENGTH='m', ANGLE='rad', TIME='s', TEMPERATURE='K', PRESSURE='Pa')
        if units[self.quantity_type] != self.unit:
            raise ValueError('E_UNIT: 物理量与SI单位不匹配')
        return self


class Frame(Contract):
    id: ID = 'M1-MOUNT-WORLD-ALIGNED'
    parent_id: Literal['WORLD'] = 'WORLD'
    translation_m: Vec3 = (0., 0., .1)
    quaternion_wxyz: tuple[FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat] = (1., 0., 0., 0.)
    pivot_local_m: Vec3 = (0., 0., 0.)

    @model_validator(mode='after')
    def valid_rotation(self):
        q = self.quaternion_wxyz
        if abs(sum(x*x for x in q)-1) > 1e-12 or next((x for x in q if x != 0), 0) < 0:
            raise ValueError('E_FRAME: 四元数必须归一且符号规范化')
        return self


class ArtifactRef(Contract):
    hash: Hash
    kind: Literal['json', 'array'] = 'json'
    size_bytes: Annotated[int, Field(ge=0, le=256*1024*1024)]
    dtype: Literal['<f8', '<c16'] | None = None
    shape: tuple[int, ...] = ()
    unit: str | None = None
    frame_id: ID | None = None
    axis_order: tuple[str, ...] = ()
    producer: ID | None = None


class OpticalModelSnapshot(Contract):
    id: ID = Field(default_factory=lambda: new_id('S'))
    origin: Literal['REFERENCE_EXAMPLE'] = 'REFERENCE_EXAMPLE'
    element_id: Literal['M1'] = 'M1'
    surface_id: Literal['M1-FRONT'] = 'M1-FRONT'
    frame: Frame = Field(default_factory=Frame)
    normal_local: Vec3 = (-math.sqrt(.5), 0., math.sqrt(.5))
    source_origin_m: Vec3 = (0., 0., 0.)
    source_direction: Vec3 = (0., 0., 1.)
    detector_point_m: Vec3 = (.2, 0., .1)
    detector_normal: Vec3 = (1., 0., 0.)
    wavelength_m: Annotated[FiniteFloat, Field(gt=0)] = 1.55e-6
    beta_rad: Annotated[FiniteFloat, Field(ge=-100e-6, le=100e-6)] = 10e-6
    support_xy_m: tuple[Vec2, Vec2, Vec2] = ((-.01, 0.), (.01, 0.), (0., .02))
    # 参考夹具已有支撑位姿增量；严禁省略轴向下降对光路的影响。
    support_pose: Vec3 = (0., 0., 0.)
    engine: Literal['optiland'] = 'optiland'
    qualification: Literal['UNQUALIFIED_REFERENCE'] = 'UNQUALIFIED_REFERENCE'


class Measurement(Contract):
    id: ID = Field(default_factory=lambda: new_id('MEAS'))
    snapshot_id: ID
    frame_id: ID = 'WORLD'
    origin: Origin = 'REFERENCE_EXAMPLE'
    values: Vec2
    units: tuple[Literal['m'], Literal['rad']] = ('m', 'rad')
    standard_deviations: Vec2 = (1e-7, 1e-6)

    @model_validator(mode='after')
    def positive_noise(self):
        if min(self.standard_deviations) <= 0:
            raise ValueError('E_COVARIANCE: 标准差必须为正')
        return self


class MetricResult(Contract):
    id: ID
    snapshot_id: ID
    value_si: FiniteFloat | None
    unit_si: Literal['m', 'rad']
    origin: Origin = 'REFERENCE_EXAMPLE'
    assessment: Assessment = 'INCONCLUSIVE'
    limit_si: FiniteFloat | None = None
    reference_frame_id: ID = 'WORLD'

    @model_validator(mode='after')
    def assessment_requires_rule(self):
        if self.assessment in ('PASS', 'FAIL') and (self.limit_si is None or self.value_si is None):
            raise ValueError('E_ASSESSMENT: 缺少数值或规则不能判定通过/失败')
        return self


class TraceResult(Contract):
    snapshot_id: ID
    engine_version: str
    points_m: tuple[Vec3, ...]
    outgoing_direction: Vec3
    metrics: tuple[MetricResult, ...]
    diagnostics: tuple[str, ...] = ('理想单镜参考；未覆盖孔径、波前、偏振和实物工艺误差',)


class ComputeRequest(Contract):
    operation: Literal['optics.trace', 'compensation.solve']
    snapshot: OpticalModelSnapshot
    measurement: Measurement | None = None
    allow_axial_drop: bool = True
    max_removal_m: Annotated[FiniteFloat, Field(gt=0, le=1e-5)] = 1e-6


class CompensationResult(Contract):
    estimated_snapshot: OpticalModelSnapshot | None = None
    estimate_beta_rad: FiniteFloat
    estimate_std_rad: FiniteFloat
    observability_rank: int
    solver_success: bool
    feasible: bool
    removal_m: Vec3
    pose_delta: Vec3
    before: TraceResult
    after: TraceResult
    candidate: OpticalModelSnapshot
    manufacturing_qualified: Literal[False] = False
    work_order_allowed: Literal[False] = False
    diagnostics: tuple[str, ...]


class Project(Contract):
    id: ID
    name: str
    active_revision: int
    snapshot: OpticalModelSnapshot


class Proposal(Contract):
    id: ID
    base_revision: int
    candidate: OpticalModelSnapshot
    evidence: ArtifactRef
    dependency_hash: Hash
    state: Literal['REVIEW_READY', 'INVALID', 'STALE', 'APPROVED', 'REJECTED', 'COMMITTED']
    reference_only: Literal[True] = True


class Approval(Contract):
    id: ID
    proposal_id: ID
    proposal_hash: Hash
    dependency_hash: Hash
    actor: str
    expires_at: FiniteFloat
    state: Literal['ACTIVE', 'STALE', 'CONSUMED', 'REVOKED'] = 'ACTIVE'


class Job(Contract):
    id: ID
    request_id: ID
    snapshot_id: ID
    state: JobState
    result: ArtifactRef | None = None
    error: str | None = None


class TaskRun(Contract):
    id: ID
    business_mode: Literal['Design', 'Compensate'] = 'Compensate'
    permission_mode: Literal['Ask', 'Plan', 'Execute'] = 'Plan'
    state: TaskState = 'CREATED'
    provider: Literal['REPLAY_TEST', 'QWEN_LOCAL'] = 'QWEN_LOCAL'
    tool_budget: Annotated[int, Field(ge=1, le=20)] = 8
    model_budget: Annotated[int, Field(ge=1, le=20)] = 8
    timeout_s: Annotated[int, Field(ge=1, le=600)] = 120


class CallTool(Contract):
    kind: Literal['call_tool']
    tool_name: ID
    arguments: dict
    user_visible_summary: Annotated[str, Field(max_length=2000)] = ''


class AskUser(Contract):
    kind: Literal['ask_user']
    question: str
    missing_fields: tuple[str, ...] = ()


class ProposePlan(Contract):
    kind: Literal['propose_plan']
    goal: str
    steps: tuple[str, ...]
    snapshot_id: ID


class Finish(Contract):
    kind: Literal['finish']
    summary: str
    result_ids: tuple[ID, ...] = ()


AgentAction = Annotated[Union[CallTool, AskUser, ProposePlan, Finish], Field(discriminator='kind')]
action_adapter = TypeAdapter(AgentAction)


class Request(Contract):
    protocol_version: Literal['1.0'] = '1.0'
    request_id: ID
    message_type: Literal['REQUEST'] = 'REQUEST'
    method: ID
    expected_revision: int | None = None
    params: dict = Field(default_factory=dict)


class Empty(Contract):
    pass


class ProjectPath(Contract):
    path: str
    name: str = 'AxiRayLab reference'


class EditParameters(Contract):
    beta_rad: Annotated[FiniteFloat, Field(ge=-100e-6, le=100e-6)]


class SolveParameters(Contract):
    allow_axial_drop: bool = True
    max_removal_m: Annotated[FiniteFloat, Field(gt=0, le=1e-5)] = 1e-6
    measurement: Measurement | None = None


class ProposalID(Contract):
    proposal_id: ID


class CommitParameters(Contract):
    approval_id: ID


class JobID(Contract):
    job_id: ID


class ArtifactParameters(Contract):
    ref: ArtifactRef
