"""资料权利、检索和证据接口；知识不得成为可执行工程规则。"""
from typing import Annotated, Literal

from pydantic import Field, model_validator

from axiraylab.contracts import ID, ArtifactRef, Contract, Hash

Text = Annotated[str, Field(min_length=1, max_length=512, pattern=r'\S')]


class KnowledgePreview(Contract):
    path: Text


class KnowledgeImport(KnowledgePreview):
    expected_sha256: Hash
    title: Text
    upstream_owner: Text
    source_uri: Text
    upstream_revision: Text


class SourceAsset(Contract):
    asset_id: ID
    project_id: ID
    kind: Literal['DOCUMENT'] = 'DOCUMENT'
    title: Text
    upstream_owner: Text
    source_uri: Text
    upstream_revision: Text
    sha256: Hash
    document_ref: ArtifactRef
    scope: Literal['PROJECT'] = 'PROJECT'
    review_status: Literal['QUARANTINED', 'APPROVED', 'REVOKED'] = 'QUARANTINED'
    license_expression: Text = 'UNKNOWN'
    license_file_ref: ArtifactRef | None = None
    notes_ref: ArtifactRef | None = None
    allowed_uses: tuple[Literal['LOCAL_RETRIEVAL'], ...] = ()
    redistribution_allowed: Literal[False] = False
    training_allowed: Literal[False] = False
    commercial_use_allowed: Literal[False] = False
    reviewer: str | None = None
    reviewed_at: str | None = None
    revision: Annotated[int, Field(ge=0)] = 0


class KnowledgeReview(Contract):
    asset_id: ID
    expected_asset_revision: Annotated[int, Field(ge=0)]
    decision: Literal['APPROVED', 'REVOKED']
    license_expression: Text
    license_text: Annotated[str, Field(min_length=1, max_length=16000, pattern=r'\S')]
    review_notes: Annotated[str, Field(min_length=1, max_length=4000, pattern=r'\S')]
    allowed_uses: tuple[Literal['LOCAL_RETRIEVAL'], ...] = ()

    @model_validator(mode='after')
    def rights(self):
        if self.decision == 'APPROVED' and (self.license_expression.strip().upper() == 'UNKNOWN' or self.allowed_uses != ('LOCAL_RETRIEVAL',)):
            raise ValueError('E_RIGHTS: 批准必须有明确权利依据及唯一LOCAL_RETRIEVAL用途')
        if self.decision == 'REVOKED' and self.allowed_uses:
            raise ValueError('E_RIGHTS: 撤销后用途必须为空')
        return self


class KnowledgeSearch(Contract):
    query: Annotated[str, Field(min_length=1, max_length=256)]
    limit: Annotated[int, Field(ge=1, le=6)] = 6


class HistoryQuery(Contract):
    before_seq: Annotated[int | None, Field(gt=0)] = None
    limit: Annotated[int, Field(ge=1, le=50)] = 30


class DatasetEntity(Contract):
    entity_id: ID
    customer_id: ID
    part_id: ID
    batch_id: ID
    topology_family: ID
    time_block: ID
    split: Literal['TRAIN', 'DEVELOPMENT', 'CALIBRATION', 'TEST']


class DatasetManifest(Contract):
    """未来数据包的实体隔离合同；结构校验不代表数据可用于训练。"""
    dataset_id: ID
    kind: Literal['DESIGN_TASK', 'PROCESS_EPISODE']
    source_asset_ids: Annotated[tuple[ID, ...], Field(min_length=1, max_length=128)]
    entities: Annotated[tuple[DatasetEntity, ...], Field(min_length=1, max_length=2000)]

    @model_validator(mode='after')
    def isolation(self):
        if len({e.entity_id for e in self.entities}) != len(self.entities):
            raise ValueError('E_DATASET_ENTITY_DUPLICATE')
        # 每个隔离维度独立约束，不能通过更换复合键中的另一维绕过留出隔离。
        for field in ('customer_id', 'part_id', 'batch_id', 'topology_family', 'time_block'):
            groups = {}
            for entity in self.entities:
                key = getattr(entity, field)
                if key in groups and groups[key] != entity.split:
                    raise ValueError('E_DATASET_SPLIT_LEAKAGE: '+field)
                groups[key] = entity.split
        return self
