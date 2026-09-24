"""受限参考工艺合同；预测量不赋予制造或实际执行资格。"""
from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, FiniteFloat, model_validator

from axiraylab.contracts import ID, ArtifactRef, Contract, Vec3
from axiraylab.design_contracts import DesignEvaluation, DesignObjective, RequirementSet
from axiraylab.measurement_contracts import Matrix, StateEstimateResult
from axiraylab.optical_contracts import OpticalSystem, Positive, SystemAnalysis

Pose6 = tuple[FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat]
ZERO_COV = ((0.,)*6,)*6


class ExecutionRecord(Contract):
    proposal_id: ID
    actual_pose_delta: Pose6 | None
    observed_at: str
    source_record: Annotated[str, Field(min_length=1, max_length=512)]
    origin: Literal['USER_REPORTED', 'REFERENCE_EXAMPLE']

    @model_validator(mode='after')
    def time(self):
        if datetime.fromisoformat(self.observed_at.replace('Z', '+00:00')).tzinfo is None:
            raise ValueError('E_EXECUTION_TIMEZONE')
        return self


class ShimItem(Contract):
    serial_number: ID
    thickness_m: Positive
    standard_uncertainty_m: Annotated[FiniteFloat, Field(ge=0)]
    material_id: ID
    area_m2: Positive
    parallelism_rad: Annotated[FiniteFloat, Field(ge=0)]
    available: bool


class ReferenceAction(Contract):
    family: Literal['RIGID_POSE_ADJUST', 'SUPPORT_REMOVAL', 'SHIM_REPLACE', 'BOND_PRESET']
    element_id: ID
    frame_id: ID
    serial_number: ID
    pose_lower: Pose6
    pose_upper: Pose6
    pose_tolerance: tuple[Positive, Positive, Positive, Positive, Positive, Positive]
    allow_axial_drop: bool = False
    support_xy_m: tuple[tuple[FiniteFloat, FiniteFloat], ...] = ()
    minimum_removal_m: Vec3 = (0., 0., 0.)
    maximum_removal_m: Vec3 = (1e-6, 1e-6, 1e-6)
    old_shim_thickness_m: Vec3 = (0., 0., 0.)
    shim_options: tuple[tuple[ShimItem, ...], ...] = ()
    shim_material_id: ID | None = None
    minimum_shim_area_m2: Annotated[FiniteFloat, Field(ge=0)] = 0.
    maximum_parallelism_rad: Annotated[FiniteFloat, Field(ge=0)] = 1e-4
    process_covariance: Matrix = ZERO_COV
    origin: Literal['REFERENCE_EXAMPLE'] = 'REFERENCE_EXAMPLE'

    @model_validator(mode='after')
    def domain(self):
        if any(lo > 0 or hi < 0 or lo > hi for lo, hi in zip(self.pose_lower, self.pose_upper)):
            raise ValueError('E_ACTION_BOUNDS')
        if max(abs(v) for v in (*self.pose_lower[3:], *self.pose_upper[3:])) > .02:
            raise ValueError('E_ACTION_ROTATION_DOMAIN')
        if len(self.process_covariance) != 6 or any(len(row) != 6 for row in self.process_covariance):
            raise ValueError('E_PROCESS_COVARIANCE_SHAPE')
        if self.family in ('SUPPORT_REMOVAL', 'SHIM_REPLACE') and len(self.support_xy_m) != 3:
            raise ValueError('E_SUPPORT_COUNT')
        if any(not 0 <= lo <= hi for lo, hi in zip(self.minimum_removal_m, self.maximum_removal_m)):
            raise ValueError('E_REMOVAL_LIMIT')
        if self.family == 'SHIM_REPLACE':
            if len(self.shim_options) != 3 or any(not 1 <= len(x) <= 20 for x in self.shim_options) or self.shim_material_id is None:
                raise ValueError('E_SHIM_CANDIDATES')
            known = {}
            for row in self.shim_options:
                if len({s.serial_number for s in row}) != len(row):
                    raise ValueError('E_SHIM_DUPLICATE')
                for item in row:
                    if item.serial_number in known and known[item.serial_number] != item:
                        raise ValueError('E_SHIM_CONFLICTING_SERIAL')
                    known[item.serial_number] = item
        return self


class CompensateRequest(Contract):
    estimate_ref: ArtifactRef
    action: ReferenceAction
    requirements: RequirementSet
    soft_objectives: tuple[DesignObjective, ...]
    analyses: tuple[SystemAnalysis, ...] = ()
    bond_model_ref: ArtifactRef | None = None
    bond_features: tuple[FiniteFloat, ...] = ()
    glue_id: ID | None = None
    batch_id: ID | None = None
    temperature_k: Positive = 293.15
    uncertainty_samples: Annotated[int, Field(ge=4, le=32)] = 16
    seed: Annotated[int, Field(ge=0)] = 42
    max_evaluations: Annotated[int, Field(ge=50, le=2000)] = 500


