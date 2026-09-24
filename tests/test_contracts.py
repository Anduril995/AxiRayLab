import io

import pytest
from pydantic import ValidationError

from axiraylab.contracts import Frame, MetricResult, OpticalModelSnapshot, Quantity, canonical
from axiraylab.transport import MAX_MESSAGE, read_message


def test_strict_units_and_numbers():
    with pytest.raises(ValidationError):
        Quantity(quantity_type='ANGLE', unit='m', value=1.)
    with pytest.raises(ValidationError):
        Quantity(quantity_type='ANGLE', unit='rad', value='1e-6')
    with pytest.raises(ValidationError):
        OpticalModelSnapshot(beta_rad=float('nan'))
    with pytest.raises(ValidationError):
        Frame(quaternion_wxyz=(-1., 0., 0., 0.))


def test_no_rule_no_pass():
    with pytest.raises(ValidationError):
        MetricResult(id='M', snapshot_id='S', value_si=1., unit_si='m', assessment='PASS')


def test_roundtrip_immutable_and_extra():
    model = OpticalModelSnapshot()
    assert OpticalModelSnapshot.model_validate_json(canonical(model)) == model
    with pytest.raises(ValidationError):
        model.beta_rad = 0.
    with pytest.raises(ValidationError):
        OpticalModelSnapshot(bypass_approval=True)


@pytest.mark.parametrize('data', [b'{' + b'x'*MAX_MESSAGE, b'{}', b'{"x":NaN}\n', b'\xff\n'],
                         ids=['oversize', 'truncated', 'nonfinite', 'invalid_utf8'])
def test_bad_protocol(data):
    with pytest.raises((ValueError, UnicodeError)):
        read_message(io.BytesIO(data))
