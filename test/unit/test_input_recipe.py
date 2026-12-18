
from unittest import TestCase
from unittest.mock import MagicMock
import os

from bob.errors import ParseError
from bob.input import Recipe
from bob.languages import ScriptLanguage
from bob.stringparser import Env, IfExpression, DEFAULT_STRING_FUNS

class TestDependencies(TestCase):

    def cmpEntry(self, entry, name, env={}, fwd=False, use=["result", "deps"],
                 cond=None, checkoutDep=False):
        self.assertEqual(entry.recipe, name)
        self.assertEqual(entry.envOverride, env)
        self.assertEqual(entry.provideGlobal, fwd)
        self.assertEqual(entry.useEnv, "environment" in use)
        self.assertEqual(entry.useTools, "tools" in use)
        self.assertEqual(entry.useBuildResult, "result" in use)
        self.assertEqual(entry.useDeps, "deps" in use)
        self.assertEqual(entry.useSandbox, "sandbox" in use)
        self.assertEqual(entry.condition, cond)
        self.assertEqual(entry.checkoutDep, checkoutDep)

    def testSimpleList(self):
        deps = [ "a", "b" ]
        res = list(Recipe.Dependency.parseEntries(MagicMock(), deps))

        self.assertEqual(len(res), 2)
        self.cmpEntry(res[0], "a")
        self.cmpEntry(res[1], "b")

    def testMixedList(self):
        deps = [ "a", { "name" : "b", "environment" : { "foo" : ("bar", None) }} ]
        res = list(Recipe.Dependency.parseEntries(MagicMock(), deps))

        self.assertEqual(len(res), 2)
        self.cmpEntry(res[0], "a")
        self.cmpEntry(res[1], "b", env={"foo" : ("bar", None)})

    def testNestedList(self):
        deps = [
            "a",
            { "depends" : [
                "b",
                { "depends" : [ "c" ] }
            ]}
        ]
        res = list(Recipe.Dependency.parseEntries(MagicMock(), deps))

        self.assertEqual(len(res), 3)
        self.cmpEntry(res[0], "a")
        self.cmpEntry(res[1], "b")
        self.cmpEntry(res[2], "c")

    def testNestedEnv(self):
        deps = [
            "a",
            {
                "environment" : { "foo" : ("1", None), "bar" : ("2", None) },
                "depends" : [
                    "b",
                    {
                        "environment" : { "bar" : ("3", None), "baz" : ("4", None) },
                        "depends" : [ "c" ]
                    },
                    "d"
                ]
            },
            "e"
        ]
        res = list(Recipe.Dependency.parseEntries(MagicMock(), deps))

        self.assertEqual(len(res), 5)
        self.cmpEntry(res[0], "a")
        self.cmpEntry(res[1], "b", env={"foo" : ("1", None), "bar" : ("2", None)})
        self.cmpEntry(res[2], "c", env={"foo" : ("1", None), "bar" : ("3", None), "baz" : ("4", None)})
        self.cmpEntry(res[3], "d", env={"foo" : ("1", None), "bar" : ("2", None)})
        self.cmpEntry(res[4], "e")

    def testNestedIf(self):
        deps = [
            "a",
            {
                "if" : "cond1",
                "depends" : [
                    "b",
                    {
                        "if" : "cond2",
                        "depends" : [ "c" ]
                    },
                    "d"
                ]
            },
            "e"
        ]
        res = list(Recipe.Dependency.parseEntries(MagicMock(), deps))

        self.assertEqual(len(res), 5)
        self.cmpEntry(res[0], "a")
        self.cmpEntry(res[1], "b", cond=["cond1"])
        self.cmpEntry(res[2], "c", cond=["cond1","cond2"])
        self.cmpEntry(res[3], "d", cond=["cond1"])
        self.cmpEntry(res[4], "e")

    def testNestedUse(self):
        deps = [
            "a",
            {
                "use" : [],
                "depends" : [
                    "b",
                    {
                        "use" : ["tools"],
                        "depends" : [ "c" ]
                    },
                    "d"
                ]
            },
            "e"
        ]
        res = list(Recipe.Dependency.parseEntries(MagicMock(), deps))

        self.assertEqual(len(res), 5)
        self.cmpEntry(res[0], "a")
        self.cmpEntry(res[1], "b", use=[])
        self.cmpEntry(res[2], "c", use=["tools"])
        self.cmpEntry(res[3], "d", use=[])
        self.cmpEntry(res[4], "e")

    def testNestedFwd(self):
        deps = [
            "a",
            {
                "forward" : True,
                "depends" : [
                    "b",
                    {
                        "forward" : False,
                        "depends" : [ "c" ]
                    },
                    "d"
                ]
            },
            "e"
        ]
        res = list(Recipe.Dependency.parseEntries(MagicMock(), deps))

        self.assertEqual(len(res), 5)
        self.cmpEntry(res[0], "a")
        self.cmpEntry(res[1], "b", fwd=True)
        self.cmpEntry(res[2], "c",)
        self.cmpEntry(res[3], "d", fwd=True)
        self.cmpEntry(res[4], "e")

    def testNestedCheckoutDep(self):
        deps = [
            "a",
            {
                "checkoutDep" : True,
                "depends" : [
                    "b",
                    {
                        "checkoutDep" : False,
                        "depends" : [ "c" ]
                    },
                    "d"
                ]
            },
            "e",
            {
                "name" : "f",
                "checkoutDep" : True,
            }
        ]
        res = list(Recipe.Dependency.parseEntries(MagicMock(), deps))

        self.assertEqual(len(res), 6)
        self.cmpEntry(res[0], "a")
        self.cmpEntry(res[1], "b", checkoutDep=True)
        self.cmpEntry(res[2], "c")
        self.cmpEntry(res[3], "d", checkoutDep=True)
        self.cmpEntry(res[4], "e")
        self.cmpEntry(res[5], "f", checkoutDep=True)

    def testNameAndDepends(self):
        """A dependency must not use 'name' and 'depends' at the same time"""
        deps = [
            {
                "name" : "a",
                "depends" : [],
            }
        ]
        with self.assertRaises(ParseError):
            list(Recipe.Dependency.parseEntries(MagicMock(), deps))

    def testNeitherNameNorDepends(self):
        """A dependency must use 'name' or 'depends'"""
        deps = [
            {
                "if" : "a",
            }
        ]
        with self.assertRaises(ParseError):
            list(Recipe.Dependency.parseEntries(MagicMock(), deps))


