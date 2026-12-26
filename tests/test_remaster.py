#!/usr/bin/env python3
"""The remastered version of the games: what the console writes for each game, and that the player's own
settings survive switching. It uses a made-up home folder, discs and patches: no emulator or game is needed.

Usage: python3 -m unittest discover tests
"""
import os
import platform
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

HOME = Path(tempfile.mkdtemp(prefix='paistation-test-'))
os.environ.update(HOME=str(HOME), PAISTATION_DATA=str(HOME / 'data'))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
with mock.patch.object(platform, 'machine', return_value='x86_64'):
    import server  # noqa: E402

RTX = {'id': '10de:1f11', 'name': 'NVIDIA GeForce RTX 2060', 'dedicated': True}
INTEL = {'id': '8086:3e9b', 'name': 'Intel UHD 630', 'dedicated': False}
PATCH = 'gametitle=%s\n\n[Widescreen 16:9]\ngsaspectratio=16:9\npatch=1,EE,00100000,word,3c013f40\n\n[50 FPS]\npatch=1,EE,00200000,word,1\n'


def disc(path, boot, words):
    """A PS2 disc image with SYSTEM.CNF and an executable made of those 32-bit words."""
    cnf = ('BOOT2 = cdrom0:\\%s;1\r\nVER = 1.00\r\nVMODE = PAL\r\n' % boot).encode()
    elf = struct.pack('<%dI' % len(words), *words) + b'\x01'  # the odd byte at the end does not count

    def record(name, lba, size):
        name = name.encode()
        r = bytearray(33 + len(name) + (len(name) + 1) % 2)
        r[0], r[2:6], r[10:14], r[32], r[33:33 + len(name)] = len(r), struct.pack('<I', lba), struct.pack('<I', size), len(name), name
        return bytes(r)
    pvd = bytearray(2048)
    pvd[1:6], pvd[156:190] = b'CD001', record('\0', 20, 2048)
    root = record('SYSTEM.CNF;1', 21, len(cnf)) + record(boot + ';1', 22, len(elf))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'\0' * 2048 * 16 + bytes(pvd) + b'\0' * 2048 * 3 + root.ljust(2048, b'\0') + cnf.ljust(2048, b'\0') + elf)


