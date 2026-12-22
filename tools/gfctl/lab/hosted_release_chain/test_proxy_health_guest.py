"""Pure tests for the disposable readiness witness. No server, config, or POST."""
import unittest

from proxy_health_guest import health_sample, stable_health

OK = (200, b'{"status":"ok","canConnect":true}')
FAULT = (503, b'fault')
BAD_DB = (200, b'{"status":"ok","canConnect":false}')


class Clock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def delay(self, seconds):
        self.t += seconds


class HealthWitness(unittest.TestCase):
    def poll(self, sequence, expected, window=2.0):
        time = Clock()
        seen = []
        values = iter(sequence)

        def sample(timeout):
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, 2.0)
            seen.append(time.t)
            res = next(values)
            if isinstance(res, Exception):
                raise res
            return res

        result = stable_health(sample, expected, window=window, now=time.now, delay=time.delay)
        return result, seen, time.t

    def test_initial_status_is_not_reinterpreted_as_fault_injection(self):
        self.assertEqual(health_sample(lambda: FAULT), (503, False))
        self.assertEqual(health_sample(lambda: (200, b'{"status":"ok","canConnect":1}')), (200, False))
        self.assertEqual(health_sample(lambda: (200, OK[1] + b" " * 8192)), (200, False))

    def test_fault_requires_four_consecutive_503s(self):
        result, seen, _ = self.poll([FAULT, OK, FAULT, FAULT, FAULT, FAULT], 503)
        self.assertEqual(result, (True, 503))
        self.assertEqual(seen, [0, .25, .50, .75, 1, 1.25])

    def test_reload_never_accepts_first_200_then_a_503(self):
        result, seen, ended = self.poll([OK, FAULT, OK, OK, OK, OK], 200)
        self.assertEqual(result, (True, 200))
        self.assertEqual(seen, [0, .25, .50, .75, 1, 1.25])
        self.assertEqual(ended, 1.25)

    def test_bad_db_or_transport_resets_and_timeout_is_hard(self):
        result, seen, ended = self.poll([OK, OK, BAD_DB, TimeoutError(), OK, OK, OK], 200, 1.75)
        self.assertEqual(result, (False, 200))
        self.assertEqual(len(seen), 7)
        self.assertEqual(ended, 1.75)

    def test_health_does_not_pass_if_last_sample_exceeds_deadline(self):
        time = Clock()
        count = 0

        def sample(timeout):
            nonlocal count
            count += 1
            if count == 4:
                time.delay(timeout)
            return OK

        self.assertEqual(stable_health(sample, 200, window=1., now=time.now, delay=time.delay), (False, 200))

    def test_other_statuses_cannot_be_requested(self):
        with self.assertRaises(ValueError):
            stable_health(lambda _: self.fail("unexpected call"), 204)


if __name__ == "__main__":
    unittest.main()