class RecipeCommon:

    SCRIPT_LANGUAGE = ScriptLanguage.BASH

    def applyRecipeDefaults(self, recipe):
        r = recipe.copy()
        r.setdefault("checkoutUpdateIf", False)
        return r

    def parseAndPrepare(self, recipe, classes={}, name="foo", env={}, policies={}):

        cwd = os.getcwd()
        recipeSet = MagicMock()
        recipeSet.loadBinary = MagicMock()
        recipeSet.scriptLanguage = self.SCRIPT_LANGUAGE
        recipeSet.getPolicy = lambda x: policies.get(x)

        cc = { n : Recipe(recipeSet, self.applyRecipeDefaults(r), "", n+".yaml",
                          cwd, n, n, {}, False)
            for n, r in classes.items() }
        recipeSet.getClass = lambda x, cc=cc: cc[x]

        env = Env(env)
        env.funs = DEFAULT_STRING_FUNS
        ret = Recipe(recipeSet, self.applyRecipeDefaults(recipe), "", name+".yaml",
                     cwd, name, name, {})
        ret.resolveClasses(env)
        return ret.prepare(env, False, {})[0].refDeref([], {}, None, {}, None)


class TestRelocatable(RecipeCommon, TestCase):

    def testNormalRelocatable(self):
        """Normal recipes are relocatable by default"""

        recipe = {
            "packageScript" : "asdf"
        }
        p = self.parseAndPrepare(recipe)
        self.assertTrue(p.isRelocatable())

    def testToolsRelocatable(self):
        """Recipes providing tools are relocatable by default"""

        recipe = {
            "packageScript" : "asdf",
            "provideTools" : {
                "foo" : "bar"
            }
        }
        p = self.parseAndPrepare(recipe)
        self.assertTrue(p.isRelocatable())

    def testCheckoutAndBuildStep(self):
        """Checkout and build steps are never relocatable"""

        recipe = {
            "checkoutScript" : "asdf",
            "buildScript" : "asdf",
            "packageScript" : "asdf",
        }
        p = self.parseAndPrepare(recipe)
        self.assertFalse(p.getCheckoutStep().isRelocatable())
        self.assertFalse(p.getBuildStep().isRelocatable())
        self.assertTrue(p.getPackageStep().isRelocatable())

    def testToolNonRelocatable(self):
        """Test that tool can be marked as non-relocable"""

        recipe = {
            "packageScript" : "asdf",
            "provideTools" : {
                "foo" : "bar"
            },
            "relocatable" : False
        }
        p = self.parseAndPrepare(recipe)
        self.assertFalse(p.isRelocatable())

    def testNotRelocatable(self):
        """Normal recipes can be marked as not relocatable"""

        recipe = {
            "packageScript" : "asdf",
            "relocatable" : False
        }
        p = self.parseAndPrepare(recipe)
        self.assertFalse(p.isRelocatable())

    def testClassCanSetRelocatable(self):
        """Classes can set relocatable flag too"""

        # single inheritence
        recipe = {
            "inherit" : [ "bar" ]
        }
        classes = {
            "bar" : {
                "relocatable" : False
            }
        }
        p = self.parseAndPrepare(recipe, classes)
        self.assertFalse(p.isRelocatable())

        # two-stage inheritence
        classes = {
            "bar" : {
                "inherit" : [ "baz" ],
            },
            "baz" : {
                "relocatable" : False,
            }
        }
        p = self.parseAndPrepare(recipe, classes)
        self.assertFalse(p.isRelocatable())

    def testClassOverride(self):
        """Inheriting recipe/class overrides inherited relocatable property"""

        # two-stage inheritence
        recipe = {
            "inherit" : [ "bar" ],
        }
        classes = {
            "bar" : {
                "inherit" : [ "baz" ],
                "relocatable" : False,
            },
            "baz" : {
                "relocatable" : True,
            }
        }
        p = self.parseAndPrepare(recipe, classes)
        self.assertFalse(p.isRelocatable())

        # recipe overrides classes
        recipe = {
            "inherit" : [ "bar" ],
            "relocatable" : True,
        }
        p = self.parseAndPrepare(recipe, classes)
        self.assertTrue(p.isRelocatable())


