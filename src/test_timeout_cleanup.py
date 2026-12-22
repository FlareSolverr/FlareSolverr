import unittest
from subprocess import TimeoutExpired
from types import SimpleNamespace
from unittest.mock import Mock, patch

import flaresolverr_service as service


class TimeoutCleanupTest(unittest.TestCase):
    def setUp(self):
        self.req = SimpleNamespace(maxTimeout=3000, session=None, session_ttl_minutes=None, proxy=None)
        self.driver = Mock()
        self.process = self.driver.service.process
        self.process.poll.return_value = None
        for target, name, value in (
            (service.sys, "platform", "linux"),
            (service.utils, "PLATFORM_VERSION", "posix"),
            (service.utils, "get_webdriver", Mock(return_value=self.driver)),
            (service, "func_timeout", Mock(side_effect=service.FunctionTimedOut())),
        ):
            change = patch.object(target, name, value)
            change.start()
            self.addCleanup(change.stop)

    def timeout(self):
        with self.assertRaises(Exception) as caught:
            service._resolve_challenge(self.req, "GET")
        self.assertEqual(str(caught.exception), "Error solving the challenge. Timeout after 3.0 seconds.")

    def test_timeout_stops_only_the_owned_process_before_quit(self):
        self.timeout()
        self.process.terminate.assert_called_once_with()
        self.process.wait.assert_called_once_with(timeout=1)
        self.assertEqual(self.driver.mock_calls[-1][0], "quit")

    def test_success_preserves_normal_cleanup(self):
        service.func_timeout.side_effect = None
        service.func_timeout.return_value = "ok"
        self.assertEqual(service._resolve_challenge(self.req, "GET"), "ok")
        self.process.terminate.assert_not_called()
        self.driver.quit.assert_called_once_with()

    def test_session_stays_open(self):
        self.req.session = "fixture"
        with patch.object(service.SESSIONS_STORAGE, "get", return_value=(SimpleNamespace(driver=self.driver), True)):
            self.timeout()
        self.process.terminate.assert_not_called()
        self.driver.quit.assert_not_called()

    def test_already_exited(self):
        self.process.poll.return_value = 0
        self.timeout()
        self.process.terminate.assert_not_called()
        self.driver.quit.assert_called_once_with()

    def test_stop_failure_still_cleans_up(self):
        self.process.wait.side_effect = TimeoutExpired("chromedriver", 1)
        with self.assertLogs(level="WARNING"):
            self.timeout()
        self.driver.quit.assert_called_once_with()

    def test_windows_keeps_close_before_quit(self):
        service.sys.platform = "win32"
        service.utils.PLATFORM_VERSION = "nt"
        self.timeout()
        self.process.terminate.assert_not_called()
        self.assertEqual([call[0] for call in self.driver.mock_calls], ["close", "quit"])
