"""标量量测与状态估计合同，原始值、标定和相关噪声分别保存。"""
from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, FiniteFloat, model_validator

from axiraylab.contracts import ID, ArtifactRef, Contract, Hash
from axiraylab.optical_contracts import OpticalSystem, Positive

PoseComponent = Literal['local_tx', 'local_ty', 'local_tz', 'local_rx', 'local_ry', 'local_rz']
ObservationMetric = Literal['centroid_x_m', 'centroid_y_m', 'angle_x_rad', 'angle_y_rad']
Matrix = tuple[tuple[FiniteFloat, ...], ...]
UNIT_FACTORS = {'m': 1., 'mm': 1e-3, 'um': 1e-6, 'nm': 1e-9, 'rad': 1., 'mrad': 1e-3, 'urad': 1e-6}


class ScalarCalibration(Contract):
    id: ID
    instrument_id: ID
    frame_id: ID
    input_unit: Literal['m', 'mm', 'um', 'nm', 'rad', 'mrad', 'urad']
    gain: FiniteFloat
    offset_si: FiniteFloat
    traceability: Annotated[str, Field(min_length=1, max_length=512)]

    @model_validator(mode='after')
    def nonzero(self):
        if self.gain == 0:
            raise ValueError('E_CALIBRATION_GAIN')
        return self


class ScalarObservation(Contract):
    id: ID
    channel_id: ID
    frame_id: ID
    metric: ObservationMetric
    calibration_id: ID
    raw_value: FiniteFloat | None
    valid: bool

    @model_validator(mode='after')
    def mask(self):
        if self.valid != (self.raw_value is not None):
            raise ValueError('E_MEASUREMENT_MASK: 缺测必须为null并显式valid=false')
        return self


