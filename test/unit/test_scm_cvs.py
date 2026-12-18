# Bob build tool
# Copyright (C) 2019 Jan Klötzke
#
# SPDX-License-Identifier: GPL-3.0-or-later

from unittest import TestCase, skipIf

import os
import subprocess
import sys
import tempfile

from bob.scm import CvsScm, ScmTaint
from bob.utils import emptyDirectory

@skipIf(sys.platform == "win32", "Requires POSIX platform")
class TestCvsScmStatus(TestCase):

    @classmethod
    def setUpClass(cls):
        cls.__cvsroot = tempfile.TemporaryDirectory()
        cls.cvsroot = cls.__cvsroot.name

        with tempfile.TemporaryDirectory() as tmp:
            # create template that is imported into svn repo
            with open(os.path.join(tmp, "test.txt"), "w") as f:
                f.write("dummy")
            # setup repo
            subprocess.check_call(['cvs', '-q', '-d', cls.cvsroot, 'init'], cwd=tempfile.gettempdir())
            # import some files
            subprocess.check_call(['cvs', '-q', '-d', cls.cvsroot, 'import', '-m',
                "Initial Import", 'testmod', 'bob', 'start'], cwd=tmp)

    @classmethod
    def tearDownClass(cls):
        cls.__cvsroot.cleanup()

    def setUp(self):
        self.__repodir = tempfile.TemporaryDirectory()
        self.repodir = self.__repodir.name

        # clone the repo
        subprocess.check_call(['cvs', '-q', '-d', self.cvsroot, 'co', '-d',
            self.repodir, 'testmod'], cwd=tempfile.gettempdir())

    def tearDown(self):
        self.__repodir.cleanup()

    def statusCvsScm(self, spec = {}):
        s = { 'scm' : "cvs", 'cvsroot' : self.cvsroot, 'module' : "testmod",
            'recipe' : "foo.yaml#0", '__source' : "Recipe foo" }
        s.update(spec)
        return CvsScm(s).status(self.repodir)

    def testClean(self):
        s = self.statusCvsScm()
        self.assertEqual(s.flags, set())
        self.assertTrue(s.clean)

    def testNonExisting(self):
        emptyDirectory(self.repodir)
        s = self.statusCvsScm()
        self.assertEqual(s.flags, {ScmTaint.error})
        self.assertTrue(s.error)

    def testOtherRoot(self):
        s = self.statusCvsScm({ 'cvsroot' : '/nonexisting' })
        self.assertEqual(s.flags, {ScmTaint.switched})
        self.assertTrue(s.dirty)

    def testOtherModule(self):
        s = self.statusCvsScm({ 'module' : 'nonexisting' })
        self.assertEqual(s.flags, {ScmTaint.switched})
        self.assertTrue(s.dirty)

    def testModified(self):
        with open(os.path.join(self.repodir, "test.txt"), "w") as f:
            f.write("test modified")
        s = self.statusCvsScm()
        self.assertEqual(s.flags, {ScmTaint.modified})
        self.assertTrue(s.dirty)

    def cvs(self, *args):
        subprocess.check_call(['cvs', '-Q', '-d', self.cvsroot] + list(args),
                              cwd=self.repodir)

    def testAdded(self):
        """Untracked files are file modifications. Adding them modifies the meta data too."""
        with open(os.path.join(self.repodir, "new.txt"), "w") as f:
            f.write("new")
        self.assertEqual(self.statusCvsScm().flags, {ScmTaint.modified})
        self.cvs('add', 'new.txt')
        s = self.statusCvsScm()
        self.assertEqual(s.flags, {ScmTaint.modified, ScmTaint.modified_meta})
        self.assertTrue(s.dirty)

    def testRemoved(self):
        """Missing files are reported as meta data modification, like remote changes"""
        os.unlink(os.path.join(self.repodir, "test.txt"))
        s = self.statusCvsScm()
        self.assertEqual(s.flags, {ScmTaint.modified_meta})
        self.assertTrue(s.dirty)
        self.cvs('remove', 'test.txt')
        self.assertEqual(self.statusCvsScm().flags,
                         {ScmTaint.modified, ScmTaint.modified_meta})
