__author__ = 'stas Zytkiewicz stas@childsplay.mobi'

# Copyright (c) 2022-2026 Stas Zytkiewicz <stas@childsplay.mobi>
# Copyright (c) 2022-2026 BTP <info@btp.nl>
#
#           NMKivy
# This program is free software; you can redistribute it and/or
# modify it under the terms of version 3 of the GNU General Public License
# as published by the Free Software Foundation.  A copy of this license should
# be included in the file GPL-3.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Library General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 59 Temple Place - Suite 330, Boston, MA 02111-1307, USA.
import builtins
import ctypes
import ctypes.util
import gettext
import locale
import logging
import os
import re
import subprocess
import time
from xmlrpc.client import loads as xmlrpc_loads

import nmcli
from nmcli import NotExistException
import urllib3

from SPLogging import DuplicateFilter

nmcli.disable_use_sudo()

LOCALEDIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'locale')
COUNTRY_INFO_PATH = '/opt/App/UpdaterV3/country_info.py'
NETWORK_RECOVER_TOOL = '/data/tools/btp_network_recover'

# These will be changed by a call to set_locale in main-nm.py
LANG = 'en'
LOCALE_RTL = None
PROVISIONER = "https://provisioner.btp.nl"

IP_NL = "https://provisioner.btp.nl"
IP_AU = "https://provisioner.braintrainerplus.com.au"
IP_ES = "https://provisioner.braintrainerplus.es"
IP_BE = "https://provisioner.braintrainerplus.be"
IP_SE = "https://provisioner.braintrainerplus.se"
IP_DE = "https://provisioner.braintrainerplus.de"
IP_NZ = "https://provisioner.braintrainerplus.co.nz"

PROVISIONER_BY_COUNTRY = {
    '0': IP_NL,
    '1': IP_NL,
    'NL': IP_NL,
    '2': IP_AU,
    'AU': IP_AU,
    '3': IP_BE,
    'BE': IP_BE,
    '4': IP_SE,
    'SE': IP_SE,
    '5': IP_ES,
    'ES': IP_ES,
    '6': IP_DE,
    'DE': IP_DE,
    '7': IP_NZ,
    'NZ': IP_NZ,
}

_COUNTRY_RE = re.compile(r"""['"]country['"]\s*:\s*['"]?([0-9A-Za-z]+)['"]?""")

VALID_KEYBOARD_MODES = ('systemanddock', 'dock', 'system', 'multi', '')


def resolve_keyboard_config(lang: str = None, environ=None):
    """Return (keyboard_mode, keyboard_layout) for Kivy.

    Uses 'systemanddock' by default so the docked BTPKeyboard is always available
    for touch-only operation (never suppressed by composite USB HID touchscreens
    or dongles in lsusb) while still accepting physical USB keyboards simultaneously.
    """
    env = os.environ if environ is None else environ
    vk_lang = 'es_ES' if (lang or '')[:5] == 'es_ES' else 'en_US'
    override = (env.get('NMKIVY_KEYBOARD_MODE') or '').strip()
    if override in VALID_KEYBOARD_MODES and override != '':
        vk_mode = override
    else:
        vk_mode = 'systemanddock'
    return vk_mode, vk_lang

_GIVE_ME_TIME_BODY = (
    b"<?xml version='1.0'?>"
    b"<methodCall><methodName>giveMeTime</methodName><params></params></methodCall>"
)

module_logger = logging.getLogger('sp.utils')
module_logger.addFilter(DuplicateFilter())  # filter repeated messages from check_provisioner


def start_network():
    """
    Switch on networking including wifi radio. It will check if the network and wifi is
    switched on
    :return: True on success, None on failure
    """
    nmcli.networking.on()
    result = nmcli.networking()
    time.sleep(1)
    if result.name != 'FULL':
        module_logger.error("Failed to bring up networking")
        return None
    nmcli.radio.wifi_on()
    module_logger.info("Networking and wifi radio up")
    return True


def scan_wifi():
    """
    Scan for available wifi ssid. It will remove access points without ssid
    :return: json with access points data, None on failure
    """
    result = nmcli.device.wifi() or None
    if result:
        result = [item.to_json() for item in result]
        result = [item for item in result if item['ssid'] != '']
    module_logger.debug(f"scan_wifi found: {result}")
    return result


