# Bob build tool
# Copyright (C) 2020  Jan Klötzke
#
# SPDX-License-Identifier: GPL-3.0-or-later

from . import BOB_INPUT_HASH
from .errors import ParseError
from .utils import escapePwsh, quotePwsh, isWindows, asHexStr, getBashPath
from .utils import joinScripts, sliceString, INVALID_CHAR_TRANS
from abc import ABC, abstractmethod
from enum import Enum
from glob import glob
from shlex import quote
from textwrap import dedent
import hashlib
import json
import os
import sys

__all__ = ['ScriptLanguage', 'getLanguage', 'StepSpec']

BASH_FINGERPRINT_SNIPPETS = [
    ("bob-libc-version", r"""
bob-libc-version()
{
    if ! type -p ${1:-${CC:-cc}} >/dev/null ; then
        echo "No C-Compiler!" >&2
        return 1
    fi

    # Machine type is important (e.g. x86_64)
    uname -m

    # Try glibc first
    cat >conftest.c <<EOF
#include <stdio.h>
#if defined(__MSYS__) || defined(__CYGWIN__)
#include <cygwin/version.h>
#elif defined(__MINGW32__) || defined(__MINGW64__)
#include <windows.h>
#else
#include <gnu/libc-version.h>
#endif
int main(void)
{
#if defined(CYGWIN_VERSION_DLL_IDENTIFIER)
    printf("%s/%d.%d.%d\n", CYGWIN_VERSION_DLL_IDENTIFIER,
#ifdef CYGWIN_VERSION_DLL_EPOCH
        CYGWIN_VERSION_DLL_EPOCH,
        CYGWIN_VERSION_DLL_MAJOR,
#else
        CYGWIN_VERSION_DLL_MAJOR / 1000,
        CYGWIN_VERSION_DLL_MAJOR % 1000,
#endif
        CYGWIN_VERSION_DLL_MINOR);
#elif defined(__MSVCRT_VERSION__)
    printf("mingw%d/msvcrt-%03x\n",
#ifdef __MINGW64__
        64,
#else
        32,
#endif
        __MSVCRT_VERSION__);
#else
    printf("glibc %s\n", gnu_get_libc_version());
#endif
    return 0;
}
EOF
    if ${1:-${CC:-cc}} -o conftest conftest.c >/dev/null ; then
        ./conftest && return 0
    fi

    # Maybe musl libc? Link a simple program and extract runtime loader. On
    # musl the runtime loader is executable and outputs its version.
    cat >conftest.c <<EOF
int main(){ return 0; }
EOF
    if ! ${1:-${CC:-cc}} -o conftest conftest.c >/dev/null ; then
        echo "The C-Compiler does not seem to work... :(" >&2
        return 1
    fi

    DL=$(readelf -p .interp ./conftest | sed -n -e '/ld-musl/s/[^/]*\(\/.*\)/\1/p')
    if [[ -x $DL ]] ; then
        $DL 2>&1 || true
        return 0
    fi

    # Uhh?
    echo "Unsupported system. Please consider submitting your OS configuration for inclusion." >&2
    return 1
}
"""),

    ("bob-libstdc++-version", r"""
bob-libstdc++-version()
{
    if ! type -p ${1:-${CXX:-c++}} >/dev/null ; then
        echo "No C++-Compiler!" >&2
        return 1
    fi

    # Machine type is important (e.g. x86_64)
    uname -m

    cat >conftest.cpp <<EOF
#include <iostream>
int main(int /*argc*/, char ** /*argv*/)
{
    int ret = 1;
#ifdef __GLIBCXX__
    std::cout << "libstdc++ " << __GLIBCXX__ << &std::endl;
    ret = 0;
#endif
#ifdef _LIBCPP_VERSION
    std::cout << "libc++ " << _LIBCPP_VERSION << &std::endl;
    ret = 0;
#endif
    return ret;
}
EOF
    ${1:-${CXX:-c++}} -o conftest conftest.cpp >/dev/null
    ./conftest
}
"""),

    ("bob-hash-libraries", r"""
bob-hash-libraries()
{
    declare -a opts=( -o canary -xc - )
    local i

    for i in "$@" ; do
        opts+=( -l "$i" )
    done

    echo "int main(){return 0;}" | ${CC:-cc} "${opts[@]}"
    sha1sum $(ldd canary | grep -o -e '/[^[:space:]]*' | sort -u)
}
"""),
]


class ScriptLanguage(Enum):
    BASH = 'bash'
    PWSH = 'PowerShell'
    PYTHON = 'python'