class TestCheckoutUpdateIf(RecipeCommon, TestCase):

    def testDefault(self):
        """By default checkoutUpdateIf is 'False'"""

        recipe = {
            "checkoutScript" : "asdf",
            "buildScript" : "asdf",
            "packageScript" : "asdf",
        }
        c = self.parseAndPrepare(recipe).getCheckoutStep()
        self.assertFalse(c.getUpdateScript())
        self.assertTrue(c.isUpdateDeterministic())

    def testSimpleBool(self):
        """checkoutUpdateIf can be a boolean value"""
        recipe = {
            "checkoutScript" : "asdf",
            "checkoutUpdateIf" : True,
            "buildScript" : "asdf",
            "packageScript" : "asdf",
        }
        c = self.parseAndPrepare(recipe).getCheckoutStep()
        self.assertIn("asdf", c.getUpdateScript())

    def testSimpleIfString(self):
        """checkoutUpdateIf can be a boolean string value"""
        recipe = {
            "checkoutScript" : "asdf",
            "checkoutUpdateIf" : "$(eq,a,b)",
            "buildScript" : "asdf",
            "packageScript" : "asdf",
        }
        c = self.parseAndPrepare(recipe).getCheckoutStep()
        self.assertNotIn("asdf", c.getUpdateScript())

        recipe["checkoutUpdateIf"] = "$(eq,a,a)"
        c = self.parseAndPrepare(recipe).getCheckoutStep()
        self.assertIn("asdf", c.getUpdateScript())

    def testSimpleIfExpr(self):
        """checkoutUpdateIf can be an IfExpression value"""
        recipe = {
            "checkoutScript" : "asdf",
            "checkoutUpdateIf" : IfExpression('"a" == "b"'),
            "buildScript" : "asdf",
            "packageScript" : "asdf",
        }
        c = self.parseAndPrepare(recipe).getCheckoutStep()
        self.assertNotIn("asdf", c.getUpdateScript())

        recipe["checkoutUpdateIf"] = IfExpression('"a" == "a"')
        c = self.parseAndPrepare(recipe).getCheckoutStep()
        self.assertIn("asdf", c.getUpdateScript())

    def testDeterministicDefault(self):
        """checkoutDeterministic applies for updates too"""
        recipe = {
            "checkoutScript" : "asdf",
            "checkoutUpdateIf" : True,
            "buildScript" : "asdf",
            "packageScript" : "asdf",
        }
        c = self.parseAndPrepare(recipe).getCheckoutStep()
        self.assertFalse(c.isUpdateDeterministic())

        recipe["checkoutDeterministic"] = True
        c = self.parseAndPrepare(recipe).getCheckoutStep()
        self.assertTrue(c.isUpdateDeterministic())

    def testDeterministicInherit(self):
        """checkoutDeterministic applies only for selected update parts"""

        recipe = {
            "inherit" : [ "bar" ],
            "checkoutScript" : "asdf",
            "checkoutUpdateIf" : True,
            "checkoutDeterministic" : True,
            "buildScript" : "asdf",
        }
        classes = {
            "bar" : {
                "checkoutScript" : "qwer",
                "checkoutUpdateIf" : False,
                "checkoutDeterministic" : False,
                "buildScript" : "qwer",
            },
        }

        c = self.parseAndPrepare(recipe, classes).getCheckoutStep()
        self.assertTrue(c.isUpdateDeterministic())

    def testInherit(self):
        """Only enabled checkoutScript takes part in update"""

        recipe = {
            "inherit" : [ "bar" ],
            "checkoutScript" : "asdf",
            "checkoutUpdateIf" : True,
            "checkoutDeterministic" : True,
            "buildScript" : "asdf",
        }
        classes = {
            "bar" : {
                "inherit" : [ "baz" ],
                "checkoutScript" : "qwer",
                "checkoutUpdateIf" : False,
                "checkoutDeterministic" : False,
                "buildScript" : "qwer",
            },
            "baz" : {
                "relocatable" : True,
                "checkoutScript" : "yxcv",
                "checkoutUpdateIf" : True,
                "buildScript" : "qwer",
            },
        }

        c = self.parseAndPrepare(recipe, classes).getCheckoutStep()
        self.assertFalse(c.isUpdateDeterministic())
        self.assertIn("asdf", c.getUpdateScript())
        self.assertNotIn("qwer", c.getUpdateScript())
        self.assertIn("yxcv", c.getUpdateScript())

    def testInheritNullNotEnabled(self):
        """A null checkoutUpdateIf does not yet enable the update script"""
        recipe = {
            "inherit" : [ "bar" ],
            "checkoutScript" : "asdf",
            "buildScript" : "asdf",
        }
        classes = {
            "bar" : {
                "checkoutScript" : "qwer",
                "checkoutUpdateIf" : None,
                "buildScript" : "qwer",
            },
        }

        c = self.parseAndPrepare(recipe, classes).getCheckoutStep()
        self.assertNotIn("asdf", c.getUpdateScript())
        self.assertNotIn("qwer", c.getUpdateScript())

    def testInheritNullEnabled(self):
        """A null checkoutUpdateIf is included if enabled elsewhere"""
        recipe = {
            "inherit" : [ "bar" ],
            "checkoutScript" : "asdf",
            "checkoutUpdateIf" : True,
            "buildScript" : "asdf",
        }
        classes = {
            "bar" : {
                "checkoutScript" : "qwer",
                "checkoutUpdateIf" : None,
                "buildScript" : "qwer",
            },
        }

        c = self.parseAndPrepare(recipe, classes).getCheckoutStep()
        self.assertIn("asdf", c.getUpdateScript())
        self.assertIn("qwer", c.getUpdateScript())


