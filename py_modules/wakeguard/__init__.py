"""CEC Wake Guard's backend package.

* ``config``: the settings file: validation and atomic writes.
* ``engine``: every decision, with no system access of its own.
* ``system``: the parts that touch the machine (sysfs, D-Bus, input devices).
"""