class BondTrainingRequest(Contract):
    model_id: ID
    frame_id: ID
    glue_id: ID
    batch_id: ID
    temperature_range_k: tuple[Positive, Positive]
    feature_names: Annotated[tuple[ID, ...], Field(max_length=3)]
    feature_units: tuple[str, ...]
    features: Matrix
    changes_pose: tuple[Pose6, ...]
    entity_ids: tuple[ID, ...]
    test_features: Matrix
    test_changes_pose: tuple[Pose6, ...]
    test_entity_ids: tuple[ID, ...]
    measurement_covariance: Matrix
    acceptance_tolerance: tuple[Positive, Positive, Positive, Positive, Positive, Positive]
    origin: Literal['REFERENCE_EXAMPLE'] = 'REFERENCE_EXAMPLE'

    @model_validator(mode='after')
    def sizes(self):
        n, p = len(self.features), len(self.feature_names)
        if n < p+8 or n > 128 or len(self.changes_pose) != n or len(self.entity_ids) != n:
            raise ValueError('E_BOND_TRAINING_SIZE')
        if len(self.feature_units) != p or any(len(row) != p for row in (*self.features, *self.test_features)):
            raise ValueError('E_BOND_FEATURE_SHAPE')
        if len(self.test_features) < 2 or len(self.test_features) > 32 or len(self.test_changes_pose) != len(self.test_features) or len(self.test_entity_ids) != len(self.test_features):
            raise ValueError('E_BOND_TEST_SIZE')
        if len(set(self.entity_ids)) != n or len(set(self.test_entity_ids)) != len(self.test_entity_ids) or set(self.entity_ids) & set(self.test_entity_ids):
            raise ValueError('E_BOND_ENTITY_LEAKAGE')
        if self.temperature_range_k[0] >= self.temperature_range_k[1]:
            raise ValueError('E_BOND_TEMPERATURE_RANGE')
        if len(self.measurement_covariance) != 6 or any(len(row) != 6 for row in self.measurement_covariance):
            raise ValueError('E_BOND_NOISE_SHAPE')
        return self


class BondModel(Contract):
    id: ID
    frame_id: ID
    glue_id: ID
    batch_id: ID
    temperature_range_k: tuple[Positive, Positive]
    feature_names: tuple[ID, ...]
    feature_units: tuple[str, ...]
    feature_center: tuple[FiniteFloat, ...]
    feature_scale: tuple[Positive, ...]
    feature_lower: tuple[FiniteFloat, ...]
    feature_upper: tuple[FiniteFloat, ...]
    coefficients: Matrix
    gram_inverse: Matrix
    residual_covariance: Matrix
    process_covariance: Matrix | None
    measurement_covariance: Matrix
    accepted: bool
    heldout_errors: tuple[Pose6, ...]
    origin: Literal['REFERENCE_EXAMPLE'] = 'REFERENCE_EXAMPLE'
    work_order_allowed: Literal[False] = False


class BondFitCompute(Contract):
    operation: Literal['process.fit_bond'] = 'process.fit_bond'
    request: BondTrainingRequest


class TifRequest(Contract):
    surface_id: ID
    frame_id: ID
    absolute_reference_id: ID
    surface_state: Literal['UNCOATED_LOOSE']
    height_error_m: Annotated[tuple[FiniteFloat, ...], Field(min_length=1, max_length=256)]
    valid: tuple[bool, ...]
    response_m_per_s: Matrix
    maximum_dwell_s: Annotated[tuple[Positive, ...], Field(min_length=1, max_length=64)]
    forbidden_positions: tuple[bool, ...]
    maximum_removal_m: tuple[Positive, ...]
    residual_tolerance_m: Positive
    origin: Literal['REFERENCE_EXAMPLE'] = 'REFERENCE_EXAMPLE'

    @model_validator(mode='after')
    def dimensions(self):
        n, k = len(self.height_error_m), len(self.maximum_dwell_s)
        if len(self.valid) != n or not any(self.valid) or len(self.maximum_removal_m) != n or len(self.forbidden_positions) != k:
            raise ValueError('E_TIF_SHAPE')
        if len(self.response_m_per_s) != n or any(len(row) != k or any(x < 0 for x in row) for row in self.response_m_per_s):
            raise ValueError('E_TIF_RESPONSE')
        return self


class TifCompute(Contract):
    operation: Literal['process.solve_tif'] = 'process.solve_tif'
    request: TifRequest


class TifResult(Contract):
    kind: Literal['TIF_REFERENCE'] = 'TIF_REFERENCE'
    request: TifRequest
    dwell_s: tuple[FiniteFloat, ...]
    removal_m: tuple[FiniteFloat, ...]
    residual_m: tuple[FiniteFloat, ...]
    solver_status: str
    feasible: bool
    work_order_allowed: Literal[False] = False
    diagnostics: tuple[str, ...]


class CompensateCompute(Contract):
    operation: Literal['compensate.solve'] = 'compensate.solve'
    snapshot: OpticalSystem
    estimate: StateEstimateResult
    request: CompensateRequest
    bond_model: BondModel | None = None


class CompensateResult(Contract):
    kind: Literal['COMPENSATE_RESULT'] = 'COMPENSATE_RESULT'
    base_snapshot: ID
    request: CompensateRequest
    feasible: bool
    gate: str
    candidate: OpticalSystem | None
    predicted_final: OpticalSystem | None = None
    pose_delta: Pose6 | None
    support_removal_m: Vec3 | None = None
    shim_serials: tuple[ID, ...] = ()
    before: DesignEvaluation | None = None
    after: DesignEvaluation | None = None
    worst_case_margin: FiniteFloat | None = None
    uncertainty_margins: tuple[FiniteFloat, ...] = ()
    uncertainty_cases: tuple[DesignEvaluation, ...] = ()
    uncertainty_seed: int
    candidates_screened: int = 0
    evaluations: int = 0
    work_order_allowed: Literal[False] = False
    diagnostics: tuple[str, ...]