class TestSCMs(RecipeCommon, TestCase):

    def testAbsPath(self):
        """Absolute SCM paths are rejected"""
        recipe = {
            "checkoutSCM" : [
                {
                    "scm" : "git",
                    "url" : "http://bob.test/test.git",
                    "dir" : "/absolute",
                },
            ],
            "buildScript" : "true",
        }
        with self.assertRaises(ParseError):
            self.parseAndPrepare(recipe)

    def testDifferentPath(self):
        """Multple SCMs in different directories are fine"""
        recipe = {
            "checkoutSCM" : [
                {
                    "scm" : "git",
                    "url" : "http://bob.test/test.git",
                    "dir" : "foo",
                },
                {
                    "scm" : "svn",
                    "url" : "http://bob.test/test.svn",
                    "dir" : "bar",
                },
            ],
            "buildScript" : "true",
        }
        c = self.parseAndPrepare(recipe).getCheckoutStep()
        l = c.getScmList()
        self.assertEqual(len(l), 2)
        self.assertEqual(l[0].getProperties(False)["scm"], "git")
        self.assertEqual(l[0].getDirectory(), "foo")
        self.assertEqual(l[1].getProperties(False)["scm"], "svn")
        self.assertEqual(l[1].getDirectory(), "bar")

    def testSamePath(self):
        """Multiple SCMs on same directory are rejected"""
        recipe = {
            "checkoutSCM" : [
                {
                    "scm" : "git",
                    "url" : "http://bob.test/test.git",
                    "dir" : "same",
                },
                {
                    "scm" : "svn",
                    "url" : "http://bob.test/test.svn",
                    "dir" : "same",
                },
            ],
            "buildScript" : "true",
        }
        with self.assertRaises(ParseError):
            self.parseAndPrepare(recipe)

    def testNested(self):
        """Nested SCMs in upper-to-lower order are accepted"""
        recipe = {
            "checkoutSCM" : [
                {
                    "scm" : "git",
                    "url" : "http://bob.test/test.git",
                    "dir" : "foo",
                },
                {
                    "scm" : "git",
                    "url" : "http://bob.test/test.git",
                    "dir" : "foo/bar",
                },
            ],
            "buildScript" : "true",
        }
        c = self.parseAndPrepare(recipe).getCheckoutStep()
        l = c.getScmList()
        self.assertEqual(len(l), 2)
        self.assertEqual(l[0].getDirectory(), "foo")
        self.assertEqual(l[1].getDirectory(), "foo/bar")

    def testNestedObstructs(self):
        """Nested SCMs that obstruct deeper SCMs are rejected"""
        recipe = {
            "checkoutSCM" : [
                {
                    "scm" : "git",
                    "url" : "http://bob.test/test.git",
                    "dir" : "foo/bar",
                },
                {
                    "scm" : "git",
                    "url" : "http://bob.test/test.git",
                    "dir" : "foo",
                },
            ],
            "buildScript" : "true",
        }
        with self.assertRaises(ParseError):
            self.parseAndPrepare(recipe)

    def testNestedJenkinsMixedPluginOk(self):
        """Nested non-plugin SCMs inside plugin SCMs are ok"""
        recipe = {
            "checkoutSCM" : [
                {
                    "scm" : "git",
                    "url" : "http://bob.test/test.git",
                    "dir" : "foo",
                },
                {
                    "scm" : "cvs",
                    "url" : "http://bob.test/test.cvs",
                    "cvsroot" : "cvsroot",
                    "module" : "module",
                    "dir" : "foo/bar",
                },
            ],
            "buildScript" : "true",
        }
        c = self.parseAndPrepare(recipe).getCheckoutStep()
        l = c.getScmList()
        self.assertEqual(len(l), 2)
        self.assertEqual(l[0].getProperties(True)["scm"], "git")
        self.assertEqual(l[0].getDirectory(), "foo")
        self.assertTrue(l[0].hasJenkinsPlugin())
        self.assertEqual(l[1].getProperties(True)["scm"], "cvs")
        self.assertEqual(l[1].getDirectory(), "foo/bar")
        self.assertFalse(l[1].hasJenkinsPlugin())

    def testNestedJenkinsMixedPluginFallback(self):
        """Nested plugin SCMs inside non-plugin SCMs do not use the plugin"""
        recipe = {
            "checkoutSCM" : [
                {
                    "scm" : "cvs",
                    "url" : "http://bob.test/test.cvs",
                    "cvsroot" : "cvsroot",
                    "module" : "module",
                    "dir" : "foo",
                },
                {
                    "scm" : "git",
                    "url" : "http://bob.test/test.git",
                    "dir" : "foo/bar",
                },
                {
                    "scm" : "git",
                    "url" : "http://bob.test/other.git",
                    "dir" : "baz",
                },
            ],
            "buildScript" : "true",
        }
        c = self.parseAndPrepare(recipe).getCheckoutStep()
        l = c.getScmList()
        self.assertTrue(l[1].hasJenkinsPlugin())
        # SCM plugins run first. The nested git SCM must be checked out after
        # the cvs SCM, though.
        self.assertEqual(c._coreStep.getJenkinsPluginScms(), [l[2]])
        self.assertEqual([ s["dir"] for s in c._coreStep.getJenkinsPreRunCmds() ],
                         ["foo", "foo/bar"])


