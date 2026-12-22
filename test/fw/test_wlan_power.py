"""The radio chip's Wi-Fi side switched off with Wi-Fi and Bluetooth off (docs/internals.md#wi-fi-chip-power): build.py's
q2wlan and wifi_connect.sh's wait for it, run under the host's sh on a copy of the sysfs files they use. The fake usleep
and cmd_gpio play the kernel: a name written to unbind or bind takes effect at the next one of them."""
import os, re, subprocess

import pytest

from host import tools_build
from test_wifi_rescan import STOCK

SLOT = 'md_ingenic,sdhci.1'


class Chip:
    def __init__(self, tmp, comes_back=1):
        """comes_back: the bind from which wlan0 appears again, 0 for never."""
        self.tmp, self.bin = tmp, tmp/'bin'
        self.host = tmp/'sys/bus/platform/drivers/md_ingenic,sdhci'
        self.sdio = tmp/'sys/bus/sdio/drivers/rtl8733bs'
        self.net = tmp/'sys/class/net/wlan0'
        self.lock, self.bad, self.want, self.log = tmp/'tmp/q2-wlan.lock', tmp/'mnt/data/q2-wlan-bad', tmp/'tmp/q2-wlan.want', tmp/'log'
        for d in (self.host/SLOT, self.host/'md_ingenic,sdhci.2', self.sdio/'mmc1:0001:1', self.net, self.bin, tmp/'tmp', tmp/'mnt/data'):
            d.mkdir(parents=True)
        (self.net/'flags').write_text('0x1002\n')  # down, as networkStop leaves it
        kernel = f'''
h="{self.host}"; s="{self.sdio}"; n="{self.net}"
if [ -s "$s/unbind" ]; then echo "sdio unbind $(cat "$s/unbind")" >> {self.log}; rm -rf "$s"/mmc1* "$s/unbind" "$n"; fi
if [ -s "$h/unbind" ]; then echo "unbind $(cat "$h/unbind")" >> {self.log}; rm -rf "$h/$(cat "$h/unbind")" "$h/unbind"; fi
if [ -s "$h/bind" ]; then
    echo "bind $(cat "$h/bind")" >> {self.log}; mkdir -p "$h/$(cat "$h/bind")"; rm "$h/bind"
    if [ {comes_back} != 0 ] && [ $(grep -c '^bind' {self.log}) -ge {comes_back} ]; then
        mkdir -p "$n" "$s/mmc1:0001:1"; echo 0x1002 > "$n/flags"
    fi
fi
'''
        self.fake('usleep', kernel + f'[ -f {tmp}/during ] && sh {tmp}/during; exit 0')
        self.fake('cmd_gpio', kernel + f'echo "$2 $3" >> {self.log}')
        self.fake('pidof', f'[ -f {tmp}/running ]')
        self.fake('dmesg', 'echo "mmc1: error"')
        for name in ('killall', 'ifconfig', 'wpa_supplicant'):
            self.fake(name, f'echo {name} >> {self.log}')
        for name in ('sleep', 'wpa_cli'):  # the rescan watcher's, which outlives the script: test_wifi_rescan.py's
            self.fake(name, 'exit 0')
        self.fake('q2wlan', self.here(tools_build.Q2WLAN_SH.decode()).split('\n', 1)[1])

    def here(self, text):
        """A script's paths in this copy, each once: pytest's own folder is under /tmp too."""
        return re.sub('/usr/bin/|/sys/|/tmp/|/mnt/data/', lambda m: f'{self.bin}/' if m[0] == '/usr/bin/' else f'{self.tmp}{m[0]}', text)

    def fake(self, name, body):
        (self.bin/name).write_text('#!/bin/sh\n' + body + '\n')
        (self.bin/name).chmod(0o755)

    def sh(self, *command):
        self.log.write_text('')
        env = dict(os.environ, PATH=f'{self.bin}:' + os.environ['PATH'])
        done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=30)
        assert not done.stderr, done.stderr
        assert not self.lock.exists()  # the next run never waits for this one's
        return done.returncode, self.log.read_text().splitlines()

    def wlan(self, way):
        return self.sh(str(self.bin/'q2wlan'), way)

    def connect(self):
        """wifi_connect.sh as the build ships it, its watcher's sleeps ended at once."""
        (self.tmp/'mnt/data/wpa_supplicant.conf').write_text('network={\n}\n')
        return self.sh('sh', '-c', self.here(STOCK.encode().replace(*tools_build.WPA_HOOK).decode()))


