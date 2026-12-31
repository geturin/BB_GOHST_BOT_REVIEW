"""Coexistence end to end with synthetic PE, assets, saves and local BB IM."""
import json
import os
from pathlib import Path
import tempfile
import struct
import unittest
from unittest.mock import patch

from test_install import image, NT
import coexist as co
import install_im as im
import run_review as w
import studio
import scan


class CoexistTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / "Steam 游戏"
        self.private = self.root / co.NAME
        self.dll = self.home / im.DLL
        self.dll.write_bytes(image(dll=True) + b"ReFrame-Progress-v2")
        self.exe = self.root / im.ORIGINAL
        self.old = self.root / im.DLL
        self.stock = image()
        for name, content in {
            im.ORIGINAL: self.stock, im.DLL: b"Original BB IM",
            "BBCF_IM/settings.ini":b"user", "d3d9.dll":b"other mod",
            co.STEAM:image(dll=True), "data/common/a.pac":b"abc",
            "data/Sound/BGM/theme.pac":b"theme", "data/Sound/bgm_End/theme.pac":b"ending",
            "data/Sound/BGM/custom/special.pac":b"user track",
            "data/Sound/BGM/BBCFIM_Volume/file.txt":b"volume", "data/other.dll":b"user mod",
            "Save/bbsave.dat":b"save", "Save/Replay/replay000.dat":b"local replay",
            "Save/Replay/unrelated.dat":b"other", "settings.ini":b"user config",
        }.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        for item in (patch.object(co, 'PROFILE', self.home),
                     patch.object(w, 'EXE_SHA256', im._hash(self.stock)),
                     patch.multiple(studio, DLL=self.dll, CONFIG=self.home / "location.json",
                                    STORE=self.home/'reviews', NATIVE=False),
                     patch.object(studio, 'discover', return_value=self.root),
                     patch.object(studio.hardware, 'query', return_value=[])):
            item.start()
            self.addCleanup(item.stop)

    def original_files(self):
        return {p:p.read_bytes() for p in self.root.rglob('*')
                if self.private not in p.parents and p.is_file()}

    def test_both_and_reinstall(self):
        before = self.original_files()
        state = co.inspect(self.root)
        self.assertTrue(state['isolated'] and state['can_install'])
        co.install(self.root, self.dll)
        self.assertTrue(co.inspect(self.root)['installed'])
        self.assertEqual(im.game_exe(self.private), self.private / im.COPY)
        for filename in ("Save/bbsave.dat","Save/Replay/replay000.dat",
                         "data/Sound/BGM/theme.pac","data/Sound/bgm_End/theme.pac",co.STEAM,im.ORIGINAL):
            original, new = self.root / filename, self.private / filename
            self.assertEqual(new.read_bytes(),original.read_bytes())
            self.assertFalse(new.samefile(original))
        self.assertTrue((self.private / "data/common/a.pac").samefile(self.root / "data/common/a.pac"))
        for name in ("settings.ini","BBCF_IM/settings.ini","d3d9.dll","data/other.dll",
                     "Save/Replay/unrelated.dat","data/Sound/BGM/custom/special.pac",
                     "data/Sound/BGM/BBCFIM_Volume/file.txt"):
            self.assertFalse((self.private / name).exists())
        save = self.private / "Save/bbsave.dat"
        save.write_bytes(b'new save')
        im.uninstall(self.private)
        self.assertTrue(co.inspect(self.root)['can_install'])
        co.install(self.root, self.dll)
        self.assertEqual(save.read_bytes(), b'new save')
        self.assertEqual(before, self.original_files())

    def test_steam_and_private_startups(self):
        ui = studio.Studio()
        self.assertRaises(ValueError, ui.ask, dict(action="install"))
        ui.ask(dict(action="install",confirm=True))
        self.assertEqual(json.loads(studio.CONFIG.read_bytes())["game"], str(self.root))
        self.assertEqual(ui.runtime,self.private)
        with patch.object(studio.subprocess, "Popen") as opened:
            ui.ask(dict(action="manual"))
            self.assertEqual(opened.call_args.kwargs["cwd"],self.private)
            self.assertEqual(opened.call_args.args[0],[str(self.private/im.COPY)])
            self.assertEqual(opened.call_args.kwargs['env']['SteamAppId'],'586140')
        with patch.object(ui,'run') as started, patch.object(ui,'pairing',return_value=(0,1)):
            ui.ask(dict(action="train",source="911000",side=1))
            self.assertEqual(started.call_args.args[1][1],str(self.private))
        with patch.object(studio,'pick',return_value=self.private/im.ORIGINAL):
            ui.ask(dict(action='game'))
        self.assertEqual(ui.game,self.root)
        ui.ask(dict(action='uninstall',confirm=True))
        self.assertFalse((self.private/im.DLL).exists())
        self.assertEqual(self.old.read_bytes(),b'Original BB IM')

    def test_legacy_compatible(self):
        self.old.unlink()
        self.assertTrue(co.inspect(self.root)['can_isolate'])
        ui=studio.Studio()
        ui.ask(dict(action="install",confirm=True))
        self.assertFalse(ui.check["isolated"])
        self.assertEqual(ui.runtime,self.root)
        self.assertRaises(ValueError,ui.ask,dict(action="isolate",confirm=True))
        ui.ask(dict(action="uninstall",confirm=True))
        ui.ask(dict(action="isolate",confirm=True))
        self.assertTrue(ui.check["isolated"])
        self.assertFalse(self.old.exists())

    def test_unknown_directory_never_taken_over(self):
        self.private.mkdir()
        unknown=self.private/'other'
        unknown.write_bytes(b'other')
        self.assertFalse(co.inspect(self.root)['can_install'])
        self.assertRaises((ValueError,OSError),co.install,self.root,self.dll)
        self.assertEqual(list(self.private.iterdir()),[unknown])

    def test_changed_steam_or_data_stops_launch(self):
        co.install(self.root,self.dll)
        steam=self.private/co.STEAM
        steam.write_bytes(image(dll=True)+b'x')
        self.assertFalse(co.inspect(self.root)['installed'])
        steam.write_bytes(image(dll=True))
        (self.private/'data/common/a.pac').unlink()
        with patch.object(studio.subprocess,'Popen') as opened:
            self.assertRaises(ValueError,studio.Studio().ask,dict(action='manual'))
            opened.assert_not_called()

    def test_abort_does_not_touch_original(self):
        before=self.original_files()
        with patch.object(os,'link',side_effect=OSError('no links')):
            self.assertRaisesRegex(ValueError,'NTFS',co.install,self.root,self.dll)
        self.assertEqual(before,self.original_files())
        self.assertFalse(self.private.exists())
        self.assertFalse(list(self.root.glob('.rf-*')))

    def test_wrong_build_or_foreign_exe(self):
        self.exe.write_bytes(image(build=False))
        (self.root / 'BBCF.exe.bak').write_bytes(self.stock)
        state=co.inspect(self.root)
        self.assertFalse(state['can_install'] or state['need_backup'])
        self.assertRaises(ValueError,co.install,self.root,self.dll)
        self.assertFalse(self.private.exists())

    def test_known_backup(self):
        changed=self.stock+b"custom"
        self.exe.write_bytes(changed)
        self.assertTrue(co.inspect(self.root)['need_backup'])
        self.assertRaises(ValueError,co.install,self.root,self.dll)
        back=self.root / 'BBCF.exe.backup'
        back.write_bytes(self.stock)
        self.assertEqual(co.inspect(self.root)['backup'],back.name)
        co.install(self.root,self.dll)
        back.unlink()
        self.assertTrue(co.inspect(self.root)['installed'])
        self.assertEqual((self.private/im.ORIGINAL).read_bytes(),self.stock)
        self.assertEqual(self.exe.read_bytes(),changed)

    def test_backup_prompt_and_change_since_selection(self):
        self.exe.write_bytes(self.stock+b"modded")
        ui=studio.Studio()
        self.assertTrue(ui.check['need_backup'])
        back=self.home/'手动备份.old'
        with patch.object(studio,'pick',return_value=back):
            back.write_bytes(self.stock+b'custom')
            self.assertRaises(ValueError,ui.ask,dict(action='backup'))
            back.write_bytes(self.stock)
            ui.ask(dict(action='backup'))
            self.assertEqual(ui.check['backup'],back.name)
            back.write_bytes(self.stock+b'other')
            self.assertRaises(ValueError,ui.ask,dict(action='install',confirm=True))
            back.write_bytes(self.stock)
            ui.ask(dict(action='install',confirm=True))
        self.assertTrue(ui.check['installed'])
        self.assertEqual(self.exe.read_bytes(),self.stock+b"modded")

    def test_checksum_extra_only(self):
        data=bytearray(image(checksum=True))
        data[NT+22]|=32
        off=NT+88
        data[off:off+4]=scan.checksum(data,off).to_bytes(4,"little")
        self.exe.write_bytes(data)
        self.assertFalse(im.inspect_game(self.root)['compatible'])
        self.assertEqual(co._image(self.exe),self.stock)
        data[off]^=1
        self.exe.write_bytes(data)
        self.assertTrue(co.inspect(self.root)['need_backup'])
        data[-1]^=1
        data[off:off+4]=scan.checksum(data,off).to_bytes(4,"little")
        self.exe.write_bytes(data)
        self.assertTrue(co.inspect(self.root)['need_backup'])

    def test_standard_laa(self):
        flagged=im._laa_copy(self.stock,NT)
        self.exe.write_bytes(flagged)
        co.install(self.root,self.dll)
        self.assertEqual(im.game_exe(self.private),self.private / im.ORIGINAL)
        self.assertEqual(self.exe.read_bytes(),flagged)

    def test_no_reparse_assets(self):
        link=self.root/'data'/'folder'
        try:link.symlink_to(self.home,target_is_directory=True)
        except OSError as e:self.skipTest(str(e))
        if not os.path.lexists(link):self.skipTest("symlinks unavailable")
        self.assertRaises(ValueError,co.install,self.root,self.dll)
        self.assertFalse(self.private.exists())

    @staticmethod
    def custom_image(flagged=False):
        # Non-stock PE with matching IM timestamp, image size and entry point.
        data=bytearray(image())
        struct.pack_into('<I',data,NT+84,512)
        section=NT+24+224
        data[section:section+8]=b'.text\0\0\0'
        struct.pack_into('<4I',data,section+8,0x1000,0x003A5500,512,512)
        struct.pack_into('<I',data,section+36,0x60000020)
        if flagged:data[NT+22]|=32
        return bytes(data)

    def test_local_install_uses_only_private_copy(self):
        current=self.custom_image()
        self.exe.write_bytes(current)
        before=self.original_files()
        ui=studio.Studio()
        self.assertTrue(ui.check['can_local'] and ui.check['need_backup'])
        self.assertFalse(ui.check['can_install'])
        self.assertRaises(ValueError,ui.ask,dict(action='install',confirm=True))
        payload=dict(action='install_local',fingerprint=im._hash(current))
        self.assertRaises(ValueError,ui.ask,payload)
        self.assertRaises(ValueError,ui.ask,dict(payload,confirm=True,fingerprint='0'*64))
        self.assertFalse(self.private.exists())
        ui.ask(dict(payload,confirm=True))
        self.assertTrue(ui.check['local_active'] and ui.check['installed'])
        self.assertEqual(ui.runtime,self.private)
        launched=im.game_exe(self.private)
        self.assertEqual(launched,self.private/im.ORIGINAL)
        self.assertEqual(launched.read_bytes(),self.custom_image(True))
        self.assertFalse(scan.compatible(launched.read_bytes()))
        self.assertFalse(im.inspect_game(self.root)['compatible'])
        with patch.object(studio.subprocess,'Popen') as launch:
            studio.Studio().ask(dict(action='manual'))
            self.assertEqual(launch.call_args.args[0],[str(launched)])
        ui.ask(dict(action='uninstall',confirm=True))
        ui.ask(dict(action='install',confirm=True))
        self.assertTrue(ui.check['installed'] and ui.check['local_active'])
        self.assertEqual(before,self.original_files())

    def test_local_scan_routes_through_private_receipt(self):
        current=self.custom_image(True)
        self.exe.write_bytes(current)
        self.dll.write_bytes(self.dll.read_bytes()+b"BBSCAN2 BBPROBE1")
        co.install(self.root,self.dll,local_sha256=im._hash(current))
        self.assertEqual((self.private/im.ORIGINAL).read_bytes(),current)
        (self.private/'BBCF_IM'/'ReplayAI').mkdir()
        testfile=self.home/'replay.dat'
        testfile.write_bytes(b'simulated')
        def check_scan(folder):
            scan.main(['--game',str(folder),'--replay',str(testfile),'--out',str(self.home/'review'),
                       '--side','1','--bot','123456_0'])
        with patch.object(scan.raw_inputs,'decode',side_effect=ValueError('replay check reached')) as reached:
            self.assertRaisesRegex(ValueError,'replay check reached',check_scan,self.private)
            self.assertRaisesRegex(ValueError,'11073075',check_scan,self.root)
            (self.private/im.ORIGINAL).write_bytes(current+b'changed')
            self.assertRaises(ValueError,check_scan,self.private)
            self.assertEqual(reached.call_count,1)

    def test_local_consent_bound_to_actual_source(self):
        self.exe.write_bytes(self.custom_image())
        ui=studio.Studio()
        payload=dict(action='install_local',confirm=True,fingerprint=ui.check['local_sha256'])
        self.exe.write_bytes(self.custom_image(True))
        self.assertRaises(ValueError,ui.ask,payload)
        self.assertFalse(self.private.exists())
        ui.refresh()
        old=co._saves
        def change(game,stage):
            old(game,stage)
            self.exe.write_bytes(self.custom_image())
        with patch.object(co,'_saves',side_effect=change):
            self.assertRaises(ValueError,ui.ask,dict(payload,fingerprint=ui.check['local_sha256']))
        self.assertFalse(self.private.exists())

    def test_local_receipt_must_be_pinned_per_user(self):
        current=self.custom_image(True)
        self.exe.write_bytes(current)
        co.install(self.root,self.dll,local_sha256=im._hash(current))
        saved=co._approval_file((self.private/co.MARK).read_bytes())
        self.assertTrue(saved.is_file())
        self.assertFalse(self.root in saved.parents)
        another=self.home/'another'
        another.mkdir()
        with patch.object(co,'PROFILE',another):
            self.assertFalse(co.inspect(self.root)['installed'])
            self.assertRaises(ValueError,im.game_exe,self.private)
        self.assertTrue(co.inspect(self.root)['installed'])
        changed=current+b'different'
        (self.private/im.ORIGINAL).write_bytes(changed)
        for key,field in ((co.MARK,'exe'),(im.MANIFEST,'original_sha256')):
            target=self.private/key
            info=json.loads(target.read_bytes())
            info[field]=im._hash(changed)
            target.write_bytes(im._encode(info))
        self.assertRaises(ValueError,im.game_exe,self.private)
        self.assertFalse(co.inspect(self.root)['installed'])

    def test_corrupt_or_incompatible_cannot_use_local_path(self):
        for body in (self.custom_image()[:1023],image(build=False),image() + b'not a complete section'):
            self.exe.write_bytes(body)
            self.assertFalse(co.inspect(self.root)['can_local'])
            self.assertRaises(ValueError,co.install,self.root,self.dll,local_sha256=im._hash(body))
            self.assertFalse(self.private.exists())

    def test_legacy_im_exe_discovery(self):
        self.exe.write_bytes(self.custom_image())
        for filename in ('BBCF_IM_4GB.exe','BBCF.exe.bbcfim-old.13422'):
            backup=self.root/filename
            backup.write_bytes(im._laa_copy(self.stock,NT))
            state=co.inspect(self.root)
            self.assertFalse(state['can_local'])
            self.assertEqual(state['backup'],filename)
            self.assertTrue(state['can_install'])
            backup.unlink()
        self.assertTrue(co.inspect(self.root)['can_local'])

    def test_bak_same_build_same_size_different_contents(self):
        backup=self.root/'BBCF.exe.bak'
        current=self.custom_image()
        saved=current[:-1]+b'Q'
        self.exe.write_bytes(current)
        backup.write_bytes(saved)
        before=self.original_files()
        ui=studio.Studio()
        self.assertTrue(ui.check['can_local'])
        self.assertFalse(ui.check['local_backup'])
        self.assertEqual(ui.check['local_sha256'],im._hash(current))
        with patch.object(studio,'pick',return_value=backup):
            ui.ask(dict(action='backup'))
            self.assertTrue(ui.check['local_backup'] and ui.check['can_local'])
            self.assertEqual(ui.check['local_path'],str(backup))
            self.assertEqual(ui.check['local_sha256'],im._hash(saved))
            ui.ask(dict(action='use_current'))
            self.assertEqual(ui.check['local_sha256'],im._hash(current))
            ui.ask(dict(action='backup'))
        self.assertRaises(ValueError,ui.ask,dict(action='install_local',confirm=True,fingerprint=im._hash(current)))
        ui.ask(dict(action='install_local',confirm=True,fingerprint=im._hash(saved)))
        self.assertEqual(im.game_exe(self.private).read_bytes(),im._with_laa(saved,NT))
        self.assertEqual(self.original_files(),before)
        backup.unlink()
        self.assertTrue(studio.Studio().check['installed'])

    def test_bak_changed_after_selection_and_wrong_build(self):
        self.exe.write_bytes(self.custom_image())
        backup=self.root/'BBCF.exe.bak'
        ui=studio.Studio()
        with patch.object(studio,'pick',return_value=backup):
            backup.write_bytes(image(build=False))
            self.assertRaises(ValueError,ui.ask,dict(action="backup"))
            self.assertIsNone(ui.backup)
            backup.write_bytes(self.custom_image(True))
            ui.ask(dict(action="backup"))
            backup.write_bytes(self.custom_image(True)+b'new content')
            self.assertRaises(ValueError,ui.ask,dict(action='install_local',confirm=True,
                              fingerprint=ui.check['local_sha256']))
            self.assertFalse(self.private.exists())
