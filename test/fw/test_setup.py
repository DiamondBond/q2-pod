"""Setup (patch/setup.c, docs/internals.md#setup): the first-run screens over Home, opened once per arrival. A Q2 with a
config.ini and no SETUP key opens it on the first UI pass with Home on top and the screen lit. Its rows write their keys,
Auto-standby is off after it, Auto-shutdown's row agrees with the Standby page, a theme pick ends it, and Return goes
back a screen."""
import ctypes as C

import pytest

import host
from conftest import O, in_fork
from test_e2e_system import EVT_CLICK, KEY_RETURN, Flash, Q2, appearance, boot, controls, dark, lit

EVT_KEY_UP, EVT_DESTROY, EVENT_KEY = O['EVT_KEY_UP'], O['EVT_DESTROY'], O['EVENT_KEY']
CONFIG, CONFIRM = '/mnt/data/config.ini', 'dialog/confirminfo_dialog'
THEMES = [t['name'] for t in host.tools_theme.builtins()]  # by index: IPOD THEME
SCREENS = ['Playback', 'System', 'Power', 'Theme']
FROM_STOCK = {'SYSSET_STANDBYMODE': '1'}  # stock's config.ini: Auto-standby on
FROM_1X = {'Q2POD_RESUME': '1', 'Q2POD_CHARGELIMIT': '1', 'PLAYSET_ARTISTTYPE': '1'}


# Stock's en_US table for the keys Setup shows: its locale_info_tr answers the key itself for any other key, and for
# no locale.
STOCK_WORDS = {'system_powermanager': 'Power', 'standbyoff_saver': 'Auto-shutdown', 'standbyoff_1min': '1min',
               'standbyoff_3min': '3min', 'standbyoff_5min': '5min', 'standbyoff_10min': '10min'}
LOCALE = 0x5a5a0  # stock's locale, as its pages' tr_text hand it to locale_info_tr


def keyless(**ini):
    """A flash with no Setup key: a Q2 that has not run Setup."""
    flash = Flash(**ini)
    flash.ini.pop((b'Q2POD', b'SETUP'))
    return flash


class Page(Q2):
    """test_e2e_system's Q2 with what Setup builds: windows, lists, a window's close and key-up, and its rows."""
    def wire(self, fw):
        super().wire(fw)
        self.setup_reads = 0
        read = self.read_config

        def count(path, section, key, out, default, *_):
            self.setup_reads += C.string_at(key) == b'SETUP'
            return read(path, section, key, out, default)
        fw.mock('toolsReadConfig', count)
        # config.ini exists when the test has put it on the flash; every other path answers as the base harness does
        fw.mock('fw_access', lambda path, *_: -1 if C.string_at(path).decode() == CONFIG and CONFIG not in self.flash.files else 0)
        fw.mock('reset_poweroptions_timer', lambda *_: 0)
        fw.mock('window_create', lambda *_: self.window())
        fw.mock('list_view_create', lambda p, x, y, w, h, *_: self.screen.new(p, 'list_view', x, y, w, h))
        fw.mock('scroll_view_create', lambda p, x, y, w, h, *_: self.screen.new(p, 'scroll_view', x, y, w, h))
        fw.mock('window_close', lambda w, *_: self.shut(w))
        fw.mock('widget_set_name', lambda w, name, *_: self.name(w, C.string_at(name).decode()))
        words = {k.encode(): C.create_string_buffer(v.encode()) for k, v in STOCK_WORDS.items()}
        fw.mock('stock_locale_tr_trampoline', lambda info, key, *_:
                C.addressof(words[C.string_at(key)]) if info and C.string_at(key) in words else key)
        # stock's Home, built before Setup opens, translates its assets' tr_text with its locale
        fw.fn('ringnav_locale_tr', C.c_void_p, C.c_void_p, C.c_char_p)(LOCALE, b'home')

    def name(self, w, name):
        self.screen.names[w] = name
        self.screen.props.setdefault(w, {})['name'] = name

    def window(self):
        win = self.screen.new(self.screen.wm, 'window', 0, 0, 375, 320)
        self.screen.top = win
        self.screen.stack.append(win)
        return win

    def shut(self, w):
        """A window closes: its destroy handler runs, and the one under it is on top."""
        for hw, evt, fn, ctx in list(self.screen.handlers):
            if hw == w and evt == EVT_DESTROY:
                C.CFUNCTYPE(C.c_int, C.c_void_p, C.c_void_p)(fn)(ctx, 0)
        if w in self.screen.stack:
            self.screen.stack.remove(w)
        self.screen.top = self.screen.stack[-1] if self.screen.stack else 0
        return 0

    def top(self):
        return self.screen.props.get(self.screen.top, {}).get('name')

    def home(self):
        return self.screen.window('home_page')

    def key_up(self, key):
        """A key on the top window: its key-up handler, as AWTK calls it."""
        event = C.create_string_buffer(0x40)
        C.c_int.from_address(C.addressof(event) + EVENT_KEY).value = key
        for w, evt, fn, ctx in list(self.screen.handlers):
            if w == self.screen.top and evt == EVT_KEY_UP:
                return C.CFUNCTYPE(C.c_int, C.c_void_p, C.c_void_p)(fn)(ctx, C.addressof(event))
        raise AssertionError('no key-up handler on the top window')

    def tap(self, caption):
        """Centre on the row whose caption is exactly caption."""
        button = self.screen.button(caption, exact=True)
        (fn, ctx), = [(fn, ctx) for w, evt, fn, ctx in self.screen.handlers if w == button and evt == EVT_CLICK]
        return C.CFUNCTYPE(C.c_int, C.c_void_p, C.c_void_p)(fn)(ctx, 0)

    def rows(self):
        return self.screen.rows()

    def row(self, starts):
        found = [text for text in self.rows() if text.startswith(starts)]
        assert len(found) == 1, f'{starts!r} in {self.rows()}'
        return found[0]

    def click(self, starts):
        """Centre on the row whose text starts with starts."""
        self.screen.click(starts)

    def selected(self):
        """The row ringnav_select set on the top window's list."""
        for w in self.screen.subtree(self.screen.top):
            if '_ringnav_index' in self.screen.props.get(w, {}):
                return self.screen.props[w]['_ringnav_index']
        raise AssertionError('no selected row on the top window')


