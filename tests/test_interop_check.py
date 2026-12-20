import subprocess
import sys
import unittest


class ProcessCheck(unittest.TestCase):
    def run_check(self, *args):
        return subprocess.run([sys.executable, '-B', '-m', 'handoff.interop_check', *args],
                              capture_output=True, text=True, timeout=30)

    def test_two_process_success(self):
        result = self.run_check('--mode', 'offline')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('OFFLINE HTTP TEST DOUBLE (not Meko)', result.stdout)
        self.assertIn('Recovered reason:', result.stdout)
        self.assertIn('Actual output:', result.stdout)
        self.assertIn('Assertion: PASS', result.stdout)

    def test_bad_reason_fails(self):
        result = self.run_check('--mode', 'offline', '--bad-reason')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('Assertion: PASS', result.stdout)


if __name__ == '__main__':
    unittest.main()
