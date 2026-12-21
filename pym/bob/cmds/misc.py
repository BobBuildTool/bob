# -*- coding: utf-8 -*-

# Bob build tool
# Copyright (C) 2016  TechniSat Digital GmbH
#
# SPDX-License-Identifier: GPL-3.0-or-later

from ..input import RecipeSet
from ..errors import ParseError, BuildError
from .helpers import processDefines, addStandardArgs, dumpYaml, dumpJson, dumpFlat, int_larger_than_zero
import argparse
import codecs
import string
import sys
import os, os.path


try:
    # test if stdout can handle box drawing characters
    codecs.encode("└├│─", sys.stdout.encoding)
    LS_SEP_1 = u"└── "
    LS_SEP_2 = u"├── "
    LS_SEP_3 = u"    "
    LS_SEP_4 = u"│   "
except UnicodeEncodeError:
    # fall back to ASCII
    LS_SEP_1 = "\\-- "
    LS_SEP_2 = "|-- "
    LS_SEP_3 = "    "
    LS_SEP_4 = "|   "


class PackagePrinter:
    def __init__(self, showAll, showOrigin, recurse, unsorted):
        self.showAll = showAll
        self.showOrigin = showOrigin
        self.recurse = recurse
        if unsorted:
            self.sort = lambda x: x
        else:
            self.sort = sorted

    def __getChilds(self, package):
        return [
            (name, child.node, " ({})".format(child.origin) if (self.showOrigin and child.origin) else "")
            for (name, child) in self.sort(package.items())
            if (self.showAll or child.direct)
        ]

    def showTree(self, package, prefix=""):
        i = 0
        packages = self.__getChilds(package)
        for (n, p, o) in packages:
            last = (i >= len(packages)-1)
            print("{}{}{}{}".format(prefix, LS_SEP_1 if last else LS_SEP_2, n, o))
            self.showTree(p, prefix + (LS_SEP_3 if last else LS_SEP_4))
            i += 1

    def showPrefixed(self, package, showAliases, stack=[], level=0):
        for p in showAliases: print(p)
        for (n, p, o) in self.__getChilds(package):
            newStack = stack[:]
            newStack.append(n)
            print("{}{}".format("/".join(newStack), o))
            if self.recurse:
                self.showPrefixed(p, [], newStack, level+1)


def doLS(argv, bobRoot):
    parser = argparse.ArgumentParser(prog="bob ls", description='List packages.')
    parser.add_argument('package', type=str, nargs='?', default="",
                        help="Sub-package to start listing from")
    parser.add_argument('-a', '--all', default=False, action='store_true',
                        help="Show injected dependencies too")
    parser.add_argument('-A', '--alternates', default=False, action='store_true',
                        help="Show all alternate paths to identical packages too")
    parser.add_argument('-o', '--origin', default=False, action='store_true',
                        help="Show origin of injected dependencies")
    parser.add_argument('-r', '--recursive', default=False, action='store_true',
                        help="Recursively display dependencies")
    parser.add_argument('-u', '--unsorted', default=False, action='store_true',
                        help="Show packages in recipe order (unsorted)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument('-p', '--prefixed', default=False, action='store_true',
                       help="Print the full path prefix for each package")
    group.add_argument('-d', '--direct', default=False, action='store_true',
                       help="List packages themselves, not their contents")
    addStandardArgs(parser)
    args = parser.parse_args(argv)

    defines = processDefines(args.defines)

    recipes = RecipeSet()
    recipes.setConfigFiles(args.configFile)
    recipes.parse(defines)

    packages = recipes.generatePackages(lambda s,m: "unused", args.sandbox)
    with packages:
        showAliases = packages.getAliases() if args.package == "" else []

        printer = PackagePrinter(args.all, args.origin, args.recursive, args.unsorted)
        showAlternates = args.alternates and (args.prefixed or args.direct)
        for (stack, root) in packages.queryTreePath(args.package, showAlternates):
            if args.prefixed:
                printer.showPrefixed(root, showAliases, stack)
            elif args.direct:
                print("/".join(stack) if stack else "/")
            elif args.recursive:
                print("/".join(stack) if stack else "/")
                printer.showTree(root)
            else:
                printer.showPrefixed(root, showAliases)

class Default(dict):
    def __init__(self, default, *args, **kwargs):
        self.__default = default
        super().__init__(*args, **kwargs)

    def __missing__(self, key):
        return self.__default

