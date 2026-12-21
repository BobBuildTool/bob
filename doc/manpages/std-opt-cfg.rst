``-c CONFIGFILE``
    Use additional user configuration file. May be given more than once.

    The configuration files have the same syntax as ``default.yaml``. Their
    settings have higher precedence than ``default.yaml``, with the last given
    configuration file being the highest. The ``.yaml`` suffix is appended
    automatically. Relative paths are interpreted relative to the current
    directory, i.e. the project root or build directory.

``-D VAR[=VALUE]``
    Override default environment variable. May be given more than once. If the
    optional ``VALUE`` is not supplied the variable will be defined to an empty
    string.