def arrive(fw, library, tmp_path, flash, config=True):
    """A Q2 with home on top and the screen lit: the first UI pass of a start."""
    q = Page(fw, library, tmp_path, flash)
    if config:
        q.flash.files[CONFIG] = b''
    q.home()
    lit(q)
    return q


def reach(q, screen):
    """From Setup's Welcome screen to screen's: Get Started, then Continue on each screen before it."""
    q.tap('Get Started')
    q.run_timers()
    for title in SCREENS[:SCREENS.index(screen)]:
        assert title in q.rows()
        q.tap('Continue')
        q.run_timers()


@pytest.fixture
def q2(fw, library, tmp_path):
    """A Q2 at home with config.ini and no Setup key, not yet lit: each test brings it to the first pass itself."""
    q = Page(fw, library, tmp_path, keyless())
    q.flash.files[CONFIG] = b''
    q.home()
    yield q
    q.shut(q.screen.top)


@pytest.mark.parametrize('ini', [{}, FROM_STOCK, FROM_1X], ids=['new', 'stock', '1.x'])
def test_each_arrival_opens_setup_once_and_no_later_start_opens_it_again(fw, library, tmp_path, ini):
    q = arrive(fw, library, tmp_path, keyless(**ini))
    assert q.top() == 'setup_page' and q.flash.get('Q2POD', 'SETUP') == '0'
    assert len(q.fw.calls('window_create')) == 1
    q.key_up(KEY_RETURN)  # on the first screen, Return leaves
    q.run_timers()
    assert q.top() == 'home_page'
    q.power_on()
    q.home()
    lit(q)
    q.loop()
    assert q.top() == 'home_page' and q.fw.calls('window_create') == []


def test_a_reset_brings_setup_back(fw, library, tmp_path):
    q = arrive(fw, library, tmp_path, keyless())
    q.key_up(KEY_RETURN)
    q.run_timers()
    q.flash.ini.clear()  # Reset Settings: config.ini is copied back with the defaults, and no key
    q.power_on()
    q.flash.files[CONFIG] = b''
    q.home()
    lit(q)
    assert q.top() == 'setup_page'