class TestEnvironment(RecipeCommon, TestCase):

    def testMergeEnvironment(self):
        """The 'environment' and 'privateEnvironment' keys are merged during inheritence"""

        for key in ("environment", "privateEnvironment"):
            with self.subTest(key=key):
                recipe = {
                    "inherit" : ["a", "b"],
                    key : {
                        "A" : ("<lib>${A:-}", None),
                        "B" : ("<lib>${B:-}", None),
                        "C" : ("<lib>${C:-}", None),
                    },
                    "packageVars" : ["A", "B", "C"]
                }
                classes = {
                    "a" : {
                        key : {
                            "A" : ("${A:-}<a>", None),
                            "B" : ("<a>", None),
                        },
                    },
                    "b" : {
                        key : {
                            "B" : ("${B:-}<b>", None),
                            "C" : ("<b>", None),
                        },
                    },
                }
                env = {
                    "A" : "a",
                    "B" : "b",
                }
                p = self.parseAndPrepare(recipe, classes, env=env).getPackageStep()
                self.assertEqual(p.getEnv(), {
                    "A" : "<lib>a<a>",
                    "B" : "<lib><a><b>",
                    "C" : "<lib><b>",
                })

    def testMetaEnvironmentLegacy(self):
        """Pre 0.25 versions did not apply substitution in metaEnvironment"""
        recipe = {
            "metaEnvironment" : {
                "A" : ("$A", None),
                "B" : ("$B'", None),
            },
        }
        pkg = self.parseAndPrepare(recipe)
        self.assertEqual(pkg.getMetaEnv(), {
            "A" : "$A",
            "B" : "$B'",
        })

    def testMetaEnvrionmentSubstitution(self):
        """metaEnvironment is substituted and merged on a key-by-key basis"""
        recipe = {
            "inherit" : ["a", "b"],
            "metaEnvironment" : {
                "A" : ("<lib>${A:-}", None),
                "B" : ("<lib>${B:-}", None),
            },
            "packageVars" : ["A", "B", "C"]
        }
        classes = {
            "a" : {
                "metaEnvironment" : {
                    "A" : ("${A:-}<a>", None),
                    "B" : ("<a>", None),
                },
            },
            "b" : {
                "metaEnvironment" : {
                    "B" : ("${B:-}<b>", None),
                    "C" : ("<b>", None),
                },
            },
        }
        env = {
            "A" : "a",
            "B" : "b",
        }
        policies = {
            "substituteMetaEnv" : True,
        }
        p = self.parseAndPrepare(recipe, classes, env=env, policies=policies).getPackageStep()
        self.assertEqual(p.getEnv(), {
            "A" : "<lib>a",
            "B" : "<lib>b",
            "C" : "<b>",
        })


