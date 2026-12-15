"""Multi-channel receivers: WASAPI only offers a mixed stereo version, WDM-KS the real channels."""
from src.audio.devices import InputDevice, base_name, upgrade_channels


def dev(i, name, api, ch, rate=48000):
    return InputDevice(i, name, api, rate, ch, False)


def test_dji_receiver_uses_its_four_real_channels_under_the_same_name():
    wasapi = dev(11, "Microphone (3- Wireless Mic Rx)", "Windows WASAPI", 2)
    ks = [dev(13, "Microphone (Wireless Mic Rx)", "Windows WDM-KS", 4),
          dev(22, "Microphone 2 (Realtek HD Audio Mic input with SST)", "Windows WDM-KS", 4, 16000)]
    up = upgrade_channels(wasapi, ks)
    assert (up.name, up.index, up.hostapi, up.max_channels) == (wasapi.name, 13, "Windows WDM-KS", 4)


def test_ordinary_microphones_are_left_alone():
    intel = dev(12, "Microphone Array (Intel Smart Sound Technology for Digital Microphones)", "Windows WASAPI", 2)
    ks = [dev(27, "Microphone Array 3 ()", "Windows WDM-KS", 4, 16000)]
    assert upgrade_channels(intel, ks) == intel
    same = dev(5, "Headset (2- USB)", "Windows WASAPI", 2)
    assert upgrade_channels(same, [dev(9, "Headset (USB)", "Windows WDM-KS", 2)]) == same   # not more channels


def test_base_name():
    assert base_name("Microphone (3- Wireless Mic Rx)") == base_name("Microphone (Wireless Mic Rx)")
