# SPDX-License-Identifier: GPL-3.0-or-later

from ..utils import dumpFlat
from argparse import ArgumentTypeError

def processDefines(defs):
    """Convert a list of 'KEY=VALUE' strings into a dict"""
    defines = {}
    for define in defs:
        key, _sep, value = define.partition('=')
        defines[key] = value
    return defines

def addStandardArgs(parser, sandboxDefault=False):
    """Add the -D/-c/sandbox arguments common to most Bob sub-commands"""
    parser.add_argument('-D', default=[], action='append', dest="defines",
        help="Override default environment variable (may be specified multiple times)")
    parser.add_argument('-c', dest="configFile", default=[], action='append',
        help="Use additional user configuration file (may be specified multiple times)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--sandbox', action='store_true', default=sandboxDefault,
        help="Assume partial sandboxing (use sandbox images)")
    group.add_argument('--slim-sandbox', action='store_false', dest='sandbox',
        help="Assume slim sandboxing (ignore sandbox images)")
    group.add_argument('--dev-sandbox', action='store_true', dest='sandbox',
        help="Assume development sandboxing (use sandbox images)")
    group.add_argument('--strict-sandbox', action='store_true', dest='sandbox',
        help="Assume strict sandboxing (use sandbox images)")
    group.add_argument('--no-sandbox', action='store_false', dest='sandbox',
        help="Assume no sandboxing (ignore sandbox images{})".format(
            ", default" if sandboxDefault is False else ""))


def dumpYaml(doc, indent):
    if indent is None:
        style = None
    else:
        style = False

    import yaml
    return yaml.dump(doc, default_flow_style=style, indent=indent)

def dumpJson(doc, indent):
    import json
    return json.dumps(doc, indent=indent, sort_keys=True)

def int_larger_than_zero(value: str) -> int:
    try:
        n = int(value)
    except ValueError:
        raise ArgumentTypeError(f"{value!r} is not an integer")
    if n <= 0:
        raise ArgumentTypeError(f"must be greater than 0 (got {n})")
    return n