class IncludeResolver(ABC):
    def __init__(self, fileLoader, baseDir, origText, sourceName, varBase):
        self.fileLoader = fileLoader
        self.baseDir = baseDir
        self.sourceName = sourceName
        self.varBase = varBase
        self.count = 0
        self.__incDigests = [ hashlib.sha1(origText.encode('utf8')).digest().hex() ]
        self.__incFiles = {}

    def _nextIncludeFile(self, content):
        name = "{}_{}".format(self.varBase, self.count).translate(INVALID_CHAR_TRANS)
        self.count += 1
        self.__incFiles[name] = content
        return name

    def __getitem__(self, item):
        mode = item[0]
        item = item[1:]
        content = []
        try:
            paths = sorted(glob(os.path.join(self.baseDir, item)))
            if not paths:
                raise ParseError("No files matched in include pattern '{}'!"
                    .format(item))
            for path in paths:
                content.append(self.fileLoader(path))
        except OSError as e:
            raise ParseError("Error including '"+item+"': " + str(e))
        allContent = b''.join(content)

        self.__incDigests.append(hashlib.sha1(allContent).digest().hex())
        if mode == '<':
            ret = self._includeFile(self._nextIncludeFile(allContent))
        elif mode == '@':
            ret = self._includeFiles(content)
        else:
            assert mode == "'"
            ret = self._includeLiteral(allContent)

        return ret

    @abstractmethod
    def _includeFile(self, name):
        pass

    def _includeFiles(self, contentList):
        return " ".join((self._includeFile(self._nextIncludeFile(content))
                         for content in contentList))

    @abstractmethod
    def _includeLiteral(self, content):
        pass

    def _resolveContent(self, result):
        return result

    def resolve(self, result):
        return (self._resolveContent(result), "\n".join(self.__incDigests), self.__incFiles)

# For each supported language the following runtime environments must be
# considered:
#
#  * Native POSIX platform
#  * Native Windows platform
#  * MSYS2 POSIX platform running on Windows
#
# When passing paths and/or writing them into scripts the paths may have to be
# converted.

class BashResolver(IncludeResolver):

    def _includeFile(self, name):
        return "$_BOB_TMP_BASE/" + quote(name)

    def _includeLiteral(self, content):
        return quote(content.decode('utf8'))

    def _resolveContent(self, result):
        return "_BOB_SOURCES[$LINENO]=" + quote(self.sourceName) + "\n" + result


