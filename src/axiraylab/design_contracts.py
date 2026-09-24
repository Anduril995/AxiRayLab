"""固定拓扑Design合同；阈值、尺度和参考场景必须显式提供。"""
from typing import Annotated, Literal

from pydantic import Field, FiniteFloat, model_validator

from axiraylab.contracts import ID, Contract
from axiraylab.optical_contracts import OpticalSystem, Positive, SystemAnalysis

MetricName = Literal['centroid_x_m', 'centroid_y_m', 'received_power_w', 'transmission',
                     'mode_coupling', 'coupled_power_w', 'encircled_80_radius_rad', 'rms_radius_m']
METRIC_UNITS = {'centroid_x_m': 'm', 'centroid_y_m': 'm', 'received_power_w': 'W',
                'transmission': '1', 'mode_coupling': '1', 'coupled_power_w': 'W',
                'encircled_80_radius_rad': 'rad', 'rms_radius_m': 'm'}


class DesignVariable(Contract):
    id: ID
    object_id: ID
    parameter_path: Literal['local_tx', 'local_ty', 'local_tz', 'local_rx', 'local_ry', 'local_rz',
                            'curvature_per_m', 'conic', 'aperture_radius_m']
    unit: Literal['m', 'rad', '1/m', '1']
    scale: Positive
    lower: FiniteFloat
    upper: FiniteFloat
    initial: FiniteFloat
    coupling_group: ID | None = None

    @model_validator(mode='after')
    def bounds(self):
        p = self.parameter_path
        unit = 'rad' if p.startswith('local_r') else ('m' if p.startswith('local_t') or p == 'aperture_radius_m'
                else ('1/m' if p == 'curvature_per_m' else '1'))
        if self.unit != unit or not self.lower <= self.initial <= self.upper or self.lower >= self.upper:
            raise ValueError('E_DESIGN_BOUNDS_UNIT')
        if p.startswith('local_') and not self.lower <= 0 <= self.upper:
            raise ValueError('E_DESIGN_BASELINE_BOUND')
        if p.startswith('local_r') and max(abs(self.lower), abs(self.upper)) > .05:
            raise ValueError('E_DESIGN_ROTATION_DOMAIN')
        return self


class MetricRule(Contract):
    id: ID
    channel_id: ID
    metric: MetricName
    unit: str
    sense: Literal['UPPER', 'LOWER']
    limit: FiniteFloat
    scale: Positive
    guard: Annotated[FiniteFloat, Field(ge=0)]

    @model_validator(mode='after')
    def units(self):
        if self.unit != METRIC_UNITS[self.metric]:
            raise ValueError('E_METRIC_UNIT')
        return self


class DesignObjective(Contract):
    channel_id: ID
    metric: MetricName
    unit: str
    target: FiniteFloat
    scale: Positive
    weight: Positive = 1.

    @model_validator(mode='after')
    def units(self):
        if self.unit != METRIC_UNITS[self.metric]:
            raise ValueError('E_METRIC_UNIT')
        return self


class FrameSeparation(Contract):
    """两坐标原点距离约束，不代表实体厚度或碰撞检测。"""
    id: ID
    first_frame: ID
    second_frame: ID
    minimum_m: Positive
    scale_m: Positive


class RequirementSet(Contract):
    id: ID
    origin: Literal['REFERENCE_EXAMPLE'] = 'REFERENCE_EXAMPLE'
    hard_constraints: Annotated[tuple[MetricRule, ...], Field(min_length=1, max_length=32)]
    frame_separations: Annotated[tuple[FrameSeparation, ...], Field(max_length=16)] = ()
    scope: Literal['FINITE_SCENARIO_OPTICAL_FEASIBILITY'] = 'FINITE_SCENARIO_OPTICAL_FEASIBILITY'


class DesignScenario(Contract):
    id: ID
    # 同一行中的变量偏置同时施加，保留相关性；不得拆开独立重抽样。
    offsets: dict[ID, FiniteFloat]


class DesignSampling(Contract):
    search_samples: Annotated[int, Field(ge=16, le=64)] = 16
    validation_samples: Annotated[int, Field(ge=32, le=128)] = 32

    @model_validator(mode='after')
    def denser(self):
        if self.validation_samples < 2*self.search_samples:
            raise ValueError('E_DESIGN_VALIDATION_GRID')
        return self