def scan_eth():
    """Get available ethernet devices."""
    result = nmcli.device() or None
    if result:
        result = [item.to_json() for item in result]
        result = [item for item in result if item['device_type'] == 'ethernet']
    module_logger.debug(f"scan_eth found: {result}")
    return result


def _reinit_glibc_resolver():
    """Refresh in-process glibc resolver state (__res_init) after Wi-Fi/DHCP changes.

    On Ubuntu 22.04+, /etc/resolv.conf is a static symlink to systemd-resolved's stub
    whose mtime never changes when NetworkManager updates upstream DNS servers.
    """
    for lib_name in ('libc.so.6', ctypes.util.find_library('c')):
        if not lib_name:
            continue
        try:
            libc = ctypes.CDLL(lib_name)
            for sym in ('__res_init', 'res_init'):
                fn = getattr(libc, sym, None)
                if fn is not None:
                    fn()
                    return True
        except Exception:
            continue
    return False


def flush_dns_caches(recover_tool=NETWORK_RECOVER_TOOL, run_cmd=None):
    """Best-effort flush of in-process, nscd, and systemd-resolved DNS caches.

    Prevents negative DNS entries cached while offline (or mid-DHCP) from blocking
    provisioner reachability after first-time Wi-Fi connection.
    """
    _reinit_glibc_resolver()
    runner = run_cmd or subprocess.run

    commands = []
    if recover_tool and os.path.isfile(recover_tool) and os.access(recover_tool, os.X_OK):
        commands.append(['sudo', '-n', recover_tool, '--dns-only'])
    commands.append(['resolvectl', 'flush-caches'])

    for cmd in commands:
        try:
            runner(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3.0,
                check=False,
            )
        except Exception as exc:
            module_logger.debug(f"flush_dns_caches command {cmd!r} skipped: {exc}")


def connect_wifi(ssid: str, password: str = None):
    """
    Connect to *ssid*. When *password* is provided, creates/updates the Wi-Fi profile
    and activates it; otherwise activates an existing saved connection.
    :return: 1 on success, 0 on failure, -1 on unknown connection, -2 on password failure,
             2 on activation/auth failure for an existing profile.
    """
    if password:
        try:
            nmcli.device.wifi_connect(ssid, password)
        except Exception as e:
            module_logger.error(f"Failed to connect to wifi: {e}")
            # nmcli device wifi connect creates a profile before WPA auth completes;
            # remove it on failure so the next tap immediately prompts for a password again.
            try:
                nmcli.connection.delete(ssid)
            except Exception:
                pass
            return -2
        else:
            flush_dns_caches()
            return 1
    else:
        try:
            nmcli.connection.up(ssid)
        except NotExistException:
            return -1
        except nmcli.ConnectionActivateFailedException:
            module_logger.error(f"Could be wrong password for {ssid}")
            return 2
        except Exception as e:
            module_logger.error(f"Failed to connect ssid {ssid}: {e}")
            return 0
        else:
            flush_dns_caches()
            return 1


def disconnect_connection(connection):
    """
    Disconnect a connection
    :param connection: the connection name
    :return: True on success, False on failure
    """
    try:
        nmcli.connection.down(connection)
    except Exception as e:
        module_logger.error(f"Failed to disconnect connection {connection}: {e}")
        return False
    else:
        return True


def _extract_routable_ip(data: dict):
    """Return the first routable IPv4 or global IPv6 address from nmcli connection data.

    Ignores 127.0.0.0/8, ::1, and IPv6 link-local (fe80::) addresses which appear
    immediately on association before DHCP / SLAAC has actually assigned a usable IP.
    """
    if not isinstance(data, dict):
        return None

    for key in sorted(data.keys()):
        if key.startswith('IP4.ADDRESS['):
            raw = str(data.get(key) or '').split('/', 1)[0].strip()
            if raw and not raw.startswith('127.'):
                return raw

    for key in sorted(data.keys()):
        if key.startswith('IP6.ADDRESS['):
            raw = str(data.get(key) or '').split('/', 1)[0].strip()
            if raw and raw != '::1' and not raw.lower().startswith('fe80:'):
                return raw

    return None


