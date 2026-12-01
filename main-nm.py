# Copyright (C) 2024-2026  Stas@childsplay.mobi
# Copyright (C) 2024-2026  BraintrainerPlus
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.


__author__ = 'stas Zytkiewicz stas@childsplay.mobi'

import logging
import os
from os import environ
import sys
import threading
import time
from functools import partial

import SPLogging

SPLogging.set_level('debug')
SPLogging.start()

module_logger = logging.getLogger("sp.main")

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))

#### Applies BTP specific styling for kivy widgets ######
from Style import StyleBase

environ['KIVY_DATA_DIR'] = os.path.join(_BASE_DIR, 'patches', 'data')
from kivy.resources import resource_add_path
resource_add_path(os.path.join(_BASE_DIR, 'patches'))
resource_add_path(_BASE_DIR)
##########################################################

from utils import *
from device_locale import resolve_device_locale
from version import version as app_version

lang, RTL = set_locale(resolve_device_locale())

from kivy.config import Config

if 'DEBUG' not in environ.keys() and not environ.get('NMKIVY_HEADLESS_TEST'):
    Config.set('graphics', 'fullscreen', 'auto')
elif 'DEBUG' in environ.keys():
    Config.set('modules', 'inspector', 1)

# --- Keyboard Configuration must happen before Window import ---
vk_mode, vk_lang = resolve_keyboard_config(lang, environ=environ)
Config.set('kivy', 'keyboard_mode', vk_mode)
Config.set('kivy', 'keyboard_layout', vk_lang)
# ---------------------------------------------------------------

import kivy
kivy.require('2.0.0')
module_logger.info(f"Using kivy from {kivy}")
module_logger.info(f"Keyboard mode: {vk_mode}, lang: {vk_lang}")

from kivy.animation import Animation
from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.lang import Builder
from kivy.properties import NumericProperty, ObjectProperty, StringProperty
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.togglebutton import ToggleButton
from kivy.uix.vkeyboard import VKeyboard

Builder.load_file(os.path.join(_BASE_DIR, 'main-nm.kv'))


class BTPKeyboard(VKeyboard):
    def __init__(self, **kwargs):
        super(BTPKeyboard, self).__init__(**kwargs)
        self.size_hint = (0.8, 0.3)
        self.key_border = [0, 10, 0, 10]
        self.setup_mode()


Window.set_vkeyboard_class(BTPKeyboard)


updater_text = _("""Your about to start the updater which will update this system.
Be aware that this can take between 15 minutes and one hour depending on the size of the update.

** The update can not be interrupted! ** 

Do you want to start updating this system?""")


class MyLabel(Label):
    pass


class MyToggle(ToggleButton):
    text_connect = StringProperty(_("Connect"))
    text_connected = StringProperty(_("Connected"))
    text = StringProperty(_("Connect"))
    connected_state = False


class BusyBody(FloatLayout):
    angle = NumericProperty(0)
    image_source = 'buttons/busybody.png'
    stop_me = True

    def __init__(self, **kwargs):
        super(BusyBody, self).__init__(**kwargs)
        self.anim = Animation(angle=360, duration=2)
        self.anim += Animation(angle=360, duration=2)

    def on_angle(self, item, angle):
        if angle == 360:
            item.angle = 0

    def start(self, *args):
        self.anim.repeat = True
        self.anim.start(self)

    def stop(self, *args):
        self.anim.repeat = False
        self.anim.stop(self)


