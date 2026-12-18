import unittest

from t3_code import service
from t3_code.desktop_control import DesktopControl
from webapp_contract import WebAppContract


class WebAppTests(WebAppContract, unittest.TestCase):
    backend = service
    service_class = service.T3Service
    control_class = DesktopControl
    start_method = "start_t3"
