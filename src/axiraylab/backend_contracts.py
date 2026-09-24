"""模块能力与干涉任务合同；部署方式和计算能力独立声明。"""
from typing import Literal

from pydantic import Field, FiniteFloat, model_validator

from axiraylab.algorithm_contracts import AlgorithmExecution, AlgorithmPipeline
from axiraylab.contracts import ID, ArtifactRef, Contract


class BackendSpec(Contract):
    id: ID
    version: str
    label: str
    implementation: Literal['ALGORITHM', 'MODEL']
    deployment: Literal['LOCAL', 'ONLINE']
    capabilities: tuple[str, ...]
    input_contract: str
    output_contract: str


class BackendConfig(Contract):
    revision: int = Field(default=0, ge=0)
    disabled: tuple[ID, ...] = ()
    fringe_backend: ID = 'fft-carrier'
    analysis_backend: ID = 'online-api'


class BackendUpdate(Contract):
    expected_revision: int = Field(ge=0)
    disabled: tuple[ID, ...] = ()
    fringe_backend: ID = 'fft-carrier'
    analysis_backend: ID = 'online-api'


class FringeImport(Contract):
    path: str = Field(min_length=1, max_length=4096)


class FringeSettings(Contract):
    pipeline: AlgorithmPipeline = Field(default_factory=AlgorithmPipeline)
    wavelength_m: FiniteFloat = Field(default=632.8e-9, gt=0, le=1e-3)
    carrier_x: FiniteFloat = Field(default=.125, ge=-.45, le=.45)
    carrier_y: FiniteFloat = Field(default=.0625, ge=-.45, le=.45)
    bandwidth: FiniteFloat = Field(default=.035, ge=.005, le=.15)
    aperture_fraction: FiniteFloat = Field(default=.65, ge=.2, le=.8)
    phase_sign: Literal[-1, 1] = 1
    remove_tilt: bool = True
    reference: str = Field(default='所填载频定义的平面参考波', min_length=1, max_length=256)
    roi: tuple[int, int, int, int] | None = None

    @model_validator(mode='after')
    def separation(self):
        distance = (self.carrier_x**2+self.carrier_y**2)**.5
        if distance < 3*self.bandwidth or max(abs(self.carrier_x), abs(self.carrier_y))+self.bandwidth >= .5:
            raise ValueError('E_CARRIER: 侧带与零频/奈奎斯特边界的间隔不足')
        if self.roi and (min(self.roi) < 0 or min(self.roi[2:]) < 64):
            raise ValueError('E_ROI: ROI为x,y,width,height，宽高至少64像素')
        return self


class FringeSolve(Contract):
    image_ref: ArtifactRef
    settings: FringeSettings = Field(default_factory=FringeSettings)


class FringeCompute(Contract):
    operation: Literal['fringe.solve'] = 'fringe.solve'
    image_path: str
    image_sha256: str
    origin: Literal['MEASURED', 'REFERENCE_EXAMPLE']
    settings: FringeSettings
    output_directory: str


class FringeView(Contract):
    result_ref: ArtifactRef


class FringeExplain(FringeView):
    pass


class FringeMetrics(Contract):
    pv_m: FiniteFloat = Field(ge=0)
    rms_m: FiniteFloat = Field(ge=0)


class FringeCoefficient(Contract):
    name: str
    value_m: FiniteFloat


class FringeQuality(Contract):
    sideband_energy_fraction: FiniteFloat = Field(ge=0, le=1)
    min_modulation: FiniteFloat = Field(ge=0)
    high_frequency_rms: FiniteFloat = Field(ge=0)
    valid_pixels: int = Field(gt=0)
    unwrap_order_difference_rad: FiniteFloat = Field(ge=0)


class FringeResult(Contract):
    algorithms: tuple[AlgorithmExecution, ...] = ()
    backend_id: Literal['fft-carrier'] = 'fft-carrier'
    backend_version: Literal['1.0'] = '1.0'
    settings: FringeSettings
    raw_metrics: FringeMetrics
    metrics: FringeMetrics
    residual_metrics: FringeMetrics
    quality: FringeQuality
    zernike: tuple[FringeCoefficient, ...] = Field(min_length=6, max_length=6)
    basis: str
    assessment: Literal['INCONCLUSIVE'] = 'INCONCLUSIVE'
    reference: str
    suggestions: tuple[str, ...]
    origin: Literal['MEASURED', 'REFERENCE_EXAMPLE']
    image_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
