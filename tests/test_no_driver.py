import os
import tempfile
import unittest
from unittest import mock

from opendm import context, system


@unittest.skipUnless(os.sys.platform.startswith('linux'), 'Linux only')
class TestNoDriver(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.stand_in = os.path.join(self.folder.name, 'install', 'lib', 'no_driver')
        system.no_driver_path.cache_clear()
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(system.no_driver_path.cache_clear)

    def path(self, **cdll):
        with mock.patch.object(context, 'superbuild_path', self.folder.name), \
                mock.patch('opendm.system.ctypes.CDLL', **cdll):
            return system.no_driver_path()

    def test_real_driver_is_kept(self):
        os.makedirs(self.stand_in)
        self.assertIsNone(self.path())

    def test_no_driver(self):
        os.makedirs(self.stand_in)
        self.assertEqual(self.path(side_effect=OSError), self.stand_in)

    def test_build_without_stand_in(self):
        self.assertIsNone(self.path(side_effect=OSError))


if __name__ == '__main__':
    unittest.main()