def test_no_config_ini_opens_nothing_and_writes_nothing(fw, library, tmp_path):
    q = Page(fw, library, tmp_path, keyless())
    q.home()
    q.var('g_standbyflag').value = 1
    lit(q)
    assert q.top() == 'home_page' and q.flash.get('Q2POD', 'SETUP') is None
    assert q.flash.get('SYSSET', 'STANDBYMODE') is None and q.var('g_standbyflag').value == 1


def test_setup_waits_while_another_page_is_on_top(fw, library, tmp_path):
    q = Page(fw, library, tmp_path, keyless())
    q.flash.files[CONFIG] = b''
    q.home()
    dialog = q.screen.window(CONFIRM)
    lit(q)
    assert q.top() == CONFIRM and q.flash.get('Q2POD', 'SETUP') is None
    q.shut(dialog)
    lit(q)
    assert q.top() == 'setup_page'


def test_setup_waits_for_a_lit_screen(q2):
    dark(q2)
    assert q2.top() == 'home_page' and q2.flash.get('Q2POD', 'SETUP') is None
    lit(q2)
    assert q2.top() == 'setup_page'


def test_the_key_is_read_once_per_start(fw, library, tmp_path):
    q = arrive(fw, library, tmp_path, Flash())  # a Q2 that has run Setup: the key is '0', so nothing opens
    for _ in range(3):
        q.loop()
    assert q.top() == 'home_page' and q.setup_reads == 1


def test_auto_standby_is_off_after_setup_whatever_it_was(q2):
    q2.var('g_standbyflag').value = 1
    q2.flash.ini[(b'SYSSET', b'STANDBYMODE')] = b'1'
    lit(q2)
    assert q2.top() == 'setup_page'
    assert q2.var('g_standbyflag').value == 0
    assert q2.flash.get('SYSSET', 'STANDBYMODE') == '0'


def test_stocks_guide_is_off_when_home_is_built(q2):
    guide = q2.var('g_guideflag')
    seen = []
    q2.fw.mock('stock_home_trampoline', lambda *_: seen.append(guide.value) or 0)
    guide.value = 1
    win = q2.screen.window('home_page')
    q2.fw.fn('coverflow_home', C.c_int, C.c_void_p, C.c_void_p)(win, 0)
    assert seen == [0] and guide.value == 0


def test_welcome_opens_with_get_started_and_return_goes_back_a_screen(q2):
    lit(q2)
    assert q2.top() == 'setup_page' and q2.selected() == 0
    assert 'Get Started' in q2.rows()
    reach(q2, 'Playback')
    assert 'Continue' in q2.rows() and q2.selected() == 3  # Playback's Continue, the last row
    q2.key_up(KEY_RETURN)
    q2.run_timers()
    assert 'Get Started' in q2.rows()
    q2.key_up(KEY_RETURN)
    q2.run_timers()
    assert q2.top() == 'home_page' and q2.flash.get('Q2POD', 'SETUP') == '0'


def test_skip_ends_setup_for_good(q2):
    lit(q2)
    q2.tap('Skip')
    q2.run_timers()
    assert q2.top() == 'home_page' and q2.flash.get('Q2POD', 'SETUP') == '0'


@pytest.mark.parametrize('starts,section,key', [('Album View', 'PLAYSET', 'ALBUMTYPE'),
                                                ('Artists', 'PLAYSET', 'ARTISTTYPE'),
                                                ('Enlarged Album Art', 'PLAYSET', 'COVERMODE')])
def test_a_playback_row_writes_its_key(q2, starts, section, key):
    lit(q2)
    reach(q2, 'Playback')
    assert q2.flash.get(section, key) is None
    q2.click(starts)
    assert q2.flash.get(section, key) is not None


@pytest.mark.parametrize('starts,section,key', [('24-Hour', 'SYSSET', 'TIME24H'), ('Key Tone', 'SYSSET', 'KEYTONE')])
def test_a_system_row_writes_its_key(q2, starts, section, key):
    lit(q2)
    reach(q2, 'System')
    assert q2.flash.get(section, key) is None
    q2.click(starts)
    assert q2.flash.get(section, key) is not None


@pytest.mark.parametrize('starts,key', [('Charge Limit', 'CHARGELIMIT'), ('Smart Wi-Fi', 'SMARTWIFI')])
def test_a_power_row_writes_its_key(q2, starts, key):
    lit(q2)
    reach(q2, 'Power')
    assert q2.flash.get('Q2POD', key) is None
    q2.click(starts)
    assert q2.flash.get('Q2POD', key) is not None