class Remaster(unittest.TestCase):
    def setUp(self):
        for d in ('Games', 'Emulators', '.local'):
            server.shutil.rmtree(HOME / d, ignore_errors=True)
        self.cards(RTX)
        disc(HOME / 'Games/PS2/bundled.iso', 'SLES_518.97', [0x73E68400, 0x75])
        disc(HOME / 'Games/PS2/same code.iso', 'SLUS_208.26', [0xC71A6146])
        disc(HOME / 'Games/PS2/no patch.iso', 'SLES_500.00', [0x12345678])
        resources = HOME / 'Emulators/pcsx2/usr/bin/resources'
        resources.mkdir(parents=True)
        with zipfile.ZipFile(resources / 'patches.zip', 'w') as z:
            z.writestr('SLES-51897_73E68475.pnach', PATCH % 'Hit & Run')
            z.writestr('SLES-52055_C71A6146.pnach', (PATCH % 'Stone').replace('\n', '\r\n'))
        (resources / 'GameIndex.yaml').write_text('SLES-50000:\n  name: "No patch"\n  gsHWFixes:\n    recommendedBlendingLevel: 4 # Lights.\n')
        server.GameDB.entries = None
        gc = HOME / 'Games/GC/zelda.iso'
        gc.parent.mkdir(parents=True)
        gc.write_bytes(b'GZ2P01'.ljust(0x1c, b'\0') + b'\xc2\x33\x9f\x3d' + b'Zelda'.ljust(0x3e0, b'\0'))
        server.LIBRARY.scan()
        self.ps2, self.gc = server.SYSTEM['ps2'], server.SYSTEM['gc']
        self.data = HOME / 'Emulators/data/PCSX2'
        self.settings = self.data / 'gamesettings'

    def cards(self, *cards):
        server.dedicated_gpu.cards = [*cards, INTEL]

    def value(self, name, key, section='EmuCore/GS'):
        return server.ini_value(self.settings / (name + '.ini'), section, key)

    def version(self, value, system=None):
        server.set_emulator_setting(system or self.ps2, 'remaster', value)

    def test_crc(self):
        self.assertEqual(server.disc_crc(HOME / 'Games/PS2/bundled.iso'), '73E68475')
        self.assertEqual(server.disc_serial(HOME / 'Games/PS2/bundled.iso'), ('SLES-51897', 'PAL'))
        self.assertIsNone(server.disc_crc(HOME / 'Games/GC/zelda.iso'))

    def test_resolution_follows_the_graphics_card(self):
        server.apply_remaster(self.ps2)
        server.apply_remaster(self.gc)
        zelda = HOME / '.local/share/dolphin-emu/GameSettings/GZ2P01.ini'
        self.assertEqual(self.value('SLES-51897_73E68475', 'upscale_multiplier'), '4')
        self.assertEqual(server.ini_value(zelda, 'Video_Settings', 'InternalResolution'), '4')
        self.cards()
        server.apply_remaster(self.ps2)
        server.apply_remaster(self.gc)
        self.assertEqual(self.value('SLES-51897_73E68475', 'upscale_multiplier'), '2')
        self.assertEqual(server.ini_value(zelda, 'Video_Settings', 'InternalResolution'), '2')

    def test_widescreen_only_with_a_patch(self):
        server.apply_remaster(self.ps2)
        for name in ('SLES-51897_73E68475', 'SLUS-20826_C71A6146'):
            self.assertEqual(self.value(name, 'AspectRatio'), '16:9')
            self.assertEqual(self.value(name, 'Enable', 'Patches'), 'Widescreen 16:9')
        self.assertIsNone(self.value('SLES-50000_12345678', 'AspectRatio'))
        # Only the release PCSX2 has no patch for gets a copy, and of that section alone
        self.assertEqual([p.name for p in (self.data / 'patches').iterdir()], ['SLUS-20826_C71A6146.pnach'])
        copied = (self.data / 'patches/SLUS-20826_C71A6146.pnach').read_text()
        self.assertIn('3c013f40', copied)
        self.assertNotIn('50 FPS', copied)

    def test_blending_the_database_recommends(self):
        server.apply_remaster(self.ps2)
        self.assertEqual(self.value('SLES-50000_12345678', 'accurate_blending_unit'), '4')
        self.assertEqual(self.value('SLES-51897_73E68475', 'accurate_blending_unit'), '2')
        self.cards()
        server.apply_remaster(self.ps2)
        self.assertEqual(self.value('SLES-50000_12345678', 'accurate_blending_unit'), '2')

    def test_original_takes_everything_out(self):
        server.apply_remaster(self.ps2)
        self.version('false')
        self.assertEqual(list(self.settings.iterdir()) + list((self.data / 'patches').iterdir()), [])
        self.version('true')
        self.assertEqual(len(list(self.settings.iterdir())), 3)

    def test_the_players_own_files_come_back(self):
        mine = self.settings / 'SLES-51897_73E68475.ini'
        mine.parent.mkdir(parents=True)
        mine.write_text('[EmuCore/GS]\nupscale_multiplier = 1\n')
        server.apply_remaster(self.ps2)
        self.assertEqual(self.value('SLES-51897_73E68475', 'upscale_multiplier'), '4')
        self.version('false')
        self.assertEqual(mine.read_text(), '[EmuCore/GS]\nupscale_multiplier = 1\n')

    def test_changes_to_a_remastered_game_stay(self):
        server.apply_remaster(self.ps2)
        game = self.settings / 'SLES-51897_73E68475.ini'
        game.write_text(game.read_text() + '\n[EmuCore]\nEnableCheats = true\n')
        server.apply_remaster(self.ps2)
        self.assertIn('EnableCheats', game.read_text())
        self.version('false')
        self.assertFalse(game.exists())
        self.version('true')
        self.assertIn('EnableCheats', game.read_text())

    def test_the_players_own_patches_are_left_alone(self):
        own = self.data / 'patches/SLUS-20826_C71A6146.pnach'
        own.parent.mkdir(parents=True)
        own.write_text('[My cheat]\npatch=1,EE,00300000,word,1\n')
        server.apply_remaster(self.ps2)
        self.assertIn('My cheat', own.read_text())
        self.assertIsNone(self.value('SLUS-20826_C71A6146', 'AspectRatio'))

    def test_without_the_bundled_patches(self):
        (HOME / 'Emulators/pcsx2/usr/bin/resources/patches.zip').unlink()
        server.apply_remaster(self.ps2)
        self.assertEqual(self.value('SLES-51897_73E68475', 'upscale_multiplier'), '4')
        self.assertIsNone(self.value('SLES-51897_73E68475', 'AspectRatio'))

    def test_playstation_profile(self):
        target = HOME / 'ps1'
        server.switch_remaster(HOME / 'ps1-store', target, {'SCES-03008': 'a = 1\n'}, True)
        self.assertEqual((target / 'SCES-03008.ini').read_text(), 'a = 1\n')
        server.switch_remaster(HOME / 'ps1-store', target, {'SCES-03008': 'a = 2\n'}, True)
        self.assertEqual((target / 'SCES-03008.ini').read_text(), 'a = 2\n')

    def test_the_game_opens_on_the_dedicated_card(self):
        for cards, given in (((RTX,), '10de:1f11'), ((), None)):
            self.cards(*cards)
            runner = server.Runner()
            with mock.patch.object(server.subprocess, 'Popen') as popen, mock.patch.object(runner, 'watch'), \
                    mock.patch.dict(os.environ):
                os.environ.pop('MESA_VK_DEVICE_SELECT', None)
                (HOME / 'Emulators/dolphin').mkdir(parents=True, exist_ok=True)
                runner.launch(server.LIBRARY.find('gc-GZ2P01'))
            self.assertEqual(popen.call_args.kwargs['env'].get('MESA_VK_DEVICE_SELECT'), given)


def tearDownModule():
    server.shutil.rmtree(HOME, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
