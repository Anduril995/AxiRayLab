"""通用顺序光路v2合同；旧单镜快照继续由原v1合同读取。"""
from typing import Annotated, Literal

from pydantic import Field, FiniteFloat, model_validator

from axiraylab.contracts import ID, ArtifactRef, Contract, Frame, Hash, Vec2, Vec3, new_id

Positive = Annotated[FiniteFloat, Field(gt=0)]


class SystemFrame(Frame):
    id: ID
    parent_id: ID = 'WORLD'
    translation_m: Vec3 = (0., 0., 0.)
    calibration_ref: ArtifactRef | None = None
    covariance_ref: ArtifactRef | None = None


class Material(Contract):
    id: ID
    refractive_index: Positive
    wavelength_range_m: tuple[Positive, Positive]
    model: Literal['CONSTANT_IN_BAND'] = 'CONSTANT_IN_BAND'

    @model_validator(mode='after')
    def band(self):
        if self.wavelength_range_m[0] >= self.wavelength_range_m[1]:
            raise ValueError('E_MATERIAL_RANGE')
        return self


class GridSag(Contract):
    x_m: Annotated[tuple[FiniteFloat, ...], Field(min_length=4, max_length=65)]
    y_m: Annotated[tuple[FiniteFloat, ...], Field(min_length=4, max_length=65)]
    sag_m: tuple[tuple[FiniteFloat, ...], ...]
    valid: tuple[tuple[bool, ...], ...]
    interpolation: Literal['CUBIC_SPLINE_COMPLETE_GRID'] = 'CUBIC_SPLINE_COMPLETE_GRID'

    @model_validator(mode='after')
    def grid(self):
        for axis in (self.x_m, self.y_m):
            if any(b <= a for a, b in zip(axis, axis[1:])):
                raise ValueError('E_GRID_AXIS')
        if any(len(rows) != len(self.y_m) or any(len(r) != len(self.x_m) for r in rows)
               for rows in (self.sag_m, self.valid)):
            raise ValueError('E_GRID_SHAPE')
        if not all(all(row) for row in self.valid):
            raise ValueError('E_GRID_MASK: 当前三次插值仅接收完整网格，缺测必须补测')
        return self


class Surface(Contract):
    id: ID
    frame_id: ID
    geometry: Literal['PLANE', 'SPHERE', 'CONIC', 'EVEN_ASPHERE', 'GRID_SAG']
    curvature_per_m: FiniteFloat = 0.
    conic: FiniteFloat = 0.
    # 依次为a4、a6…，第j项单位m^(1-(4+2j))；上游的a2槽显式补零。
    even_coefficients: Annotated[tuple[FiniteFloat, ...], Field(max_length=6)] = ()
    grid: GridSag | None = None
    interaction: Literal['REFLECT', 'REFRACT', 'PASS', 'DETECT']
    aperture_radius_m: Positive
    medium_before: ID
    medium_after: ID
    power_transmission: Annotated[FiniteFloat, Field(ge=0, le=1)] = 1.
    error_map_ref: ArtifactRef | None = None

    @model_validator(mode='after')
    def shape(self):
        if self.geometry in ('PLANE', 'GRID_SAG') and (self.curvature_per_m or self.conic or self.even_coefficients):
            raise ValueError('E_GEOMETRY_FIELDS')
        if self.geometry == 'SPHERE' and self.conic:
            raise ValueError('E_SPHERE_CONIC')
        if self.geometry != 'EVEN_ASPHERE' and self.even_coefficients:
            raise ValueError('E_ASPHERE_FIELDS')
        if (self.geometry == 'GRID_SAG') != (self.grid is not None):
            raise ValueError('E_GRID_REQUIRED')
        if self.error_map_ref is not None:
            raise ValueError('E_ERROR_MAP: 先将合格完整网格作为GRID_SAG显式导入')
        if self.interaction != 'REFRACT' and self.medium_before != self.medium_after:
            raise ValueError('E_MEDIUM: 非折射面不能切换介质')
        if self.interaction == 'DETECT' and self.geometry != 'PLANE':
            raise ValueError('E_DETECTOR_PLANE')
        return self


class Element(Contract):
    id: ID
    surface_ids: Annotated[tuple[ID, ...], Field(min_length=1)]
    mount_id: ID
    state: Literal['UNCOATED_LOOSE', 'COATED_LOOSE', 'DRY_ASSEMBLED', 'WET_BOND',
                   'GELLED', 'FULLY_CURED', 'RELEASED', 'UNKNOWN'] = 'UNKNOWN'
    coating: str = 'UNQUALIFIED'
    allowed_action_families: tuple[Literal['REFERENCE_POSE', 'REFERENCE_PRESCRIPTION'], ...] = ()


class Assembly(Contract):
    id: ID
    frame_id: ID
    element_ids: tuple[ID, ...]


