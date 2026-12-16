# Bob build tool
# Copyright (C) 2025  Jan Klötzke
#
# SPDX-License-Identifier: GPL-3.0-or-later

from unittest import TestCase
from unittest.mock import Mock, patch
from collections import namedtuple
import asyncio
import datetime
import os
import tempfile
import subprocess

from bob.audit import Artifact
from bob.errors import ParseError
from bob.scm import auditFromData

Uname = namedtuple('Uname', ['system', 'node', 'release', 'version', 'machine',
                             'processor'])

def fixedUname():
    return Uname('Linux', 'Bob', '0.8.15', 'stable', 'x86_64', '')

fixedTime = datetime.datetime(2025, 3, 21, 8, 0)

class TestArtifact(TestCase):

    @patch('platform.uname', fixedUname)
    @patch.object(Artifact, '_Artifact__getOsRelease', return_value="asdf")
    def testStableArtifactId(self, a):
        a = Artifact(fixedTime)
        self.assertEqual(a.getId(), b'W\x1fr\xc6\xc63\xca\x133e\xb9\xc5V\xc9\x81\xad\xb9\xb1\xc0\xa0')

        a = Artifact(fixedTime)
        a.addDefine("A", "B")
        a.addArg(b'\x11' * 20)
        self.assertEqual(a.getId(), b'\x03\x14\x19\x93%4-?\x9b\x10\xf9\xcco\x1b\xb3KP\xfa\x03\x11')

        a = Artifact(fixedTime)
        a.addTool("bob", b'\x12' * 20)
        self.assertEqual(a.getId(), b'F\n\xe9?\xf6HX\x01\xe1"\xdbM\xae\x8e\x81(\xe9:S\xba')

        a = Artifact(fixedTime)
        a.setSandbox(b'\x13' * 20)
        self.assertEqual(a.getId(), b'\xd5\xd1d\x1c\x1d\x81\x06\xa1\xcf\xf4\x10\x1c\xce\xec\xdae)Pr\x96')

    def testPatchAuditIncludesPatches(self):
        with tempfile.TemporaryDirectory() as workspace:
            with open(os.path.join(workspace, 'archive'), 'w') as f:
                f.write('patched source')
            artifact = Artifact(fixedTime)
            asyncio.run(artifact.addScm('url', workspace, 'archive', {
                'url': 'file:///tmp/archive',
                'patches': [{'path': 'fix.patch', 'strip': 1,
                             'digestSHA1': '0' * 40, 'data': 'cGF0Y2g='}],
            }))
            scm = artifact.dump()['scms'][0]
            self.assertEqual(scm['patches'][0]['path'], 'fix.patch')
            self.assertEqual(scm['patches'][0]['data'], 'cGF0Y2g=')

    def testPatchedGitAuditRoundTrip(self):
        with tempfile.TemporaryDirectory() as workspace:
            def git(*args):
                subprocess.run(['git', *args], cwd=workspace, check=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            git('init')
            git('config', 'user.name', 'Test')
            git('config', 'user.email', 'test@example.invalid')
            with open(os.path.join(workspace, 'message'), 'w') as f:
                f.write('base\n')
            git('add', 'message')
            git('commit', '-m', 'base')
            with open(os.path.join(workspace, 'message'), 'w') as f:
                f.write('patched\n')
            artifact = Artifact(fixedTime)
            asyncio.run(artifact.addScm('git', workspace, '.', {
                'patches': [{
                    'path': 'fix.patch', 'strip': 1, 'digestSHA1': '0' * 40,
                    'data': 'cGF0Y2g='}],
            }))
            data = artifact.dump()
            self.assertEqual(Artifact.fromData(data).dump(), data)
            scm = data['scms'][0]
            self.assertEqual(scm['patches'][0]['path'], 'fix.patch')
            auditFromData(scm) # patches pass the schema
            with self.assertRaises(ParseError):
                auditFromData({**scm, 'patches': [{'path': 'fix.patch', 'strip': 1,
                                                   'digestSHA1': '0' * 40}]})
            legacy = {k: v for k, v in scm.items() if k != 'patches'}
            self.assertEqual(auditFromData(legacy).dump(), legacy)

    def testModifiedIsRecorded(self):
        """The concluded modification state is recorded next to the raw state"""
        with tempfile.TemporaryDirectory() as workspace:
            def git(*args):
                subprocess.run(['git', *args], cwd=workspace, check=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            def audit(extra={}):
                artifact = Artifact(fixedTime)
                asyncio.run(artifact.addScm('git', workspace, '.', extra))
                scm = artifact.dump()['scms'][0]
                auditFromData(scm)
                return (scm['dirty'], scm['modified'])
            def write(name, content):
                with open(os.path.join(workspace, name), 'w') as f:
                    f.write(content)
            git('init')
            git('config', 'user.name', 'Test')
            git('config', 'user.email', 'test@example.invalid')
            write('message', 'base\n')
            git('add', 'message')
            git('commit', '-m', 'base')
            self.assertEqual(audit(), (False, False))

            # Untracked files are modifications but not dirty
            write('new', 'new\n')
            self.assertEqual(audit(), (False, True))
            os.unlink(os.path.join(workspace, 'new'))

            write('message', 'patched\n')
            self.assertEqual(audit(), (True, True))
            # Declared patches without recorded state are not trusted
            self.assertEqual(audit({'patches': [{'path': 'fix.patch', 'strip': 1,
                'digestSHA1': '0' * 40, 'data': 'cGF0Y2g='}]}), (True, True))
            git('add', 'message')
            self.assertEqual(audit(), (True, True))

            # Loading keeps the field
            artifact = Artifact(fixedTime)
            asyncio.run(artifact.addScm('git', workspace, '.', {}))
            scm = artifact.dump()['scms'][0]
            self.assertEqual(auditFromData(scm).dump(), scm)
            with self.assertRaises(ParseError):
                auditFromData({**scm, 'modified': 'no'})

    def testModifiedSvnSchema(self):
        """The svn audit schema accepts the concluded modification state"""
        scm = {'type': 'svn', 'dir': 'src', 'url': 'file:///repo', 'revision': 1,
               'dirty': True, 'repository': {'root': 'file:///repo', 'uuid': 'x'}}
        auditFromData(scm)
        auditFromData({**scm, 'modified': False})
        with self.assertRaises(ParseError):
            auditFromData({**scm, 'modified': 'no'})
