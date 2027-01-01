"""tools/build.py's SEARCH_HOOK in udhcpc's default.script: the network's search list goes to resolv.conf when it fits the C library's
256 bytes with the script's own words behind it, and is left out when it doesn't. Runs the script's lines under the host's sh."""
import os, subprocess

import pytest

from host import tools_build

# usr/share/udhcpc/default.script as V1.39 ships it, from a lease's search list on
STOCK = b'''		# prefer rfc3397 domain search list (option 119) if available
		if [ -n "$search" ]; then
			search_list=$search
		elif [ -n "$domain" ]; then
			search_list=$domain
		fi
		[ -n "$search_list" ] &&
			echo "search $search_list # $interface" >> $RESOLV_CONF
		for i in $dns ; do
			echo adding dns $i
			echo "nameserver $i # $interface" >> $RESOLV_CONF
		done
'''
DNS = 'nameserver 192.0.2.1 # wlan0\n'


def resolv(tmp, script=None, **lease):
    """resolv.conf after a lease."""
    script = script or STOCK.replace(*tools_build.SEARCH_HOOK)
    env = dict({'PATH': os.environ['PATH']}, interface='wlan0', dns='192.0.2.1', RESOLV_CONF=str(tmp/'resolv.conf'), **lease)
    subprocess.run(['sh', '-c', script], env=env, check=True, capture_output=True, timeout=30)
    return (tmp/'resolv.conf').read_text()


@pytest.mark.parametrize('lease', [{}, {'search': 'home.example lan'}, {'domain': 'example.com'}, {'search': 'lan', 'domain': 'example.com'},
                                   {'search': 'a' * 240}, {'domain': ' '.join(['b' * 59] * 4)}])
def test_a_list_that_fits_is_written_as_stock_writes_it(tmp_path, lease):
    (tmp_path/'stock').mkdir()
    got = resolv(tmp_path, **lease)
    assert got == resolv(tmp_path/'stock', STOCK, **lease)
    assert all(len(line) < 256 for line in got.splitlines())


@pytest.mark.parametrize('lease', [{'search': 'a' * 241}, {'domain': 'a' * 300}, {'search': 'a ' + 'b' * 254}, {'search': 'lan ' * 1500, 'domain': 'lan'}])
def test_a_longer_list_is_left_out_and_the_name_servers_stay(tmp_path, lease):
    assert resolv(tmp_path, **lease) == DNS


def test_the_hook_changes_one_line():
    old, new = tools_build.SEARCH_HOOK
    assert STOCK.count(old) == 1 and new.count(b'\n') == old.count(b'\n') == 1
