.. _manpage-show:

bob-show
========

.. only:: not man

   Name
   ----

   bob-show - Show properties of a package

Synopsis
--------

::

    bob show [-h] [-D DEFINES] [-c CONFIGFILE]
             [--sandbox | --slim-sandbox | --dev-sandbox | --strict-sandbox | --no-sandbox]
             [--show-empty] [--show-common] [--indent INDENT | --no-indent]
             [--format {yaml,json,flat,diff}]
             [-f {buildAuditFiles,buildNetAccess,buildTools,buildToolsWeak,
                  buildVars,buildVarsWeak,checkoutAssert,checkoutAuditFiles,
                  checkoutDeterministic,checkoutSCM,checkoutTools,
                  checkoutToolsWeak,checkoutVars,checkoutVarsWeak,depends,
                  fingerprintIf,jobServer,meta,metaEnvironment,
                  packageAuditFiles,packageNetAccess,packageTools,
                  packageToolsWeak,packageVars,packageVarsWeak,relocatable,
                  root,sandbox,scriptLanguage,shared}]
             [--recursive]
             packages [packages ...]


Description
-----------

Show properties of one or more packages. The ``packages`` arguments are
package paths, which can match more than one package. See :ref:`bobpaths(7)
<manpage-bobpaths>` for the syntax. Most properties are the same that
are specified in the recipes. This command will show the final values of the
properties that are used at build time. Additionally to the recipe properties
the following synthetic properties are shown:

* ``meta``: Map of sub-properties that describe the package

   * ``deterministic``: True if Bob thinks the package is fully reproducible.
     False if some input of the package is variable.
   * ``name``: The package name
   * ``package``: The package path
   * ``recipe``: The recipe name that created this package
   * ``checkoutVariantId``: The variant-Id of the checkout step. Different
     checkout variant-Ids are always checked out separately.
   * ``buildVariantId``: The variant-Id of the build step.
   * ``packageVariantId``: The variant-Id of the package. See
     :ref:`implicit versioning concepts <concepts-implicit-versioning>` for
     more details.

* ``sandbox``: The sandbox package that is used for this package.

The used tools (``checkoutTools``, ``buildTools``, ``packageTools`` and their
``*Weak`` counterparts) are shown as map of the tool name to its properties:

* ``package``: The package that provides the tool
* ``path``: The path of the tool, relative to the package workspace
* ``libs``: The library paths of the tool, relative to the package workspace

The audit files (``checkoutAuditFiles``, ``buildAuditFiles`` and
``packageAuditFiles``) are shown as map of the audit file name to its final
``filename`` and ``encoding``. Conditional audit files are only shown if
their condition is true.

By default the information is shown as YAML document. If multiple packages are
selected then multiple YAML documents are generated too. Each document starts
with a ``--- # <package path>`` line. The output format can be controlled with
the ``--format`` option. The ``json`` format prints a single object if only one
package is selected, otherwise a list of objects. The ``flat`` format is a
custom output format where each key/value pair is printed on a separate line.
The properties of each package are preceded by a ``[<package path>]`` header
line.

The ``diff`` output mode is special because it compares two packages and shows
the properties that are different between both packages. The query must
select exactly two packages.

Options
-------

``-h, --help``
    Show the help message and exit.

.. include:: std-opt-cfg.rst

``-f FIELD``
   Show only the given ``FIELD``. This option may be specified more than once
   to show additional fields. If this option is not given then all fields are
   show.

``--format {yaml,json,flat,diff}``
   Selects a different output format. Defaults to ``yaml``.

``--indent INDENT``
   The ``yaml`` and ``json`` output formats are pretty printed with an
   indentation of 4 spaces by default. Use this option to chance this to
   ``INDENT`` number of spaces.

``--no-indent``
   Disables the pretty printing of the ``yaml`` and ``json`` formats. The
   output will be more compact but is less readable.

``--recursive``
   With ``--format diff``, find the first package with a direct difference
   by following differing dependencies from the same recipe. Display each
   package diff along the path and identify the dependency that leads to the
   next comparison. The selected fields and output options apply to every
   diff. Exactly two packages must be selected. This option can only be used
   with ``--format diff``.

.. include:: std-opt-sandbox.rst

``--show-common``
   The ``diff`` format suppresses identical fields by default. This option
   forces them to be shown.

``--show-empty``
   By default empty or disabled properties are filtered out to keep the output
   as short as possible. Specifying this option will still show them. If the
   package does not have a checkout- or build-step the respective properties do
   not exist and will never be shown.

See also
--------

:ref:`bobpaths(7) <manpage-bobpaths>`
