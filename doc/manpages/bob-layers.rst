.. _manpage-layers:

bob-layers
==========

.. only:: not man

   Name
   ----

   bob-layers - Handle layers

Synopsis
--------

Generic command format:

::

    bob layers [-h] {ls,update,status} ...

Available sub-commands:

::

    bob layers ls [-h] [-lc LAYERCONFIG] [-D DEFINES]
                  [--indent INDENT | --no-indent]
                  [--format {yaml,json,flat}]
    bob layers status [-h] [-lc LAYERCONFIG] [-D DEFINES] [--show-clean]
                      [--show-overrides] [-v]
    bob layers update [-h] [-lc LAYERCONFIG] [-D DEFINES]
                      [--attic | --no-attic] [-v]

Description
-----------

Update layers or show their status.

Layers are declared in the ``layers`` section of the ``config.yaml`` file of
the project (see :ref:`configuration-config-layers`). Layers that have an SCM
attached are *managed* layers. They are checked out by Bob into the ``layers``
directory of the project (respectively build) directory. Managed layers
require the :ref:`policies-managedLayers` policy. Layers without SCM are
*unmanaged*. They must be provided by the user.

Normally, managed layers are updated automatically by :ref:`bob dev
<manpage-dev>` and :ref:`bob build <manpage-build>`. This command can be used
to update them explicitly or to inspect their state. The following
sub-commands are available:

``ls``
    List known layers and their properties. There are multiple output formats
    available. The output of this command is supposed to stay stable and is
    thus suitable for scripting.

    For each layer, the following properties are shown:

    ``disposition``
        Either ``managed`` or ``unmanaged``.
    ``path``
        The path of the layer directory.
    ``scm``
        The properties of the layer SCM. Only present for managed layers.

``update``
    Updates the layers. New managed layers are checked out and existing
    layers are updated. Layers that are not referenced any more are moved to
    the ``layers.attic`` directory.

``status``
    Show the SCM-status of each layer and optionally list modifications. See
    :ref:`bob status <manpage-bob-status>` for a description of the output
    fields.

Options
-------

``-h, --help``
    Show the help message and exit.

``--attic``
    Move layer workspace to attic if inline SCM switching is not possible.
    (Default)

``--no-attic``
    Do not move layer workspace to attic if inline SCM switching is not possible.
    Instead a build error is issued.

``--format {yaml,json,flat}``
   Selects a different output format. Defaults to ``yaml``. The ``flat`` format
   is an INI-style format where each key/value pair is printed on a separate
   line.

``--indent INDENT``
   The ``yaml`` and ``json`` output formats are pretty printed with an
   indentation of 4 spaces by default. Use this option to chance this to
   ``INDENT`` number of spaces.

``--no-indent``
   Disables the pretty printing of the ``yaml`` and ``json`` formats. The
   output will be more compact but is less readable.

``-lc LAYERCONFIG``
    Use additional layer configuration file.

    This configuration file is used to control the layers checkout. It supports
    only a subset of the :ref:`configuration-config` file keys, namely
    ``layersInclude``, ``layersRequire``, ``layersScmOverrides`` and
    ``layersWhitelist``.

    The ``.yaml`` suffix is appended automatically and the configuration file
    is searched relative to the build directory, unless an absolute path is
    given. This option can be given multiple times. The files will be parsed in
    the order as they appeared on the command line. Later files on the command
    line have a higher precedence.

``-D VAR[=VALUE]``
    Define a variable for the layer SCMs.

    Sets the variable ``VAR`` to ``VALUE``. The variables are available for
    the substitution of the layer SCM properties in ``config.yaml``. If
    ``=VALUE`` is omitted, the variable is set to the empty string. May be
    given more than once. You should pass the same definitions as to
    :ref:`bob dev <manpage-dev>` resp. :ref:`bob build <manpage-build>`.

``--show-clean``
    Show the status of a layer even if unmodified. This includes
    ``--show-overrides``.

``--show-overrides``
    Show layers that have active :ref:`layersScmOverrides <configuration-config-layersScmOverrides>`
    (``O``) even if the layer is unchanged. Override information is always
    displayed if a layer is shown but a ``STATUS`` line is normally only
    emitted if the SCM was modified. Adding ``-v`` will additionally show the
    detailed override status.

``-v, --verbose``
    Increase verbosity (may be specified multiple times). For ``update``, the
    output of the SCM operations is shown. For ``status``, see :ref:`bob
    status <manpage-bob-status-verbosity>` for the effect of the verbosity
    levels.
