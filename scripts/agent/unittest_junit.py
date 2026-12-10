"""Write a JUnit report for a standard-library unittest discovery run."""

import os
from pathlib import Path
import re
import time
import unittest
import xml.etree.ElementTree as ET


INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


class JUnitResult(unittest.TextTestResult):
    def __init__(self, stream, descriptions, verbosity):
        super().__init__(stream, descriptions, verbosity)
        self.cases = {}

    def case(self, test):
        if test not in self.cases:
            owner, _, name = test.id().rpartition(".")
            self.cases[test] = ET.Element("testcase", classname=owner, name=name or owner)
        return self.cases[test]

    def startTest(self, test):
        super().startTest(test)
        self.case(test)
        self.started = time.monotonic()

    def stopTest(self, test):
        self.case(test).set("time", f"{time.monotonic() - self.started:.3f}")
        super().stopTest(test)

    def addError(self, test, err):
        super().addError(test, err)
        ET.SubElement(self.case(test), "error").text = self._exc_info_to_string(err, test)

    def addFailure(self, test, err):
        super().addFailure(test, err)
        ET.SubElement(self.case(test), "failure").text = self._exc_info_to_string(err, test)

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        ET.SubElement(self.case(test), "skipped").text = reason

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        ET.SubElement(self.case(test), "skipped").text = "Expected failure"

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        ET.SubElement(self.case(test), "failure").text = "Unexpected success"

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err:
            kind = "failure" if issubclass(err[0], test.failureException) else "error"
            ET.SubElement(self.case(test), kind, message=subtest.id()).text = self._exc_info_to_string(err, test)


def run(report: Path, directory: str):
    loader = unittest.TestLoader()
    tests = loader.discover(directory)
    expected = tests.countTestCases()
    start = time.monotonic()
    result = unittest.TextTestRunner(verbosity=2, resultclass=JUnitResult).run(tests)
    suite = ET.Element("testsuite", name=directory, tests=str(len(result.cases)),
                       time=f"{time.monotonic() - start:.3f}")
    suite.extend(result.cases.values())
    temporary = report.with_suffix(".tmp")
    temporary.write_text(INVALID_XML.sub("", ET.tostring(suite, encoding="unicode")), encoding="utf-8")
    os.replace(temporary, report)
    if result.testsRun != expected and result.wasSuccessful():
        return 3
    return 0 if result.wasSuccessful() and result.testsRun > 0 else 1