class DesignOptimizationRequest(Contract):
    base_snapshot: ID
    variables: Annotated[tuple[DesignVariable, ...], Field(min_length=1, max_length=12)]
    requirements: RequirementSet
    soft_objectives: Annotated[tuple[DesignObjective, ...], Field(min_length=1, max_length=16)]
    channel_ids: Annotated[tuple[ID, ...], Field(min_length=1, max_length=8)]
    sampling_policy: DesignSampling = Field(default_factory=DesignSampling)
    analyses: Annotated[tuple[SystemAnalysis, ...], Field(max_length=8)] = ()
    scenario_set: Annotated[tuple[DesignScenario, ...], Field(max_length=16)] = ()
    validation_scenarios: Annotated[tuple[DesignScenario, ...], Field(max_length=16)] = ()
    max_evaluations: Annotated[int, Field(ge=10, le=10000)] = 400
    time_limit_s: Annotated[FiniteFloat, Field(gt=0, le=60)] = 45.
    seed: Annotated[int, Field(ge=0)] = 42
    validation_seed: Annotated[int, Field(ge=0)] = 43
    approved_starts: Annotated[tuple[tuple[FiniteFloat, ...], ...], Field(max_length=5)] = ()
    aggregation: Literal['MEAN', 'CVAR'] = 'MEAN'
    cvar_alpha: Annotated[FiniteFloat, Field(gt=0, lt=1)] = .9

    @model_validator(mode='after')
    def consistent(self):
        variables = {v.id: v for v in self.variables}
        if len(variables) != len(self.variables) or len({(v.object_id, v.parameter_path) for v in self.variables}) != len(variables):
            raise ValueError('E_DESIGN_DUPLICATE_VARIABLE')
        if len(set(self.channel_ids)) != len(self.channel_ids):
            raise ValueError('E_DESIGN_DUPLICATE_CHANNEL')
        if any(r.channel_id not in self.channel_ids for r in (*self.requirements.hard_constraints, *self.soft_objectives)):
            raise ValueError('E_DESIGN_CHANNEL')
        if {r.channel_id for r in self.requirements.hard_constraints} != set(self.channel_ids):
            raise ValueError('E_DESIGN_CHANNEL_CONSTRAINT_REQUIRED')
        ids = [r.id for r in (*self.requirements.hard_constraints, *self.requirements.frame_separations)]
        if len(ids) != len(set(ids)):
            raise ValueError('E_DESIGN_DUPLICATE_RULE')
        if (len(self.scenario_set)+len(self.validation_scenarios)+1)*(
                len(ids)+len(self.channel_ids)) > 128:
            raise ValueError('E_DESIGN_REPORT_BUDGET: 场景/通道/约束组合超出当前报告规模')
        if len({a.channel_id for a in self.analyses}) != len(self.analyses) or any(a.channel_id not in self.channel_ids for a in self.analyses):
            raise ValueError('E_DESIGN_ANALYSIS_CHANNEL')
        for scenarios in (self.scenario_set, self.validation_scenarios):
            if len({s.id for s in scenarios}) != len(scenarios) or any(s.id == 'NOMINAL' for s in scenarios):
                raise ValueError('E_DESIGN_SCENARIO_ID')
            if any(set(s.offsets)-variables.keys() for s in scenarios):
                raise ValueError('E_DESIGN_SCENARIO_VARIABLE')
        if self.scenario_set and (not self.validation_scenarios or self.seed == self.validation_seed):
            raise ValueError('E_DESIGN_INDEPENDENT_VALIDATION_REQUIRED')
        if {s.id for s in self.scenario_set} & {s.id for s in self.validation_scenarios}:
            raise ValueError('E_DESIGN_VALIDATION_REUSES_SCENARIO')
        if self.scenario_set and {tuple(sorted(s.offsets.items())) for s in self.scenario_set} & {
                tuple(sorted(s.offsets.items())) for s in self.validation_scenarios}:
            raise ValueError('E_DESIGN_VALIDATION_REUSES_SCENARIO')
        for start in self.approved_starts:
            if len(start) != len(variables) or any(not v.lower <= x <= v.upper for v, x in zip(self.variables, start)):
                raise ValueError('E_DESIGN_START')
        return self


class DesignCompute(Contract):
    operation: Literal['design.optimize'] = 'design.optimize'
    snapshot: OpticalSystem
    design: DesignOptimizationRequest
    output_directory: str


class DesignConstraintResult(Contract):
    id: ID
    value: FiniteFloat
    limit: FiniteFloat
    guard: FiniteFloat
    signed_margin: FiniteFloat
    unit: str
    assessment: Literal['PASS', 'FAIL']


class DesignScenarioResult(Contract):
    scenario_id: ID
    offsets: dict[ID, FiniteFloat]
    channels: dict[ID, dict[MetricName, FiniteFloat]]
    constraints: tuple[DesignConstraintResult, ...]
    error: str | None = None


class DesignEvaluation(Contract):
    feasible: bool
    worst_margin: FiniteFloat
    margins: tuple[FiniteFloat, ...]
    objective: FiniteFloat
    scenario_losses: tuple[FiniteFloat, ...]
    scenarios: tuple[DesignScenarioResult, ...]
    samples: int


class DesignCandidate(Contract):
    values: tuple[FiniteFloat, ...]
    evaluation: DesignEvaluation
    validation: DesignEvaluation | None = None


class DesignResult(Contract):
    kind: Literal['DESIGN_RESULT']
    base_snapshot: ID
    request_hash: str
    request: DesignOptimizationRequest
    termination: Literal['CONVERGED', 'INFEASIBLE_SEARCH', 'SOLVER_STOPPED', 'TIME_LIMIT',
                         'EVALUATION_LIMIT', 'CANCELLED', 'VALIDATION_FAILED']
    solver_messages: tuple[dict[str, str | bool], ...]
    evaluations: int
    elapsed_s: FiniteFloat
    before: DesignEvaluation | None
    candidates: Annotated[tuple[DesignCandidate, ...], Field(max_length=3)]
    best_infeasible: DesignCandidate | None
    history: tuple[dict[str, FiniteFloat], ...]
    candidate_values: tuple[FiniteFloat, ...] | None
    feasible: bool
    diff: tuple[dict[str, str | FiniteFloat], ...]
    qualification: Literal['UNQUALIFIED_REFERENCE']
    uncovered: tuple[str, ...]
