import tempfile
import unittest
from unittest import mock

from src import herdr


class LateWorkerTest(unittest.TestCase):
    """A worker whose lock was taken over must not touch the newer lock or cache."""

    def run_worker(self, owned, failing):
        client = mock.Mock()
        client.get_machine_data.return_value = ({}, [], [])
        if failing:
            client.get_machine_data.side_effect = RuntimeError("timeout")
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(herdr.acquire_lock("m", cache_dir=d))
            token = herdr.read_lock_token("m", cache_dir=d)
            if not owned:
                # Delayed start: the lock expired and another worker re-acquired it.
                with open(herdr.get_machine_lock_path("m", cache_dir=d), "w") as f:
                    f.write("9999999999.0")
            with mock.patch.object(herdr, "write_cache_atomic") as write:
                herdr.refresh_machine_cache(client, "m", cache_dir=d, token=token)
            return write.call_count, herdr.read_lock_token("m", cache_dir=d)

    def test_superseded_worker_neither_writes_nor_releases(self):
        for failing in (False, True):
            self.assertEqual(self.run_worker(False, failing), (0, "9999999999.0"))

    def test_owner_writes_and_releases(self):
        for failing in (False, True):
            self.assertEqual(self.run_worker(True, failing), (1, None))


if __name__ == "__main__":
    unittest.main()