class TestShared(RecipeCommon, TestCase):

    def testBool(self):
        recipe = {
            "shared" : True,
        }
        p = self.parseAndPrepare(recipe).getPackageStep()
        self.assertTrue(p.isShared())

        recipe = {
            "shared" : False,
        }
        p = self.parseAndPrepare(recipe).getPackageStep()
        self.assertFalse(p.isShared())

        recipe = {
        }
        p = self.parseAndPrepare(recipe).getPackageStep()
        self.assertFalse(p.isShared())

    def testString(self):
        recipe = {
            "shared" : "True",
        }
        p = self.parseAndPrepare(recipe).getPackageStep()
        self.assertTrue(p.isShared())

        recipe = {
            "shared" : "0",
        }
        p = self.parseAndPrepare(recipe).getPackageStep()
        self.assertFalse(p.isShared())

    def testStringSubst(self):
        recipe = {
            "shared" : "$(eq,$ENABLE,yes)",
        }

        p = self.parseAndPrepare(recipe, env={"ENABLE" : "yes"}).getPackageStep()
        self.assertTrue(p.isShared())
        p = self.parseAndPrepare(recipe, env={"ENABLE" : "no"}).getPackageStep()
        self.assertFalse(p.isShared())

    def testIfExpr(self):
        recipe = {
            "shared" : IfExpression('"$ENABLE" == "yes"'),
        }

        p = self.parseAndPrepare(recipe, env={"ENABLE" : "yes"}).getPackageStep()
        self.assertTrue(p.isShared())
        p = self.parseAndPrepare(recipe, env={"ENABLE" : "no"}).getPackageStep()
        self.assertFalse(p.isShared())