class BashLanguage:
    index = ScriptLanguage.BASH
    glue = "\ncd \"${BOB_CWD}\"\n"
    Resolver = BashResolver

    # When we try to execute bash scripts on Windows we have to take into
    # account that MSYS2 uses unix paths internally. So if we have
    #
    #   C:\foo\bar
    #
    # we have to transform this into
    #
    #  /c/foo/bar
    #
    if sys.platform == "win32":
        @staticmethod
        def __munge(p):
            if p[1:3] == ":\\":
                return "/" + p[0].lower() + "/" + p[3:].replace('\\', '/')
            else:
                return p.replace('\\', '/')
    else:
        @staticmethod
        def __munge(p):
            return p

    @staticmethod
    def __formatProlog(spec, tmpDir, keepEnv):
        env = { key: quote(value) for (key, value) in spec.env.items() }
        env.update({
            "PATH": ":".join(
                [quote(BashLanguage.__munge(os.path.abspath(p))) for p in spec.paths] +
                ["$PATH"]
            ),
            "LD_LIBRARY_PATH": ":".join(
                quote(BashLanguage.__munge(os.path.abspath(p))) for p in spec.libraryPaths
            ),
            "BOB_CWD": quote(BashLanguage.__munge(os.path.abspath(spec.workspaceExecPath))),
        })

        ret = [
            "# Automatically generated file!",
            "# It's content will be overwritten every time the step is run.",
            "",
        ]

        if keepEnv:
            # Parse global config files if env should be kept
            ret.append(dedent("""\
                [[ -e /etc/bash.bashrc ]] && source /etc/bash.bashrc
                [[ -e ~/.bashrc ]] && source ~/.bashrc
                """))

        ret.extend([
            "# Special Bob array variables:",
            "declare -A BOB_ALL_PATHS=( {} )".format(" ".join(sorted(
                [ "[{}]={}".format(quote(name), quote(BashLanguage.__munge(os.path.abspath(path))))
                    for name,path in spec.allPaths ] ))),
            "declare -A BOB_DEP_PATHS=( {} )".format(" ".join(sorted(
                [ "[{}]={}".format(quote(name), quote(BashLanguage.__munge(os.path.abspath(path))))
                    for name,path in spec.depPaths ] ))),
            "declare -A BOB_DEP_AUDITS=( {} )".format(" ".join(sorted(
                [ "[{}]={}".format(quote(name), quote(BashLanguage.__munge(os.path.abspath(path))))
                    for name,_,path in spec.depAudits ] ))),
            "declare -A BOB_ALL_AUDITS=( {} )".format(" ".join(sorted(
                [ "[{}]={}".format(quote(name), quote(BashLanguage.__munge(os.path.abspath(path))))
                    for name,_,path in spec.allAudits ] ))),
            "declare -A BOB_TOOL_PATHS=( {} )".format(" ".join(sorted(
                [ "[{}]={}".format(quote(name), quote(BashLanguage.__munge(os.path.abspath(path))))
                    for name,path in spec.toolPaths ] ))),
            "_BOB_TMP_BASE={}".format("/tmp" if spec.hasSandbox
                                      else BashLanguage.__munge(os.path.join(tmpDir, "tmp"))),
            "",
            "# Environment:",
            "\n".join("export {}={}".format(k, v) for (k,v) in sorted(env.items()))
        ])
        return "\n".join(ret)

    @staticmethod
    def __formatSetup(spec):
        return "\n".join([
            "",
            "# Recipe setup script",
            spec.setupScript,
            "cd \"${BOB_CWD}\"",
        ])

    @staticmethod
    def __formatScript(spec, script, tmpDir):
        colorize = not spec.isJenkins
        if spec.envFile:
            envFile = "/bob/env" if spec.hasSandbox else os.path.abspath(spec.envFile)
        else:
            envFile = None
        ret = [
            BashLanguage.__formatProlog(spec, tmpDir, False),
            "",
            "# Setup",
            "declare -p > {}".format(quote(BashLanguage.__munge(envFile))) if envFile else "",
            "cd \"${BOB_CWD}\"",
            dedent("""\
                # Error handling
                bob_handle_error()
                {
                    set +x"""),
            '    echo "\x1b[31;1mStep failed with return status $1; Command:\x1b[0;31m ${BASH_COMMAND}\x1b[0m"' if colorize \
                else '    echo "Step failed with return status $1; Command: ${BASH_COMMAND}"',
            dedent("""\
                    echo "Call stack (most recent call first)"
                    i=0
                    while caller $i >/dev/null ; do
                            j=${BASH_LINENO[$i]}
                            while [[ $j -ge 0 && -z ${_BOB_SOURCES[$j]:+true} ]] ; do
                                    : $(( j-- ))
                            done
                            echo "    #$i: ${_BOB_SOURCES[$j]}, line $(( BASH_LINENO[$i] - j )), in ${FUNCNAME[$((i+1))]}"
                            : $(( i++ ))
                    done

                    exit $1
                }
                declare -A _BOB_SOURCES=( [0]="Bob prolog" )
                trap 'bob_handle_error $? >&2 ; exit 99' ERR
                set -o errtrace -o nounset -o pipefail
                """),
            BashLanguage.__formatSetup(spec),
            "",
            "# Recipe main script",
            script,
        ]
        return "\n".join(ret)

    @staticmethod
    def __scriptFilePaths(spec, tmpDir):
        if spec.fatSandbox:
            execScriptFile = "/.script"
            realScriptFile = spec.scriptHint or os.path.join(tmpDir, ".script")
        else:
            execScriptFile = spec.scriptHint or os.path.join(tmpDir, "script")
            realScriptFile = execScriptFile
        return (os.path.abspath(realScriptFile), os.path.abspath(execScriptFile))

    @staticmethod
    def setupShell(spec, tmpDir, keepEnv):
        realScriptFile, execScriptFile = BashLanguage.__scriptFilePaths(spec, tmpDir)
        with open(realScriptFile, "w") as f:
            f.write(BashLanguage.__formatProlog(spec, tmpDir, keepEnv))
            f.write(BashLanguage.__formatSetup(spec))

        interpreter = spec.interpreterPath and os.path.abspath(spec.interpreterPath) or getBashPath()
        args = [interpreter, "--rcfile", BashLanguage.__munge(execScriptFile), "-s", "--"]
        args.extend(BashLanguage.__munge(os.path.abspath(a)) for a in spec.args)
        return (realScriptFile, execScriptFile, args)

    @staticmethod
    def __setupExec(spec, script, tmpDir, keepEnv, trace):
        realScriptFile, execScriptFile = BashLanguage.__scriptFilePaths(spec, tmpDir)
        with open(realScriptFile, "w") as f:
            f.write(BashLanguage.__formatScript(spec, script, tmpDir))

        interpreter = spec.interpreterPath and os.path.abspath(spec.interpreterPath) or getBashPath()
        args = [interpreter]
        if trace: args.append("-x")
        args.extend(["--", BashLanguage.__munge(execScriptFile)])
        args.extend(BashLanguage.__munge(os.path.abspath(a)) for a in spec.args)

        return (realScriptFile, execScriptFile, args)

    @staticmethod
    def setupCall(spec, tmpDir, keepEnv, trace):
        return BashLanguage.__setupExec(spec, spec.mainScript, tmpDir, keepEnv, trace)

    @staticmethod
    def setupUpdate(spec, tmpDir, keepEnv, trace):
        return BashLanguage.__setupExec(spec, spec.updateScript, tmpDir, keepEnv, trace)

    @staticmethod
    def setupExec(spec, tmpDir, keepEnv, trace, command):
        return BashLanguage.__setupExec(spec, command, tmpDir, keepEnv, trace)

    @staticmethod
    def mangleFingerprints(scriptFragments, env):
        # join the script fragments first
        script = joinScripts(scriptFragments, BashLanguage.glue)

        # do not add preamble for empty scripts
        if not script: return ""

        # Add snippets as they match and a default settings preamble
        ret = [script]
        for n,s in BASH_FINGERPRINT_SNIPPETS:
            if n in script: ret.append(s)
        ret.extend(["set -o errexit", "set -o nounset", "set -o pipefail"])
        for n,v in sorted(env.items()):
            ret.append("export {}={}".format(n, quote(v)))
        return "\n".join(reversed(ret))

    @staticmethod
    def setupFingerprint(spec, env, trace):
        env["BOB_CWD"] = BashLanguage.__munge(env["BOB_CWD"])
        interpreter = spec.interpreterPath and os.path.abspath(spec.interpreterPath) or getBashPath()
        args = [interpreter]
        if trace: args.append("-x")
        args.extend(["-c", spec.fingerprintScript])
        return args


