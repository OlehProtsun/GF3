"""Include side-by-side operator safety contracts in the ordinary gfctl profile."""
from pathlib import Path
import subprocess
import sys
import unittest


class SideBySideOperator(unittest.TestCase):
    def test_operator_contracts_in_clean_interpreter(self):
        suite=Path(__file__).resolve().parents[2]/"gfctl-install"/"tests"/"test_operator_placement.py"
        proc=subprocess.run([sys.executable,"-I","-S","-B",str(suite)],capture_output=True,text=True,timeout=45)
        self.assertEqual(proc.returncode,0,proc.stderr)


if __name__=="__main__":unittest.main()