def doQueryMeta(argv, bobRoot):
    parser = argparse.ArgumentParser(prog="bob query-meta",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            description="""Query metaEnvironment variables of packages.""")
    parser.add_argument('packages', nargs='+', help="(Sub-)packages to query")
    parser.add_argument('-r', '--recursive', default=False, action='store_true',
                        help="Recursively display dependencies")
    addStandardArgs(parser)
    args = parser.parse_args(argv)

    defines = processDefines(args.defines)

    recipes = RecipeSet()
    recipes.setConfigFiles(args.configFile)
    recipes.parse(defines)
    packages = recipes.generatePackages(lambda s,m: "unused", args.sandbox)

    donePackages = set()
    doneVariants = set()

    def showPackage(package):
        if package._getId() in donePackages:
            return
        donePackages.add(package._getId())

        # Meta variables are subject to substitution and their definition
        # might be guarded by conditions. Hence they can differ between
        # variants of the same package. Show each distinct set only once.
        name = package.getName()
        metaEnv = package.getMetaEnv()
        key = (name, tuple(sorted(metaEnv.items())))
        if key not in doneVariants:
            for (var, val) in metaEnv.items():
                print(name + " " + var + "=" + val)
            doneVariants.add(key)

        # recurse package tree if requested
        if args.recursive:
            for ps in package.getDirectDepSteps():
                showPackage(ps.getPackage())

    with packages:
        for p in args.packages:
            for package in packages.queryPackagePath(p):
                showPackage(package)

def filterInternalKeys(data):
    if isinstance(data, dict):
        return { k : filterInternalKeys(v) for k, v in data.items()
                 if v is not None and not k.startswith("__") }
    elif isinstance(data, list):
        return [ filterInternalKeys(i) for i in data ]
    else:
        return data

def doQuerySCM(argv, bobRoot):
    parser = argparse.ArgumentParser(prog="bob query-scm",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="""Query SCM configuration of packages.

By default this command will print one line for each SCM in the given package.
The output template may be overridden by '-f'. By default the following templates
are used:

 * git="git {package} {dir} {url} {branch}"
 * svn="svn {package} {dir} {url} {revision}"
 * cvs="cvs {package} {dir} {cvsroot} {module}"
 * url="url {package} {dir}/{fileName} {url}"
""")
    parser.add_argument('packages', nargs='+', help="(Sub-)packages to query")

    parser.add_argument('-f', '--template', default=[], action='append', dest="templates",
        help="Output template for scm (syntax: scm=format). Can be specified multiple times. Ignored if --format isn't templated.")
    parser.add_argument('--default', default="", help='Default for missing attributes (default: "")')
    parser.add_argument('--format', choices=['yaml', 'json', 'flat', 'templated'], default="templated",
                        help='Select output format (default: templated)')
    parser.add_argument('--indent', type=int_larger_than_zero, metavar="N", default=4,
                        help='Choose indent level for format yaml or json')
    parser.add_argument('-r', '--recursive', default=False, action='store_true',
                        help="Recursively display dependencies")
    addStandardArgs(parser)

    templates = {
        'git' : "git {package} {dir} {url} {branch}",
        'svn' : "svn {package} {dir} {url} {revision}",
        'cvs' : "cvs {package} {dir} {cvsroot} {module}",
        'url' : "url {package} {dir}/{fileName} {url}",
    }

    args = parser.parse_args(argv)

    # update templates
    if args.format == "templated":
        for tpl in args.templates:
            scm, sep, fmt = tpl.partition("=")
            if not sep: parser.error("Malformed template: "+tpl)
            try:
                list(string.Formatter().parse(fmt))
            except ValueError as e:
                parser.error(f"Malformed template '{tpl}': {e}")
            templates[scm] = fmt

    defines = processDefines(args.defines)

    recipes = RecipeSet()
    recipes.setConfigFiles(args.configFile)
    recipes.parse(defines)
    packages = recipes.generatePackages(lambda s,m: "unused", args.sandbox)

    def showFlat(data):
        ret = []
        cnt = {}
        for p in data:
            i = cnt.get(p['package'], 0)
            cnt[p['package']] = i + 1
            ret.append(f"[{p['package']}#{i}]")
            ret.extend(dumpFlat(p))
            ret.append("")

        return "\n".join(ret)

    def formatTemplated(p):
        tpl = templates.get(p['scm'], "{scm} {dir}")
        try:
            return tpl.format_map(Default(args.default, p))
        except (ValueError, LookupError, AttributeError, TypeError) as e:
            raise BuildError(f"Cannot format template '{tpl}' for {p['scm']} SCM of package {p['package']}: {e}")

    def showTemplated(data):
        return "\n".join(formatTemplated(p) for p in data)

    formatHelpers = dict(
        yaml      = lambda data: dumpYaml(data, args.indent),
        json      = lambda data: dumpJson(data, args.indent),
        flat      = showFlat,
        templated = showTemplated,
    )

    doneVariants = set()
    donePackages = set()
    gatheredData = []

    def showPackage(package):
        if package._getId() in donePackages:
            return
        donePackages.add(package._getId())

        # show recipes only once for each checkout variant
        key = (package.getRecipe().getName(), package.getCheckoutStep().getVariantId())
        if key not in doneVariants:
            for scm in package.getCheckoutStep().getScmList():
                p = filterInternalKeys(scm.getProperties(False))
                p['package'] = "/".join(package.getStack())

                gatheredData.append(p)
            doneVariants.add(key)

        # recurse package tree if requested
        if args.recursive:
            for ps in package.getDirectDepSteps():
                showPackage(ps.getPackage())

    with packages:
        for p in args.packages:
            for package in packages.queryPackagePath(p):
                showPackage(package)

    fn = formatHelpers[args.format]
    print(fn(gatheredData))


