"""The pages of an ADB session. ADB Central's own, next to the few files that tie them to NikShBridge's window, settings and look:

``session.py``      the session's tab (``AdbSession``), what the window opens
``device.py``       its device: connecting, reboots, root, reports (from ADB Central's device tab)
``shell_page.py``   its Terminal
``devices.py``      which devices there are (``DeviceWatch``), Wi-Fi and pairing
``saved.py``        the saved ADB sessions
``looks.py``        the kind's and its pages' icons, the pages' stylesheet
``settings.py``     ADB Central's settings, kept in NikShBridge's
``console.py`` ``embedding.py`` ``session_drawer.py`` ``session_grid.py`` ``settings_api.py`` ``shell_colors.py``
                    the names the pages ask for, answered from here
"""

from __future__ import annotations

import warnings

# Disconnecting a signal that has no connections: PySide6 warns and goes on,
# where PyQt5 raised TypeError (which the code catches). Not a fault either way.
warnings.filterwarnings("ignore", message=r"Failed to disconnect", category=RuntimeWarning)
