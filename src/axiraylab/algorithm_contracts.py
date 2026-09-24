"""传统算法链合同；默认配置保持既有数值路径。"""
from typing import Literal

from pydantic import Field, FiniteFloat

from axiraylab.contracts import Contract


class AlgorithmPipeline(Contract):
    preprocess: Literal['identity', 'gaussian'] = 'identity'
    phase: Literal['unwrap-xy', 'unwrap-yx'] = 'unwrap-xy'
    gaussian_sigma_px: FiniteFloat = Field(default=.5, ge=.1, le=1.)


class AlgorithmUpdate(Contract):
    expected_revision: int = Field(ge=0)
    pipeline: AlgorithmPipeline


class AlgorithmSpec(Contract):
    id: str
    version: str
    label: str
    stage: Literal['preprocess', 'spectrum', 'phase', 'analysis']
    description: str
    input: str
    output: str
    parameters: tuple[str, ...]
    implementation: str
    status: Literal['available', 'archived'] = 'available'
    source_url: str = ''
    license: str = ''


class AlgorithmExecution(Contract):
    id: str
    version: str
    parameters: dict[str, str | float | bool]