class _InputContent(BoxLayout):
    """Build by kv."""

    input = ObjectProperty()
    text_ok = StringProperty(_("Connect"))
    text_exit = StringProperty(_("Exit"))
    text_pass = StringProperty(_("Wifi password"))
    text_show = StringProperty(_("Show password"))

    def __init__(self, obs, parent=None, **kwargs):
        super(_InputContent, self).__init__(**kwargs)
        self.obs = obs
        self.my_parent = parent
        self._submitted = False

    def _refocus_input(self, *_args):
        if not self._submitted and 'input' in self.ids:
            self.ids.input.focus = True

    def on_show_password_toggled(self, show_plain: bool):
        if 'input' in self.ids:
            self.ids.input.password = not bool(show_plain)
            Clock.schedule_once(self._refocus_input, 0)

    def on_start_button_clicked(self, *_args):
        if self._submitted:
            return
        self._submitted = True
        entered = self.ids.input.text
        self.my_parent.dismiss()
        Clock.schedule_once(partial(self.obs, entered))

    def on_close_button_clicked(self, *_args):
        if self._submitted:
            return
        self._submitted = True
        self.my_parent.dismiss()
        Clock.schedule_once(partial(self.obs, ''))


class InputDialog(Popup):
    def __init__(self, title=_('Please give a password'), lbltext=_('Wifi Password'), obs=None, **kwargs):
        """Popup dialog for entering a Wi-Fi passphrase with docked touch keyboard support."""
        super(InputDialog, self).__init__(title=title, size_hint=(0.9, 0.4), auto_dismiss=False)
        self.auto_dismiss = False
        self.pos_hint = {'center_y': 0.7}
        self.content = _InputContent(obs, parent=self, **kwargs)
        self.border = (74, 32, 74, 32)

    def focus_input(self, *_args):
        if self.content and 'input' in self.content.ids:
            self.content.ids.input.focus = True

    def on_open(self):
        Clock.schedule_once(self.focus_input, 0)

    def on_dismiss(self):
        Window.release_all_keyboards()

    def get_text(self):
        return self.content.input.text


class _YesNoDialogContent(BoxLayout):
    """Object build by kv."""
    text = StringProperty('')
    text_yes = StringProperty(_("Yes"))
    text_no = StringProperty(_("No"))

    def __init__(self, text, parent):
        BoxLayout.__init__(self)
        self.my_parent = parent
        self.text = text
        self.fontsize = '18dp'

    def on_no_button_clicked(self):
        self.my_parent.on_no_button_clicked()

    def on_yes_button_clicked(self):
        self.my_parent.on_yes_button_clicked()


class YesNoDialog(Popup):
    def __init__(self, title, text, cbf, cbf_no=None, size_hint=(0.8, 0.8), content=None, **kwargs):
        if not content:
            text = StyleBase.texttags % text
            content = _YesNoDialogContent(text, self)

        Popup.__init__(self, title=title, title_size=StyleBase.titlesize, size_hint=size_hint,
                       content=content, auto_dismiss=False)
        self.cbf = cbf
        self.cbf_no = cbf_no
        self.border = (74, 32, 74, 32)
        self.separator_color = StyleBase.separator_color

    def on_no_button_clicked(self):
        self.dismiss()
        if self.cbf_no:
            self.cbf_no()

    def on_yes_button_clicked(self, *args):
        self.dismiss()
        if self.cbf:
            self.cbf()