class PwshResolver(IncludeResolver):
    def _includeFile(self, name):
        return '"$_BOB_TMP_BASE/' + escapePwsh(name) + '"'

    def _includeLiteral(self, content):
        return quotePwsh(content.decode('utf8'))


class PwshLanguage:
    index = ScriptLanguage.PWSH
    glue = "\ncd $Env:BOB_CWD\n"
    Resolver = PwshResolver

    HELPERS = dedent("""\
        function Check-Command {
            param (
                [scriptblock]$ScriptBlock,
                [string]$ErrorAction = $ErrorActionPreference
            )
            & @ScriptBlock
            if (($lastexitcode -ne 0) -and $ErrorAction -eq "Stop") {
                exit $lastexitcode
            }
        }
        """)

    # When we try to execute PowerShell scripts on Windows we have to take into
    # account that Cygwin/MSYS2 uses unix paths internally. So if we have apply
    # the following transformations:
    #
    #  /c/foo/bar -> C:\foo\bar
    #  /home/foo/bar -> $WD\..\..\home\foo\bar
    #
    if sys.platform in ("msys", "cygwin"):
        __cygroot = None

        @staticmethod
        def __munge(p):
            if p[0] == "/" and p[2] == "/":
                return p[1].upper() + ":\\\\" + p[3:].replace('/', '\\')
            elif p[0] == "/":
                if PwshLanguage.__cygroot is None:
                    PwshLanguage.__cygroot = os.popen("cygpath -w /").read().strip()
                return PwshLanguage.__cygroot + p[1:].replace('/', '\\')
            else:
                return p.replace('/', '\\')
    else:
        @staticmethod
        def __munge(p):
            return p

    @staticmethod
    def __formatProlog(spec, tmpDir):
        pathSep = ";" if isWindows() else ":"
        env = { key: escapePwsh(value) for (key, value) in spec.env.items() }
        env.update({
            "PATH": pathSep.join(
                [escapePwsh(PwshLanguage.__munge(os.path.abspath(p))) for p in spec.paths] +
                ["$Env:PATH"]
            ),
            "LD_LIBRARY_PATH": pathSep.join(
                escapePwsh(PwshLanguage.__munge(os.path.abspath(p))) for p in spec.libraryPaths
            ),
            "BOB_CWD": escapePwsh(PwshLanguage.__munge(os.path.abspath(spec.workspaceExecPath))),
        })

        ret = [
            "# Special Bob array variables:",
            "$BOB_ALL_PATHS=@{{ {} }}".format("; ".join(sorted(
                [ '{} = "{}"'.format(quotePwsh(name), escapePwsh(PwshLanguage.__munge(os.path.abspath(path))))
                    for name,path in spec.allPaths ] ))),
            "$BOB_DEP_PATHS=@{{ {} }}".format("; ".join(sorted(
                [ '{} = "{}"'.format(quotePwsh(name), escapePwsh(PwshLanguage.__munge(os.path.abspath(path))))
                    for name,path in spec.depPaths ] ))),
            "$BOB_DEP_AUDITS=@{{ {} }}".format("; ".join(sorted(
                [ '{} = "{}"'.format(quotePwsh(name), escapePwsh(PwshLanguage.__munge(os.path.abspath(path))))
                    for name,_,path in spec.depAudits ] ))),
            "$BOB_ALL_AUDITS=@{{ {} }}".format("; ".join(sorted(
                [ '{} = "{}"'.format(quotePwsh(name), escapePwsh(PwshLanguage.__munge(os.path.abspath(path))))
                    for name,_,path in spec.allAudits ] ))),
            "$BOB_TOOL_PATHS=@{{ {} }}".format("; ".join(sorted(
                [ '{} = "{}"'.format(quotePwsh(name), escapePwsh(PwshLanguage.__munge(os.path.abspath(path))))
                    for name,path in spec.toolPaths ] ))),
            '$_BOB_TMP_BASE="{}"'.format(escapePwsh(
                "/tmp" if spec.hasSandbox else os.path.join(tmpDir, "tmp"))),
            "",
            "# Environment:",
            "\n".join('$Env:{}="{}"'.format(k, v) for (k,v) in sorted(env.items())),
            "",
            "# Convenience helpers",
            PwshLanguage.HELPERS,
        ]
        return "\n".join(ret)

    @staticmethod
    def __formatSetup(spec):
        return "\n".join([
            "",
            "# Recipe setup script",
            spec.setupScript,
            "cd $Env:BOB_CWD",
        ])

    @staticmethod
    def __formatScript(spec, script, tmpDir, trace):
        if spec.envFile:
            envFile = "/bob/env" if spec.hasSandbox else os.path.abspath(spec.envFile)
        else:
            envFile = None
        ret = [
            PwshLanguage.__formatProlog(spec, tmpDir),
            "",
            "# Setup",
            dedent("""\
                $ret = [ordered]@{{
                    "Env" = [ordered]@{{}};
                    "Vars" = [ordered]@{{}}
                }}
                foreach ($i in (Get-Variable * | Sort-Object -Property Name)) {{
                    $ret["Vars"][$i.Name] = $i.Value
                }}
                foreach ($i in (Get-Item Env:* | Sort-Object -Property Name)) {{
                    $ret["Env"][$i.Name] = $i.Value
                }}
                $ret["Vars"].Remove("ret")
                [System.IO.File]::WriteAllLines({ENV_FILE}, (ConvertTo-Json $ret -Compress -Depth 2 -WarningAction Ignore), (New-Object System.Text.UTF8Encoding($false)))
                """.format(ENV_FILE=quotePwsh(PwshLanguage.__munge(envFile)))) if envFile else "",
            dedent("""\
                cd $Env:BOB_CWD
                # Error handling
                $ErrorActionPreference="Stop"
                Set-PSDebug -Strict
                """),
            "",
            PwshLanguage.__formatSetup(spec),
            "",
            "# Recipe main script",
            script,
        ]
        return "\n".join(ret)

    @staticmethod
    def __interpreter(spec):
        if spec.interpreterPath:
            return os.path.abspath(spec.interpreterPath)
        elif isWindows():
            return spec.windowsPowerShellExecutable
        else:
            return "pwsh"

    @staticmethod
    def __scriptFilePaths(spec, tmpDir):
        if spec.fatSandbox:
            execScriptFile = "/.script.ps1"
            realScriptFile = (spec.scriptHint or os.path.join(tmpDir, ".script")) + ".ps1"
        else:
            execScriptFile = (spec.scriptHint or os.path.join(tmpDir, "script")) + ".ps1"
            realScriptFile = execScriptFile
        return (os.path.abspath(realScriptFile), os.path.abspath(execScriptFile))

    @staticmethod
    def setupShell(spec, tmpDir, keepEnv):
        realScriptFile, execScriptFile = PwshLanguage.__scriptFilePaths(spec, tmpDir)
        with open(realScriptFile, "w") as f:
            f.write(PwshLanguage.__formatProlog(spec, tmpDir))
            f.write(PwshLanguage.__formatSetup(spec))

        interpreter = PwshLanguage.__interpreter(spec)
        args = [interpreter, "-ExecutionPolicy", "Bypass", "-NoExit", "-File",
            PwshLanguage.__munge(execScriptFile)]
        args.extend(PwshLanguage.__munge(os.path.abspath(a)) for a in spec.args)

        return (realScriptFile, execScriptFile, args)

    @staticmethod
    def __setupExec(spec, script, tmpDir, keepEnv, trace):
        realScriptFile, execScriptFile = PwshLanguage.__scriptFilePaths(spec, tmpDir)
        with open(realScriptFile, "w") as f:
            f.write(PwshLanguage.__formatScript(spec, script, tmpDir, trace))

        interpreter = PwshLanguage.__interpreter(spec)
        args = [interpreter, "-ExecutionPolicy", "Bypass", "-File",
                PwshLanguage.__munge(execScriptFile)]
        args.extend(PwshLanguage.__munge(os.path.abspath(a)) for a in spec.args)

        return (realScriptFile, execScriptFile, args)

    @staticmethod
    def setupCall(spec, tmpDir, keepEnv, trace):
        return PwshLanguage.__setupExec(spec, spec.mainScript, tmpDir, keepEnv, trace)

    @staticmethod
    def setupUpdate(spec, tmpDir, keepEnv, trace):
        return PwshLanguage.__setupExec(spec, spec.updateScript, tmpDir, keepEnv, trace)

    @staticmethod
    def setupExec(spec, tmpDir, keepEnv, trace, command):
        return PwshLanguage.__setupExec(spec, command, tmpDir, keepEnv, trace)

    @staticmethod
    def mangleFingerprints(scriptFragments, env):
        # join the script fragments first
        script = joinScripts(scriptFragments, PwshLanguage.glue)

        # do not add preamble for empty scripts
        if not script: return ""

        # Add snippets as they match and a default settings preamble
        ret = [script]
        ret.extend(['$ErrorActionPreference="Stop"', 'Set-PSDebug -Strict'])
        for k,v in sorted(env.items()):
            ret.append('$Env:{}="{}"'.format(k, escapePwsh(v)))
        ret.append(PwshLanguage.HELPERS)

        return "\n".join(reversed(ret))

    @staticmethod
    def setupFingerprint(spec, env, trace):
        interpreter = PwshLanguage.__interpreter(spec)
        env["BOB_CWD"] = PwshLanguage.__munge(env["BOB_CWD"])
        return [interpreter, "-c", spec.fingerprintScript]


