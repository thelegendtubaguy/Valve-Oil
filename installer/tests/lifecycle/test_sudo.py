from __future__ import annotations

import io
import pwd
import shlex
import subprocess
import unittest
from unittest import mock

from installer.runtime import sudo
from installer.runtime.reporter import PlainReporter
from installer.runtime.sudo import SudoError

DIRECT = ["sudo", "-S", "-p", ""]
DEFAULT_TWICE = "makerbase\nmakerbase\n"
SECOND_PASSWORD = "not-a-real-password"
REFUSED = "Sorry, user qidi may not run sudo on q2.\n"
# A privileged step with spaces and shell metacharacters, as update_screen.light runs one.
BACKLIGHT = ["sh", "-c", "echo 5 > '/sys/class/backlight/back light/brightness'; true"]
# Output that holds su's prompt text itself; only su's own prompt ahead of it is cut.
OUTPUT = "kept\nPassword: kept\n"


class SudoRouteTests(unittest.TestCase):
    """Privileged steps run as the printer user's own sudo, or, on a printer where sudoers refuses that user (the Q2),
    through su to the stock second account, which sudoers grants."""

    def setUp(self):
        # The route and a typed password last for the process; each test is a run of its own.
        for name, value in (("_entered", None), ("_through", None)):
            patcher = mock.patch.object(sudo, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.calls: list[tuple[list[str], object]] = []
        self.envs: list[object] = []
        self.refused = False
        self.accounts = {sudo.SECOND_ACCOUNT}
        self.shell = "/bin/bash"
        self.printer_password = sudo.PUBLIC_DEFAULT_SUDO_PASSWORD
        self.second_password = sudo.PUBLIC_DEFAULT_SECOND_ACCOUNT_PASSWORD
        self.second_refused = False
        patcher = mock.patch.object(sudo, "pwd", mock.Mock(getpwnam=self._getpwnam))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _getpwnam(self, name):
        if name not in self.accounts:
            raise KeyError(name)
        return pwd.struct_passwd((name, "x", 1001, 111, "", "/home/" + name, self.shell))

    def sudo_run(self, command, **kwargs):
        command = list(command)
        self.calls.append((command, kwargs.get("input")))
        self.envs.append(kwargs.get("env"))
        if command[:3] == ["su", sudo.SECOND_ACCOUNT, "-c"]:
            # su reads the first line, sudo -S the second; su prompts on stderr.
            inner = shlex.split(command[3])
            refusal = f"Sorry, user {sudo.SECOND_ACCOUNT} may not run sudo on q2.\n" if self.second_refused else ""
            accepted = (inner[:4] == DIRECT and kwargs.get("input") == (self.second_password + "\n") * 2
                        and not refusal)
            merged = kwargs.get("stderr") == subprocess.STDOUT
            output = "Password: " + (OUTPUT if merged else refusal)
            return subprocess.CompletedProcess(command, 0 if accepted else 1, stdout=output if merged else OUTPUT,
                                               stderr=None if merged else output)
        self.assertEqual(command[:4], DIRECT)
        if self.refused:
            return subprocess.CompletedProcess(command, 1, stdout="", stderr=REFUSED)
        accepted = kwargs.get("input") == self.printer_password + "\n"
        return subprocess.CompletedProcess(command, 0 if accepted else 1, stdout="", stderr="")

    def authenticate(self, environ=None, input_stream=None):
        output = io.StringIO()
        password = sudo.authenticate_sudo(run=self.sudo_run, environ=environ or {}, reporter=PlainReporter(output),
                                          input_stream=input_stream)
        return password, output.getvalue()

    def su_calls(self):
        return [command for command, _ in self.calls if command[0] == "su"]

    def test_a_printer_user_sudo_accepts_keeps_every_command_line_and_stdin(self):
        password, _ = self.authenticate()
        sudo.run_sudo(BACKLIGHT, run=self.sudo_run, password=password)

        # The second account exists here too, and is never tried.
        self.assertEqual(self.calls, [(DIRECT + ["-k", "-v"], "qiditech\n"), (DIRECT + BACKLIGHT, "qiditech\n")])

    def test_a_wrong_printer_password_is_asked_for_as_before_without_trying_su(self):
        self.printer_password = "changed"
        password, output = self.authenticate(input_stream=io.StringIO("changed\n"))

        self.assertEqual(password, "changed")
        self.assertIn("Enter sudo password", output)
        self.assertEqual(self.su_calls(), [])

    def test_refused_without_the_second_account_fails_as_before(self):
        self.refused, self.accounts = True, set()
        with self.assertRaises(SudoError) as failed:
            self.authenticate(environ={sudo.SECOND_ACCOUNT_PASSWORD_ENV: SECOND_PASSWORD})

        self.assertEqual(failed.exception.message, sudo.messages.AUTO_UPDATE_SUDO_FAILED)
        self.assertEqual(self.su_calls(), [])

    def test_refused_with_the_second_account_goes_through_su_with_qidis_default_for_every_step(self):
        self.refused = True
        password, _ = self.authenticate()
        self.assertEqual(self.calls, [(DIRECT + ["-k", "-v"], "qiditech\n"),
                                      (["su", "mks", "-c", "sudo -S -p '' -k -v"], DEFAULT_TWICE)])
        self.calls.clear()
        result = sudo.run_sudo(BACKLIGHT, run=self.sudo_run, password=password)
        again, _ = self.authenticate()

        self.assertEqual((password, again, result.returncode), ("makerbase", "makerbase", 0))
        # The route is chosen once: a later authentication goes straight to su.
        self.assertEqual(self.calls, [
            (["su", "mks", "-c", shlex.join(DIRECT + BACKLIGHT)], DEFAULT_TWICE),
            (["su", "mks", "-c", "sudo -S -p '' -k -v"], DEFAULT_TWICE),
        ])
        self.assertEqual(shlex.split(self.calls[0][0][3]), DIRECT + BACKLIGHT)

    def test_the_second_accounts_override_replaces_qidis_default(self):
        self.refused, self.second_password = True, SECOND_PASSWORD
        password, _ = self.authenticate(environ={sudo.SECOND_ACCOUNT_PASSWORD_ENV: SECOND_PASSWORD})

        self.assertEqual(password, SECOND_PASSWORD)
        self.assertEqual([stdin for command, stdin in self.calls if command[0] == "su"], [SECOND_PASSWORD + "\n"
                                                                                         + SECOND_PASSWORD + "\n"])

    def test_a_changed_second_account_password_fails_where_the_run_cannot_ask(self):
        self.refused, self.second_password = True, SECOND_PASSWORD
        for environ in ({}, {sudo.SECOND_ACCOUNT_PASSWORD_ENV: "wrong"}):
            with self.subTest(environ=environ):
                with self.assertRaises(SudoError) as failed:
                    self.authenticate(environ=environ)
                self.assertIn("mks", failed.exception.message)
                self.assertNotIn("wrong", failed.exception.message)
        self.assertEqual([stdin for command, stdin in self.calls if command[0] == "su"],
                         [DEFAULT_TWICE, "wrong\nwrong\n"])

    def test_the_operator_is_asked_for_a_changed_second_account_password_once(self):
        self.refused, self.second_password = True, SECOND_PASSWORD
        password, output = self.authenticate(input_stream=io.StringIO(SECOND_PASSWORD + "\n"))
        again, _ = self.authenticate()

        self.assertEqual((password, again), (SECOND_PASSWORD, SECOND_PASSWORD))
        self.assertIn("mks", output)
        self.assertNotIn(SECOND_PASSWORD, output)

    def test_a_second_account_sudo_also_refuses_is_reported_without_asking(self):
        self.refused, self.second_refused = True, True
        typed = io.StringIO("typed\n")
        with self.assertRaises(SudoError) as failed:
            self.authenticate(input_stream=typed)

        self.assertNotEqual(failed.exception.message, sudo.messages.SUDO_SECOND_ACCOUNT_FAILED.format(account="mks"))
        self.assertEqual(typed.read(), "typed\n")

    def test_a_second_account_whose_login_shell_isnt_posix_is_not_used(self):
        self.refused = True
        for shell in ("/usr/sbin/nologin", "/bin/false", "/usr/bin/fish", "/bin/zsh"):
            with self.subTest(shell=shell):
                self.shell = shell
                with self.assertRaises(SudoError) as failed:
                    self.authenticate(input_stream=io.StringIO("typed\n"))
                self.assertIn(shell, failed.exception.message)
        self.assertEqual(self.su_calls(), [])
        for shell in ("/bin/sh", "/usr/bin/dash", "/bin/bash"):
            with self.subTest(shell=shell), mock.patch.object(sudo, "_through", None):
                self.shell = shell
                self.assertEqual(self.authenticate()[0], "makerbase")

    def test_the_refusal_probes_and_the_su_route_run_in_the_c_locale(self):
        # An SSH client can forward its own locale; sudo's refusal and su's prompt are matched in English.
        sudo.run_sudo(BACKLIGHT, run=self.sudo_run, password="qiditech")
        self.refused = True
        password, _ = self.authenticate()
        sudo.run_sudo(BACKLIGHT, run=self.sudo_run, password=password)
        sudo.run_sudo(BACKLIGHT, run=self.sudo_run, password=password, env={"PATH": "/bin", "LC_ALL": "de_DE.UTF-8"})

        # The printer user's own sudo keeps the caller's environment.
        self.assertEqual([env and env["LC_ALL"] for env in self.envs], [None, "C", "C", "C", "C"])
        self.assertEqual([self.envs[1]["PATH"], self.envs[3]["PATH"], self.envs[4]["PATH"]],
                         [sudo.os.environ["PATH"], sudo.os.environ["PATH"], "/bin"])

    def test_with_the_root_helper_no_step_goes_through_su(self):
        # A run started as root has its root helper: neither account's password is used, whatever route was chosen.
        self.refused = True
        for through in (None, sudo.SECOND_ACCOUNT):
            with self.subTest(through=through), mock.patch.object(sudo, "_through", through), \
                    mock.patch.object(sudo, "_helper", object()), \
                    mock.patch.object(sudo, "run_as_root", return_value=subprocess.CompletedProcess([], 0)) as root, \
                    mock.patch.object(sudo, "RootProcess") as process, \
                    mock.patch.object(sudo.subprocess, "Popen", side_effect=AssertionError("Popen")):
                self.assertEqual(self.authenticate()[0], "")
                sudo.run_sudo(BACKLIGHT, run=self.sudo_run, password="")
                sudo.popen_sudo(BACKLIGHT, password="")
                self.assertEqual(root.call_args.args[0], BACKLIGHT)
                self.assertEqual(process.call_args.args[0], BACKLIGHT)
        self.assertEqual(self.calls, [])

    def test_sus_prompt_is_not_taken_for_the_commands_output(self):
        self.refused = True
        password, _ = self.authenticate()

        merged = sudo.run_sudo(["dpkg", "-i", "x.deb"], run=self.sudo_run, password=password, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT)
        separate = sudo.run_sudo(["cat", "x"], run=self.sudo_run, password=password, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE)
        self.assertEqual((merged.stdout, separate.stdout, separate.stderr), (OUTPUT, OUTPUT, ""))

    def test_only_one_leading_su_prompt_is_cut_and_only_on_the_su_route(self):
        def captured(output, *, merged):
            # What the command wrote, as the caller captures it: on stdout, or on stderr beside a stdout of its own.
            def run(command, **kwargs):
                return subprocess.CompletedProcess(command, 0, stdout=output if merged else "Password: out\n",
                                                   stderr=None if merged else output)
            result = sudo.run_sudo(["cat", "x"], run=run, password="p", stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT if merged else subprocess.PIPE)
            return result.stdout if merged else (result.stdout, result.stderr)

        outputs = ("Password: kept\n", "Password: Password: kept\n", "kept\n", "password: kept\n", " Password: kept\n",
                   "Password:kept\n", "Password: ", "")
        for merged in (True, False):
            for output in outputs:
                with self.subTest(route="direct", merged=merged, output=output):
                    self.assertEqual(captured(output, merged=merged),
                                     output if merged else ("Password: out\n", output))
        with mock.patch.object(sudo, "_through", sudo.SECOND_ACCOUNT):
            for merged in (True, False):
                for output in outputs:
                    cut = output[len("Password: "):] if output.startswith("Password: ") else output
                    with self.subTest(route="su", merged=merged, output=output):
                        self.assertEqual(captured(output, merged=merged),
                                         cut if merged else ("Password: out\n", cut))

    def test_popen_sudo_writes_the_password_for_its_route(self):
        started = []

        class Process:
            def __init__(self, command, **kwargs):
                self.stdin = io.BytesIO()
                env = kwargs.get("env")
                self.stdin.close = lambda: started.append((command, self.stdin.getvalue(), env and env["LC_ALL"]))

        with mock.patch.object(sudo.subprocess, "Popen", Process):
            sudo.popen_sudo(["cat", "/dev/input/event0"], password="qiditech")
            self.refused = True
            password, _ = self.authenticate()
            sudo.popen_sudo(["cat", "/dev/input/event0"], password=password)

        self.assertEqual(started, [
            (DIRECT + ["cat", "/dev/input/event0"], b"qiditech\n", None),
            (["su", "mks", "-c", "sudo -S -p '' cat /dev/input/event0"], DEFAULT_TWICE.encode(), "C"),
        ])


if __name__ == "__main__":
    unittest.main()
