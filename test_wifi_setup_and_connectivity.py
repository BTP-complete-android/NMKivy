# -*- coding: utf-8 -*-
"""Thorough unit and headless-Kivy integration tests for NMKivy Wi-Fi setup & connectivity."""

import http.server
import importlib.util
import json
import os
import socketserver
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock
from xmlrpc.server import SimpleXMLRPCRequestHandler, SimpleXMLRPCServer

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _ensure_nmcli_stub():
    """Provide a lightweight nmcli stub on dev/CI hosts where python-nmcli is not installed."""
    if 'nmcli' in sys.modules:
        return
    try:
        import nmcli  # noqa: F401
        return
    except ImportError:
        pass

    stub = types.ModuleType('nmcli')

    class NotExistException(Exception):
        pass

    class ConnectionActivateFailedException(Exception):
        pass

    stub.NotExistException = NotExistException
    stub.ConnectionActivateFailedException = ConnectionActivateFailedException
    stub.disable_use_sudo = lambda: None
    stub.set_lang = lambda _lang: None
    stub.networking = mock.MagicMock()
    stub.radio = mock.MagicMock()
    stub.device = mock.MagicMock()
    stub.connection = mock.MagicMock()
    sys.modules['nmcli'] = stub


_ensure_nmcli_stub()

import utils  # noqa: E402


class _QuietXMLRPCHandler(SimpleXMLRPCRequestHandler):
    rpc_paths = ('/xmlrpc/call/xmlrpc',)

    def log_message(self, fmt, *args):
        pass


class _StubHTTPHandler(http.server.BaseHTTPRequestHandler):
    mode = 'captive_html'

    def do_POST(self):
        length = int(self.headers.get('Content-Length') or 0)
        if length > 0:
            self.rfile.read(length)
        if self.mode == '502':
            self.send_response(502)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write(b'<html>502 Bad Gateway</html>')
            return
        if self.mode == 'xxe':
            self.send_response(200)
            self.send_header('Content-Type', 'text/xml')
            self.end_headers()
            self.wfile.write(
                b"<?xml version='1.0'?><!DOCTYPE foo [<!ENTITY xxe 'bad'>]>"
                b"<methodResponse><params><param><value><string>2026-12-01 12:00:00</string></value></param></params></methodResponse>"
            )
            return
        if self.mode == 'hang':
            time.sleep(1.5)
            return
        # Default: captive portal returning HTTP 200 HTML splash page
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.end_headers()
        self.wfile.write(b'<html><body>Welcome to Guest WiFi - Please Sign In</body></html>')

    def log_message(self, fmt, *args):
        pass


class _ReusableTCPServer(socketserver.TCPServer):
    allow_reuse_address = True