class Source(Contract):
    id: ID
    frame_id: ID
    type: Literal['COLLIMATED_GAUSSIAN'] = 'COLLIMATED_GAUSSIAN'
    origin_m: Vec3 = (0., 0., 0.)
    direction: Vec3 = (0., 0., 1.)
    waist_radius_m: Positive
    half_width_m: Positive
    power_w: Positive = 1.
    medium_id: ID

    @model_validator(mode='after')
    def direction_unit(self):
        if abs(sum(x*x for x in self.direction)-1) > 1e-12 or abs(self.direction[2]) < 1e-8:
            raise ValueError('E_SOURCE_DIRECTION')
        return self


class Detector(Contract):
    id: ID
    surface_id: ID


class Interaction(Contract):
    surface_id: ID
    reverse_media: bool = False


class Channel(Contract):
    id: ID
    wavelength_m: Positive
    source_id: ID
    detector_id: ID
    ordered_interactions: Annotated[tuple[Interaction, ...], Field(min_length=1, max_length=32)]
    polarization: Literal['SCALAR_APPROVED'] = 'SCALAR_APPROVED'


class OpticalSystem(Contract):
    schema_version: Literal['2.0'] = '2.0'
    id: ID = Field(default_factory=lambda: new_id('SYS'))
    origin: Literal['REFERENCE_EXAMPLE', 'SIMULATED'] = 'REFERENCE_EXAMPLE'
    qualification: Literal['UNQUALIFIED_REFERENCE'] = 'UNQUALIFIED_REFERENCE'
    frames: Annotated[tuple[SystemFrame, ...], Field(min_length=1, max_length=64)]
    surfaces: Annotated[tuple[Surface, ...], Field(min_length=1, max_length=32)]
    elements: Annotated[tuple[Element, ...], Field(min_length=1, max_length=32)]
    assemblies: Annotated[tuple[Assembly, ...], Field(min_length=1, max_length=32)]
    channels: Annotated[tuple[Channel, ...], Field(min_length=1, max_length=8)]
    sources: Annotated[tuple[Source, ...], Field(min_length=1, max_length=8)]
    detectors: Annotated[tuple[Detector, ...], Field(min_length=1, max_length=8)]
    materials: Annotated[tuple[Material, ...], Field(min_length=1, max_length=16)]

    @model_validator(mode='after')
    def references(self):
        all_ids = ['WORLD']
        for group in (self.frames, self.surfaces, self.elements, self.assemblies, self.channels,
                      self.sources, self.detectors, self.materials):
            all_ids.extend(x.id for x in group)
        if len(all_ids) != len(set(all_ids)):
            raise ValueError('E_ID_DUPLICATE')
        frames = {f.id: f for f in self.frames}
        for frame in self.frames:
            visited = set()
            current = frame.id
            while current != 'WORLD':
                if current in visited or current not in frames:
                    raise ValueError('E_FRAME_TREE: 环或父节点缺失')
                visited.add(current)
                current = frames[current].parent_id
        surfaces = {s.id: s for s in self.surfaces}
        materials = {m.id: m for m in self.materials}
        sources = {s.id: s for s in self.sources}
        detectors = {d.id: d for d in self.detectors}
        for obj in (*self.surfaces, *self.sources, *self.assemblies):
            if obj.frame_id not in frames:
                raise ValueError('E_FRAME_REFERENCE')
        for source in self.sources:
            if source.medium_id not in materials:
                raise ValueError('E_MATERIAL_REFERENCE')
        for surface in self.surfaces:
            if surface.medium_before not in materials or surface.medium_after not in materials:
                raise ValueError('E_MATERIAL_REFERENCE')
        owned = [sid for e in self.elements for sid in e.surface_ids]
        if len(owned) != len(set(owned)) or set(owned) != set(surfaces):
            raise ValueError('E_SURFACE_OWNERSHIP')
        for element in self.elements:
            if element.mount_id not in frames:
                raise ValueError('E_MOUNT_REFERENCE')
            for sid in element.surface_ids:
                current = surfaces[sid].frame_id
                while current not in ('WORLD', element.mount_id):
                    current = frames[current].parent_id
                if current != element.mount_id:
                    raise ValueError('E_MOUNT_TREE')
        members = [eid for a in self.assemblies for eid in a.element_ids]
        if len(members) != len(set(members)) or set(members) != {e.id for e in self.elements}:
            raise ValueError('E_ASSEMBLY_MEMBERSHIP')
        mounts = {element.id: element.mount_id for element in self.elements}
        for assembly in self.assemblies:
            for element_id in assembly.element_ids:
                current = mounts[element_id]
                while current not in ('WORLD', assembly.frame_id):
                    current = frames[current].parent_id
                if current != assembly.frame_id:
                    raise ValueError('E_ASSEMBLY_TREE')
        for detector in self.detectors:
            if detector.surface_id not in surfaces or surfaces[detector.surface_id].interaction != 'DETECT':
                raise ValueError('E_DETECTOR_REFERENCE')
        for channel in self.channels:
            if channel.source_id not in sources or channel.detector_id not in detectors:
                raise ValueError('E_CHANNEL_REFERENCE')
            medium = sources[channel.source_id].medium_id
            for index, step in enumerate(channel.ordered_interactions):
                if step.surface_id not in surfaces:
                    raise ValueError('E_SURFACE_REFERENCE')
                surface = surfaces[step.surface_id]
                ni, nt = surface.medium_before, surface.medium_after
                if step.reverse_media:
                    ni, nt = nt, ni
                if ni != medium:
                    raise ValueError('E_MEDIUM_CONTINUITY')
                medium = nt
                for name in (ni, nt):
                    low, high = materials[name].wavelength_range_m
                    if not low <= channel.wavelength_m <= high:
                        raise ValueError('E_MATERIAL_RANGE')
                if surface.interaction == 'DETECT' and index != len(channel.ordered_interactions)-1:
                    raise ValueError('E_DETECTOR_ORDER')
            if channel.ordered_interactions[-1].surface_id != detectors[channel.detector_id].surface_id:
                raise ValueError('E_DETECTOR_ORDER')
        return self