class MeasurementBundle(Contract):
    id: ID
    snapshot_id: ID
    origin: Literal['MEASURED', 'REFERENCE_EXAMPLE']
    acquired_at: str
    condition_id: ID
    physical_datum_id: ID
    temperature_k: Positive
    assembly_state: Literal['UNCOATED_LOOSE', 'COATED_LOOSE', 'DRY_ASSEMBLED', 'WET_BOND',
                            'GELLED', 'FULLY_CURED', 'RELEASED', 'UNKNOWN']
    calibrations: Annotated[tuple[ScalarCalibration, ...], Field(min_length=1, max_length=32)]
    observations: Annotated[tuple[ScalarObservation, ...], Field(min_length=1, max_length=32)]
    raw_covariance: Matrix
    calibration_covariance_si: Matrix

    @model_validator(mode='after')
    def consistent(self):
        stamp = datetime.fromisoformat(self.acquired_at.replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            raise ValueError('E_MEASUREMENT_TIMEZONE')
        n = len(self.observations)
        if any(len(c) != n or any(len(row) != n for row in c) for c in (self.raw_covariance, self.calibration_covariance_si)):
            raise ValueError('E_MEASUREMENT_COVARIANCE_SHAPE')
        calibrations = {c.id: c for c in self.calibrations}
        if len(calibrations) != len(self.calibrations) or len({o.id for o in self.observations}) != n:
            raise ValueError('E_MEASUREMENT_DUPLICATE_ID')
        if not any(o.valid for o in self.observations):
            raise ValueError('E_MEASUREMENT_NO_VALID_DATA')
        for obs in self.observations:
            cal = calibrations.get(obs.calibration_id)
            if cal is None or cal.frame_id != obs.frame_id:
                raise ValueError('E_MEASUREMENT_CALIBRATION_FRAME')
            angle = obs.metric.startswith('angle_')
            if angle != cal.input_unit.endswith('rad'):
                raise ValueError('E_MEASUREMENT_UNIT')
        return self


class MeasurementImport(Contract):
    path: str
    expected_sha256: Hash


class MeasurementComparison(Contract):
    before_ref: ArtifactRef
    after_ref: ArtifactRef
    cross_covariance_si: Matrix | None = None


class StateVariable(Contract):
    id: ID
    frame_id: ID
    component: PoseComponent
    unit: Literal['m', 'rad']
    role: Literal['TARGET', 'NUISANCE']
    scale: Positive
    lower: FiniteFloat
    upper: FiniteFloat
    maximum_std: Positive

    @model_validator(mode='after')
    def limits(self):
        if not self.lower < 0 < self.upper or self.unit != ('rad' if self.component.startswith('local_r') else 'm'):
            raise ValueError('E_STATE_BOUNDS_UNIT')
        if self.unit == 'rad' and max(abs(self.lower), abs(self.upper)) > .02:
            raise ValueError('E_STATE_ROTATION_DOMAIN')
        return self


class MeasurementCandidate(Contract):
    id: ID
    channel_id: ID
    frame_id: ID
    metric: ObservationMetric
    instrument_id: ID
    expected_std_si: Positive
    duration_s: Positive
    independent_noise: Literal[True] = True


class StateEstimateRequest(Contract):
    measurement_ref: ArtifactRef
    target_element_id: ID
    target_frame_id: ID
    variables: Annotated[tuple[StateVariable, ...], Field(min_length=1, max_length=8)]
    measurement_library: Annotated[tuple[MeasurementCandidate, ...], Field(max_length=8)] = ()
    measurement_round: Annotated[int, Field(ge=0, le=3)] = 0
    samples: Annotated[int, Field(ge=16, le=64)] = 32
    max_evaluations: Annotated[int, Field(ge=30, le=1500)] = 300
    max_whitened_rms: Positive = 3.
    derivative_error_budget_sigma: Positive = .05

    @model_validator(mode='after')
    def unique(self):
        if len({v.id for v in self.variables}) != len(self.variables) or len({(v.frame_id, v.component) for v in self.variables}) != len(self.variables):
            raise ValueError('E_STATE_DUPLICATE_VARIABLE')
        if not any(v.role == 'TARGET' for v in self.variables):
            raise ValueError('E_STATE_TARGET_REQUIRED')
        if any(v.frame_id != self.target_frame_id for v in self.variables if v.role == 'TARGET'):
            raise ValueError('E_STATE_TARGET_FRAME')
        return self


class StateEstimateCompute(Contract):
    operation: Literal['state.estimate'] = 'state.estimate'
    snapshot: OpticalSystem
    measurement: MeasurementBundle
    request: StateEstimateRequest


class StateEstimateResult(Contract):
    kind: Literal['STATE_ESTIMATE'] = 'STATE_ESTIMATE'
    base_snapshot: ID
    measurement_ref: ArtifactRef
    request: StateEstimateRequest
    origin: Literal['MEASURED', 'REFERENCE_EXAMPLE']
    estimated_snapshot: OpticalSystem
    state_values: tuple[FiniteFloat, ...]
    predicted_si: tuple[FiniteFloat, ...]
    valid_observation_ids: tuple[ID, ...]
    whitened_residual: tuple[FiniteFloat, ...]
    jacobian_si: Matrix
    derivative_errors_sigma: tuple[FiniteFloat, ...]
    derivative_steps_si: tuple[FiniteFloat, ...]
    singular_values: tuple[FiniteFloat, ...]
    algebraic_rank: int
    nullspace_scaled: Matrix
    standard_deviations_si: tuple[FiniteFloat | None, ...]
    covariance_si: tuple[tuple[FiniteFloat | None, ...], ...]
    gate: Literal['IDENTIFIED', 'NEEDS_MEASUREMENT', 'JACOBIAN_UNSTABLE', 'BOUNDARY_FIT', 'MODEL_MISMATCH', 'NO_CONVERGENCE']
    measurement_plans: tuple[dict, ...]
    evaluations: int
    covariance_source: Literal['MEASUREMENT_ONLY_LOCAL_LINEAR'] = 'MEASUREMENT_ONLY_LOCAL_LINEAR'
    work_order_allowed: Literal[False] = False
    diagnostics: tuple[str, ...]