def get_current_connections():
    """
    Get active Wi-Fi and Ethernet connections that have a routable IP address.
    Those have nm connection.type 802-11-wireless and 802-3-ethernet.
    :return: list of (connection_id, ip_address) tuples, or empty list when none are active.
    """
    connections = []
    result = nmcli.connection()
    for con in result:
        module_logger.debug(f"get_current_connections: {con}")
        try:
            data = nmcli.connection.show(con.name)
        except Exception as e:
            module_logger.error(f"get_current_connections failed to get data for {con.name!r}: {e}")
            continue
        if data.get('connection.type') in ('802-11-wireless', '802-3-ethernet'):
            ip_addr = _extract_routable_ip(data)
            if ip_addr:
                con_id = data.get('connection.id') or con.name
                connections.append((con_id, ip_addr))
    return connections


def _normalize_provisioner_base(url: str) -> str:
    cleaned = (url or '').strip().rstrip('/')
    if cleaned.endswith('/xmlrpc/call/xmlrpc'):
        cleaned = cleaned[:-len('/xmlrpc/call/xmlrpc')]
    return cleaned


def _validate_give_me_time_xml(raw_bytes: bytes) -> bool:
    """Validate an XML-RPC giveMeTime() response and reject HTML captive portals."""
    if not raw_bytes or len(raw_bytes) > 16384:
        return False
    try:
        text = raw_bytes.decode('utf-8', errors='strict')
    except UnicodeDecodeError:
        return False
    upper = text.upper()
    if '<!DOCTYPE' in upper or '<!ENTITY' in upper or '<HTML' in upper:
        return False
    try:
        params, _method = xmlrpc_loads(text)
    except Exception:
        return False
    if not params or not isinstance(params[0], str):
        return False
    cleaned = params[0].strip()
    return 8 <= len(cleaned) <= 128 and '<' not in cleaned and '>' not in cleaned


def check_provisioner(provisioner_url: str = None, timeout: float = 3.0) -> bool:
    """Verify authentic reachability of the regional BTP provisioner with bounded timeout.

    Calls XML-RPC giveMeTime() on /xmlrpc/call/xmlrpc so captive-portal HTML login
    pages, 5xx errors, DNS failures, and blackholed routes are reliably rejected
    within *timeout* seconds instead of hanging Kivy's event loop.
    """
    base_url = _normalize_provisioner_base(provisioner_url or PROVISIONER)
    if not base_url:
        return False
    xmlrpc_url = f"{base_url}/xmlrpc/call/xmlrpc"
    http = urllib3.PoolManager()
    try:
        response = http.request(
            'POST',
            xmlrpc_url,
            body=_GIVE_ME_TIME_BODY,
            headers={'Content-Type': 'text/xml; charset=utf-8', 'Accept': 'text/xml'},
            timeout=urllib3.Timeout(connect=float(timeout), read=float(timeout)),
            retries=False,
            redirect=False,
        )
        if response.status == 200 and _validate_give_me_time_xml(response.data):
            module_logger.info(f"check_provisioner: {base_url} is available")
            return True
        module_logger.warning(
            f"check_provisioner {xmlrpc_url} unexpected response (status={response.status})"
        )
        return False
    except Exception as info:
        module_logger.error(f"check_provisioner {xmlrpc_url} failed: {info}")
        return False
    finally:
        try:
            http.clear()
        except Exception:
            pass


def reset_connection(ssid):
    nmcli.connection.delete(ssid)


def add_connection(data: dict):
    """
    Add a connection
    :param data:
    :return:
    """
    pass


def delete_all_connections(*args):
    """
    Forget all connections except ethernet
    :return:
    """
    module_logger.debug("delete_all_connections called")
    cmd = 'sudo /data/tools/remove_nm_connections'
    try:
        child = subprocess.check_call(cmd, shell=True)
    except subprocess.CalledProcessError as info:
        module_logger.error(f"delete_all_connections: {info}")
        return False
    else:
        if child != 0:
            module_logger.error("delete_all_connections: Failed to remove connections")
            return False
        else:
            return True


