import unittest

from deepseek_harness import service
from deepseek_harness.desktop_control import DesktopControl
from webapp_contract import WebAppContract


class WebAppTests(WebAppContract, unittest.TestCase):
    backend = service
    service_class = service.DshService
    control_class = DesktopControl
    start_method = "start_dsh"