class PythonResolver(IncludeResolver):
    def _includeFile(self, name):
        return 'os.path.join(_BOB_TMP_BASE, ' + repr(name) + ')'

    def _includeFiles(self, contentList):
        return "[" + ", ".join((self._includeFile(self._nextIncludeFile(content))
                               for content in contentList)) + "]"

    def _includeLiteral(self, content):
        return repr(content.decode('utf8'))


class PythonLanguage:
    index = ScriptLanguage.PYTHON
    glue = "\nos.chdir(os.environ['BOB_CWD'])\n"
    Resolver = PythonResolver

    PROLOGUE = dedent("""\
        import os, os.path, sys
        """)

    @staticmethod
    def __formatProlog(spec, tmpDir):
        pathSep = ";" if sys.platform == "win32" else ":"
        env = { key : repr(value) for (key, value) in spec.env.items() }
        env.update({
            "PATH": '"' + pathSep + '".join([' + ", ".join(
                [repr(os.path.abspath(p)) for p in spec.paths] +
                (['os.environ.get("PATH", "")'])
            ) + '])',
            "LD_LIBRARY_PATH": '"' + pathSep + '".join(' +
                repr([ os.path.abspath(p) for p in spec.libraryPaths ]) + ')',
            "BOB_CWD": repr(os.path.abspath(spec.workspaceExecPath)),
        })

        ret = [
            "# Convenience helpers",
            PythonLanguage.PROLOGUE,
            "",
            "# Special Bob array variables:",
            "BOB_ALL_PATHS = dict({})".format(repr(sorted(
                [ (name, os.path.abspath(path)) for name, path in spec.allPaths ]
            ))),
            "BOB_DEP_PATHS = dict({})".format(repr(sorted(
                [ (name, os.path.abspath(path)) for name,path in spec.depPaths ]
            ))),
            "BOB_DEP_AUDITS = dict({})".format(repr(sorted(
                [ (name, os.path.abspath(path)) for name,_,path in spec.depAudits ]
            ))),
            "BOB_ALL_AUDITS = dict({})".format(repr(sorted(
                [ (name, os.path.abspath(path)) for name,_,path in spec.allAudits ]
            ))),
            "BOB_TOOL_PATHS = dict({})".format(repr(sorted(
                [ (name, os.path.abspath(path)) for name,path in spec.toolPaths ]
            ))),
            '_BOB_TMP_BASE = ' + repr("/tmp" if spec.hasSandbox else os.path.join(tmpDir, "tmp")),
            "",
            "# Environment:",
            "\n".join('os.environ["{}"] = {}'.format(k, v) for (k,v) in sorted(env.items())),
        ]
        return "\n".join(ret)

    @staticmethod
    def __formatSetup(spec):
        return "\n".join([
            "",
            "# Recipe setup script",
            spec.setupScript,
            "os.chdir(os.environ['BOB_CWD'])",
        ])

    @staticmethod
    def __formatScript(spec, script, tmpDir, trace):
        if spec.envFile:
            envFile = "/bob/env" if spec.hasSandbox else os.path.abspath(spec.envFile)
        else:
            envFile = None
        ret = [
            PythonLanguage.__formatProlog(spec, tmpDir),
            "",
            "# Setup",
            dedent("""\
                with open({ENV_FILE}, "w") as f:
                    f.write(repr({{ "env" : dict(os.environ), "globals" : globals() }}))
                """.format(ENV_FILE=repr(envFile))) if envFile else "",
            "os.chdir(os.environ['BOB_CWD'])",
            "",
            PythonLanguage.__formatSetup(spec),
            "",
            "# Recipe main script",
            script,
        ]
        return "\n".join(ret)

    @staticmethod
    def __scriptFilePaths(spec, tmpDir):
        if spec.fatSandbox:
            execScriptFile = "/.script.py"
            realScriptFile = (spec.scriptHint or os.path.join(tmpDir, ".script")) + ".py"
        else:
            execScriptFile = (spec.scriptHint or os.path.join(tmpDir, "script")) + ".py"
            realScriptFile = execScriptFile
        return (os.path.abspath(realScriptFile), os.path.abspath(execScriptFile))

    @staticmethod
    def setupShell(spec, tmpDir, keepEnv):
        realScriptFile, execScriptFile = PythonLanguage.__scriptFilePaths(spec, tmpDir)
        with open(realScriptFile, "w") as f:
            f.write(PythonLanguage.__formatProlog(spec, tmpDir))
            f.write(PythonLanguage.__formatSetup(spec))

        interpreter = spec.interpreterPath and os.path.abspath(spec.interpreterPath) \
                      or ("python3" if spec.fatSandbox else sys.executable)
        args = [interpreter, "-sS", "-i", execScriptFile]
        args.extend(os.path.abspath(a) for a in spec.args)

        return (realScriptFile, execScriptFile, args)

    @staticmethod
    def __setupExec(spec, script, tmpDir, keepEnv, trace):
        realScriptFile, execScriptFile = PythonLanguage.__scriptFilePaths(spec, tmpDir)
        with open(realScriptFile, "w") as f:
            f.write(PythonLanguage.__formatScript(spec, script, tmpDir, trace))

        interpreter = spec.interpreterPath and os.path.abspath(spec.interpreterPath) \
                      or ("python3" if spec.fatSandbox else sys.executable)
        args = [interpreter, "-sS", execScriptFile]
        args.extend(os.path.abspath(a) for a in spec.args)

        return (realScriptFile, execScriptFile, args)

    @staticmethod
    def setupCall(spec, tmpDir, keepEnv, trace):
        return PythonLanguage.__setupExec(spec, spec.mainScript, tmpDir, keepEnv, trace)

    @staticmethod
    def setupUpdate(spec, tmpDir, keepEnv, trace):
        return PythonLanguage.__setupExec(spec, spec.updateScript, tmpDir, keepEnv, trace)

    @staticmethod
    def setupExec(spec, tmpDir, keepEnv, trace, command):
        return PythonLanguage.__setupExec(spec, command, tmpDir, keepEnv, trace)

    @staticmethod
    def mangleFingerprints(scriptFragments, env):
        # join the script fragments first
        script = joinScripts(scriptFragments, PythonLanguage.glue)

        # do not add preamble for empty scripts
        if not script: return ""

        # Add snippets as they match and a default settings preamble
        ret = [script]
        for n,v in sorted(env.items()):
            ret.append('os.environ["{}"] = {}'.format(n, repr(v)))
        ret.append(PythonLanguage.PROLOGUE)

        return "\n".join(reversed(ret))

    @staticmethod
    def setupFingerprint(spec, env, trace):
        interpreter = spec.interpreterPath and os.path.abspath(spec.interpreterPath) \
                      or ("python3" if spec.fatSandbox else sys.executable)
        return [interpreter, "-sS", "-c", spec.fingerprintScript]


