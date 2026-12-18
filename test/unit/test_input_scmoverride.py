# Bob build tool
# Copyright (C) 2016  Jan Klötzke
#
# SPDX-License-Identifier: GPL-3.0-or-later

from unittest import TestCase
import json
import os
import yaml

from bob.errors import ParseError
from bob.scm import ScmOverride
from bob.stringparser import Env, IfExpression

# The config directory is always absolute in the native format. See
# RecipeSet.__parseUserConfig().
CONFIG_DIR = os.path.abspath("/config/dir")

class TestScmOverride(TestCase):

    def setUp(self):
        self.scm = {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "develop"
        }

    def testDel(self):
        """Test to delete a key"""
        o = ScmOverride({ 'del' : [ 'branch' ] })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
        })

        o = ScmOverride({ 'del' : [ "${DEL}" ] })
        e = Env({"DEL" : "branch"})
        match, scm = o.mangle(self.scm, e)
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
        })
    def testAdd(self):
        """Test to add a new key"""
        o = ScmOverride({ 'set' : { 'commit' : '1234' } })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "develop",
            'commit' : "1234"
        }
        )
        o = ScmOverride({ 'set' : { 'commit' : "${COMMIT}" } })
        e = Env({"COMMIT" : "4321"})
        match, scm = o.mangle(self.scm, e)
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "develop",
            'commit' : "4321"
        })
    def testOverwrite(self):
        """Test to overwrite existing key"""
        o = ScmOverride({ 'set' : { 'branch' : "master" } })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "master"
        })

        # test substitution
        o = ScmOverride({'set' : { 'branch' : "${BRANCH}" } })
        e = Env({"BRANCH" : "master"})
        match, scm = o.mangle(self.scm, e)
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "master"
        })

    def testReplace(self):
        """Test replacement via regex"""
        o = ScmOverride({
            'replace' : {
                'url' : {
                    'pattern'     : "@.*:",
                    'replacement' : "@acme.test:"
                }
            }
        })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@acme.test:foo/bar.git",
            'branch' : "develop"
        })

        # no string substitution without substituteReplace
        o = ScmOverride({
            'replace' : {
                'url' : {
                    'pattern'     : "^git@([^:]+):",
                    'replacement' : "https://\\1/${PREFIX}/"
                }
            }
        })
        match, scm = o.mangle(self.scm, Env({"PREFIX" : "mirror"}))
        self.assertTrue(match)
        self.assertEqual(scm['url'], "https://git.com/${PREFIX}/foo/bar.git")

        # regex anchor works verbatim by default
        o = ScmOverride({
            'replace' : {
                'url' : {
                    'pattern'     : "\\.git$",
                    'replacement' : ".hg"
                }
            }
        })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm['url'], "git@git.com:foo/bar.hg")

    def testReplaceSubstitute(self):
        """Test string substitution with substituteReplace enabled"""
        o = ScmOverride({
            'replace' : {
                'url' : {
                    'pattern'     : "@${OLD}:",
                    'substituteReplace' : True,
                    'replacement' : "@${NEW}:"
                }
            }
        })
        e = Env({"OLD" : "git.com", "NEW" : "acme.test"})
        match, scm = o.mangle(self.scm, e)
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@acme.test:foo/bar.git",
            'branch' : "develop"
        })

        # literal '$' and '\' must be escaped in the pattern
        o = ScmOverride({
            'replace' : {
                'url' : {
                    'pattern'     : "^git@([^:]+):(.*)\\\\.git\\$",
                    'substituteReplace' : True,
                    'replacement' : "https://\\\\1/${PREFIX}/\\\\2.${EXT}"
                }
            }
        })
        match, scm = o.mangle(self.scm, Env({"PREFIX" : "mirror", "EXT" : "hg"}))
        self.assertEqual(scm['url'], "https://git.com/mirror/foo/bar.hg")

    def testReplaceInvalid(self):
        """Test that invalid regexes are handled gracefully"""
        with self.assertRaises(ParseError):
            o = ScmOverride({
                'replace' : {
                    'url' : {
                        'pattern'     : "*",
                        'replacement' : "foo"
                    }
                }
            })
            o.mangle(self.scm, Env())

    def testMatch(self):
        """Test matching (multiple) keys"""

        # match single key
        o = ScmOverride({
            'match' : { 'branch' : "develop" },
            'set' : { 'branch' : "master" }
        })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "master"
        })

        # mismatch single key
        o = ScmOverride({
            'match' : { 'branch' : "upstream" },
            'set' : { 'branch' : "master" }
        })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "develop"
        })

        # match multiple keys
        o = ScmOverride({
            'match' : {
                'branch' : "develop",
                'url' : "git@git.com:foo/bar.git",
            },
            'set' : { 'branch' : "master" }
        })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "master"
        })

        # mismatch one out of two keys
        o = ScmOverride({
            'match' : {
                'branch' : "develop",
                'url' : "asdfadgag",
            },
            'set' : { 'branch' : "master" }
        })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "develop"
        })

        # test substitution
        o = ScmOverride({'match' : {
                'url' : "git@${SERVER}:foo/${NAME}.git",
            },
            'set' : { 'branch' : "master" }
        })
        e = Env({"SERVER" : "git.com", "NAME" : "bar"})
        match, scm = o.mangle(self.scm, e)
        self.assertEqual(match, True)
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "master"
        })


    def testMatchGlob(self):
        """Test that matching uses globbing"""
        o = ScmOverride({
            'match' : { 'url' : "*git.com*" },
            'set' : { 'url' : "mirror" }
        })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "mirror",
            'branch' : "develop"
        })

    def testDump(self):
        """Test that a scmOverride correctly converts back to yaml"""
        spec = {
            'match' : { 'url' : "*git.com*" },
            'set' : { 'url' : "mirror", "branch" : "feature" },
            'del' : [ 'tag', 'commit' ],
            'replace' : {
                "url" : {
                    "pattern" : "pattern",
                    "replacement" : "replacement",
                }
            }
        }

        o = ScmOverride(spec)
        self.assertEqual(spec, yaml.load(str(o), Loader=yaml.Loader))

    def testHashableNestedValue(self):
        """A scmOverride with a nested dict value (e.g. url SCM headers) must
        still be hashable. The builder collects active overrides in a set()."""
        o = ScmOverride({
            'match' : { 'url' : "https://gitea.example.com/*" },
            'set' : { 'headers' : { 'Authorization' : "token 1234" } },
        })
        # Must not raise "unhashable type: 'dict'".
        self.assertIn(o, { o })

        # Equal overrides hash equally, unequal ones stay distinct.
        same = ScmOverride({
            'match' : { 'url' : "https://gitea.example.com/*" },
            'set' : { 'headers' : { 'Authorization' : "token 1234" } },
        })
        other = ScmOverride({
            'match' : { 'url' : "https://gitea.example.com/*" },
            'set' : { 'headers' : { 'Authorization' : "token 4321" } },
        })
        self.assertEqual(hash(o), hash(same))
        self.assertEqual(len({ o, same, other }), 2)

    def testSetPatches(self):
        """Patch file names are substituted. The strip level is kept."""
        o = ScmOverride({ 'set' : { 'patches' : [
            "${P}/a.patch",
            { 'file' : "${P}/b.patch", 'strip' : 0 },
            { 'series' : "${P}/series" },
        ] } })
        match, scm = o.mangle(self.scm, Env({"P" : "fixes"}))
        self.assertEqual(scm['patches'], [
            "fixes/a.patch",
            { 'file' : "fixes/b.patch", 'strip' : 0 },
            { 'series' : "fixes/series" },
        ])

    def testSetPatchesRelativeToConfig(self):
        """Relative patches of user configs are made absolute after substitution"""
        o = ScmOverride({ 'set' : { 'patches' : [ "${P}/a.patch" ] },
                          ScmOverride.PATCH_DIR : CONFIG_DIR })
        match, scm = o.mangle(self.scm, Env({"P" : "fixes"}))
        self.assertEqual(scm['patches'], [ os.path.join(CONFIG_DIR, "fixes/a.patch") ])
        absDir = os.path.abspath("/abs")
        match, scm = o.mangle(self.scm, Env({"P" : absDir}))
        self.assertEqual(scm['patches'], [ absDir + "/a.patch" ])

        # The directory is part of the identity of the override
        other = ScmOverride({ 'set' : { 'patches' : [ "${P}/a.patch" ] },
                              ScmOverride.PATCH_DIR : "/other/dir" })
        self.assertNotEqual(o, other)
        restored = ScmOverride.__new__(ScmOverride)
        restored.__setstate__(o.__getstate__())
        self.assertEqual(o, restored)

    def testPatchConditions(self):
        """Conditions of patches are evaluated for set and append"""
        patches = [
            { 'file' : "${P}/a.patch", 'if' : "${ENABLE}" },
            { 'file' : "b.patch", 'strip' : 0, 'if' : IfExpression('"${ENABLE}" != "1"') },
            { 'series' : "series" },
        ]
        for action in ("set", "append"):
            with self.subTest(action=action):
                o = ScmOverride({ action : { 'patches' : patches } })
                match, scm = o.mangle(self.scm, Env({"P" : "fixes", "ENABLE" : "1"}))
                self.assertTrue(match)
                self.assertEqual(scm['patches'], [
                    { 'file' : "fixes/a.patch" },
                    { 'series' : "series" },
                ])

                # The conditions are kept for other environments
                match, scm = o.mangle(self.scm, Env({"P" : "fixes", "ENABLE" : "0"}))
                self.assertEqual(scm['patches'], [
                    { 'file' : "b.patch", 'strip' : 0 },
                    { 'series' : "series" },
                ])

    def testPatchConditionsState(self):
        """Overrides with patch conditions are hashable and serializable"""
        def make(expr):
            return ScmOverride({ 'append' : { 'patches' : [
                { 'file' : "a.patch", 'if' : IfExpression(expr) },
                { 'file' : "b.patch", 'if' : "${ENABLE}" },
            ] } })
        o = make('"${ENABLE}" == "1"')
        same = make('"${ENABLE}" == "1"')
        other = make('"${ENABLE}" != "1"')
        self.assertEqual(hash(o), hash(same))
        self.assertEqual(len({ o, same, other }), 2)

        # The state is persisted as JSON, e.g. for Jenkins
        restored = ScmOverride.__new__(ScmOverride)
        restored.__setstate__(json.loads(json.dumps(o.__getstate__())))
        self.assertEqual(o, restored)
        self.assertEqual(hash(o), hash(restored))
        self.assertNotEqual(other, restored)
        match, scm = restored.mangle(self.scm, Env({"ENABLE" : "1"}))
        self.assertEqual(scm['patches'], [ { 'file' : "a.patch" }, { 'file' : "b.patch" } ])

        # Expressions are shown with their tag
        self.assertEqual(yaml.safe_load(str(o).replace("!expr", "")),
            { 'append' : { 'patches' : [
                { 'file' : "a.patch", 'if' : '("${ENABLE}") == ("1")' },
                { 'file' : "b.patch", 'if' : "${ENABLE}" },
            ] } })
        self.assertIn("!expr", str(o))

    def testExpressionsInStateAnywhere(self):
        """Expressions in all verbatim values survive a JSON round trip.

        Dictionaries that look like an encoded expression must not be
        confused with one.
        """
        o = ScmOverride({
            'match' : { 'if' : IfExpression('"${A}" == "1"') },
            'set' : {
                'headers' : {
                    '!expr' : "literal",
                    '!!bang' : [ IfExpression('"b" < "c"') ],
                    'nested' : { '!expr' : IfExpression('"d" == "e"') },
                },
            },
            'append' : { 'submodules' : [ { '!expr' : "x" } ] },
        })
        restored = ScmOverride.__new__(ScmOverride)
        restored.__setstate__(json.loads(json.dumps(o.__getstate__())))
        self.assertEqual(o, restored)
        self.assertEqual(hash(o), hash(restored))
        self.assertEqual(str(o), str(restored))

    def testDisabledPatchesAreNotSubstituted(self):
        """Disabled patches are neither substituted nor made absolute"""
        o = ScmOverride({ 'append' : { 'patches' : [
                            { 'file' : "${UNDEFINED}/a.patch", 'if' : "false" },
                            "b.patch",
                          ] },
                          ScmOverride.PATCH_DIR : CONFIG_DIR })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm['patches'], [ os.path.join(CONFIG_DIR, "b.patch") ])

    def testInvalidPatches(self):
        """Malformed patches of overrides are rejected"""
        for action in ("set", "append"):
            for patches in ("fix.patch", [ 1 ], [ { 'strip' : 1 } ],
                            [ { 'file' : "a.patch", 'unknown' : 1 } ],
                            [ { 'file' : "a.patch", 'if' : 1 } ]):
                with self.subTest(action=action, patches=patches):
                    o = ScmOverride({ action : { 'patches' : patches } })
                    with self.assertRaisesRegex(ParseError, "scmOverrides::"+action):
                        o.mangle(self.scm, Env())

    def testAppend(self):
        """Append to an existing list"""
        self.scm['submodules'] = [ "a" ]
        self.scm['patches'] = [ "recipe.patch" ]
        o = ScmOverride({ 'append' : {
            'submodules' : [ "b", "c" ],
            'patches' : [ "${P}.patch", { 'series' : "series" } ],
        } })
        match, scm = o.mangle(self.scm, Env({"P" : "fix"}))
        self.assertTrue(match)
        self.assertEqual(scm['submodules'], [ "a", "b", "c" ])
        self.assertEqual(scm['patches'],
                         [ "recipe.patch", "fix.patch", { 'series' : "series" } ])
        # The original is not modified
        self.assertEqual(self.scm['submodules'], [ "a" ])
        self.assertEqual(self.scm['patches'], [ "recipe.patch" ])

    def testAppendCreatesMissingList(self):
        o = ScmOverride({ 'append' : { 'patches' : [ "fix.patch" ] } })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm['patches'], [ "fix.patch" ])

    def testAppendRejectsOtherTypes(self):
        self.scm['submodules'] = True
        o = ScmOverride({ 'append' : { 'submodules' : [ "b" ] } })
        with self.assertRaises(ParseError):
            o.mangle(self.scm, Env())
        o = ScmOverride({ 'append' : { 'branch' : [ "b" ] } })
        with self.assertRaises(ParseError):
            o.mangle(self.scm, Env())

    def testAppendAfterSet(self):
        """Actions are applied in the order del, set, replace, append"""
        self.scm['patches'] = [ "recipe.patch" ]
        o = ScmOverride({
            'set' : { 'patches' : [ "set.patch" ] },
            'append' : { 'patches' : [ "append.patch" ] },
        })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm['patches'], [ "set.patch", "append.patch" ])

        o = ScmOverride({
            'del' : [ "patches" ],
            'append' : { 'patches' : [ "append.patch" ] },
        })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm['patches'], [ "append.patch" ])

    def testAppendStacked(self):
        """Multiple matching overrides append in turn"""
        scm = self.scm
        for name in ("first.patch", "second.patch"):
            o = ScmOverride({ 'append' : { 'patches' : [ name ] } })
            match, scm = o.mangle(scm, Env())
        self.assertEqual(scm['patches'], [ "first.patch", "second.patch" ])

    def testAppendPatchesRelativeToConfig(self):
        self.scm['patches'] = [ "recipe.patch" ]
        o = ScmOverride({ 'append' : { 'patches' : [ "${P}/a.patch" ] },
                          ScmOverride.PATCH_DIR : CONFIG_DIR })
        match, scm = o.mangle(self.scm, Env({"P" : "fixes"}))
        self.assertEqual(scm['patches'], [ "recipe.patch", os.path.join(CONFIG_DIR, "fixes/a.patch") ])

        restored = ScmOverride.__new__(ScmOverride)
        restored.__setstate__(o.__getstate__())
        self.assertEqual(o, restored)
        self.assertEqual(hash(o), hash(restored))
        other = ScmOverride({ 'append' : { 'patches' : [ "${P}/b.patch" ] },
                              ScmOverride.PATCH_DIR : CONFIG_DIR })
        self.assertNotEqual(o, other)
        self.assertIn("append", str(o))

    def testMangleNestedValue(self):
        """A nested dict value is injected verbatim into the matched SCM."""
        o = ScmOverride({
            'match' : { 'scm' : "url" },
            'set' : { 'headers' : { 'Authorization' : "token 1234" } },
        })
        scm = { 'scm' : "url", 'url' : "https://gitea.example.com/x.tar" }
        match, mangled = o.mangle(scm, Env())
        self.assertTrue(match)
        self.assertEqual(mangled['headers'], { 'Authorization' : "token 1234" })
