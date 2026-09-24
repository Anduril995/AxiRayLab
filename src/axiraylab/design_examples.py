"""参考探测面横向定位设计；阈值仅用于软件验收。"""
from axiraylab.design_contracts import (
    DesignObjective,
    DesignOptimizationRequest,
    DesignScenario,
    DesignVariable,
    MetricRule,
    RequirementSet,
)


def reference_design(system):
    channels = tuple(c.id for c in system.channels)
    return DesignOptimizationRequest(base_snapshot=system.id,
        variables=(DesignVariable(id='DET_X', object_id='DET_FRAME', parameter_path='local_tx', unit='m',
                                  scale=.001, lower=-.002, upper=.002, initial=0.),),
        requirements=RequirementSet(id='REFERENCE_DETECTOR_POSITION', hard_constraints=tuple(
            rule for channel in channels for rule in (
                MetricRule(id=channel+'_POWER', channel_id=channel, metric='received_power_w', unit='W',
                           sense='LOWER', limit=.95, scale=1., guard=0.),
                MetricRule(id=channel+'_X_MAX', channel_id=channel, metric='centroid_x_m', unit='m',
                           sense='UPPER', limit=.00055, scale=.001, guard=0.),
                MetricRule(id=channel+'_X_MIN', channel_id=channel, metric='centroid_x_m', unit='m',
                           sense='LOWER', limit=.00045, scale=.001, guard=0.)))),
        soft_objectives=tuple(DesignObjective(channel_id=c, metric='centroid_x_m', unit='m',
                                              target=.0005, scale=.001) for c in channels),
        channel_ids=channels,
        scenario_set=(DesignScenario(id='SHIFT_MINUS', offsets={'DET_X': -.00001}),
                      DesignScenario(id='SHIFT_PLUS', offsets={'DET_X': .00001})),
        validation_scenarios=(DesignScenario(id='CHECK_MINUS', offsets={'DET_X': -.00002}),
                              DesignScenario(id='CHECK_PLUS', offsets={'DET_X': .00002})))