class NMKivyUtilsTests(unittest.TestCase):
    def test_resolve_provisioner_url_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            ci_path = os.path.join(tmp, 'country_info.py')
            with open(ci_path, 'w', encoding='utf-8') as fh:
                fh.write("rc = {'country': '2', 'language': 'en', 'qnumber': 'Q123'}\n")

            # 1. Explicit env override wins and strips /xmlrpc/call/xmlrpc suffix
            self.assertEqual(
                utils.resolve_provisioner_url(
                    provisioner_lang='nl_NL.utf8',
                    country_info_path=ci_path,
                    environ={'BTP_PROVISIONER_URL': 'http://127.0.0.1:9999/xmlrpc/call/xmlrpc'},
                ),
                'http://127.0.0.1:9999',
            )

            # 2. country_info.py beats ambiguous locale
            self.assertEqual(
                utils.resolve_provisioner_url(
                    provisioner_lang='en_US.utf8',
                    country_info_path=ci_path,
                    environ={},
                ),
                utils.IP_AU,
            )

            # 3. Symlinked country_info.py is ignored for safety
            link_path = os.path.join(tmp, 'symlink_ci.py')
            os.symlink(ci_path, link_path)
            self.assertEqual(
                utils.resolve_provisioner_url(
                    provisioner_lang='es_ES.utf8',
                    country_info_path=link_path,
                    environ={},
                ),
                utils.IP_ES,
            )

            # 4. Locale mappings and default NL fallback
            missing = os.path.join(tmp, 'missing.py')
            self.assertEqual(utils.resolve_provisioner_url('nl_NL.utf8', missing, {}), utils.IP_NL)
            self.assertEqual(utils.resolve_provisioner_url('nl_BE.utf8', missing, {}), utils.IP_BE)
            self.assertEqual(utils.resolve_provisioner_url('en_AU.utf8', missing, {}), utils.IP_AU)
            self.assertEqual(utils.resolve_provisioner_url('es_ES.utf8', missing, {}), utils.IP_ES)
            self.assertEqual(utils.resolve_provisioner_url('en_NZ.utf8', missing, {}), utils.IP_NZ)
            self.assertEqual(utils.resolve_provisioner_url('en_US.utf8', missing, {}), utils.IP_NL)

    def test_check_provisioner_accepts_valid_xmlrpc_give_me_time(self):
        with SimpleXMLRPCServer(('127.0.0.1', 0), requestHandler=_QuietXMLRPCHandler, logRequests=False) as srv:
            srv.register_function(lambda: 'Tue Dec  1 18:30:00 2026', 'giveMeTime')
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                self.assertTrue(utils.check_provisioner(f'http://127.0.0.1:{port}', timeout=2.0))
            finally:
                srv.shutdown()

    def test_check_provisioner_rejects_captive_portal_502_xxe_and_times_out_fast(self):
        for mode in ('captive_html', '502', 'xxe', 'hang'):
            with self.subTest(mode=mode):
                handler_cls = type(f'Handler_{mode}', (_StubHTTPHandler,), {'mode': mode})
                with _ReusableTCPServer(('127.0.0.1', 0), handler_cls) as srv:
                    port = srv.server_address[1]
                    t = threading.Thread(target=srv.serve_forever, daemon=True)
                    t.start()
                    t0 = time.monotonic()
                    try:
                        ok = utils.check_provisioner(f'http://127.0.0.1:{port}', timeout=0.35)
                        elapsed = time.monotonic() - t0
                        self.assertFalse(ok)
                        self.assertLess(elapsed, 1.2, f"mode={mode} took too long ({elapsed:.2f}s)")
                    finally:
                        srv.shutdown()

    def test_get_current_connections_handles_ipv6_link_local_loopback_and_dual_stack(self):
        con_objs = [
            types.SimpleNamespace(name='lo'),
            types.SimpleNamespace(name='wg0'),
            types.SimpleNamespace(name='AssociatingWiFi'),
            types.SimpleNamespace(name='IPv6OnlyGlobal'),
            types.SimpleNamespace(name='CareHomeWiFi'),
        ]
        details = {
            'lo': {
                'connection.id': 'lo',
                'connection.type': 'loopback',
                'IP4.ADDRESS[1]': '127.0.0.1/8',
                'IP6.ADDRESS[1]': '::1/128',
            },
            'wg0': {
                'connection.id': 'wg0',
                'connection.type': 'wireguard',
                'IP4.ADDRESS[1]': '10.8.0.2/24',
            },
            # Exact state right after Wi-Fi association before IPv4 DHCP completes
            # (used to crash with KeyError: 'IP4.ADDRESS[1]'!)
            'AssociatingWiFi': {
                'connection.id': 'AssociatingWiFi',
                'connection.type': '802-11-wireless',
                'IP6.ADDRESS[1]': 'fe80::abcd:ef01/64',
            },
            'IPv6OnlyGlobal': {
                'connection.id': 'IPv6OnlyGlobal',
                'connection.type': '802-11-wireless',
                'IP6.ADDRESS[1]': 'fe80::1/64',
                'IP6.ADDRESS[2]': '2001:db8:10::42/64',
            },
            'CareHomeWiFi': {
                'connection.id': 'CareHomeWiFi',
                'connection.type': '802-11-wireless',
                'IP4.ADDRESS[1]': '192.168.10.25/24',
                'IP6.ADDRESS[1]': 'fe80::99/64',
            },
        }
        with mock.patch.object(utils.nmcli, 'connection', side_effect=lambda: con_objs), \
             mock.patch.object(utils.nmcli.connection, 'show', side_effect=lambda name: details[name], create=True):
            result = utils.get_current_connections()

        self.assertEqual(
            result,
            [
                ('IPv6OnlyGlobal', '2001:db8:10::42'),
                ('CareHomeWiFi', '192.168.10.25'),
            ],
        )

    def test_connect_wifi_flushes_dns_and_deletes_broken_profile_on_failed_password(self):
        with mock.patch.object(utils.nmcli.device, 'wifi_connect', return_value=None, create=True) as m_wc, \
             mock.patch.object(utils, 'flush_dns_caches') as m_flush:
            rc = utils.connect_wifi('MySSID', 'goodpass')
            self.assertEqual(rc, 1)
            m_wc.assert_called_once_with('MySSID', 'goodpass')
            m_flush.assert_called_once()

        # When first-time wifi_connect fails (bad password), delete half-created profile
        with mock.patch.object(utils.nmcli.device, 'wifi_connect', side_effect=RuntimeError('Secrets were required'), create=True), \
             mock.patch.object(utils.nmcli.connection, 'delete', create=True) as m_del, \
             mock.patch.object(utils, 'flush_dns_caches') as m_flush2:
            rc = utils.connect_wifi('MySSID', 'wrongpass')
            self.assertEqual(rc, -2)
            m_del.assert_called_once_with('MySSID')
            m_flush2.assert_not_called()

    def test_flush_dns_caches_invokes_recover_tool_and_resolvectl(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_tool = Path(tmp) / 'btp_network_recover'
            fake_tool.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            fake_tool.chmod(0o755)
            calls = []

            def fake_run(cmd, **kwargs):
                calls.append(cmd)

            utils.flush_dns_caches(recover_tool=str(fake_tool), run_cmd=fake_run)
            self.assertEqual(
                calls,
                [
                    ['sudo', '-n', str(fake_tool), '--dns-only'],
                    ['resolvectl', 'flush-caches'],
                ],
            )

    def test_keyboard_config_and_touch_layouts_exist_with_special_layer(self):
        # Always defaults to systemanddock so touch + hardware keyboards both work
        self.assertEqual(utils.resolve_keyboard_config('nl_NL.utf8', {}), ('systemanddock', 'en_US'))
        self.assertEqual(utils.resolve_keyboard_config('en_AU.utf8', {}), ('systemanddock', 'en_US'))
        self.assertEqual(utils.resolve_keyboard_config('es_ES.utf8', {}), ('systemanddock', 'es_ES'))
        self.assertEqual(
            utils.resolve_keyboard_config('nl_NL.utf8', {'NMKIVY_KEYBOARD_MODE': 'dock'}),
            ('dock', 'en_US'),
        )

        kb_dir = REPO_ROOT / 'patches' / 'data' / 'keyboards'
        for layout_name in ('en_US', 'es_ES'):
            layout_file = kb_dir / f'{layout_name}.json'
            self.assertTrue(layout_file.is_file(), f'Missing keyboard layout {layout_file}')
            data = json.loads(layout_file.read_text(encoding='utf-8'))
            self.assertIn('normal_1', data)
            self.assertIn('shift_1', data)
            self.assertIn('special_1', data, f'{layout_name}.json lacks special symbol layer for Wi-Fi passwords')


def _kivy_available() -> bool:
    try:
        import kivy  # noqa: F401
        return True
    except ImportError:
        return False


@unittest.skipUnless(_kivy_available(), "Kivy runtime not installed in this Python interpreter")
class NMKivyControllerHeadlessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ['NMKIVY_HEADLESS_TEST'] = '1'
        spec = importlib.util.spec_from_file_location('main_nm_mod', str(REPO_ROOT / 'main-nm.py'))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        cls.mod = mod

    def _make_controller(self):
        dlg = self.mod.NMDialog()
        dlg.fill_wifi_box([
            {'ssid': 'CareHomeWiFi', 'signal': 82, 'security': 'WPA2', 'in_use': False},
            {'ssid': 'GuestPortal', 'signal': 65, 'security': 'WPA2', 'in_use': False},
        ])
        opened_dialogs = []

        class FakeInputDialog:
            def __init__(self, obs=None, **_kwargs):
                self.obs = obs
                self.focused = False
                self.opened = False
                opened_dialogs.append(self)

            def open(self):
                self.opened = True

            def focus_input(self):
                self.focused = True

        ctrl = self.mod.Controller(
            dlg,
            run_async=False,
            sleep_fn=lambda _s: None,
            dialog_factory=FakeInputDialog,
        )
        dlg.observer = ctrl
        return dlg, ctrl, opened_dialogs

    def test_first_time_password_entry_waits_for_dhcp_and_enables_update_button(self):
        dlg, ctrl, opened_dialogs = self._make_controller()
        tb = dlg.toggles['CareHomeWiFi']

        # Simulate Kivy ToggleButton press turning state='down' before callback runs
        tb.state = 'down'
        with mock.patch.object(self.mod, 'connect_wifi', return_value=-1):
            ctrl.on_connect_button_clicked(('CareHomeWiFi', tb))

        # Unknown network resets toggle back to 'normal' and opens focused password dialog
        self.assertEqual(tb.state, 'normal')
        self.assertFalse(tb.connected_state)
        self.assertEqual(len(opened_dialogs), 1)
        self.assertTrue(opened_dialogs[0].opened)
        self.assertTrue(opened_dialogs[0].focused)

        # Simulate DHCP/DNS settling on the 2nd check attempt after first-time password entry:
        # Attempt 1: [] (DHCP still obtaining IP)
        # Attempt 2: [('CareHomeWiFi', '192.168.1.44')] + check_provisioner() -> True
        con_states = [
            [],
            [('CareHomeWiFi', '192.168.1.44')],
        ]
        displayed_messages = []
        orig_display = dlg.display_message

        def spy_display(txt, blink=False):
            displayed_messages.append((txt, blink))
            orig_display(txt, blink=blink)

        dlg.display_message = spy_display

        with mock.patch.object(self.mod, 'connect_wifi', return_value=1) as m_conn, \
             mock.patch.object(self.mod, 'flush_dns_caches') as m_flush, \
             mock.patch.object(self.mod, 'get_current_connections', side_effect=con_states), \
             mock.patch.object(self.mod, 'check_provisioner', return_value=True):
            opened_dialogs[0].obs('CorrectHorseBatteryStaple')

        m_conn.assert_called_once_with('CareHomeWiFi', 'CorrectHorseBatteryStaple')
        self.assertGreaterEqual(m_flush.call_count, 1)
        self.assertEqual(tb.state, 'down')
        self.assertTrue(tb.connected_state)
        self.assertIn('192.168.1.44', dlg.ids.connect_label.text)
        self.assertFalse(dlg.ids.update_button.disabled)
        # Must NOT have flashed any blinking red error while DHCP was settling on attempt 1
        self.assertFalse(any(blink for _txt, blink in displayed_messages))
        self.assertIn('BTP+', dlg.ids.status_label.text)

    def test_first_time_password_cancel_and_wrong_password_allow_immediate_retry(self):
        dlg, ctrl, opened_dialogs = self._make_controller()
        tb = dlg.toggles['CareHomeWiFi']

        # 1. Cancel (empty password) leaves toggle normal and updates status cleanly
        tb.state = 'down'
        with mock.patch.object(self.mod, 'connect_wifi', return_value=-1):
            ctrl.on_connect_button_clicked(('CareHomeWiFi', tb))
        with mock.patch.object(self.mod, 'get_current_connections', return_value=[]):
            opened_dialogs[0].obs('')
        self.assertEqual(tb.state, 'normal')
        self.assertFalse(tb.connected_state)
        self.assertTrue(dlg.ids.update_button.disabled)

        # 2. Wrong password shows error and leaves toggle normal so next tap prompts again
        tb.state = 'down'
        with mock.patch.object(self.mod, 'connect_wifi', return_value=-1):
            ctrl.on_connect_button_clicked(('CareHomeWiFi', tb))
        self.assertEqual(len(opened_dialogs), 2)
        with mock.patch.object(self.mod, 'connect_wifi', return_value=-2):
            opened_dialogs[1].obs('badpass')
        self.assertEqual(tb.state, 'normal')
        self.assertFalse(tb.connected_state)
        self.assertTrue(dlg.ids.update_button.disabled)

    def test_captive_portal_keeps_update_button_disabled_and_blinks_warning(self):
        dlg, ctrl, opened_dialogs = self._make_controller()
        tb = dlg.toggles['GuestPortal']

        with mock.patch.object(self.mod, 'connect_wifi', return_value=-1):
            ctrl.on_connect_button_clicked(('GuestPortal', tb))

        with mock.patch.object(self.mod, 'connect_wifi', return_value=1), \
             mock.patch.object(self.mod, 'flush_dns_caches'), \
             mock.patch.object(self.mod, 'get_current_connections', return_value=[('GuestPortal', '10.0.0.15')]), \
             mock.patch.object(self.mod, 'check_provisioner', return_value=False):
            opened_dialogs[0].obs('guest1234')

        self.assertEqual(tb.state, 'down')
        self.assertTrue(tb.connected_state)
        self.assertIn('10.0.0.15', dlg.ids.connect_label.text)
        self.assertTrue(dlg.ids.update_button.disabled)
        self.assertIn('#e81f1f', dlg.ids.status_label.text)


if __name__ == '__main__':
    unittest.main()