def closed_to_home(q, page):
    """page (System settings → Controls, or Display → Appearance) opened and closed again before the first lit pass:
    its labels are left kept, as on a Q2 that opened it earlier. Returns its window."""
    page(q)
    win = q.screen.top
    while q.top() != 'home_page':
        q.screen.back()
    return win


def test_key_tone_on_setup_does_not_touch_controls_row(q2):
    """Controls' Click With Headphones row is shown or hidden by Key Tone only on Controls itself (settings.c pod_click)."""
    closed_to_home(q2, controls)
    lit(q2)
    reach(q2, 'System')
    shown = len(q2.fw.calls('widget_set_visible'))
    q2.click('Key Tone')
    assert q2.flash.get('SYSSET', 'KEYTONE') is not None
    assert len(q2.fw.calls('widget_set_visible')) == shown


def test_auto_shutdown_cycles_off_then_10min_30min_1h_and_the_standby_page_names_each_time(q2):
    keys = [b'standbyoff_deep', b'standbyoff_saver', b'standbyoff_1min', b'standbyoff_3min', b'standbyoff_5min',
            b'standbyoff_10min']
    stock = C.create_string_buffer(b''.join(key.ljust(64, b'\0') for key in keys), 6 * 64)
    standby = q2.fw.fn('ringnav_standby_label', None, C.c_void_p, C.c_int, C.c_void_p)
    lit(q2)
    reach(q2, 'Power')
    assert q2.row('Auto-shutdown') == 'Auto-shutdown: Off'
    # mode, the Standby row, the Standby page's label (stock's key for row 5, the English for the new times), the Setup text
    for mode, row, label, text in [(4, 5, b'standbyoff_10min', '10min'), (8, 9, b'30min', '30min'),
                                   (10, 11, b'1h', '1h'), (0, None, None, 'Off')]:
        before = len(q2.fw.calls('reset_poweroptions_timer'))
        q2.click('Auto-shutdown')
        assert q2.row('Auto-shutdown') == f'Auto-shutdown: {text}'
        assert q2.flash.get('SYSSET', 'SAVEPOWERMODE') == str(mode)
        assert len(q2.fw.calls('reset_poweroptions_timer')) == before + 1
        if row:
            out = C.create_string_buffer(64)
            standby(C.addressof(out), row, C.addressof(stock))
            assert out.value == label


@pytest.mark.parametrize('mode,text', [(2, '3min'), (6, '20min')])  # stock's key, and one of the new times
def test_a_time_not_on_the_list_is_shown_as_it_is_and_the_next_press_goes_to_off(fw, library, tmp_path, mode, text):
    q = Page(fw, library, tmp_path, keyless())
    q.flash.files[CONFIG] = b''
    q.home()
    q.var('g_savepower_mode').value = mode  # set on the Standby page
    lit(q)
    reach(q, 'Power')
    assert q.row('Auto-shutdown') == f'Auto-shutdown: {text}'
    q.click('Auto-shutdown')
    assert q.row('Auto-shutdown') == 'Auto-shutdown: Off' and q.flash.get('SYSSET', 'SAVEPOWERMODE') == '0'


def test_off_to_on_asks_while_charge_limit_is_on(fw, library, tmp_path):
    q = arrive(fw, library, tmp_path, keyless(Q2POD_CHARGELIMIT='1'))
    reach(q, 'Power')
    q.confirm = 0  # Cancel
    q.click('Auto-shutdown')
    assert q.dialogs == [CONFIRM] and q.row('Auto-shutdown') == 'Auto-shutdown: Off'
    assert q.flash.get('SYSSET', 'SAVEPOWERMODE') is None
    q.confirm = 10  # Accept
    q.click('Auto-shutdown')
    assert len(q.dialogs) == 2 and q.row('Auto-shutdown') == 'Auto-shutdown: 10min'
    assert q.flash.get('SYSSET', 'SAVEPOWERMODE') == '4'