OFF = ['sdio unbind mmc1:0001:1', f'unbind {SLOT}', 'PD01 output0']


def off(chip):
    code, log = chip.wlan('off')
    assert code == 0 and log == OFF and not chip.net.exists() and not (chip.host/SLOT).exists()


def test_off_unbinds_the_wifi_slot_alone_and_on_brings_wlan0_back(tmp_path):
    chip = Chip(tmp_path)
    off(chip)
    assert (chip.host/'md_ingenic,sdhci.2').exists()  # the card's slot
    assert chip.wlan('off') == (0, [])
    assert chip.wlan('on') == (0, ['PD01 output1', f'bind {SLOT}'])
    assert chip.net.exists() and not chip.bad.exists()
    assert chip.wlan('on') == (0, [])
    off(chip)


@pytest.mark.parametrize('why', ['up', 'starting', 'gone', 'bad'])
def test_off_leaves_a_chip_in_use_or_one_that_once_failed_alone(tmp_path, why):
    chip = Chip(tmp_path)
    if why == 'up':
        (chip.net/'flags').write_text('0x1003\n')
    elif why == 'starting':
        (tmp_path/'running').touch()
    elif why == 'gone':
        (chip.net/'flags').unlink()
    else:
        chip.bad.touch()
    assert chip.wlan('off') == (0 if why == 'bad' else 1, [])
    assert (chip.host/SLOT).exists()


def test_a_chip_that_needs_a_second_try_comes_back(tmp_path):
    chip = Chip(tmp_path, comes_back=2)
    off(chip)
    code, log = chip.wlan('on')
    assert code == 0 and log == ['PD01 output1', f'bind {SLOT}', f'unbind {SLOT}', 'PD01 output0', 'PD01 output1', f'bind {SLOT}']
    assert chip.bad.read_text() == 'mmc1: error\n'  # once is enough never to risk it again


def test_a_chip_that_never_comes_back_is_not_switched_off_again(tmp_path):
    chip = Chip(tmp_path, comes_back=0)
    off(chip)
    assert chip.wlan('on')[0] == 1 and chip.bad.exists() and not (chip.host/SLOT).exists()
    (chip.host/SLOT).mkdir()  # the next power-on
    assert chip.wlan('off') == (0, []) and (chip.host/SLOT).exists()


def test_standby_with_the_slots_driver_out_is_left_alone(tmp_path):
    chip = Chip(tmp_path)
    for name in (SLOT, 'md_ingenic,sdhci.2'):
        (chip.host/name).rmdir()
    chip.host.rmdir()
    assert chip.wlan('on') == chip.wlan('off') == (0, []) and not chip.bad.exists()


def test_wifi_on_waits_for_the_chip_before_the_supplicant(tmp_path):
    chip = Chip(tmp_path)
    off(chip)
    code, log = chip.connect()
    assert code == 0 and log[:6] == ['killall', 'killall', 'PD01 output1', f'bind {SLOT}', 'ifconfig', 'wpa_supplicant']
    code, log = chip.connect()  # wlan0 there already, as always with this off
    assert code == 0 and log[:4] == ['killall', 'killall', 'ifconfig', 'wpa_supplicant']


def test_wifi_switched_off_while_the_chip_comes_back_starts_no_supplicant(tmp_path):
    chip = Chip(tmp_path)
    off(chip)
    (tmp_path/'during').write_text(f'rm -f {chip.want}\n')  # smart_config, at the switch's save
    code, log = chip.connect()
    assert code == 0 and log == ['killall', 'killall', 'PD01 output1', f'bind {SLOT}']
