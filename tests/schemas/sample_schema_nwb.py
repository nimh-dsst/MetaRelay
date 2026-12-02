"""The sample schema's NWB builder. Imports pynwb, as a real builder would."""

from pynwb import NWBFile
from pynwb.device import Device

from tests.schemas.sample_schema import LightSource


def add_light_source(payload: LightSource, nwbfile: NWBFile) -> Device:
    return nwbfile.create_device(
        name=payload.name, description=f"{payload.excitation_wavelength_nm} nm light source"
    )