LANG = {
    ScriptLanguage.BASH : BashLanguage,
    ScriptLanguage.PWSH : PwshLanguage,
    ScriptLanguage.PYTHON : PythonLanguage,
}

def getLanguage(language):
    return LANG[language]


class StepSpec:

    @classmethod
    def fromStep(cls, step, envFile=None, envWhiteList=[], logFile=None, isJenkins=False,
                 scriptHint=None, slimSandbox=False):
        self = cls()
        recipe = step.getPackage().getRecipe()
        scriptLanguage = recipe.scriptLanguage

        def auditOf(dep):
            """Return (name, storagePath, execPath) of the dependency's audit
            trail or None if it does not exist (e.g. audit disabled)."""
            storagePath = dep.getAuditStoragePath()
            if not os.path.exists(storagePath): return None
            return (dep.getPackage().getName(), storagePath,
                    dep.getAuditExecPath(step))

        self.__data = d = {
            'envFile' : envFile,
            'envWhiteList' : sorted(envWhiteList),
            'logFile' : logFile,
            'isJenkins' : isJenkins,
            'scriptHint' : scriptHint,
            'slimSandbox' : slimSandbox,
            'slimSandboxMounts' : recipe.getRecipeSet().getSlimSandboxMounts(),
            'vsn' : asHexStr(BOB_INPUT_HASH),
            'language' : scriptLanguage.index.value,
            'windowsPowerShellExecutable' : recipe.getRecipeSet().getWindowsPowerShellExecutable(),
            'env' : dict(step.getEnv()),
            'paths' : step.getPaths(),
            'libraryPaths' : step.getLibraryPaths(),
            'workspace' : (step.getStoragePath(), step.getExecPath()),
            'args' : [ a.getExecPath(step) for a in step.getArguments() ],
            'allPaths' : sorted([
                (a.getPackage().getName(), a.getExecPath(step))
                for a in step.getAllDepSteps()
            ]),
            'depPaths' : sorted([
                (a.getPackage().getName(), a.getExecPath(step))
                for a in step.getArguments() if a.isValid()
            ]),
            'depAudits' : sorted([ a for a in (auditOf(x) for x in step.getArguments()
                                               if x.isValid()) if a ]),
            'allAudits' : sorted([ a for a in (auditOf(x) for x in step.getAllDepSteps()
                                               if x.isValid()) if a ]),
            'toolPaths' : sorted([
                (n, os.path.join(t.getStep().getExecPath(step), t.getPath()))
                for (n,t) in step.getTools().items()
            ]),
            'netAccess' : step.hasNetAccess(),
        }

        if step.isCheckoutStep():
            d['clean'] = False
        elif step.isPackageStep():
            d['clean'] = True
        else:
            d['clean'] = None

        # fetch sandbox if configured
        if step.getSandbox() is not None:
            d['sandbox'] = s = {
                'root' : step.getSandbox().getStep().getStoragePath(),
                'paths' : step.getSandbox().getPaths(),
                'hostMounts' : step.getSandbox().getMounts(),
                'user' : step.getSandbox().getUser(),
            }

        interp = step.getInterpreter()
        if interp is not None:
            d['interpreterPath'] = os.path.join(interp.getStep().getExecPath(step), interp.getPath())

        # What needs to be mounted in a user namespace slim/fat sandbox
        d['depMounts'] = depMounts = [
            (dep.getStoragePath(), dep.getExecPath(step))
            for dep in step.getAllDepSteps() if dep.isValid()
        ]

        # Special handling to mount all previous steps of current package.
        # It is defined that the checkout and build step are visible in the
        # sandbox for a given package step. We must stop at checkout steps
        # because they might have dependencies due to the 'checkoutDep'
        # flag.
        extra = step
        while extra.isValid() and not extra.isCheckoutStep() and len(extra.getArguments()) > 0:
            extra = extra.getArguments()[0]
            if extra.isValid():
                depMounts.append((extra.getStoragePath(), extra.getExecPath(step)))

        d['preRunCmds'] = step.getJenkinsPreRunCmds() if isJenkins else step.getPreRunCmds()
        d['setupScript'] = step.getSetupScript()
        d['mainScript'] = step.getMainScript()
        d['updateScript'] = step.getUpdateScript()
        d['postRunCmds'] = step.getPostRunCmds()
        d['fingerprintScript'] = step._getFingerprintScript()

        from base64 import b85encode
        from zlib import compress
        d['includedFiles'] = { name : b85encode(compress(data)).decode("ascii")
                               for name, data in step.getIncludedFiles().items() }

        return self

    @classmethod
    def fromFile(cls, f):
        d = json.load(f)
        if d.get('vsn') != asHexStr(BOB_INPUT_HASH):
            raise ParseError("The spec file was created by a different Bob version and is incompatible",
                help="Please re-run this step via bob to fix this error.")
        self = cls()
        self.__data = d
        return self

    def toFile(self, f):
        json.dump(self.__data, f, indent="\t", sort_keys=True)

    def toString(self):
        return json.dumps(self.__data, indent="\t", sort_keys=True)

    @property
    def fatSandbox(self):
        return 'sandbox' in self.__data

    @property
    def slimSandbox(self):
        return self.__data['slimSandbox']

    @property
    def slimSandboxMounts(self):
        return self.__data['slimSandboxMounts']

    @property
    def hasSandbox(self):
        return self.fatSandbox or self.slimSandbox

    @property
    def language(self):
        return getLanguage(ScriptLanguage(self.__data['language']))

    @property
    def workspaceWorkspacePath(self):
        return self.__data['workspace'][0]

    @property
    def workspaceExecPath(self):
        return self.__data['workspace'][1]

    @property
    def args(self):
        return self.__data['args']

    @property
    def env(self):
        return self.__data['env']

    @property
    def paths(self):
        return self.__data['paths']

    @property
    def depMounts(self):
        return self.__data['depMounts']

    @property
    def depAudits(self):
        return self.__data['depAudits']

    @property
    def allAudits(self):
        return self.__data['allAudits']

    @property
    def netAccess(self):
        return self.__data['netAccess']

    @property
    def interpreterPath(self):
        return self.__data.get('interpreterPath')

    @property
    def windowsPowerShellExecutable(self):
        return self.__data['windowsPowerShellExecutable']

    @property
    def sandboxRootWorkspace(self):
        return self.__data['sandbox']['root']

    @property
    def sandboxHostMounts(self):
        return self.__data['sandbox']['hostMounts']

    @property
    def sandboxPaths(self):
        return self.__data['sandbox']['paths']

    @property
    def sandboxUser(self):
        return self.__data['sandbox']['user']

    @property
    def envWhiteList(self):
        return set(self.__data['envWhiteList'])

    @property
    def envFile(self):
        return self.__data['envFile']

    @property
    def isJenkins(self):
        return self.__data['isJenkins']

    @property
    def clean(self):
        return self.__data['clean']

    @property
    def logFile(self):
        return self.__data['logFile']

    @property
    def preRunCmds(self):
        return self.__data['preRunCmds']

    @property
    def setupScript(self):
        return self.__data['setupScript']

    @property
    def mainScript(self):
        return self.__data['mainScript']

    @property
    def updateScript(self):
        return self.__data['updateScript']

    @property
    def fingerprintScript(self):
        return self.__data['fingerprintScript']

    @property
    def postRunCmds(self):
        return self.__data['postRunCmds']

    @property
    def libraryPaths(self):
        return self.__data['libraryPaths']

    @property
    def allPaths(self):
        return self.__data['allPaths']

    @property
    def depPaths(self):
        return self.__data['depPaths']

    @property
    def toolPaths(self):
        return self.__data['toolPaths']

    @property
    def scriptHint(self):
        return self.__data['scriptHint']

    @property
    def includedFiles(self):
        from base64 import b85decode
        from zlib import decompress
        return { name : decompress(b85decode(data))
                 for name, data in self.__data['includedFiles'].items() }
