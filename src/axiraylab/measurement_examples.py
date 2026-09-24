"""解析参考夹具：探测器偏移(+100,-50)µm，合成读数(-100,+50)µm。"""
from axiraylab.design_contracts import DesignObjective, MetricRule, RequirementSet
from axiraylab.measurement_contracts import (
    MeasurementBundle,
    ScalarCalibration,
    ScalarObservation,
    StateEstimateRequest,
    StateVariable,
)
from axiraylab.process_contracts import CompensateRequest, ReferenceAction
from axiraylab.system_examples import reference_system


def reference_compensation_system():
    model = reference_system()
    return model.model_copy(update={'elements': tuple(e.model_copy(update={
        'state': 'DRY_ASSEMBLED' if e.id == 'E_DET' else 'UNCOATED_LOOSE'}) for e in model.elements)})


def reference_measurement(system):
    reference = reference_compensation_system()
    if system.model_dump(exclude={'id'}) != reference.model_dump(exclude={'id'}):
        raise ValueError('E_REFERENCE_FIXTURE: 合成量测仅适用于新建修配参考夹具')
    return MeasurementBundle(id='REFERENCE_XY', snapshot_id=system.id, origin='REFERENCE_EXAMPLE',
        acquired_at='2026-09-22T00:00:00+00:00', condition_id='SYNTHETIC_CONSTANT', physical_datum_id='REFERENCE_DETECTOR_DATUM', temperature_k=293.15,
        assembly_state='DRY_ASSEMBLED',
        calibrations=(ScalarCalibration(id='CAL_REF', instrument_id='SYNTHETIC_CAMERA', frame_id='DET_FRAME',
            input_unit='um', gain=1., offset_si=0., traceability='解析合成参考，不代表仪器标定'),),
        observations=(ScalarObservation(id='X', channel_id='CH1550', frame_id='DET_FRAME', metric='centroid_x_m',
            calibration_id='CAL_REF', raw_value=-100., valid=True),
            ScalarObservation(id='Y', channel_id='CH1550', frame_id='DET_FRAME', metric='centroid_y_m',
            calibration_id='CAL_REF', raw_value=50., valid=True)),
        raw_covariance=((.01, .004), (.004, .04)), calibration_covariance_si=((0., 0.), (0., 0.)))


def reference_estimate(measurement_ref):
    return StateEstimateRequest(measurement_ref=measurement_ref, target_element_id='E_DET', target_frame_id='DET_FRAME',
        variables=tuple(StateVariable(id=axis.upper(), frame_id='DET_FRAME', component='local_t'+axis,
            unit='m', role='TARGET', scale=1e-4, lower=-1e-3, upper=1e-3, maximum_std=1e-6) for axis in ('x', 'y')))


def reference_compensate(estimate_ref):
    constraints = [MetricRule(id='POWER', channel_id='CH1550', metric='received_power_w', unit='W',
                              sense='LOWER', limit=.95, scale=1., guard=0.)]
    for axis in ('x', 'y'):
        for sense, sign in (('UPPER', 1.), ('LOWER', -1.)):
            constraints.append(MetricRule(id=axis.upper()+'_'+sense, channel_id='CH1550', metric='centroid_'+axis+'_m',
                unit='m', sense=sense, limit=sign*1e-6, scale=1e-6, guard=0.))
    return CompensateRequest(estimate_ref=estimate_ref, action=ReferenceAction(family='RIGID_POSE_ADJUST',
        element_id='E_DET', frame_id='DET_FRAME', serial_number='REFERENCE_DETECTOR',
        pose_lower=(-.001, -.001, 0., 0., 0., 0.), pose_upper=(.001, .001, 0., 0., 0., 0.),
        pose_tolerance=(1e-8, 1e-8, 1e-8, 1e-7, 1e-7, 1e-7)),
        requirements=RequirementSet(id='REFERENCE_ZERO_CENTROID', hard_constraints=tuple(constraints)),
        soft_objectives=tuple(DesignObjective(channel_id='CH1550', metric='centroid_'+axis+'_m', unit='m',
                                              target=0., scale=1e-6) for axis in ('x', 'y')))
