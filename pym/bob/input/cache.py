# Bob build tool
# Copyright (C) 2016  TechniSat Digital GmbH
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""YAML parsing cache and package (un)pickling."""

from .. import BOB_INPUT_HASH
from ..errors import ParseError
from ..stringparser import IfExpression
from ..utils import binStat
from .core import PathsConfig
from .recipe import Recipe
import copyreg
import glob
import hashlib
import os.path
import pickle
import schema
import sqlite3
import struct
try:
    from yaml import load as yamlLoad, CSafeLoader as YamlSafeLoader
except ImportError:
    from yaml import load as yamlLoad, SafeLoader as YamlSafeLoader


class YamlCache:
    def __if_expression_constructor(loader, node):
        expr = loader.construct_scalar(node)
        return IfExpression(expr)

    YamlSafeLoader.add_constructor(u'!expr', __if_expression_constructor)

    def __init__(self):
        self.__con = None

    def open(self):
        try:
            self.__con = sqlite3.connect(".bob-cache.sqlite3", isolation_level=None)
            self.__cur = self.__con.cursor()
            self.__cur.execute("CREATE TABLE IF NOT EXISTS meta(key PRIMARY KEY, value)")
            self.__cur.execute("CREATE TABLE IF NOT EXISTS yaml(name PRIMARY KEY, stat, digest, data)")

            # check if Bob was changed
            self.__cur.execute("BEGIN")
            self.__cur.execute("SELECT value FROM meta WHERE key='vsn'")
            vsn = self.__cur.fetchone()
            if (vsn is None) or (vsn[0] != BOB_INPUT_HASH):
                # Bob was changed or new workspace -> purge cache
                self.__cur.execute("INSERT OR REPLACE INTO meta VALUES ('vsn', ?)", (BOB_INPUT_HASH,))
                self.__cur.execute("DELETE FROM yaml")
                self.__hot = False
            else:
                # This could work
                self.__hot = True
        except sqlite3.Error as e:
            raise ParseError("Cannot access cache: " + str(e),
                help="You probably executed Bob concurrently in the same workspace. Try again later.")

    def close(self):
        if self.__con is None:
            return

        try:
            self.__cur.execute("END")
            self.__cur.close()
            self.__con.close()
        except sqlite3.Error as e:
            raise ParseError("Cannot commit cache: " + str(e),
                help="You probably executed Bob concurrently in the same workspace. Try again later.")
        self.__con = None

    def loadYaml(self, name, yamlSchema, default={}, preValidate=lambda x: None):
        return self.loadYamlWithDigest(name, yamlSchema, default, preValidate)[1]

    def loadYamlWithDigest(self, name, yamlSchema, default, preValidate):
        try:
            bs = binStat(name) + yamlSchema[1]
            if self.__hot:
                self.__cur.execute("SELECT digest, data FROM yaml WHERE name=? AND stat=?",
                                    (name, bs))
                cached = self.__cur.fetchone()
                if cached is not None:
                    return cached[0], pickle.loads(cached[1])

            with open(name, "r", encoding='utf8') as f:
                try:
                    rawData = f.read()
                    data = yamlLoad(rawData, Loader=YamlSafeLoader)
                    digest = hashlib.sha1(rawData.encode('utf8')).digest()
                except Exception as e:
                    raise ParseError("Error while parsing {}: {}".format(name, str(e)))

            if data is None: data = default
            preValidate(data)
            try:
                data = yamlSchema[0].validate(data)
            except schema.SchemaError as e:
                raise ParseError("Error while validating {}: {}".format(name, str(e)))

            self.__cur.execute("INSERT OR REPLACE INTO yaml VALUES (?, ?, ?, ?)",
                (name, bs, digest, pickle.dumps(data)))
        except sqlite3.Error as e:
            raise ParseError("Cannot access cache: " + str(e),
                help="You probably executed Bob concurrently in the same workspace. Try again later.")
        except FileNotFoundError:
            return None, yamlSchema[0].validate(default)
        except OSError as e:
            raise ParseError("Error loading yaml file: " + str(e))

        return digest, data

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
        return False

class InputFiles:
    """Files that the package calculation depends on.

    There are two phases when reading files wrt. cache validation. First, all
    significant files are read. The contents of these files is used to validate
    the cache. After validation, additional files or directories may be read.
    They will be stored in the final cache and are part of the validation.

    Some files are only known after the recipes were parsed, e.g. because
    their name depends on the environment or on scmOverrides. They are read
    post-validation while the packages are calculated. The recorded state
    is persisted together with the packages and checked when loading them.
    """

    def __init__(self, yamlCache):
        self.__yamlCache = yamlCache
        self.__files = {}
        self.__globs = {}
        self.__preValidationDigest = None
        self.__postValidationDigest = None

    def loadBinary(self, name):
        with open(name, "rb") as f:
            result = f.read()
        self.__files[name] = hashlib.sha1(result).digest()
        return result

    def loadYaml(self, name, yamlSchema, default={}, preValidate=lambda x: None):
        digest, data = self.__yamlCache.loadYamlWithDigest(name, yamlSchema, default, preValidate)
        if digest:
            self.__files[name] = digest
        return data

    def globFiles(self, pattern):
        """Return the sorted list of files that match pattern."""
        result = sorted(p for p in glob.glob(pattern) if os.path.isfile(p))
        self.__globs[pattern] = result
        return result

    def calcPreValidationDigest(self, rootEnv, sandboxEnabled):
        """Calculate the cache key from the content of the files read so far.

        Must be called exactly once after all initial files have been read.
        """
        assert self.__preValidationDigest is None

        h = hashlib.sha1(BOB_INPUT_HASH)

        h.update(struct.pack("<I", len(rootEnv)))
        for (key, val) in sorted(rootEnv.inspect().items()):
            h.update(struct.pack("<II", len(key), len(val)))
            h.update((key+val).encode('utf8'))

        h.update(b'\x01' if sandboxEnabled else b'\x00')

        for name, digest in sorted(self.__files.items()):
            h.update(struct.pack("<II", len(name), len(digest)))
            h.update(name.encode('utf8'))
            h.update(digest)

        self.__preValidationDigest = h.digest()
        self.__files = {}

    def calcPostValidationDigest(self):
        """Calculate the final cache key of the packages.

        This includes all files that were read post-validation too.
        """
        if self.__postValidationDigest is not None:
            return self.__postValidationDigest

        assert self.__preValidationDigest is not None

        h = hashlib.sha1(self.__preValidationDigest)
        for name, digest in sorted(self.__files.items()):
            h.update(struct.pack("<II", len(name), len(digest)))
            h.update(name.encode('utf8'))
            h.update(digest)

        # Include globs too. Just in case we start to test the existence of
        # files instead of reading them somewhen down the road...
        for pattern, result in sorted(self.__globs.items()):
            h.update(struct.pack("<II", len(pattern), len(result)))
            h.update(pattern.encode('utf8'))
            for name in result:
                h.update(struct.pack("<I", len(name)))
                h.update(name.encode('utf8'))

        self.__postValidationDigest = h.digest()

        return self.__postValidationDigest

    def validateCache(self, cacheFile):
        """Validate that a cache is up-to-date.

        Assumes that all files that are significant for the result have been
        read. It is allowed to read and list (see :meth:`globFiles`) additional
        files/directories after validation. The paths of the read files and
        directories must come from the previously read files, though.

        :meth:`calcPreValidationDigest` must have been called before.
        """
        assert self.__preValidationDigest is not None
        if self.__preValidationDigest != cacheFile.read(len(self.__preValidationDigest)):
            return False

        postValidationFiles, globs = pickle.load(cacheFile)
        for name, digest in postValidationFiles.items():
            try:
                with open(name, "rb") as f:
                    if hashlib.sha1(f.read()).digest() != digest:
                        return False
            except OSError:
                return False
        for pattern, result in globs.items():
            if sorted(p for p in glob.glob(pattern) if os.path.isfile(p)) != result:
                return False

        self.__files, self.__globs = postValidationFiles, globs
        return True

    def writeCacheHeader(self, cacheFile):
        """Write header to the cache file.

        Dumps the pre-validation digest and the post-validation file/glob
        information.
        """
        assert self.__preValidationDigest is not None
        cacheFile.write(self.__preValidationDigest)
        pickle.dump((self.__files, self.__globs), cacheFile)


def _unpickleRecipe(packageName):
    """Placeholder that is substituted by PackageUnpickler."""
    raise pickle.UnpicklingError("unsupported object")

def _unpicklePathsConfig():
    """Placeholder that is substituted by PackageUnpickler."""
    raise pickle.UnpicklingError("unsupported object")

class PackagePickler(pickle.Pickler):
    # Use the dispatch table to replace Recipe and PathsConfig objects.
    dispatch_table = copyreg.dispatch_table.copy()
    dispatch_table[Recipe] = lambda obj: (_unpickleRecipe, (obj.getPackageName(),))
    dispatch_table[PathsConfig] = lambda obj: (_unpicklePathsConfig, ())

    def __init__(self, file):
        super().__init__(file, -1, fix_imports=False)

class PackageUnpickler(pickle.Unpickler):
    def __init__(self, file, recipeGetter, plugins, pathsConfig):
        super().__init__(file)
        self.__recipeGetter = recipeGetter
        self.__plugins = plugins
        self.__pathsConfig = pathsConfig

    def find_class(self, module, name):
        if module == __name__ and name == "_unpickleRecipe":
            return self.__recipeGetter
        elif module == __name__ and name == "_unpicklePathsConfig":
            return lambda: self.__pathsConfig
        elif module.startswith("__bob_plugin_"):
            return getattr(self.__plugins[module], name)
        else:
            return super().find_class(module, name)
