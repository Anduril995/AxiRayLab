"""明确标记的中性参考处方；全部输入均为SI，未赋予实物资格。"""
from axiraylab.optical_contracts import (
    Assembly,
    Channel,
    Detector,
    Element,
    Interaction,
    Material,
    OpticalSystem,
    Source,
    Surface,
    SystemFrame,
)


def reference_system():
    return OpticalSystem(
        frames=(SystemFrame(id='BASE'), SystemFrame(id='SOURCE_FRAME', parent_id='BASE'),
                SystemFrame(id='AP1_FRAME', parent_id='BASE', translation_m=(0., 0., .05)),
                SystemFrame(id='AP2_FRAME', parent_id='BASE', translation_m=(0., 0., .1)),
                SystemFrame(id='DET_FRAME', parent_id='BASE', translation_m=(0., 0., .2))),
        surfaces=tuple(Surface(id=name, frame_id=frame, geometry='PLANE', interaction=interaction,
                               aperture_radius_m=.006, medium_before='VACUUM', medium_after='VACUUM')
                       for name, frame, interaction in (('AP1', 'AP1_FRAME', 'PASS'),
                                                       ('AP2', 'AP2_FRAME', 'PASS'), ('DET', 'DET_FRAME', 'DETECT'))),
        elements=tuple(Element(id='E_'+s, surface_ids=(s,), mount_id='BASE',
                               allowed_action_families=('REFERENCE_POSE', 'REFERENCE_PRESCRIPTION'))
                       for s in ('AP1', 'AP2', 'DET')),
        assemblies=(Assembly(id='ASSEMBLY', frame_id='BASE', element_ids=('E_AP1', 'E_AP2', 'E_DET')),),
        channels=(Channel(id='CH1550', wavelength_m=1.55e-6, source_id='SOURCE', detector_id='DETECTOR',
                          ordered_interactions=tuple(Interaction(surface_id=s) for s in ('AP1', 'AP2', 'DET'))),),
        sources=(Source(id='SOURCE', frame_id='SOURCE_FRAME', waist_radius_m=.001,
                        half_width_m=.004, medium_id='VACUUM'),),
        detectors=(Detector(id='DETECTOR', surface_id='DET'),),
        materials=(Material(id='VACUUM', refractive_index=1., wavelength_range_m=(.4e-6, 2.e-6)),))
