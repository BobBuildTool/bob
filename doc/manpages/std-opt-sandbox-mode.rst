``--sandbox, --slim-sandbox, --dev-sandbox, --strict-sandbox, --no-sandbox``
    Select the sandbox mode that is used to calculate the packages.

    No build steps are executed by this command. The sandbox mode only
    determines whether the sandbox images that are provided by the recipes are
    taken into account. This is the case for ``--sandbox``, ``--dev-sandbox``
    and ``--strict-sandbox``, but not for ``--slim-sandbox`` and
    ``--no-sandbox``. Because sandbox images are part of the package
    configuration, the same mode should be used as for the build of the
    packages. See :ref:`bob dev <manpage-dev>` for a description of the sandbox
    modes.

    Defaults to ``--sandbox`` in release mode and ``--no-sandbox`` in develop
    mode, like the defaults of :ref:`bob build <manpage-build>` and :ref:`bob
    dev <manpage-dev>`.