def doQueryRecipe(argv, bobRoot):
    parser = argparse.ArgumentParser(prog="bob query-recipe",
        description="Query recipe and class files of package.")
    parser.add_argument('packages', nargs='+', help="(Sub-)packages to query")
    addStandardArgs(parser)

    args = parser.parse_args(argv)

    defines = processDefines(args.defines)

    recipes = RecipeSet()
    recipes.setConfigFiles(args.configFile)
    recipes.parse(defines)
    packages = recipes.generatePackages(lambda s,m: "unused", args.sandbox)

    with packages:
        result = set()
        for p in args.packages:
            for package in packages.queryPackagePath(p):
                result.update(package.getRecipe().getSources())

    for fn in sorted(result):
        print(fn)

def doInit(argv, bobRoot):
    parser = argparse.ArgumentParser(prog="bob init",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="""Initialize out-of-source build tree.

Create a Bob build tree in the current directory or at the given BUILD
directory. The recipes, classes, plugins and all other files are taken from the
project root directory at PROJECT.
""")
    parser.add_argument('project', metavar="PROJECT",
        help="Project root directory")
    parser.add_argument('build', nargs='?', metavar="BUILD", default=".",
        help="Build directory (default: .)")

    args = parser.parse_args(argv)

    recipesDir = os.path.join(args.project, "recipes")
    if not os.path.isdir(recipesDir):
        raise ParseError("No recipes directory found in " + recipesDir)

    try:
        os.makedirs(args.build, exist_ok=True)
        if os.path.samefile(args.project, args.build):
            print("The project directory does not need to be initialized.",
                  file=sys.stderr)
            return
    except OSError as e:
        raise ParseError("Error creating build directory: " + str(e))

    projectLink = os.path.join(args.build, ".bob-project")
    if os.path.exists(projectLink):
        raise ParseError("Build tree already initialized!")

    try:
        with open(projectLink, "w") as f:
            f.write(os.path.abspath(args.project))
    except OSError as e:
        raise ParseError("Cannot create project link: " + str(e))

def doLsRecipes(argv, bobRoot):
    parser = argparse.ArgumentParser(prog="bob ls-recipes", description="List all known recipes.")
    addStandardArgs(parser)

    group = parser.add_mutually_exclusive_group()
    group.add_argument('--all', action='store_const', dest='mode', const='all', default='all',
                       help="List all recipes (default)")
    group.add_argument('--used', action='store_const', dest='mode', const='used',
                       help="List recipes used for packages")
    group.add_argument('--orphaned', action='store_const', dest='mode', const='orphaned',
                       help="List unused recipes")

    parser.add_argument('--sources', action='store_true', help="Show recipe source files")

    args = parser.parse_args(argv)

    defines = processDefines(args.defines)

    recipes = RecipeSet()
    recipes.setConfigFiles(args.configFile)
    recipes.parse(defines)

    if args.mode in ('used', 'orphaned'):
        packages = recipes.generatePackages(lambda s,m: "unused", args.sandbox)
        with packages:
            used = set(p.getName() for p in packages.queryPackagePath("//*"))

    if args.mode in ('all', 'orphaned'):
        # filter virtual root recipe
        available = set(r for r in recipes.getRecipes() if r != "")

    if args.sources:
        def show(p):
            print(p, *recipes.getRecipe(p).getSources(), sep="\t")
    else:
        def show(p):
            print(p)

    if args.mode == 'all':
        for i in sorted(available):
            show(i)
    elif args.mode == 'used':
        for i in sorted(used):
            show(i)
    else:
        assert args.mode == 'orphaned'
        for i in sorted(available - used):
            show(i)
