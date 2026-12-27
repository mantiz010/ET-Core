import hashlib
import importlib.util
from pathlib import Path
import unittest
from test_ota_workflow import app

spec = importlib.util.spec_from_file_location('ota_package', Path(__file__).parents[1] / 'tools/ota_package.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class PackageTests(unittest.TestCase):
    def test_exact_artifact_binding(self):
        data = app()
        partitions = b'\xaa\x50' + b'\xff' * 3070
        result = module.build_manifest(data, partitions, 'reviewed-bench', 'hello-v2')
        self.assertEqual(result['partition_sha256'], hashlib.sha256(partitions).hexdigest())
        self.assertEqual(result['image_sha256'], hashlib.sha256(data).hexdigest())
        self.assertEqual(result['app_version'], '2.0')
        self.assertEqual(result['etcore_firmware'], 'hello-v2')

    def test_invalid_inputs_rejected(self):
        partitions = b'\xaa\x50' + b'\xff' * 3070
        for data, parts, board, version in [
            (b'bad', partitions, 'bench', 'v2'),
            (app(), partitions[:-1], 'bench', 'v2'),
            (app(), b'\xff' * 3072, 'bench', 'v2'),
            (app(), partitions, '', 'v2'),
            (app(), partitions, 'bench', 'bad\nversion'),
        ]:
            with self.assertRaises(ValueError):
                module.build_manifest(data, parts, board, version)

if __name__ == '__main__':
    unittest.main()
