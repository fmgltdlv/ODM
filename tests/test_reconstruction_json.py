import json
import os
import shutil
import tempfile
import unittest

from opendm import camera, gsd, reconstruction_json


class TestReconstructionJson(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, 'reconstruction.json')
        with open('tests/assets/reconstruction.json') as f:
            content = json.load(f)
        content[0]['points'] = {str(i): {'color': [0, 0, 0], 'coordinates': [i % 4, i // 4, -50]}
                                for i in range(16)}
        content[0]['shots'] = {'a.jpg': {'camera': list(content[0]['cameras'])[0],
                                         'rotation': [3.14159, 0, 0], 'translation': [0, 0, 50]}}
        with open(self.path, 'w') as f:
            json.dump(content, f)
        reconstruction_json.clear()

    def tearDown(self):
        reconstruction_json.clear()
        shutil.rmtree(self.dir)

    def test_keep(self):
        first = reconstruction_json.load(self.path)
        self.assertIsNot(reconstruction_json.load(self.path, keep=True), first)
        kept = reconstruction_json.load(self.path)
        self.assertEqual(kept, first)
        self.assertIs(reconstruction_json.load(self.path), kept)

        # The same file somewhere else
        moved = os.path.join(self.dir, 'moved.json')
        shutil.move(self.path, moved)
        self.assertIs(reconstruction_json.load(moved), kept)

        reconstruction_json.clear()
        self.assertIsNot(reconstruction_json.load(moved), kept)

    def test_changed_file(self):
        reconstruction_json.load(self.path, keep=True)
        with open(self.path, 'w') as f:
            f.write('[{"cameras": {}}]')
        self.assertEqual(reconstruction_json.load(self.path), [{'cameras': {}}])

    def test_readers_leave_the_content_alone(self):
        kept = reconstruction_json.load(self.path, keep=True)
        before = json.dumps(kept)
        camera.get_cameras_from_opensfm(self.path)
        value = gsd.opensfm_reconstruction_average_gsd(self.path, use_all_shots=True)
        self.assertGreater(value, 0)
        self.assertEqual(gsd.opensfm_reconstruction_average_gsd(self.path, use_all_shots=True), value)
        self.assertEqual(json.dumps(kept), before)


if __name__ == '__main__':
    unittest.main()
