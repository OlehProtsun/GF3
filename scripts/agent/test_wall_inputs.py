import unittest

from wall_inputs import docker_references, expected_dockerfile_refs, stock_inputs

class WallInputsTest(unittest.TestCase):
    def test_from_alias_is_not_counted_as_an_external_base(self):
        df="# syntax=docker/dockerfile:1\nFROM node:22-alpine AS first\nFROM first AS second\nFROM base:1\n"
        self.assertEqual(expected_dockerfile_refs(df),{"docker/dockerfile:1","node:22-alpine","base:1"})
        expected={"node:22-alpine":"a"*64}
        values=[{"uri":"pkg:docker/docker.io/library/node@22-alpine?platform=linux%2Famd64","digest":{"sha256":"a"*64}}]
        self.assertEqual(docker_references(values),expected)
        with self.assertRaises(ValueError):docker_references(values+values)
        with self.assertRaises(ValueError):expected_dockerfile_refs("FROM ${VAR}")

    def test_exact_stock_log_tuple(self):
        lines=["T ##[group]Run docker pull nginx:stable-alpine","T Digest: sha256:"+"a"*64,
               "T Status: Downloaded newer image for nginx:stable-alpine","T Digest: sha256:"+"b"*64,
               "T Status: Image is up to date for mirror.gcr.io/library/python:3.12-alpine","T ##[group]Run next"]
        good=stock_inputs("\n".join(lines))
        self.assertEqual(len(good),2)
        for missing in (0,1,2,3,4):
            with self.assertRaises(ValueError):stock_inputs("\n".join(lines[:missing]+lines[missing+1:]))