class SystemProject(Contract):
    schema_version: Literal['2.0'] = '2.0'
    id: ID
    name: str
    active_revision: int
    snapshot: OpticalSystem


class SystemProposal(Contract):
    schema_version: Literal['2.0'] = '2.0'
    id: ID
    base_revision: int
    candidate: OpticalSystem
    evidence: ArtifactRef
    dependency_hash: Hash
    state: Literal['REVIEW_READY', 'INVALID', 'STALE', 'APPROVED', 'REJECTED', 'COMMITTED']
    reference_only: Literal[True] = True


class SystemImport(Contract):
    path: str


class SystemCreate(Contract):
    path: str
    name: str = 'AxiRayLab neutral reference'


class SystemAnalysis(Contract):
    channel_id: ID
    samples: Annotated[int, Field(ge=16, le=128)] = 32
    padding: Annotated[int, Field(ge=1, le=4)] = 2
    output_half_width_m: Positive = .004
    fresnel_distance_m: Annotated[FiniteFloat, Field(ge=0, le=10)] = 0.
    mode_radius_m: Positive = .001
    mode_offset_m: Vec2 = (0., 0.)
    mode_tilt_rad: Vec2 = (0., 0.)


class FramePatch(Contract):
    frame_id: ID
    translation_local_m: Vec3 = (0., 0., 0.)
    rotation_local_rad: Vec3 = (0., 0., 0.)


class SystemCompute(Contract):
    operation: Literal['system.trace', 'system.evaluate']
    snapshot: OpticalSystem
    analysis: SystemAnalysis
    output_directory: str


class WaveSummary(Contract):
    engine_version: str
    assessment: Literal['INCONCLUSIVE']
    propagation_model: Literal['GEOMETRIC_EXIT_PUPIL_THEN_SCALAR_DIFFRACTION']
    reference_frame_id: ID
    removed_modes: tuple[Literal['PISTON_ONLY'], ...]
    opd_reference_m: FiniteFloat
    pupil_power_w: FiniteFloat
    far_power_w: FiniteFloat
    received_plane_power_w: FiniteFloat
    mapping_relative_power_error: FiniteFloat
    far_edge_fraction: FiniteFloat
    receiving_edge_fraction: FiniteFloat
    mode_coupling: Annotated[FiniteFloat, Field(ge=0, le=1)]
    coupled_power_w: FiniteFloat
    centroid_rad: Vec2
    peak_rad: Vec2
    encircled_80_radius_rad: FiniteFloat
    gaussian_half_angle_rad: None = None
    gaussian_half_angle_status: Literal['NOT_FITTED']
    samples: int
    padding: int
    pupil_dx_m: Positive
    theta_step_rad: Positive
    fresnel_distance_m: FiniteFloat
    far_preview: tuple[tuple[FiniteFloat, ...], ...]
    preview_theta_rad: tuple[FiniteFloat, ...]
    preview_only: Literal[True]
    diagnostics: tuple[str, ...]


class SystemTraceOutput(Contract):
    snapshot_id: ID
    channel_id: ID
    engine_version: str
    origin: Literal['REFERENCE_EXAMPLE', 'SIMULATED']
    assessment: Literal['INCONCLUSIVE']
    reference_frame_id: ID
    input_power_w: Positive
    sampled_input_power_w: FiniteFloat
    received_power_w: FiniteFloat
    transmission: FiniteFloat
    source_window_loss_w: FiniteFloat
    centroid_m: Vec2 | None
    ray_status_counts: dict[Literal['VALID', 'CLIPPED', 'NO_INTERSECTION', 'TIR', 'INVALID_GEOMETRY'], int]
    first_failure_surfaces: dict[ID, int]
    ray_preview_m: tuple[tuple[Vec3, ...], ...]
    preview_only: Literal[True]
    samples: int
    diagnostics: tuple[str, ...]
    wave: WaveSummary | None = None
    resources: dict[ID, ArtifactRef] = Field(default_factory=dict)


class StagedArray(Contract):
    name: ID
    filename: str
    sha256: Hash
    shape: tuple[int, ...]
    dtype: Literal['<f8', '<c16']
    unit: str
    frame_id: ID


class SystemWorkerResult(Contract):
    summary: SystemTraceOutput
    staged_arrays: Annotated[tuple[StagedArray, ...], Field(max_length=11)]