class NMDialog(BoxLayout):
    """Build by kv."""

    text_scan = StringProperty(_("Scan"))
    text_close = StringProperty(_("Exit"))
    text_update = StringProperty(_("Start Update"))
    text_welcome = StringProperty(_("Welcome to the BrainTrainerPlus Network Manager"))
    text_forget = StringProperty(_("Forget all connections"))
    text_not_connected = StringProperty(_("Not connected"))
    text_startup = StringProperty(_("Starting network and wifi radios, please wait..."))
    text_version = StringProperty(_("NMKivy Version: {version}").format(version=app_version))

    anim = None

    def __init__(self, **kwargs):
        super(NMDialog, self).__init__()
        self.pos_hint = {'center_y': 0.5}
        self.toggles = {}
        self.pb_ev = None
        self.logger = logging.getLogger('sp.NMDialog')

    def _blink_text(self):
        self.anim = Animation(opacity=1, duration=0.1) + Animation(opacity=1, duration=3)
        self.anim += Animation(opacity=0, duration=0.1) + Animation(opacity=0, duration=0.5)
        self.anim.repeat = True
        self.anim.start(self.ids.status_label)

    def start_progressbar(self):
        self.stop_progressbar()
        self.pb_ev = Clock.schedule_interval(self._start_progressbar, 1 / 30)

    def _start_progressbar(self, *args):
        progress_bar = self.ids.prog_b
        current = progress_bar.value
        if current >= progress_bar.max:
            current = progress_bar.min
        else:
            current += 1
        progress_bar.value = current
        return True

    def stop_progressbar(self, *args):
        if self.pb_ev:
            self.pb_ev.cancel()
        self.ids.prog_b.value = 0

    def register_observer(self, obs):
        self.observer = obs
        Clock.schedule_once(self.observer.start, 0.2)

    def on_connect_toggle_button_clicked(self, toggle):
        self.display_message(_("Connecting to {ssid}, please wait...").format(ssid=toggle.ssid))
        Clock.schedule_once(partial(self.observer.on_connect_button_clicked, (toggle.ssid, toggle)))

    def on_scan_button_clicked(self, *args):
        """Called from the kv gui and controller."""
        self.display_message(_("Scanning, please wait..."))
        Clock.schedule_once(self.observer.on_scan_button_clicked)

    def on_forget_button_clicked(self, *args):
        self.display_message(_("Forgetting all connections..."))
        YesNoDialog(
            _("Forget all connections?"),
            _("Are you sure you want to forget all connections?"),
            self.observer.on_forget_button_clicked,
        ).open()

    def display_message(self, txt, blink=False):
        if blink and not self.anim:
            self._blink_text()
        elif self.anim and not blink:
            self.anim.stop(self.ids.status_label)
            self.ids.status_label.opacity = 1
            self.anim = None
        self.ids.status_label.text = txt

    def fill_wifi_box(self, items):
        layout = GridLayout(cols=2, spacing=10, size_hint_y=None)
        layout.bind(minimum_height=layout.setter('height'))
        # Remove stale wifi toggle entries while preserving eth entries
        eth_keys = {
            w.ssid for w in self.ids.ethbox.children if hasattr(w, 'ssid')
        }
        self.toggles = {k: v for k, v in self.toggles.items() if k in eth_keys}

        for item in items:
            self.logger.debug(f"fill_wifi_box: {item}")
            tb = MyToggle(size_hint=(0.2, None), height=40)
            tb.ssid = item['ssid']
            if item['in_use']:
                tb.state = 'down'
                tb.connected_state = True
            layout.add_widget(tb)
            self.toggles[item['ssid']] = tb
            txt = _("WIFI: {ssid:20} - Signal: {signal:4} - {security}").format(
                ssid=item['ssid'], signal=item['signal'], security=item['security']
            )
            lbl = MyLabel(text=txt, font_size='15dp', font_name='RobotoMono-Regular')
            layout.add_widget(lbl)

        self.ids.wifibox.clear_widgets()
        self.ids.wifibox.add_widget(layout)
        self.display_message(_("Scanning done."))

    def fill_eth_box(self, items):
        old_eth_keys = {
            w.ssid for w in self.ids.ethbox.children if hasattr(w, 'ssid')
        }
        for k in old_eth_keys:
            self.toggles.pop(k, None)
        self.ids.ethbox.clear_widgets()
        for item in items:
            self.logger.debug(f"fill_eth_box: {item}")
            tb = MyToggle(size_hint=(0.2, None), height=40, group='eth')
            tb.ssid = item['connection']
            if item['state'] == 'connected':
                tb.state = 'down'
                tb.connected_state = True
            self.ids.ethbox.add_widget(tb)
            self.toggles[item['connection']] = tb
            txt = _("ETH: {connection} - State: {state}").format(
                connection=item['connection'], state=item['state']
            )
            lbl = MyLabel(text=txt, font_size='15dp')
            self.ids.ethbox.add_widget(lbl)