def resolve_provisioner_url(
    provisioner_lang: str = None,
    country_info_path: str = COUNTRY_INFO_PATH,
    environ=None,
) -> str:
    """Resolve the regional BTP provisioner base URL consistently with UpdaterV3."""
    env = os.environ if environ is None else environ
    override = (env.get('BTP_PROVISIONER_URL') or env.get('BTP_PROVISIONER_XMLRPC_URL') or '').strip()
    if override and (override.startswith('https://') or override.startswith('http://')):
        return _normalize_provisioner_base(override)

    if country_info_path and os.path.isfile(country_info_path) and not os.path.islink(country_info_path):
        try:
            with open(country_info_path, 'r', encoding='utf-8', errors='replace') as fh:
                raw = fh.read(4096)
            match = _COUNTRY_RE.search(raw)
            if match:
                code = match.group(1).strip().upper()
                if code in PROVISIONER_BY_COUNTRY:
                    return PROVISIONER_BY_COUNTRY[code]
        except OSError:
            pass

    lang = (provisioner_lang or '').split('.', 1)[0].replace('-', '_')
    lang_map = {
        'nl_NL': IP_NL,
        'en_AU': IP_AU,
        'es_ES': IP_ES,
        'nl_BE': IP_BE,
        'en_NZ': IP_NZ,
        'sv_SE': IP_SE,
        'de_DE': IP_DE,
    }
    if lang in lang_map:
        return lang_map[lang]

    upper = lang.upper()
    for tag in ('AU', 'ES', 'BE', 'NZ', 'SE', 'DE', 'NL'):
        if tag in upper:
            return PROVISIONER_BY_COUNTRY[tag]

    return IP_NL


def _set_provisioner(provisioner_lang, country_info_path=COUNTRY_INFO_PATH, environ=None):
    global PROVISIONER
    PROVISIONER = resolve_provisioner_url(
        provisioner_lang=provisioner_lang,
        country_info_path=country_info_path,
        environ=environ,
    )
    return PROVISIONER


def set_locale(lang=None):
    """Used by the core to set the locale."""
    module_logger.debug(f"set_locale called with {lang}")
    global LOCALE_RTL, LANG, PROVISIONER
    provisioner_lang = LANG
    txt = ""
    try:
        if not lang or lang == 'system':
            try:
                lang, enc = locale.getdefaultlocale()
                lang = "%s.%s" % (lang, enc.upper())
            except ValueError as info:
                module_logger.error(f"set_locale: {info}")
                lang = 'en_US.utf8'
        languages = [lang]
        lang, enc = lang.split('.')
        lang = f"{lang}.{enc.lower()}"
        locale.setlocale(locale.LC_ALL, (lang.split('.')))
        provisioner_lang = lang
        module_logger.info(f"set_locale: Setting nmkivy locale to '{lang}' modir: {LOCALEDIR}")
        gettext.textdomain('nmkivy')
        lang_trans = gettext.translation('nmkivy',
                                         localedir=LOCALEDIR,
                                         languages=languages)
        gettext.install('nmkivy', LOCALEDIR)
        os.environ['LANG'] = lang
        os.environ['LANGUAGE'] = lang
        builtins.__dict__['_'] = lang_trans.gettext
    except Exception as info:
        txt = f"Cannot set language to '{lang}' \n switching to English"
        module_logger.error(f"set_locale: {info}, {txt}")
        builtins.__dict__['_'] = lambda x: x
        if lang and '.' in str(lang):
            provisioner_lang = str(lang)
        lang = 'en_US.utf8'
    else:
        lang = lang.split('@')[0]

    # This is to signal that we running under a RTL locale like Hebrew or Arabic
    # Only Hebrew and Arabic is supported until now
    if lang[:2] in ['he', 'ar']:
        LOCALE_RTL = True
    else:
        LOCALE_RTL = False
    LANG = lang
    os.environ['LANG'] = lang
    os.environ['LANGUAGE'] = lang
    module_logger.info("set_locale: Locale set to %s, RTL set to %s" % (LANG, LOCALE_RTL))
    _set_provisioner(provisioner_lang)
    nmcli.set_lang(lang)
    return lang, LOCALE_RTL
