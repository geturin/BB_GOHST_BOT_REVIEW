"""Offline studio installation flows. Only the action transport is simulated."""
from pathlib import Path
import shutil
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import studio

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

GAME = r'D:\SteamLibrary\steamapps\common\BlazBlue Centralfiction'
PRIVATE = GAME + r'\BBCF_ReFrame'


@unittest.skipUnless(sync_playwright and shutil.which('chromium'), 'requires Playwright and Chromium')
class CoexistUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine = sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        cls.browser = engine.chromium.launch(executable_path=shutil.which('chromium'))
        cls.addClassCleanup(cls.browser.close)
        preview = cls.browser.new_page()
        preview.set_content(studio.studio_html('preview'))
        cls.base = preview.evaluate('data')
        preview.close()

    def open(self, check, replies=None):
        p = self.browser.new_page(viewport=dict(width=1320, height=920))
        self.addCleanup(p.close)
        p.set_default_timeout(3500)
        errors = []
        p.on('pageerror', lambda exc: errors.append(str(exc)))
        self.addCleanup(self.assertEqual, errors, [])
        self.confirm = True
        self.dialogs = []

        def confirm(dialog):
            self.dialogs.append(dialog.message)
            dialog.accept() if self.confirm else dialog.dismiss()

        p.on('dialog', confirm)
        # Keep call(), polling, and tab changes intact. No game, filesystem,
        # localhost service or real network requests are needed.
        p.evaluate("""([state, replies]) => {
          window.calls=[];
          window.fetch=async (url,request) => {
            const message=JSON.parse(request.body);
            if(message.action!=='state') calls.push(message);
            if(replies[message.action]) state.check=replies[message.action];
            return {ok:true, json:async()=>structuredClone(state)};
          }
        }""", [dict(self.base, game=GAME, check=check), replies or {}])
        p.set_content(studio.studio_html())
        p.wait_for_selector('#intro:visible,#workbox:visible,#noticeUpdate:visible')
        return p

    def check_call(self, p, action, confirmed=False):
        payload = p.evaluate('calls.at(-1)')
        self.assertEqual(payload['action'], action)
        self.assertIs(payload.get('confirm'), True if confirmed else None)

    def test_external_dll_backup_install_and_copy(self):
        pending = dict(isolated=True, runtime=PRIVATE, need_backup=True, can_install=False,
                       message='需要原版备份 <img src=x>' + 'x' * 120)
        verified = dict(pending, need_backup=False, backup='BBCF.exe.bak', can_install=True,
                        message='原版备份已验证。')
        installed = dict(verified, installed=True, can_install=False, can_uninstall=True,
                         importable=2, message='独立复盘组件已就绪。')
        p = self.open(pending, dict(backup=verified, install=installed,
                                    importbots=dict(installed, importable=0), uninstall=verified))
        self.assertEqual(p.inner_text('#startup'), pending['message'])
        self.assertEqual(p.locator('#startup img, #installstatus img').count(), 0)
        self.assertIn('选择 EXE 备份', p.inner_text('#first'))
        p.click('#introSetup')
        self.assertTrue(p.is_visible('#backup'))
        self.assertFalse(p.is_visible('#install'))
        self.assertFalse(p.is_visible('#isolate'))
        p.click('[data-tab=work]')
        p.click('#first')
        self.check_call(p, 'backup')
        self.assertIn('BBCF.exe.bak', p.inner_text('#backupName'))
        self.assertTrue(p.is_visible('#install'))
        self.assertIn('安装共存版', p.inner_text('#install'))
        p.click('[data-tab=work]')
        self.assertIn('BBCF.exe.bak', p.inner_text('#backupIntro'))
        self.assertIn('安装共存版', p.inner_text('#first'))
        self.confirm = False
        p.click('#first')
        self.assertEqual(p.evaluate('calls.length'), 1)
        self.assertIn('硬链接', self.dialogs[-1])
        self.confirm = True
        p.click('#first')
        self.check_call(p, 'install', True)
        self.assertTrue(p.is_visible('#importbots'))
        self.assertIn('2', p.inner_text('#importCount'))
        self.assertEqual(p.inner_text('#path'), GAME)
        self.assertEqual(p.inner_text('#runtime'), PRIVATE)
        self.assertIn('不能同时运行', p.inner_text('#steamNote'))
        self.assertIn('Replay', p.inner_text('#privateData'))
        self.assertIn('NTFS 硬链接', p.inner_text('#privateData'))
        self.assertIn('音乐', p.inner_text('#privateData'))
        self.assertIn('Steam 云存档', p.inner_text('#privateData'))
        self.confirm = False
        p.click('#importbots')
        self.assertEqual(p.evaluate('calls.length'), 2)
        self.confirm = True
        p.click('#importbots')
        self.check_call(p, 'importbots', True)
        self.assertIn('跳过', self.dialogs[-1])
        self.assertFalse(p.is_visible('#importbots'))
        self.assertIn('独立版', p.inner_text('#manual'))
        p.click('#manual')
        self.check_call(p, 'manual')
        p.click('#showlogs')
        self.check_call(p, 'logs')
        p.click('#uninstall')
        self.check_call(p, 'uninstall', True)
        self.assertIn('保留独立目录、资源', self.dialogs[-1])
        self.assertTrue(p.is_visible('#install'))

    def test_clean_optional_isolation(self):
        clean = dict(can_isolate=True, can_install=True, message='可安装。')
        installed = dict(isolated=True, installed=True, runtime=PRIVATE, message='已安装。')
        p = self.open(clean, dict(isolate=installed))
        self.assertTrue(p.is_visible('#firstIsolate'))
        self.assertIn('安装复盘组件', p.inner_text('#first'))
        p.click('#introSetup')
        self.assertTrue(p.is_visible('#install'))
        self.assertTrue(p.is_visible('#isolate'))
        self.assertFalse(p.is_visible('#runtime'))
        p.click('#isolate')
        self.check_call(p, 'isolate', True)
        self.assertTrue(p.is_visible('#trainbox'))
        p.click('[data-tab=setup]')
        self.assertTrue(p.is_visible('#runtime'))
        self.assertFalse(p.is_visible('#isolate'))
        self.assertFalse(p.is_visible('#importbots'))

    def test_pending_isolation_uses_install_action(self):
        pending = dict(isolated=True, runtime=PRIVATE, can_install=True, can_isolate=True,
                       message='保留已有 DLL。')
        p = self.open(pending, dict(install=dict(isolated=True, runtime=PRIVATE,
                                                  installed=True, message='已就绪。')))
        self.assertFalse(p.is_visible('#firstIsolate'))
        p.click('#introSetup')
        self.assertIn('安装共存版', p.inner_text('#install'))
        self.assertFalse(p.is_visible('#isolate'))
        p.click('#install')
        self.check_call(p, 'install', True)
        self.assertTrue(p.is_visible('#trainbox'))

    def test_current_exe_explicit_confirmation_and_fingerprint(self):
        sha = 'ad16c72b0981' + 'e' * 52
        pending = dict(can_local=True, local_path=GAME+r'\BBCF.exe', local_sha256=sha, need_backup=True, isolated=True,
                       runtime=PRIVATE, message='当前 EXE 内容与标准版不同。')
        installed = dict(local_active=True, installed=True, isolated=True, runtime=PRIVATE,
                         message='已安装。')
        p = self.open(pending, dict(install_local=installed))
        p.set_viewport_size(dict(width=320, height=860))
        for tab, main, other, note in [('work','first','firstBackup','intro'),
                                        ('setup','install','backup','setupbox')]:
            p.click('[data-tab='+tab+']')
            self.assertLessEqual(p.evaluate('document.body.scrollWidth'),320)
            self.assertIn('使用当前 EXE 安装共存版', p.inner_text('#'+main))
            self.assertTrue(p.is_visible('#'+other))
            self.assertIn(sha[:12], p.inner_text('#'+note))
            self.assertNotIn(sha, p.inner_text('#'+note))
            self.assertIn('快速试跑', p.inner_text('#'+note))
            self.confirm = False
            p.click('#'+main)
            self.assertEqual(p.evaluate('calls.length'),0)
            for phrase in ('可信', 'Steam', '崩溃', '不同步', '评分不准', '4 GB', sha[:12], GAME):
                self.assertIn(phrase, self.dialogs[-1])
        self.confirm = True
        p.click('#install')
        self.check_call(p, 'install_local', True)
        self.assertEqual(p.evaluate('calls.at(-1).fingerprint'),sha)
        self.assertTrue(p.is_visible('#trainbox'))
        self.assertIn('本机 EXE', p.inner_text('#installed'))
        p.click('[data-tab=setup]')
        self.assertFalse(p.is_visible('#backup'))
        self.assertIn('本机 EXE', p.inner_text('#modeLabel'))

    def test_backup_instead_of_current_exe(self):
        pending = dict(can_local=True, local_path=GAME+r'\BBCF.exe', local_sha256='a'*64, need_backup=True,
                       isolated=True, runtime=PRIVATE, message='可选择安装来源。')
        verified = dict(pending, need_backup=False, can_install=True, backup='BBCF.exe.bak')
        p = self.open(pending, dict(backup=verified))
        p.click('#firstBackup')
        self.check_call(p, 'backup')
        self.assertFalse(p.is_visible('#backup'))
        p.click('#install')
        self.check_call(p, 'install', True)
        self.assertNotIn('fingerprint',p.evaluate('calls.at(-1)'))

    def test_local_mode_requires_valid_fingerprint(self):
        pending = dict(can_local=True, local_path=GAME+r'\BBCF.exe', local_sha256='z'*64, need_backup=True,
                       isolated=True, runtime=PRIVATE, message='请选择备份。')
        p = self.open(pending)
        self.assertIn('选择 EXE 备份', p.inner_text('#first'))
        self.assertFalse(p.is_visible('#firstBackup'))
        p.click('#first')
        self.check_call(p, 'backup')

    def test_selected_nonstandard_backup_can_install_or_switch(self):
        current = dict(can_local=True, local_path=GAME+r'\BBCF.exe', local_sha256='a'*64,
                       need_backup=True, isolated=True, runtime=PRIVATE, message='版本标识匹配。')
        selected = dict(current, local_backup=True, local_path=r'D:\本地备份\BBCF.exe.bak',
                        local_sha256='b'*64)
        p = self.open(current,dict(backup=selected,use_current=current))
        p.set_viewport_size(dict(width=320,height=800))
        for tab, button, switch, path in [('work','first','firstCurrent','backupIntro'),
                                          ('setup','install','useCurrent','backupName')]:
            p.click('[data-tab=work]')
            p.click('#firstBackup')
            p.click('[data-tab='+tab+']')
            self.assertIn('使用所选备份安装共存版',p.inner_text('#'+button))
            self.assertIn(selected['local_path'],p.inner_text('#'+path))
            self.assertLessEqual(p.evaluate('document.body.scrollWidth'),320)
            self.confirm = False
            p.click('#'+button)
            for word in ('非标准','可信','未启动过',selected['local_path'],'b'*12):
                self.assertIn(word,self.dialogs[-1])
            self.assertNotIn(current['local_path'],self.dialogs[-1])
            p.click('#'+switch)
            self.check_call(p,'use_current')
            self.assertIn('使用当前 EXE 安装共存版',p.inner_text('#'+button))
            self.assertFalse(p.is_visible('#'+switch))
        p.click('#backup')
        self.confirm = True
        p.click('#install')
        self.check_call(p,'install_local',True)
        self.assertEqual(p.evaluate('calls.at(-1).fingerprint'),selected['local_sha256'])

    def test_invalid_backup_can_return_to_current(self):
        selected = dict(need_backup=True, can_local=False, local_backup=True,
                        local_path=r'D:\备份\BBCF.exe.bak', isolated=True, message='版本不符。')
        p = self.open(selected)
        self.assertTrue(p.is_visible('#firstCurrent'))
        self.assertIn('BBCF.exe.bak',p.inner_text('#backupIntro'))
        p.click('#introSetup')
        self.assertTrue(p.is_visible('#backup'))
        self.assertFalse(p.is_visible('#install'))
        p.click('#useCurrent')
        self.check_call(p,'use_current')

    def test_legacy_upgrade(self):
        current = dict(installed=True, can_uninstall=True, message='已安装。')
        p = self.open(dict(current, outdated=True), dict(upgrade=current))
        p.click('#upgrade')
        self.check_call(p, 'upgrade', True)
        self.assertTrue(p.is_visible('#trainbox'))
        p.click('[data-tab=setup]')
        self.assertTrue(p.is_visible('#manual'))
        for name in ('runtime','isolate','importbots','backup','privateData'):
            self.assertFalse(p.is_visible('#'+name))
        self.assertIn('RE:FRAME 0.1.0', p.inner_text('footer'))

    def test_long_paths_and_busy_controls(self):
        p = self.open(dict(isolated=True, need_backup=True, runtime=PRIVATE, message='请检查。'))
        for check in (dict(need_backup=True),dict(can_install=True, backup='备份'+'a'*150+'.exe'),
                      dict(installed=True, can_uninstall=True, importable=5)):
            p.evaluate("""check => {
              data.game='x'.repeat(240);
              data.check={...check,isolated:true,runtime:data.game+'/BBCF_ReFrame',
                          message:'测试'+'e'.repeat(100)};
              data.job.running=false;goTab('work')
            }""",check)
            for tab in ('work','setup'):
                p.click('[data-tab='+tab+']')
                for width in (320,390,768,840,1024,1440):
                    p.set_viewport_size(dict(width=width,height=860))
                    self.assertLessEqual(p.evaluate('document.body.scrollWidth'),width)
            p.evaluate("data.job.running=true;paint()")
            for name in ('backup','install','first','firstIsolate','isolate','importbots','manual','uninstall'):
                self.assertTrue(p.is_disabled('#'+name))