class Controller:
    """Controls the NMKivy GUI and NetworkManager backend without blocking the UI thread."""

    VERIFY_MAX_ATTEMPTS = 4
    VERIFY_RETRY_DELAY_SEC = 1.5

    def __init__(self, gui, run_async: bool = True, sleep_fn=time.sleep, dialog_factory=InputDialog):
        self.Gui = gui
        self.input_dlg = None
        self.run_async = bool(run_async)
        self._sleep = sleep_fn
        self._dialog_factory = dialog_factory
        self._op_lock = threading.Lock()
        self._op_seq = 0
        self.logger = logging.getLogger('sp.Controller')

    def _next_op_id(self) -> int:
        with self._op_lock:
            self._op_seq += 1
            return self._op_seq

    def _is_current_op(self, op_id: int) -> bool:
        with self._op_lock:
            return op_id == self._op_seq

    def _run_on_ui(self, fn):
        if self.run_async:
            Clock.schedule_once(lambda *_args: fn(), 0)
        else:
            fn()

    def _run_in_worker(self, fn):
        if self.run_async:
            threading.Thread(target=fn, daemon=True).start()
        else:
            fn()

    def _format_connections_text(self, cons) -> str:
        txt = ''
        for con in cons:
            if len(con) >= 2:
                txt += _("Connected {connection} to {address}\n").format(
                    connection=con[0], address=con[1]
                )
        return txt.rstrip('\n')

    def _apply_toggle_states(self, cons, optimistic_ssid: str = None):
        for _ssid, tb in self.Gui.toggles.items():
            tb.state = 'normal'
            tb.connected_state = False
        for con in cons:
            if len(con) < 2:
                continue
            ssid = con[0]
            tb = self.Gui.toggles.get(ssid)
            if tb is not None:
                tb.state = 'down'
                tb.connected_state = True
            else:
                self.logger.info(f"Could not find {ssid} in toggles, moving on")
        if optimistic_ssid and not cons:
            tb = self.Gui.toggles.get(optimistic_ssid)
            if tb is not None:
                tb.state = 'down'
                tb.connected_state = True

    def _apply_connection_state(self, op_id: int, cons, prov_ok: bool, preserve_status_if_empty: bool = False):
        if op_id is not None and not self._is_current_op(op_id):
            return

        self._apply_toggle_states(cons)
        if cons:
            self.Gui.ids.connect_label.text = self._format_connections_text(cons)
            if prov_ok:
                self.logger.info("BTP+ server is available")
                self.Gui.display_message(
                    _("The BTP+ server is available. You can update this machine."),
                    blink=False,
                )
                self.Gui.ids.update_button.disabled = False
            else:
                self.logger.warning("Cannot connect to the BTP+ server")
                text = _(
                    "Cannot connect to the BTP+ server. Please use another connection or contact your IT department."
                )
                self.Gui.display_message(f"[b][color=#e81f1f]{text}[/color][/b]", blink=True)
                self.Gui.ids.update_button.disabled = True
        else:
            self.logger.warning("No connections found")
            self.Gui.ids.connect_label.text = _("Not connected")
            self.Gui.ids.update_button.disabled = True
            if not preserve_status_if_empty:
                self.Gui.display_message(_("Not connected"), blink=False)

    def _verify_connected_worker(
        self,
        op_id: int,
        target_ssid: str = None,
        max_attempts: int = None,
        retry_delay: float = None,
        preserve_status_if_empty: bool = False,
    ):
        """Poll active IP assignment + BTP provisioner reachability with bounded settle retries."""
        attempts = max(1, int(self.VERIFY_MAX_ATTEMPTS if max_attempts is None else max_attempts))
        delay = float(self.VERIFY_RETRY_DELAY_SEC if retry_delay is None else retry_delay)
        cons = []
        prov_ok = False

        for attempt in range(1, attempts + 1):
            if op_id is not None and not self._is_current_op(op_id):
                return

            if attempt > 1:
                flush_dns_caches()

            try:
                cons = get_current_connections()
            except Exception as exc:
                self.logger.error(f"failed to check for connections (attempt {attempt}/{attempts}): {exc}")
                cons = []

            if cons:
                prov_ok = bool(check_provisioner())
                if prov_ok:
                    final_cons = list(cons)
                    self._run_on_ui(
                        lambda: self._apply_connection_state(op_id, final_cons, prov_ok=True)
                    )
                    return

            if attempt < attempts:
                snapshot = list(cons)

                def _interim_update(snap=snapshot):
                    if op_id is not None and not self._is_current_op(op_id):
                        return
                    self._apply_toggle_states(snap, optimistic_ssid=target_ssid)
                    if snap:
                        self.Gui.ids.connect_label.text = self._format_connections_text(snap)

                self._run_on_ui(_interim_update)
                if delay > 0:
                    self._sleep(delay)

        final_cons = list(cons)
        self._run_on_ui(
            lambda: self._apply_connection_state(
                op_id,
                final_cons,
                prov_ok=False,
                preserve_status_if_empty=preserve_status_if_empty,
            )
        )

    def _check_for_connected(self, *args):
        """Event-driven check of active connections and BTP provisioner reachability."""
        op_id = self._next_op_id()
        self._run_in_worker(
            lambda: self._verify_connected_worker(
                op_id=op_id,
                max_attempts=1,
                retry_delay=0.0,
                preserve_status_if_empty=True,
            )
        )

    def _get_wifi_pass(self, ssid, pas, *args):
        """Observer for InputDialog when entering a Wi-Fi password for the first time."""
        tb = self.Gui.toggles.get(ssid)
        if not pas:
            if tb is not None:
                tb.state = 'normal'
                tb.connected_state = False
            self._check_for_connected()
            return

        op_id = self._next_op_id()
        self.Gui.display_message(_("Start Connecting to {ssid}...").format(ssid=ssid))

        def _worker():
            result = connect_wifi(ssid, pas)
            if not self._is_current_op(op_id):
                return

            if result == 1:
                def _on_associated():
                    if not self._is_current_op(op_id):
                        return
                    cur_tb = self.Gui.toggles.get(ssid)
                    if cur_tb is not None:
                        cur_tb.state = 'down'
                        cur_tb.connected_state = True
                    self.Gui.display_message(_("Connected to {ssid}").format(ssid=ssid))

                self._run_on_ui(_on_associated)
                self._verify_connected_worker(
                    op_id=op_id,
                    target_ssid=ssid,
                    max_attempts=self.VERIFY_MAX_ATTEMPTS,
                    retry_delay=self.VERIFY_RETRY_DELAY_SEC,
                )
            elif not result:
                def _on_fail_generic():
                    if not self._is_current_op(op_id):
                        return
                    cur_tb = self.Gui.toggles.get(ssid)
                    if cur_tb is not None:
                        cur_tb.state = 'normal'
                        cur_tb.connected_state = False
                    self.Gui.display_message(_("Failed to connect to {ssid}").format(ssid=ssid))

                self._run_on_ui(_on_fail_generic)
            else:
                def _on_fail_auth():
                    if not self._is_current_op(op_id):
                        return
                    cur_tb = self.Gui.toggles.get(ssid)
                    if cur_tb is not None:
                        cur_tb.state = 'normal'
                        cur_tb.connected_state = False
                    self.Gui.display_message(
                        _("Failed to connect to {ssid}, check your password.").format(ssid=ssid)
                    )

                self._run_on_ui(_on_fail_auth)

        self._run_in_worker(_worker)

    def _scan_eth(self, *args):
        items = scan_eth()
        if not items:
            self.Gui.display_message(_("No wired device found"))
            return True
        self.Gui.fill_eth_box(items)
        return True

    def _scan_wifi(self, *args):
        items = scan_wifi()
        if not items:
            self.Gui.display_message(_("No wifi access points found"))
            return True
        self.Gui.fill_wifi_box(items)
        return True

    def _scan_and_verify_worker(self, op_id: int, verify_attempts: int = 1):
        wifi_items = scan_wifi()
        eth_items = scan_eth()
        if not self._is_current_op(op_id):
            return

        def _apply_scan():
            if not self._is_current_op(op_id):
                return
            if wifi_items:
                self.Gui.fill_wifi_box(wifi_items)
            else:
                self.Gui.display_message(_("No wifi access points found"))
            if eth_items:
                self.Gui.fill_eth_box(eth_items)
            elif not wifi_items:
                self.Gui.display_message(_("No wired device found"))

        self._run_on_ui(_apply_scan)
        self._verify_connected_worker(
            op_id=op_id,
            max_attempts=verify_attempts,
            retry_delay=1.0,
            preserve_status_if_empty=True,
        )

    def start(self, *args):
        """Called from the gui after we registered as an observer."""
        self.logger.info("Controller starting...")
        self._start()

    def _start(self, *args):
        op_id = self._next_op_id()

        def _startup_worker():
            started = start_network()
            if not self._is_current_op(op_id):
                return
            if not started:
                def _on_radio_retry():
                    self.Gui.display_message(
                        _("Failed to start network and/or wifi radio\nMake sure the wifi is enabled.")
                    )
                    self.Gui.display_message(
                        _("Start network scan again after 3 seconds, please wait...")
                    )

                self._run_on_ui(_on_radio_retry)
                self._sleep(3.0)
                if not self._is_current_op(op_id):
                    return
            else:
                self._run_on_ui(
                    lambda: self.Gui.display_message(_("Start network scanning, please wait..."))
                )
            self._scan_and_verify_worker(op_id=op_id, verify_attempts=2)

        self._run_in_worker(_startup_worker)

    def on_connect_button_clicked(self, data, *args):
        """Called when a Wi-Fi or Ethernet toggle button is clicked."""
        ssid, obj = data
        self.logger.info(f"on_connect_button_clicked called with: {ssid}")
        op_id = self._next_op_id()

        if obj.connected_state:
            module_logger.debug(f"Disconnecting {ssid}")
            self.Gui.display_message(_("Disconnecting from {ssid}, please wait...").format(ssid=ssid))

            def _disconnect_worker():
                ok = disconnect_connection(ssid)
                if not self._is_current_op(op_id):
                    return
                if not ok:
                    def _on_disc_fail():
                        obj.state = 'down'
                        obj.connected_state = True
                        self.Gui.display_message(
                            _("Failed to disconnect from {ssid}").format(ssid=ssid)
                        )

                    self._run_on_ui(_on_disc_fail)
                    return

                def _on_disc_ok():
                    obj.state = 'normal'
                    obj.connected_state = False
                    self.Gui.display_message(_("Disconnected from {ssid}").format(ssid=ssid))

                self._run_on_ui(_on_disc_ok)
                self._verify_connected_worker(
                    op_id=op_id,
                    max_attempts=1,
                    retry_delay=0.0,
                    preserve_status_if_empty=True,
                )

            self._run_in_worker(_disconnect_worker)
            return

        self.Gui.display_message(_("Start connecting to {ssid}, please wait...").format(ssid=ssid))

        def _connect_existing_worker():
            result = connect_wifi(ssid)
            if not self._is_current_op(op_id):
                return

            if result == -1:
                def _prompt_password():
                    if not self._is_current_op(op_id):
                        return
                    obj.state = 'normal'
                    obj.connected_state = False
                    dlg = self._dialog_factory(obs=partial(self._get_wifi_pass, ssid))
                    self.input_dlg = dlg
                    dlg.open()
                    if hasattr(dlg, 'focus_input'):
                        dlg.focus_input()

                self._run_on_ui(_prompt_password)
            elif result == 1:
                def _on_connected():
                    if not self._is_current_op(op_id):
                        return
                    obj.state = 'down'
                    obj.connected_state = True
                    self.Gui.display_message(_("Connected to {ssid}").format(ssid=ssid))

                self._run_on_ui(_on_connected)
                self._verify_connected_worker(
                    op_id=op_id,
                    target_ssid=ssid,
                    max_attempts=self.VERIFY_MAX_ATTEMPTS,
                    retry_delay=self.VERIFY_RETRY_DELAY_SEC,
                )
            elif result == 2:
                try:
                    reset_connection(ssid)
                except Exception as exc:
                    self.logger.warning(f"Failed resetting broken profile {ssid}: {exc}")

                def _on_wrong_saved_pass():
                    if not self._is_current_op(op_id):
                        return
                    obj.state = 'normal'
                    obj.connected_state = False
                    self.Gui.display_message(
                        _("Failed to connect to {ssid}, wrong password?").format(ssid=ssid)
                    )

                self._run_on_ui(_on_wrong_saved_pass)
            else:
                def _on_connect_failed():
                    if not self._is_current_op(op_id):
                        return
                    obj.state = 'normal'
                    obj.connected_state = False
                    self.Gui.display_message(_("Failed to connect to {ssid}").format(ssid=ssid))

                self._run_on_ui(_on_connect_failed)

        self._run_in_worker(_connect_existing_worker)

    def on_scan_button_clicked(self, *args):
        """Called from the gui."""
        op_id = self._next_op_id()
        self._run_in_worker(lambda: self._scan_and_verify_worker(op_id=op_id, verify_attempts=1))

    def on_update_button_clicked(self):
        """Called from the kv."""
        self.logger.info("on_update_button_clicked")

        def cbf():
            self.on_close_button_clicked(respawn_app=False)
            if 'DEBUG' in os.environ.keys():
                print("Running in debug, fake starting updater")
                sys.exit(0)
            else:
                os.system('sudo /usr/local/bin/start_updater &')

        dlg = YesNoDialog(_("Start Update?"), updater_text, cbf=cbf)
        dlg.open()

    def on_close_button_clicked(self, respawn_app: bool = True):
        """Called from the kv."""
        self.logger.info("on_close_button_clicked")
        Window.release_all_keyboards()
        running = App.get_running_app()
        if running is not None:
            running.stop()
        # Only launch start_gamesmenu_classic when NOT launched inside an active btp-kivy
        # helper session (BTP_IN_APP_HELPER=1), where btp-kivy is waiting for nmkivy to exit.
        if (
            respawn_app
            and not os.environ.get('BTP_IN_APP_HELPER')
            and os.path.exists('/usr/local/bin/start_gamesmenu_classic')
        ):
            os.system('/usr/local/bin/start_gamesmenu_classic')

    def on_forget_button_clicked(self):
        """Called from the kv."""
        self.logger.info("on_forget_button_clicked")
        op_id = self._next_op_id()

        def _forget_worker():
            result = delete_all_connections()
            if not self._is_current_op(op_id):
                return
            if not result:
                self._run_on_ui(
                    lambda: self.Gui.display_message(_("Failed to forget all connections"))
                )
            else:
                self._run_on_ui(
                    lambda: self.Gui.display_message(_("All connections forgotten"))
                )
                self._verify_connected_worker(
                    op_id=op_id,
                    max_attempts=1,
                    retry_delay=0.0,
                    preserve_status_if_empty=True,
                )

        self._run_in_worker(_forget_worker)


if __name__ == "__main__":

    class MyApp(App):
        def build(self):
            dlg = NMDialog()
            C = Controller(dlg)
            dlg.register_observer(C)
            return dlg

    MyApp().run()