# Added in Python 3.10: itertools.pairwise
def pairwise(seq):
    prev = seq[0]
    for i in seq[1:]:
        yield (prev, i)
        prev = i

class TestFinalizeScripts(RecipeCommon, TestCase):

    def testOrder(self):
        """Finalize scripts are evaluated in reverse order"""
        recipe = {
            "inherit" : ["a", "b"],
            "packageScript" : "RECIPE-SCRIPT",
            "packageFinalize" : "RECIPE-FINALIZE",
        }
        classes = {
            "a" : {
                "packageScript" : "CLASS-A-SCRIPT",
                "packageFinalize" : "CLASS-A-FINALIZE",
            },
            "b" : {
                "packageScript" : "CLASS-B-SCRIPT",
                "packageFinalize" : "CLASS-B-FINALIZE",
            }
        }

        mainScript = self.parseAndPrepare(recipe, classes).getPackageStep().getMainScript()

        snippets = (
            "CLASS-A-SCRIPT",
            "CLASS-B-SCRIPT",
            "RECIPE-SCRIPT",
            "RECIPE-FINALIZE",
            "CLASS-B-FINALIZE",
            "CLASS-A-FINALIZE",
        )

        for s in snippets:
            self.assertIn(s, mainScript)

        indexes = [ mainScript.index(s) for s in snippets ]
        diffs = [ b-a for a, b in pairwise(indexes) ]
        self.assertEqual(len(indexes), len(diffs)+1)
        self.assertTrue(all(d > 0 for d in diffs))

    def testCheckoutDeterministic(self):
        """checkoutDeterministic applies equally to checkoutScript and checkoutFinalize"""

        # checkoutFinalize alone -> indeterministic
        recipe = {
            "checkoutFinalize" : "asdf",
            "buildScript" : "asdf",
            "packageScript" : "asdf",
        }
        c = self.parseAndPrepare(recipe).getCheckoutStep()
        self.assertFalse(c.isDeterministic())

        # checkoutScript and checkoutFinalize -> indeterministic
        recipe = {
            "checkoutScript" : "asdf",
            "checkoutFinalize" : "asdf",
            "buildScript" : "asdf",
            "packageScript" : "asdf",
        }
        c = self.parseAndPrepare(recipe).getCheckoutStep()
        self.assertFalse(c.isDeterministic())

        # checkoutFinalize can be overridden by checkoutDeterministic just
        # like checkoutScript

        recipe = {
            "checkoutFinalize" : "asdf",
            "checkoutDeterministic" : True,
            "buildScript" : "asdf",
            "packageScript" : "asdf",
        }
        c = self.parseAndPrepare(recipe).getCheckoutStep()
        self.assertTrue(c.isDeterministic())

        recipe = {
            "checkoutScript" : "asdf",
            "checkoutFinalize" : "asdf",
            "checkoutDeterministic" : True,
            "buildScript" : "asdf",
            "packageScript" : "asdf",
        }
        c = self.parseAndPrepare(recipe).getCheckoutStep()
        self.assertTrue(c.isDeterministic())

    def testCheckoutDeterministicInherit(self):
        """checkoutFinalize of inherited classes also affects determinism"""

        recipe = {
            "inherit" : [ "bar" ],
            "buildScript" : "asdf",
            "packageScript" : "asdf",
        }
        classes = {
            "bar" : {
                "checkoutFinalize" : "asdf",
            },
        }
        c = self.parseAndPrepare(recipe, classes).getCheckoutStep()
        self.assertFalse(c.isDeterministic())