def test_a_return_pending_when_the_question_opens_waits_until_it_has_gone(fw, library, tmp_path):
    """Centre's click runs from a timer, so a Return in that pass arms Setup's step after it; the question's loop runs
    that step, which leaves the screen, and the row being clicked, alone until the question has gone."""
    q = arrive(fw, library, tmp_path, keyless(Q2POD_CHARGELIMIT='1'))
    reach(q, 'Power')
    page = q.screen.top
    q.key_up(KEY_RETURN)

    def question(name):
        dialog = q.screen.window(name)
        q.run_timers()  # the question's loop
        assert 'Auto-shutdown: Off' in q.screen.rows(page)
        q.shut(dialog)
        return 10  # Accept
    q.dialog = question
    q.click('Auto-shutdown')
    assert q.row('Auto-shutdown') == 'Auto-shutdown: 10min' and q.flash.get('SYSSET', 'SAVEPOWERMODE') == '4'
    q.run_timers()
    assert 'System' in q.rows()


def test_a_theme_pick_of_the_running_theme_ends_setup_and_writes_nothing(q2):
    lit(q2)
    reach(q2, 'Theme')
    assert q2.selected() == 0  # Minimal, the running theme
    q2.tap('Minimal')
    q2.run_timers()
    assert q2.top() == 'home_page' and q2.flash.get('IPOD', 'THEME') is None and q2.dialogs == []


def test_a_theme_pick_on_the_same_set_applies_live_and_ends_setup(q2):
    """Live, and Appearance's rows, left kept from an earlier visit, are not written: Setup's pick has no labels."""
    page = closed_to_home(q2, appearance)
    kept = q2.screen.rows(page)
    assert 'Theme: Minimal' in kept
    lit(q2)
    reach(q2, 'Theme')
    q2.tap('Modern')
    q2.run_timers()
    assert q2.dialogs == [] and q2.flash.get('IPOD', 'THEME') == str(THEMES.index('Modern'))
    assert q2.top() == 'home_page' and not q2.fw.calls('stock_reboot_trampoline')
    assert q2.screen.rows(page) == kept


def test_a_theme_pick_that_restarts_is_refused_and_setup_stays(q2):
    lit(q2)
    reach(q2, 'Theme')
    q2.confirm = 0  # Cancel the Restart to apply? prompt
    q2.tap('Classic')
    q2.run_timers()
    assert q2.dialogs == [CONFIRM] and q2.top() == 'setup_page'
    assert q2.flash.get('IPOD', 'THEME') is None and not q2.fw.calls('stock_reboot_trampoline')


def test_a_theme_pick_that_restarts_is_accepted_and_the_q2_restarts_into_it(q2):
    lit(q2)
    reach(q2, 'Theme')
    q2.confirm = 10  # Restart
    q2.tap('Classic')
    assert q2.flash.get('IPOD', 'THEME') == str(THEMES.index('Classic'))
    assert len(q2.fw.calls('stock_reboot_trampoline')) == 1


def classic(fw, library, tmp_path, **ini):
    """A Q2 booted into Classic, on its own geometry set, at Home with config.ini and no Setup key, lit: Setup open."""
    q = Page(fw, library, tmp_path, keyless(IPOD_THEME=str(THEMES.index('Classic')), **ini))
    q.flash.files[CONFIG] = b''
    boot(q)
    q.home()
    lit(q)
    return q


@in_fork
def test_a_settings_screen_under_classic_shows_each_rows_value_beside_it(fw, library, tmp_path):
    q = classic(fw, library, tmp_path)
    reach(q, 'Playback')
    assert q.rows() == ['Playback', 'Album View: List', 'Artists: Artist', 'Enlarged Album Art: Off', 'Continue']
    q.click('Enlarged Album Art')
    assert q.row('Enlarged Album Art') == 'Enlarged Album Art: On' and q.flash.get('PLAYSET', 'COVERMODE') == '1'


@in_fork
def test_picking_the_running_classic_with_row_art_off_asks_nothing_and_writes_nothing(fw, library, tmp_path):
    """Row Art Off runs Classic's text set, which a pick of Classic would ask to restart out of (theme_restart)."""
    q = classic(fw, library, tmp_path, IPOD_ROWART='0')
    reach(q, 'Theme')
    assert q.selected() == 2  # Classic, the running theme, in the picker's order
    ini = dict(q.flash.ini)
    q.tap('Classic')
    q.run_timers()
    assert q.dialogs == [] and q.flash.ini == ini and q.top() == 'home_page'
