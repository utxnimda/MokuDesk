"""Keep the plugin's standalone entry point independent of the shared source layout."""
from mokudesk_webapp.desktop_control import DesktopControl, RECORD_NAME, read_desktop_state

__all__ = ["DesktopControl", "RECORD_NAME", "read_desktop_state"]
